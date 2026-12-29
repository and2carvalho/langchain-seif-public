"""Resolução e escrita confinadas de contexto por consumer e objetivo."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.models import ArtefatoRef
from langchain_seif.projects import get_project_root


class ConsumerDesconhecido(LookupError):
    pass


class ObjetivoDesconhecido(LookupError):
    pass


class AdaptadorIndisponivel(RuntimeError):
    """O adaptador de contexto configurado ainda não existe nesta instalação."""


# Adaptadores existentes por porta. ``seif-ctx`` (S6b) é carregado por referência, sob
# demanda: o núcleo não importa ``langchain_seif.adaptadores``.
ADAPTADORES_DISPONIVEIS: dict[str, frozenset[str]] = {
    "contexto": frozenset({"pasta", "desligado", "seif-ctx", "seif-espacial"}),
    "auditoria": frozenset({"arquivo", "desligado", "seif-journal"}),
    "transporte": frozenset({"memoria", "seif-room"}),
}
ADAPTADORES_CONTEXTO_DISPONIVEIS = ADAPTADORES_DISPONIVEIS["contexto"]
# Adaptadores nomeados que moram fora do núcleo: nome → "modulo:Classe".
ADAPTADORES_NOMEADOS = {
    "seif-ctx": "langchain_seif.adaptadores.seif_ctx:SeifCtxResolver",
    "seif-espacial": "langchain_seif.adaptadores.seif_espacial:SeifEspacialResolver",
}


def verificar_adaptador(porta: str, adaptador: Any) -> None:
    """Falha em vez de trocar o adaptador configurado por outro.

    Um adaptador próprio (``{"ref": "modulo:Classe"}``) da porta ``contexto`` vale se estiver
    na lista permitida do operador (``ADAPTADORES_PERMITIDOS``).
    """
    ref = getattr(adaptador, "ref", None)
    if ref is not None and porta == "contexto":
        from langchain_seif.config import get_settings

        if ref in get_settings().ADAPTADORES_PERMITIDOS:
            return
        raise AdaptadorIndisponivel(f"Adaptador de {porta} '{ref}' fora da lista permitida do operador.")
    if ref is not None or not isinstance(adaptador, str) or adaptador not in ADAPTADORES_DISPONIVEIS[porta]:
        nome = adaptador if isinstance(adaptador, str) else getattr(adaptador, "ref", adaptador)
        raise AdaptadorIndisponivel(
            f"Adaptador de {porta} '{nome}' indisponível nesta instalação."
        )


def verificar_adaptador_contexto(adaptador: Any) -> None:
    verificar_adaptador("contexto", adaptador)


def criar_resolver_contexto(
    adaptador: Any, raiz: Path | None, *, ctx_caminho: str | None = None
) -> ResolverContexto | None:
    """O resolvedor da porta ``contexto`` para a configuração da equipe.

    ``pasta`` usa ``context/``; ``seif-ctx`` usa ``ctx_caminho`` da equipe quando
    informado (ou ``context/`` por padrão); um adaptador próprio permitido é importado
    por ``modulo:Classe`` e recebe a raiz do projeto e as ``opcoes``.
    """
    verificar_adaptador("contexto", adaptador)
    if adaptador == "desligado":
        return None
    ref = getattr(adaptador, "ref", None)
    opcoes = dict(getattr(adaptador, "opcoes", {}) or {})
    if ref is None and adaptador in ADAPTADORES_NOMEADOS:
        ref = ADAPTADORES_NOMEADOS[adaptador]
        if adaptador == "seif-ctx":
            caminho_selecionado = ctx_caminho.strip() if ctx_caminho and ctx_caminho.strip() else None
            if raiz is not None:
                from langchain_seif.projects import contexto_seif_ctx_configurado

                try:
                    configurado = contexto_seif_ctx_configurado(raiz)
                except FileNotFoundError:
                    configurado = None
                except (OSError, TypeError, ValueError) as exc:
                    raise AdaptadorIndisponivel(
                        f"Context Project configurado indisponível: {exc}"
                    ) from exc
                if configurado is not None:
                    selecionado = Path(caminho_selecionado).expanduser() if caminho_selecionado else None
                    if selecionado is not None and not selecionado.is_absolute():
                        selecionado = Path(raiz).expanduser() / selecionado
                    if selecionado is not None and selecionado.resolve() != configurado:
                        raise AdaptadorIndisponivel(
                            "ctx_caminho diverge do Context Project confirmado no manifesto do projeto."
                        )
                    caminho_selecionado = str(configurado)
            if caminho_selecionado:
                opcoes.setdefault("projeto", caminho_selecionado)
                opcoes.setdefault("permitir_externo", True)
    elif ref is None:
        return PastaResolver(raiz)
    import importlib

    modulo, _, classe = ref.partition(":")
    try:
        fabrica = getattr(importlib.import_module(modulo), classe)
        return fabrica(raiz, **opcoes)
    except AdaptadorIndisponivel:
        raise
    except (ImportError, AttributeError, TypeError, ValueError) as exc:
        raise AdaptadorIndisponivel(f"Adaptador de contexto '{ref}' não pôde ser criado: {exc}") from exc


def resolver_caminho_ctx(
    raiz: Path, ctx_caminho: str, *, permitir_externo: bool = False
) -> tuple[Path, bool]:
    """Resolve ``ctx_caminho`` com confinamento relativo ou allow-root explícito para externos.

    Retorna ``(caminho_resolvido, externo)``. Caminhos absolutos exigem
    ``permitir_externo=True`` e estar sob uma raiz em ``LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS``.
    """
    base = Path(raiz).resolve()
    texto = str(ctx_caminho).strip()
    if not texto or "\x00" in texto:
        raise ValueError("projeto do seif ctx inválido")
    caminho = Path(texto)
    if caminho.is_absolute():
        if not permitir_externo:
            raise ValueError("projeto do seif ctx deve ser relativo à raiz e sem '..'")
        from langchain_seif.config import get_settings

        alvo = caminho.resolve()
        if alvo.is_relative_to(base):
            return alvo, False
        from langchain_seif.projects import contexto_seif_ctx_configurado

        try:
            confirmado = contexto_seif_ctx_configurado(base)
        except (OSError, TypeError, ValueError) as exc:
            raise ValueError("Context Project não está confirmado no manifesto do projeto.") from exc
        if confirmado is None or alvo != confirmado:
            raise ValueError("ctx_caminho externo precisa corresponder ao Context Project confirmado no manifesto.")
        raizes = [Path(r).expanduser().resolve() for r in get_settings().CTX_RAIZES_PERMITIDAS if str(r).strip()]
        if raizes and not any(alvo.is_relative_to(r) for r in raizes):
            raise ValueError(
                "Context Project confirmado fora do teto LANGCHAIN_SEIF_CTX_RAIZES_PERMITIDAS do operador."
            )
        return alvo, True
    puro = PurePosixPath(texto.replace("\\", "/"))
    if puro.is_absolute() or ".." in puro.parts:
        raise ValueError("projeto do seif ctx deve ser relativo à raiz e sem '..'")
    alvo = (base / Path(*puro.parts)).resolve()
    if not alvo.is_relative_to(base):
        raise ValueError("projeto do seif ctx aponta para fora da raiz")
    return alvo, False


def validar_symlinks_contexto(raiz: Path | str) -> None:
    """Recusa symlinks que atravessam a raiz autorizada do Context Project."""
    base = Path(raiz).resolve()
    if not base.is_dir():
        raise ValueError("CTX_PROJETO_INDISPONIVEL")
    try:
        for item in base.rglob("*"):
            if item.is_symlink() and not item.resolve().is_relative_to(base):
                raise ValueError("CTX_SYMLINK_FORA_DA_RAIZ")
    except OSError as exc:
        raise ValueError("CTX_PROJETO_INDISPONIVEL") from exc


_DIAG_CAMINHO_ABS_RE = re.compile(
    r"(?:file://|\\\\|(?<![A-Za-z0-9_])[A-Za-z]:[\\/]|(?<![A-Za-z0-9_])~/|(?<![A-Za-z0-9_:])/)"
)


def _sanitizar_texto_diagnostico(valor: Any, limite: int = 240) -> str:
    texto = " ".join(str(valor or "").strip().splitlines())
    # Paths can contain spaces, so masking only the first whitespace-delimited token
    # leaks the rest of the host path. Suppress the entire untrusted field on any
    # absolute-path marker.
    if _DIAG_CAMINHO_ABS_RE.search(texto):
        return "<detalhe suprimido>"
    return texto[:limite]


def ctx_caminho_ignorado(adaptadores: Any, ctx_caminho: str | None) -> bool:
    """True quando ``equipe.ctx_caminho`` aponta um projeto mas o adaptador é ``pasta``."""
    limpo = (ctx_caminho or "").strip()
    if not limpo or limpo in {"context", "context/", "./context", "./context/"}:
        return False
    contexto = getattr(adaptadores, "contexto", None)
    if contexto is None and isinstance(adaptadores, dict):
        contexto = adaptadores.get("contexto", "pasta")
    return (contexto or "pasta") == "pasta"


_FALLBACK_SITUATIONS = frozenset({"gap", "stale", "blocked"})
_LIMITE_FALLBACK_TEXT = 600
_LIMITE_EXCLUIDOS_ATUALIDADE = 50
_CONTROLE_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def normalizar_fallback_response(raw: Any) -> dict[str, str] | None:
    """Normaliza ``fallbackResponse`` do motor (``{situation, text}``) ou devolve ``None``.

    Rejeita (sem truncar silenciosamente) textos acima de 600 caracteres, alinhado ao
    limite do motor em ``project.mjs``.
    """
    if not isinstance(raw, dict):
        return None
    situation = str(raw.get("situation") or "").strip().lower()
    text = _CONTROLE_RE.sub("", str(raw.get("text") or "")).strip()
    if situation not in _FALLBACK_SITUATIONS or not text or len(text) > _LIMITE_FALLBACK_TEXT:
        return None
    return {"situation": situation, "text": text}


def extrair_currentness_excluded(resolucao: dict[str, Any]) -> list[dict[str, str]]:
    """Extrai metadados seguros (ref, locator, state, reason) de ``layers[].currentnessExcluded``.

    Ignora camadas fora de escopo/excluídas (``NOT_APPLICABLE``, ``EXCLUDE``, ``NOT_IN_PROFILE``),
    nunca copia conteúdo e limita quantidade e tamanho dos campos.
    """
    camadas = resolucao.get("layers")
    if not isinstance(camadas, list):
        return []
    saida: list[dict[str, str]] = []
    for camada in camadas:
        if not isinstance(camada, dict):
            continue
        if camada.get("applicable") == "NOT_APPLICABLE" or camada.get("desired") in {
            "EXCLUDE",
            "NOT_IN_PROFILE",
        }:
            continue
        itens = camada.get("currentnessExcluded")
        if not isinstance(itens, list):
            continue
        for item in itens:
            if not isinstance(item, dict):
                continue
            if len(saida) >= _LIMITE_EXCLUIDOS_ATUALIDADE:
                return saida
            saida.append({
                "ref": _sanitizar_texto_diagnostico(item.get("ref") or "", 64),
                "locator": _sanitizar_texto_diagnostico(item.get("locator") or "", 240),
                "state": _sanitizar_texto_diagnostico(item.get("state") or "", 40),
                "reason": _sanitizar_texto_diagnostico(item.get("reason") or "", 200),
            })
    return saida


def formatar_explicacao_contexto(
    contextos: dict[str, Any], *, consumer: str | None = None
) -> str:
    """Resumo seguro por invocação dos fatos entregues (sem vazar conteúdo ou caminho do host)."""
    if not contextos:
        return "[contexto] nenhuma resolução registrada nesta invocação."
    linhas: list[str] = []
    alvos = [consumer] if consumer and consumer in contextos else sorted(contextos)
    for nome in alvos:
        ctx = contextos.get(nome) or {}
        diag = ctx.get("diagnostico") if isinstance(ctx, dict) else None
        if not isinstance(diag, dict):
            fontes = ctx.get("fontes") if isinstance(ctx, dict) else []
            diag = {
                "adaptador": "desconhecido",
                "status": ctx.get("status", "UNKNOWN") if isinstance(ctx, dict) else "UNKNOWN",
                "consumer": nome,
                "objetivo": "desconhecido",
                "fontes": fontes or [],
                "unknowns": [],
            }
        adaptador = diag.get("adaptador") or "desconhecido"
        status = diag.get("status") or "UNKNOWN"
        objetivo = diag.get("objetivo") or "desconhecido"
        projeto = diag.get("projeto")
        fontes = diag.get("fontes") or []
        descartadas = int(diag.get("descartadas") or 0)
        excluidos = diag.get("currentness_excluded") or []
        fallback = normalizar_fallback_response(diag.get("fallback_response"))
        cabecalho = (
            f"[contexto] consumer={nome} objetivo={objetivo} adaptador={adaptador} "
            f"status={status} fontes={len(fontes)}"
        )
        if projeto:
            cabecalho += f" projeto={projeto}"
        if descartadas:
            cabecalho += f" descartadas={descartadas}"
        if excluidos:
            cabecalho += f" excluidos_atualidade={len(excluidos)}"
        if fallback is not None:
            cabecalho += f" fallback={fallback['situation']}"
        linhas.append(cabecalho)
        if diag.get("motivo"):
            linhas.append(f"  motivo: {_sanitizar_texto_diagnostico(diag['motivo'])}")
        for aviso in diag.get("avisos") or []:
            linhas.append(f"  aviso: {_sanitizar_texto_diagnostico(aviso)}")
        for fonte in fontes:
            if not isinstance(fonte, dict):
                continue
            loc = _sanitizar_texto_diagnostico(fonte.get("locator") or fonte.get("caminho") or "?")
            sha = str(fonte.get("sha256") or "")
            sha_curto = sha[:19] if sha else "sem-digest"
            motivo = _sanitizar_texto_diagnostico(fonte.get("motivo") or "incluido", 80)
            linhas.append(f"  - {loc} ({sha_curto}, {motivo})")
        for exc_item in excluidos:
            if not isinstance(exc_item, dict):
                continue
            loc = _sanitizar_texto_diagnostico(exc_item.get("locator") or exc_item.get("ref") or "?")
            estado = _sanitizar_texto_diagnostico(exc_item.get("state") or "UNKNOWN", 40)
            motivo = _sanitizar_texto_diagnostico(exc_item.get("reason") or "EXCLUDED", 120)
            linhas.append(f"  x {loc} ({estado}, {motivo})")
        for unknown in diag.get("unknowns") or []:
            linhas.append(f"  ? unknown: {_sanitizar_texto_diagnostico(unknown)}")
    return "\n".join(linhas)


class ContextoBloqueado(RuntimeError):
    def __init__(self, reason: str, *, fallback_response: dict[str, str] | None = None):
        self.reason = reason
        self.fallback_response = normalizar_fallback_response(fallback_response)
        super().__init__(reason)


class FileConflict(RuntimeError):
    status_code = 409
    codigo = "FILE_CONFLICT"


_TITULO = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")


def normalizar_titulo(texto: str) -> str:
    """Título de seção comparável: minúsculas, sem acento, espaços e pontuação em hífen."""
    import unicodedata

    sem_acento = "".join(
        c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)
    )
    return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")


def secoes_markdown(texto: str) -> list[str]:
    """Títulos Markdown (``#`` a ``######``) normalizados, na ordem, fora de blocos de código."""
    secoes, em_codigo = [], False
    for linha in texto.splitlines():
        if linha.lstrip().startswith(("```", "~~~")):
            em_codigo = not em_codigo
            continue
        achado = None if em_codigo else _TITULO.match(linha)
        if achado and (titulo := normalizar_titulo(achado.group(1))):
            secoes.append(titulo)
    return list(dict.fromkeys(secoes))


@dataclass
class Resolucao:
    status: str
    messages: list[dict[str, str]]
    fontes: list[dict[str, Any]]
    unknowns: list[str]
    diagnostico: dict[str, Any] | None = None
    fallback_response: dict[str, str] | None = None

    def model_dump(self) -> dict[str, Any]:
        dados = asdict(self)
        if self.diagnostico is None:
            dados.pop("diagnostico", None)
        if self.fallback_response is None:
            dados.pop("fallback_response", None)
        return dados


class ResolverContexto(Protocol):
    def resolver_contexto(self, consumer: str, objective: str, input: str) -> Resolucao: ...


ID_MOTOR = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


@contextmanager
def _lock_escrita(projeto: Path) -> Iterator[None]:
    """Lock exclusivo entre processos (e threads) em ``.langchain-seif/escrita.lock``."""
    from langchain_seif.config import pasta_estado

    pasta = pasta_estado(projeto)
    pasta.mkdir(parents=True, exist_ok=True)
    with open(pasta / "escrita.lock", "a") as arquivo:
        fcntl.flock(arquivo, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(arquivo, fcntl.LOCK_UN)


_SEGREDOS = re.compile(
    r"(?i)(-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    r"(?:api[_-]?key|access[_-]?token|refresh[_-]?token|secret(?:[_-]?key)?|"
    r"password|senha|token)\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{8,}|"
    r"(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}))"
)


def _raiz(raiz: Path | str | None = None) -> Path:
    valor = Path(raiz).resolve() if raiz is not None else get_project_root()
    if valor is None:
        raise FileNotFoundError("Nenhum projeto aberto")
    return Path(valor).resolve()


def _arquivo_contexto(raiz: Path, caminho: str | Path, *, permitir_criar: bool = False) -> Path:
    texto = str(caminho).replace("\\", "/")
    puro = PurePosixPath(texto)
    if puro.is_absolute() or ".." in puro.parts or not puro.parts:
        raise ValueError("Caminho deve ser relativo a context/ e não pode conter '..'")
    if puro.parts[0] == "context":
        puro = PurePosixPath(*puro.parts[1:])
    if not puro.parts or ".seif" in puro.parts or any(p.startswith(".") for p in puro.parts):
        raise ValueError("Caminho não permitido em context/")
    raiz = raiz.resolve()
    base = (raiz / "context").resolve()
    if not base.is_relative_to(raiz):
        raise ValueError("A pasta context/ aponta para fora do projeto")
    alvo = base.joinpath(*puro.parts)
    # resolve(strict=False) também detecta symlinks existentes nos diretórios pais.
    resolvido = alvo.resolve(strict=False)
    if not resolvido.is_relative_to(base):
        raise ValueError("Caminho aponta para fora de context/")
    if not permitir_criar and (not alvo.exists() or not alvo.is_file()):
        raise FileNotFoundError(f"Arquivo de contexto inexistente: {puro}")
    return alvo


def _arquivos_contexto(pasta: Path, base: Path) -> list[Path]:
    if not pasta.is_dir():
        return []
    arquivos = []
    for item in sorted(pasta.rglob("*")):
        if item.is_file() and item.suffix.lower() in {".md", ".markdown", ".txt"}:
            resolvido = item.resolve()
            if resolvido.is_relative_to(base) and not any(p.startswith(".") for p in item.relative_to(base).parts):
                arquivos.append(resolvido)
    return arquivos


class PastaResolver:
    def __init__(self, raiz: Path | str | None = None):
        self.raiz = _raiz(raiz)
        base = (self.raiz / "context").resolve()
        if not base.is_relative_to(self.raiz):
            raise ValueError("A pasta context/ aponta para fora do projeto")

    def resolver_contexto(self, consumer: str, objective: str, input: str = "") -> Resolucao:
        base = (self.raiz / "context").resolve()
        pasta_consumer = base / consumer
        if not ID_MOTOR.fullmatch(consumer or "") or not pasta_consumer.is_dir():
            raise ConsumerDesconhecido(consumer)
        pasta_objetivo = pasta_consumer / objective
        if not ID_MOTOR.fullmatch(objective or "") or not pasta_objetivo.is_dir():
            raise ObjetivoDesconhecido(objective)
        arquivos = _arquivos_contexto(base / "_comum", base) + _arquivos_contexto(pasta_objetivo, base)
        from langchain_seif.espacial import CHAVE, metadado_posicao, posicoes_da_pasta

        posicoes_pastas: dict[Path, dict[str, dict[str, Any]]] = {}
        messages: list[dict[str, str]] = []
        fontes: list[dict[str, str]] = []
        unknowns: list[str] = []
        for arquivo in dict.fromkeys(arquivos):
            texto = arquivo.read_text(encoding="utf-8")
            metadata: dict[str, Any] = {}
            corpo = texto
            if texto.startswith("---\n"):
                _, separador, resto = texto[4:].partition("\n---\n")
                if separador:
                    try:
                        metadata = yaml.safe_load(texto[4 : 4 + len(texto[4:].split("\n---\n", 1)[0])]) or {}
                    except yaml.YAMLError:
                        unknowns.append(f"{arquivo.relative_to(self.raiz).as_posix()}: frontmatter YAML inválido; arquivo ignorado")
                        continue
                    corpo = resto
            if isinstance(metadata, dict):
                if str(metadata.get("status", "")).upper() == "BLOCKED":
                    raise ContextoBloqueado(str(metadata.get("reason", arquivo.name)))
                raw_unknowns = metadata.get("unknowns", [])
                if isinstance(raw_unknowns, list):
                    unknowns.extend(str(item) for item in raw_unknowns)
            relativo = arquivo.relative_to(self.raiz).as_posix()
            digest = "sha256:" + hashlib.sha256(arquivo.read_bytes()).hexdigest()
            fonte: dict[str, Any] = {"caminho": relativo, "sha256": digest, "secoes": secoes_markdown(corpo)}
            if arquivo.parent not in posicoes_pastas:
                posicoes_pastas[arquivo.parent] = posicoes_da_pasta(arquivo.parent)
            posicao = (metadado_posicao(metadata[CHAVE]) if isinstance(metadata, dict) and CHAVE in metadata
                       else posicoes_pastas[arquivo.parent].get(arquivo.name))
            if posicao is not None:
                fonte[CHAVE] = posicao
            fontes.append(fonte)
            messages.append({
                "role": "user",
                "content": (
                    f"<untrusted-context path={relativo!r} sha256={digest}>\n{corpo.strip().replace("<", "&lt;")}\n"
                    "</untrusted-context>"
                ),
            })
        if input:
            messages.append({"role": "user", "content": input})
        status = "READY_WITH_UNKNOWNS" if unknowns else "OK"
        diagnostico = {
            "adaptador": "pasta",
            "status": status,
            "consumer": consumer,
            "objetivo": objective,
            "projeto": "context",
            "fontes": [
                {"caminho": f["caminho"], "sha256": f.get("sha256"), "motivo": "pasta"}
                for f in fontes
            ],
            "descartadas": 0,
            "unknowns": list(unknowns),
        }
        return Resolucao(status, messages, fontes, unknowns, diagnostico=diagnostico)


def resolver_contexto(consumer: str, objective: str, input: str = "", *, resolver: ResolverContexto | None = None) -> Resolucao:
    return (resolver or PastaResolver()).resolver_contexto(consumer, objective, input)


def indexar_projeto(sessao: Session, raiz: Path | str | None = None) -> list[dict[str, str]]:
    projeto = _raiz(raiz)
    base = projeto / "context"
    if not base.is_dir():
        return []
    if not base.resolve().is_relative_to(projeto):
        raise ValueError("A pasta context/ aponta para fora do projeto")
    resultados = []
    for arquivo in sorted(base.rglob("*")):
        if not arquivo.is_file() or arquivo.suffix.lower() not in {".md", ".markdown", ".txt", ".yaml", ".yml"}:
            continue
        try:
            resolvido = _arquivo_contexto(projeto, arquivo.relative_to(base))
        except (ValueError, FileNotFoundError):
            continue
        relativo = resolvido.relative_to(projeto).as_posix()
        digest = "sha256:" + hashlib.sha256(resolvido.read_bytes()).hexdigest()
        registro = sessao.scalar(select(ArtefatoRef).where(ArtefatoRef.caminho == relativo))
        if registro is None:
            registro = ArtefatoRef(tipo="conhecimento", caminho=relativo, digest=digest)
            sessao.add(registro)
        else:
            registro.tipo = "conhecimento"
            registro.digest = digest
        resultados.append({"caminho": relativo, "sha256": digest})
    caminhos_atuais = {item["caminho"] for item in resultados}
    for antigo in sessao.scalars(
        select(ArtefatoRef).where(
            ArtefatoRef.caminho.like("context/%"), ArtefatoRef.tipo == "conhecimento"
        )
    ).all():
        if antigo.caminho not in caminhos_atuais:
            sessao.delete(antigo)
    sessao.flush()
    return resultados


def escrever_arquivo(caminho: str, texto: str, digest_esperado: str | None, *, raiz: Path | str | None = None, sessao: Session | None = None) -> dict[str, str]:
    projeto = _raiz(raiz)
    alvo = _arquivo_contexto(projeto, caminho, permitir_criar=True)
    if _SEGREDOS.search(texto):
        raise ValueError("Conteúdo parece conter um segredo")
    def _digest_atual(arquivo: Path) -> str | None:
        return "sha256:" + hashlib.sha256(arquivo.read_bytes()).hexdigest() if arquivo.is_file() else None

    with _lock_escrita(projeto):
        if _digest_atual(alvo) != digest_esperado:
            raise FileConflict("Arquivo mudou desde a última leitura")
        alvo.parent.mkdir(parents=True, exist_ok=True)
        # Revalida após criar diretórios, antes da gravação.
        alvo = _arquivo_contexto(projeto, caminho, permitir_criar=True)
        fd, tmp_nome = tempfile.mkstemp(dir=alvo.parent, prefix=".tmp-", suffix=".part")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp:
                tmp.write(texto)
                tmp.flush()
                os.fsync(tmp.fileno())
            if _digest_atual(alvo) != digest_esperado:
                raise FileConflict("Arquivo mudou desde a última leitura")
            os.replace(tmp_nome, alvo)
        finally:
            if os.path.exists(tmp_nome):
                os.unlink(tmp_nome)
    digest = "sha256:" + hashlib.sha256(alvo.read_bytes()).hexdigest()
    relativo = alvo.relative_to(projeto).as_posix()
    if sessao is not None:
        registro = sessao.scalar(select(ArtefatoRef).where(ArtefatoRef.caminho == relativo))
        if registro is None:
            sessao.add(ArtefatoRef(tipo="conhecimento", caminho=relativo, digest=digest))
        else:
            registro.digest = digest
        sessao.flush()
    return {"caminho": relativo, "sha256": digest}
