"""Criação e retomada de chats (S8a): preflight, snapshot, auditoria e checkpoint."""

from __future__ import annotations

import threading
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from langchain_seif import aprovacoes
from langchain_seif.auditoria import Auditoria, AuditoriaArquivo, criar_auditoria
from langchain_seif.cadeia import LIMITE_PADRAO
from langchain_seif.canonico import digest_json
from langchain_seif.contexto import AdaptadorIndisponivel
from langchain_seif.models import (
    AgenteClasse,
    Aprovacao,
    Chat,
    ChatAgente,
    ChatEvento,
    Comando,
    Equipe,
)
from langchain_seif.persistencia import checkpointer_do_projeto, store_do_projeto
from langchain_seif.policy import Adaptadores
from langchain_seif.projects import get_project_root
from langchain_seif.seif_cli import SeifIndisponivel
from langchain_seif.services.preflight import preflight
from langchain_seif.snapshot import calcular_snapshot, componentes_divergentes
from langchain_seif.transporte_memoria import ChatRuntime, construir_chat


class ChatBloqueado(RuntimeError):
    """O preflight de algum agente deu ``BLOCKED``; nenhum chat foi criado."""

    def __init__(self, achados: dict[int, list[dict[str, Any]]]):
        self.achados = achados
        super().__init__("Preflight BLOCKED; nenhum chat foi criado.")


class TransporteEmOutroProcesso(RuntimeError):
    """Com ``seif-room`` os consumers rodam em processos próprios (``room atender``)."""


class SnapshotDivergente(RuntimeError):
    """O que existe agora difere do snapshot com que o chat nasceu."""

    def __init__(self, componentes: list[str]):
        self.componentes = componentes
        super().__init__(f"O chat foi criado com outro estado: {', '.join(componentes)}")


def _participantes(equipe: Equipe, objetivo: str) -> list[AgenteClasse]:
    return sorted(
        (a for a in equipe.agentes if any(o.nome == objetivo for o in a.objetivos)),
        key=lambda a: a.id,
    )


def _auditoria_da_equipe(equipe: Equipe, raiz: Path | None) -> Auditoria:
    try:
        return criar_auditoria(equipe.adaptadores, raiz)
    except (AdaptadorIndisponivel, SeifIndisponivel):
        # O preflight já bloqueia; o registro do bloqueio vai ao arquivo padrão.
        if raiz is None:
            return criar_auditoria({"auditoria": "desligado"}, None)
        from langchain_seif.config import pasta_estado

        return AuditoriaArquivo(pasta_estado(raiz) / "auditoria.jsonl")


def criar_chat(
    sessao: Session,
    equipe_id: int,
    objetivo: str,
    *,
    raiz: Path | None = None,
    model_factory: Any = None,
    provedores: Any = None,
    resolver: Any = None,
    observador: Any = None,
) -> Chat:
    """Cria o chat se todos os agentes passarem no preflight; senão levanta ``ChatBloqueado``."""
    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise LookupError(f"Equipe id={equipe_id} inexistente")
    agentes = _participantes(equipe, objetivo)
    if not agentes:
        raise LookupError(f"Nenhum agente da equipe tem o objetivo '{objetivo}'")
    raiz = raiz if raiz is not None else get_project_root()
    auditoria = _auditoria_da_equipe(equipe, raiz)
    if Adaptadores.model_validate(equipe.adaptadores or {}).transporte == "seif-room":
        raise TransporteEmOutroProcesso(
            "A equipe usa o transporte seif-room: cada consumer roda em processo próprio "
            "('langchain-seif room atender'); o chat em processo usa o transporte memoria."
        )

    bloqueios: dict[int, list[dict[str, Any]]] = {}
    for agente in agentes:
        resultado = preflight(agente.id, sessao=sessao)
        if resultado["status"] == "BLOCKED":
            bloqueios[agente.id] = [a for a in resultado["achados"] if a.get("status") == "BLOCKED"]
    if bloqueios:
        auditoria.registrar(
            "chat.preflight_bloqueado", equipe_id=equipe_id, objetivo=objetivo,
            agentes={str(i): sorted({str(a.get("codigo")) for a in achados})
                     for i, achados in bloqueios.items()},
        )
        raise ChatBloqueado(bloqueios)

    snapshot = calcular_snapshot(sessao, equipe, agentes, objetivo, raiz)
    chat = Chat(
        equipe_id=equipe_id, objetivo=objetivo, thread_id=uuid.uuid4().hex,
        snapshot_digest=snapshot["digest"], snapshot=snapshot, estado="ativo",
    )
    chat.agentes = [ChatAgente(agente_id=a.id) for a in agentes]
    sessao.add(chat)
    sessao.flush()
    try:
        # Compila agora para que um agente que não monta falhe aqui, antes de existir chat.
        _abrir(sessao, chat, agentes, raiz, auditoria, model_factory, provedores, resolver, observador)
    except Exception:
        sessao.rollback()
        raise
    sessao.commit()
    auditoria.registrar(
        "chat.criado", chat_id=chat.id, equipe_id=equipe_id, objetivo=objetivo,
        thread_id=chat.thread_id, snapshot_digest=chat.snapshot_digest,
        agentes=[a.nome for a in agentes],
    )
    return chat


