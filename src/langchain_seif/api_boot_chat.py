"""Rotas de plano de boot (``/api/boot/plan``) e proxy de chat OpenCode (``/api/chat/*``)."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import Path as ApiPath
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from langchain_seif.boot_plan import (
    BootManifestError,
    build_boot_plan,
    compose_view_context,
    resolve_boot_workspace,
)
from langchain_seif.config import get_settings
from langchain_seif.security import LeituraDoProjeto, OperadorEscrita

router = APIRouter(tags=["boot-chat"])

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_VALID_SURFACES = frozenset({"workstation", "studio"})
# Decisão: o daemon Go é a fonte única da injeção de instruções `seif-view`.
# Este proxy atua como cliente fino e mantém fallback para a rota experimental do OpenCode
# apenas quando SEIF_DAEMON_URL não estiver configurado (dono: c20-console-unify / c20-langchain-fix;
# saída: quando o OpenCode estabilizar a rota experimental).
SEIF_VIEW_INJECTION_DECISION_ID = "c20-decision-2026-12-28-sweep-lote-1#15"


def _daemon_url_config() -> str | None:
    settings = get_settings()
    raw = (settings.SEIF_DAEMON_URL or "").strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower()
    invalido = (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (parsed.scheme == "http" and host not in {"127.0.0.1", "localhost", "::1"})
    )
    if invalido:
        raise HTTPException(
            status_code=503,
            detail={
                "erro": {
                    "codigo": "daemon_url_invalida",
                    "mensagem": "SEIF_DAEMON_URL inválida (use https:// ou http:// em loopback sem credenciais/query).",
                }
            },
        )
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"


async def _injetar_instrucoes_seif_view(
    client: httpx.AsyncClient,
    *,
    base: str,
    auth: str,
    session_id: str,
    instructions: str,
    approach: dict[str, Any],
) -> httpx.Response:
    """Cliente fino: delega a injeção ``seif-view`` ao daemon Go quando configurado."""
    daemon_url = _daemon_url_config()
    if daemon_url is not None:
        headers = {"Accept": "application/json"}
        token = get_settings().SEIF_DAEMON_TOKEN
        if token is not None and token.get_secret_value().strip():
            headers["Authorization"] = f"Bearer {token.get_secret_value().strip()}"
        return await client.put(
            f"{daemon_url}/api/sessions/{quote(session_id, safe='')}/instructions/seif-view",
            json={
                "value": instructions,
                "approach": approach,
                "decision_id": SEIF_VIEW_INJECTION_DECISION_ID,
            },
            headers=headers,
        )
    return await client.put(
        f"{base}/api/experimental/session/{quote(session_id, safe='')}/instructions/entries/seif-view",
        json={"value": instructions},
        headers={"Authorization": auth, "Accept": "application/json"},
    )


class ChatSessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    surface: str = Field(min_length=1, max_length=32)
    view_id: str = Field(min_length=1, max_length=256)
    title: str | None = Field(default=None, max_length=160)


class ChatContextUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    surface: str = Field(min_length=1, max_length=32)
    view_id: str = Field(min_length=1, max_length=256)


class ChatMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=65_536)
    surface: str | None = Field(default=None, max_length=32)
    view_id: str | None = Field(default=None, max_length=256)


def _opencode_config() -> tuple[str, str] | None:
    settings = get_settings()
    raw_upstream = (settings.OPENCODE_UPSTREAM or "").strip()
    password = settings.OPENCODE_SERVER_PASSWORD.get_secret_value() if settings.OPENCODE_SERVER_PASSWORD else ""
    if not raw_upstream or not password.strip():
        return None
    parsed = urlsplit(raw_upstream)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return None
    base = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
    creds = base64.b64encode(f"opencode:{password}".encode()).decode("ascii")
    return base, f"Basic {creds}"


def _require_opencode() -> tuple[str, str]:
    cfg = _opencode_config()
    if cfg is None:
        raise HTTPException(
            status_code=503,
            detail={
                "erro": {
                    "codigo": "chat_indisponivel",
                    "mensagem": "Chat indisponível: upstream ou credencial do OpenCode não configurados.",
                }
            },
        )
    return cfg


def _validate_surface_view(surface: str, view_id: str) -> tuple[str, str]:
    s = surface.strip()
    v = view_id.strip()
    if s not in _VALID_SURFACES or not v or any(ch in v for ch in ("\r", "\n", "\x00")):
        raise HTTPException(
            status_code=400,
            detail={"erro": {"codigo": "parametro_invalido", "mensagem": "surface ou view_id inválido."}},
        )
    return s, v


def _validate_session_id(session_id: str) -> str:
    if not _SESSION_ID_RE.match(session_id):
        raise HTTPException(
            status_code=404,
            detail={"erro": {"codigo": "recurso_nao_encontrado", "mensagem": "Sessão de chat inexistente."}},
        )
    return session_id


def _async_client(request: Request, *, timeout: float | None = 30.0) -> httpx.AsyncClient:
    transport = getattr(request.app.state, "opencode_transport", None)
    kwargs: dict[str, Any] = {"follow_redirects": False, "timeout": timeout}
    if transport is not None:
        kwargs["transport"] = transport
    return httpx.AsyncClient(**kwargs)


@router.get("/boot/plan", dependencies=[LeituraDoProjeto])
def ler_boot_plan() -> dict[str, Any]:
    """Lê e resolve ``init.seif`` (``seif.boot-plan.v1``) do workspace servido."""
    workspace = resolve_boot_workspace()
    if workspace is None:
        raise HTTPException(
            status_code=503,
            detail={"erro": {"codigo": "workspace_indisponivel", "mensagem": "Nenhum workspace de boot aberto."}},
        )
    try:
        return build_boot_plan(workspace)
    except BootManifestError as exc:
        raise HTTPException(
            status_code=422,
            detail={"erro": {"codigo": "manifesto_boot_invalido", "mensagem": str(exc)}},
        ) from exc


@router.get("/chat/status", dependencies=[LeituraDoProjeto])
def status_chat() -> dict[str, Any]:
    """Informa se o adapter de chat está configurado no servidor, sem vazar URL ou senha."""
    available = _opencode_config() is not None
    payload: dict[str, Any] = {"available": available}
    if not available:
        payload["reason"] = "chat_unconfigured"
    return payload


@router.post("/chat/sessions", dependencies=[OperadorEscrita])
async def criar_sessao_chat(dados: ChatSessionCreateRequest, request: Request) -> dict[str, Any]:
    base, auth = _require_opencode()
    surface, view_id = _validate_surface_view(dados.surface, dados.view_id)
    workspace = resolve_boot_workspace()
    if workspace is None:
        approach = {
            "surface": surface,
            "view_id": view_id,
            "declared": False,
            "adapter": "opencode",
            "context_profile": "standard",
        }
        instructions = f"# SEIF View Chat Context\n\n- surface: `{surface}`\n- view_id: `{view_id}`\n"
    else:
        try:
            approach, instructions = compose_view_context(workspace, surface, view_id)
        except BootManifestError as exc:
            raise HTTPException(
                status_code=422,
                detail={"erro": {"codigo": "manifesto_boot_invalido", "mensagem": str(exc)}},
            ) from exc

    title = (dados.title or f"seif:{surface}:{view_id}").strip()[:160]
    headers = {"Authorization": auth, "Accept": "application/json"}
    try:
        async with _async_client(request) as client:
            created = await client.post(f"{base}/api/session", json={"title": title}, headers=headers)
            if not 200 <= created.status_code < 300:
                raise HTTPException(
                    status_code=502,
                    detail={"erro": {"codigo": "upstream_erro", "mensagem": "Falha ao criar sessão no OpenCode."}},
                )
            payload = created.json()
            sid = str((payload.get("data") or {}).get("id") or "")
            if not _SESSION_ID_RE.match(sid):
                raise HTTPException(
                    status_code=502,
                    detail={"erro": {"codigo": "upstream_erro", "mensagem": "Resposta de sessão inválida do OpenCode."}},
                )
            instr = await _injetar_instrucoes_seif_view(
                client,
                base=base,
                auth=auth,
                session_id=sid,
                instructions=instructions,
                approach=approach,
            )
            if not 200 <= instr.status_code < 300:
                raise HTTPException(
                    status_code=502,
                    detail={"erro": {"codigo": "upstream_erro", "mensagem": "Falha ao anexar contexto da view."}},
                )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail={"erro": {"codigo": "upstream_indisponivel", "mensagem": "OpenCode upstream indisponível."}},
        ) from exc

    return {
        "session": {"id": sid, "title": (payload.get("data") or {}).get("title") or title},
        "approach": approach,
    }


@router.post("/chat/sessions/{session_id}/context", dependencies=[OperadorEscrita])
async def atualizar_contexto_chat(
    dados: ChatContextUpdateRequest,
    request: Request,
    session_id: str = ApiPath(...),
) -> dict[str, Any]:
    sid = _validate_session_id(session_id)
    base, auth = _require_opencode()
    surface, view_id = _validate_surface_view(dados.surface, dados.view_id)
    workspace = resolve_boot_workspace()
    if workspace is None:
        approach = {
            "surface": surface,
            "view_id": view_id,
            "declared": False,
            "adapter": "opencode",
            "context_profile": "standard",
        }
        instructions = f"# SEIF View Chat Context\n\n- surface: `{surface}`\n- view_id: `{view_id}`\n"
    else:
        try:
            approach, instructions = compose_view_context(workspace, surface, view_id)
        except BootManifestError as exc:
            raise HTTPException(
                status_code=422,
                detail={"erro": {"codigo": "manifesto_boot_invalido", "mensagem": str(exc)}},
            ) from exc

    try:
        async with _async_client(request) as client:
            resp = await _injetar_instrucoes_seif_view(
                client,
                base=base,
                auth=auth,
                session_id=sid,
                instructions=instructions,
                approach=approach,
            )
            if not 200 <= resp.status_code < 300:
                raise HTTPException(
                    status_code=502,
                    detail={"erro": {"codigo": "upstream_erro", "mensagem": "Falha ao atualizar contexto da view."}},
                )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail={"erro": {"codigo": "upstream_indisponivel", "mensagem": "OpenCode upstream indisponível."}},
        ) from exc
    return {"ok": True, "approach": approach}


@router.get("/chat/sessions/{session_id}/messages", dependencies=[OperadorEscrita])
async def listar_mensagens_chat(request: Request, session_id: str = ApiPath(...)) -> dict[str, Any]:
    sid = _validate_session_id(session_id)
    base, auth = _require_opencode()
    try:
        async with _async_client(request) as client:
            resp = await client.get(
                f"{base}/api/session/{quote(sid, safe='')}/message",
                headers={"Authorization": auth, "Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail={"erro": {"codigo": "upstream_indisponivel", "mensagem": "OpenCode upstream indisponível."}},
        ) from exc
    if resp.status_code == 404:
        raise HTTPException(
            status_code=404,
            detail={"erro": {"codigo": "recurso_nao_encontrado", "mensagem": "Sessão de chat inexistente."}},
        )
    if not 200 <= resp.status_code < 300:
        raise HTTPException(
            status_code=502,
            detail={"erro": {"codigo": "upstream_erro", "mensagem": "Falha ao ler mensagens no OpenCode."}},
        )
    return resp.json()


@router.post("/chat/sessions/{session_id}/messages", dependencies=[OperadorEscrita])
async def enviar_mensagem_chat(
    dados: ChatMessageRequest,
    request: Request,
    session_id: str = ApiPath(...),
) -> dict[str, Any]:
    sid = _validate_session_id(session_id)
    base, auth = _require_opencode()
    if not dados.text.strip():
        raise HTTPException(
            status_code=400,
            detail={"erro": {"codigo": "parametro_invalido", "mensagem": "Mensagem vazia."}},
        )
    body: dict[str, Any] = {"text": dados.text}
    if dados.surface and dados.view_id:
        surface, view_id = _validate_surface_view(dados.surface, dados.view_id)
        workspace = resolve_boot_workspace()
        if workspace is not None:
            try:
                approach, _ = compose_view_context(workspace, surface, view_id)
            except BootManifestError:
                approach = {}
            if approach.get("skill"):
                body["skills"] = [{"id": approach["skill"]}]
    try:
        async with _async_client(request) as client:
            resp = await client.post(
                f"{base}/api/session/{quote(sid, safe='')}/prompt",
                json=body,
                headers={"Authorization": auth, "Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail={"erro": {"codigo": "upstream_indisponivel", "mensagem": "OpenCode upstream indisponível."}},
        ) from exc
    if resp.status_code == 404:
        raise HTTPException(
            status_code=404,
            detail={"erro": {"codigo": "recurso_nao_encontrado", "mensagem": "Sessão de chat inexistente."}},
        )
    if not 200 <= resp.status_code < 300:
        raise HTTPException(
            status_code=502,
            detail={"erro": {"codigo": "upstream_erro", "mensagem": "OpenCode recusou o prompt."}},
        )
    return resp.json()


@router.post("/chat/sessions/{session_id}/interrupt", dependencies=[OperadorEscrita])
async def interromper_sessao_chat(request: Request, session_id: str = ApiPath(...)) -> dict[str, Any]:
    sid = _validate_session_id(session_id)
    base, auth = _require_opencode()
    try:
        async with _async_client(request) as client:
            resp = await client.post(
                f"{base}/api/session/{quote(sid, safe='')}/interrupt",
                json={},
                headers={"Authorization": auth, "Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail={"erro": {"codigo": "upstream_indisponivel", "mensagem": "OpenCode upstream indisponível."}},
        ) from exc
    if not 200 <= resp.status_code < 300:
        raise HTTPException(
            status_code=502,
            detail={"erro": {"codigo": "upstream_erro", "mensagem": "Falha ao interromper execução."}},
        )
    return resp.json() if resp.content else {"ok": True}


def _sse_frame_matches(frame_lines: list[str], session_id: str | None) -> bool:
    if not session_id:
        return True
    data_lines = [line[5:].strip() for line in frame_lines if line.startswith("data:")]
    if not data_lines:
        return True
    try:
        parsed = json.loads("\n".join(data_lines))
    except ValueError:
        return True
    if not isinstance(parsed, dict):
        return True
    data_obj = parsed.get("data")
    sid = data_obj.get("sessionID") if isinstance(data_obj, dict) else None
    if not sid:
        sid = parsed.get("sessionID")
    return not sid or sid == session_id


@router.get("/chat/events", dependencies=[OperadorEscrita])
async def eventos_chat_sse(
    request: Request,
    session_id: str | None = Query(default=None),
) -> StreamingResponse:
    base, auth = _require_opencode()
    if session_id is not None and not _SESSION_ID_RE.match(session_id):
        raise HTTPException(
            status_code=400,
            detail={"erro": {"codigo": "parametro_invalido", "mensagem": "session_id inválido."}},
        )

    async def stream() -> AsyncIterator[bytes]:
        buf: list[str] = []
        async with (
            _async_client(request, timeout=None) as client,
            client.stream(
                "GET",
                f"{base}/api/event",
                headers={"Authorization": auth, "Accept": "text/event-stream"},
            ) as upstream,
        ):
            if not 200 <= upstream.status_code < 300:
                return
            async for line in upstream.aiter_lines():
                if await request.is_disconnected():
                    return
                if line == "":
                    if buf:
                        if _sse_frame_matches(buf, session_id):
                            yield ("\n".join(buf) + "\n\n").encode("utf-8")
                        buf.clear()
                    continue
                if line.startswith(":") and not buf:
                    yield (line + "\n\n").encode("utf-8")
                    continue
                buf.append(line)
            if buf and _sse_frame_matches(buf, session_id):
                yield ("\n".join(buf) + "\n\n").encode("utf-8")

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
