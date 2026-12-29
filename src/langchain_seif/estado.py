"""Estado compartilhado do grafo do agente e dos fluxos: só referências e resultados curtos."""

from __future__ import annotations

from typing import Annotated, Any, NotRequired

from langchain.agents.middleware.types import AgentState


def unir_unicos(atual: list[str] | None, novo: list[str] | None) -> list[str]:
    return list(dict.fromkeys([*(atual or []), *(novo or [])]))


def anexar(atual: list[str] | None, novo: list[str] | None) -> list[str]:
    return [*(atual or []), *(novo or [])]


def anexar_itens(atual: list[Any] | None, novo: list[Any] | None) -> list[Any]:
    return [*(atual or []), *(novo or [])]


def mesclar(atual: dict[str, Any] | None, novo: dict[str, Any] | None) -> dict[str, Any]:
    return {**(atual or {}), **(novo or {})}


class GrafoState(AgentState):
    equipe_id: NotRequired[int]
    objective: NotRequired[str]
    inputs: NotRequired[dict[str, Any]]
    context_ref: NotRequired[dict[str, Any]]
    trace_ref: NotRequired[str | None]
    unknowns: NotRequired[Annotated[list[str], unir_unicos]]
    tools_executadas: NotRequired[Annotated[list[str], unir_unicos]]
    # Fluxo de ancoragem e modo rotina
    ancoragem: NotRequired[Annotated[dict[str, Any], mesclar]]
    resultados: NotRequired[Annotated[dict[str, Any], mesclar]]
    trilha: NotRequired[Annotated[list[str], anexar]]
    skills_ativas: NotRequired[Annotated[list[str], unir_unicos]]
    avisos_fluxo: NotRequired[Annotated[list[str], unir_unicos]]
    tool_events: NotRequired[Annotated[list[dict[str, Any]], anexar_itens]]
    behavior_activations: NotRequired[Annotated[list[dict[str, Any]], anexar_itens]]
    handoff: NotRequired[dict[str, Any]]
    fluxo_status: NotRequired[str]
    passo_atual: NotRequired[str]
