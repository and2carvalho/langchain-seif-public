"""Aceite local impede que arquivos versionados concedam autoridade por checksum."""

from __future__ import annotations

from pathlib import Path

import yaml
from sqlalchemy import select
from typer.testing import CliRunner

from langchain_seif.cli import app
from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.liberacoes import gravar_liberacoes
from langchain_seif.models import Categoria, Comando, Fonte
from langchain_seif.projects import novo_projeto

runner = CliRunner()


def _novo(tmp_path: Path) -> Path:
    raiz = tmp_path / "projeto"
    novo_projeto(raiz, nome="Projeto de aceite")
    return raiz


def _comando(nome: str) -> dict | None:
    with criar_sessao_local()() as sessao:
        comando = sessao.scalar(
            select(Comando).where((Comando.nome_tool == nome) | (Comando.nome == nome))
        )
        if comando is None:
            return None
        return {
            "nome": comando.nome,
            "nome_tool": comando.nome_tool,
            "fonte": comando.fonte.nome if comando.fonte else None,
            "contrato_digest": comando.contrato_digest,
            "liberacao": comando.liberacao,
            "efeito_classificado": comando.efeito_classificado,
            "efeito": comando.efeito,
        }


def test_liberacoes_forjadas_com_digest_recalculado_nao_liberam(tmp_path: Path):
    raiz = _novo(tmp_path)
    comando = _comando("seif_init")
    assert comando is not None
    estado_original = comando["liberacao"]
    gravar_liberacoes([{
        "fonte": comando["fonte"],
        "nome": comando["nome_tool"] or comando["nome"],
        "contrato_digest": comando["contrato_digest"],
        "estado": "liberado",
        "efeito_classificado": True,
        "quem": "autor de clone",
        "quando": "2026-12-03T00:00:00+00:00",
        "motivo": "forjado com digest recalculado",
    }], raiz)

    from langchain_seif.catalog_sync import reconstruir_banco

    resumo = reconstruir_banco()
    assert resumo["pendente_de_aceite"]
    assert any(
        mudanca.get("comando") == "seif_init"
        and mudanca.get("estado_proposto") == "liberado"
        for pendencia in resumo["pendente_de_aceite"]
        for mudanca in pendencia["mudancas"]
    )
    recarregado = _comando("seif_init")
    assert recarregado["liberacao"] == estado_original == "quarentena"
    assert recarregado["efeito_classificado"] is False


def test_efeito_proposto_nao_aplica_ate_aceite_com_token(
    tmp_path: Path, monkeypatch
):
    from langchain_seif.config import get_settings

    raiz = _novo(tmp_path)
    comando = _comando("memory_query")
    assert comando is not None and comando["efeito"] == "write"
    caminho = raiz / "fontes" / "seif" / "efeitos.yaml"
    dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    dados["classificacoes"]["memory_query"]["efeito"] = "read"
    caminho.write_text(yaml.safe_dump(dados, sort_keys=False, allow_unicode=True), encoding="utf-8")

    from langchain_seif.catalog_sync import reconstruir_banco

    resumo = reconstruir_banco()
    atual = _comando("memory_query")
    assert atual["efeito"] == "write"
    assert any(
        mudanca.get("comando") == "memory_query"
        and mudanca.get("efeito_atual") == "write"
        and mudanca.get("efeito_proposto") == "read"
        for pendencia in resumo["pendente_de_aceite"]
        for mudanca in pendencia["mudancas"]
    )

    monkeypatch.setenv("OPERATOR_TOKEN", "token-de-teste")
    get_settings.cache_clear()
    try:
        aceito = runner.invoke(app, [
            "projeto", "aceitar", "--projeto", str(raiz),
            "--arquivo", "fontes/seif/efeitos.yaml",
            "--motivo", "revisão da classificação",
        ])
        assert aceito.exit_code == 0, aceito.output
    finally:
        get_settings.cache_clear()
    assert _comando("memory_query")["efeito"] == "read"
    fechar_engines_projeto(str(raiz))


