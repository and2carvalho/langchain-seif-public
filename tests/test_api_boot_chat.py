"""Testes das rotas /api/boot/plan e /api/chat/* (plano de boot, auth e proxy OpenCode SSE)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from langchain_seif.config import get_settings
from langchain_seif.main import app
from langchain_seif.projects import set_active_project


@pytest.fixture()
def projeto_boot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "projeto.yaml").write_text("formato_versao: 1\nnome: proj\n", encoding="utf-8")
    (ws / "prompts").mkdir()
    (ws / "prompts" / "home.md").write_text("# Home\nHelp on /home.\n", encoding="utf-8")
    (ws / "init.seif").write_text(
        json.dumps(
            {
                "schema": "seif.boot.v1",
                "adapter": {"id": "opencode", "model_env": "OPENCODE_MODEL"},
                "context": {
                    "source": "seif.agent-context.v1",
                    "bootstrap_profile": "standard",
                    "role": "executor",
                },
                "room": {"enabled": True, "scope": "workspace-only"},
                "views": [
                    {
                        "surface": "studio",
                        "view_id": "/home",
                        "prompt": "prompts/home.md",
                        "context_profile": "minimal",
                    },
                    {
                        "surface": "studio",
                        "view_id": "/",
                        "skill": "studio-compose",
                    },
                ],
                "secrets": ["OPENROUTER_API_KEY"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("OPERATOR_TOKEN", "op-tok-1")
    monkeypatch.setenv("OBSERVER_TOKEN", "obs-tok-1")
    monkeypatch.setenv("CONSUMER_TOKEN", "con-tok-1")
    monkeypatch.delenv("LANGCHAIN_SEIF_BOOT_WORKSPACE", raising=False)
    monkeypatch.delenv("SEIF_OPENCODE_UPSTREAM", raising=False)
    monkeypatch.delenv("OPENCODE_SERVER_PASSWORD", raising=False)
    monkeypatch.delenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", raising=False)
    get_settings.cache_clear()
    set_active_project(ws)
    try:
        yield ws
    finally:
        app.state.opencode_transport = None
        set_active_project(None)
        get_settings.cache_clear()


def test_boot_plan_auth_e_resolucao(projeto_boot: Path, monkeypatch: pytest.MonkeyPatch):
    client = TestClient(app)

    assert client.get("/api/boot/plan").status_code == 401
    resp_con = client.get("/api/boot/plan", headers={"X-Consumer-Token": "con-tok-1"})
    assert resp_con.status_code == 403
    assert resp_con.json()["erro"]["codigo"] == "PAPEL_INVALIDO"

    resp_obs = client.get("/api/boot/plan", headers={"X-Observer-Token": "obs-tok-1"})
    assert resp_obs.status_code == 200
    body = resp_obs.json()
    assert body["schema"] == "seif.boot-plan.v1"
    assert body["views"][0]["view_id"] == "/home"
    assert body["views"][0]["adapter"] == "opencode"
    assert body["views"][0]["context_profile"] == "minimal"
    assert body["views"][1]["context_profile"] == "standard"

    # Modo exposto preserva acesso por observador/operador.
    monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "1")
    get_settings.cache_clear()
    assert client.get("/api/boot/plan", headers={"X-Observer-Token": "obs-tok-1"}).status_code == 200


def test_boot_plan_recusa_manifesto_invalido(projeto_boot: Path):
    (projeto_boot / "init.seif").write_text('{"schema":"seif.boot.v1","extra":1}', encoding="utf-8")
    client = TestClient(app)
    resp = client.get("/api/boot/plan", headers={"X-Operator-Token": "op-tok-1"})
    assert resp.status_code == 422


def test_chat_fail_closed_sem_upstream_ou_senha(projeto_boot: Path, monkeypatch: pytest.MonkeyPatch):
    client = TestClient(app)
    st = client.get("/api/chat/status", headers={"X-Observer-Token": "obs-tok-1"})
    assert st.status_code == 200
    assert st.json() == {"available": False, "reason": "chat_unconfigured"}

    r = client.post(
        "/api/chat/sessions",
        json={"surface": "studio", "view_id": "/home"},
        headers={"X-Operator-Token": "op-tok-1"},
    )
    assert r.status_code == 503
    assert r.json()["erro"]["codigo"] == "chat_indisponivel"

    # Upstream sem senha também falha fechado.
    monkeypatch.setenv("SEIF_OPENCODE_UPSTREAM", "http://opencode.internal:5190")
    get_settings.cache_clear()
    assert client.get("/api/chat/status", headers={"X-Operator-Token": "op-tok-1"}).json()["available"] is False
    assert (
        client.post(
            "/api/chat/sessions",
            json={"surface": "studio", "view_id": "/home"},
            headers={"X-Operator-Token": "op-tok-1"},
        ).status_code
        == 503
    )


def test_chat_proxy_auth_instrucoes_e_sse(projeto_boot: Path, monkeypatch: pytest.MonkeyPatch):
    secret = "oc-secret-pass-42"
    monkeypatch.setenv("SEIF_OPENCODE_UPSTREAM", "http://opencode.internal:5190")
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", secret)
    monkeypatch.delenv("SEIF_DAEMON_URL", raising=False)
    monkeypatch.delenv("SEIF_DAEMON_TOKEN", raising=False)
    monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "1")
    get_settings.cache_clear()
    want_auth = "Basic " + base64.b64encode(f"opencode:{secret}".encode()).decode("ascii")

    seen: dict[str, object] = {"auth": []}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"].append(request.headers.get("Authorization"))
        assert request.headers.get("Authorization") == want_auth
        if request.method == "POST" and request.url.path == "/api/session":
            return httpx.Response(200, json={"data": {"id": "ses_xyz", "title": "seif:studio:/home"}})
        if request.method == "PUT" and request.url.path == "/api/experimental/session/ses_xyz/instructions/entries/seif-view":
            seen["instructions"] = json.loads(request.content.decode())["value"]
            return httpx.Response(204)
        if request.method == "POST" and request.url.path == "/api/session/ses_xyz/prompt":
            seen["prompt"] = json.loads(request.content.decode())
            return httpx.Response(200, json={"data": {"id": "msg_99", "sessionID": "ses_xyz"}})
        if request.method == "GET" and request.url.path == "/api/session/ses_xyz/message":
            return httpx.Response(200, json={"data": [{"id": "msg_99", "type": "user"}]})
        if request.method == "POST" and request.url.path == "/api/session/ses_xyz/interrupt":
            return httpx.Response(200, json={"interrupted": True})
        if request.method == "GET" and request.url.path == "/api/event":
            sse = (
                b'data: {"type":"server.connected","data":{"stream":"s1"}}\n\n'
                b'data: {"type":"session.text.delta","data":{"sessionID":"ses_other","delta":"leak"}}\n\n'
                b'data: {"type":"session.text.delta","data":{"sessionID":"ses_xyz","delta":"ola"}}\n\n'
                b": heartbeat\n\n"
            )
            return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})
        return httpx.Response(404)

    app.state.opencode_transport = httpx.MockTransport(handler)
    client = TestClient(app)

    # Observador vê status mas não pode iniciar sessão de chat.
    st = client.get("/api/chat/status", headers={"X-Observer-Token": "obs-tok-1"})
    assert st.status_code == 200
    assert st.json() == {"available": True}
    assert secret not in st.text and "opencode.internal" not in st.text

    denied = client.post(
        "/api/chat/sessions",
        json={"surface": "studio", "view_id": "/home"},
        headers={"X-Observer-Token": "obs-tok-1"},
    )
    assert denied.status_code == 403
    assert denied.json()["erro"]["codigo"] == "PAPEL_INVALIDO"

    # Operador cria sessão e injeta prompt + seif.agent-context.v1.
    created = client.post(
        "/api/chat/sessions",
        json={"surface": "studio", "view_id": "/home"},
        headers={"X-Operator-Token": "op-tok-1"},
    )
    assert created.status_code == 200
    assert created.json()["session"]["id"] == "ses_xyz"
    assert created.json()["approach"]["declared"] is True
    assert "Help on /home." in str(seen["instructions"])
    assert "seif.agent-context.v1" in str(seen["instructions"])

    # Troca para view /seif-graph (não declarada no fixture -> fallback com herança).
    ctx = client.post(
        "/api/chat/sessions/ses_xyz/context",
        json={"surface": "studio", "view_id": "/seif-graph"},
        headers={"X-Operator-Token": "op-tok-1"},
    )
    assert ctx.status_code == 200
    assert ctx.json()["approach"]["declared"] is False
    assert ctx.json()["approach"]["adapter"] == "opencode"
    assert ctx.json()["approach"]["context_profile"] == "standard"

    # Envia prompt em view com skill (/).
    sent = client.post(
        "/api/chat/sessions/ses_xyz/messages",
        json={"text": "como compor?", "surface": "studio", "view_id": "/"},
        headers={"X-Operator-Token": "op-tok-1"},
    )
    assert sent.status_code == 200
    assert seen["prompt"] == {"text": "como compor?", "skills": [{"id": "studio-compose"}]}

    msgs = client.get("/api/chat/sessions/ses_xyz/messages", headers={"X-Operator-Token": "op-tok-1"})
    assert msgs.status_code == 200
    assert msgs.json()["data"][0]["id"] == "msg_99"

    intr = client.post("/api/chat/sessions/ses_xyz/interrupt", headers={"X-Operator-Token": "op-tok-1"})
    assert intr.status_code == 200

    # SSE stream filtra por session_id.
    with client.stream(
        "GET",
        "/api/chat/events?session_id=ses_xyz",
        headers={"X-Operator-Token": "op-tok-1"},
    ) as stream_resp:
        assert stream_resp.status_code == 200
        body = stream_resp.read().decode("utf-8")
    assert "server.connected" in body
    assert '"ola"' in body
    assert ": heartbeat" in body
    assert "ses_other" not in body and "leak" not in body


def test_seif_view_delega_ao_daemon_go_quando_configurado(projeto_boot: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SEIF_OPENCODE_UPSTREAM", "http://opencode.internal:5190")
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", "oc-secret-pass-42")
    monkeypatch.setenv("SEIF_DAEMON_URL", "http://127.0.0.1:7777")
    monkeypatch.setenv("SEIF_DAEMON_TOKEN", "daemon-tok-99")
    monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "1")
    get_settings.cache_clear()

    chamadas: list[tuple[str, str, dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/session":
            return httpx.Response(200, json={"data": {"id": "ses_daemon", "title": "t"}})
        if request.method == "PUT":
            chamadas.append((str(request.url), request.headers.get("Authorization", ""), json.loads(request.content.decode())))
            return httpx.Response(204)
        return httpx.Response(404)

    app.state.opencode_transport = httpx.MockTransport(handler)
    client = TestClient(app)
    try:
        resp = client.post(
            "/api/chat/sessions",
            json={"surface": "studio", "view_id": "/home"},
            headers={"X-Operator-Token": "op-tok-1"},
        )
        assert resp.status_code == 200
        upd = client.post(
            "/api/chat/sessions/ses_daemon/context",
            json={"surface": "studio", "view_id": "/home"},
            headers={"X-Operator-Token": "op-tok-1"},
        )
        assert upd.status_code == 200
        assert len(chamadas) == 2
        for url, auth, body in chamadas:
            assert url == "http://127.0.0.1:7777/api/sessions/ses_daemon/instructions/seif-view"
            # Usa credencial própria do daemon, nunca a do OpenCode
            assert auth == "Bearer daemon-tok-99"
            assert body["decision_id"] == "c20-decision-2026-12-28-sweep-lote-1#15"
            assert "Help on /home." in str(body["value"])
    finally:
        get_settings.cache_clear()


def test_seif_view_daemon_url_invalida_falha_fechado(projeto_boot: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SEIF_OPENCODE_UPSTREAM", "http://opencode.internal:5190")
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", "oc-secret-pass-42")
    monkeypatch.setenv("SEIF_DAEMON_URL", "http://remote.example.com:7777")
    monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "1")
    get_settings.cache_clear()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/session":
            return httpx.Response(200, json={"data": {"id": "ses_bad", "title": "t"}})
        raise AssertionError(f"não deveria chamar fallback OpenCode: {request.url}")

    app.state.opencode_transport = httpx.MockTransport(handler)
    client = TestClient(app)
    try:
        resp = client.post(
            "/api/chat/sessions",
            json={"surface": "studio", "view_id": "/home"},
            headers={"X-Operator-Token": "op-tok-1"},
        )
        assert resp.status_code == 503
        assert resp.json()["erro"]["codigo"] == "daemon_url_invalida"
    finally:
        get_settings.cache_clear()


def test_seif_view_daemon_erro_retorna_502(projeto_boot: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SEIF_OPENCODE_UPSTREAM", "http://opencode.internal:5190")
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", "oc-secret-pass-42")
    monkeypatch.setenv("SEIF_DAEMON_URL", "http://127.0.0.1:7777")
    monkeypatch.setenv("LANGCHAIN_SEIF_SERVIDOR_EXPOSTO", "1")
    get_settings.cache_clear()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/session":
            return httpx.Response(200, json={"data": {"id": "ses_err", "title": "t"}})
        return httpx.Response(500)

    app.state.opencode_transport = httpx.MockTransport(handler)
    client = TestClient(app)
    try:
        resp = client.post(
            "/api/chat/sessions",
            json={"surface": "studio", "view_id": "/home"},
            headers={"X-Operator-Token": "op-tok-1"},
        )
        assert resp.status_code == 502
    finally:
        get_settings.cache_clear()
