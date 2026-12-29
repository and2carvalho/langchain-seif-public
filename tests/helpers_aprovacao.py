"""Apoio dos testes da S22: aprovadores de teste com tokens gerados na hora (nenhum segredo fixo)."""

from __future__ import annotations

from pathlib import Path

from langchain_seif.aprovadores import adicionar_aprovador
from langchain_seif.database import criar_sessao_local


def novo_aprovador(raiz: Path, aprovador_id: str = "ana") -> str:
    """Cadastra o aprovador no projeto (com aceite local) e devolve o token em claro."""
    with criar_sessao_local()() as sessao:
        return adicionar_aprovador(raiz, sessao, aprovador_id)
