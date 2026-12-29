"""Segurança da API: dependências de autenticação/autorização."""

import secrets
import threading
import uuid
from pathlib import Path

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from langchain_seif.aprovadores import (
    CABECALHO_X,
    Aprovador,
    exigir_tokens_distintos,
    identificar,
    ler_aprovadores,
)
from langchain_seif.config import get_settings
from langchain_seif.database import get_db, sessao_somente_leitura
from langchain_seif.projects import get_project_root
from langchain_seif.services.catalogo import NaoAutorizado
from langchain_seif.token_operador import token_operador_do_projeto

CABECALHO_COORDENADOR = "X-Coordinator-Token"


def _iguais(a: str, b: str) -> bool:
    return secrets.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _token_operador_api() -> str | None:
    try:
        return token_operador_do_projeto()
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail={"erro": {"codigo": "configuracao_invalida", "mensagem": str(exc)}},
        ) from exc


def verificar_token_operador(
    x_operator_token: str | None = Header(default=None, alias="X-Operator-Token")
) -> None:
    """Verifica se o token de operador está presente e é válido.

    O token pode ser configurado em `.langchain-seif/operator-token` ou via OPERATOR_TOKEN.
    Endpoints de liberação/classificação exigem este header.
    """
    settings = get_settings()
    token_esperado = _token_operador_api()
    if not token_esperado:
        raise HTTPException(
            status_code=503,
            detail={"erro": {"codigo": "configuracao_ausente", "mensagem": "OPERATOR_TOKEN não configurado no servidor"}},
        )
    consumidor = getattr(settings, "CONSUMER_TOKEN", None)
    if consumidor and _iguais(consumidor, token_esperado):
        raise HTTPException(
            status_code=503,
            detail={"erro": {"codigo": "configuracao_invalida",
                             "mensagem": "CONSUMER_TOKEN e OPERATOR_TOKEN precisam ser diferentes"}},
        )
    if not x_operator_token or not _iguais(x_operator_token, token_esperado):
        raise NaoAutorizado("Token de operador inválido ou ausente")


def verificar_token_consumidor(
    x_consumer_token: str | None = Header(default=None, alias="X-Consumer-Token"),
    request: Request = None,
    x_coordinator_token: str | None = Header(default=None, alias=CABECALHO_COORDENADOR),
) -> None:
    """Papel consumidor, ou a sessão coordenadora na rota de delegação.

    A exceção é restrita às rotas ``/api/principais``: o token coordenador nunca
    autentica chats, tools ou qualquer leitura do catálogo.
    """
    if x_coordinator_token and request is not None and request.url.path.startswith("/api/principais/"):
        verificar_token_coordenador(x_coordinator_token)
        return
    settings = get_settings()
    esperado = getattr(settings, "CONSUMER_TOKEN", None)
    if not esperado:
        raise HTTPException(
            status_code=503,
            detail={"erro": {"codigo": "configuracao_ausente", "mensagem": "CONSUMER_TOKEN não configurado no servidor"}},
        )
    operador = _token_operador_api()
    if operador and _iguais(esperado, operador):
        raise HTTPException(
            status_code=503,
            detail={"erro": {"codigo": "configuracao_invalida",
                             "mensagem": "CONSUMER_TOKEN e OPERATOR_TOKEN precisam ser diferentes"}},
        )
    if not x_consumer_token or not _iguais(x_consumer_token, esperado):
        raise NaoAutorizado("Token de consumidor inválido ou ausente")


CABECALHO_OBSERVADOR = "X-Observer-Token"


def _erro_papel_invalido() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={"erro": {"codigo": "PAPEL_INVALIDO",
                         "mensagem": "Este token vale para outro papel; a rota exige o token de operador"}},
    )


def _tokens_de_outros_papeis() -> list[str]:
    """Tokens configurados que **não** são o do operador: consumidor e observador."""
    configuracao = get_settings()
    return [t for t in (configuracao.CONSUMER_TOKEN, configuracao.OBSERVER_TOKEN) if t]