def _abrir(
    sessao: Session, chat: Chat, agentes: list[AgenteClasse], raiz: Path | None,
    auditoria: Auditoria, model_factory: Any, provedores: Any, resolver: Any, observador: Any,
    inputs: dict[str, Any] | None = None,
) -> ChatRuntime:
    return construir_chat(
        sessao, chat, agentes, raiz=raiz, auditoria=auditoria, limite_saltos=LIMITE_PADRAO,
        model_factory=model_factory, provedores=provedores, resolver=resolver,
        checkpointer=checkpointer_do_projeto(raiz),
        store=store_do_projeto(raiz) if raiz is not None else None,
        observador=observador, inputs=inputs,
    )


def abrir_chat(
    sessao: Session,
    chat_id: int,
    *,
    raiz: Path | None = None,
    model_factory: Any = None,
    provedores: Any = None,
    resolver: Any = None,
    observador: Any = None,
    inputs: dict[str, Any] | None = None,
    permitir_divergencia: bool = False,
) -> ChatRuntime:
    """Reabre o chat pelo mesmo ``thread_id``; recusa se o estado mudou desde o nascimento."""
    chat = sessao.get(Chat, chat_id)
    if chat is None:
        raise LookupError(f"Chat id={chat_id} inexistente")
    if chat.estado != "ativo":
        raise RuntimeError(f"Chat id={chat_id} está {chat.estado}")
    raiz = raiz if raiz is not None else get_project_root()
    equipe = sessao.get(Equipe, chat.equipe_id)
    agentes = sorted((ca.agente for ca in chat.agentes), key=lambda a: a.id)
    atual = calcular_snapshot(sessao, equipe, agentes, chat.objetivo, raiz)
    if atual["digest"] != chat.snapshot_digest and not permitir_divergencia:
        divergentes = componentes_divergentes(chat.snapshot, atual)
        _auditoria_da_equipe(equipe, raiz).registrar(
            "chat.snapshot_divergente", chat_id=chat.id, componentes=divergentes
        )
        raise SnapshotDivergente(divergentes)
    auditoria = _auditoria_da_equipe(equipe, raiz)
    return _abrir(
        sessao, chat, agentes, raiz, auditoria, model_factory, provedores, resolver, observador, inputs
    )


# ---------------------------------------------------------------------------
# Consumo (S9b): mensagens, retomada e eventos
# ---------------------------------------------------------------------------

_travas: dict[int, threading.Lock] = {}
_trava_global = threading.Lock()
LIMITE_ARGS = 2000


class ChatOcupado(RuntimeError):
    """Outra mensagem do mesmo chat está em execução."""


class AprovacaoPendente(RuntimeError):
    """Há escritas sem decisão do aprovador; ``ids`` são as aprovações a decidir."""

    def __init__(self, ids: list[int]):
        self.ids = ids
        super().__init__("Há aprovações pendentes de decisão: " + ", ".join(str(i) for i in ids))


class DecisaoDeEscritaNegada(PermissionError):
    """O consumidor tentou decidir uma escrita pela retomada; quem decide é o aprovador."""


def auditoria_do_chat(sessao: Session, chat_id: int) -> Auditoria:
    chat = sessao.get(Chat, chat_id)
    if chat is None:
        raise LookupError(f"Chat id={chat_id} inexistente")
    return _auditoria_da_equipe(sessao.get(Equipe, chat.equipe_id), get_project_root())


