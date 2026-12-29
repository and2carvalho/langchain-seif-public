"""Testes da API REST (sprint S3).

Usa TestClient com banco SQLite em memória. A dependência ``get_db`` do
aplicativo é sobrescrita para usar essa sessão em memória, de modo que
nenhum teste grava em ``seif_grafo.db`` nem exige rede ou LLM.
"""

from __future__ import annotations

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from langchain_seif.database import Base, criar_engine, get_db
from langchain_seif.main import app

# ---------------------------------------------------------------------------
# Fixture: banco em memória + override da dependência get_db
# ---------------------------------------------------------------------------


@pytest.fixture
def sessao_memoria(tmp_path) -> Generator[Session, None, None]:
    """Cria um banco SQLite em arquivo temporário e sobrescreve ``get_db`` no app.

    Cada chamada ao gerador de dependencia cria uma sessao nova, simulando o
    comportamento de producao (uma sessao por requisicao).
    """
    engine = criar_engine(f"sqlite:///{tmp_path / 'api-test.sqlite'}")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False)

    def _override_get_db() -> Generator[Session, None, None]:
        sessao = SessionLocal()
        try:
            yield sessao
        finally:
            sessao.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield SessionLocal()
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


TOKEN_OPERADOR = "segredo-operador"


@pytest.fixture
def client(sessao_memoria: Session, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    """Cliente do operador: as escritas do catálogo exigem ``X-Operator-Token`` em qualquer bind (F1)."""
    from langchain_seif.config import get_settings

    monkeypatch.setenv("OPERATOR_TOKEN", TOKEN_OPERADOR)
    get_settings.cache_clear()
    try:
        yield TestClient(app, headers={"X-Operator-Token": TOKEN_OPERADOR})
    finally:
        get_settings.cache_clear()


@pytest.fixture
def anonimo(client: TestClient) -> TestClient:
    """Mesmo servidor, sem credencial nenhuma."""
    return TestClient(app)


# ---------------------------------------------------------------------------
# Categorias
# ---------------------------------------------------------------------------


def test_criar_e_listar_categorias(client: TestClient):
    resp = client.post(
        "/api/categorias",
        json={"nome": "Identidade", "super_grupo": "cli", "cor": "#3b82f6"},
    )
    assert resp.status_code == 201, resp.text
    dados = resp.json()
    assert dados["nome"] == "Identidade"
    assert dados["super_grupo"] == "cli"
    assert "id" in dados

    resp = client.get("/api/categorias")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 1
    assert len(body["itens"]) >= 1


def test_categoria_super_grupo_invalido_retorna_422(client: TestClient):
    resp = client.post(
        "/api/categorias",
        json={"nome": "X", "super_grupo": "invalido"},
    )
    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# Sub-grupos
# ---------------------------------------------------------------------------


def test_criar_subgrupo(client: TestClient):
    cat = client.post(
        "/api/categorias",
        json={"nome": "Identidade", "super_grupo": "cli"},
    ).json()

    resp = client.post(
        "/api/subgrupos",
        json={"nome": "Assinatura", "categoria_id": cat["id"]},
    )
    assert resp.status_code == 201, resp.text
    dados = resp.json()
    assert dados["nome"] == "Assinatura"
    assert dados["categoria_id"] == cat["id"]


def test_subgrupo_categoria_inexistente_retorna_404(client: TestClient):
    resp = client.post(
        "/api/subgrupos",
        json={"nome": "X", "categoria_id": 99999},
    )
    assert resp.status_code == 404, resp.text


# ---------------------------------------------------------------------------
# Comandos
# ---------------------------------------------------------------------------


def test_criar_comando(client: TestClient):
    cat = client.post(
        "/api/categorias",
        json={"nome": "Identidade", "super_grupo": "cli"},
    ).json()

    resp = client.post(
        "/api/comandos",
        json={
            "nome": "seif init [path]",
            "categoria_id": cat["id"],
            "descricao": "Scaffolds um workspace SEIF",
            "executor": "cli",
            "efeito": "write",
        },
    )
    assert resp.status_code == 201, resp.text
    dados = resp.json()
    assert dados["nome"] == "seif init [path]"
    assert dados["efeito"] == "write"
    assert "id" in dados


def test_comando_categoria_inexistente_retorna_404(client: TestClient):
    resp = client.post(
        "/api/comandos",
        json={"nome": "seif x", "categoria_id": 99999},
    )
    assert resp.status_code == 404, resp.text


def test_comando_subgrupo_categoria_errada_retorna_409(client: TestClient):
    cat1 = client.post(
        "/api/categorias", json={"nome": "Cat1", "super_grupo": "cli"}
    ).json()
    cat2 = client.post(
        "/api/categorias", json={"nome": "Cat2", "super_grupo": "cli"}
    ).json()
    sub = client.post(
        "/api/subgrupos",
        json={"nome": "Sub", "categoria_id": cat1["id"]},
    ).json()

    resp = client.post(
        "/api/comandos",
        json={
            "nome": "seif x",
            "categoria_id": cat2["id"],
            "sub_grupo_id": sub["id"],
        },
    )
    assert resp.status_code == 409, resp.text


# ---------------------------------------------------------------------------
# Equipes e associação comando-equipe
# ---------------------------------------------------------------------------


def test_criar_equipe_associar_listar_remover_comando(client: TestClient):
    cat = client.post(
        "/api/categorias",
        json={"nome": "Identidade", "super_grupo": "cli"},
    ).json()
    comando = client.post(
        "/api/comandos",
        json={"nome": "seif init [path]", "categoria_id": cat["id"]},
    ).json()

    equipe = client.post(
        "/api/equipes", json={"nome": "Equipe A", "descricao": "desc"}
    )
    assert equipe.status_code == 201, equipe.text
    equipe_id = equipe.json()["id"]

    # Associar comando
    resp = client.put(
        f"/api/equipes/{equipe_id}/comandos/{comando['id']}"
    )
    assert resp.status_code == 204, resp.text
    # Listar equipes (o comando deve estar associado)
    resp = client.get("/api/equipes")
    assert resp.status_code == 200
    equipes = resp.json()["itens"]
    assert resp.json()["total"] >= 1
    assert any(e["id"] == equipe_id for e in equipes)

    # Desassociar
    resp = client.delete(
        f"/api/equipes/{equipe_id}/comandos/{comando['id']}"
    )
    assert resp.status_code == 204, resp.text


def test_equipe_rejeita_campo_legado(client: TestClient):
    resp = client.post(
        "/api/equipes",
        json={"nome": "Equipe legada", "adaptadores": {"assina" + "tura": "desligado"}},
    )
    assert resp.status_code == 422, resp.text


def test_equipe_inexistente_retorna_404(client: TestClient):
    resp = client.get("/api/equipes/99999")
    assert resp.status_code == 404, resp.text


# ---------------------------------------------------------------------------
# Relações: ciclo retorna 409, tipo invalido retorna 422
# ---------------------------------------------------------------------------


def test_relacao_ciclo_retorna_409(client: TestClient):
    cat = client.post(
        "/api/categorias",
        json={"nome": "Cat", "super_grupo": "cli"},
    ).json()
    c1 = client.post(
        "/api/comandos",
        json={"nome": "cmd A", "categoria_id": cat["id"]},
    ).json()
    c2 = client.post(
        "/api/comandos",
        json={"nome": "cmd B", "categoria_id": cat["id"]},
    ).json()

    # c1 -> c2 (fluxo)
    resp = client.post(
        "/api/relacoes",
        json={"origem_id": c1["id"], "destino_id": c2["id"], "tipo": "fluxo"},
    )
    assert resp.status_code == 201, resp.text

    # c2 -> c1 (fluxo) formaria ciclo
    resp = client.post(
        "/api/relacoes",
        json={"origem_id": c2["id"], "destino_id": c1["id"], "tipo": "fluxo"},
    )
    assert resp.status_code == 409, resp.text


def test_relacao_tipo_invalido_retorna_422(client: TestClient):
    cat = client.post(
        "/api/categorias",
        json={"nome": "Cat", "super_grupo": "cli"},
    ).json()
    c1 = client.post(
        "/api/comandos",
        json={"nome": "cmd A", "categoria_id": cat["id"]},
    ).json()
    c2 = client.post(
        "/api/comandos",
        json={"nome": "cmd B", "categoria_id": cat["id"]},
    ).json()

    resp = client.post(
        "/api/relacoes",
        json={
            "origem_id": c1["id"],
            "destino_id": c2["id"],
            "tipo": "invalido",
        },
    )
    assert resp.status_code == 422, resp.text


def test_persistencia_entre_requisicoes(client: TestClient):
    """Cria uma categoria em uma requisicao e ler em outra (sessao nova),
    verificando que o commit realmente persiste os dados."""
    resp = client.post(
        "/api/categorias",
        json={"nome": "Persistencia", "super_grupo": "cli", "cor": "#123456"},
    )
    assert resp.status_code == 201, resp.text
    categoria_id = resp.json()["id"]

    # Nova requisicao (nova sessao): a categoria deve estar persisted
    resp = client.get("/api/categorias")
    assert resp.status_code == 200
    ids = [c["id"] for c in resp.json()["itens"]]
    assert categoria_id in ids, f"Categoria id={categoria_id} nao foi persistida"


# ---------------------------------------------------------------------------
# Fontes, confiança e paginação (S3.2 / S5.1)
# ---------------------------------------------------------------------------


def test_post_fonte_forca_terceiro_quarentena_e_env_refs_vazio(client: TestClient, anonimo: TestClient):
    # POST sem token é recusado (401 no corpo padrão)
    resp_sem_tok = anonimo.post(
        "/api/fontes",
        json={
            "nome": "terceiro-x",
            "tipo": "mcp-stdio",
            "binario": "seif",
            "args": ["mcp", "serve"],
        },
    )
    assert resp_sem_tok.status_code == 401
    assert resp_sem_tok.json()["erro"]["codigo"] == "token_operador_invalido"

    resp = client.post(
        "/api/fontes",
        headers={"X-Operator-Token": "segredo-operador"},
        json={
            "nome": "terceiro-x",
            "tipo": "mcp-stdio",
            "binario": "seif",
            "args": ["mcp", "serve"],
            "confianca": "proprio",
            "estado": "liberado",
            "env_refs": ["EXEMPLO_AGENT_TOKEN"],
        },
    )
    assert resp.status_code == 201, resp.text
    dados = resp.json()
    assert dados["confianca"] == "terceiro"
    assert dados["estado"] == "quarentena"
    assert dados["env_refs"] == []
    assert dados["tipo"] == "mcp-stdio"
    assert dados["binario"] == "seif"

    # PATCH sem token falha com 401 no corpo padrão
    resp_unauth = anonimo.patch(
        f"/api/fontes/{dados['id']}",
        json={"confianca": "proprio", "estado": "liberado"},
    )
    assert resp_unauth.status_code == 401
    assert resp_unauth.json()["erro"]["codigo"] == "token_operador_invalido"

    # PATCH com token altera confianca, estado e env_refs
    resp_ok = client.patch(
        f"/api/fontes/{dados['id']}",
        headers={"X-Operator-Token": "segredo-operador"},
        json={
            "confianca": "proprio",
            "estado": "liberado",
            "env_refs": ["EXEMPLO_AGENT_TOKEN"],
        },
    )
    assert resp_ok.status_code == 200, resp_ok.text
    assert resp_ok.json()["confianca"] == "proprio"
    assert resp_ok.json()["estado"] == "liberado"
    assert resp_ok.json()["env_refs"] == ["EXEMPLO_AGENT_TOKEN"]


def test_listagens_devolvem_total_paginado(client: TestClient):
    for nome in ("Cat A", "Cat B", "Cat C"):
        r = client.post("/api/categorias", json={"nome": nome, "super_grupo": "cli"})
        assert r.status_code == 201

    resp = client.get("/api/categorias?limit=2&offset=0")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    assert body["limit"] == 2
    assert body["offset"] == 0
    assert body["paginas"] == 2
    assert len(body["itens"]) == 2


# ---------------------------------------------------------------------------
# Documentação automática
# ---------------------------------------------------------------------------


def test_docs_responde_200(client: TestClient):
    resp = client.get("/docs")
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# OpenAPI exportado está atualizado
# ---------------------------------------------------------------------------


def test_openapi_json_atualizado(client: TestClient):
    import json
    from pathlib import Path

    caminho = Path("docs/openapi.json")
    assert caminho.exists(), "docs/openapi.json não existe (rode scripts/export_openapi.py)"

    exportado = json.loads(caminho.read_text())
    atual = app.openapi()

    assert exportado == atual, (
        "docs/openapi.json está desatualizado. Rode scripts/export_openapi.py."
    )


def test_get_projeto_toolkits_e_toolkits_da_equipe(client: TestClient):
    projeto = client.get("/api/projeto")
    assert projeto.status_code == 200
    assert projeto.json()["nome"] == "fixture"
    assert client.get("/api/toolkits").json() == []
    assert client.get("/api/equipes/999999/toolkits").status_code == 404
