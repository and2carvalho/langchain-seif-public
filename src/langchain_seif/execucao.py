"""Registro de execução ``execucao.json`` (S14a): só referências, nunca conteúdo.

Um registro por execução (o ``thread_id`` de um chat ou de um agente de release) liga as
identidades que já existem: ``release_digest`` ou ``snapshot_digest``, ``policy_digest``, as
tools usadas (nome, ``contrato_digest`` e o pin da fonte), a revisão das funções Python do
cliente (``funcoes_revisao``, informada por ele), o ``trace_ref`` da observabilidade, as
chamadas (``call_id``, tool, estado) e o ``resultado_digest`` (``sha256`` da última resposta).
Mensagens, argumentos e saídas não entram. Custo e impacto ficam em ``extensoes`` sob
``x-<adaptador>``. ``digest`` cobre o registro inteiro; ``verificar_registro`` o confere e,
com o release, confere também o release e os contratos das tools.

Níveis de observação (``langchain-seif.execucao.v1``): cada chamada diz até onde ela foi **observada**
(``nivel``) e o registro diz quem observou (``observado_por``). O nível sai do estado do
envelope e nunca afirma mais do que o observado: ``pendente`` é ``chamada-aceita`` (intenção
gravada, despacho não concluído), ``desconhecido`` é ``iniciada`` (despacho sem desfecho
conhecido), ``ok`` e ``falhou`` são ``terminou``. ``resultado-verificado`` só existe quando
quem monta o registro informa a verificação (``verificadas``), e só para chamada ``ok``;
nada que venha da saída da tool sobe o nível.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langchain_seif.canonico import canonico as _canonico

FORMATO = "langchain-seif.execucao.v1"
CAMPOS = frozenset({
    "formato", "execucao_id", "registrado_em", "release_digest", "snapshot_digest", "policy_digest", "tools",
    "funcoes_revisao", "trace_ref", "chamadas", "resultado_digest", "extensoes", "digest", "observado_por",
})
ESTADOS = frozenset({"pendente", "ok", "falhou", "desconhecido"})
NIVEIS = ("chamada-aceita", "iniciada", "terminou", "resultado-verificado")
NIVEL_DO_ESTADO = {"pendente": "chamada-aceita", "desconhecido": "iniciada", "ok": "terminou", "falhou": "terminou"}
OBSERVADOR_LOCAL = "langchain-seif"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_NAMESPACE = re.compile(r"^x-[a-z0-9][a-z0-9-]{0,62}$")


class RegistroInvalido(ValueError):
    pass


def _sha(dados: bytes) -> str:
    return "sha256:" + hashlib.sha256(dados).hexdigest()


def digest_registro(registro: dict[str, Any]) -> str:
    return _sha(_canonico({k: v for k, v in registro.items() if k != "digest"}))


def _campo(mensagem: Any, nome: str) -> Any:
    return mensagem.get(nome) if isinstance(mensagem, dict) else getattr(mensagem, nome, None)


def _tipo(mensagem: Any) -> str | None:
    tipo = _campo(mensagem, "type")
    return str(tipo) if tipo else None


def _niveis_permitidos(estado: str) -> tuple[str, ...]:
    """Níveis coerentes com o estado: no máximo o derivado dele (mais o verificado, se ``ok``)."""
    teto = NIVEL_DO_ESTADO.get(estado, "chamada-aceita")
    permitidos = NIVEIS[: NIVEIS.index(teto) + 1]
    return (*permitidos, "resultado-verificado") if estado == "ok" else permitidos


def _observador_valido(valor: Any) -> bool:
    return valor == OBSERVADOR_LOCAL or bool(_NAMESPACE.match(str(valor or "")))


def chamadas_das_mensagens(
    mensagens: Iterable[Any], *, verificadas: Iterable[str] = (),
) -> list[dict[str, str]]:
    """``call_id``, tool, estado e nível de cada resposta de tool (o envelope dos provedores).

    ``verificadas``: ``call_id`` cujo resultado quem monta o registro verificou por fora; só
    sobe para ``resultado-verificado`` a chamada ``ok``.
    """
    verificadas = set(verificadas)
    chamadas: list[dict[str, str]] = []
    vistos: set[str] = set()
    for mensagem in mensagens:
        if _tipo(mensagem) != "tool":
            continue
        try:
            envelope = json.loads(str(_campo(mensagem, "content") or ""))
        except ValueError:
            envelope = {}
        call_id = str(envelope.get("call_id") or _campo(mensagem, "tool_call_id") or "")
        if not call_id or call_id in vistos:
            continue
        vistos.add(call_id)
        estado = str(envelope.get("estado") or ("ok" if _campo(mensagem, "status") != "error" else "falhou"))
        estado = estado if estado in ESTADOS else "desconhecido"
        nivel = "resultado-verificado" if estado == "ok" and call_id in verificadas else NIVEL_DO_ESTADO[estado]
        chamadas.append({"call_id": call_id, "tool": str(_campo(mensagem, "name") or ""),
                         "estado": estado, "nivel": nivel})
    return chamadas


def ultima_resposta(mensagens: Iterable[Any]) -> str | None:
    texto = None
    for mensagem in mensagens:
        if _tipo(mensagem) in {"ai", "AIMessage"} and str(_campo(mensagem, "content") or "").strip():
            texto = str(_campo(mensagem, "content"))
    return texto


def montar_registro(
    *, execucao_id: str, mensagens: Iterable[Any], tools: dict[str, dict[str, Any]],
    policy_digest: str | None, release_digest: str | None = None, snapshot_digest: str | None = None,
    funcoes_revisao: str | None = None, trace_ref: str | None = None, resultado: str | None = None,
    extensoes: dict[str, Any] | None = None, agora: datetime | None = None,
    observado_por: str = OBSERVADOR_LOCAL, verificadas: Iterable[str] = (),
) -> dict[str, Any]:
    """Monta o registro. ``tools``: nome → ``{contrato_digest, pin}`` das tools disponíveis.

    ``observado_por``: quem observou as chamadas (``langchain-seif`` ou ``x-<adaptador>`` de
    um destino externo). ``verificadas``: ``call_id`` com resultado verificado por fora.
    """
    if not _ID.match(execucao_id or ""):
        raise RegistroInvalido(f"execucao_id inválido: {execucao_id!r}")
    if release_digest is None and snapshot_digest is None:
        raise RegistroInvalido("o registro precisa de release_digest ou snapshot_digest")
    for namespace in extensoes or {}:
        if not _NAMESPACE.match(namespace):
            raise RegistroInvalido(f"extensão fora de um namespace x-<adaptador>: {namespace}")
    if not _observador_valido(observado_por):
        raise RegistroInvalido(f"observado_por deve ser {OBSERVADOR_LOCAL} ou x-<adaptador>: {observado_por!r}")
    mensagens = list(mensagens)
    chamadas = chamadas_das_mensagens(mensagens, verificadas=verificadas)
    usadas = sorted({c["tool"] for c in chamadas if c["tool"]})
    resposta = resultado if resultado is not None else ultima_resposta(mensagens)
    registro = {
        "formato": FORMATO, "execucao_id": execucao_id,
        "registrado_em": (agora or datetime.now(UTC)).isoformat(timespec="seconds"),
        "release_digest": release_digest, "snapshot_digest": snapshot_digest, "policy_digest": policy_digest,
        "tools": [{"nome": nome, "contrato_digest": (tools.get(nome) or {}).get("contrato_digest"),
                   "pin": (tools.get(nome) or {}).get("pin")} for nome in usadas],
        "funcoes_revisao": funcoes_revisao, "trace_ref": trace_ref, "observado_por": observado_por,
        "chamadas": chamadas,
        "resultado_digest": _sha(resposta.encode("utf-8")) if resposta is not None else None,
        "extensoes": dict(sorted((extensoes or {}).items())),
    }
    registro["digest"] = digest_registro(registro)
    return registro


def gravar_registro(registro: dict[str, Any], raiz: Path) -> Path:
    """``<raiz>/.langchain-seif/execucoes/<execucao_id>.json``, gravado de forma atômica."""
    if not _ID.match(str(registro.get("execucao_id") or "")):
        raise RegistroInvalido("execucao_id inválido")
    from langchain_seif.config import pasta_estado

    pasta = pasta_estado(raiz) / "execucoes"
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"{registro['execucao_id']}.json"
    fd, temporario = tempfile.mkstemp(dir=pasta, prefix=".exec-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as saida:
            saida.write(json.dumps(registro, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        os.replace(temporario, destino)
    finally:
        if os.path.exists(temporario):
            os.unlink(temporario)
    return destino


def verificar_registro(registro: dict[str, Any], *, release: Any = None) -> list[str]:
    """Problemas do registro (lista vazia se confere). ``release``: um ``ReleaseCarregado``."""
    problemas = []
    formato = registro.get("formato")
    if formato != FORMATO:
        problemas.append(f"formato diferente de {FORMATO}")
    extras = sorted(set(registro) - CAMPOS)
    if extras:
        problemas.append(f"campos fora do formato (o registro não guarda conteúdo): {extras}")
    if registro.get("digest") != digest_registro(registro):
        problemas.append("digest não confere")
    if not _observador_valido(registro.get("observado_por")):
        problemas.append("observado_por ausente ou fora de langchain-seif e x-<adaptador>")
    chaves = {"call_id", "tool", "estado", "nivel"}
    for chamada in registro.get("chamadas") or []:
        if set(chamada) != chaves or chamada.get("estado") not in ESTADOS:
            problemas.append(f"chamada malformada: {chamada.get('call_id')}")
        elif chamada.get("nivel") not in _niveis_permitidos(chamada["estado"]):
            problemas.append(f"nível {chamada.get('nivel')!r} afirma mais do que o estado "
                             f"{chamada['estado']!r} de {chamada.get('call_id')}")
    usadas = {c.get("tool") for c in registro.get("chamadas") or []}
    if usadas - {t.get("nome") for t in registro.get("tools") or []}:
        problemas.append("chamada de tool que não está em tools")
    if release is not None:
        if registro.get("release_digest") != release.manifesto.digest:
            problemas.append("release_digest não é o do release informado")
        if registro.get("policy_digest") != release.manifesto.policy_digest:
            problemas.append("policy_digest não é o do release informado")
        contratos = release.contratos_das_tools()
        for tool in registro.get("tools") or []:
            if tool.get("nome") not in contratos:
                problemas.append(f"tool fora do release: {tool.get('nome')}")
            elif contratos[tool["nome"]]["contrato_digest"] != tool.get("contrato_digest"):
                problemas.append(f"contrato_digest de {tool['nome']} difere do release")
    return problemas


# --- Leitura (rotas ``/api/execucoes``): só lê, não cria a pasta nem grava nada --------------------

LIMITE_REGISTRO_BYTES = 2_000_000
LIMITE_LISTA = 200


def id_de_execucao_valido(execucao_id: str) -> bool:
    return bool(_ID.match(execucao_id or ""))


def _ler_arquivo(arquivo: Path) -> dict[str, Any]:
    """Registro do arquivo; ``RegistroInvalido`` se for link, grande demais ou não for um objeto JSON."""
    if arquivo.is_symlink() or not arquivo.is_file():
        raise RegistroInvalido("não é um arquivo regular")
    if arquivo.stat().st_size > LIMITE_REGISTRO_BYTES:
        raise RegistroInvalido("registro maior que o limite")
    from langchain_seif.canonico import ler_json

    try:
        dados = ler_json(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RegistroInvalido(f"ilegível: {exc}") from exc
    if not isinstance(dados, dict):
        raise RegistroInvalido("não é um objeto")
    return dados


def _integro(registro: dict[str, Any]) -> bool:
    try:
        return registro.get("digest") == digest_registro(registro)
    except (ValueError, TypeError):
        return False


def ler_registro(raiz: Path, execucao_id: str) -> dict[str, Any] | None:
    """O registro ``<raiz>/.langchain-seif/execucoes/<id>.json`` como está no disco, ou ``None`` se não existe."""
    if not id_de_execucao_valido(execucao_id):
        return None
    from langchain_seif.config import pasta_estado

    arquivo = pasta_estado(raiz) / "execucoes" / f"{execucao_id}.json"
    if not arquivo.is_file() and not arquivo.is_symlink():
        return None
    return _ler_arquivo(arquivo)


def listar_registros(raiz: Path, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """Resumos dos registros (mais recentes primeiro). Arquivo ilegível vira ``unknowns`` ``EXECUCAO_ILEGIVEL``."""
    from langchain_seif.config import pasta_estado
    from langchain_seif.desconhecidos import Desconhecidos

    pasta = pasta_estado(raiz) / "execucoes"
    unknowns = Desconhecidos()
    resumos: list[dict[str, Any]] = []
    arquivos = sorted(pasta.glob("*.json")) if pasta.is_dir() and not pasta.is_symlink() else []
    for arquivo in arquivos:
        try:
            registro = _ler_arquivo(arquivo)
        except RegistroInvalido as exc:
            unknowns.add("EXECUCAO_ILEGIVEL", f"{arquivo.name}: {exc}")
            continue
        resumos.append({
            "execucao_id": registro.get("execucao_id"), "registrado_em": registro.get("registrado_em"),
            "release_digest": registro.get("release_digest"), "snapshot_digest": registro.get("snapshot_digest"),
            "policy_digest": registro.get("policy_digest"), "observado_por": registro.get("observado_por"),
            "chamadas": len(registro.get("chamadas") or []), "digest": registro.get("digest"),
            "integro": _integro(registro),
        })
    resumos.sort(key=lambda r: (str(r["registrado_em"] or ""), str(r["execucao_id"] or "")), reverse=True)
    return {"itens": resumos[offset:offset + limit], "total": len(resumos), "limit": limit, "offset": offset,
            "unknowns": unknowns.v2()}
