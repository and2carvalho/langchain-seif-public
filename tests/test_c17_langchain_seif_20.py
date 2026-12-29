import json

from langchain_seif.seif_cli import (
    aprovar_solicitacao_capacidade,
    gravar_perfil_capacidades,
    ler_perfil_capacidades,
    listar_solicitacoes_capacidades,
    rejeitar_solicitacao_capacidade,
    solicitar_capacidade,
)


PERFIL = {
    "schema": "SEIF-ROLE-CAPABILITIES-v1",
    "roles": [
        {
            "id": "implementer",
            "capabilities": [
                {"action": "tool:shell.read", "scope": {"worktree": "current"}}
            ],
        }
    ],
}


def test_perfil_canonicamente_lido_e_gravado(projeto_isolado):
    gravado = gravar_perfil_capacidades(PERFIL, projeto_isolado)
    assert gravado == PERFIL
    assert ler_perfil_capacidades(projeto_isolado) == PERFIL
    assert json.loads((projeto_isolado / "seif-roles.json").read_text()) == PERFIL


def test_fila_capacidade_fake_aprova_e_recusa(fake_seif, projeto_isolado, monkeypatch):
    monkeypatch.setenv("SEIF_ROLE", "implementer")
    monkeypatch.setenv("SEIF_START_SESSION_ID", "session-1")
    monkeypatch.setenv("SEIF_EXECUTOR_ID", "agent-1")

    pedido = solicitar_capacidade(
        action="ext:github.issue.create",
        reason="Criar issue",
        scope={"repos": ["owner/repo"]},
        workspace=projeto_isolado,
    )
    request_id = pedido["id"]
    assert pedido["schema"] == "SEIF-CAPABILITY-REQUEST-v1"
    assert pedido["status"] == "requested"
    assert listar_solicitacoes_capacidades(projeto_isolado)[0]["id"] == request_id

    aprovado = aprovar_solicitacao_capacidade(
        request_id,
        decision="decision-owner",
        owner="owner",
        workspace=projeto_isolado,
    )
    assert aprovado["status"] == "approved"
    assert aprovado["approval_evidence"]["approver"] == "owner:owner"

    pedido2 = solicitar_capacidade(
        action="tool:fs.write",
        reason="Editar",
        scope={"paths": ["src"]},
        workspace=projeto_isolado,
    )
    recusado = rejeitar_solicitacao_capacidade(
        pedido2["id"],
        owner="owner",
        reason="Fora do escopo",
        workspace=projeto_isolado,
    )
    assert recusado["status"] == "rejected"
    assert recusado["rejection_reason"] == "Fora do escopo"


def test_eventos_allow_deny_excluem_guru(projeto_isolado):
    from langchain_seif.api_aprovacoes import listar_eventos_capacidades

    caminho = projeto_isolado / ".seif" / "audit" / "orchestrator-journal.jsonl"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(
        "\n".join([
            json.dumps({"actor": "agent-a", "action": "role capability allow",
                        "note": json.dumps({"agent": "agent-a", "role": "implementer",
                                            "decision": "allow", "action": "tool:shell.read"})}),
            json.dumps({"actor": "guru", "action": "role capability deny",
                        "note": json.dumps({"agent": "guru", "role": "guru",
                                            "decision": "deny", "action": "tool:shell.write"})}),
            json.dumps({"actor": "agent-b", "action": "role capability deny",
                        "note": json.dumps({"agent": "agent-b", "role": "implementer",
                                            "decision": "deny", "action": "tool:shell.write"})}),
        ]),
        encoding="utf-8",
    )
    eventos = listar_eventos_capacidades()
    assert [item["decision"] for item in eventos] == ["allow", "deny"]
    assert all(item["agent"] != "guru" for item in eventos)
