"""S16: composição de contexto (exportar e planejar), membros como condição e pod só como referência."""

from __future__ import annotations

import json

import pytest
import yaml
from helpers_agente import Cenario
from pydantic import ValidationError
from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.composicao_contexto import (
    ComposicaoInvalida,
    documento,
    ler_declaracao,
    membros_do_workspace,
)
from langchain_seif.condicoes import ContextoCondicao, avaliar
from langchain_seif.database import criar_sessao_local
from langchain_seif.seif_cli import SeifIndisponivel, executar_seif
from langchain_seif.services.preflight import preflight

COMPOSICAO = {"workspaces": [
    {"workspace": "ws_docs", "relacao": "PEER", "caminho": "../docs"},
    {"workspace": "ws_infra", "relacao": "IMPLEMENTATION_TARGET", "acesso": "READ"},
]}


def declarar(raiz, composicao=COMPOSICAO):
    dados = yaml.safe_load((raiz / "projeto.yaml").read_text()) or {}
    dados["composicao"] = composicao
    (raiz / "projeto.yaml").write_text(yaml.safe_dump(dados, allow_unicode=True))


@pytest.fixture
def cenario(projeto_isolado):
    (projeto_isolado / "context" / "atendimento" / "o").mkdir(parents=True)
    (projeto_isolado / "context" / "atendimento" / "o" / "r.md").write_text("# Regras\n")
    with criar_sessao_local()() as sessao:
        c = Cenario(sessao, consumer="atendimento")
        c.objetivo.perfil_contexto = None
        c.tool("ler")
        sessao.commit()
        return {"equipe_id": c.equipe.id, "agente_id": c.agente.id}


def codigos(agente_id):
    with criar_sessao_local()() as sessao:
        return {a["codigo"]: a["status"] for a in preflight(agente_id, sessao=sessao)["achados"]}


def test_executor_do_seif_recusa_pod_e_mutacoes_do_compose(fake_seif):
    for verbo in (
        ["pod", "create"], ["pod", "bind"], ["pod", "reconcile"], ["pod", "list"], ["pod", "show"],
        ["compose", "up"], ["compose", "push"],
    ):
        with pytest.raises(SeifIndisponivel, match="não permitido"):
            executar_seif(verbo, [])
    assert not any(json.loads(linha)["args"][:1] in (["pod"], ["compose"])
                   for linha in (fake_seif.read_text().splitlines() if fake_seif.exists() else []))


def test_declaracao_validada(projeto_isolado):
    assert ler_declaracao(projeto_isolado) is None
    declarar(projeto_isolado, {"workspaces": [{"workspace": "ws", "relacao": "AMIGO"}]})
    with pytest.raises(ComposicaoInvalida, match="relacao"):
        ler_declaracao(projeto_isolado)
    declarar(projeto_isolado, {"workspaces": [{"workspace": "ws", "relacao": "PEER", "caminho": "/abs"}]})
    with pytest.raises(ComposicaoInvalida, match="relativo"):
        ler_declaracao(projeto_isolado)


def test_documento_separa_portavel_host_e_perspectiva(cenario, projeto_isolado):
    from langchain_seif.models import Equipe

    declarar(projeto_isolado)
    with criar_sessao_local()() as sessao:
        equipe = sessao.get(Equipe, cenario["equipe_id"])
        doc = documento(projeto_isolado, equipe, equipe.agentes[0].objetivos[0])
    assert doc["version"] == "context-compose/v0" and doc["composition"]["name"] == "fixture/Equipe"
    assert doc["composition"]["workspaces"] == [
        {"workspace": "ws_docs", "relation": "PEER"},
        {"workspace": "ws_infra", "relation": "IMPLEMENTATION_TARGET", "requires": {"access": "READ"}},
    ]
    assert doc["host"] == {"locators": {"ws_docs": "../docs"}} and doc["perspective"] == {"objective": "o"}


def test_preflight_planeja_a_composicao_so_como_verificacao(cenario, projeto_isolado, fake_seif, tmp_path, monkeypatch):
    import os

    from langchain_seif import seif_cli

    original = seif_cli.ambiente_seif
    monkeypatch.setattr(seif_cli, "ambiente_seif", lambda **k: {**original(**k), "FAKE_SEIF_LOG": os.environ["FAKE_SEIF_LOG"]})
    assert not {c for c in codigos(cenario["agente_id"]) if c.startswith("COMPOSICAO")}  # sem declaração
    declarar(projeto_isolado)
    pendente = codigos(cenario["agente_id"])
    assert pendente["COMPOSICAO_PENDENTE"] == "READY_WITH_UNKNOWNS"
    chamadas = [json.loads(linha)["args"] for linha in fake_seif.read_text().splitlines()]
    assert any(a[:2] == ["compose", "plan"] for a in chamadas)
    (tmp_path / ".fake-compose-ok").write_text("ws_docs ws_infra")  # o workspace do seif falso
    assert "COMPOSICAO_PENDENTE" not in codigos(cenario["agente_id"])

    from langchain_seif.config import get_settings

    monkeypatch.setenv("SEIF_BIN", "seif-inexistente-s16")
    get_settings.cache_clear()
    assert codigos(cenario["agente_id"])["COMPOSICAO_NAO_VERIFICADA"] == "READY_WITH_UNKNOWNS"
    declarar(projeto_isolado, {"workspaces": "errado"})
    assert codigos(cenario["agente_id"])["COMPOSICAO_INVALIDA"] == "BLOCKED"
    get_settings.cache_clear()


def test_cli_exporta_e_planeja(cenario, projeto_isolado, fake_seif, tmp_path):
    declarar(projeto_isolado)
    saida = tmp_path / "context-compose.yaml"
    resultado = CliRunner().invoke(app, ["composicao", "exportar", "--equipe", str(cenario["equipe_id"]),
                                         "--objetivo", "o", "--saida", str(saida), "--planejar"])
    assert resultado.exit_code == 0, resultado.output
    assert yaml.safe_load(saida.read_text())["version"] == "context-compose/v0"
    plano = json.loads(resultado.output)["plano"]
    assert plano["pure"] is True and {i["workspace_id"] for i in plano["items"]} == {"ws_docs", "ws_infra"}


def test_membros_do_workspace_como_condicao(fake_seif, tmp_path):
    ws = tmp_path / "container"
    ws.mkdir()
    assert membros_do_workspace(ws) is None  # fora de um contêiner
    (ws / ".fake-membros").write_text("docs\nframework\n")
    membros = membros_do_workspace(ws)
    assert membros == frozenset({"docs", "framework"})
    ctx = ContextoCondicao(workspace=ws, membros=lambda: membros)
    assert avaliar({"membro_presente": "docs"}, ctx) and not avaliar({"membro_presente": "outro"}, ctx)
    assert not avaliar({"membro_presente": "docs"}, ContextoCondicao(workspace=ws))  # sem fonte: falso
    assert not avaliar({"membro_presente": "docs"}, ContextoCondicao(workspace=ws, membros=lambda: None))


def test_pod_so_como_referencia_em_x_seif():
    from langchain_seif.adaptadores.seif_protocolo import ExtensaoSeif

    assert ExtensaoSeif.model_validate({"pod": "dono/pod-de-contexto"}).pod == "dono/pod-de-contexto"
    for ruim in ("sem-barra", "Dono/Pod", "a/b/c", "../x"):
        with pytest.raises(ValidationError):
            ExtensaoSeif.model_validate({"pod": ruim})
