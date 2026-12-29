"""Critérios de isolamento e liberação da S5.2a."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import sessionmaker

from langchain_seif.database import (
    Base,
    criar_engine,
    criar_sessao_local,
    fechar_engines_projeto,
    get_db,
)
from langchain_seif.models import Categoria, Comando, Fonte, ToolkitRecord, toolkit_fonte
from langchain_seif.projects import abrir_projeto, novo_projeto, set_active_project
from langchain_seif.toolkits import Toolkit


def test_dois_projetos_nao_compartilham_toolkits(tmp_path: Path):
    p1 = tmp_path / "projeto-a"
    p2 = tmp_path / "projeto-b"
    novo_projeto(p1, nome="A")
    resumo = abrir_projeto(p1)
    assert "0 tools liberadas" in resumo["avisos"][0]
    with criar_sessao_local()() as sessao:
        assert sessao.query(Comando).count() >= 12
        assert sessao.query(Comando).filter(Comando.liberacao == "liberado").count() == 0
        sessao.add(ToolkitRecord(nome="privado-a"))
        sessao.commit()

    novo_projeto(p2, nome="B")
    assert (p2 / "skills" / "ancoragem-do-workspace" / "SKILL.md").is_file()
    with criar_sessao_local()() as sessao:
        nomes = set(sessao.scalars(select(ToolkitRecord.nome)))
    assert "seif" in nomes
    assert "privado-a" not in nomes
    fechar_engines_projeto(str(p1))
    fechar_engines_projeto(str(p2))
    set_active_project(None)


def test_projeto_legado_vazio_avisa_que_semente_falta(tmp_path: Path):
    projeto = tmp_path / "projeto-legado"
    (projeto / ".langchain-seif").mkdir(parents=True)
    (projeto / "projeto.yaml").write_text(
        "nome: legado\nformato_versao: 1\n", encoding="utf-8"
    )
    resumo = abrir_projeto(projeto)
    assert "toolkit seif: 0 tools (semente ainda não importada)" in resumo["avisos"]
    fechar_engines_projeto(str(projeto))
    set_active_project(None)


def test_toolkit_nao_devolve_comando_em_quarentena(tmp_path: Path, monkeypatch):
    projeto = tmp_path / "projeto"
    novo_projeto(projeto, nome="Projeto")
    with criar_sessao_local()() as sessao:
        categoria = Categoria(nome="Teste", super_grupo="cli")
        fonte = sessao.scalar(select(Fonte).where(Fonte.nome == "seif"))
        toolkit = sessao.scalar(select(ToolkitRecord).where(ToolkitRecord.nome == "seif"))
        comando = Comando(
            nome="quarentena", nome_tool="tool_quarentena", executor="cli",
            fonte=fonte, categoria=categoria, liberacao="quarentena",
            efeito_classificado=False,
        )
        outra_categoria = Categoria(nome="Outra", super_grupo="cli")
        fora_do_filtro = Comando(
            nome="fora do filtro", nome_tool="tool_fora_filtro", executor="cli",
            fonte=fonte, categoria=outra_categoria, liberacao="liberado",
            efeito_classificado=True,
        )
        obsoleto = Comando(
            nome="obsoleto", nome_tool="tool_obsoleto", executor="cli",
            fonte=fonte, categoria=categoria, liberacao="liberado",
            efeito_classificado=True, obsoleto=True,
        )
        permitido = Comando(
            nome="permitido", nome_tool="tool_permitido", executor="cli",
            fonte=fonte, categoria=categoria, liberacao="liberado",
            efeito_classificado=True,
        )
        sessao.add_all([comando, fora_do_filtro, obsoleto, permitido])
        sessao.flush()
        sessao.execute(
            update(toolkit_fonte)
            .where(
                toolkit_fonte.c.toolkit_id == toolkit.id,
                toolkit_fonte.c.fonte_id == fonte.id,
            )
            .values(filtro_categorias=[categoria.id])
        )
        sessao.commit()
        from langchain_seif import toolkits as toolkit_module

        monkeypatch.setattr(toolkit_module, "construir_tool", lambda cmd: cmd.nome_tool)
        assert Toolkit(toolkit_id=toolkit.id, sessao=sessao).get_tools() == ["tool_permitido"]
    fechar_engines_projeto(str(projeto))
    set_active_project(None)


def test_checkpointer_usa_arquivo_do_projeto(tmp_path: Path):
    from langchain_seif.projects import abrir_checkpointer

    projeto = tmp_path / "projeto-checkpoint"
    novo_projeto(projeto, nome="Checkpoint")
    with abrir_checkpointer() as saver:
        assert saver is not None
    assert (projeto / ".langchain-seif" / "checkpoints.sqlite").is_file()
    fechar_engines_projeto(str(projeto))
    set_active_project(None)


@pytest.fixture
def api_client(tmp_path: Path, monkeypatch):
    from langchain_seif.config import get_settings
    from langchain_seif.main import app

    monkeypatch.setenv("OPERATOR_TOKEN", "token-teste")
    get_settings.cache_clear()

    engine = criar_engine(f"sqlite:///{tmp_path / 'projeto-fixture' / '.langchain-seif' / 'projeto.sqlite'}")
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine, autoflush=False)

    def override_db():
        with session_local() as sessao:
            try:
                yield sessao
                sessao.commit()
            except Exception:
                sessao.rollback()
                raise

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as cliente:
            cliente.app.state.api_sessionmaker = session_local
            yield cliente
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


@pytest.fixture
def token_operador(monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("OPERATOR_TOKEN", "token-teste")
    get_settings.cache_clear()
    yield {"X-Operator-Token": "token-teste"}
    get_settings.cache_clear()


def test_escrita_de_toolkit_exige_token(api_client: TestClient, token_operador):
    assert api_client.post("/api/toolkits", json={"nome": "novo"}).status_code == 401
    assert api_client.put("/api/toolkits/1", json={"nome": "novo"}).status_code == 401
    assert api_client.delete("/api/toolkits/1").status_code == 401


def test_validacao_e_conflito_de_nome_de_toolkit(api_client: TestClient, token_operador):
    assert api_client.post("/api/toolkits", json={"fontes": [{}]}, headers=token_operador).status_code == 422
    assert api_client.post("/api/toolkits", json={"nome": "inválido", "fontes": 5}, headers=token_operador).status_code == 422
    assert api_client.post("/api/toolkits", json={"nome": "abc", "fontes": [{"fonte_id": "abc"}]}, headers=token_operador).status_code == 422
    assert api_client.post("/api/toolkits", json={"nome": "   "}, headers=token_operador).status_code == 422
    criado = api_client.post("/api/toolkits", json={"nome": "alpha"}, headers=token_operador)
    assert criado.status_code == 200
    toolkit_id = criado.json()["id"]
    assert api_client.post("/api/toolkits", json={"nome": "alpha"}, headers=token_operador).status_code == 409
    outro = api_client.post("/api/toolkits", json={"nome": "beta"}, headers=token_operador)
    assert outro.status_code == 200
    assert api_client.put(f"/api/toolkits/{toolkit_id}", json={"nome": " "}, headers=token_operador).status_code == 422
    assert api_client.put(f"/api/toolkits/{outro.json()['id']}", json={"nome": "alpha"}, headers=token_operador).status_code == 409


def test_get_projeto_sem_projeto_retorna_404(api_client: TestClient, monkeypatch):
    import langchain_seif.api as api_module

    monkeypatch.setattr(api_module, "get_project_root", lambda: None)
    response = api_client.get("/api/projeto")
    assert response.status_code == 404


def test_api_associa_e_substitui_toolkits_de_equipe(api_client: TestClient, token_operador):
    equipe = api_client.post("/api/equipes", json={"nome": "equipe-api"}, headers=token_operador)
    assert equipe.status_code == 201
    toolkit = api_client.post("/api/toolkits", json={"nome": "api-toolkit"}, headers=token_operador)
    assert toolkit.status_code == 200
    equipe_id = equipe.json()["id"]
    toolkit_id = toolkit.json()["id"]
    assert api_client.post(f"/api/equipes/{equipe_id}/toolkits", json={"toolkit_ids": [toolkit_id]}).status_code == 401
    associado = api_client.post(
        f"/api/equipes/{equipe_id}/toolkits", json={"toolkit_ids": [toolkit_id]}, headers=token_operador
    )
    assert associado.status_code == 200
    assert [item["id"] for item in associado.json()] == [toolkit_id]
    substituido = api_client.put(
        f"/api/equipes/{equipe_id}/toolkits", json={"toolkit_ids": []}, headers=token_operador
    )
    assert substituido.status_code == 200
    assert substituido.json() == []


def test_api_liberacao_exige_token_e_persiste_em_arquivo(
    api_client: TestClient, token_operador
):
    import yaml

    from langchain_seif.aceites import arquivos_pendentes, registrar_aceite
    from langchain_seif.liberacoes import ler_liberacoes
    from langchain_seif.projects import get_project_root

    projeto = get_project_root()
    (projeto / "fontes" / "seif").mkdir(parents=True, exist_ok=True)
    (projeto / "fontes" / "seif" / "efeitos.yaml").write_text(
        yaml.safe_dump({"versao": 1, "padroes": {}, "classificacoes": {}}),
        encoding="utf-8",
    )
    from langchain_seif.liberacoes import gravar_liberacoes

    gravar_liberacoes([], projeto)
    with api_client.app.state.api_sessionmaker() as sessao:
        registrar_aceite(
            projeto,
            quem="teste",
            motivo="fixture confiável",
            sessao=sessao,
        )
    categoria = api_client.post(
        "/api/categorias", json={"nome": "Liberacao", "super_grupo": "cli"}, headers=token_operador
    ).json()
    resposta_comando = api_client.post("/api/comandos", json={
        "nome": "teste liberacao", "categoria_id": categoria["id"], "efeito": "read"
    }, headers=token_operador)
    assert resposta_comando.status_code == 201, resposta_comando.text
    comando = resposta_comando.json()
    rota = f"/api/comandos/{comando['id']}"
    payload = {"liberacao": "liberado", "efeito_classificado": True, "motivo": "teste"}
    assert api_client.patch(rota, json=payload).status_code == 401
    liberado = api_client.patch(rota, json=payload, headers=token_operador)
    assert liberado.status_code == 200
    registros = ler_liberacoes(projeto)
    assert registros[0]["estado"] == "liberado"
    assert registros[0]["efeito_classificado"] is True
    with api_client.app.state.api_sessionmaker() as sessao:
        assert arquivos_pendentes(projeto, sessao) == []