def _apresentou_token_de_outro_papel(request: Request) -> bool:
    """``True`` se algum cabeçalho de credencial traz o token válido de consumidor, observador ou aprovador.

    Só lê: os aprovadores vêm do banco aberto em modo leitura (sem banco, não há aprovador).
    """
    apresentados = [valor for nome in ("X-Consumer-Token", "X-Operator-Token", CABECALHO_OBSERVADOR, CABECALHO_X)
                    if (valor := request.headers.get(nome))]
    if not apresentados:
        return False
    outros = _tokens_de_outros_papeis()
    if any(_iguais(valor, token) for valor in apresentados for token in outros):
        return True
    raiz = get_project_root()
    if raiz is None:
        return False
    try:
        with sessao_somente_leitura(raiz) as sessao:
            aprovadores = ler_aprovadores(Path(raiz), sessao) if sessao is not None else []
    except (ValueError, SQLAlchemyError):
        aprovadores = []  # arquivo pendente de aceite, inválido ou banco ilegível: ninguém é aprovador
    return any(identificar(valor, aprovadores) is not None for valor in apresentados)


def verificar_operador_de_escrita(
    request: Request,
    x_operator_token: str | None = Header(default=None, alias="X-Operator-Token"),
) -> None:
    """Escrita do catálogo: só o token de operador, em qualquer bind (F1).

    Sem token ou com token errado é 401. Token válido de **outro papel** (consumidor, observador
    ou aprovador) é 403 ``PAPEL_INVALIDO``, no mesmo padrão da decisão de aprovações.
    """
    try:
        verificar_token_operador(x_operator_token)
    except NaoAutorizado:
        if _apresentou_token_de_outro_papel(request):
            raise _erro_papel_invalido() from None
        raise


# --- Papel observador (F1) -------------------------------------------------------------


def _token_observador() -> str | None:
    return get_settings().OBSERVER_TOKEN or None


def _conferir_observador_distinto(observador: str) -> None:
    for papel, outro in (("OPERATOR_TOKEN", _token_operador_api()), ("CONSUMER_TOKEN", get_settings().CONSUMER_TOKEN)):
        if outro and _iguais(observador, outro):
            raise _erro_503("configuracao_invalida", f"OBSERVER_TOKEN e {papel} precisam ser diferentes")


def verificar_leitura_de_projeto(
    request: Request,
    x_operator_token: str | None = Header(default=None, alias="X-Operator-Token"),
    x_observer_token: str | None = Header(default=None, alias=CABECALHO_OBSERVADOR),
) -> None:
    """Leitura do descritor, do grafo e das execuções: operador **ou** observador, nunca aberto.

    O observador só lê. Token de consumidor ou de aprovador recebe 403 ``PAPEL_INVALIDO``;
    sem token válido é 401.
    """
    esperado = _token_observador()
    if x_observer_token and esperado:
        _conferir_observador_distinto(esperado)
        if _iguais(x_observer_token, esperado):
            return
    if x_operator_token:
        try:
            verificar_token_operador(x_operator_token)
            return
        except NaoAutorizado:
            pass
    elif esperado is None and _token_operador_api() is None:
        raise _erro_503("configuracao_ausente", "Nenhum token de operador ou de observador configurado")
    if _apresentou_token_de_outro_papel(request):
        raise HTTPException(
            status_code=403,
            detail={"erro": {"codigo": "PAPEL_INVALIDO",
                             "mensagem": "Esta leitura exige o token de operador ou de observador"}},
        )
    raise NaoAutorizado("Token de operador ou de observador inválido ou ausente")


# Tokens de coordenador são credenciais efêmeras: não são gravados em banco, arquivo ou log.
_COORDENADORES: dict[str, tuple[str, str]] = {}
_COORDENADORES_LOCK = threading.Lock()


def emitir_token_coordenador(principal_id: str) -> tuple[str, str]:
    sessao_id = uuid.uuid4().hex
    token = secrets.token_urlsafe(32)
    with _COORDENADORES_LOCK:
        _COORDENADORES[token] = (sessao_id, principal_id)
    return sessao_id, token


def revogar_tokens_coordenador(principal_id: str) -> None:
    with _COORDENADORES_LOCK:
        for token, (_, id_atual) in list(_COORDENADORES.items()):
            if id_atual == principal_id:
                del _COORDENADORES[token]


def verificar_token_coordenador(
    x_coordinator_token: str | None = Header(default=None, alias=CABECALHO_COORDENADOR),
) -> tuple[str, str]:
    if not x_coordinator_token:
        raise NaoAutorizado("Token de coordenador inválido ou ausente")
    with _COORDENADORES_LOCK:
        sessao = _COORDENADORES.get(x_coordinator_token)
    if sessao is None:
        raise NaoAutorizado("Token de coordenador inválido ou expirado")
    return sessao


