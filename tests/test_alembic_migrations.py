"""Testes das migrations versionadas Alembic (c20-decision-2026-12-28-sweep-lote-2#26)."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.engine import URL

from langchain_seif import models  # noqa: F401
from langchain_seif.database import (
    ALEMBIC_DECISION_ID,
    _alembic_config,
    aplicar_migracoes,
    criar_engine,
    revisao_atual,
)
from langchain_seif.models import Categoria, Comando, Fonte, SubGrupo


def test_alembic_banco_novo_sobe_para_baseline_e_idempotente(tmp_path: Path):
    assert ALEMBIC_DECISION_ID == "c20-decision-2026-12-28-sweep-lote-2#26"
    db = tmp_path / "novo.sqlite"
    engine = criar_engine(f"sqlite:///{db}")
    try:
        assert revisao_atual(engine) is None
        assert aplicar_migracoes(engine) == "upgraded"
        assert revisao_atual(engine) == "0001_baseline"
        # Segunda execução é idempotente
        assert aplicar_migracoes(engine) == "upgraded"
        assert revisao_atual(engine) == "0001_baseline"
    finally:
        engine.dispose()


def test_alembic_config_preserva_percent_encoding_da_url():
    url = URL.create(
        "postgresql+psycopg",
        username="user",
        password="p%ssword",
        host="localhost",
        database="db",
    )
    engine = create_engine(url)
    try:
        rendered = engine.url.render_as_string(hide_password=False)
        assert _alembic_config(engine.url).get_main_option("sqlalchemy.url") == rendered
    finally:
        engine.dispose()


def test_alembic_banco_legado_preserva_dados_e_cria_tabelas_ausentes(tmp_path: Path):
    db = tmp_path / "legado.sqlite"
    engine = criar_engine(f"sqlite:///{db}")
    try:
        for tabela in (Categoria.__table__, SubGrupo.__table__, Fonte.__table__):
            tabela.create(bind=engine)
        Comando.__table__.create(bind=engine)
        with engine.begin() as conexao:
            conexao.execute(
                Categoria.__table__.insert().values(
                    id=1, nome="legacy", super_grupo="cli"
                )
            )
            conexao.execute(
                Comando.__table__.insert().values(
                    id=1,
                    nome="keep",
                    categoria_id=1,
                    executor="cli",
                    liberacao="quarentena",
                    aprovacao="humana",
                    descricao="",
                    flags="",
                    subfuncionalidades=[],
                    efeito="read",
                    max_chamadas=3,
                )
            )
        assert revisao_atual(engine) is None
        assert aplicar_migracoes(engine) == "upgraded"
        assert revisao_atual(engine) == "0001_baseline"
        assert "chat" in inspect(engine).get_table_names()
        with engine.connect() as conexao:
            assert conexao.execute(select(Comando.nome)).scalar_one() == "keep"
        cfg = _alembic_config(engine.url)
        with engine.begin() as conexao:
            cfg.attributes["connection"] = conexao
            command.downgrade(cfg, "base")
        assert revisao_atual(engine) is None
        assert {"comando", "chat"} <= set(inspect(engine).get_table_names())
        with engine.connect() as conexao:
            assert conexao.execute(select(Comando.nome)).scalar_one() == "keep"
    finally:
        engine.dispose()
