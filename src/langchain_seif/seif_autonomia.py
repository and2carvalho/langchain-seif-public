"""Autonomia entre agentes LangChain via MCP do SEIF (relay) e squad governado.

Conecta agentes LangChain ao servidor MCP oficial do ``seif`` (``seif mcp serve``)
para descoberta de peers e handoff pelo relay, e aos verbos de ``squad`` sob um
charter delegado previamente por um humano. Quando o binário ``seif`` expuser
``squad_propose``/``squad_create`` via MCP, essas tools são chamadas pelo mesmo
cliente MCP; caso contrário, são delegadas aos verbos oficiais
``seif squad propose`` / ``seif squad create`` — nunca escrevendo em ``.seif/``.

Invariantes:
- Escopo explícito por workspace/tenant, ``executor_id``, ``charter_id``, ``role``
  e allowlist obrigatória ``peers_permitidos`` (fail-closed: sem allow-all padrão).
- ``tenant_id`` identifica o tenant no escopo local e nos resultados; o isolamento
  físico do relay depende de ``workspace`` (e ``seif_home`` quando isolado).
- Tentativa de usar outro ``executor_id``, ``charter_id``, peer fora da política,
  ``objective_file`` fora do workspace, ``note_path`` em ``.seif/`` ou argumento com
  injeção de flag falha fechado (recusa explícita).
- ``relay_close`` nunca expõe ``force=True`` ao agente.
- Nenhuma tool concede, delega, revoga ou amplia autoridade (charter/papel/policy).
- Ambiente mínimo para subprocessos (allowlist): nunca repassa segredos do processo pai.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastmcp import Client as FastMCPClient
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import FastMCPError
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from langchain_seif.config import get_settings

RELAY_TOOLS_MCP = (
    "relay_peers",
    "relay_assignments",
    "relay_claim",
    "relay_close",
    "relay_inbox_send",
    "relay_inbox_mine",
)
SQUAD_TOOLS_MCP_OPCIONAIS = ("squad_propose", "squad_create")
KINDS_PERMITIDOS = frozenset({"NOTE", "VERDICT"})
MAX_BODY_CHARS = 16_384

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_CAMINHO_HOST_RES = (
    re.compile(r"file:///[^\s'\",;:)>\]]+"),
    re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:\\[^\s'\",;:)>\]]+"),
    re.compile(r"(?<![A-Za-z0-9_])~/[^\s'\",;:)>\]]+"),
    re.compile(r"/(?:Users|home|Volumes|private|tmp|var|opt|etc)/[^\s'\",;:)>\]]+"),
)
_SEGREDO_RE = re.compile(r"(?i)(bearer\s+[A-Za-z0-9._-]+|sk-[A-Za-z0-9_-]{8,})")
_PASTAS_SENSIVEIS = frozenset({".seif", ".seif-lite"})


class ErroAutonomiaSeif(RuntimeError):
    """Recusa ou indisponibilidade ao acionar relay/squad no SEIF."""


def _sanitizar_texto(texto: str, limite: int = 400) -> str:
    limpo = " ".join((texto or "").strip().splitlines())
    for padrao in _CAMINHO_HOST_RES:
        limpo = padrao.sub("<caminho>", limpo)
    limpo = _SEGREDO_RE.sub("<segredo>", limpo)
    return limpo[:limite]


def _sanitizar_valor(valor: Any) -> Any:
    if isinstance(valor, str):
        for padrao in _CAMINHO_HOST_RES:
            valor = padrao.sub("<caminho>", valor)
        return _SEGREDO_RE.sub("<segredo>", valor)
    if isinstance(valor, list):
        return [_sanitizar_valor(v) for v in valor]
    if isinstance(valor, dict):
        return {
            k: ("<caminho>" if k == "path" else _sanitizar_valor(v))
            for k, v in valor.items()
        }
    return valor


def _validar_id(valor: str, nome: str) -> str:
    limpo = (valor or "").strip()
    if not _ID_RE.match(limpo):
        raise ErroAutonomiaSeif(f"Recusado: {nome} inválido.")
    return limpo


def _extrair_texto_resultado_mcp(resultado: Any) -> str:
    """Converte resposta do ``fastmcp.Client.call_tool`` para texto."""
    blocos = getattr(resultado, "content", None)
    if isinstance(blocos, list):
        textos = [
            getattr(b, "text", None)
            for b in blocos
            if getattr(b, "text", None) is not None
        ]
        if textos:
            return "\n".join(textos)
    data = getattr(resultado, "data", None)
    if data is not None:
        return json.dumps(data, ensure_ascii=False)
    if isinstance(resultado, (dict, list)):
        return json.dumps(resultado, ensure_ascii=False)
    return "" if resultado is None else str(resultado)


def _decodificar_json(texto: str) -> Any:
    try:
        return json.loads(texto)
    except (TypeError, ValueError):
        return {"raw": _sanitizar_texto(texto, limite=800)}


def _peer_id_de_item(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("executor_id") or item.get("peer_id") or item.get("id") or "").strip()
    if isinstance(item, str):
        return item.strip()
    return ""


def _contem_pasta_sensivel(relativo: Path) -> bool:
    return any(parte.lower() in _PASTAS_SENSIVEIS for parte in relativo.parts)


@dataclass(frozen=True)
class EscopoAutonomiaSeif:
    """Escopo explícito de tenant e charter para um agente autônomo."""

    workspace: Path
    tenant_id: str
    executor_id: str
    charter_id: str
    role: str
    peers_permitidos: frozenset[str]
    seif_bin: str | None = None
    seif_home: Path | None = None
    timeout_s: float = 20.0

    def __post_init__(self) -> None:
        ws = Path(self.workspace).expanduser().resolve()
        if not ws.is_dir():
            raise ErroAutonomiaSeif("Workspace do tenant inexistente ou não é diretório.")
        object.__setattr__(self, "workspace", ws)
        for campo in ("tenant_id", "executor_id", "charter_id", "role"):
            object.__setattr__(self, campo, _validar_id(getattr(self, campo), campo))
        if self.peers_permitidos is None:
            raise ErroAutonomiaSeif("peers_permitidos é obrigatório (fail-closed).")
        peers_validos = frozenset(_validar_id(p, "peer_id") for p in self.peers_permitidos)
        object.__setattr__(self, "peers_permitidos", peers_validos)
        if self.seif_home is not None:
            home = Path(self.seif_home).expanduser().resolve()
            object.__setattr__(self, "seif_home", home)

    def binario(self) -> str:
        return (self.seif_bin or get_settings().SEIF_BIN or "seif").strip()

    def ambiente(self) -> dict[str, str]:
        """Ambiente mínimo por allowlist: nunca repassa segredos do processo pai."""
        env: dict[str, str] = {}
        path_val = os.environ.get("PATH", "")
        if path_val:
            env["PATH"] = path_val
        if self.seif_home is not None:
            env["HOME"] = str(self.seif_home)
            env["SEIF_HOME"] = str(self.seif_home / ".seif")
        else:
            home_env = os.environ.get("HOME", "")
            if home_env:
                env["HOME"] = home_env
            seif_home_env = os.environ.get("SEIF_HOME", "")
            if seif_home_env:
                env["SEIF_HOME"] = seif_home_env
        node = get_settings().SEIF_NODE
        if node:
            env["SEIF_NODE"] = node
        env["SEIF_EXECUTOR_ID"] = self.executor_id
        env["SEIF_ROLE"] = self.role
        env["SEIF_NO_UPDATE_CHECK"] = "1"
        return env

    def peer_autorizado(self, peer_id: str) -> bool:
        limpo = (peer_id or "").strip()
        return bool(limpo) and limpo in self.peers_permitidos

    def filtrar_peers(self, dados: Any) -> Any:
        if isinstance(dados, dict) and isinstance(dados.get("peers"), list):
            filtrados = []
            ocultos = 0
            for item in dados["peers"]:
                pid = _peer_id_de_item(item)
                if pid == self.executor_id or self.peer_autorizado(pid):
                    filtrados.append(item)
                else:
                    ocultos += 1
            return {**dados, "peers": filtrados, "out_of_policy": "UNKNOWN" if ocultos else None}
        if isinstance(dados, list):
            filtrados = []
            ocultos = 0
            for item in dados:
                pid = _peer_id_de_item(item)
                if pid == self.executor_id or self.peer_autorizado(pid):
                    filtrados.append(item)
                else:
                    ocultos += 1
            return {"peers": filtrados, "out_of_policy": "UNKNOWN" if ocultos else None}
        return {"peers": [], "out_of_policy": "UNKNOWN", "motivo": "UNKNOWN: formato inesperado de relay_peers."}

    def filtrar_assignments(self, dados: Any) -> Any:
        if isinstance(dados, dict) and isinstance(dados.get("assignments"), list):
            permitidos = []
            ocultos = 0
            for item in dados["assignments"]:
                eid = item.get("executor_id") if isinstance(item, dict) else None
                if isinstance(eid, str) and (eid == self.executor_id or self.peer_autorizado(eid)):
                    permitidos.append(item)
                else:
                    ocultos += 1
            return {**dados, "assignments": permitidos, "out_of_policy": "UNKNOWN" if ocultos else None}
        return {"assignments": [], "out_of_policy": "UNKNOWN", "motivo": "UNKNOWN: formato inesperado de relay_assignments."}

    def filtrar_inbox(self, dados: Any) -> Any:
        if isinstance(dados, dict) and isinstance(dados.get("notes"), list):
            permitidas = []
            ocultas = 0
            for nota in dados["notes"]:
                remetente = nota.get("from") if isinstance(nota, dict) else None
                if isinstance(remetente, str) and (remetente == self.executor_id or self.peer_autorizado(remetente)):
                    permitidas.append(nota)
                else:
                    ocultas += 1
            return {**dados, "notes": permitidas, "out_of_policy": "UNKNOWN" if ocultas else None}
        return {"notes": [], "out_of_policy": "UNKNOWN", "motivo": "UNKNOWN: formato inesperado de relay_inbox_mine."}

    def validar_executor(self, executor_id: str | None) -> str:
        if executor_id is not None and executor_id.strip() and executor_id.strip() != self.executor_id:
            raise ErroAutonomiaSeif(
                "Recusado: executor_id divergente do escopo autorizado do agente."
            )
        return self.executor_id

    def validar_charter(self, charter_id: str | None) -> str:
        if charter_id is not None and charter_id.strip() and charter_id.strip() != self.charter_id:
            raise ErroAutonomiaSeif(
                "Recusado: charter_id divergente do charter delegado ao agente."
            )
        return self.charter_id

    def resolver_note_path(self, note_path: str) -> Path:
        bruto = Path(note_path)
        alvo = bruto.resolve() if bruto.is_absolute() else (self.workspace / bruto).resolve()
        if not alvo.is_relative_to(self.workspace):
            raise ErroAutonomiaSeif("Recusado: note_path fora do workspace do tenant.")
        rel = alvo.relative_to(self.workspace)
        if _contem_pasta_sensivel(rel):
            raise ErroAutonomiaSeif("Recusado: note_path em diretório protegido (.seif).")
        if not alvo.is_file():
            raise ErroAutonomiaSeif("Recusado: note_path inexistente.")
        return alvo

    def resolver_objective_file(self, objective_file: str) -> str:
        bruto = Path(objective_file)
        if bruto.is_absolute() or ".." in bruto.parts or not objective_file.strip():
            raise ErroAutonomiaSeif("Recusado: objective_file deve ser relativo ao workspace.")
        alvo = (self.workspace / bruto).resolve()
        if not alvo.is_relative_to(self.workspace):
            raise ErroAutonomiaSeif("Recusado: objective_file fora do workspace do tenant.")
        rel = alvo.relative_to(self.workspace)
        if _contem_pasta_sensivel(rel):
            raise ErroAutonomiaSeif("Recusado: objective_file em diretório protegido (.seif).")
        if not alvo.is_file():
            raise ErroAutonomiaSeif("Recusado: objective_file inexistente.")
        return rel.as_posix()


class SeifAutonomiaClient:
    """Cliente fino para ``seif mcp serve`` (relay e squad MCP) + fallback CLI oficial para squad."""

    def __init__(self, escopo: EscopoAutonomiaSeif) -> None:
        self.escopo = escopo
        self._mcp_tools_cache: frozenset[str] | None = None

    def _erro(
        self,
        tool: str,
        motivo: str,
        *,
        status: str,
        code: str | None = None,
        via: str | None = None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": False,
            "status": status,
            "recusado": status == "recusado",
            "tool": tool,
            "tenant": self.escopo.tenant_id,
            "motivo": _sanitizar_texto(motivo),
        }
        if code:
            out["code"] = _sanitizar_texto(code, limite=80)
        if via:
            out["via"] = via
        return out

    def _transport(self) -> StdioTransport:
        return StdioTransport(
            command=self.escopo.binario(),
            args=["mcp", "serve"],
            env=self.escopo.ambiente(),
            cwd=str(self.escopo.workspace),
            keep_alive=False,
        )

    async def _listar_tools_mcp_async(self) -> frozenset[str]:
        async with FastMCPClient(self._transport()) as client:
            tools = await client.list_tools(cache_mode="bypass")
            return frozenset(t.name for t in tools)

    async def _chamar_mcp_async(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with FastMCPClient(self._transport()) as client:
            res = await asyncio.wait_for(
                client.call_tool(name, arguments, raise_on_error=False),
                timeout=self.escopo.timeout_s,
            )
            texto = _extrair_texto_resultado_mcp(res)
            if bool(getattr(res, "is_error", False)):
                return self._erro(name, texto, status="recusado", via="mcp")
            decodificado = _decodificar_json(texto)
            if isinstance(decodificado, dict) and decodificado.get("ok") is False:
                code = decodificado.get("code")
                motivo = (
                    decodificado.get("error")
                    or decodificado.get("motivo")
                    or code
                    or "recusado pelo SEIF"
                )
                return self._erro(
                    name,
                    str(motivo),
                    status="recusado",
                    code=str(code) if code else None,
                    via="mcp",
                )
            return {
                "ok": True,
                "status": "ok",
                "tool": name,
                "tenant": self.escopo.tenant_id,
                "via": "mcp",
                "resultado": _sanitizar_valor(decodificado),
            }

    def listar_tools_mcp(self) -> frozenset[str]:
        if self._mcp_tools_cache is None:
            self._mcp_tools_cache = asyncio.run(
                asyncio.wait_for(self._listar_tools_mcp_async(), timeout=self.escopo.timeout_s)
            )
        return self._mcp_tools_cache

    def chamar_mcp(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        permitidas = set(RELAY_TOOLS_MCP) | set(SQUAD_TOOLS_MCP_OPCIONAIS)
        if name not in permitidas:
            return self._erro(
                name,
                "UNKNOWN: tool fora da lista permitida de autonomia.",
                status="recusado",
            )
        try:
            return asyncio.run(self._chamar_mcp_async(name, arguments or {}))
        except (OSError, TimeoutError, FastMCPError) as exc:
            return self._erro(name, f"{type(exc).__name__}: {exc}", status="indisponivel")
        except (RuntimeError, ValueError) as exc:
            return self._erro(name, f"{type(exc).__name__}: {exc}", status="erro")

    def _executar_cli_squad(self, subargs: list[str], acao: str) -> dict[str, Any]:
        comando = [
            self.escopo.binario(),
            "squad",
            *subargs,
            "--json",
            "--workspace",
            str(self.escopo.workspace),
        ]
        try:
            proc = subprocess.run(
                comando,
                shell=False,
                capture_output=True,
                text=True,
                timeout=self.escopo.timeout_s,
                env=self.escopo.ambiente(),
                cwd=self.escopo.workspace,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return self._erro(acao, f"{type(exc).__name__}: {exc}", status="indisponivel")
        if proc.returncode != 0:
            bruto = (proc.stderr or proc.stdout or "recusado pelo SEIF").strip()
            return self._erro(acao, bruto, status="recusado")
        return {
            "ok": True,
            "status": "ok",
            "tool": acao,
            "tenant": self.escopo.tenant_id,
            "via": "cli-governado",
            "resultado": _sanitizar_valor(_decodificar_json(proc.stdout or "{}")),
        }

    # --- Relay (sempre via seif mcp serve) ---

    def relay_peers(self) -> dict[str, Any]:
        resp = self.chamar_mcp("relay_peers", {})
        if resp.get("ok"):
            resp["resultado"] = self.escopo.filtrar_peers(resp.get("resultado"))
        return resp

    def relay_assignments(
        self,
        *,
        executor_id: str | None = None,
        stale_only: bool = False,
        include_all: bool = False,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {}
        if executor_id:
            if executor_id != self.escopo.executor_id and not self.escopo.peer_autorizado(executor_id):
                return self._erro("relay_assignments", "UNKNOWN: peer fora da política do tenant.", status="recusado")
            args["executor_id"] = executor_id
        if stale_only:
            args["stale_only"] = True
        if include_all:
            args["include_all"] = True
        resp = self.chamar_mcp("relay_assignments", args)
        if resp.get("ok"):
            resp["resultado"] = self.escopo.filtrar_assignments(resp.get("resultado"))
        return resp

    def relay_claim(
        self,
        *,
        slug: str,
        executor_id: str | None = None,
        ttl_seconds: int | None = None,
        no_path_claim: bool = True,
    ) -> dict[str, Any]:
        try:
            slug_ok = _validar_id(slug, "slug")
            exec_ok = self.escopo.validar_executor(executor_id)
        except ErroAutonomiaSeif as exc:
            return self._erro("relay_claim", str(exc), status="recusado")
        args: dict[str, Any] = {
            "slug": slug_ok,
            "executor_id": exec_ok,
            "no_path_claim": bool(no_path_claim),
        }
        if ttl_seconds is not None:
            args["ttl_seconds"] = int(ttl_seconds)
        return self.chamar_mcp("relay_claim", args)

    def relay_close(
        self,
        *,
        slug: str,
        reason: str,
        executor_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            slug_ok = _validar_id(slug, "slug")
            exec_ok = self.escopo.validar_executor(executor_id)
        except ErroAutonomiaSeif as exc:
            return self._erro("relay_close", str(exc), status="recusado")
        return self.chamar_mcp(
            "relay_close",
            {
                "slug": slug_ok,
                "actor": exec_ok,
                "reason": _sanitizar_texto(reason, limite=240),
                "force": False,
            },
        )

    def relay_inbox_mine(self, *, executor_id: str | None = None) -> dict[str, Any]:
        try:
            exec_ok = self.escopo.validar_executor(executor_id)
        except ErroAutonomiaSeif as exc:
            return self._erro("relay_inbox_mine", str(exc), status="recusado")
        resp = self.chamar_mcp("relay_inbox_mine", {"executor_id": exec_ok})
        if resp.get("ok"):
            resp["resultado"] = self.escopo.filtrar_inbox(resp.get("resultado"))
        return resp

    def relay_inbox_send(
        self,
        *,
        peer_id: str,
        ref: str,
        body: str | None = None,
        note_path: str | None = None,
        kind: str = "NOTE",
        executor_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.escopo.peer_autorizado(peer_id):
            return self._erro("relay_inbox_send", "UNKNOWN: peer fora da política do tenant.", status="recusado")
        try:
            exec_ok = self.escopo.validar_executor(executor_id)
            ref_ok = _validar_id(ref, "ref")
        except ErroAutonomiaSeif as exc:
            return self._erro("relay_inbox_send", str(exc), status="recusado")
        kind_norm = (kind or "").strip().upper()
        if kind_norm not in KINDS_PERMITIDOS:
            return self._erro("relay_inbox_send", "Recusado: kind deve ser NOTE ou VERDICT.", status="recusado")
        if bool(body) == bool(note_path):
            return self._erro(
                "relay_inbox_send",
                "Informe exatamente um entre 'body' ou 'note_path'.",
                status="recusado",
            )
        if note_path is not None:
            try:
                alvo = self.escopo.resolver_note_path(note_path)
            except ErroAutonomiaSeif as exc:
                return self._erro("relay_inbox_send", str(exc), status="recusado")
            return self.chamar_mcp(
                "relay_inbox_send",
                {
                    "peer_id": peer_id,
                    "note_path": str(alvo),
                    "ref": ref_ok,
                    "kind": kind_norm,
                    "executor_id": exec_ok,
                },
            )
        texto = str(body)
        if len(texto) > MAX_BODY_CHARS:
            return self._erro("relay_inbox_send", "Recusado: body excede o tamanho máximo.", status="recusado")
        with tempfile.TemporaryDirectory(prefix="seif-relay-note-") as td:
            arquivo = Path(td) / "note.md"
            arquivo.write_text(texto, encoding="utf-8")
            return self.chamar_mcp(
                "relay_inbox_send",
                {
                    "peer_id": peer_id,
                    "note_path": str(arquivo),
                    "ref": ref_ok,
                    "kind": kind_norm,
                    "executor_id": exec_ok,
                },
            )

    # --- Squad (MCP se disponível no binário; fallback oficial via CLI governado) ---

    def squad_list(self) -> dict[str, Any]:
        return self._executar_cli_squad(["list"], "squad_list")

    def squad_charter_show(self, *, charter_id: str | None = None) -> dict[str, Any]:
        try:
            cid = self.escopo.validar_charter(charter_id)
        except ErroAutonomiaSeif as exc:
            return self._erro("squad_charter_show", str(exc), status="recusado")
        return self._executar_cli_squad(["charter", "show", "--charter", cid], "squad_charter_show")

    def _squad_acao(
        self,
        acao: str,
        *,
        team_id: str,
        objective_file: str,
        roles: list[str] | None = None,
        preset: str | None = None,
        max_members: int | None = None,
        budget: int | None = None,
        classification: str | None = None,
        ttl_seconds: int | None = None,
        charter_id: str | None = None,
        executor_id: str | None = None,
    ) -> dict[str, Any]:
        nome_mcp = f"squad_{acao}"
        try:
            cid = self.escopo.validar_charter(charter_id)
            exec_ok = self.escopo.validar_executor(executor_id)
            team_ok = _validar_id(team_id, "team_id")
            obj_ok = self.escopo.resolver_objective_file(objective_file)
            roles_ok = [_validar_id(r, "role") for r in (roles or [])]
            preset_ok = _validar_id(preset, "preset") if preset else None
            cls_ok = _validar_id(classification, "classification") if classification else None
        except ErroAutonomiaSeif as exc:
            return self._erro(nome_mcp, str(exc), status="recusado")

        try:
            disponiveis = self.listar_tools_mcp()
        except (OSError, RuntimeError, TimeoutError, ValueError, FastMCPError):
            disponiveis = frozenset()
        if nome_mcp in disponiveis:
            args_mcp: dict[str, Any] = {
                "team_id": team_ok,
                "charter_id": cid,
                "objective_file": obj_ok,
                "executor_id": exec_ok,
                "caller_role": self.escopo.role,
            }
            if roles_ok:
                args_mcp["roles"] = roles_ok
            if preset_ok:
                args_mcp["preset"] = preset_ok
            if max_members is not None:
                args_mcp["max_members"] = int(max_members)
            if budget is not None:
                args_mcp["budget"] = int(budget)
            if cls_ok:
                args_mcp["classification"] = cls_ok
            if ttl_seconds is not None:
                args_mcp["ttl_seconds"] = int(ttl_seconds)
            return self.chamar_mcp(nome_mcp, args_mcp)

        # `seif squad propose|create` valida team_ok/preset_ok/roles_ok/cls_ok por _ID_RE (sem prefixo '-').
        subargs = [
            acao,
            team_ok,
            "--charter",
            cid,
            "--objective-file",
            obj_ok,
            "--executor-id",
            exec_ok,
            "--caller-role",
            self.escopo.role,
        ]
        if roles_ok:
            subargs += ["--roles", ",".join(roles_ok)]
        if preset_ok:
            subargs += ["--preset", preset_ok]
        if max_members is not None:
            subargs += ["--max-members", str(int(max_members))]
        if budget is not None:
            subargs += ["--budget", str(int(budget))]
        if cls_ok:
            subargs += ["--classification", cls_ok]
        if ttl_seconds is not None:
            subargs += ["--ttl-seconds", str(int(ttl_seconds))]
        return self._executar_cli_squad(subargs, nome_mcp)

    def squad_propose(self, **kwargs: Any) -> dict[str, Any]:
        return self._squad_acao("propose", **kwargs)

    def squad_create(self, **kwargs: Any) -> dict[str, Any]:
        return self._squad_acao("create", **kwargs)


def avaliar_handback(conteudo: str, criterios: Iterable[str]) -> dict[str, Any]:
    """Avaliação heurística e não autoritativa de um handback contra critérios explícitos."""
    lista = [c.strip() for c in criterios if c and c.strip()]
    if not lista:
        return {
            "status": "UNKNOWN",
            "authoritative": False,
            "heuristic": True,
            "aprovados": [],
            "ausentes": [],
            "motivo": "Nenhum critério informado para avaliar o handback.",
        }
    texto = (conteudo or "").lower()
    if not texto.strip():
        return {
            "status": "UNKNOWN",
            "authoritative": False,
            "heuristic": True,
            "aprovados": [],
            "ausentes": lista,
            "motivo": "Handback vazio.",
        }
    aprovados = [c for c in lista if c.lower() in texto]
    ausentes = [c for c in lista if c.lower() not in texto]
    status = "PASS_HEURISTIC" if not ausentes else "FAIL_HEURISTIC"
    motivo = (
        "Checagem heurística encontrou todos os critérios (não autoritativa)."
        if status == "PASS_HEURISTIC"
        else f"Critérios ausentes na checagem heurística: {', '.join(ausentes)}"
    )
    return {
        "status": status,
        "authoritative": False,
        "heuristic": True,
        "aprovados": aprovados,
        "ausentes": ausentes,
        "motivo": motivo,
    }


# --- Schemas Pydantic e construção de tools LangChain ---


class _VazioArgs(BaseModel):
    pass


class _RelayAssignmentsArgs(BaseModel):
    executor_id: str | None = Field(default=None, description="Filtrar por executor autorizado.")
    stale_only: bool = Field(default=False, description="Somente claims vencidos.")
    include_all: bool = Field(default=False, description="Incluir estados não ativos.")


class _RelayClaimArgs(BaseModel):
    slug: str = Field(description="Slug da tarefa no relay.")
    ttl_seconds: int | None = Field(default=None, description="TTL opcional em segundos.")


class _RelayCloseArgs(BaseModel):
    slug: str = Field(description="Slug da tarefa a encerrar.")
    reason: str = Field(description="Motivo curto do encerramento.")


class _RelayInboxSendArgs(BaseModel):
    peer_id: str = Field(description="Peer de destino obtido via relay_peers.")
    ref: str = Field(description="Slug de referência da nota/handoff.")
    body: str = Field(description="Texto da nota/handoff ou veredito (máx. 16 KB).")
    kind: str = Field(default="NOTE", description="NOTE ou VERDICT.")


class _SquadProporCriarArgs(BaseModel):
    team_id: str = Field(description="Identificador da equipe.")
    objective_file: str = Field(description="Arquivo de objetivo relativo ao workspace.")
    roles: list[str] | None = Field(default=None, description="Papéis dos membros dentro do charter.")
    preset: str | None = Field(default=None, description="Preset opcional do seif-formation.json.")
    max_members: int | None = Field(default=None, description="Teto de membros (<= charter).")
    budget: int | None = Field(default=None, description="Orçamento alocado (<= charter).")
    classification: str | None = Field(default=None, description="Teto de classificação (<= charter).")
    ttl_seconds: int | None = Field(default=None, description="TTL em segundos (<= charter).")
    charter_id: str | None = Field(default=None, description="Charter delegado (deve coincidir com o escopo).")


class _AvaliarHandbackArgs(BaseModel):
    conteudo: str = Field(description="Texto do handback recebido.")
    criterios: list[str] = Field(description="Lista de critérios obrigatórios.")


def construir_tools_autonomia_seif(escopo: EscopoAutonomiaSeif) -> list[BaseTool]:
    """Cria o conjunto de tools LangChain escopadas por tenant e charter."""
    cliente = SeifAutonomiaClient(escopo)

    def _dump(res: dict[str, Any]) -> str:
        return json.dumps(res, ensure_ascii=False)

    return [
        StructuredTool.from_function(
            name="relay_peers",
            description="Lista peers vivos do relay no workspace do tenant (fora da política = UNKNOWN).",
            args_schema=_VazioArgs,
            func=lambda: _dump(cliente.relay_peers()),
        ),
        StructuredTool.from_function(
            name="relay_assignments",
            description="Lista atribuições ativas do relay no workspace do tenant.",
            args_schema=_RelayAssignmentsArgs,
            func=lambda executor_id=None, stale_only=False, include_all=False: _dump(
                cliente.relay_assignments(
                    executor_id=executor_id,
                    stale_only=stale_only,
                    include_all=include_all,
                )
            ),
        ),
        StructuredTool.from_function(
            name="relay_claim",
            description="Assume posse de um slug do relay como executor autorizado.",
            args_schema=_RelayClaimArgs,
            func=lambda slug, ttl_seconds=None: _dump(
                cliente.relay_claim(slug=slug, ttl_seconds=ttl_seconds)
            ),
        ),
        StructuredTool.from_function(
            name="relay_close",
            description="Encerra uma atribuição do relay após conclusão/avaliação (sem force).",
            args_schema=_RelayCloseArgs,
            func=lambda slug, reason: _dump(cliente.relay_close(slug=slug, reason=reason)),
        ),
        StructuredTool.from_function(
            name="relay_inbox_send",
            description="Envia uma PEER-NOTE ou VERDICT para um peer autorizado do relay.",
            args_schema=_RelayInboxSendArgs,
            func=lambda peer_id, ref, body, kind="NOTE": _dump(
                cliente.relay_inbox_send(peer_id=peer_id, ref=ref, body=body, kind=kind)
            ),
        ),
        StructuredTool.from_function(
            name="relay_inbox_mine",
            description="Lê notas/handbacks de peers autorizados endereçados ao executor.",
            args_schema=_VazioArgs,
            func=lambda: _dump(cliente.relay_inbox_mine()),
        ),
        StructuredTool.from_function(
            name="squad_list",
            description="Lista as equipes declaradas no workspace do tenant (somente leitura).",
            args_schema=_VazioArgs,
            func=lambda: _dump(cliente.squad_list()),
        ),
        StructuredTool.from_function(
            name="squad_charter_show",
            description="Mostra o charter delegado do escopo atual (somente leitura).",
            args_schema=_VazioArgs,
            func=lambda: _dump(cliente.squad_charter_show()),
        ),
        StructuredTool.from_function(
            name="squad_propose",
            description="Propõe uma equipe sob o charter delegado (sem ampliar autoridade).",
            args_schema=_SquadProporCriarArgs,
            func=lambda **kwargs: _dump(cliente.squad_propose(**kwargs)),
        ),
        StructuredTool.from_function(
            name="squad_create",
            description="Cria uma equipe dentro dos limites do charter delegado.",
            args_schema=_SquadProporCriarArgs,
            func=lambda **kwargs: _dump(cliente.squad_create(**kwargs)),
        ),
        StructuredTool.from_function(
            name="avaliar_handback",
            description="Checagem heurística não autoritativa de um handback contra critérios explícitos.",
            args_schema=_AvaliarHandbackArgs,
            func=lambda conteudo, criterios: _dump(avaliar_handback(conteudo, criterios)),
        ),
    ]