def _trava(chat_id: int) -> threading.Lock:
    with _trava_global:
        return _travas.setdefault(chat_id, threading.Lock())


def registrar_evento(sessao: Session, chat_id: int, tipo: str, dados: dict[str, Any]) -> ChatEvento:
    evento = ChatEvento(chat_id=chat_id, tipo=tipo, dados=dados)
    sessao.add(evento)
    sessao.flush()
    return evento


def _acoes_do_interrupt(valor: Any) -> list[dict[str, Any]]:
    """Ações de escrita do ``interrupt``, com os argumentos completos."""
    if isinstance(valor, dict) and "action_requests" in valor:
        return [{"tool": a.get("name"), "args": a.get("args"), "call_id": a.get("call_id")}
                for a in valor["action_requests"]]
    if isinstance(valor, dict) and valor.get("tipo") == "aprovar_escrita":
        return [{"tool": valor.get("tool"), "args": valor.get("args"), "call_id": valor.get("call_id"),
                 "passo": valor.get("passo")}]
    return []


def _pendencia(valor: Any, solicitadas: list[Aprovacao] | None = None) -> dict[str, Any]:
    """O que o consumidor precisa para saber o que aguarda, a partir do valor do ``interrupt``.

    A apresentação dos argumentos é só uma prévia; o conteúdo completo está na aprovação.
    """
    acoes = _acoes_do_interrupt(valor)
    if acoes:
        saida = []
        for i, acao in enumerate(acoes):
            previa = aprovacoes.previa_dos_argumentos(acao.get("args"))
            item: dict[str, Any] = {
                "tool": acao.get("tool"), "args": previa[:LIMITE_ARGS], "truncado": len(previa) > LIMITE_ARGS,
            }
            if acao.get("passo") is not None:
                item["passo"] = acao["passo"]
            if solicitadas is not None:
                item.update(aprovacao_id=solicitadas[i].id, call_id=solicitadas[i].call_id)
            saida.append(item)
        return {"tipo": "aprovar_escrita", "acoes": saida}
    if isinstance(valor, dict) and valor.get("tipo") in {"humano", "escalar_bloqueio"}:
        return {"tipo": valor["tipo"], "mensagem": str(valor.get("mensagem") or valor.get("motivo") or "")}
    return {"tipo": "desconhecido"}


def _solicitar_aprovacoes(
    sessao: Session, chat: Chat, runtime: Any, valor: Any, auditoria: Auditoria
) -> list[Aprovacao]:
    """Uma aprovação ``PENDENTE`` por ação, todas; nenhuma fica de fora nem é aprovada sozinha."""
    acoes = _acoes_do_interrupt(valor)
    chamadas = None
    usadas: set[str] = set()
    resultado = []
    for acao in acoes:
        call_id = acao.get("call_id")
        if not call_id:
            # Interrupt anterior à S22: o ``call_id`` vem da chamada do modelo no subgrafo pausado.
            chamadas = runtime.chamadas_pendentes() if chamadas is None else chamadas
            achada = next((c for c in chamadas if c.get("name") == acao["tool"] and c.get("id")
                           and c["id"] not in usadas), None)
            call_id = achada["id"] if achada else "sem-id-" + digest_json(
                {"tool": acao["tool"], "args": str(acao.get("args"))})[7:23]
        usadas.add(call_id)
        resultado.append(aprovacoes.solicitar(
            sessao, chat_id=chat.id, thread_id=chat.thread_id, call_id=str(call_id),
            tool=str(acao["tool"]), args=acao.get("args"), auditoria=auditoria,
        ))
    return resultado