# Dependência para sessões efêmeras de principais.
CoordenadorToken = Depends(verificar_token_coordenador)


# Papel aprovador (S22)


def _erro_503(codigo: str, mensagem: str) -> HTTPException:
    return HTTPException(status_code=503, detail={"erro": {"codigo": codigo, "mensagem": mensagem}})


def aprovadores_do_projeto(sessao: Session) -> list[Aprovador]:
    """Aprovadores aceitos do projeto aberto; arquivo pendente de aceite ou inválido é 503."""
    raiz = get_project_root()
    if raiz is None:
        raise _erro_503("configuracao_ausente", "Nenhum projeto aberto.")
    try:
        return ler_aprovadores(Path(raiz), sessao)
    except ValueError as exc:
        raise _erro_503("configuracao_invalida", str(exc)) from exc


def _exigir_aprovadores_distintos(aprovadores: list[Aprovador]) -> None:
    try:
        exigir_tokens_distintos(
            aprovadores, consumidor=getattr(get_settings(), "CONSUMER_TOKEN", None),
            operador=_token_operador_api(), observador=get_settings().OBSERVER_TOKEN,
        )
    except ValueError as exc:
        raise _erro_503("configuracao_invalida", str(exc)) from exc


def identificar_aprovador(token: str | None, sessao: Session) -> str | None:
    """Id do aprovador do token, ou ``None``. Config inválida (tokens iguais) é 503."""
    aprovadores = aprovadores_do_projeto(sessao)
    _exigir_aprovadores_distintos(aprovadores)
    return identificar(token, aprovadores)


def papel_indevido_aprovador(request: Request, *, com_cabecalho_do_aprovador: bool = True) -> str | None:
    """``consumidor``, ``operador`` ou ``observador`` quando algum token apresentado é o de outro papel."""
    cabecalhos = ("X-Consumer-Token", "X-Operator-Token", CABECALHO_OBSERVADOR)
    apresentados = [
        valor for nome in ((CABECALHO_X, *cabecalhos) if com_cabecalho_do_aprovador else cabecalhos)
        if (valor := request.headers.get(nome))
    ]
    consumidor = get_settings().CONSUMER_TOKEN
    if consumidor and any(_iguais(valor, consumidor) for valor in apresentados):
        return "consumidor"
    try:
        operador = _token_operador_api()
    except HTTPException:
        operador = None
    if operador and any(_iguais(valor, operador) for valor in apresentados):
        return "operador"
    observador = get_settings().OBSERVER_TOKEN
    if observador and any(_iguais(valor, observador) for valor in apresentados):
        return "observador"
    return None


def verificar_token_aprovador(
    x_approver_token: str | None = Header(default=None, alias=CABECALHO_X),
    sessao: Session = Depends(get_db),
    request: Request = None,
) -> str:
    """Papel aprovador: decide escritas pendentes. Devolve o id do aprovador."""
    erro_de_configuracao: HTTPException | None = None
    aprovadores: list[Aprovador] = []
    try:
        aprovadores = aprovadores_do_projeto(sessao)
        if not aprovadores:
            erro_de_configuracao = _erro_503("configuracao_ausente", "Nenhum aprovador configurado no projeto")
        else:
            _exigir_aprovadores_distintos(aprovadores)
    except HTTPException as exc:
        erro_de_configuracao = exc
    if erro_de_configuracao is None:
        aprovador_id = identificar(x_approver_token, aprovadores)
        if aprovador_id is not None:
            return aprovador_id
    if request is not None:
        papel = papel_indevido_aprovador(
            request, com_cabecalho_do_aprovador=erro_de_configuracao is None,
        )
        if papel is not None:
            raise HTTPException(status_code=403, detail={"erro": {
                "codigo": "PAPEL_INVALIDO",
                "mensagem": f"O papel {papel} não decide aprovações; use o token de aprovador.",
            }})
    if erro_de_configuracao is not None:
        raise erro_de_configuracao
    raise NaoAutorizado("Token de aprovador inválido ou ausente")


