"""Transporte ``memoria``: consumers como nós de um grafo, com handoff por ``Command`` (S8a).

Cada consumer é um agente (``construir_agente(embutido=True)``) chamado por um nó do grafo
do chat. O histórico é **por consumer**: o prompt de um agente nunca recebe o que foi
dito a outro. A delegação entre consumers leva só **referências** (chaves validadas, sem
texto livre); o destinatário resolve o próprio contexto.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, NotRequired, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import merge_configs
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command
from sqlalchemy.orm import sessionmaker

from langchain_seif.aprovacoes import Conferencia
from langchain_seif.auditoria import Auditoria, ObservadorComposto, ObservadorDeAuditoria
from langchain_seif.cadeia import ChainGuard
from langchain_seif.estado import anexar_itens, mesclar
from langchain_seif.graph import AgenteSeif, construir_agente
from langchain_seif.models import AgenteClasse, Chat
from langchain_seif.observabilidade import (
    ChatRef,
    Observador,
    ObservadorNulo,
    config_de_execucao,
    criar_observador_langfuse,
)
from langchain_seif.policy import Observabilidade

NOME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
REFERENCIA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:-]{0,99}$")
ENDERECO_RE = re.compile(r"^@([A-Za-z0-9][A-Za-z0-9_-]*)\s*(.*)$", re.DOTALL)
MAX_REFERENCIAS = 10


def referencia_valida(valor: Any) -> bool:
    """Chave opaca curta; nunca deve poder virar caminho ou URL por engano."""
    return (
        isinstance(valor, str)
        and REFERENCIA_RE.match(valor) is not None
        and ".." not in valor
        and "//" not in valor
        and "://" not in valor
        and not valor.startswith("/")
    )


class EstadoChat(TypedDict):
    entrada: NotRequired[str]
    inputs: NotRequired[dict[str, Any]]
    pendente: NotRequired[dict[str, str]]
    historicos: NotRequired[Annotated[dict[str, Any], mesclar]]
    contextos: NotRequired[Annotated[dict[str, Any], mesclar]]
    conversa: NotRequired[Annotated[list[dict[str, str]], anexar_itens]]
    saltos: NotRequired[int]


class ConsumerInvalido(ValueError):
    pass


def consumer_do_agente(agente: AgenteClasse) -> str:
    consumer = agente.consumer_id or agente.nome
    if not NOME_RE.match(consumer):
        raise ConsumerInvalido(f"Nome de consumer inválido: {consumer!r}")
    return consumer


def criar_tool_delegar(origem: str, destinos: set[str]) -> Any:
    @tool("delegar")
    def delegar(
        consumer: str,
        referencias: list[str],
        tool_call_id: Annotated[str, InjectedToolCallId],
    ) -> Command | str:
        """Delega a outro consumer passando só referências (chaves), nunca texto livre.

        O destinatário resolve o próprio contexto; o que você sabe não é copiado para ele.
        """
        if consumer == origem or consumer not in destinos:
            return f"Consumer inválido para delegação: {consumer!r}. Opções: {sorted(destinos)}"
        if not referencias or len(referencias) > MAX_REFERENCIAS or not all(
            referencia_valida(r) for r in referencias
        ):
            return (
                f"Referências inválidas: use de 1 a {MAX_REFERENCIAS} chaves curtas "
                "(letras, números, '_', '-', '.', '/', ':'), sem espaços, texto, '..', "
                "'/' no início, '//' ou '://'."
            )
        return Command(update={
            "handoff": {"para": consumer, "referencias": list(referencias)},
            "messages": [ToolMessage(
                content=f"Delegado a @{consumer} com {len(referencias)} referência(s).",
                tool_call_id=tool_call_id, name="delegar",
            )],
        })

    return delegar


def _texto_final(mensagens: list[Any]) -> str:
    for mensagem in reversed(mensagens):
        if isinstance(mensagem, AIMessage) and not mensagem.tool_calls:
            conteudo = mensagem.content
            return conteudo if isinstance(conteudo, str) else str(conteudo)
    return ""


@dataclass
class ChatRuntime:
    """O grafo do chat compilado e as operações para falar com ele."""

    chat_id: int
    thread_id: str
    grafo: Any
    consumers: list[str]
    agentes: dict[str, AgenteSeif] = field(default_factory=dict)
    inputs: dict[str, Any] = field(default_factory=dict)
    durability: str | None = None

    @property
    def config(self) -> RunnableConfig:
        return {"configurable": {"thread_id": self.thread_id}}

    def _opcoes(self) -> dict[str, Any]:
        return {"durability": self.durability} if self.durability else {}

    def enviar(self, texto: str) -> dict[str, Any]:
        """Mensagem humana: ``@consumer texto`` endereça um consumer; sem ``@`` vai ao primeiro."""
        return self.grafo.invoke(
            {"entrada": texto, "inputs": dict(self.inputs)}, self.config, **self._opcoes()
        )

    def retomar(self, resposta: Any) -> dict[str, Any]:
        """Responde à pausa pendente (aprovação, passo humano) pelo mesmo ``thread_id``."""
        comando = resposta if isinstance(resposta, Command) else Command(resume=resposta)
        return self.grafo.invoke(comando, self.config, **self._opcoes())

    def estado(self) -> dict[str, Any]:
        return dict(self.grafo.get_state(self.config).values)

    def interrupcoes(self) -> list[Any]:
        """Valores dos ``interrupt`` pendentes do chat, na ordem do grafo."""
        return [i.value for tarefa in self.grafo.get_state(self.config).tasks for i in tarefa.interrupts]

    def chamadas_pendentes(self) -> list[dict[str, Any]]:
        """``tool_calls`` ainda sem resposta nos subgrafos pausados (chats anteriores à S22).

        O agente roda dentro do nó do consumer; o estado dele só existe nos checkpoints de
        namespace próprio, que são lidos direto do checkpointer.
        """
        saida: list[dict[str, Any]] = []
        vistos: set[str] = set()
        for tupla in self.grafo.checkpointer.list({"configurable": {"thread_id": self.thread_id}}):
            ns = tupla.config["configurable"].get("checkpoint_ns", "")
            if not ns or ns in vistos:
                continue  # só o checkpoint mais recente de cada subgrafo
            vistos.add(ns)
            mensagens = (tupla.checkpoint.get("channel_values") or {}).get("messages") or []
            respondidas = {m.tool_call_id for m in mensagens if isinstance(m, ToolMessage)}
            ultima = next((m for m in reversed(mensagens) if isinstance(m, AIMessage)), None)
            for chamada in (ultima.tool_calls if ultima else []):
                if chamada.get("id") not in respondidas and chamada.get("id") not in {c["id"] for c in saida}:
                    saida.append(dict(chamada))
        return saida


def construir_chat(
    sessao: Any,
    chat: Chat,
    agentes: list[AgenteClasse],
    *,
    raiz: Path | None,
    auditoria: Auditoria,
    limite_saltos: int,
    model_factory: Any = None,
    provedores: Any = None,
    resolver: Any = None,
    checkpointer: Any = None,
    store: Any = None,
    observador: Observador | None = None,
    inputs: dict[str, Any] | None = None,
) -> ChatRuntime:
    consumers = [consumer_do_agente(a) for a in agentes]
    if len(set(consumers)) != len(consumers):
        raise ConsumerInvalido("Consumers repetidos no chat")
    chat_ref = ChatRef.de_chat(chat)
    subgrafos: dict[str, AgenteSeif] = {}
    configs: dict[str, dict[str, Any]] = {}
    for agente, consumer in zip(agentes, consumers, strict=True):
        objetivo = next(o for o in agente.objetivos if o.nome == chat.objetivo)
        base = ObservadorDeAuditoria(auditoria, chat_id=chat.id, consumer=consumer)
        observadores: list[Observador] = [base, observador or ObservadorNulo()]
        langfuse = criar_observador_langfuse(
            Observabilidade.model_validate(agente.observabilidade or {}), base,
            chat_id=chat.id, consumer=consumer,
        )
        if langfuse is not None:
            observadores.append(langfuse)
        destinos = set(consumers) - {consumer}
        subgrafos[consumer] = construir_agente(
            agente.id, chat.objetivo, sessao=sessao, model_factory=model_factory,
            provedores=provedores, resolver=resolver, embutido=True, exigir_preflight=False,
            observador=ObservadorComposto(*observadores),
            ferramentas_extras=[criar_tool_delegar(consumer, destinos)] if destinos else None,
            aprovacoes=Conferencia(
                chat_id=chat.id, thread_id=chat.thread_id,
                fabrica=sessionmaker(bind=sessao.get_bind(), autoflush=False), auditoria=auditoria,
            ),
        )
        extra = config_de_execucao(agente, objetivo, chat_ref, base)
        extra.pop("configurable", None)  # o thread_id vem do grafo do chat
        if subgrafos[consumer].skills:
            extra["metadata"] = {**extra.get("metadata", {}), "skills": subgrafos[consumer].skills}
        configs[consumer] = extra

    grafo = StateGraph(EstadoChat)

    def no_endereco(state: EstadoChat) -> Command:
        texto = (state.get("entrada") or "").strip()
        destino, resto = consumers[0], texto
        achado = ENDERECO_RE.match(texto)
        if achado:
            destino, resto = achado.group(1), achado.group(2).strip()
        aviso = None
        if destino not in consumers:
            aviso = f"Consumer desconhecido: @{destino}. Opções: {', '.join('@' + c for c in consumers)}"
        elif not resto:
            aviso = "Mensagem vazia."
        if aviso:
            return Command(goto=END, update={
                "conversa": [{"de": "sistema", "para": "usuario", "texto": aviso}], "saltos": 0,
            })
        auditoria.registrar("chat.mensagem_humana", chat_id=chat.id, para=destino)
        return Command(goto=f"consumer_{destino}", update={
            "pendente": {"para": destino, "de": "usuario", "texto": resto},
            "saltos": 0,  # mensagem humana reinicia a cadeia
            "conversa": [{"de": "usuario", "para": destino, "texto": resto}],
        })

    def criar_no(consumer: str):
        def no(state: EstadoChat, config: RunnableConfig) -> Command:
            pendente = state["pendente"]
            historico = list((state.get("historicos") or {}).get(consumer, []))
            contexto = (state.get("contextos") or {}).get(consumer)
            extras = {k: v for k, v in (state.get("inputs") or {}).items() if k != "input"}
            if contexto:  # contexto deste consumer já resolvido neste chat
                entrada = {
                    "messages": [*historico, HumanMessage(pendente["texto"])],
                    "context_ref": contexto, "inputs": extras,
                }
            else:
                entrada = {"messages": historico, "inputs": {**extras, "input": pendente["texto"]}}
            resultado = subgrafos[consumer].grafo.invoke(entrada, merge_configs(config, configs[consumer]))
            if resultado.get("__interrupt__"):
                # O agente pediu aprovação: repassa a pausa ao grafo do chat (retoma pelo mesmo thread_id).
                raise GraphInterrupt(resultado["__interrupt__"])
            mensagens = resultado["messages"]
            atualizacao: dict[str, Any] = {
                "historicos": {consumer: mensagens},
                "conversa": [{"de": consumer, "para": "usuario", "texto": _texto_final(mensagens)}],
            }
            if resultado.get("context_ref"):
                atualizacao["contextos"] = {consumer: resultado["context_ref"]}
            handoff = resultado.get("handoff")
            if not handoff or handoff.get("para") not in consumers or handoff["para"] == consumer:
                return Command(goto=END, update=atualizacao)
            guarda = ChainGuard(limite_saltos, {chat.thread_id: state.get("saltos") or 0})
            if not guarda.registrar_salto(chat.thread_id):
                auditoria.registrar(
                    "chat.cadeia_estourada", chat_id=chat.id, consumer=consumer, limite=limite_saltos
                )
                atualizacao["conversa"].append({
                    "de": "sistema", "para": "usuario",
                    "texto": f"Cadeia interrompida: limite de {limite_saltos} saltos.",
                })
                return Command(goto=END, update=atualizacao)
            destino = handoff["para"]
            referencias = [r for r in handoff.get("referencias", []) if referencia_valida(r)]
            texto = f"[delegação de @{consumer}] referências: {', '.join(referencias)}"
            auditoria.registrar(
                "chat.handoff", chat_id=chat.id, de=consumer, para=destino, referencias=referencias,
                salto=guarda.contagem(chat.thread_id),
            )
            atualizacao["conversa"].append({"de": consumer, "para": destino, "texto": texto})
            atualizacao["pendente"] = {"para": destino, "de": consumer, "texto": texto}
            atualizacao["saltos"] = guarda.contagem(chat.thread_id)
            return Command(goto=f"consumer_{destino}", update=atualizacao)

        return no

    grafo.add_node("endereco", no_endereco, destinations=tuple(f"consumer_{c}" for c in consumers))
    for consumer in consumers:
        grafo.add_node(
            f"consumer_{consumer}", criar_no(consumer),
            destinations=(END, *(f"consumer_{c}" for c in consumers)),
        )
    grafo.add_edge(START, "endereco")
    compilado = grafo.compile(checkpointer=checkpointer, store=store)
    return ChatRuntime(
        chat_id=chat.id, thread_id=chat.thread_id, grafo=compilado, consumers=consumers,
        agentes=subgrafos, inputs=dict(inputs or {}),
        durability="sync" if any(a.durability for a in subgrafos.values()) else None,
    )
