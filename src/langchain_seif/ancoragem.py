"""Une perfil de papel, fluxo, ligações e tools: carga com aceite, análise e alvos (S7b)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.aceites import digest_aceito
from langchain_seif.fluxo import (
    Fluxo,
    FluxoInvalido,
    FluxoSemAceite,
    achatar,
    carregar_fluxo,
)
from langchain_seif.fluxo_runtime import AlvoTool
from langchain_seif.langchain_tools import comando_pode_executar, construir_tool
from langchain_seif.ligacoes import CAPACIDADES, PADROES, comando_ligado, conferir_contrato
from langchain_seif.models import AgenteClasse, Comando, LigacaoCapacidade, Objetivo, Relacao
from langchain_seif.rotina import RotinaInvalida, ordenar_rotina


def carregar_achatado(raiz: Path, fluxo_id: str, sessao: Session) -> Fluxo:
    """Carrega o fluxo (herança e subfluxos) exigindo aceite do conteúdo lido."""

    def aceito(arquivo: str) -> str | None:
        return digest_aceito(sessao, arquivo)

    def carregar(identificador: str) -> Fluxo:
        return carregar_fluxo(raiz, identificador, aceito=aceito)

    return achatar(carregar(fluxo_id), carregar)


def relacoes_fluxo(sessao: Session, comandos: list[Comando]) -> list[Relacao]:
    ids = [c.id for c in comandos]
    return list(sessao.scalars(
        select(Relacao).where(Relacao.tipo == "fluxo", Relacao.origem_id.in_(ids))
    ))


def capacidades_presentes(sessao: Session) -> frozenset[str]:
    """Capacidades com ligação a tool liberada ou com ligação padrão."""
    presentes = set(PADROES)
    for ligacao in sessao.scalars(select(LigacaoCapacidade)):
        if comando_pode_executar(ligacao.comando):
            presentes.add(ligacao.capacidade)
    return frozenset(presentes)


def alvos_do_fluxo(
    sessao: Session, fluxo: Fluxo, provedores: Mapping[str, Any]
) -> dict[str, AlvoTool]:
    """Resolve, na hora de construir, o destino de cada passo ``tool`` (sem sessão em runtime)."""
    alvos: dict[str, AlvoTool] = {}
    for passo in fluxo.passos:
        if passo.tipo != "tool":
            continue
        if passo.tool is not None:
            comando = sessao.scalar(select(Comando).where(Comando.nome_tool == passo.tool))
        else:
            comando = comando_ligado(sessao, passo.capacidade or "")
            if comando is None:
                if passo.capacidade in PADROES:
                    alvos[passo.id] = AlvoTool(padrao=PADROES[passo.capacidade])
                continue
        if comando is None or not comando_pode_executar(comando):
            continue
        alvos[passo.id] = AlvoTool(tool=construir_tool(comando, provedores=provedores), comando=comando)
    return alvos


def _achado(codigo: str, mensagem: str, **extra: Any) -> dict[str, Any]:
    return {"status": "BLOCKED", "codigo": codigo, "mensagem": mensagem, **extra}


def analisar_perfis(
    sessao: Session,
    agente: AgenteClasse,
    raiz: Path | None,
    skills: Any = None,
) -> tuple[list[dict[str, Any]], list[Comando]]:
    """Achados do preflight sobre perfis, fluxos, ligações e rotinas, e as tools que o fluxo chama."""
    achados: list[dict[str, Any]] = []
    comandos: list[Comando] = []
    toolkits_da_equipe = {t.id for t in agente.equipe.toolkits}
    for objetivo in agente.objetivos:
        achados.extend(_analisar_objetivo(sessao, agente, objetivo, raiz, skills, toolkits_da_equipe, comandos))
    return achados, comandos


def _analisar_objetivo(
    sessao: Session,
    agente: AgenteClasse,
    objetivo: Objetivo,
    raiz: Path | None,
    skills: Any,
    toolkits_da_equipe: set[int],
    comandos: list[Comando],
) -> list[dict[str, Any]]:
    achados: list[dict[str, Any]] = []
    if objetivo.modo == "rotina":
        from langchain_seif.services import composicao

        tools = composicao.resolver_comandos_do_objetivo(sessao, objetivo.id)
        ids = {c.id for c in tools}
        relacoes = relacoes_fluxo(sessao, tools) if ids else []
        try:
            ordenar_rotina(tools, relacoes)
        except RotinaInvalida as exc:
            achados.append(_achado("ROTINA_INVALIDA", str(exc), objetivo=objetivo.nome))
    perfil = objetivo.perfil_papel
    if perfil is None:
        return achados
    for toolkit in perfil.toolkits:
        if toolkit.id not in toolkits_da_equipe:
            achados.append(_achado(
                "PERFIL_TOOLKIT_AUSENTE",
                f"O perfil '{perfil.nome}' exige o toolkit '{toolkit.nome}', que a equipe não tem.",
                objetivo=objetivo.nome,
            ))
    if not perfil.fluxo_id:
        return achados
    if raiz is None:
        return [*achados, _achado("FLUXO_INVALIDO", "Nenhum projeto aberto para ler o fluxo.")]
    try:
        fluxo = carregar_achatado(raiz, perfil.fluxo_id, sessao)
    except FluxoSemAceite as exc:
        return [*achados, _achado("FLUXO_SEM_ACEITE", str(exc), fluxo=perfil.fluxo_id)]
    except FluxoInvalido as exc:
        return [*achados, _achado("FLUXO_INVALIDO", str(exc), fluxo=perfil.fluxo_id)]
    for passo in fluxo.passos:
        if passo.tipo == "skill":
            try:
                skills.manifesto(passo.skill)
            except (AttributeError, OSError, ValueError) as exc:
                achados.append(_achado("SKILL_INVALIDA", str(exc), fluxo=fluxo.id, passo=passo.id))
        if passo.tipo != "tool" or passo.capacidade is None:
            continue
        if passo.capacidade not in CAPACIDADES:
            achados.append(_achado(
                "CAPACIDADE_DESCONHECIDA", f"Capacidade desconhecida: {passo.capacidade}",
                fluxo=fluxo.id, passo=passo.id,
            ))
            continue
        comando = comando_ligado(sessao, passo.capacidade)
        if comando is None:
            if passo.capacidade not in PADROES:
                achados.append(_achado(
                    "CAPACIDADE_SEM_LIGACAO",
                    f"A capacidade '{passo.capacidade}' não tem ligação a uma tool.",
                    fluxo=fluxo.id, passo=passo.id,
                ))
            continue
        comandos.append(comando)
        for problema in conferir_contrato(passo.capacidade, comando, passo.entrada):
            achados.append(_achado("CONTRATO_INVALIDO", problema, fluxo=fluxo.id, passo=passo.id))
    return achados
