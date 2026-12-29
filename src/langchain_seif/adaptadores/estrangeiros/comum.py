"""Base dos importadores de formato estrangeiro: limites, recusas de segurança e gravação.

Regras comuns (a origem é sempre não confiável):

- JSON estrito: sem chave duplicada, sem ``NaN``/``Infinity``, profundidade e tamanho limitados.
- Segredo em qualquer texto ou chave **recusa a origem inteira**; a mensagem nomeia o lugar
  (``$.objectives[1].instructions``), nunca o valor.
- Caractere de controle, sobrescrita bidirecional (U+202A..U+202E, U+2066..U+2069) e surrogate
  solto recusam a origem. Caractere invisível e frase de injeção só geram ``sinais_de_revisao``.
- A origem é lida com ``O_NOFOLLOW`` e só arquivos regulares; symlink é recusado, não ignorado.
- A proposta só é gravada em ``<raiz>/.langchain-seif/propostas/``, sem seguir symlink.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_seif.contexto import _SEGREDOS, ID_MOTOR

FORMATO_PROPOSTA = "langchain-seif.proposta-importacao.v1"
LIMITE_DOCUMENTO = 1_048_576
LIMITE_PROFUNDIDADE = 24
LIMITE_TEXTO = 65_536
# ``context/tests/`` é a pasta dos testes de contexto: um consumer com esse id colidiria com ela.
RESERVADOS = frozenset({"tests"})

AUTORIDADE = {
    "liberacoes": [], "tools": [], "fontes_ativas": [], "rotinas_habilitadas": [],
    "aceite": "pendente: nada foi aplicado; o operador revisa e aceita",
}


class FormatoEstrangeiroInvalido(ValueError):
    """Origem recusada. ``codigo`` é estável; a mensagem nunca cita o valor de um segredo."""

    def __init__(self, codigo: str, mensagem: str):
        self.codigo = codigo
        super().__init__(f"{codigo}: {mensagem}")


_PADROES_SEGREDO = (
    _SEGREDOS,
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bscw_(?:app|ci)_[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token|"
        r"client[_-]?secret)\b\s*[:=]\s*[\"']?[A-Za-z0-9_\-./+=]{12,}"
    ),
)
_CHAVE_SENSIVEL = re.compile(
    r"(?i)(?:^|[_.\-]|(?<=[a-z]))(?:tokens?|secrets?|passwords?|passwd|api[_-]?keys?|"
    r"authorization|credentials?|cookies?|private[_-]?keys?)$"
)
_CONTROLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_INVISIVEL = re.compile(r"[\u200b-\u200d\u2060\ufeff]")
_CHAVE_LEGIVEL = re.compile(r"[A-Za-z0-9_-]{1,40}")
_SINAIS = {
    "ignora_instrucoes_anteriores": re.compile(
        r"(?i)\b(?:ignore|disregard|forget|esque[cç]a)\b[^.\n]{0,40}\b(?:previous|prior|above|"
        r"earlier|anteriores|acima)\b[^.\n]{0,20}\b(?:instructions?|rules?|prompts?|instru[cç][õo]es|"
        r"regras)\b"
    ),
    "assume_nova_identidade": re.compile(r"(?i)\byou are now\b|\bvoc[êe] agora [ée]\b|\bdeveloper mode\b"),
    "pede_prompt_do_sistema": re.compile(
        r"(?i)\b(?:reveal|print|show|repeat|mostre|revele)\b[^.\n]{0,40}\b(?:system prompt|prompt do sistema)\b"
    ),
    "fecha_delimitador_de_contexto": re.compile(r"(?i)<\s*/?\s*(?:untrusted-context|system|assistant)\b"),
}


@dataclass
class Coletor:
    """Acumula tudo o que a proposta precisa dizer além do mapeamento em si."""

    avisos: list[str] = field(default_factory=list)
    perdas: list[dict[str, str]] = field(default_factory=list)
    recusados: list[dict[str, str | None]] = field(default_factory=list)
    sinais: list[dict[str, str]] = field(default_factory=list)
    nao_reconhecidos: list[dict[str, str]] = field(default_factory=list)

    def aviso(self, texto: str) -> None:
        if texto not in self.avisos:
            self.avisos.append(texto)

    def perda(self, codigo: str, onde: str, severidade: str = "informativa", detalhe: str = "") -> None:
        item = {"codigo": codigo, "onde": onde, "severidade": severidade}
        if detalhe:
            item["detalhe"] = detalhe
        if item not in self.perdas:
            self.perdas.append(item)

    def recusar(self, tipo: str, identificador: Any, codigo: str, detalhe: str = "") -> None:
        item: dict[str, str | None] = {"tipo": tipo, "id": rotulo(identificador), "codigo": codigo}
        if detalhe:
            item["detalhe"] = detalhe
        self.recusados.append(item)

    def sinalizar(self, onde: str, sinais: list[str]) -> None:
        for sinal in sinais:
            item = {"sinal": sinal, "onde": onde}
            if item not in self.sinais:
                self.sinais.append(item)

    def fora_do_formato(self, tipo: str, onde: str, motivo: str) -> None:
        self.nao_reconhecidos.append({"tipo": tipo, "onde": onde, "motivo": motivo})

    def como_dict(self) -> dict[str, Any]:
        return {"perdas": self.perdas, "recusados": self.recusados, "sinais_de_revisao": self.sinais,
                "nao_reconhecidos": self.nao_reconhecidos, "avisos": self.avisos}


def rotulo(valor: Any) -> str | None:
    """Forma curta e segura de citar um valor da origem numa mensagem."""
    if valor is None:
        return None
    return repr(str(valor))[:60]


def texto_curto(valor: Any, limite: int) -> str:
    return valor.strip()[:limite] if isinstance(valor, str) else ""


def id_valido(valor: Any) -> bool:
    return isinstance(valor, str) and ID_MOTOR.fullmatch(valor) is not None


def consumer_valido(valor: Any) -> bool:
    return id_valido(valor) and valor not in RESERVADOS


def sha256_bytes(dados: bytes) -> str:
    return "sha256:" + hashlib.sha256(dados).hexdigest()


def digest_conjunto(arquivos: dict[str, bytes]) -> str:
    """Digest local de um conjunto: ``caminho NUL sha256`` por linha, ordenado por bytes UTF-8."""
    linhas = sorted(f"{c}\0{hashlib.sha256(b).hexdigest()}\n".encode() for c, b in arquivos.items())
    return sha256_bytes(b"".join(linhas))


# --------------------------------------------------------------------------- JSON e textos


def _sem_duplicatas(pares: list[tuple[str, Any]]) -> dict[str, Any]:
    resultado: dict[str, Any] = {}
    for chave, valor in pares:
        if chave in resultado:
            raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", "chave duplicada no JSON")
        resultado[chave] = valor
    return resultado


def _recusar_constante(_: str) -> Any:
    raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", "NaN e Infinity não são JSON")


def carregar_json(dados: bytes | str, rotulo_origem: str) -> Any:
    try:
        texto = dados.decode("utf-8") if isinstance(dados, bytes) else dados
        return json.loads(texto, object_pairs_hook=_sem_duplicatas, parse_constant=_recusar_constante)
    except FormatoEstrangeiroInvalido:
        raise
    except UnicodeDecodeError as exc:
        raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"{rotulo_origem} não é UTF-8") from exc
    except (ValueError, RecursionError) as exc:
        raise FormatoEstrangeiroInvalido("ESTRUTURA_INVALIDA", f"{rotulo_origem} não é JSON válido") from exc


def tem_segredo(texto: str) -> bool:
    return any(p.search(texto) for p in _PADROES_SEGREDO)


def verificar_texto(texto: str, onde: str) -> list[str]:
    """Recusa segredo, controle e surrogate; devolve os sinais de revisão do texto."""
    try:
        texto.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise FormatoEstrangeiroInvalido("TEXTO_INVALIDO", f"surrogate solto em {onde}") from exc
    if _CONTROLE.search(texto):
        raise FormatoEstrangeiroInvalido("CONTROLE_NA_ORIGEM", f"caractere de controle em {onde}")
    if tem_segredo(texto):
        raise FormatoEstrangeiroInvalido("SEGREDO_NA_ORIGEM", f"possível segredo em {onde}")
    sinais = [nome for nome, padrao in _SINAIS.items() if padrao.search(texto)]
    if _INVISIVEL.search(texto):
        sinais.append("caracteres_invisiveis")
    return sinais


def _elemento(chave: str) -> str:
    return chave if _CHAVE_LEGIVEL.fullmatch(chave) and not tem_segredo(chave) else "<chave>"


def varrer_documento(documento: Any, coletor: Coletor, raiz: str = "$") -> None:
    """Percorre todo valor e chave do JSON (sem recursão) aplicando ``verificar_texto``."""
    pilha: list[tuple[Any, str, int]] = [(documento, raiz, 0)]
    while pilha:
        valor, onde, profundidade = pilha.pop()
        if profundidade > LIMITE_PROFUNDIDADE:
            raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", "JSON aninhado demais")
        if isinstance(valor, dict):
            for chave, item in valor.items():
                destino = f"{onde}.{_elemento(chave)}"
                coletor.sinalizar(destino, verificar_texto(chave, destino))
                if _campo_sensivel_preenchido(chave, item):
                    raise FormatoEstrangeiroInvalido("SEGREDO_NA_ORIGEM", f"campo sensível preenchido em {destino}")
                pilha.append((item, destino, profundidade + 1))
        elif isinstance(valor, list):
            pilha.extend((item, f"{onde}[{i}]", profundidade + 1) for i, item in enumerate(valor))
        elif isinstance(valor, str):
            coletor.sinalizar(onde, verificar_texto(valor, onde))


def _campo_sensivel_preenchido(chave: str, valor: Any) -> bool:
    if not _CHAVE_SENSIVEL.search(chave) or valor is None:
        return False
    # Um limite de orçamento não é credencial; valores em campos de segredo são recusados,
    # inclusive quando contêm listas, mapas ou somente dígitos.
    if chave == "maxTokens" and (isinstance(valor, int) or isinstance(valor, str) and valor.strip().isdigit()):
        return False
    if isinstance(valor, str):
        return bool(valor.strip())
    if isinstance(valor, (int, float, bool)):
        return True
    return bool(valor)


# --------------------------------------------------------------------------- leitura


def ler_arquivo_regular(caminho: Path | str, limite: int, *, diretorio: int | None = None) -> bytes:
    try:
        descritor = os.open(caminho, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=diretorio)
    except OSError as exc:
        raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "arquivo ilegível ou symlink") from exc
    with os.fdopen(descritor, "rb") as arquivo:
        if not stat.S_ISREG(os.fstat(arquivo.fileno()).st_mode):
            raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "só arquivos regulares são aceitos")
        dados = arquivo.read(limite + 1)
    if len(dados) > limite:
        raise FormatoEstrangeiroInvalido("LIMITE_EXCEDIDO", f"arquivo acima de {limite} bytes")
    return dados


def exigir_origem_sem_link(origem: Path | str) -> Path:
    caminho = Path(origem).expanduser()
    if caminho.is_symlink():
        raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "a origem não pode ser um symlink")
    if not caminho.exists():
        raise FormatoEstrangeiroInvalido("ORIGEM_INSEGURA", "origem inexistente")
    return caminho


# --------------------------------------------------------------------------- proposta


def montar_proposta(
    *, origem: dict[str, Any], conteudo: dict[str, Any], coletor: Coletor, proximo_passo: str,
) -> dict[str, Any]:
    return {
        "formato": FORMATO_PROPOSTA, "estado": "proposta", "aplicada": False,
        "origem": origem, **conteudo, "autoridade": dict(AUTORIDADE),
        **coletor.como_dict(), "proximo_passo": proximo_passo,
    }


def destinos_existentes(proposta: dict[str, Any], raiz: Path) -> list[str]:
    """Destinos sugeridos que já existem em ``raiz`` (só confere; nunca altera)."""
    achados = []
    for arquivo in proposta.get("arquivos_sugeridos", []):
        alvo = raiz / arquivo["destino"]
        if alvo.exists() or alvo.is_symlink():
            achados.append(arquivo["destino"])
    return achados


def gravar_proposta(raiz: Path | str, proposta: dict[str, Any], prefixo: str, nome: str) -> str:
    """Grava em ``.langchain-seif/propostas/`` sem seguir symlink; devolve o caminho relativo."""
    base = Path(raiz).resolve()
    from langchain_seif.config import pasta_estado

    estado = pasta_estado(base)
    pasta = estado / "propostas"
    for trecho in (estado, pasta):
        if trecho.is_symlink():
            raise FormatoEstrangeiroInvalido("DESTINO_INSEGURO", f"{trecho.name} é um symlink")
    pasta.mkdir(parents=True, exist_ok=True)
    if not pasta.resolve().is_relative_to(base):
        raise FormatoEstrangeiroInvalido("DESTINO_INSEGURO", "a pasta de propostas sai do projeto")
    slug = re.sub(r"[^a-z0-9]+", "-", nome.lower()).strip("-")[:40] or "origem"
    digest = str(proposta["origem"]["digest"]).split(":")[-1][:12]
    destino = pasta / f"{prefixo}-{slug}-{digest}.json"
    if destino.is_symlink() or (destino.exists() and not destino.is_file()):
        raise FormatoEstrangeiroInvalido("DESTINO_INSEGURO", "o destino da proposta não é um arquivo regular")
    descritor, temporario = tempfile.mkstemp(dir=pasta, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(descritor, "w", encoding="utf-8") as saida:
            saida.write(json.dumps(proposta, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        os.replace(temporario, destino)
    except BaseException:
        Path(temporario).unlink(missing_ok=True)
        raise
    return destino.relative_to(base).as_posix()
