"""Endpoints públicos de liveness e prontidão do servidor."""

import sqlite3

import psycopg
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from langchain_seif.database import get_engine
from langchain_seif.persistencia import verificar_checkpointer
from langchain_seif.projects import get_project_root

router = APIRouter()


@router.get("/health", tags=["health"])
def health() -> dict[str, str]:
    """Indica somente que o processo HTTP está respondendo."""
    return {"status": "ok"}


@router.get("/ready", tags=["health"])
def ready():
    """Verifica catálogo e checkpointer com consultas curtas e sem revelar DSNs."""
    try:
        with get_engine().connect() as conexao:
            conexao.execute(text("SELECT 1"))
        verificar_checkpointer(get_project_root())
    except (SQLAlchemyError, psycopg.Error, sqlite3.Error, OSError, RuntimeError, TimeoutError):
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok"}
