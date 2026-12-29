"""API de aprovações (S22): o aprovador decide; consumidor e operador não.

``POST /aprovacoes/{id}/decidir`` só vale com ``X-Approver-Token``. Os tokens de consumidor
e de operador recebem 403 ``PAPEL_INVALIDO``; o de consumidor ainda deixa o registro
``aprovacao.autoaprovacao_recusada`` na auditoria. A leitura aceita consumidor ou aprovador.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path as FsPath
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from langchain_seif import aprovacoes as servico
from langchain_seif.aprovadores import CABECALHO_X
from langchain_seif.database import get_db
from langchain_seif.models import Aprovacao
from langchain_seif.projects import get_project_root
from langchain_seif.security import (
    NaoAutorizado,
    OperadorEscrita,
    identificar_aprovador,
    papel_indevido_aprovador,
    verificar_consumidor_ou_aprovador,
    verificar_token_aprovador,
)
from langchain_seif.seif_cli import (
    SeifIndisponivel,
    aprovar_solicitacao_capacidade,
    gravar_perfil_capacidades,
    ler_perfil_capacidades,
    mostrar_solicitacao_capacidade,
    rejeitar_solicitacao_capacidade,
    solicitar_capacidade,
)
from langchain_seif.seif_cli import (
    listar_solicitacoes_capacidades as seif_listar_solicitacoes_capacidades,
)
from langchain_seif.services import chats

router = APIRouter(tags=["aprovacoes"])

_STATUS = {
    servico.AprovacaoInexistente: 404,
    servico.AprovacaoJaDecidida: 409,
    servico.AprovacaoVencida: 409,
    servico.DigestDivergente: 409,
    servico.AprovacaoTruncada: 422,
    servico.DecisaoInvalida: 422,
}


class AprovacaoResumo(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: int
    chat_id: int
    thread_id: str
    call_id: str
    tool: str
    payload_digest: str
    truncado: bool
    estado: str
    criada_em: datetime
    expira_em: datetime
    decidida_em: datetime | None = None
    aprovador_id: str | None = None
    motivo: str | None = None
    consumida_em: datetime | None = None


class AprovacaoRead(AprovacaoResumo):
    payload: dict[str, Any] | None = None


class DecisaoCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decisao: Literal["aprovar", "recusar"]
    motivo: str | None = Field(default=None, max_length=servico.LIMITE_MOTIVO)
    # Opcional: o digest que o aprovador viu; se diferir do guardado, a decisão é recusada.
    payload_digest: str | None = Field(default=None, pattern=r"^sha256:[a-f0-9]{64}$")


def _erro(exc: servico.ErroAprovacao) -> HTTPException:
    status = next((s for tipo, s in _STATUS.items() if isinstance(exc, tipo)), 400)
    return HTTPException(status_code=status, detail={"erro": {"codigo": exc.codigo, "mensagem": str(exc)}})


def _relogio() -> servico.Relogio:
    """Ponto de injeção do relógio nos testes da API."""
    return servico.agora_utc


def _aprovador_da_requisicao(request: Request, aprovacao_id: int, sessao: Session) -> str:
    erro_de_configuracao: HTTPException | None = None
    try:
        aprovador_id = identificar_aprovador(request.headers.get(CABECALHO_X), sessao)
    except HTTPException as exc:
        aprovador_id, erro_de_configuracao = None, exc
    if aprovador_id is not None:
        return aprovador_id
    # Com a configuração dos aprovadores inválida (por exemplo token repetido), o cabeçalho do
    # aprovador não prova papel nenhum: vale o 503; só os cabeçalhos dos outros papéis contam.
    papel = papel_indevido_aprovador(request, com_cabecalho_do_aprovador=erro_de_configuracao is None)
    if papel is not None:
        if papel == "consumidor":
            aprovacao = sessao.get(Aprovacao, aprovacao_id)
            if aprovacao is not None:
                servico.auditar(
                    chats.auditoria_do_chat(sessao, aprovacao.chat_id),
                    "aprovacao.autoaprovacao_recusada", aprovacao, papel=papel,
                )
        raise HTTPException(status_code=403, detail={"erro": {
            "codigo": "PAPEL_INVALIDO",
            "mensagem": f"O papel {papel} não decide aprovações; use o token de aprovador.",
        }})
    if erro_de_configuracao is not None:
        raise erro_de_configuracao
    raise NaoAutorizado("Token de aprovador inválido ou ausente")


@router.get("/aprovacoes", response_model=list[AprovacaoResumo],
            dependencies=[Depends(verificar_consumidor_ou_aprovador)])
def listar_aprovacoes(
    chat_id: int | None = Query(default=None),
    estado: str | None = Query(default=None),
    sessao: Session = Depends(get_db),
    relogio: servico.Relogio = Depends(_relogio),
) -> list[Aprovacao]:
    try:
        return servico.listar(sessao, chat_id=chat_id, estado=estado, relogio=relogio)
    except servico.ErroAprovacao as exc:
        raise _erro(exc) from exc


@router.get("/aprovacoes/{aprovacao_id}", response_model=AprovacaoRead,
            dependencies=[Depends(verificar_consumidor_ou_aprovador)])
def obter_aprovacao(
    aprovacao_id: int = Path(...),
    sessao: Session = Depends(get_db),
    relogio: servico.Relogio = Depends(_relogio),
) -> Aprovacao:
    try:
        return servico.obter(sessao, aprovacao_id, relogio=relogio)
    except servico.ErroAprovacao as exc:
        raise _erro(exc) from exc


@router.post("/aprovacoes/{aprovacao_id}/decidir", response_model=AprovacaoRead)
def decidir_aprovacao(
    dados: DecisaoCreate,
    request: Request,
    aprovacao_id: int = Path(...),
    sessao: Session = Depends(get_db),
    relogio: servico.Relogio = Depends(_relogio),
    x_approver_token: str | None = Header(default=None, alias=CABECALHO_X),
) -> Aprovacao:
    aprovador = _aprovador_da_requisicao(request, aprovacao_id, sessao)
    try:
        existente = servico.obter(sessao, aprovacao_id, relogio=relogio)
        return servico.decidir(
            sessao, aprovacao_id, aprovador=aprovador, decisao=dados.decisao, motivo=dados.motivo,
            payload_digest=dados.payload_digest, relogio=relogio,
            auditoria=chats.auditoria_do_chat(sessao, existente.chat_id),
        )
    except servico.ErroAprovacao as exc:
        raise _erro(exc) from exc


class PerfilCapacidadesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema: Literal["SEIF-ROLE-CAPABILITIES-v1"]
    roles: list[dict[str, Any]]


class SolicitacaoCapacidadeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    scope: dict[str, Any] | None = None


class AprovarSolicitacaoCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(min_length=1)
    owner: str = Field(min_length=1)


class RejeitarSolicitacaoCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner: str = Field(min_length=1)
    reason: str = Field(min_length=1)


def _raiz_seif() -> FsPath:
    raiz = get_project_root()
    if raiz is None:
        raise HTTPException(status_code=404, detail="Nenhum projeto aberto.")
    return raiz


@router.get("/capacidades/perfil")
def obter_perfil_capacidades() -> dict[str, Any]:
    try:
        return ler_perfil_capacidades(_raiz_seif())
    except SeifIndisponivel as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.put("/capacidades/perfil", dependencies=[OperadorEscrita])
def atualizar_perfil_capacidades(dados: PerfilCapacidadesUpdate) -> dict[str, Any]:
    try:
        return gravar_perfil_capacidades(dados.model_dump(), _raiz_seif())
    except SeifIndisponivel as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/capacidades/solicitacoes", dependencies=[Depends(verificar_consumidor_ou_aprovador)])
def listar_solicitacoes_capacidades() -> Any:
    try:
        return seif_listar_solicitacoes_capacidades(_raiz_seif())
    except SeifIndisponivel as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/capacidades/solicitacoes", dependencies=[OperadorEscrita])
def criar_solicitacao_capacidade(dados: SolicitacaoCapacidadeCreate) -> Any:
    try:
        return solicitar_capacidade(
            action=dados.action,
            reason=dados.reason,
            scope=dados.scope,
            workspace=_raiz_seif(),
        )
    except SeifIndisponivel as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/capacidades/solicitacoes/{request_id}", dependencies=[Depends(verificar_consumidor_ou_aprovador)])
def obter_solicitacao_capacidade(request_id: str) -> Any:
    try:
        return mostrar_solicitacao_capacidade(request_id, _raiz_seif())
    except SeifIndisponivel as exc:
        raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 503, detail=str(exc)) from exc


@router.post(
    "/capacidades/solicitacoes/{request_id}/aprovar",
    dependencies=[Depends(verificar_token_aprovador)],
)
def aprovar_solicitacao(
    request_id: str,
    dados: AprovarSolicitacaoCreate,
) -> Any:
    try:
        return aprovar_solicitacao_capacidade(
            request_id,
            decision=dados.decision,
            owner=dados.owner,
            workspace=_raiz_seif(),
        )
    except SeifIndisponivel as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post(
    "/capacidades/solicitacoes/{request_id}/recusar",
    dependencies=[Depends(verificar_token_aprovador)],
)
def rejeitar_solicitacao(
    request_id: str,
    dados: RejeitarSolicitacaoCreate,
) -> Any:
    try:
        return rejeitar_solicitacao_capacidade(
            request_id,
            owner=dados.owner,
            reason=dados.reason,
            workspace=_raiz_seif(),
        )
    except SeifIndisponivel as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/capacidades/eventos")
def listar_eventos_capacidades() -> list[dict[str, Any]]:
    """Eventos allow/deny do journal SEIF, excluindo o papel guru."""
    raiz = _raiz_seif()
    caminho = raiz / ".seif" / "audit" / "orchestrator-journal.jsonl"
    if not caminho.is_file():
        return []
    eventos: list[dict[str, Any]] = []
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        try:
            entrada = json.loads(linha)
        except json.JSONDecodeError:
            continue
        action = str(entrada.get("action") or "")
        if "role capability " not in action:
            continue
        actor = str(entrada.get("actor") or "")
        detalhe: dict[str, Any] = {}
        if isinstance(entrada.get("note"), str):
            try:
                detalhe = json.loads(entrada["note"])
            except json.JSONDecodeError:
                detalhe = {}
        role = str(detalhe.get("role") or "")
        agent = str(detalhe.get("agent") or actor)
        if actor.lower() == "guru" or role.lower() == "guru" or agent.lower() == "guru":
            continue
        decisao = str(detalhe.get("decision") or "")
        if not decisao:
            decisao = "allow" if action.endswith("allow") else "deny" if action.endswith("deny") else ""
        if decisao not in {"allow", "deny"}:
            continue
        eventos.append({
            "event": f"role capability {decisao}",
            "decision": decisao,
            "agent": agent,
            "role": role,
            "session": detalhe.get("session") or entrada.get("session"),
            "action": detalhe.get("action"),
            "scope": detalhe.get("scope"),
            "rule": detalhe.get("rule"),
            "reason": detalhe.get("reason"),
            "timestamp": detalhe.get("timestamp") or entrada.get("timestamp"),
        })
    return eventos