def _rodar(
    sessao: Session, chat_id: int, acao: Any, **abrir: Any
) -> list[ChatEvento]:
    diagnosticos: dict[str, Any] | None = abrir.pop("diagnosticos", None)
    trava = _trava(chat_id)
    if not trava.acquire(blocking=False):
        raise ChatOcupado(f"O chat {chat_id} está processando outra mensagem")
    try:
        try:
            runtime = abrir_chat(sessao, chat_id, **abrir)
            antes = len(runtime.estado().get("conversa") or [])
            resultado = acao(runtime)
        except (LookupError, SnapshotDivergente):
            raise
        except Exception as exc:
            # O consumidor recebe só o tipo do erro; o detalhe não sai do servidor.
            registrar_evento(sessao, chat_id, "erro", {"codigo": type(exc).__name__})
            sessao.commit()
            raise RuntimeError(f"falha ao processar a mensagem: {type(exc).__name__}") from exc
        if diagnosticos is not None:
            diagnosticos.clear()
            diagnosticos.update(resultado.get("contextos") or {})
        eventos = [
            registrar_evento(sessao, chat_id, "mensagem", dict(entrada))
            for entrada in (resultado.get("conversa") or [])[antes:]
        ]
        pendentes = resultado.get("__interrupt__") or []
        if pendentes:
            valor = pendentes[0].value
            if _acoes_do_interrupt(valor):
                solicitadas = _solicitar_aprovacoes(
                    sessao, sessao.get(Chat, chat_id), runtime, valor, auditoria_do_chat(sessao, chat_id)
                )
                dados = _pendencia(valor, solicitadas)
            else:
                dados = _pendencia(valor)
            eventos.append(registrar_evento(sessao, chat_id, "aguardando", dados))
        else:
            eventos.append(registrar_evento(sessao, chat_id, "fim", {}))
        sessao.commit()
        _registrar_execucao(sessao, chat_id, runtime)
        return eventos
    finally:
        trava.release()


def _registrar_execucao(sessao: Session, chat_id: int, runtime: Any) -> None:
    """``execucao.json`` do chat (S14a), atualizado a cada rodada; só referências."""

    from langchain_seif.execucao import RegistroInvalido, gravar_registro, montar_registro

    chat = sessao.get(Chat, chat_id)
    raiz = get_project_root()
    if chat is None or raiz is None:
        return
    estado = runtime.estado()
    mensagens = [m for historico in (estado.get("historicos") or {}).values() for m in historico]
    conversa = [c for c in estado.get("conversa") or [] if c.get("para") == "usuario"]
    politicas = (chat.snapshot or {}).get("componentes", {}).get("policy")
    tools = {(c.nome_tool or c.nome): {"contrato_digest": c.contrato_digest, "pin": None}
             for c in sessao.query(Comando)}
    langfuse = any((a.agente.observabilidade or {}).get("provedor") == "langfuse" for a in chat.agentes)
    try:
        registro = montar_registro(
            execucao_id=chat.thread_id, mensagens=mensagens, tools=tools,
            policy_digest=digest_json(politicas),
            snapshot_digest=chat.snapshot_digest,
            trace_ref=f"langfuse:session:{chat.thread_id}" if langfuse else None,
            resultado=str(conversa[-1].get("texto")) if conversa else None,
        )
        gravar_registro(registro, Path(raiz))
    except (OSError, RegistroInvalido):
        return
    _auditoria_da_equipe(sessao.get(Equipe, chat.equipe_id), Path(raiz)).registrar(
        "execucao.registrada", chat_id=chat_id, execucao_id=registro["execucao_id"], digest=registro["digest"],
        chamadas=len(registro["chamadas"]),
    )


def enviar_mensagem(sessao: Session, chat_id: int, texto: str, **abrir: Any) -> list[ChatEvento]:
    """Mensagem do usuário (``@consumer texto`` endereça); devolve os eventos gerados."""
    if not texto.strip():
        raise ValueError("Mensagem vazia")
    if _ultimo_aguardando(sessao, chat_id):
        raise ChatOcupado("O chat aguarda uma decisão: use a retomada")
    return _rodar(sessao, chat_id, lambda rt: rt.enviar(texto), **abrir)


def retomar_chat(
    sessao: Session, chat_id: int, *, decisao: str | None = None, mensagem: str | None = None,
    resposta: str | None = None, **abrir: Any,
) -> list[ChatEvento]:
    """Continua o chat parado.

    Para escrita, a retomada **só despacha** as aprovações já decididas pelo aprovador
    (``POST /aprovacoes/{id}/decidir``): ``decisao`` aqui é recusada. Com aprovação ainda
    pendente levanta ``AprovacaoPendente``. Para passo humano, ``resposta`` segue valendo.
    """
    pendencia = _ultimo_aguardando(sessao, chat_id)
    if pendencia is None:
        raise ValueError("Nada aguardando decisão neste chat")
    if pendencia.dados.get("tipo") == "aprovar_escrita":
        if decisao is not None or mensagem is not None:
            _registrar_autoaprovacao(sessao, chat_id, pendencia)
            raise DecisaoDeEscritaNegada(
                "A retomada não decide escritas; use POST /aprovacoes/{id}/decidir com o token de aprovador"
            )
        valor: Any = _decisoes_do_despacho(sessao, chat_id, pendencia, **abrir)
    else:
        if resposta is None:
            raise ValueError("Informe a resposta ao passo humano")
        valor = resposta[:4000]
    return _rodar(sessao, chat_id, lambda rt: rt.retomar(valor), **abrir)