def verificar_consumidor_ou_aprovador(
    x_consumer_token: str | None = Header(default=None, alias="X-Consumer-Token"),
    x_approver_token: str | None = Header(default=None, alias=CABECALHO_X),
    x_observer_token: str | None = Header(default=None, alias=CABECALHO_OBSERVADOR),
    sessao: Session = Depends(get_db),
) -> None:
    """Leitura de aprovações: vale o token de consumidor, de aprovador ou de observador.

    O observador só lê: ``decidir`` continua só do aprovador (403 ``PAPEL_INVALIDO`` com o
    token de observador).
    """
    if x_consumer_token:
        verificar_token_consumidor(x_consumer_token)
        return
    if x_approver_token:
        verificar_token_aprovador(x_approver_token, sessao)
        return
    esperado = _token_observador()
    if x_observer_token and esperado:
        _conferir_observador_distinto(esperado)
        if _iguais(x_observer_token, esperado):
            try:
                aprovadores = aprovadores_do_projeto(sessao)
            except HTTPException:
                aprovadores = []  # sem aprovadores válidos não há conflito a conferir; o observador só lê
            _exigir_aprovadores_distintos(aprovadores)
            return
    raise NaoAutorizado("Token de consumidor, de aprovador ou de observador inválido ou ausente")


def validar_aprovadores_na_partida() -> None:
    """Na partida: tokens de aprovador, observador, consumidor e operador precisam ser distintos."""
    from langchain_seif.database import criar_sessao_local

    observador = get_settings().OBSERVER_TOKEN
    if observador:
        for papel, outro in (("OPERATOR_TOKEN", token_operador_do_projeto()),
                             ("CONSUMER_TOKEN", get_settings().CONSUMER_TOKEN)):
            if outro and _iguais(observador, outro):
                raise ValueError(f"OBSERVER_TOKEN e {papel} precisam ser diferentes")
    raiz = get_project_root()
    if raiz is None:
        return
    with criar_sessao_local()() as sessao:
        try:
            aprovadores = ler_aprovadores(Path(raiz), sessao)
        except ValueError:
            return  # pendente de aceite ou inválido: o papel fica indisponível (503) na checagem
    exigir_tokens_distintos(
        aprovadores, consumidor=get_settings().CONSUMER_TOKEN, operador=token_operador_do_projeto(),
        observador=get_settings().OBSERVER_TOKEN,
    )


ROTAS_DE_CONSUMO = ("/api/chats", "/api/aprovacoes", "/api/chat")
# Leituras com o próprio controle (operador ou observador): a proteção do servidor exposto não as barra antes.
ROTAS_DE_LEITURA_DO_PROJETO = (
    "/api/projeto/descritor", "/api/projeto/grafo", "/api/projeto/views/pacote", "/api/execucoes",
    "/api/principais", "/api/boot/plan", "/api/chat/status",
)


def protecao_servidor_exposto(
    request: Request,
    x_operator_token: str | None = Header(default=None, alias="X-Operator-Token"),
) -> None:
    """Com o servidor exposto, rota que não é de consumo só com o token de operador.

    As **escritas** do catálogo exigem o token de operador em qualquer bind (F1), por
    ``verificar_operador_de_escrita``. No loopback (padrão) só as **leituras** de catálogo
    continuam abertas; as rotas de consumo e as leituras do projeto têm o próprio token
    (consumidor, aprovador, operador ou observador) em qualquer modo.
    """
    if not get_settings().SERVIDOR_EXPOSTO:
        return
    rotas = ROTAS_DE_CONSUMO + ROTAS_DE_LEITURA_DO_PROJETO
    if any(request.url.path == rota or request.url.path.startswith(rota + "/") for rota in rotas):
        return
    verificar_token_operador(x_operator_token)


def exigir_tokens_para_expor(host: str) -> None:
    """``servir`` fora do loopback só com os dois tokens configurados e diferentes."""
    if host in {"127.0.0.1", "localhost", "::1"}:
        return
    settings = get_settings()
    token_operador = token_operador_do_projeto()
    if not token_operador or not settings.CONSUMER_TOKEN:
        raise ValueError("Com --host fora do loopback, configure OPERATOR_TOKEN e CONSUMER_TOKEN")
    if _iguais(token_operador, settings.CONSUMER_TOKEN):
        raise ValueError("OPERATOR_TOKEN e CONSUMER_TOKEN precisam ser diferentes")
    validar_aprovadores_na_partida()


# Dependency para usar nos endpoints sensíveis
OperadorToken = Depends(verificar_token_operador)
OperadorEscrita = Depends(verificar_operador_de_escrita)
LeituraDoProjeto = Depends(verificar_leitura_de_projeto)
ConsumidorToken = Depends(verificar_token_consumidor)
