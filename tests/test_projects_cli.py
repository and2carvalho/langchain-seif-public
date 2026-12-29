"""Descoberta de projetos e CLI mínima S5.2a (itens 2 e 3)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.config import get_settings
from langchain_seif.database import (
    criar_sessao_local,
    fechar_engines_projeto,
    get_database_url,
)
from langchain_seif.models import Comando, ToolkitRecord
from langchain_seif.projects import abrir_projeto, listar_projetos, novo_projeto, set_active_project

runner = CliRunner()


def test_novo_projeto_cli_cria_estrutura_e_banco_projeto(tmp_path: Path):
    pasta = tmp_path / "cliente-a"
    resultado = runner.invoke(app, ["projeto", "novo", str(pasta), "--nome", "Cliente A"])
    assert resultado.exit_code == 0, resultado.output
    assert (pasta / "projeto.yaml").is_file()
    assert (pasta / ".langchain-seif" / "projeto.sqlite").is_file()
    assert (pasta / ".langchain-seif" / "checkpoints.sqlite").is_file()
    assert (pasta / "fontes" / "seif" / "fonte.yaml").is_file()
    assert (pasta / "context").is_dir()
    assert (pasta / "releases").is_dir()
    assert ".langchain-seif/" in (pasta / ".gitignore").read_text()
    assert get_database_url().endswith(".langchain-seif/projeto.sqlite")
    assert get_settings().DATABASE_URL == get_database_url()
    from langchain_seif.models import Comando

    with criar_sessao_local()() as sessao:
        assert sessao.query(Comando).filter(Comando.liberacao == "liberado").count() == 0
    assert yaml.safe_load((pasta / "liberacoes.yaml").read_text(encoding="utf-8"))["liberacoes"] == []


def test_novo_projeto_com_estado_configurado_fora_da_raiz(monkeypatch, tmp_path: Path):
    pasta = tmp_path / "cliente-externo"
    estado = tmp_path / "estado-compartilhado"
    monkeypatch.setenv("LANGCHAIN_SEIF_STATE_DIR", str(estado))
    get_settings.cache_clear()
    try:
        novo_projeto(pasta, nome="Cliente externo", sem_seif=True)
        assert not (pasta / ".langchain-seif").exists()
        assert (estado / "projeto.sqlite").is_file()
        assert (estado / "checkpoints.sqlite").is_file()
    finally:
        fechar_engines_projeto(str(estado))
        get_settings.cache_clear()


def test_novo_projeto_perfil_leitura_e_sem_seif(tmp_path: Path):
    leitura = novo_projeto(tmp_path / "leitura", nome="Leitura", liberar="leitura")
    with criar_sessao_local()() as sessao:
        comandos = list(sessao.query(Comando))
        assert comandos
        assert all(
            comando.liberacao == "liberado"
            and comando.efeito == "read"
            and comando.efeito_classificado
            for comando in comandos
            if comando.liberacao == "liberado"
        )
        assert any(comando.liberacao == "liberado" for comando in comandos)
    fechar_engines_projeto(leitura["caminho"])

    sem_seif = novo_projeto(tmp_path / "sem-seif", nome="Sem SEIF", sem_seif=True)
    assert sem_seif["seif_habilitado"] is False
    assert not (Path(sem_seif["caminho"]) / "fontes" / "seif").exists()
    with criar_sessao_local()() as sessao:
        # Sem catálogo SEIF resta só a tool interna do framework, em quarentena.
        assert [(c.nome_tool, c.liberacao) for c in sessao.query(Comando)] == [
            ("escrever_contexto", "quarentena")
        ]
        assert sessao.query(ToolkitRecord).count() == 0
    fechar_engines_projeto(sem_seif["caminho"])


def test_perfil_leitura_pela_cli_exige_token_e_aplica_classificadas(tmp_path: Path, monkeypatch):
    projeto = tmp_path / "projeto-perfil"
    novo_projeto(projeto, nome="Perfil")
    monkeypatch.setenv("OPERATOR_TOKEN", "token-operador")
    get_settings.cache_clear()
    try:
        resultado = runner.invoke(
            app,
            ["projeto", "liberar", "--perfil", "leitura", "--motivo", "perfil teste"],
        )
        assert resultado.exit_code == 0, resultado.output
    finally:
        get_settings.cache_clear()
    with criar_sessao_local()() as sessao:
        liberados = list(sessao.query(Comando).filter(Comando.liberacao == "liberado"))
        assert liberados
        assert all(item.efeito == "read" and item.efeito_classificado for item in liberados)
    fechar_engines_projeto(str(projeto))


def test_dois_projetos_isolam_banco_e_snapshot_de_fonte(tmp_path: Path):
    a = novo_projeto(tmp_path / "a", nome="A")
    url_a = get_database_url()
    b = novo_projeto(tmp_path / "b", nome="B")
    url_b = get_database_url()
    assert url_a != url_b
    assert a["caminho"] != b["caminho"]
    arquivo_a = Path(a["caminho"]) / "fontes" / "seif" / "fonte.yaml"
    arquivo_b = Path(b["caminho"]) / "fontes" / "seif" / "fonte.yaml"
    original_b = arquivo_b.read_text(encoding="utf-8")
    arquivo_a.write_text("alterado apenas no projeto A\n", encoding="utf-8")
    assert arquivo_b.read_text(encoding="utf-8") == original_b


def test_abrir_projeto_sobe_dos_subdiretorios(tmp_path: Path):
    pasta = tmp_path / "projeto"
    novo_projeto(pasta, nome="Descoberta")
    subdir = pasta / "context" / "nested"
    subdir.mkdir(parents=True)
    aberto = abrir_projeto(subdir)
    assert aberto["nome"] == "Descoberta"
    assert Path(aberto["caminho"]) == pasta.resolve()


def test_abrir_projeto_recusa_formato_desconhecido(tmp_path: Path):
    pasta = tmp_path / "futuro"
    pasta.mkdir()
    (pasta / "projeto.yaml").write_text(
        "nome: Futuro\nformato_versao: 999\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="formato_versao"):
        abrir_projeto(pasta)


def test_abrir_projeto_sem_manifesto_da_erro_claro(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="projeto.yaml"):
        abrir_projeto(tmp_path)


def test_listar_projetos_cli_varre_filhos_diretos(tmp_path: Path):
    pasta = tmp_path / "clientes"
    pasta.mkdir()
    novo_projeto(pasta / "um", nome="Um")
    novo_projeto(pasta / "dois", nome="Dois")
    sub = pasta / "terceiro" / "aninhado"
    novo_projeto(sub, nome="Aninhado")
    itens = listar_projetos(pasta)
    assert [item["nome"] for item in itens] == ["Dois", "Um"]
    resultado = runner.invoke(app, ["projeto", "listar", str(pasta)])
    assert resultado.exit_code == 0, resultado.output
    assert "Dois" in resultado.output and "Um" in resultado.output
    assert "Aninhado" not in resultado.output


def test_projeto_abrir_cli_valida_manifesto(tmp_path: Path):
    pasta = tmp_path / "cli-open"
    novo_projeto(pasta, nome="CLI Open")
    resultado = runner.invoke(app, ["projeto", "abrir", str(pasta / "context")])
    assert resultado.exit_code == 0, resultado.output
    assert "CLI Open" in resultado.output


def test_servir_requer_projeto_valido_e_aponta_para_langchain_seif(monkeypatch, tmp_path):
    pasta = tmp_path / "servir"
    novo_projeto(pasta, nome="Servidor")
    import uvicorn

    chamada = {}
    monkeypatch.setattr(uvicorn, "run", lambda target, **kwargs: chamada.update(target=target, **kwargs))
    resultado = runner.invoke(app, ["servir", "--projeto", str(pasta)])
    assert resultado.exit_code == 0, resultado.output
    assert chamada["target"] == "langchain_seif.main:app"


def test_database_url_exige_projeto_ativo():
    anterior = set_active_project(None)
    try:
        with pytest.raises(RuntimeError, match="Nenhum projeto langchain-seif aberto"):
            get_database_url()
    finally:
        set_active_project(anterior)


def test_langchain_seif_projeto_define_o_projeto_ativo(monkeypatch, tmp_path: Path):
    projeto = tmp_path / "ambiente"
    novo_projeto(projeto, nome="Env")
    monkeypatch.setenv("LANGCHAIN_SEIF_PROJETO", str(projeto))
    from langchain_seif.config import get_settings

    get_settings.cache_clear()
    anterior = set_active_project(None)
    try:
        assert get_database_url().endswith("ambiente/.langchain-seif/projeto.sqlite")
    finally:
        set_active_project(anterior)
        get_settings.cache_clear()


def test_reconstruir_forcar_exige_token_de_operador(monkeypatch, projeto_isolado: Path):
    from langchain_seif.config import Settings

    monkeypatch.setattr(
        "langchain_seif.config.get_settings", lambda: Settings(OPERATOR_TOKEN=None)
    )
    raiz = projeto_isolado
    resultado = runner.invoke(
        app,
        ["projeto", "reconstruir", str(raiz), "--forcar"],
    )
    monkeypatch.undo()  # o teardown de projeto_isolado chama get_settings.cache_clear()
    assert resultado.exit_code != 0
    assert "OPERATOR_TOKEN" in resultado.output
