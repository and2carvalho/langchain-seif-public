"""Checkpointer e store do projeto, em SQLite local ou Postgres configurado."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.sqlite import SqliteStore

_trava = threading.Lock()
_checkpointers: dict[str, tuple[Any, Any, str | None]] = {}
_stores: dict[str, tuple[Any, Any, str | None]] = {}


def _pasta_local(raiz: Path) -> Path:
    from langchain_seif.config import pasta_estado

    pasta = pasta_estado(raiz)
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def _url_postgres() -> str | None:
    from langchain_seif.database import get_database_url

    try:
        url = get_database_url()
    except RuntimeError:
        return None
    return url if url.startswith(("postgresql://", "postgresql+psycopg://")) else None


def _recursos_postgres(url: str, raiz: Path | None) -> tuple[Any, Any]:
    """Abre e prepara saver e store uma vez, usando a mesma conexão Postgres."""
    chave = f"postgres:{url}"
    owner = str(Path(raiz).resolve()) if raiz is not None else None
    with _trava:
        if chave not in _checkpointers:
            import psycopg
            from langgraph.checkpoint.postgres import PostgresSaver
            from langgraph.store.postgres import PostgresStore

            dsn = url.replace("postgresql+psycopg://", "postgresql://", 1)
            conexao = psycopg.connect(dsn, autocommit=True, prepare_threshold=0, connect_timeout=2)
            checkpointer = PostgresSaver(conexao)
            store = PostgresStore(conexao)
            try:
                checkpointer.setup()
                store.setup()
            except Exception:
                conexao.close()
                raise
            _checkpointers[chave] = (conexao, checkpointer, owner)
            _stores[chave] = (conexao, store, owner)
        return _checkpointers[chave][1], _stores[chave][1]


def checkpointer_do_projeto(raiz: Path | None) -> Any:
    """Saver do projeto; sem projeto aberto e sem URL global, usa ``InMemorySaver``."""
    url = _url_postgres()
    if url is not None:
        return _recursos_postgres(url, raiz)[0]
    if raiz is None:
        return InMemorySaver()
    arquivo = str(_pasta_local(raiz) / "checkpoints.sqlite")
    with _trava:
        if arquivo not in _checkpointers:
            conexao = sqlite3.connect(arquivo, check_same_thread=False)
            _checkpointers[arquivo] = (conexao, SqliteSaver(conexao), str(Path(raiz).resolve()))
        return _checkpointers[arquivo][1]


def embeddings_configuradas() -> tuple[Callable[[list[str]], list[list[float]]], int] | None:
    """Embeddings OpenAI-compatíveis se ``EMBEDDING_MODEL`` e ``EMBEDDING_DIMS`` existirem."""
    from langchain_seif.config import get_settings

    settings = get_settings()
    if not settings.EMBEDDING_MODEL or not settings.EMBEDDING_DIMS:
        return None
    from langchain_openai import OpenAIEmbeddings

    from langchain_seif.config import api_key_para_modelo

    modelo = OpenAIEmbeddings(
        model=settings.EMBEDDING_MODEL,
        base_url=settings.LLM_BASE_URL.strip() or None,
        api_key=api_key_para_modelo(settings.LLM_BASE_URL, settings.LLM_API_KEY),
    )
    return modelo.embed_documents, settings.EMBEDDING_DIMS


def store_do_projeto(
    raiz: Path,
    *,
    embed: Callable[[list[str]], list[list[float]]] | None = None,
    dims: int | None = None,
    campos: list[str] | None = None,
) -> Any:
    """Store do projeto. Postgres usa o mesmo banco configurado para o catálogo."""
    url = _url_postgres()
    if url is not None:
        return _recursos_postgres(url, raiz)[1]

    arquivo = str(_pasta_local(raiz) / "store.sqlite")
    with _trava:
        if arquivo not in _stores:
            conexao = sqlite3.connect(arquivo, check_same_thread=False, isolation_level=None)
            if embed is None:
                configurado = embeddings_configuradas()
                if configurado is not None:
                    embed, dims = configurado
            indice = (
                {"dims": dims, "embed": embed, "fields": campos or ["texto"]}
                if embed is not None and dims
                else None
            )
            armazem = SqliteStore(conexao, index=indice)  # type: ignore[arg-type]
            armazem.setup()
            _stores[arquivo] = (conexao, armazem, str(Path(raiz).resolve()))
        return _stores[arquivo][1]


def verificar_checkpointer(raiz: Path | None) -> None:
    """Faz um ping ao banco usado pelo checkpointer sem expor URL ou credenciais."""
    url = _url_postgres()
    if url is not None:
        import psycopg

        dsn = url.replace("postgresql+psycopg://", "postgresql://", 1)
        with psycopg.connect(dsn, connect_timeout=2) as conexao:
            conexao.execute("SELECT 1")
        return
    if raiz is None:
        raise RuntimeError("projeto indisponível")
    checkpointer_do_projeto(raiz)
    arquivo = _pasta_local(raiz) / "checkpoints.sqlite"
    with sqlite3.connect(arquivo, timeout=2) as conexao:
        conexao.execute("SELECT 1")


def fechar_persistencia(raiz: Path | None = None) -> None:
    """Fecha conexões abertas (de um projeto, ou todas)."""
    owner = str(Path(raiz).resolve()) if raiz is not None else None
    with _trava:
        fechados: set[int] = set()
        for tabela in (_checkpointers, _stores):
            for chave, (conexao, _recurso, recurso_owner) in list(tabela.items()):
                if owner is None or recurso_owner == owner:
                    tabela.pop(chave)
                    if id(conexao) not in fechados:
                        conexao.close()
                        fechados.add(id(conexao))