def _registrar_autoaprovacao(sessao: Session, chat_id: int, pendencia: ChatEvento) -> None:
    auditoria = auditoria_do_chat(sessao, chat_id)
    for acao in pendencia.dados.get("acoes") or []:
        if acao.get("aprovacao_id") is not None:
            aprovacao = sessao.get(Aprovacao, acao["aprovacao_id"])
            if aprovacao is not None:
                aprovacoes.auditar(auditoria, "aprovacao.autoaprovacao_recusada", aprovacao,
                                   papel="consumidor")


def _decisoes_do_despacho(
    sessao: Session, chat_id: int, pendencia: ChatEvento, **abrir: Any
) -> dict[str, Any]:
    """Traduz as aprovações decididas em ``decisions`` do agente; pendente ou legado dá 409.

    ``approve`` aqui só deixa a chamada chegar ao despacho: quem autoriza de fato é a
    conferência (digest, validade e consumo único) feita imediatamente antes da tool.
    """
    ids = [a.get("aprovacao_id") for a in pendencia.dados.get("acoes") or []]
    if not ids or any(i is None for i in ids):
        raise AprovacaoPendente(_regenerar(sessao, chat_id, **abrir))
    lista = [aprovacoes.obter(sessao, i) for i in ids]
    pendentes = [a.id for a in lista if a.estado == aprovacoes.PENDENTE]
    if pendentes:
        raise AprovacaoPendente(pendentes)
    decisoes: list[dict[str, Any]] = []
    for a in lista:
        if a.estado == aprovacoes.RECUSADA:
            decisoes.append({"type": "reject", "message": (a.motivo or "Recusada pelo aprovador.")[:500]})
        else:
            decisoes.append({"type": "approve"})
    return {"decisions": decisoes}


def _regenerar(sessao: Session, chat_id: int, **abrir: Any) -> list[int]:
    """Chat pausado antes da S22 (sem aprovação registrada): cria as pendentes do interrupt atual."""
    trava = _trava(chat_id)
    if not trava.acquire(blocking=False):
        raise ChatOcupado(f"O chat {chat_id} está processando outra mensagem")
    try:
        runtime = abrir_chat(sessao, chat_id, **abrir)
        valores = [v for v in runtime.interrupcoes() if _acoes_do_interrupt(v)]
        if not valores:
            raise ValueError("Nada aguardando decisão neste chat")
        chat = sessao.get(Chat, chat_id)
        solicitadas = _solicitar_aprovacoes(sessao, chat, runtime, valores[0], auditoria_do_chat(sessao, chat_id))
        registrar_evento(sessao, chat_id, "aguardando", _pendencia(valores[0], solicitadas))
        sessao.commit()
        return [a.id for a in solicitadas]
    finally:
        trava.release()


def _ultimo_aguardando(sessao: Session, chat_id: int) -> ChatEvento | None:
    from sqlalchemy import select

    ultimo = sessao.scalar(
        select(ChatEvento).where(ChatEvento.chat_id == chat_id, ChatEvento.tipo.in_(("aguardando", "fim")))
        .order_by(ChatEvento.id.desc()).limit(1)
    )
    return ultimo if ultimo is not None and ultimo.tipo == "aguardando" else None


def eventos_desde(sessao: Session, chat_id: int, desde: int = 0) -> list[ChatEvento]:
    from sqlalchemy import select

    if sessao.get(Chat, chat_id) is None:
        raise LookupError(f"Chat id={chat_id} inexistente")
    return list(sessao.scalars(
        select(ChatEvento).where(ChatEvento.chat_id == chat_id, ChatEvento.id > desde).order_by(ChatEvento.id)
    ))
