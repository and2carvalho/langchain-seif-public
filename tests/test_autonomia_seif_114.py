"""Testes de autonomia entre agentes via MCP do SEIF (langchain-seif#114)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from langchain_seif.seif_autonomia import (
    ErroAutonomiaSeif,
    EscopoAutonomiaSeif,
    SeifAutonomiaClient,
    avaliar_handback,
    construir_tools_autonomia_seif,
)


def _seif_real() -> str | None:
    candidato = os.environ.get("SEIF_BIN")
    if candidato and Path(candidato).is_file():
        return candidato
    return None


def _escopo_padrao(ws: Path, **extra) -> EscopoAutonomiaSeif:
    return EscopoAutonomiaSeif(
        workspace=ws,
        tenant_id="alpha",
        executor_id="alpha-lead",
        charter_id="alpha-charter",
        role="lead",
        peers_permitidos=frozenset({"alpha-worker"}),
        **extra,
    )


def test_escopo_rejeita_campos_invalidos_e_divergencia(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    with pytest.raises(ErroAutonomiaSeif, match="inexistente"):
        _escopo_padrao(tmp_path / "nao-existe")
    with pytest.raises(ErroAutonomiaSeif, match="tenant_id"):
        EscopoAutonomiaSeif(
            workspace=ws,
            tenant_id="--evil",
            executor_id="alpha-lead",
            charter_id="alpha-charter",
            role="lead",
            peers_permitidos=frozenset(),
        )
    escopo = _escopo_padrao(ws)
    with pytest.raises(ErroAutonomiaSeif, match="executor_id"):
        escopo.validar_executor("beta-lead")
    with pytest.raises(ErroAutonomiaSeif, match="charter_id"):
        escopo.validar_charter("other-charter")
    assert escopo.peer_autorizado("alpha-worker") is True
    assert escopo.peer_autorizado("beta-worker") is False

    filtrado = escopo.filtrar_peers({"peers": [{"executor_id": "alpha-worker"}, {"executor_id": "beta-worker"}]})
    assert [p["executor_id"] for p in filtrado["peers"]] == ["alpha-worker"]
    assert filtrado["out_of_policy"] == "UNKNOWN"

    # Formato inesperado falha fechado (UNKNOWN)
    assert escopo.filtrar_peers({"raw": "unexpected"})["out_of_policy"] == "UNKNOWN"
    assert escopo.filtrar_assignments({"raw": "unexpected"})["assignments"] == []
    assert escopo.filtrar_inbox({"raw": "unexpected"})["notes"] == []
    inbox = escopo.filtrar_inbox({"notes": [{"from": "alpha-worker"}, {"from": "beta-worker"}]})
    assert [n["from"] for n in inbox["notes"]] == ["alpha-worker"]
    assert inbox["out_of_policy"] == "UNKNOWN"


def test_ambiente_nao_vaza_segredos_nem_expoe_authority_grant_ou_force(tmp_path: Path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("LLM_API_KEY", "sk-secret")
    monkeypatch.setenv("OPERATOR_TOKEN", "op-secret")
    monkeypatch.setenv("SEIF_ENGINE_TOKEN", "eng-secret")
    escopo = _escopo_padrao(ws)
    env = escopo.ambiente()
    for segredo in ("LLM_API_KEY", "OPERATOR_TOKEN", "SEIF_ENGINE_TOKEN", "DATABASE_URL"):
        assert segredo not in env
    assert env["SEIF_EXECUTOR_ID"] == "alpha-lead"
    assert env["SEIF_ROLE"] == "lead"

    tools = {t.name: t for t in construir_tools_autonomia_seif(escopo)}
    assert {"relay_peers", "relay_assignments", "relay_claim", "relay_close", "relay_inbox_send", "relay_inbox_mine"} <= set(tools)
    assert {"squad_list", "squad_charter_show", "squad_propose", "squad_create", "avaliar_handback"} <= set(tools)
    assert "force" not in tools["relay_close"].args_schema.model_fields
    for proibida in ("charter_grant", "charter_delegate", "charter_revoke", "gov_grant", "role_grant"):
        assert proibida not in tools


def test_bloqueios_allowlist_peer_kind_body_e_injecao_flag(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "obj.md").write_text("# obj\n", encoding="utf-8")
    cliente = SeifAutonomiaClient(_escopo_padrao(ws))

    negada = cliente.chamar_mcp("authority_control_grant", {})
    assert negada["ok"] is False and negada["recusado"] is True and "UNKNOWN" in negada["motivo"]

    assert "UNKNOWN" in cliente.relay_inbox_send(peer_id="beta-worker", ref="task-1", body="oi")["motivo"]
    assert "kind" in cliente.relay_inbox_send(peer_id="alpha-worker", ref="task-1", body="oi", kind="EXEC")["motivo"]
    assert "tamanho" in cliente.relay_inbox_send(peer_id="alpha-worker", ref="task-1", body="x" * 20_000)["motivo"]
    assert "ref" in cliente.relay_inbox_send(peer_id="alpha-worker", ref="--flag", body="oi")["motivo"]
    assert "executor_id" in cliente.relay_claim(slug="t1", executor_id="beta-lead")["motivo"]
    assert "charter_id" in cliente.squad_propose(team_id="t1", objective_file="obj.md", charter_id="outro")["motivo"]
    assert "team_id" in cliente.squad_propose(team_id="--budget=999", objective_file="obj.md")["motivo"]


def test_path_traversal_e_pasta_seif_recusados(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / ".seif").mkdir(parents=True)
    segredo = ws / ".seif" / "secret.key"
    segredo.write_text("chave", encoding="utf-8")
    fora = tmp_path / "segredo.md"
    fora.write_text("segredo", encoding="utf-8")
    link = ws / "escape.md"
    link.symlink_to(fora)

    cliente = SeifAutonomiaClient(_escopo_padrao(ws))
    assert "fora do workspace" in cliente.relay_inbox_send(peer_id="alpha-worker", ref="r1", note_path=str(link))["motivo"]
    assert ".seif" in cliente.relay_inbox_send(peer_id="alpha-worker", ref="r1", note_path=str(segredo))["motivo"]
    assert "relativo" in cliente.squad_propose(team_id="t1", objective_file="../segredo.md")["motivo"]
    assert "relativo" in cliente.squad_propose(team_id="t1", objective_file=str(fora))["motivo"]
    assert ".seif" in cliente.squad_propose(team_id="t1", objective_file=".seif/secret.key")["motivo"]


def test_squad_propose_usa_mcp_quando_exposto_e_cli_como_fallback(tmp_path: Path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "obj.md").write_text("# Obj\n", encoding="utf-8")
    cliente = SeifAutonomiaClient(_escopo_padrao(ws))
    chamadas_mcp: list[tuple[str, dict]] = []

    monkeypatch.setattr(cliente, "listar_tools_mcp", lambda: frozenset({"squad_propose"}))
    monkeypatch.setattr(
        cliente,
        "chamar_mcp",
        lambda nome, args=None: (chamadas_mcp.append((nome, args or {})), {"ok": True, "tool": nome})[1],
    )
    res_mcp = cliente.squad_propose(team_id="t1", objective_file="obj.md", roles=["worker"])
    assert res_mcp["ok"] is True
    assert chamadas_mcp == [
        (
            "squad_propose",
            {
                "team_id": "t1",
                "charter_id": "alpha-charter",
                "objective_file": "obj.md",
                "executor_id": "alpha-lead",
                "caller_role": "lead",
                "roles": ["worker"],
            },
        )
    ]

    capturado: list[list[str]] = []

    def _fake_run(cmd, **_kwargs):
        capturado.append(cmd)
        return SimpleNamespace(returncode=0, stdout=json.dumps({"team_id": "t1"}), stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    res_cli = cliente.squad_create(team_id="t1", objective_file="obj.md", roles=["worker"])
    assert res_cli["ok"] is True and res_cli["via"] == "cli-governado"
    assert capturado[0][1:4] == ["squad", "create", "t1"]

    # Erro de infraestrutura marca status="indisponivel" (recusado=False)
    def _boom(_cmd, **_kwargs):
        raise OSError("binary missing")

    monkeypatch.setattr(subprocess, "run", _boom)
    res_err = cliente.squad_create(team_id="t1", objective_file="obj.md", roles=["worker"])
    assert res_err["ok"] is False and res_err["status"] == "indisponivel" and res_err["recusado"] is False


def test_avaliar_handback_heuristico_nao_autoritativo():
    assert avaliar_handback("", ["ok"])["status"] == "UNKNOWN"
    assert avaliar_handback("tudo certo", [])["status"] == "UNKNOWN"
    ok = avaliar_handback("CEDAR-QUARTZ-17 concluído", ["CEDAR-QUARTZ-17", "concluído"])
    assert ok["status"] == "PASS_HEURISTIC" and ok["authoritative"] is False and ok["heuristic"] is True
    rej = avaliar_handback("parcial", ["CEDAR-QUARTZ-17", "parcial"])
    assert rej["status"] == "FAIL_HEURISTIC" and rej["ausentes"] == ["CEDAR-QUARTZ-17"]


@pytest.mark.seif
def test_relay_mcp_real_isolado_e_recusa_sem_charter(tmp_path: Path):
    bin_seif = _seif_real()
    if not bin_seif:
        pytest.skip("SEIF_BIN não configurado")
    home = tmp_path / "home"
    (home / ".seif").mkdir(parents=True)
    ws = tmp_path / "alpha-ws"
    ws.mkdir()
    (ws / "obj.md").write_text("# Objetivo\n\nValidar isolamento.\n", encoding="utf-8")

    env_init = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "SEIF_HOME": str(home / ".seif"),
        "SEIF_NO_UPDATE_CHECK": "1",
    }
    subprocess.run([bin_seif, "init", str(ws), "--standalone"], env=env_init, check=True, capture_output=True)

    cliente = SeifAutonomiaClient(
        EscopoAutonomiaSeif(
            workspace=ws,
            tenant_id="alpha",
            executor_id="alpha-lead",
            charter_id="inexistente",
            role="lead",
            seif_bin=bin_seif,
            seif_home=home,
            peers_permitidos=frozenset({"alpha-worker"}),
        )
    )
    peers = cliente.relay_peers()
    assert peers["ok"] is True, peers

    sent = cliente.relay_inbox_send(peer_id="alpha-worker", ref="alpha-demo", body="handback: ok")
    assert sent["ok"] is True, sent
    # Caminho do host na resposta sanitizado
    assert str(home) not in json.dumps(sent)

    # Sem charter delegado válido, squad_propose DEVE ser recusado pelo SEIF real
    negado = cliente.squad_propose(team_id="unauth-team", objective_file="obj.md", roles=["worker"])
    assert negado["ok"] is False and negado["recusado"] is True
    assert "unexpected additional properties" not in negado["motivo"]


def test_chamar_mcp_converte_envelope_ok_false_em_recusa(tmp_path: Path, monkeypatch):
    import asyncio

    import langchain_seif.seif_autonomia as mod

    ws = tmp_path / "ws"
    ws.mkdir()
    cliente = SeifAutonomiaClient(_escopo_padrao(ws))

    class _FakeClient:
        def __init__(self, _transport):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return None

        async def call_tool(self, _name, _args, raise_on_error=False):
            assert raise_on_error is False
            payload = json.dumps(
                {
                    "ok": False,
                    "code": "CHARTER_LIMIT_EXCEEDED",
                    "error": f"max_members exceeded at {ws}/secret",
                }
            )
            return SimpleNamespace(is_error=False, content=[SimpleNamespace(text=payload)])

    monkeypatch.setattr(mod, "FastMCPClient", _FakeClient)
    resp = asyncio.run(cliente._chamar_mcp_async("squad_create", {"team_id": "t1"}))
    assert resp["ok"] is False
    assert resp["status"] == "recusado"
    assert resp["recusado"] is True
    assert resp["via"] == "mcp"
    assert resp["code"] == "CHARTER_LIMIT_EXCEEDED"
    assert "max_members exceeded" in resp["motivo"]
    assert str(ws) not in resp["motivo"]


@pytest.mark.seif
def test_squad_mcp_real_propose_create_e_recusa_fora_do_charter(tmp_path: Path):
    bin_seif = _seif_real()
    if not bin_seif:
        pytest.skip("SEIF_BIN não configurado")
    home = tmp_path / "home"
    (home / ".seif").mkdir(parents=True)
    keys_dir = tmp_path / "owner-keys"
    keys_dir.mkdir()
    ws = tmp_path / "alpha-ws"
    ws.mkdir()
    (ws / "objectives").mkdir()
    (ws / "objectives" / "alpha-sub.md").write_text(
        "# Objetivo Alpha\n\nValidar squad MCP sob charter.\n", encoding="utf-8"
    )
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "SEIF_HOME": str(home / ".seif"),
        "SEIF_NO_UPDATE_CHECK": "1",
    }
    subprocess.run([bin_seif, "init", str(ws), "--standalone"], env=env, check=True, capture_output=True)
    owner_key = keys_dir / "owner.key"
    subprocess.run([bin_seif, "key", "generate", "--output", str(owner_key)], env=env, check=True, capture_output=True)
    owner_pub = owner_key.with_suffix(".pub")

    spec_path = tmp_path / "charter-spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "charter_id": "alpha-mcp-charter",
                "grantee_executors": ["alpha-lead"],
                "grantee_roles": ["lead"],
                "allowed_roles": ["worker", "reviewer"],
                "max_teams": 1,
                "max_members": 2,
                "ttl_seconds": 3600,
                "classification_ceiling": "INTERNAL",
            }
        ),
        encoding="utf-8",
    )
    draft = subprocess.run(
        [
            bin_seif, "gov", "squad", "charter", "draft",
            "--spec", str(spec_path),
            "--evidence-ref", "doc:alpha-mcp-test",
            "--reason", "Test squad MCP tools under bounded charter",
            "--workspace", str(ws),
            "--json",
        ],
        env=env,
        cwd=ws,
        check=True,
        capture_output=True,
        text=True,
    )
    decision_id = json.loads(draft.stdout)["decision_id"]
    subprocess.run(
        [bin_seif, "gov", "decision", "approve", decision_id, "--key-file", str(owner_key), "--workspace", str(ws), "--json"],
        env=env,
        cwd=ws,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [bin_seif, "gov", "squad", "charter", "grant", "--decision", decision_id, "--trusted-owner-key-file", str(owner_pub), "--workspace", str(ws), "--json"],
        env=env,
        cwd=ws,
        check=True,
        capture_output=True,
    )

    cliente = SeifAutonomiaClient(
        EscopoAutonomiaSeif(
            workspace=ws,
            tenant_id="alpha",
            executor_id="alpha-lead",
            charter_id="alpha-mcp-charter",
            role="lead",
            seif_bin=bin_seif,
            seif_home=home,
            peers_permitidos=frozenset({"alpha-worker"}),
        )
    )
    if "squad_propose" not in cliente.listar_tools_mcp():
        pytest.skip("SEIF_BIN não expõe squad_propose via MCP")

    prop = cliente.squad_propose(
        team_id="alpha-subteam",
        objective_file="objectives/alpha-sub.md",
        roles=["worker"],
        max_members=1,
        classification="INTERNAL",
    )
    assert prop["ok"] is True and prop["via"] == "mcp", prop
    assert not prop["resultado"].get("applied"), prop

    over = cliente.squad_create(
        team_id="alpha-too-big",
        objective_file="objectives/alpha-sub.md",
        roles=["worker", "reviewer"],
        max_members=3,
        classification="INTERNAL",
    )
    assert over["ok"] is False and over["recusado"] is True and over["via"] == "mcp", over
    assert over.get("code"), over

    created = cliente.squad_create(
        team_id="alpha-subteam",
        objective_file="objectives/alpha-sub.md",
        roles=["worker"],
        max_members=1,
        classification="INTERNAL",
    )
    assert created["ok"] is True and created["via"] == "mcp", created
    assert created["resultado"]["applied"] is True
    assert str(home) not in json.dumps(created)

    second = cliente.squad_create(
        team_id="alpha-second",
        objective_file="objectives/alpha-sub.md",
        roles=["worker"],
        max_members=1,
        classification="INTERNAL",
    )
    assert second["ok"] is False and second["recusado"] is True and second["via"] == "mcp", second
    assert second.get("code"), second
