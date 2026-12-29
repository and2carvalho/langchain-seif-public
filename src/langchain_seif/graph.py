"""Agente executável a partir do banco: policy como middleware, contexto e bloqueio (S7a)."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    HumanInTheLoopMiddleware,
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
)
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.ancoragem import (
    alvos_do_fluxo,
    capacidades_presentes,
    carregar_achatado,
    relacoes_fluxo,
)
from langchain_seif.aprovacoes import Conferencia
from langchain_seif.asset_resolution import SeifAssetResolutionRequester
from langchain_seif.behavior import (
    AntiStagnationConfig,
    AntiStagnationWindow,
    ContextRecovery,
    ToolCompleted,
)
from langchain_seif.behavior import (
    _digest as _behavior_digest,
)
from langchain_seif.config import get_settings
from langchain_seif.contexto import (
    ConsumerDesconhecido,
    ContextoBloqueado,
    ObjetivoDesconhecido,
    ResolverContexto,
    criar_resolver_contexto,
    verificar_adaptador_contexto,
)
from langchain_seif.estado import GrafoState
from langchain_seif.fluxo import FluxoInvalido, renderizar_texto
from langchain_seif.fluxo_runtime import AlvoTool, AmbienteFluxo, compilar_fluxo
from langchain_seif.langchain_tools import (
    comando_pode_executar,
    construir_tool,
    criar_provedores_padrao,
)
from langchain_seif.models import AgenteClasse, Comando, Objetivo, Relacao, TipoRelacao
from langchain_seif.observabilidade import Observador, ObservadorNulo
from langchain_seif.persistencia import checkpointer_do_projeto
from langchain_seif.policy import Adaptadores, Policy, digest_policy
from langchain_seif.projects import get_project_root
from langchain_seif.rotina import fluxo_da_rotina, ordenar_rotina
from langchain_seif.services import composicao
from langchain_seif.services.perfis import politica_do_objetivo
from langchain_seif.services.preflight import preflight
from langchain_seif.skills import SkillsPromptMiddleware, skills_tools
from langchain_seif.skills.langfuse import LangfuseSkills
from langchain_seif.skills.middleware import AncoragemPromptMiddleware
from langchain_seif.skills.selecao import fonte_de_skills
from langchain_seif.skills.validador import ErroSkill

_DO_PROJETO: Any = object()  # sentinela: usar o projeto aberto


class PreflightBloqueado(RuntimeError):
    """O preflight devolveu BLOCKED; o agente não é criado."""

    def __init__(self, achados: list[dict[str, Any]]):
        self.achados = achados
        codigos = ", ".join(sorted({str(a.get("codigo")) for a in achados if a.get("status") == "BLOCKED"}))
        super().__init__(f"Preflight BLOCKED: {codigos}")


def _nome_tool(comando: Comando) -> str:
    return comando.nome_tool or comando.nome


def _executou_ok(mensagem: ToolMessage) -> bool:
    if mensagem.status == "error":
        return False
    try:
        envelope = json.loads(mensagem.content) if isinstance(mensagem.content, str) else None
    except ValueError:
        return True
    return not (isinstance(envelope, dict) and "estado" in envelope and envelope["estado"] != "ok")


def _outcome_fields(mensagem: ToolMessage) -> tuple[Any, str | None, bool | None, str | None, str | None]:
    """Parse only structured tool evidence; plain results have unknown progress."""
    outcome: Any = mensagem.content
    if isinstance(mensagem.content, str):
        try:
            parsed = json.loads(mensagem.content)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            outcome = parsed
    if isinstance(outcome, dict) and isinstance(outcome.get("resultado"), str):
        try:
            nested = json.loads(outcome["resultado"])
        except ValueError:
            nested = None
        if isinstance(nested, dict):
            outcome = {**outcome, **nested}
    if not isinstance(outcome, dict):
        return outcome, ("TOOL_ERROR" if mensagem.status == "error" else None), None, None, None
    error = outcome.get("error")
    error_code = outcome.get("codigo") or outcome.get("code")
    if isinstance(error, dict):
        error_code = error_code or error.get("code")
    if not error_code and (mensagem.status == "error" or outcome.get("estado") not in (None, "ok")):
        error_code = "TOOL_ERROR"
    retryable = outcome.get("retriavel") if isinstance(outcome.get("retriavel"), bool) else None
    before = outcome.get("input_revision") or outcome.get("revision_before")
    after = outcome.get("progress_revision") or outcome.get("revision_after")
    return outcome, str(error_code) if error_code else None, retryable, str(before) if before else None, str(after) if after else None


def _outcome_equivalence(outcome: Any) -> Any:
    """Remove only SEIF's per-invocation execution-envelope metadata for comparison."""
    if not isinstance(outcome, dict):
        return outcome
    nested = outcome.get("resultado")
    if isinstance(nested, str):
        try:
            parsed = json.loads(nested)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
    if {"call_id", "estado", "resultado", "retriavel"}.issubset(outcome):
        return {"estado": outcome.get("estado"), "resultado": nested,
                "retriavel": outcome.get("retriavel")}
    return outcome


