"""Herança e composição de toolkits com permissões somente decrescentes."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.models import Comando, Equipe, Relacao, TipoRelacao, equipe_comando
from langchain_seif.policy import (
    AdaptadorCustom,
    Policy,
    PolicyExecucao,
    PolicyFerramentas,
    policy_efetiva,
    validar_adaptadores_api,
    verificar_adaptadores_permitidos,
)
from langchain_seif.toolkits import Toolkit


class ConflitoComposicao(ValueError):
    """A composição pede ferramentas substitutas simultaneamente."""


def ferramentas_composicao(sessao: Session, equipe_id: int) -> list[Any]:
    """Constrói a união de tools liberadas em toolkits e associação direta."""
    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise LookupError(f"Equipe id={equipe_id} inexistente")
    por_nome: dict[str, Any] = {}
    for toolkit in equipe.toolkits:
        por_nome.update({tool.name: tool for tool in Toolkit(toolkit_id=toolkit.id, sessao=sessao).get_tools()})
    diretos = sessao.scalars(
        select(Comando).join(equipe_comando).where(equipe_comando.c.equipe_id == equipe_id)
    )
    from langchain_seif.langchain_tools import construir_tool

    for comando in diretos:
        from langchain_seif.langchain_tools import comando_pode_executar

        if comando_pode_executar(comando):
            try:
                tool = construir_tool(comando)
            except (PermissionError, ValueError):
                continue
            por_nome[tool.name] = tool
    return [por_nome[nome] for nome in sorted(por_nome)]


def compor_equipe(sessao: Session, equipe_id: int) -> dict[str, Any]:
    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise LookupError(f"Equipe id={equipe_id} inexistente")

    efetiva = Policy(
        ferramentas=PolicyFerramentas(
            permitir_pago=True,
            permitir_esqueleto=True,
            max_chamadas_por_tool=20,
            max_chamadas_thread=20,
            retry_max=2,
        ),
        execucao=PolicyExecucao(max_passos=100, ao_bloquear="escalar"),
    )
    comando_por_tool: dict[str, Comando] = {}
    invariant_ids = {item.id for item in equipe.invariantes}
    capacidade_ids: set[int] = set()
    adaptadores_exigidos: set[str] = set()
    for toolkit in equipe.toolkits:
        efetiva = policy_efetiva(efetiva, toolkit.policy_padrao or {})
        invariant_ids.update(item.id for item in toolkit.invariantes)
        capacidade_ids.update(item.id for item in toolkit.capacidades)
        adaptadores_exigidos.update(toolkit.adaptadores_exigidos or [])
        for item in Toolkit(toolkit_id=toolkit.id, sessao=sessao).get_tools():
            comando = sessao.scalar(select(Comando).where(Comando.nome_tool == item.name))
            if comando is not None:
                comando_por_tool[item.name] = comando

    # Comandos associados diretamente à equipe continuam compondo a união.
    diretos = sessao.scalars(
        select(Comando).join(equipe_comando).where(equipe_comando.c.equipe_id == equipe_id)
    )
    for comando in diretos:
        if comando.liberacao == "liberado" and comando.efeito_classificado and not comando.obsoleto:
            comando_por_tool[comando.nome_tool or comando.nome] = comando

    comandos = list(comando_por_tool.values())
    ids = [item.id for item in comandos]
    if ids:
        substituicoes = sessao.scalars(
            select(Relacao).where(
                Relacao.tipo == TipoRelacao.SUBSTITUI.value,
                Relacao.origem_id.in_(ids),
                Relacao.destino_id.in_(ids),
            )
        ).all()
        if substituicoes:
            pares = [f"{rel.origem_id}<->{rel.destino_id}" for rel in substituicoes]
            raise ConflitoComposicao("Comandos substitutos coexistem: " + ", ".join(pares))

    from langchain_seif.projects import adaptadores_da_equipe, get_project_root

    adaptadores = validar_adaptadores_api(
        adaptadores_da_equipe(get_project_root(), equipe.adaptadores)
    )
    verificar_adaptadores_permitidos(adaptadores)
    disponiveis = {
        valor.ref if isinstance(valor, AdaptadorCustom) else valor
        for valor in (adaptadores.contexto, adaptadores.auditoria, adaptadores.transporte)
    }
    return {
        "equipe_id": equipe.id,
        "toolkits": [item.id for item in equipe.toolkits],
        "comandos": sorted(comando_por_tool),
        "invariantes": sorted(invariant_ids),
        "capacidades": sorted(capacidade_ids),
        "policy": efetiva.model_dump(mode="json"),
        "adaptadores_exigidos": sorted(adaptadores_exigidos),
        "adaptadores_faltantes": sorted(adaptadores_exigidos - disponiveis),
    }
