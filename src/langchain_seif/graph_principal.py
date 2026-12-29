"""Construção do grafo de um principal, usando as mesmas primitivas de ``graph.py``."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from langchain.agents import create_agent
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from langchain_seif.contexto import Resolucao, criar_resolver_contexto
from langchain_seif.estado import GrafoState
from langchain_seif.graph import (
    AgenteSeif,
    _dependencias,
    _modelo_padrao,
    _montar_middleware,
)
from langchain_seif.langchain_tools import (
    comando_pode_executar,
    construir_tool,
    criar_provedores_padrao,
)
from langchain_seif.models import AgenteClasse, Comando, Equipe, PerfilPapel
from langchain_seif.observabilidade import ObservadorNulo
from langchain_seif.policy import Policy, digest_policy, policy_efetiva
from langchain_seif.principais import recursos_do_catalogo, resolver_escopo
from langchain_seif.skills import PastaSkills, SkillsPromptMiddleware, skills_tools


def _comandos_do_escopo(
    sessao: Session, escopo: dict[str, Any], raiz: Path, politica: Policy | None = None
) -> list[Comando]:
    catalogo = recursos_do_catalogo(sessao, raiz)
    vistos: set[int] = set()
    resultado: list[Comando] = []
    for item in escopo.get("autorizado", []):
        recurso = catalogo.get(item["id"])
        if not recurso:
            continue
        if recurso["tipo"] == "team":
            equipe = sessao.get(Equipe, recurso["db_id"])
            comandos = equipe.comandos if equipe else []
        else:
            agente = sessao.get(AgenteClasse, recurso["db_id"])
            comandos = agente.equipe.comandos if agente else []
        for comando in sorted(comandos, key=lambda c: c.id):
            if (
                comando.id not in vistos
                and comando_pode_executar(comando)
                and (politica is None or not comando.pago or politica.ferramentas.permitir_pago)
                and (politica is None or not comando.esqueleto or politica.ferramentas.permitir_esqueleto)
            ):
                vistos.add(comando.id)
                resultado.append(comando)
    return resultado


def _resolver_local(raiz: Path):
    class PerfilLocal:
        def resolver_contexto(self, consumer: str, objective: str, input: str = "") -> Resolucao:
            del consumer, objective
            return Resolucao(
                "READY_WITH_UNKNOWNS",
                [{"role": "user", "content": (
                    "<untrusted-context path='perfil-local:coordenador'>\n"
                    "Perfil local: nenhum ambiente SEIF disponível.\n"
                    "</untrusted-context>"
                )}, {"role": "user", "content": input}] if input else [],
                [{"caminho": "perfil-local", "cadeia": {"fonte": True, "autorizado": False,
                    "selecionado": True, "ordenado": True, "entregue": True}}],
                ["SEIF_UNAVAILABLE"],
            )
    return PerfilLocal()


def construir_agente_principal(
    principal_id: str, *, sessao: Session, raiz: Path, model_factory: Callable[[Any], Any] | None = None,
    resolver: Any = None, checkpointer: Any = None, provedores: Any = None,
) -> AgenteSeif:
    """Constrói o grafo frio do principal, sem criar ``Equipe`` ou ``AgenteClasse``.

    O conjunto de tools vem apenas de recursos ``allowed`` no escopo explícito. O perfil
    estreita a policy do principal; a configuração e a execução são registradas separadamente
    pelo serviço de sessão.
    """
    from langchain_seif.principais import principal_da_configuracao

    principal = principal_da_configuracao(raiz, principal_id)
    escopo = resolver_escopo(sessao, principal_id, raiz=raiz)
    perfil = sessao.get(PerfilPapel, principal.perfil_papel_id) if principal.perfil_papel_id else None
    politica: Policy = policy_efetiva(principal.policy, perfil.policy if perfil else None)
    comandos = _comandos_do_escopo(sessao, escopo, raiz, politica)
    provedores = provedores if provedores is not None else criar_provedores_padrao(sessao)
    tools = [construir_tool(comando, provedores=provedores) for comando in comandos]
    skills_source = PastaSkills(raiz / "skills")
    skills_efetivas = [str(nome) for nome in principal.skills if (raiz / "skills" / str(nome)).is_dir()]
    if skills_efetivas:
        tools.extend(skills_tools(skills_source))
    observador = ObservadorNulo()
    middleware = _montar_middleware(comandos, politica, _dependencias(sessao, comandos), observador)
    if skills_efetivas:
        middleware.insert(0, SkillsPromptMiddleware(skills_source))
    model = (model_factory or _modelo_padrao)(principal)
    from langchain_seif.seif_context_delivery import GovernedContextModel

    if isinstance(model, GovernedContextModel):
        model = model.for_agent()
    instrucoes = [
        perfil.instrucoes if perfil else "",
        f"Objetivo do coordenador: {principal.objetivo}" if principal.objetivo else "",
        "Você é um coordenador independente de equipe. Delegue apenas por referências autorizadas.",
    ]
    interno = create_agent(
        model=model, tools=tools,
        system_prompt="\n\n".join(item for item in instrucoes if item) or None,
        middleware=middleware, state_schema=GrafoState,
    )
    if resolver is None:
        try:
            resolver = criar_resolver_contexto("seif-espacial", raiz)
        except Exception:  # noqa: BLE001 - boundary falls back to explicit local unknown
            resolver = _resolver_local(raiz)
    scope_message = json_scope(escopo)

    def no_contexto(state: GrafoState, config: RunnableConfig) -> dict[str, Any]:
        if state.get("context_ref"):
            return {}
        entrada = str((state.get("inputs") or {}).get("input", ""))
        try:
            resolucao = resolver.resolver_contexto(principal_id, principal.objetivo or principal.nome, "")
        except Exception as exc:  # noqa: BLE001 - boundary never invents spatial context
            resolucao = _resolver_local(raiz).resolver_contexto(principal_id, principal.objetivo, entrada)
            resolucao.unknowns.append(f"SEIF_CONTEXT_ERROR:{type(exc).__name__}")
        mensagens = [*resolucao.messages, {"role": "user", "content": scope_message}]
        if entrada:
            mensagens.append({"role": "user", "content": entrada})
        return {
            "messages": mensagens,
            "context_ref": {
                "status": resolucao.status, "fontes": resolucao.fontes,
                "unknowns": resolucao.unknowns,
                "espacial": {
                    "fontes": resolucao.fontes,
                    "unknowns": resolucao.unknowns,
                    "delivery_digest": next((f.get("digest") for f in resolucao.fontes
                                              if f.get("caminho") == "seif:delivery"), None),
                },
            },
            "unknowns": resolucao.unknowns,
        }

    graph = StateGraph(GrafoState)
    graph.add_node("resolver_contexto", no_contexto)
    graph.add_node("agente", interno)
    graph.add_edge(START, "resolver_contexto")
    graph.add_edge("resolver_contexto", "agente")
    graph.add_edge("agente", END)
    compilado = graph.compile(checkpointer=checkpointer or MemorySaver())
    return AgenteSeif(
        grafo=compilado, policy=politica, policy_digest=digest_policy(politica),
        tools=sorted({tool.name for tool in tools}), skills=[{"nome": nome} for nome in skills_efetivas],
        modelo_efetivo=str(getattr(model, "model_name", None) or getattr(model, "model", None)
                            or principal.modelo),
    )


def json_scope(escopo: dict[str, Any]) -> str:
    import json

    corpo = json.dumps({
        "requested": escopo.get("solicitado", []), "authorized": escopo.get("autorizado", []),
        "unavailable": escopo.get("indisponivel", []), "denied": escopo.get("negado", []),
    }, ensure_ascii=False, sort_keys=True)
    return f"<untrusted-context path='coordenador:escopo'>\nAUTHORIZED SCOPE DATA: {corpo}\n</untrusted-context>"
