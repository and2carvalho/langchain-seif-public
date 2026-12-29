"""Compila um fluxo achatado em ``StateGraph`` determinístico (S7b).

O código chama as tools; o modelo não decide. Passo ``write`` pede aprovação humana
(``interrupt``) **antes** de qualquer despacho, usa ``call_id`` estável e segue o registro
de intenção da tool. Fluxos nunca descobrem verbos por ``--help``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from langchain_seif.condicoes import CondicaoInvalida, ContextoCondicao, avaliar
from langchain_seif.estado import GrafoState
from langchain_seif.fluxo import FALHA, FIM, Fluxo, FluxoInvalido, Passo
from langchain_seif.models import Comando
from langchain_seif.observabilidade import Observador, ObservadorNulo

LIMITE_VALOR = 4000


@dataclass
class AlvoTool:
    """Destino de um passo ``tool``: uma tool (com seu comando) ou a ligação padrão."""

    tool: BaseTool | None = None
    comando: Comando | None = None
    padrao: Callable[[Path], str] | None = None


@dataclass
class AmbienteFluxo:
    raiz: Path | None
    chave: str  # campo do estado que recebe as saídas: "ancoragem" ou "resultados"
    resolver: Callable[[Passo], AlvoTool]
    depende: dict[str, list[str]] = field(default_factory=dict)
    skills: Any = None
    perfil_contexto: str | None = None
    papel: str | None = None
    capacidades: frozenset[str] = frozenset()
    observador: Observador = field(default_factory=ObservadorNulo)
    # Conferência do despacho de escritas (S22); ``None`` fora de um chat.
    aprovacoes: Any = None


def _truncar(valor: Any) -> Any:
    if isinstance(valor, str) and len(valor) > LIMITE_VALOR:
        return valor[:LIMITE_VALOR] + "…[truncado]"
    return valor


def _call_id(fluxo_id: str, passo_id: str, thread: str) -> str:
    bruto = f"{thread}:{fluxo_id}:{passo_id}"
    if len(bruto) <= 100:
        return bruto
    return "c-" + hashlib.sha256(bruto.encode()).hexdigest()[:40]


def _membros_preguicosos(workspace: Path) -> Any:
    cache: dict[str, Any] = {}

    def membros() -> Any:
        if "v" not in cache:
            from langchain_seif.composicao_contexto import membros_do_workspace

            cache["v"] = membros_do_workspace(workspace)
        return cache["v"]

    return membros


def _envelope(conteudo: Any) -> tuple[str, Any]:
    try:
        dados = json.loads(conteudo) if isinstance(conteudo, str) else None
    except ValueError:
        dados = None
    if isinstance(dados, dict) and "estado" in dados:
        return str(dados["estado"]), dados.get("resultado")
    return "ok", conteudo


def _aprovado(resposta: Any) -> bool:
    if not isinstance(resposta, dict):
        return False
    decisoes = resposta.get("decisions")
    return bool(decisoes) and isinstance(decisoes[0], dict) and decisoes[0].get("type") == "approve"


def _workspace(amb: AmbienteFluxo, state: dict[str, Any]) -> Path:
    informado = (state.get("inputs") or {}).get("workspace")
    base = Path(informado) if informado else amb.raiz
    if base is None:
        raise FluxoInvalido("sem workspace: informe inputs['workspace'] ou abra um projeto")
    return base.resolve()


def compilar_fluxo(fluxo: Fluxo, amb: AmbienteFluxo) -> Any:
    """``fluxo`` precisa estar achatado (sem passos ``subfluxo``)."""
    if not fluxo.passos:
        raise FluxoInvalido(f"fluxo '{fluxo.id}' sem passos")
    if any(p.tipo == "subfluxo" for p in fluxo.passos):
        raise FluxoInvalido("compilar_fluxo exige fluxo achatado")
    posicao = {p.id: i for i, p in enumerate(fluxo.passos)}

    def construir(passo: Passo) -> Callable[[dict[str, Any], RunnableConfig], dict[str, Any]]:
        indice = posicao[passo.id]
        proximo_lista = fluxo.passos[indice + 1].id if indice + 1 < len(fluxo.passos) else FIM

        def encerrar(alvo: str, extra: dict[str, Any], status: str | None = None) -> dict[str, Any]:
            update = {"passo_atual": alvo, **extra}
            if alvo in {FIM, FALHA}:
                update["fluxo_status"] = status or ("ok" if alvo == FIM else "falhou")
            return update

        def resultado(estado: str, valor: Any = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
            extra = dict(extra or {})
            extra["trilha"] = [f"{passo.id}:{estado}"]
            if estado == "ok" and valor is not None and passo.tipo in {"tool", "skill", "humano"}:
                extra[amb.chave] = {passo.grava_em or passo.id: _truncar(valor)}
            if estado == "ok":
                return encerrar(passo.em_sucesso or proximo_lista, extra)
            if estado == "recusado":
                aviso = f"O passo '{passo.id}' do fluxo '{fluxo.id}' foi recusado pelo operador."
                extra["unknowns"] = [aviso]
                extra["avisos_fluxo"] = [aviso]
                return encerrar(FIM, extra, "recusado")
            return encerrar(passo.em_falha or FALHA, extra)

        def no(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
            thread = str((config.get("configurable") or {}).get("thread_id") or "sem-thread")
            workspace = _workspace(amb, state)
            ctx = ContextoCondicao(
                workspace=workspace, perfil=amb.perfil_contexto,
                papel=amb.papel, capacidades=amb.capacidades, membros=_membros_preguicosos(workspace),
            )
            try:
                if passo.quando is not None and not avaliar(passo.quando, ctx):
                    return encerrar(proximo_lista, {"trilha": [f"{passo.id}:pulado"]})
                if passo.tipo == "verificacao":
                    return resultado("ok" if avaliar(passo.verifica, ctx) else "falhou")
            except CondicaoInvalida:
                return resultado("falhou")
            if passo.tipo == "humano":
                resposta = interrupt({"tipo": "humano", "passo": passo.id, "mensagem": passo.mensagem})
                return resultado("ok", str(resposta))
            if passo.tipo == "skill":
                try:
                    manifesto = amb.skills.manifesto(passo.skill)
                except (AttributeError, OSError, ValueError):
                    return resultado("falhou")
                return resultado(
                    "ok", {"skill": manifesto.nome, "digest": manifesto.digest},
                    {"skills_ativas": [manifesto.nome]},
                )
            return executar_tool(state, ctx, thread)

        def executar_tool(state: dict[str, Any], ctx: ContextoCondicao, thread: str) -> dict[str, Any]:
            try:
                alvo = amb.resolver(passo)
            except (LookupError, ValueError, PermissionError):
                return resultado("falhou")
            if alvo.padrao is not None:
                return resultado("ok", alvo.padrao(ctx.workspace))
            tool, comando = alvo.tool, alvo.comando
            if tool is None:
                return resultado("falhou")
            argumentos: dict[str, Any] = dict(passo.entrada)
            entradas = state.get("inputs") or {}
            for chave in (passo.id, passo.tool):
                if chave and isinstance(entradas.get(chave), dict):
                    argumentos.update(entradas[chave])
            if comando is not None and not comando.input_schema and "input" not in argumentos:
                argumentos["input"] = ""
            feitas = set(state.get("tools_executadas") or [])
            faltam = [r for r in amb.depende.get(tool.name, []) if r not in feitas]
            if faltam:
                amb.observador.evento("chamada_recusada", tool=tool.name, faltam=faltam)
                return resultado("falhou")
            escrita = comando is not None and comando.efeito == "write"
            call_id = _call_id(fluxo.id, passo.id, thread)
            if escrita:
                resposta = interrupt({
                    "tipo": "aprovar_escrita", "fluxo": fluxo.id, "passo": passo.id,
                    "tool": tool.name, "args": argumentos, "call_id": call_id,
                })
                if not _aprovado(resposta):
                    amb.observador.evento("escrita_recusada", tool=tool.name, passo=passo.id)
                    return resultado("recusado")
                if amb.aprovacoes is not None and amb.aprovacoes.conferir(tool.name, call_id, argumentos):
                    amb.observador.evento("escrita_recusada", tool=tool.name, passo=passo.id)
                    return resultado("falhou")
                amb.observador.evento("escrita_despachada", tool=tool.name, passo=passo.id)
            try:
                mensagem = tool.invoke(
                    {"name": tool.name, "args": argumentos, "id": call_id, "type": "tool_call"}
                )
            except Exception:  # noqa: BLE001 - falha de tool vira ramo em_falha
                return resultado("falhou")
            estado, valor = _envelope(getattr(mensagem, "content", mensagem))
            if getattr(mensagem, "status", None) == "error":
                estado = "falhou"
            if estado == "ok":
                return resultado("ok", valor, {"tools_executadas": [tool.name]})
            return resultado("falhou" if estado != "desconhecido" else "desconhecido")

        return no

    grafo = StateGraph(GrafoState)
    for passo in fluxo.passos:
        grafo.add_node(passo.id, construir(passo))
    grafo.add_edge(START, fluxo.passos[0].id)
    destinos: dict[str, Any] = {p.id: p.id for p in fluxo.passos} | {FIM: END, FALHA: END}
    for passo in fluxo.passos:
        grafo.add_conditional_edges(passo.id, lambda s: s["passo_atual"], destinos)
    return grafo.compile()
