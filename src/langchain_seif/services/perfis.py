"""Serviço do perfil de papel e a política efetiva do objetivo (S7b)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.fluxo import ID_RE
from langchain_seif.models import (
    AgenteClasse,
    Invariante,
    Objetivo,
    PerfilPapel,
    ToolkitRecord,
)
from langchain_seif.policy import Policy, policy_efetiva


def politica_do_objetivo(agente: AgenteClasse, objetivo: Objetivo) -> Policy:
    """``agente ∩ objetivo ∩ perfil de papel``: o perfil só estreita."""
    efetiva = policy_efetiva(agente.policy, objetivo.policy)
    perfil = objetivo.perfil_papel
    if perfil is not None and perfil.policy:
        efetiva = policy_efetiva(efetiva, perfil.policy)
    return efetiva


def criar_perfil_papel(
    sessao: Session,
    *,
    nome: str,
    instrucoes: str = "",
    fluxo_id: str | None = None,
    policy: dict[str, Any] | None = None,
    toolkits: list[str] | None = None,
    invariantes: list[str] | None = None,
) -> PerfilPapel:
    if not nome.strip():
        raise ValueError("O nome do perfil de papel não pode ficar vazio.")
    if fluxo_id is not None and not ID_RE.match(fluxo_id):
        raise ValueError(f"id de fluxo inválido: {fluxo_id!r}")
    if sessao.scalar(select(PerfilPapel).where(PerfilPapel.nome == nome)) is not None:
        raise ValueError(f"Perfil de papel '{nome}' já existe.")
    perfil = PerfilPapel(
        nome=nome, instrucoes=instrucoes, fluxo_id=fluxo_id,
        policy=Policy.model_validate(policy or {}).model_dump(mode="json") if policy else {},
    )
    for nome_toolkit in toolkits or []:
        toolkit = sessao.scalar(select(ToolkitRecord).where(ToolkitRecord.nome == nome_toolkit))
        if toolkit is None:
            raise LookupError(f"Toolkit '{nome_toolkit}' inexistente.")
        perfil.toolkits.append(toolkit)
    for codigo in invariantes or []:
        invariante = sessao.scalar(select(Invariante).where(Invariante.codigo == codigo))
        if invariante is None:
            raise LookupError(f"Invariante '{codigo}' inexistente.")
        perfil.invariantes.append(invariante)
    sessao.add(perfil)
    sessao.flush()
    return perfil


def associar_perfil_objetivo(sessao: Session, objetivo_id: int, perfil_id: int | None) -> None:
    objetivo = sessao.get(Objetivo, objetivo_id)
    if objetivo is None:
        raise LookupError(f"Objetivo id={objetivo_id} inexistente")
    if perfil_id is not None and sessao.get(PerfilPapel, perfil_id) is None:
        raise LookupError(f"Perfil de papel id={perfil_id} inexistente")
    objetivo.perfil_papel_id = perfil_id
    sessao.flush()
