"""Opt-in dos hosts e origens do tailnet, sem abrir o modo loopback padrão."""

from pathlib import Path

from fastapi.testclient import TestClient

from langchain_seif.config import get_settings
from langchain_seif.main import app


def test_readme_studio_nao_publica_dominio_tailnet():
    readme = (Path(__file__).parents[1] / "studio" / "README.md").read_text(encoding="utf-8")
    assert "ts.net" not in readme


def test_sem_declaracao_continua_recusando_host_e_origem(projeto_isolado):
    cliente = TestClient(app)
    assert cliente.get("/api/rede-confiavel").json() == {"api": [], "workstation": []}
    assert cliente.get("/api/projeto", headers={"Host": "studio.node.example.invalid:8443"}).status_code == 421
    assert cliente.get("/api/projeto", headers={"Origin": "https://studio.node.example.invalid"}).status_code == 403


def test_host_origem_e_enderecos_declarados_no_projeto(projeto_isolado):
    (projeto_isolado / "projeto.yaml").write_text(
        "nome: fixture\nformato_versao: 1\n"
        "rede_confiavel:\n"
        "  hosts: [studio.node.example.invalid]\n"
        "  origens: [https://studio.node.example.invalid]\n",
        encoding="utf-8",
    )
    cliente = TestClient(app)
    origem = "https://studio.node.example.invalid"
    headers = {"Host": "studio.node.example.invalid:8443", "Origin": origem}
    assert cliente.get("/api/projeto", headers=headers).status_code == 200
    assert cliente.get("/api/projeto", headers={**headers, "Origin": "https://other.node.example.invalid"}).status_code == 403
    assert cliente.get("/api/projeto", headers={"Host": "evil.example:8443", "Origin": origem}).status_code == 421

    resposta = cliente.get("/api/rede-confiavel", headers=headers)
    assert resposta.status_code == 200
    assert resposta.json() == {
        "api": ["https://studio.node.example.invalid:8443"],
        "workstation": ["https://studio.node.example.invalid:10000"],
    }
    assert "token" not in resposta.text.lower()
    assert str(projeto_isolado) not in resposta.text


def test_declaracoes_de_ambiente_sao_mescladas_com_o_projeto(projeto_isolado, monkeypatch):
    (projeto_isolado / "projeto.yaml").write_text(
        "nome: fixture\nformato_versao: 1\n"
        "rede_confiavel:\n"
        "  hosts: [projeto.node.example.invalid]\n"
        "  origens: [https://studio.node.example.invalid]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LANGCHAIN_SEIF_API_HOSTS_PERMITIDOS", '["ambiente.node.example.invalid"]')
    monkeypatch.setenv("LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS", '["https://studio.node.example.invalid"]')
    get_settings.cache_clear()
    cliente = TestClient(app)

    assert cliente.get("/api/projeto", headers={"Host": "ambiente.node.example.invalid:8443"}).status_code == 200
    assert cliente.get("/api/projeto", headers={"Origin": "https://studio.node.example.invalid"}).status_code == 200
