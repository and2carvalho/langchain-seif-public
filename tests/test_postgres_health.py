from __future__ import annotations

import hashlib
import importlib
from unittest.mock import MagicMock

from fastapi.testclient import TestClient


def test_url_ausente_mantem_catalogo_e_savers_sqlite(monkeypatch, projeto_isolado):
    from langchain_seif.config import get_settings
    from langchain_seif.database import get_database_url
    from langchain_seif.persistencia import checkpointer_do_projeto, store_do_projeto

    monkeypatch.delenv("LANGCHAIN_SEIF_DATABASE_URL", raising=False)
    get_settings.cache_clear()
    try:
        assert get_database_url().endswith("/.langchain-seif/projeto.sqlite")
        assert checkpointer_do_projeto(projeto_isolado).__class__.__name__ == "SqliteSaver"
        assert store_do_projeto(projeto_isolado).__class__.__name__ == "SqliteStore"
    finally:
        get_settings.cache_clear()


def test_url_postgres_seleciona_savers_postgres(monkeypatch, projeto_isolado):
    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.store.postgres import PostgresStore

    from langchain_seif.config import get_settings
    from langchain_seif.persistencia import (
        _checkpointers,
        _stores,
        checkpointer_do_projeto,
        store_do_projeto,
    )

    url = "postgresql://user:secret@localhost:5432/catalog"
    monkeypatch.setenv("LANGCHAIN_SEIF_DATABASE_URL", url)
    get_settings.cache_clear()
    conexao = MagicMock()
    monkeypatch.setattr(psycopg, "connect", MagicMock(return_value=conexao))
    monkeypatch.setattr(PostgresSaver, "setup", MagicMock())
    monkeypatch.setattr(PostgresStore, "setup", MagicMock())
    try:
        saver = checkpointer_do_projeto(projeto_isolado)
        store = store_do_projeto(projeto_isolado)
        assert isinstance(saver, PostgresSaver)
        assert isinstance(store, PostgresStore)
        assert PostgresSaver.setup.call_count == 1
        assert PostgresStore.setup.call_count == 1
        assert psycopg.connect.call_args.args == (url,)
    finally:
        _checkpointers.clear()
        _stores.clear()
        get_settings.cache_clear()


def test_health_ready_e_root_path(monkeypatch, projeto_isolado):
    from langchain_seif.persistencia import fechar_persistencia

    monkeypatch.setenv("LANGCHAIN_SEIF_ROOT_PATH", "/lc")
    from langchain_seif import main

    main = importlib.reload(main)
    assert main.app.root_path == "/lc"
    with TestClient(main.app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/ready").status_code == 200
    fechar_persistencia(projeto_isolado)


def test_ready_503_quando_banco_cai(monkeypatch):
    import langchain_seif.api_health as health

    monkeypatch.setattr(health, "get_engine", lambda: (_ for _ in ()).throw(OSError("offline")))
    resposta = health.ready()
    assert resposta.status_code == 503
    assert "secret" not in resposta.body.decode().lower()


def test_servir_com_projeto_somente_leitura_grava_estado_fora_da_raiz(
    monkeypatch, tmp_path
):
    from langchain_seif.config import get_settings
    from langchain_seif.projects import abrir_projeto

    projeto = tmp_path / "somente-leitura"
    estado = tmp_path / "estado-runtime"
    projeto.mkdir()
    (projeto / "projeto.yaml").write_text(
        "nome: read-only\nformato_versao: 1\nseif_habilitado: false\n",
        encoding="utf-8",
    )
    (projeto / "context").mkdir()
    (projeto / "context" / "contexto.md").write_text("contexto\n", encoding="utf-8")
    monkeypatch.setenv("LANGCHAIN_SEIF_STATE_DIR", str(estado))
    monkeypatch.delenv("LANGCHAIN_SEIF_DATABASE_URL", raising=False)
    get_settings.cache_clear()

    def hash_arvore(raiz):
        digest = hashlib.sha256()
        for caminho in sorted(raiz.rglob("*")):
            relativo = caminho.relative_to(raiz).as_posix()
            digest.update(relativo.encode())
            if caminho.is_file():
                digest.update(caminho.read_bytes())
        return digest.hexdigest()

    antes = hash_arvore(projeto)
    for caminho in sorted(projeto.rglob("*"), reverse=True):
        caminho.chmod(0o555 if caminho.is_dir() else 0o444)
    projeto.chmod(0o555)
    try:
        abrir_projeto(projeto)
        from langchain_seif import main

        main = importlib.reload(main)
        with TestClient(main.app) as client:
            assert client.get("/api/health").status_code == 200
        assert hash_arvore(projeto) == antes
        assert (estado / "projeto.sqlite").is_file()
    finally:
        projeto.chmod(0o755)
        for caminho in projeto.rglob("*"):
            caminho.chmod(0o755 if caminho.is_dir() else 0o644)
        get_settings.cache_clear()
