"""Rotas do principal coordenador.

CRUD exige operador. Leitura e resolução do escopo aceitam operador ou observador.
A sessão usa um token efêmero de coordenador; ele nunca é persistido.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from langchain_seif.aceites import ARQUIVO_PRINCIPAIS, arquivos_sem_aceite
from langchain_seif.api import APIRouter, Depends, HTTPException
from langchain_seif.api import Path as ApiPath
from langchain_seif.coordenador import abrir_sessao_coordenador, enviar_mensagem_coordenador
from langchain_seif.database import get_db
from langchain_seif.models import Principal
from langchain_seif.principais import (
    PrincipaisInvalido,
    autorizar,
    criar_principal,
    escrever_configuracao,
    ler_configuracao,
    principal_da_configuracao,
    resolver_escopo,
)
from langchain_seif.projects import get_project_root
from langchain_seif.schemas import (
    EscopoItem,
    PrincipalCreate,
    PrincipalDelegacaoCreate,
    PrincipalDelegacaoRead,
    PrincipalEscopoRead,
    PrincipalMensagemCreate,
    PrincipalMensagemRead,
    PrincipalRead,
    PrincipalSessaoRead,
    PrincipalUpdate,
)
from langchain_seif.security import (
    ConsumidorToken,
    CoordenadorToken,
    LeituraDoProjeto,
    OperadorToken,
    revogar_tokens_coordenador,
)

router = APIRouter()


def _raiz() -> Path:
    raiz = get_project_root()
    if raiz is None:
        raise HTTPException(status_code=404, detail="Nenhum projeto aberto.")
    return raiz


def _principal(sessao: Session, principal_id: str) -> Principal:
    try:
        return principal_da_configuracao(_raiz(), principal_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=f"Principal '{principal_id}' inexistente") from exc


def _pendente(raiz: Path, sessao: Session) -> bool:
    return ARQUIVO_PRINCIPAIS in arquivos_sem_aceite(raiz, sessao)


def _ler(principal: Principal, raiz: Path, sessao: Session) -> PrincipalRead:
    return PrincipalRead(
        id=principal.id, nome=principal.nome, tipo="coordenador", modelo=principal.modelo,
        objetivo=principal.objetivo, perfil_papel_id=principal.perfil_papel_id,
        policy=principal.policy or {}, skills=principal.skills or [],
        aceite_pendente=_pendente(raiz, sessao),
    )


def _escopo(resultado: dict[str, Any]) -> PrincipalEscopoRead:
    return PrincipalEscopoRead.model_validate(resultado)


def _grants(dados: PrincipalCreate | PrincipalUpdate) -> list[dict[str, Any]]:
    return [
        {"id": item.id, "tipo": "team", "efeitos": item.efeitos} for item in dados.equipes
    ] + [
        {"id": item.id, "tipo": "agent", "efeitos": item.efeitos} for item in dados.agentes
    ]


@router.get("/principais", response_model=list[PrincipalRead], dependencies=[LeituraDoProjeto])
def listar_principais(sessao: Session = Depends(get_db)) -> list[PrincipalRead]:
    raiz = _raiz()
    return [
        _ler(principal_da_configuracao(raiz, item["id"]), raiz, sessao)
        for item in ler_configuracao(raiz)["principais"]
    ]


@router.post("/principais", response_model=PrincipalRead, status_code=201, dependencies=[OperadorToken])
def criar_principal_api(dados: PrincipalCreate, sessao: Session = Depends(get_db)) -> PrincipalRead:
    raiz = _raiz()
    try:
        principal = criar_principal(
            sessao, raiz=raiz, nome=dados.nome, modelo=dados.modelo, objetivo=dados.objetivo,
            perfil_papel_id=dados.perfil_papel_id, policy=dados.policy, skills=dados.skills,
            grants=_grants(dados),
        )
        sessao.commit()
    except (PrincipaisInvalido, ValueError) as exc:
        sessao.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _ler(principal, raiz, sessao)


@router.put("/principais/{principal_id:path}", response_model=PrincipalRead, dependencies=[OperadorToken])
def atualizar_principal(
    dados: PrincipalUpdate, principal_id: str = ApiPath(...), sessao: Session = Depends(get_db)
) -> PrincipalRead:
    raiz = _raiz()
    principal = _principal(sessao, principal_id)
    if dados.nome != principal.nome:
        raise HTTPException(status_code=422, detail="O nome do principal é imutável porque compõe o id lcs:")
    try:
        configuracao = ler_configuracao(raiz)
        item = next(p for p in configuracao["principais"] if p["id"] == principal_id)
        item.update({"modelo": dados.modelo, "objetivo": dados.objetivo,
                     "perfil_papel_id": dados.perfil_papel_id, "policy": dados.policy,
                     "skills": dados.skills})
        item["grants"] = {"equipes": [g for g in _grants(dados) if g["tipo"] == "team"],
                          "agentes": [g for g in _grants(dados) if g["tipo"] == "agent"]}
        escrever_configuracao(raiz, configuracao)
    except (PrincipaisInvalido, StopIteration) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    principal.modelo, principal.objetivo = dados.modelo, dados.objetivo
    principal.perfil_papel_id, principal.policy, principal.skills = (
        dados.perfil_papel_id, dados.policy, dados.skills
    )
    sessao.commit()
    return _ler(principal, raiz, sessao)


@router.delete("/principais/{principal_id:path}", dependencies=[OperadorToken])
def remover_principal(principal_id: str = ApiPath(...), sessao: Session = Depends(get_db)) -> dict[str, bool]:
    raiz = _raiz()
    _principal(sessao, principal_id)
    configuracao = ler_configuracao(raiz)
    configuracao["principais"] = [p for p in configuracao["principais"] if p["id"] != principal_id]
    escrever_configuracao(raiz, configuracao)
    revogar_tokens_coordenador(principal_id)
    sessao.commit()
    return {"ok": True}


@router.get("/principais/{principal_id:path}/escopo", response_model=PrincipalEscopoRead,
            dependencies=[LeituraDoProjeto])
def escopo_principal(principal_id: str = ApiPath(...), sessao: Session = Depends(get_db)) -> PrincipalEscopoRead:
    _principal(sessao, principal_id)
    try:
        return _escopo(resolver_escopo(sessao, principal_id, raiz=_raiz()))
    except (LookupError, PrincipaisInvalido) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _conferir_sessao(principal_id: str, credencial: tuple[str, str]) -> str:
    sessao_id, dono = credencial
    if dono != principal_id:
        raise HTTPException(status_code=403, detail={"erro": {
            "codigo": "coordenador_fora_do_escopo", "mensagem": "O token pertence a outro principal.",
        }})
    return sessao_id


@router.post("/principais/{principal_id:path}/sessao", response_model=PrincipalSessaoRead,
             status_code=201, dependencies=[OperadorToken])
@router.post("/principais/{principal_id:path}/sessoes", response_model=PrincipalSessaoRead,
             status_code=201, dependencies=[OperadorToken], include_in_schema=False)
def abrir_sessao_principal(
    principal_id: str = ApiPath(...), sessao: Session = Depends(get_db)
) -> PrincipalSessaoRead:
    principal = _principal(sessao, principal_id)
    raiz = _raiz()
    escopo = _escopo(resolver_escopo(sessao, principal_id, raiz=raiz))
    try:
        estado = abrir_sessao_coordenador(sessao, principal_id, raiz=raiz)
    except (LookupError, PrincipaisInvalido, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return PrincipalSessaoRead(
        sessao_id=estado.sessao_id, principal_id=principal.id, papel="coordenador", token=estado.token,
        escopo=escopo, modelo_efetivo=estado.modelo_efetivo,
        tools_efetivas=estado.tools_efetivas, configuracao_digest=estado.configuracao_digest,
    )


@router.post("/principais/{principal_id:path}/sessao/mensagens", response_model=PrincipalMensagemRead,
             status_code=200, dependencies=[ConsumidorToken])
def mensagem_sessao_principal(
    dados: PrincipalMensagemCreate, principal_id: str = ApiPath(...),
    credencial: tuple[str, str] = CoordenadorToken, sessao: Session = Depends(get_db),
) -> PrincipalMensagemRead:
    sessao_id = _conferir_sessao(principal_id, credencial)
    try:
        resposta = enviar_mensagem_coordenador(
            sessao, sessao_id, principal_id, dados.texto,
        )
    except (LookupError, PermissionError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return PrincipalMensagemRead.model_validate(resposta)


@router.post("/principais/{principal_id:path}/sessoes/mensagens", response_model=PrincipalMensagemRead,
             status_code=200, dependencies=[ConsumidorToken], include_in_schema=False)
def mensagem_sessao_principal_alias(
    dados: PrincipalMensagemCreate, principal_id: str = ApiPath(...),
    credencial: tuple[str, str] = CoordenadorToken, sessao: Session = Depends(get_db),
) -> PrincipalMensagemRead:
    return mensagem_sessao_principal(dados, principal_id, credencial, sessao)


@router.post("/principais/{principal_id:path}/delegacoes", response_model=PrincipalDelegacaoRead,
             dependencies=[ConsumidorToken])
def delegar_principal(
    dados: PrincipalDelegacaoCreate, principal_id: str = ApiPath(...),
    credencial: tuple[str, str] = CoordenadorToken, sessao: Session = Depends(get_db),
) -> PrincipalDelegacaoRead:
    _conferir_sessao(principal_id, credencial)
    _principal(sessao, principal_id)
    try:
        decisao = autorizar(sessao, principal_id, dados.destino_id, "delegacao", raiz=_raiz())
    except (LookupError, PrincipaisInvalido, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if decisao["status"] != "allowed":
        raise HTTPException(status_code=403, detail={"erro": {
            "codigo": "delegacao_negada", "mensagem": decisao.get("motivo", "Delegação recusada."),
            "origem": decisao.get("origem"),
        }})
    # O transporte carrega referências, nunca o contexto resolvido do destino.
    return PrincipalDelegacaoRead(destino_id=dados.destino_id, referencias=list(dados.referencias),
                                  autorizacao=EscopoItem.model_validate(decisao))


@router.get("/principais/{principal_id:path}", response_model=PrincipalRead, dependencies=[LeituraDoProjeto])
def obter_principal(principal_id: str = ApiPath(...), sessao: Session = Depends(get_db)) -> PrincipalRead:
    return _ler(_principal(sessao, principal_id), _raiz(), sessao)