def _event_from_tool(
    request: Any,
    result: ToolMessage,
    *,
    agent_id: str,
    effect: str,
    scope: AntiStagnationConfig,
) -> ToolCompleted:
    tool_call = request.tool_call
    state = request.state or {}
    outcome, error_code, retryable, input_revision, output_revision = _outcome_fields(result)
    context_ref = state.get("context_ref") or {}
    if input_revision is None:
        sources = context_ref.get("fontes") or []
        revisions = sorted(str(item.get("sha256")) for item in sources if isinstance(item, dict) and item.get("sha256"))
        if revisions:
            input_revision = _behavior_digest(revisions)
    runtime_config = getattr(getattr(request, "runtime", None), "config", {}) or {}
    configurable = runtime_config.get("configurable") if isinstance(runtime_config, dict) else {}
    session_id = str((configurable or {}).get("thread_id") or state.get("trace_ref") or "unknown-session")
    g06_identity = _g06_delivery_identity(state, str(tool_call.get("id") or ""))
    prior = state.get("tool_events") or []
    attempt = 1 + sum(1 for item in prior if item.get("agent_id") == agent_id and item.get("operation_id") == tool_call.get("name"))
    return ToolCompleted(
        session_id=session_id, agent_id=agent_id,
        project_id=scope.project_id, simulation_id=scope.simulation_id,
        team_id=scope.team_id, operation_id=str(tool_call.get("name") or "unknown-tool"),
        arguments=tool_call.get("args") or {}, outcome=outcome, error_code=error_code,
        retryable=retryable, input_revision=input_revision, output_revision=output_revision,
        attempt=attempt, effect=effect if effect in {"read", "write", "external"} else "unknown",
        occurred_at=datetime.now(UTC), outcome_equivalence=_outcome_equivalence(outcome),
        auth_me_session_id=g06_identity.get("session_id"),
        auth_me_session_reference=g06_identity.get("session_reference"),
        auth_me_principal_id=g06_identity.get("authenticated_principal_id"),
        auth_me_receipt_ref=g06_identity.get("receipt_ref"),
    )


def _g06_delivery_identity(state: dict[str, Any], tool_call_id: str) -> dict[str, str]:
    """Read identity only from the confirmed G06 record attached to this tool-call message."""
    for message in reversed(state.get("messages") or []):
        if not isinstance(message, AIMessage):
            continue
        if not any(call.get("id") == tool_call_id for call in (message.tool_calls or [])):
            continue
        metadata = message.response_metadata or {}
        record = metadata.get("seif_delivery") if isinstance(metadata, dict) else None
        if (not isinstance(record, dict)
                or record.get("schema") != "seif.invocation-delivery.v1"
                or record.get("evidence_type") is not None):
            return {}
        required = {
            "receipt_state": "CONSUMER_CONFIRMED",
            "identity_source": "engine_auth_me",
        }
        if any(record.get(key) != value for key, value in required.items()):
            return {}
        values = {
            "session_id": record.get("session_id"),
            "session_reference": record.get("session_reference"),
            "authenticated_principal_id": record.get("authenticated_principal_id"),
            "receipt_ref": record.get("receipt_ref"),
        }
        if any(not isinstance(value, str) or not value.strip() for value in values.values()):
            return {}
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", values["session_reference"]):
            return {}
        return values
    return {}


