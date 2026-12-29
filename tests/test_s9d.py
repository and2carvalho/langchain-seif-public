"""S9d: servidor exposto exige os dois tokens e autentica leituras; 409 do chat só com códigos."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from helpers_agente import Cenario

from langchain_seif.database import criar_sessao_local, get_db
from langchain_seif.main import app
from langchain_seif.security import exigir_tokens_para_expor


@pytest.fixture
def cliente(projeto_isolado):
    def sessao_do_projeto():
        with criar_sessao_local()() as s:
            yield s

    app.dependency_overrides[get_db] = sessao_do_projeto
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _env(monkeypatch, **valores):
    from langchain_seif.config import get_settings

    for chave, valor in valores.items():
        if valor is None:
            monkeypatch.delenv(chave, raising=False)
        else:
            monkeypatch.setenv(chave, valor)
    get_settings.cache_clear()


def test_projeto_nao_devolve_caminho_absoluto(cliente, projeto_isolado):
    corpo = cliente.get("/api/projeto").json()
    assert corpo["nome"] == "fixture" and str(projeto_isolado) not in json.dumps(corpo)


def test_loopback_mantem_leituras_abertas(cliente, monkeypatch):
    _env(monkeypatch, LANGCHAIN_SEIF_SERVIDOR_EXPOSTO=None)
    assert cliente.get("/api/liberacoes/resumo").status_code == 200
    assert cliente.get("/api/projeto").status_code == 200


def test_exposto_exige_operador_nas_leituras_e_nao_aceita_consumidor(cliente, monkeypatch):
    _env(monkeypatch, LANGCHAIN_SEIF_SERVIDOR_EXPOSTO="1", OPERATOR_TOKEN="op", CONSUMER_TOKEN="co")
    try:
        for rota in ("/api/projeto", "/api/liberacoes/resumo", "/api/equipes", "/api/comandos"):
            assert cliente.get(rota).status_code == 401, rota
            assert cliente.get(rota, headers={"X-Consumer-Token": "co"}).status_code == 401, rota
            assert cliente.get(rota, headers={"X-Operator-Token": "op"}).status_code == 200, rota
        assert cliente.post("/api/equipes", json={"nome": "x"}).status_code == 401
        # rotas de consumo seguem com o token de consumidor
        assert cliente.get("/api/chats/1/eventos", headers={"X-Consumer-Token": "co"}).status_code == 404
        assert cliente.get("/api/chats/1/eventos", headers={"X-Operator-Token": "op"}).status_code == 401
    finally:
        _env(monkeypatch, LANGCHAIN_SEIF_SERVIDOR_EXPOSTO=None)


def test_servir_fora_do_loopback_exige_dois_tokens_distintos(monkeypatch):
    _env(monkeypatch, OPERATOR_TOKEN=None, CONSUMER_TOKEN=None)
    exigir_tokens_para_expor("127.0.0.1")
    for host in ("0.0.0.0", "192.168.0.10"):
        with pytest.raises(ValueError, match="OPERATOR_TOKEN e CONSUMER_TOKEN"):
            exigir_tokens_para_expor(host)
    _env(monkeypatch, OPERATOR_TOKEN="igual", CONSUMER_TOKEN="igual")
    with pytest.raises(ValueError, match="diferentes"):
        exigir_tokens_para_expor("0.0.0.0")
    _env(monkeypatch, OPERATOR_TOKEN="op", CONSUMER_TOKEN="co")
    exigir_tokens_para_expor("0.0.0.0")

    from typer.testing import CliRunner

    from langchain_seif.cli import app as cli

    _env(monkeypatch, OPERATOR_TOKEN=None, CONSUMER_TOKEN=None)
    resultado = CliRunner().invoke(cli, ["servir", "--host", "0.0.0.0"])
    assert resultado.exit_code != 0 and "OPERATOR_TOKEN" in resultado.output


def test_409_do_chat_mostra_so_codigos_ao_consumidor(cliente, sessao, projeto_isolado, monkeypatch):
    _env(monkeypatch, CONSUMER_TOKEN="co", OPERATOR_TOKEN="op")
    c = Cenario(sessao, consumer="vendas")
    c.tool("ferramenta_secreta", liberacao="quarentena")
    sessao.commit()
    resposta = cliente.post("/api/chats", json={"equipe_id": c.equipe.id, "objetivo": "o"},
                            headers={"X-Consumer-Token": "co"})
    assert resposta.status_code == 409
    texto = resposta.text
    motivos = resposta.json()["erro"]["motivos"]
    assert set(next(iter(motivos.values()))) >= {"TOOL_NAO_LIBERADA", "CONSUMER_SEM_CONTEXTO"}
    assert "ferramenta_secreta" not in texto and "context/vendas" not in texto and str(projeto_isolado) not in texto
