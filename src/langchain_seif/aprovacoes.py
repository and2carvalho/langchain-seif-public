"""Aprovações de escrita (S22): quem decide, o que foi decidido e o consumo único.

Módulo sem FastAPI. Cada ação de escrita pedida pelo agente vira uma ``Aprovacao``
``PENDENTE``; um aprovador (credencial própria, distinta de consumidor e operador) a
``APROVADA`` ou ``RECUSADA``; no despacho, imediatamente antes de executar a tool, o
framework recalcula o digest dos argumentos reais e **consome** a aprovação numa única
instrução ``UPDATE`` condicional. Uma aprovação só vale uma vez.

O ``payload`` guardado é o que o aprovador lê (argumentos completos, com segredos
mascarados). O ``payload_digest`` cobre os argumentos reais: ``{chat_id, call_id, tool, args}``
em JCS (RFC 8785). Nem o payload nem o token vão à auditoria.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from langchain_seif.auditoria import Auditoria
from langchain_seif.canonico import digest_json
from langchain_seif.contexto import _SEGREDOS
from langchain_seif.models import Aprovacao, ChamadaTool

PENDENTE = "PENDENTE"
APROVADA = "APROVADA"
RECUSADA = "RECUSADA"
CONSUMIDA = "CONSUMIDA"
EXPIRADA = "EXPIRADA"
ESTADOS = (PENDENTE, APROVADA, RECUSADA, CONSUMIDA, EXPIRADA)

DECISOES = {"aprovar": APROVADA, "recusar": RECUSADA}
LIMITE_PAYLOAD_BYTES = 64 * 1024
LIMITE_MOTIVO = 500
MOTIVO_TRUNCADO = "Payload acima de 64 KB: a ação não pode ser aprovada."

# Códigos de recusa no despacho.
DESATUALIZADA = "APROVACAO_DESATUALIZADA"
EXPIRADA_NO_DESPACHO = "APROVACAO_EXPIRADA"
AUSENTE = "APROVACAO_AUSENTE"

Relogio = Callable[[], datetime]

_CHAVE_CREDENCIAL = re.compile(
    r"(?i)token|secret|segredo|senha|password|passwd|api[_-]?key|credencia|authori[sz]|cookie"
)


def agora_utc() -> datetime:
    return datetime.now(UTC)


def _utc(valor: datetime) -> datetime:
    """O SQLite devolve datas sem fuso; todas foram gravadas em UTC."""
    return valor if valor.tzinfo is not None else valor.replace(tzinfo=UTC)


class ErroAprovacao(Exception):
    """Base dos erros deste módulo; ``codigo`` é estável e vai à API."""

    codigo = "APROVACAO_INVALIDA"


class AprovacaoInexistente(ErroAprovacao, LookupError):
    codigo = "APROVACAO_INEXISTENTE"


class AprovacaoJaDecidida(ErroAprovacao):
    codigo = "APROVACAO_JA_DECIDIDA"


class AprovacaoVencida(ErroAprovacao):
    codigo = EXPIRADA_NO_DESPACHO


class AprovacaoTruncada(ErroAprovacao):
    codigo = "APROVACAO_TRUNCADA"


class DigestDivergente(ErroAprovacao):
    codigo = DESATUALIZADA


class DecisaoInvalida(ErroAprovacao, ValueError):
    codigo = "DECISAO_INVALIDA"


class ConferenciaRecusada(ErroAprovacao):
    """O despacho foi recusado: a tool não executa."""

    def __init__(self, codigo: str):
        self.codigo = codigo
        super().__init__(codigo)


# ---------------------------------------------------------------------------
# Payload e digest
# ---------------------------------------------------------------------------


def _normalizar(valor: Any) -> Any:
    """JSON que a JCS aceita: floats viram texto (``repr``) e objetos estranhos viram texto."""
    if valor is None or isinstance(valor, (bool, int, str)):
        return valor
    if isinstance(valor, float):
        return repr(valor)
    if isinstance(valor, dict):
        return {str(k): _normalizar(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple, set, frozenset)):
        return [_normalizar(v) for v in valor]
    return str(valor)


def digest_da_acao(chat_id: int, call_id: str, tool: str, args: Any) -> str:
    """``sha256:`` do JCS de ``{chat_id, call_id, tool, args}`` com os argumentos reais."""
    return digest_json(
        {"chat_id": int(chat_id), "call_id": str(call_id), "tool": str(tool), "args": _normalizar(args)}
    )


def mascarar_payload(valor: Any, *, chave: str = "") -> Any:
    """Cópia legível dos argumentos sem credenciais: por nome de campo e por forma do valor."""
    if chave and _CHAVE_CREDENCIAL.search(chave):
        return "[removido]"
    if isinstance(valor, dict):
        return {str(k): mascarar_payload(v, chave=str(k)) for k, v in valor.items()}
    if isinstance(valor, (list, tuple, set, frozenset)):
        return [mascarar_payload(v) for v in valor]
    if isinstance(valor, str):
        return _SEGREDOS.sub("[removido]", valor)
    return valor


def previa_dos_argumentos(args: Any) -> str:
    """Texto dos argumentos para mostrar em eventos: mascarado, nunca com credencial."""
    return str(mascarar_payload(_normalizar(args)))


def _payload(args: Any) -> tuple[dict[str, Any] | None, bool]:
    """``(payload, truncado)``; acima do limite não guarda o conteúdo."""
    mascarado = mascarar_payload(_normalizar(args))
    tamanho = len(json.dumps(mascarado, ensure_ascii=False).encode("utf-8"))
    if tamanho > LIMITE_PAYLOAD_BYTES:
        return {"truncado": True, "tamanho_bytes": tamanho}, True
    return {"args": mascarado}, False


# ---------------------------------------------------------------------------
# Auditoria (só ids, estado, digest e aprovador)
# ---------------------------------------------------------------------------


def auditar(auditoria: Auditoria | None, evento: str, a: Aprovacao, **extra: Any) -> None:
    if auditoria is None:
        return
    auditoria.registrar(
        evento, aprovacao_id=a.id, chat_id=a.chat_id, call_id=a.call_id, tool=a.tool,
        estado=a.estado, payload_digest=a.payload_digest, aprovador_id=a.aprovador_id, **extra,
    )


# ---------------------------------------------------------------------------
# Operações
# ---------------------------------------------------------------------------


def _ttl(ttl_horas: float | None) -> timedelta:
    if ttl_horas is None:
        from langchain_seif.config import get_settings

        ttl_horas = get_settings().APROVACAO_TTL_HORAS
    return timedelta(hours=ttl_horas)


def _expirar(sessao: Session, agora: datetime) -> None:
    sessao.execute(
        update(Aprovacao)
        .where(Aprovacao.estado.in_((PENDENTE, APROVADA)), Aprovacao.expira_em <= agora)
        .values(estado=EXPIRADA).execution_options(synchronize_session=False)
    )
    sessao.commit()


def _vigente(sessao: Session, chat_id: int, call_id: str) -> Aprovacao | None:
    return sessao.scalar(
        select(Aprovacao).where(Aprovacao.chat_id == chat_id, Aprovacao.call_id == call_id)
        .order_by(Aprovacao.id.desc()).limit(1)
    )


def solicitar(
    sessao: Session,
    *,
    chat_id: int,
    thread_id: str,
    call_id: str,
    tool: str,
    args: Any,
    relogio: Relogio = agora_utc,
    ttl_horas: float | None = None,
    auditoria: Auditoria | None = None,
) -> Aprovacao:
    """Cria a aprovação ``PENDENTE`` da ação; repetir o pedido devolve a que está vigente.

    Argumentos acima de 64 KB nascem ``RECUSADA`` (``truncado=True``): ninguém aprova o que
    não consegue ler por inteiro.
    """
    agora = relogio()
    _expirar(sessao, agora)
    existente = _vigente(sessao, chat_id, call_id)
    if existente is not None and existente.estado in {PENDENTE, APROVADA}:
        return existente
    payload, truncado = _payload(args)
    aprovacao = Aprovacao(
        chat_id=chat_id, thread_id=thread_id, call_id=call_id, tool=tool, payload=payload,
        truncado=truncado, payload_digest=digest_da_acao(chat_id, call_id, tool, args),
        estado=RECUSADA if truncado else PENDENTE, criada_em=agora, expira_em=agora + _ttl(ttl_horas),
        decidida_em=agora if truncado else None, motivo=MOTIVO_TRUNCADO if truncado else None,
    )
    sessao.add(aprovacao)
    sessao.commit()
    auditar(auditoria, "aprovacao.solicitada", aprovacao)
    if truncado:
        auditar(auditoria, "aprovacao.recusada", aprovacao, codigo=AprovacaoTruncada.codigo)
    return aprovacao


def obter(sessao: Session, aprovacao_id: int, *, relogio: Relogio = agora_utc) -> Aprovacao:
    _expirar(sessao, relogio())
    aprovacao = sessao.get(Aprovacao, aprovacao_id)
    if aprovacao is None:
        raise AprovacaoInexistente(f"Aprovação id={aprovacao_id} inexistente")
    sessao.refresh(aprovacao)
    return aprovacao


def listar(
    sessao: Session, *, chat_id: int | None = None, estado: str | None = None,
    relogio: Relogio = agora_utc,
) -> list[Aprovacao]:
    if estado is not None and estado not in ESTADOS:
        raise DecisaoInvalida(f"estado deve ser um de: {', '.join(ESTADOS)}")
    _expirar(sessao, relogio())
    consulta = select(Aprovacao).order_by(Aprovacao.id)
    if chat_id is not None:
        consulta = consulta.where(Aprovacao.chat_id == chat_id)
    if estado is not None:
        consulta = consulta.where(Aprovacao.estado == estado)
    sessao.expire_all()
    return list(sessao.scalars(consulta))


def decidir(
    sessao: Session,
    aprovacao_id: int,
    *,
    aprovador: str,
    decisao: str,
    motivo: str | None = None,
    payload_digest: str | None = None,
    relogio: Relogio = agora_utc,
    auditoria: Auditoria | None = None,
) -> Aprovacao:
    """Registra a decisão do aprovador; só uma vez e só enquanto ``PENDENTE`` e dentro da validade.

    ``payload_digest`` é opcional: com ele o aprovador declara o que viu, e a decisão é
    recusada (``APROVACAO_DESATUALIZADA``) se o digest guardado for outro.
    """
    if decisao not in DECISOES:
        raise DecisaoInvalida("decisao deve ser 'aprovar' ou 'recusar'")
    if not aprovador:
        raise DecisaoInvalida("aprovador ausente")
    if motivo is not None and len(motivo) > LIMITE_MOTIVO:
        raise DecisaoInvalida(f"motivo excede {LIMITE_MOTIVO} caracteres")
    agora = relogio()
    atual = obter(sessao, aprovacao_id, relogio=relogio)
    if payload_digest is not None and payload_digest != atual.payload_digest:
        raise DigestDivergente("O digest informado não é o da aprovação")
    if decisao == "aprovar" and atual.truncado:
        raise AprovacaoTruncada(MOTIVO_TRUNCADO)
    novo = DECISOES[decisao]
    resultado = sessao.execute(
        update(Aprovacao)
        .where(Aprovacao.id == aprovacao_id, Aprovacao.estado == PENDENTE, Aprovacao.expira_em > agora)
        .values(estado=novo, decidida_em=agora, aprovador_id=aprovador, motivo=motivo)
        .execution_options(synchronize_session=False)
    )
    if resultado.rowcount != 1:
        sessao.rollback()
        depois = obter(sessao, aprovacao_id, relogio=relogio)
        if depois.estado == EXPIRADA:
            raise AprovacaoVencida("A aprovação expirou")
        raise AprovacaoJaDecidida(f"A aprovação já está {depois.estado}")
    sessao.commit()
    aprovacao = obter(sessao, aprovacao_id, relogio=relogio)
    auditar(auditoria, "aprovacao.decidida", aprovacao)
    return aprovacao


def consumir(
    sessao: Session,
    *,
    chat_id: int,
    call_id: str,
    tool: str,
    args: Any,
    relogio: Relogio = agora_utc,
    auditoria: Auditoria | None = None,
) -> Aprovacao:
    """Confere e consome a aprovação da ação, de forma atômica.

    Um único ``UPDATE ... WHERE estado='APROVADA' AND expira_em > agora AND payload_digest = ?``
    decide: ``rowcount == 1`` é o único caminho que autoriza a execução. Senão levanta
    ``ConferenciaRecusada`` com ``APROVACAO_DESATUALIZADA``, ``APROVACAO_EXPIRADA`` ou
    ``APROVACAO_AUSENTE`` (inexistente, já consumida, recusada ou ainda pendente).
    """
    agora = relogio()
    try:
        digest = digest_da_acao(chat_id, call_id, tool, args)
    except (TypeError, ValueError) as exc:
        raise ConferenciaRecusada(DESATUALIZADA) from exc
    alvo = (
        select(Aprovacao.id)
        .where(Aprovacao.chat_id == chat_id, Aprovacao.call_id == call_id, Aprovacao.estado == APROVADA,
               Aprovacao.expira_em > agora, Aprovacao.payload_digest == digest)
        .order_by(Aprovacao.id.desc()).limit(1).scalar_subquery()
    )
    resultado = sessao.execute(
        update(Aprovacao).where(Aprovacao.id == alvo, Aprovacao.estado == APROVADA)
        .values(estado=CONSUMIDA, consumida_em=agora).execution_options(synchronize_session=False)
    )
    if resultado.rowcount == 1:
        sessao.commit()
        sessao.expire_all()
        aprovacao = _vigente(sessao, chat_id, call_id)
        assert aprovacao is not None
        auditar(auditoria, "aprovacao.consumida", aprovacao)
        return aprovacao
    sessao.rollback()
    sessao.expire_all()
    codigo = _diagnosticar(sessao, chat_id, call_id, digest, agora)
    atual = _vigente(sessao, chat_id, call_id)
    if atual is not None:
        auditar(auditoria, "aprovacao.recusada", atual, codigo=codigo)
    elif auditoria is not None:
        auditoria.registrar("aprovacao.recusada", chat_id=chat_id, call_id=call_id, tool=tool,
                            payload_digest=digest, codigo=codigo)
    raise ConferenciaRecusada(codigo)


def _diagnosticar(sessao: Session, chat_id: int, call_id: str, digest: str, agora: datetime) -> str:
    atual = _vigente(sessao, chat_id, call_id)
    if atual is None:
        return AUSENTE
    vencida = _utc(atual.expira_em) <= agora
    if atual.estado == EXPIRADA or (atual.estado in {PENDENTE, APROVADA} and vencida):
        return EXPIRADA_NO_DESPACHO
    if atual.estado == APROVADA and atual.payload_digest != digest:
        return DESATUALIZADA
    return AUSENTE


# ---------------------------------------------------------------------------
# Conferência usada pelo grafo no despacho
# ---------------------------------------------------------------------------


def registrar_falha_de_despacho(
    sessao: Session, comando_id: int | None, call_id: str, args: Any, codigo: str
) -> None:
    """Deixa a chamada registrada como ``falhou`` com o código; nunca sobrescreve uma execução."""
    if comando_id is None:
        return
    existente = sessao.scalar(
        select(ChamadaTool).where(ChamadaTool.comando_id == comando_id, ChamadaTool.call_id == call_id)
    )
    if existente is None:
        sessao.add(ChamadaTool(
            comando_id=comando_id, call_id=call_id, estado="falhou", codigo=codigo,
            digest_args=digest_json(_normalizar(args)),
        ))
    elif existente.estado == "pendente":
        existente.estado, existente.codigo = "falhou", codigo
    else:
        return
    sessao.commit()


@dataclass
class Conferencia:
    """Ponto de verificação do despacho de um chat: sessões próprias, sem tocar na do pedido."""

    chat_id: int
    thread_id: str
    fabrica: sessionmaker[Session]
    auditoria: Auditoria | None = None
    comandos: dict[str, int] = field(default_factory=dict)
    relogio: Relogio = agora_utc

    def conferir(self, tool: str, call_id: str, args: Any) -> str | None:
        """``None`` quando a execução está autorizada (aprovação consumida); senão o código."""
        with self.fabrica() as sessao:
            try:
                consumir(sessao, chat_id=self.chat_id, call_id=call_id, tool=tool, args=args,
                         relogio=self.relogio, auditoria=self.auditoria)
                return None
            except ConferenciaRecusada as exc:
                codigo = exc.codigo
        with self.fabrica() as sessao:
            registrar_falha_de_despacho(sessao, self.comandos.get(tool), call_id, args, codigo)
        return codigo
