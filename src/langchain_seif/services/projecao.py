"""Projeção do catálogo como perspectiva de contexto somente leitura (S5).

Perspectivas:
- ``catalogo``: contagens agregadas por super-grupo, categoria, efeito, liberação e servidor.
- ``ferramentas_do_consumer``: apenas as tools liberadas do objetivo (nunca quarentena).
- ``lacunas``: ``mcp_only``, quarentena, efeito não classificado e deriva/contrato ausente.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from langchain_seif.canonico import digest_json
from langchain_seif.models import Categoria, Comando, Fonte
from langchain_seif.services.catalogo import (
    NaoEncontrado,
    ServicoError,
    contar_categorias,
    contar_comandos,
    contar_equipes,
    contar_fontes,
)
from langchain_seif.services.composicao import (
    obter_agente,
    obter_objetivo,
    resolver_comandos_do_objetivo,
)

PERSPECTIVAS_VALIDAS = ("catalogo", "ferramentas_do_consumer", "lacunas")


def _digest_projecao(tipo: str, itens: list[dict[str, Any]], total: int) -> str:
    return digest_json({"tipo": tipo, "itens": itens, "total": total})


def _projetar_resumo_catalogo(sessao: Session) -> tuple[list[dict[str, Any]], int]:
    total_comandos = contar_comandos(sessao)

    por_super = [
        {"dimensao": "super_grupo", "chave": sg, "total": cnt}
        for sg, cnt in sessao.query(Categoria.super_grupo, func.count(Comando.id))
        .join(Comando, Comando.categoria_id == Categoria.id)
        .group_by(Categoria.super_grupo)
        .order_by(Categoria.super_grupo)
        .all()
    ]
    por_categoria = [
        {"dimensao": "categoria", "chave": nome, "total": cnt}
        for nome, cnt in sessao.query(Categoria.nome, func.count(Comando.id))
        .join(Comando, Comando.categoria_id == Categoria.id)
        .group_by(Categoria.id, Categoria.nome)
        .order_by(Categoria.id)
        .all()
    ]
    por_efeito = [
        {"dimensao": "efeito", "chave": ef, "total": cnt}
        for ef, cnt in sessao.query(Comando.efeito, func.count(Comando.id))
        .group_by(Comando.efeito)
        .order_by(Comando.efeito)
        .all()
    ]
    por_liberacao = [
        {"dimensao": "liberacao", "chave": lib, "total": cnt}
        for lib, cnt in sessao.query(Comando.liberacao, func.count(Comando.id))
        .group_by(Comando.liberacao)
        .order_by(Comando.liberacao)
        .all()
    ]
    por_fonte = [
        {"dimensao": "fonte", "chave": nome, "total": cnt}
        for nome, cnt in sessao.query(Fonte.nome, func.count(Comando.id))
        .join(Comando, Comando.fonte_id == Fonte.id)
        .group_by(Fonte.id, Fonte.nome)
        .order_by(Fonte.nome)
        .all()
    ]
    totais_entidades = [
        {"dimensao": "resumo", "chave": "categorias", "total": contar_categorias(sessao)},
        {"dimensao": "resumo", "chave": "fontes", "total": contar_fontes(sessao)},
        {"dimensao": "resumo", "chave": "equipes", "total": contar_equipes(sessao)},
    ]

    itens = (
        totais_entidades
        + por_super
        + por_categoria
        + por_efeito
        + por_liberacao
        + por_fonte
    )
    return itens, total_comandos


def _projetar_ferramentas_do_consumer(
    sessao: Session,
    *,
    equipe_id: int | None,
    agente_id: int | None,
    objetivo_id: int | None,
) -> tuple[list[dict[str, Any]], int]:
    if equipe_id is None or agente_id is None or objetivo_id is None:
        raise ServicoError(
            "A perspectiva 'ferramentas_do_consumer' exige equipe_id, agente_id e objetivo_id."
        )
    agente = obter_agente(sessao, agente_id)
    if agente.equipe_id != equipe_id:
        raise NaoEncontrado(
            f"Agente id={agente_id} não pertence à equipe id={equipe_id}."
        )
    objetivo = obter_objetivo(sessao, objetivo_id)
    if objetivo.agente_id != agente.id:
        raise NaoEncontrado(
            f"Objetivo id={objetivo_id} não pertence ao agente id={agente_id}."
        )

    comandos = resolver_comandos_do_objetivo(
        sessao, objetivo.id, apenas_liberadas=True
    )
    itens = [
        {
            "id": cmd.id,
            "nome": cmd.nome,
            "nome_tool": cmd.nome_tool or cmd.nome,
            "executor": cmd.executor,
            "efeito": cmd.efeito,
            "aprovacao": cmd.aprovacao,
            "saida_nao_confiavel": cmd.saida_nao_confiavel,
            "contrato_digest": cmd.contrato_digest,
        }
        for cmd in comandos
    ]
    return itens, len(itens)


def _projetar_lacunas(sessao: Session) -> tuple[list[dict[str, Any]], int]:
    itens: list[dict[str, Any]] = []
    comandos = sessao.query(Comando).order_by(Comando.id).all()
    for cmd in comandos:
        motivos: list[str] = []
        if cmd.executor == "mcp" and cmd.cli_verbo is None:
            motivos.append("mcp_only")
        if cmd.liberacao == "quarentena":
            motivos.append("quarentena")
        if not cmd.efeito_classificado:
            motivos.append("efeito_nao_classificado")
        if cmd.contrato_digest is None:
            motivos.append("sem_contrato_digest")
        if motivos:
            itens.append(
                {
                    "id": cmd.id,
                    "nome": cmd.nome,
                    "nome_tool": cmd.nome_tool or cmd.nome,
                    "executor": cmd.executor,
                    "liberacao": cmd.liberacao,
                    "lacunas": motivos,
                }
            )
    return itens, len(itens)


def projetar_catalogo(
    sessao: Session,
    tipo: str,
    *,
    equipe_id: int | None = None,
    agente_id: int | None = None,
    objetivo_id: int | None = None,
) -> dict[str, Any]:
    """Gera uma projeção somente leitura do catálogo governado com digest."""
    if tipo not in PERSPECTIVAS_VALIDAS:
        raise ServicoError(
            f"Perspectiva '{tipo}' inválida; use uma de {PERSPECTIVAS_VALIDAS}."
        )

    if tipo == "catalogo":
        itens, total = _projetar_resumo_catalogo(sessao)
    elif tipo == "ferramentas_do_consumer":
        itens, total = _projetar_ferramentas_do_consumer(
            sessao,
            equipe_id=equipe_id,
            agente_id=agente_id,
            objetivo_id=objetivo_id,
        )
    else:
        itens, total = _projetar_lacunas(sessao)

    return {
        "tipo": tipo,
        "gerada_em": datetime.now(UTC).isoformat(),
        "digest": _digest_projecao(tipo, itens, total),
        "itens": itens,
        "total": total,
    }