def test_classificacao_python_e_reconstruida_somente_apos_aceite(
    tmp_path: Path, monkeypatch
):
    from langchain_seif.catalog_sync import reconstruir_banco
    from langchain_seif.config import get_settings
    from langchain_seif.services.catalogo import classificar_comando

    raiz = _novo(tmp_path)
    fontes_dir = raiz / "fontes"
    (fontes_dir / "python-local").mkdir()
    with criar_sessao_local()() as sessao:
        fonte = Fonte(nome="python-local", tipo="python", confianca="proprio")
        categoria = Categoria(nome="Python local", super_grupo="cli")
        categoria_cli = Categoria(nome="CLI local", super_grupo="cli")
        sessao.add_all([fonte, categoria, categoria_cli])
        sessao.flush()
        comando = Comando(
            nome="summarize",
            nome_tool="summarize",
            executor="python",
            fonte_id=fonte.id,
            categoria_id=categoria.id,
            liberacao="quarentena",
            efeito="write",
            efeito_classificado=False,
        )
        sessao.add(comando)
        sessao.flush()
        comando_cli = Comando(
            nome="summarize",
            nome_tool=None,
            executor="cli",
            fonte_id=fonte.id,
            categoria_id=categoria_cli.id,
            liberacao="quarentena",
            efeito="write",
            efeito_classificado=False,
        )
        sessao.add(comando_cli)
        sessao.flush()
        comando_cli_id = comando_cli.id
        classificar_comando(
            sessao,
            comando.id,
            efeito="read",
            efeito_classificado=True,
            liberacao="liberado",
            aprovacao="nenhuma",
            motivo="Função de leitura do fixture.",
            revisor="operador de teste",
        )
        comando_id = comando.id
        sessao.commit()

    arquivo = "fontes/python-local/efeitos.yaml"
    dados = yaml.safe_load((raiz / arquivo).read_text(encoding="utf-8"))
    assert dados["classificacoes"]["summarize"]["tipo"] == "python"

    # Simula a reconstrução em uma cópia sem estado local da classificação.
    with criar_sessao_local()() as sessao:
        comando = sessao.get(Comando, comando_id)
        comando.efeito = "write"
        comando.efeito_classificado = False
        comando.liberacao = "quarentena"
        sessao.commit()

    proposta = reconstruir_banco()
    assert any(
        mudanca.get("comando") == "summarize"
        and mudanca.get("efeito_atual") == "write"
        and mudanca.get("efeito_proposto") == "read"
        for pendencia in proposta["pendente_de_aceite"]
        for mudanca in pendencia["mudancas"]
    )
    with criar_sessao_local()() as sessao:
        comando = sessao.get(Comando, comando_id)
        comando_cli = sessao.get(Comando, comando_cli_id)
        assert comando.executor == "python"
        assert comando.efeito == "write"
        assert comando.efeito_classificado is False
        assert comando_cli.executor == "cli"
        assert comando_cli.efeito == "write"
        assert comando_cli.efeito_classificado is False

    monkeypatch.setenv("OPERATOR_TOKEN", "token-de-teste")
    get_settings.cache_clear()
    try:
        aceito = runner.invoke(app, [
            "projeto", "aceitar", "--projeto", str(raiz),
            "--arquivo", arquivo,
            "--motivo", "revisão explícita do efeito Python",
        ])
        assert aceito.exit_code == 0, aceito.output
    finally:
        get_settings.cache_clear()
    with criar_sessao_local()() as sessao:
        comando = sessao.get(Comando, comando_id)
        comando_cli = sessao.get(Comando, comando_cli_id)
        assert comando.executor == "python"
        assert comando.efeito == "read"
        assert comando.efeito_classificado is True
        assert comando.liberacao == "quarentena"
        assert comando_cli.executor == "cli"
        assert comando_cli.efeito == "write"
        assert comando_cli.efeito_classificado is False
    fechar_engines_projeto(str(raiz))


def test_sync_catalog_report_nao_aplica_arquivo_pendente(tmp_path: Path, monkeypatch):
    raiz = _novo(tmp_path)
    arquivo = raiz / "fontes" / "seif" / "efeitos.yaml"
    dados = yaml.safe_load(arquivo.read_text(encoding="utf-8"))
    dados["classificacoes"]["memory_query"]["efeito"] = "read"
    arquivo.write_text(yaml.safe_dump(dados, sort_keys=False, allow_unicode=True), encoding="utf-8")

    import sys

    import langchain_seif.catalog_sync as sync

    monkeypatch.setattr(sys, "argv", ["sync_catalog", "--report"])
    assert sync.main() == 1
    assert _comando("memory_query")["efeito"] == "write"
    fechar_engines_projeto(str(raiz))


def test_projeto_aceitar_sem_token_e_recusado(tmp_path: Path, monkeypatch):
    from langchain_seif.config import Settings, get_settings

    raiz = _novo(tmp_path)
    monkeypatch.setattr(
        "langchain_seif.config.get_settings", lambda: Settings(OPERATOR_TOKEN=None)
    )
    resultado = runner.invoke(app, [
        "projeto", "aceitar", "--projeto", str(raiz), "--motivo", "sem autorização"
    ])
    monkeypatch.undo()  # sem o get_settings falso, o teardown de projeto_isolado chama cache_clear()
    assert resultado.exit_code != 0
    assert "OPERATOR_TOKEN" in resultado.output
    get_settings.cache_clear()
    fechar_engines_projeto(str(raiz))


def test_clone_sem_banco_local_reconstroi_em_quarentena_e_sai_com_erro(tmp_path: Path):
    raiz = _novo(tmp_path)
    fechar_engines_projeto(str(raiz))
    (raiz / ".langchain-seif" / "projeto.sqlite").unlink()

    resultado = runner.invoke(app, ["projeto", "reconstruir", str(raiz)])
    assert resultado.exit_code == 1, resultado.output
    assert "pendente_de_aceite" in resultado.output
    with criar_sessao_local()() as sessao:
        assert sessao.query(Comando).count() > 0
        assert sessao.query(Comando).filter(Comando.liberacao != "quarentena").count() == 0
        # Sem arquivo do clone, só tools da fonte nucleo (classificadas pelo código do pacote).
        classificados = sessao.query(Comando).filter(Comando.efeito_classificado.is_(True)).all()
        assert classificados
        assert all(c.fonte is not None and c.fonte.nome == "nucleo" for c in classificados)
    fechar_engines_projeto(str(raiz))