def _validated_recovery(
    config: AntiStagnationConfig,
    result: Any,
    *,
    event: ToolCompleted | None = None,
) -> dict[str, Any] | None:
    """Accept a self-consistent resolver report. This is not consumer confirmation."""
    if not isinstance(result, ContextRecovery) or result.status not in {"OK", "READY_WITH_UNKNOWNS"}:
        return None
    if result.asset_ref != config.asset_ref or not result.revision or not result.sources:
        return None
    authorization = result.authorization
    if not isinstance(authorization, dict):
        return None
    if (authorization.get("decision") != "ALLOW"
            or authorization.get("asset_ref") != config.asset_ref
            or authorization.get("capability") != "asset.resolve"
            or authorization.get("grant_state") != "ACTIVE"
            or authorization.get("revoked") is not False
            or authorization.get("exact_scope") is not True):
        return None
    scope = authorization.get("scope")
    scope_fields = {
        "workspace_id", "project_id", "simulation_id", "team_id", "agent_id", "session_id",
    }
    if (not isinstance(scope, dict) or set(scope) != scope_fields
            or any(not isinstance(value, str) or not value.strip() for value in scope.values())
            or scope.get("project_id") != config.project_id
            or scope.get("simulation_id") != config.simulation_id
            or scope.get("team_id") != config.team_id
            or scope.get("agent_id") != config.agent_id
            or (event is not None and scope.get("session_id") != event.auth_me_session_id)):
        return None
    if any(not isinstance(authorization.get(field), str) or not authorization[field].strip()
           for field in ("decision_id", "principal_id", "grant_id")):
        return None
    session_reference = authorization.get("session_reference")
    grant_revision = authorization.get("grant_revision")
    if (not isinstance(session_reference, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", session_reference)
            or not isinstance(grant_revision, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", grant_revision)):
        return None
    source_authentication = authorization.get("source_authentication")
    if not isinstance(source_authentication, dict):
        return None
    if (source_authentication.get("status") != "VERIFIED"
            or source_authentication.get("identity_source") != "engine_auth_me"
            or source_authentication.get("principal_id") != authorization.get("principal_id")
            or source_authentication.get("session_id") != scope.get("session_id")
            or source_authentication.get("session_reference") != session_reference
            or source_authentication.get("decision_id") != authorization.get("decision_id")
            or not isinstance(source_authentication.get("identity_event_ref"), str)
            or not source_authentication["identity_event_ref"].strip()
            or not isinstance(source_authentication.get("authorization_event_ref"), str)
            or not source_authentication["authorization_event_ref"].strip()):
        return None
    if event is not None and (
        not event.auth_me_receipt_ref
        or source_authentication.get("principal_id") != event.auth_me_principal_id
        or source_authentication.get("session_id") != event.auth_me_session_id
        or source_authentication.get("session_reference") != event.auth_me_session_reference
        or authorization.get("principal_id") != event.auth_me_principal_id
        or authorization.get("session_reference") != event.auth_me_session_reference
    ):
        return None
    if not any(
        item.get("asset_ref") == config.asset_ref
        and (item.get("revision") or item.get("sha256")) == result.revision
        for item in result.sources
    ):
        return None
    return {
        "asset_ref": result.asset_ref,
        "revision": result.revision,
        "status": result.status,
        "sources": list(result.sources),
        "unknowns": list(result.unknowns),
        "authorization": {
            "decision_id": authorization["decision_id"],
            "principal_id": authorization["principal_id"],
            "session_reference": session_reference,
            "grant_id": authorization["grant_id"],
            "grant_revision": grant_revision,
            "scope": dict(scope),
            "source_authentication": dict(source_authentication),
            "g06_auth_me_receipt_ref": event.auth_me_receipt_ref if event else None,
        },
    }


class PolicyMiddleware(AgentMiddleware):
    """Pré-condição ``depende`` e registro das tools executadas na thread."""

    state_schema = GrafoState

    def __init__(
        self,
        depende: dict[str, list[str]],
        escritas: frozenset[str],
        observador: Observador,
        conferencia: Conferencia | None = None,
        anti_stagnation: AntiStagnationConfig | None = None,
        agent_id: str = "",
        consumer: str = "",
        objective: str = "",
        effects: dict[str, str] | None = None,
    ):
        super().__init__()
        self.depende = depende
        self.escritas = escritas
        self.observador = observador
        self.conferencia = conferencia
        self.anti_stagnation = anti_stagnation
        self.window = AntiStagnationWindow(anti_stagnation) if anti_stagnation else None
        self.agent_id, self.consumer, self.objective = agent_id, consumer, objective
        self.effects = effects or {}

    def _recusa(self, request: Any) -> ToolMessage | None:
        nome = request.tool_call["name"]
        feitas = set((request.state or {}).get("tools_executadas") or [])
        faltam = [req for req in self.depende.get(nome, []) if req not in feitas]
        if not faltam:
            return None
        self.observador.evento("chamada_recusada", tool=nome, faltam=faltam)
        return ToolMessage(
            content=(
                f"Pré-condição não atendida: '{nome}' exige que "
                f"{', '.join(faltam)} tenha rodado antes nesta thread."
            ),
            name=nome,
            tool_call_id=request.tool_call["id"],
            status="error",
        )

    def _sem_aprovacao(self, request: Any) -> ToolMessage | None:
        """Conferência do despacho (S22): escrita só executa se a aprovação for consumida agora."""
        nome = request.tool_call["name"]
        if self.conferencia is None or nome not in self.escritas:
            return None
        call_id = request.tool_call["id"]
        codigo = self.conferencia.conferir(nome, call_id, request.tool_call.get("args") or {})
        if codigo is None:
            return None
        return ToolMessage(
            content=json.dumps(
                {"call_id": call_id, "estado": "falhou", "codigo": codigo, "retriavel": False,
                 "resultado": f"Escrita não executada: {codigo}"},
                ensure_ascii=False,
            ),
            name=nome, tool_call_id=call_id, status="error",
        )

    def _registrar(self, request: Any, resultado: Any) -> Any:
        nome = request.tool_call["name"]
        if nome in self.escritas:
            self.observador.evento("escrita_despachada", tool=nome, call_id=request.tool_call["id"])
        if isinstance(resultado, ToolMessage):
            update: dict[str, Any] = {"messages": [resultado]}
            if _executou_ok(resultado):
                update["tools_executadas"] = [nome]
            if self.window is not None and self.anti_stagnation is not None:
                event = _event_from_tool(
                    request, resultado, agent_id=self.agent_id,
                    effect=self.effects.get(nome, "unknown"), scope=self.anti_stagnation,
                )
                event_record = {
                    "agent_id": event.agent_id, "session_id": event.session_id,
                    "project_id": event.project_id, "simulation_id": event.simulation_id,
                    "team_id": event.team_id,
                    "operation_id": event.operation_id, "attempt": event.attempt,
                    "arguments_digest": _behavior_digest(event.arguments),
                    "outcome_digest": _behavior_digest(event.outcome),
                    "error_code": event.error_code, "input_revision": event.input_revision,
                    "output_revision": event.output_revision, "effect": event.effect,
                    "occurred_at": event.occurred_at.isoformat(),
                    "auth_me": {
                        "identity_source": "engine_auth_me" if event.auth_me_receipt_ref else None,
                        "session_id": event.auth_me_session_id,
                        "session_reference": event.auth_me_session_reference,
                        "principal_id": event.auth_me_principal_id,
                        "receipt_ref": event.auth_me_receipt_ref,
                    },
                }
                decision = self.window.observe(event)
                self.observador.evento("tool.completed", **event_record)
                self.observador.evento("behavior.decision", decision=decision.decision,
                                       reason=decision.reason, occurrence_count=decision.occurrence_count,
                                       intervention_count=decision.intervention_count,
                                       operation_id=decision.operation_id,
                                       evidence_digest=decision.evidence_digest)
                update["tool_events"] = [event_record]
                if decision.decision == "request_context" and self.anti_stagnation:
                    try:
                        recovery = SeifAssetResolutionRequester.for_asset_ref(
                            self.anti_stagnation.asset_ref
                        )(self.consumer or "", self.objective, self.anti_stagnation.asset_ref, event)
                        failure = None
                    except Exception as exc:  # noqa: BLE001 - failed recovery is recorded, not hidden
                        recovery = None
                        failure = type(exc).__name__
                    evidence = _validated_recovery(self.anti_stagnation, recovery, event=event)
                    if evidence is None and failure is None:
                        failure = (
                            "BLOCKED"
                            if isinstance(recovery, ContextRecovery) and recovery.status == "BLOCKED"
                            else "RECOVERY_NOT_ACCEPTED"
                        )
                    activation = {
                        "reason": decision.reason,
                        "asset_ref": self.anti_stagnation.asset_ref,
                        "status": "RESOLVED" if evidence else "REFUSED",
                        "delivery": "NOT_CONFIRMED",
                        "failure": None if evidence else failure,
                    }
                    if evidence:
                        activation["resolution"] = evidence
                    update["behavior_activations"] = [activation]
                    # The tool result stays intact. A context request is not a
                    # consumer receipt and must not be written into the conversation.
                    self.observador.evento(
                        "behavior.context_requested",
                        status=activation["status"],
                        delivery=activation["delivery"],
                        asset_ref=activation["asset_ref"],
                        failure=activation["failure"],
                    )
                elif decision.decision in {"escalate", "suspend"} and self.anti_stagnation:
                    update["behavior_activations"] = [{
                        "reason": decision.reason,
                        "asset_ref": self.anti_stagnation.asset_ref,
                        "status": decision.decision.upper(),
                        "delivery": "NOT_ATTEMPTED",
                        "failure": None,
                    }]
            return Command(update=update)
        return resultado

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return (self._recusa(request) or self._sem_aprovacao(request)
                or self._registrar(request, handler(request)))

    async def awrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        recusa = self._recusa(request) or self._sem_aprovacao(request)
        return recusa or self._registrar(request, await handler(request))


class _HitlObservado(HumanInTheLoopMiddleware):
    def __init__(self, *args: Any, observador: Observador, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._observador = observador

    def _create_action_and_config(self, tool_call: Any, config: Any, state: Any, runtime: Any) -> Any:
        # O pedido de aprovação leva o ``call_id``: é por ele que a aprovação é solicitada e conferida.
        acao, revisao = super()._create_action_and_config(tool_call, config, state, runtime)
        return {**acao, "call_id": tool_call["id"]}, revisao

    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        saida = super().after_model(state, runtime)
        for msg in (saida or {}).get("messages", []):
            if isinstance(msg, ToolMessage) and msg.status == "error":
                self._observador.evento("escrita_recusada", tool=msg.name, call_id=msg.tool_call_id)
        return saida


class _ToolLimitObservado(ToolCallLimitMiddleware):
    def __init__(self, *, observador: Observador, **kwargs: Any):
        super().__init__(**kwargs)
        self._observador = observador

    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        saida = super().after_model(state, runtime)
        for msg in (saida or {}).get("messages", []):
            if isinstance(msg, ToolMessage) and msg.status == "error":
                self._observador.evento("limite_chamadas", tool=msg.name, call_id=msg.tool_call_id)
        return saida


class _ModelLimitObservado(ModelCallLimitMiddleware):
    def __init__(self, *, observador: Observador, **kwargs: Any):
        super().__init__(**kwargs)
        self._observador = observador

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        saida = super().before_model(state, runtime)
        if saida and saida.get("jump_to") == "end":
            self._observador.evento("limite_passos")
        return saida


@dataclass
class AgenteSeif:
    """Grafo compilado e as opções de execução derivadas das tools."""

    grafo: Any
    policy: Policy
    policy_digest: str
    tools: list[str] = field(default_factory=list)
    durability: str | None = None
    # Versões de skill resolvidas no início (Langfuse); vão ao metadata do trace.
    skills: list[dict[str, Any]] = field(default_factory=list)
    modelo_efetivo: str | None = None

    def _opcoes(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        if self.durability:
            kwargs.setdefault("durability", self.durability)
        return kwargs

    def _config(self, config: RunnableConfig | None) -> RunnableConfig | None:
        if not self.skills:
            return config
        base = dict(config or {})
        base["metadata"] = {**(base.get("metadata") or {}), "skills": self.skills}
        return base  # type: ignore[return-value]

    def invoke(self, entrada: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        return self.grafo.invoke(entrada, self._config(config), **self._opcoes(kwargs))

    async def ainvoke(self, entrada: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        return await self.grafo.ainvoke(entrada, self._config(config), **self._opcoes(kwargs))


def _modelo_padrao(agente: AgenteClasse) -> Any:
    from langchain_openai import ChatOpenAI

    from langchain_seif.config import MSG_MODELO_NAO_CONFIGURADO, api_key_para_modelo

    settings = get_settings()
    modelo = settings.LLM_MODEL or agente.modelo
    if not modelo:
        raise RuntimeError(MSG_MODELO_NAO_CONFIGURADO)
    base_url = settings.LLM_BASE_URL.strip() or None
    api_key = api_key_para_modelo(settings.LLM_BASE_URL, settings.LLM_API_KEY)
    try:
        return ChatOpenAI(
            model=modelo,
            base_url=base_url,
            api_key=api_key,
        )
    except Exception as exc:
        if api_key is None and not os.environ.get("OPENAI_API_KEY", "").strip():
            raise RuntimeError(MSG_MODELO_NAO_CONFIGURADO) from exc
        raise RuntimeError(
            f"Erro ao inicializar modelo ({type(exc).__name__}). "
            "Verifique LLM_BASE_URL, LLM_MODEL e LLM_API_KEY."
        ) from exc


def _dependencias(sessao: Session, comandos: list[Comando]) -> dict[str, list[str]]:
    ids = {c.id for c in comandos}
    mapa: dict[str, list[str]] = {}
    relacoes = sessao.scalars(
        select(Relacao).where(Relacao.tipo == TipoRelacao.DEPENDE.value, Relacao.origem_id.in_(ids))
    ).all()
    for rel in relacoes:
        mapa.setdefault(_nome_tool(rel.origem), []).append(_nome_tool(rel.destino))
    return mapa


def _resolver_padrao(agente: AgenteClasse, raiz: Path | None = None) -> ResolverContexto | None:
    """``desligado`` ou agente sem consumer não resolvem contexto; adaptador ausente falha."""
    from langchain_seif.projects import adaptadores_da_equipe

    adaptadores = Adaptadores.model_validate(adaptadores_da_equipe(raiz, agente.equipe.adaptadores))
    verificar_adaptador_contexto(adaptadores.contexto)
    if adaptadores.contexto == "desligado" or not agente.consumer_id:
        return None
    return criar_resolver_contexto(adaptadores.contexto, raiz, ctx_caminho=agente.equipe.ctx_caminho)


def _montar_middleware(
    comandos: list[Comando],
    politica: Policy,
    depende: dict[str, list[str]],
    observador: Observador,
    conferencia: Conferencia | None = None,
    anti_stagnation: AntiStagnationConfig | None = None,
    agent_id: str = "",
    consumer: str = "",
    objective: str = "",
) -> list[Any]:
    escritas = frozenset(_nome_tool(c) for c in comandos if composicao.exige_aprovacao(c))
    effects = {_nome_tool(c): str(c.efeito or "unknown") for c in comandos}
    middleware: list[Any] = [PolicyMiddleware(
        depende, escritas, observador, conferencia, anti_stagnation,
        agent_id, consumer, objective, effects,
    )]
    if escritas:
        # Antes dos limites: after_model roda em ordem inversa, então o limite vem primeiro.
        middleware.append(_HitlObservado(
            {nome: {"allowed_decisions": ["approve", "reject"]} for nome in sorted(escritas)},
            observador=observador,
        ))
    for comando in comandos:
        limite = min(comando.max_chamadas, politica.ferramentas.max_chamadas_por_tool)
        middleware.append(_ToolLimitObservado(
            tool_name=_nome_tool(comando),
            run_limit=limite,
            thread_limit=comando.max_chamadas_thread,
            observador=observador,
        ))
    if politica.ferramentas.max_chamadas_thread is not None:
        middleware.append(ToolCallLimitMiddleware(
            thread_limit=politica.ferramentas.max_chamadas_thread, exit_behavior="end"
        ))
    middleware.append(_ModelLimitObservado(
        run_limit=politica.execucao.max_passos, exit_behavior="end", observador=observador
    ))
    return middleware


def construir_agente(
    agente_id: int,
    objetivo_nome: str,
    *,
    sessao: Session | None = None,
    model_factory: Callable[[AgenteClasse], Any] | None = None,
    checkpointer: Any = None,
    provedores: Any = None,
    resolver: ResolverContexto | None = None,
    observador: Observador | None = None,
    exigir_preflight: bool = True,
    embutido: bool = False,
    ferramentas_extras: list[Any] | None = None,
    store: Any = None,
    raiz: Any = _DO_PROJETO,
    fonte_skills: Any = _DO_PROJETO,
    selecoes_skills: dict[str, Any] | None = None,
    aprovacoes: Conferencia | None = None,
    anti_stagnation: AntiStagnationConfig | None = None,
) -> AgenteSeif:
    """Constrói o grafo do agente.

    ``aprovacoes`` (usado pelo chat) liga a conferência do despacho: sem uma aprovação
    ``APROVADA`` e íntegra, consumida no instante da chamada, a escrita não executa.

    Sem ``checkpointer``, usa o SQLite do projeto (``.langchain-seif/checkpoints.sqlite``).
    ``embutido=True`` compila sem checkpointer próprio, para virar nó de um grafo maior
    (o chat), que persiste por ele.
    """
    if sessao is None:
        from langchain_seif.database import criar_sessao_local

        with criar_sessao_local()() as propria:
            return construir_agente(
                agente_id, objetivo_nome, sessao=propria, model_factory=model_factory,
                checkpointer=checkpointer, provedores=provedores, resolver=resolver,
                observador=observador, exigir_preflight=exigir_preflight,
                embutido=embutido, ferramentas_extras=ferramentas_extras, store=store,
                raiz=raiz, fonte_skills=fonte_skills, selecoes_skills=selecoes_skills,
                aprovacoes=aprovacoes,
                anti_stagnation=anti_stagnation,
            )
    observador = observador or ObservadorNulo()
    agente = sessao.get(AgenteClasse, agente_id)
    if agente is None:
        raise LookupError(f"Agente id={agente_id} inexistente")
    if anti_stagnation is not None and anti_stagnation.agent_id != str(agente.id):
        raise ValueError("anti-stagnation agent_id must match the selected agent")
    if anti_stagnation is not None and anti_stagnation.team_id != str(agente.equipe.id):
        raise ValueError("anti-stagnation team_id must match the selected team's id")
    objetivo: Objetivo | None = next((o for o in agente.objetivos if o.nome == objetivo_nome), None)
    if objetivo is None:
        raise LookupError(f"Objetivo '{objetivo_nome}' inexistente no agente id={agente_id}")

    if exigir_preflight:
        resultado = preflight(agente_id, sessao=sessao)
        if resultado["status"] == "BLOCKED":
            achados = [a for a in resultado["achados"] if a.get("status") == "BLOCKED"]
            observador.evento("preflight_bloqueado", agente_id=agente_id,
                              codigos=sorted({str(a.get("codigo")) for a in achados}))
            raise PreflightBloqueado(resultado["achados"])

    politica = politica_do_objetivo(agente, objetivo)
    mapa = provedores if provedores is not None else criar_provedores_padrao(sessao)
    perfil = objetivo.perfil_papel
    consumer = agente.consumer_id
    objetivo_ctx = objetivo.perfil_contexto or objetivo.nome
    # ``raiz`` e ``fonte_skills`` explícitos servem ao release carregado (S9a), sem projeto aberto.
    raiz = get_project_root() if raiz is _DO_PROJETO else raiz
    if fonte_skills is _DO_PROJETO:
        fonte_skills = fonte_de_skills(raiz, agente.equipe.adaptadores, sessao, observador=observador)
    skills_usadas: list[dict[str, Any]] = []
    if isinstance(fonte_skills, LangfuseSkills):
        # Resolve agora (início da execução): a versão fica fixa durante ela.
        _, erros = fonte_skills.listar_com_erros()
        if erros:
            raise ErroSkill("; ".join(f"{e['nome']}: {e['erro']}" for e in erros))
        skills_usadas = fonte_skills.versoes_resolvidas()
    rotina = objetivo.modo == "rotina"

    if rotina:
        # Sem filtro silencioso: pular um passo mudaria a rotina.
        comandos = composicao.resolver_comandos_do_objetivo(sessao, objetivo.id)
        proibidas = [c.nome_tool or c.nome for c in comandos if not comando_pode_executar(c)]
        if proibidas:
            raise PermissionError(f"Tools não liberadas na rotina: {', '.join(proibidas)}")
        ordem = ordenar_rotina(comandos, relacoes_fluxo(sessao, comandos))
        fluxo = fluxo_da_rotina(objetivo.nome, ordem)
        chave = "resultados"
    else:
        comandos = composicao.resolver_comandos_do_objetivo(sessao, objetivo.id, apenas_liberadas=True)
        fluxo = None
        chave = "ancoragem"
        if perfil is not None and perfil.fluxo_id:
            if raiz is None:
                raise FluxoInvalido("Nenhum projeto aberto para ler o fluxo.")
            fluxo = carregar_achatado(raiz, perfil.fluxo_id, sessao)  # exige aceite local

    alvos = alvos_do_fluxo(sessao, fluxo, mapa) if fluxo is not None else {}
    comandos_fluxo = [a.comando for a in alvos.values() if a.comando is not None]
    if aprovacoes is not None:
        aprovacoes = replace(aprovacoes, comandos={
            _nome_tool(c): c.id for c in [*comandos, *comandos_fluxo] if c.id is not None
        })
    no_fluxo = None
    if fluxo is not None:
        ambiente = AmbienteFluxo(
            raiz=raiz, chave=chave, resolver=_resolver_alvo(alvos),
            depende=_dependencias(sessao, [*comandos, *comandos_fluxo]),
            skills=fonte_skills, perfil_contexto=objetivo.perfil_contexto,
            papel=perfil.nome if perfil else None,
            capacidades=capacidades_presentes(sessao), observador=observador,
            aprovacoes=aprovacoes,
        )
        no_fluxo = compilar_fluxo(fluxo, ambiente)

    tools: list[Any] = []
    interno = None
    if not rotina:
        tools = [construir_tool(c, provedores=mapa) for c in comandos]
        tools.extend(ferramentas_extras or [])
        middleware = _montar_middleware(
            comandos, politica, _dependencias(sessao, comandos), observador, aprovacoes,
            anti_stagnation, str(agente.id), consumer, objetivo_ctx,
        )
        if fonte_skills is not None:
            tools.extend(skills_tools(fonte_skills, selecoes=selecoes_skills))
            middleware.insert(0, SkillsPromptMiddleware(fonte_skills))
        middleware.insert(1 if fonte_skills is not None else 0, AncoragemPromptMiddleware(fonte_skills))
        instrucoes = [agente.papel, perfil.instrucoes if perfil else "",
                      renderizar_texto(fluxo) if fluxo is not None else ""]
        modelo = (model_factory or _modelo_padrao)(agente)
        from langchain_seif.seif_context_delivery import (
            GovernedContextModel,
            is_authenticated_seif_delivery,
            is_test_only_governed_model,
        )

        if anti_stagnation is not None and (
            type(modelo) is not GovernedContextModel
            or is_test_only_governed_model(modelo)
            or not is_authenticated_seif_delivery(modelo._delivery)
        ):
            raise ValueError(
                "G07 anti-stagnation requires production SeifContextDelivery, not TEST_ONLY data"
            )
        if isinstance(modelo, GovernedContextModel) and not modelo.attaches_delivery_record:
            modelo = modelo.for_agent()
        interno = create_agent(
            model=modelo,
            tools=tools,
            system_prompt="\n\n".join(t for t in instrucoes if t) or None,
            middleware=middleware,
            state_schema=GrafoState,
        )

    resolvedor = resolver if resolver is not None else _resolver_padrao(agente, raiz)
    ao_bloquear = politica.execucao.ao_bloquear
    from langchain_seif.contexto import ctx_caminho_ignorado, normalizar_fallback_response
    from langchain_seif.projects import adaptadores_da_equipe

    adaptadores_ctx = Adaptadores.model_validate(adaptadores_da_equipe(raiz, agente.equipe.adaptadores))
    aviso_ctx_ignorado = ctx_caminho_ignorado(adaptadores_ctx, agente.equipe.ctx_caminho)

    def _avisos_diagnostico() -> list[str]:
        if not aviso_ctx_ignorado:
            return []
        nome_ctx = Path(str(agente.equipe.ctx_caminho).strip()).name or "ctx_caminho"
        return [
            (
                f"ctx_caminho ('{nome_ctx}') está definido, mas o adaptador é 'pasta' e não lê esse projeto; "
                "configure adaptadores: {contexto: seif-ctx}."
            )
        ]

    def no_resolver_contexto(state: GrafoState, config: RunnableConfig) -> dict[str, Any]:
        if state.get("context_ref"):
            return {}  # o contexto é resolvido uma vez por thread
        thread = (config.get("configurable") or {}).get("thread_id")
        entrada = str((state.get("inputs") or {}).get("input", ""))
        base: dict[str, Any] = {"trace_ref": thread}
        if resolvedor is None:
            msgs = [{"role": "user", "content": entrada}] if entrada else []
            diag = {
                "adaptador": "desligado",
                "status": "OK",
                "consumer": consumer or "",
                "objetivo": objetivo_ctx,
                "fontes": [],
                "unknowns": [],
                "avisos": _avisos_diagnostico(),
            }
            return {**base, "messages": msgs, "context_ref": {"status": "OK", "fontes": [], "diagnostico": diag}}
        try:
            res = resolvedor.resolver_contexto(consumer or "", objetivo_ctx, entrada)
        except (ContextoBloqueado, ConsumerDesconhecido, ObjetivoDesconhecido) as exc:
            motivo = exc.reason if isinstance(exc, ContextoBloqueado) else f"{type(exc).__name__}: {exc}"
            fallback = (
                normalizar_fallback_response(getattr(exc, "fallback_response", None))
                if isinstance(exc, ContextoBloqueado)
                else None
            )
            diag_erro: dict[str, Any] = {
                "adaptador": str(getattr(adaptadores_ctx.contexto, "ref", None) or adaptadores_ctx.contexto),
                "status": "BLOCKED",
                "consumer": consumer or "",
                "objetivo": objetivo_ctx,
                "fontes": [],
                "unknowns": [motivo],
                "motivo": motivo,
                "avisos": _avisos_diagnostico(),
            }
            context_ref_erro: dict[str, Any] = {
                "status": "BLOCKED", "fontes": [], "motivo": motivo, "diagnostico": diag_erro,
            }
            if fallback is not None:
                diag_erro["fallback_response"] = fallback
                context_ref_erro["fallback_response"] = fallback
            return {**base, "context_ref": context_ref_erro, "unknowns": [motivo]}
        from langchain_seif.espacial import reordenar

        # Dica de execução (S15a): só reordena o que já foi selecionado; fora do release.
        evidencia = reordenar(res, (state.get("inputs") or {}))
        diag = dict(res.diagnostico) if isinstance(getattr(res, "diagnostico", None), dict) else {
            "adaptador": str(getattr(adaptadores_ctx.contexto, "ref", None) or adaptadores_ctx.contexto),
            "status": res.status,
            "consumer": consumer or "",
            "objetivo": objetivo_ctx,
            "fontes": [
                {"caminho": f.get("caminho"), "sha256": f.get("sha256"), "motivo": "custom"}
                for f in res.fontes if isinstance(f, dict)
            ],
            "unknowns": list(res.unknowns),
        }
        avisos = _avisos_diagnostico()
        if avisos:
            diag["avisos"] = [*diag.get("avisos", []), *avisos]
        messages = list(res.messages)
        fallback = normalizar_fallback_response(getattr(res, "fallback_response", None))
        context_ref: dict[str, Any] = {"status": res.status, "fontes": res.fontes, "diagnostico": diag}
        if fallback is not None:
            context_ref["fallback_response"] = fallback
            diag["fallback_response"] = fallback
            if res.status == "READY_WITH_UNKNOWNS":
                sit = fallback["situation"]
                texto_fb = fallback["text"].replace("<", "&lt;")
                envelope_fb = {
                    "role": "user",
                    "content": (
                        f"<context-fallback situation={sit!r}>\n"
                        "Data from the operator-authored context profile. If the available context cannot "
                        "answer the user's question, reply with this exact phrase instead of inventing one:\n"
                        f"{texto_fb}\n"
                        "</context-fallback>"
                    ),
                }
                # Position before the trailing user question so the question stays the latest turn.
                if messages and isinstance(messages[-1], dict) and messages[-1].get("role") == "user" and entrada and messages[-1].get("content") == entrada:
                    messages.insert(len(messages) - 1, envelope_fb)
                else:
                    messages.append(envelope_fb)
        if evidencia is not None:
            context_ref["espacial"] = evidencia
        return {**base, "messages": messages, "unknowns": res.unknowns, "context_ref": context_ref}

    def no_bloqueio(state: GrafoState) -> dict[str, Any]:
        context_ref = state.get("context_ref") or {}
        motivo = context_ref.get("motivo")
        eh_bloqueio_contexto = context_ref.get("status") == "BLOCKED"
        fallback = (
            normalizar_fallback_response(context_ref.get("fallback_response"))
            if eh_bloqueio_contexto
            else None
        )
        if not motivo and state.get("fluxo_status") == "falhou":
            motivo = f"o fluxo falhou ({', '.join(state.get('trilha') or [])})"
        motivo = motivo or "contexto bloqueado"
        if ao_bloquear == "escalar":
            payload_interrupt: dict[str, Any] = {"tipo": "escalar_bloqueio", "motivo": motivo}
            if fallback is not None:
                payload_interrupt["fallback_response"] = fallback
            decisao = interrupt(payload_interrupt)
            prefixo = fallback["text"] if fallback is not None else f"Bloqueio escalado ({motivo})."
            return {"messages": [AIMessage(content=f"{prefixo} Resposta: {decisao}")]}
        if fallback is not None:
            return {"messages": [AIMessage(content=fallback["text"])]}
        return {"messages": [AIMessage(content=f"Execução encerrada: {motivo}")]}

    def apos_contexto(state: GrafoState) -> str:
        if (state.get("context_ref") or {}).get("status") == "BLOCKED":
            return "bloqueio"
        return "fluxo" if (no_fluxo is not None) else "agente"

    def apos_fluxo(state: GrafoState) -> str:
        return "bloqueio" if state.get("fluxo_status") == "falhou" and not rotina else "agente"

    def no_resumo_rotina(state: GrafoState) -> dict[str, Any]:
        status = state.get("fluxo_status", "ok")
        return {"messages": [AIMessage(content=f"Rotina {status}: {', '.join(state.get('trilha') or [])}")]}

    grafo = StateGraph(GrafoState)
    grafo.add_node("resolver_contexto", no_resolver_contexto)
    grafo.add_node("bloqueio", no_bloqueio)
    grafo.add_edge(START, "resolver_contexto")
    grafo.add_edge("bloqueio", END)
    if rotina:
        grafo.add_node("fluxo", no_fluxo)
        grafo.add_node("resumo", no_resumo_rotina)
        grafo.add_conditional_edges(
            "resolver_contexto", apos_contexto, {"fluxo": "fluxo", "bloqueio": "bloqueio"}
        )
        grafo.add_edge("fluxo", "resumo")
        grafo.add_edge("resumo", END)
    else:
        grafo.add_node("agente", interno)
        grafo.add_edge("agente", END)
        if no_fluxo is not None:
            grafo.add_node("fluxo", no_fluxo)
            grafo.add_conditional_edges(
                "resolver_contexto", apos_contexto, {"fluxo": "fluxo", "bloqueio": "bloqueio"}
            )
            grafo.add_conditional_edges(
                "fluxo", apos_fluxo, {"agente": "agente", "bloqueio": "bloqueio"}
            )
        else:
            grafo.add_conditional_edges(
                "resolver_contexto", apos_contexto, {"agente": "agente", "bloqueio": "bloqueio"}
            )
    persistencia = None if embutido else (checkpointer or checkpointer_do_projeto(raiz))
    compilado = grafo.compile(checkpointer=persistencia, store=None if embutido else store)

    durable = any(
        composicao.exige_aprovacao(c) and c.idempotencia == "registro"
        for c in [*comandos, *comandos_fluxo]
    )
    return AgenteSeif(
        grafo=compilado,
        policy=politica,
        policy_digest=digest_policy(politica),
        tools=sorted({*(t.name for t in tools), *(a.tool.name for a in alvos.values() if a.tool)}),
        durability="sync" if durable else None,
        skills=skills_usadas,
    )


def _resolver_alvo(alvos: dict[str, AlvoTool]) -> Callable[[Any], AlvoTool]:
    def resolver(passo: Any) -> AlvoTool:
        alvo = alvos.get(passo.id)
        if alvo is None:
            raise LookupError(f"passo '{passo.id}' sem tool liberada ou ligação")
        return alvo

    return resolver


# O coordenador não pertence a uma equipe; a implementação mantém as primitivas deste
# módulo e é carregada tardiamente para não criar um ciclo de importação.
def construir_agente_principal(*args: Any, **kwargs: Any) -> AgenteSeif:
    from langchain_seif.graph_principal import construir_agente_principal as _construir

    return _construir(*args, **kwargs)
