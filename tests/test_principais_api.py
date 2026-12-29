from __future__ import annotations

from urllib.parse import quote

import pytest
from starlette.testclient import TestClient

from langchain_seif.main import app


@pytest.fixture
def client(monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("OPERATOR_TOKEN", "teste-operador")
    get_settings.cache_clear()
    try:
        yield TestClient(app, headers={"X-Operator-Token": "teste-operador"})
    finally:
        get_settings.cache_clear()


from langchain_seif.aceites import ARQUIVO_PRINCIPAIS, registrar_aceite
from langchain_seif.identidade import id_lcs
from langchain_seif.services.catalogo import criar_equipe
from langchain_seif.services.composicao import criar_agente


def test_api_cria_principal_sessao_e_recusa_delegacao_sem_grant(client, sessao, projeto_isolado):
    equipe = criar_equipe(sessao, nome="equipe-api")
    agente = criar_agente(sessao, equipe_id=equipe.id, nome="agente-api", modelo="fake")
    equipe_id = id_lcs("fixture", "equipe", "equipe-api")
    agente_id = id_lcs("fixture", "agente", "equipe-api", "agente-api")

    resposta = client.post("/api/principais", json={
        "nome": "coordenador-api", "modelo": "fake", "objetivo": "orquestrar",
        "equipes": [{"id": equipe_id, "efeitos": ["leitura"]}],
        "agentes": [{"id": agente_id, "efeitos": ["leitura", "delegacao"]}],
    })
    assert resposta.status_code == 201, resposta.text
    principal_id = resposta.json()["id"]
    assert principal_id == "lcs:fixture/principal/coordenador-api"
    assert resposta.json()["aceite_pendente"] is True

    caminho = quote(principal_id, safe="")
    escopo = client.get(f"/api/principais/{caminho}/escopo")
    assert escopo.status_code == 200, escopo.text
    assert escopo.json()["indisponivel"]

    sessao_principal = client.post(f"/api/principais/{caminho}/sessao")
    assert sessao_principal.status_code == 201, sessao_principal.text
    token = sessao_principal.json()["token"]
    assert token not in (projeto_isolado / ARQUIVO_PRINCIPAIS).read_text()

    negada = client.post(
        f"/api/principais/{caminho}/delegacoes",
        json={"destino_id": id_lcs("fixture", "agente", "outro", "nao-permitido"), "referencias": ["lcs:ref/1"]},
        headers={"X-Coordinator-Token": token},
    )
    assert negada.status_code == 403
    assert "delegacao_negada" in negada.text

    registrar_aceite(
        projeto_isolado, [ARQUIVO_PRINCIPAIS], quem="teste", motivo="aceite API", sessao=sessao
    )
    delegada = client.post(
        f"/api/principais/{caminho}/delegacoes",
        json={"destino_id": agente_id, "referencias": ["lcs:ref/1"]},
        headers={"X-Coordinator-Token": token},
    )
    assert delegada.status_code == 200, delegada.text
    assert delegada.json()["referencias"] == ["lcs:ref/1"]
    assert delegada.json()["autorizacao"]["status"] == "allowed"
    assert agente.id
