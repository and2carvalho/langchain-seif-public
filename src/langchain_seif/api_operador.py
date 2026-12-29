"""API do operador (S9b): perfil de papel, ligação capacidade-tool, fluxo, pacote e vocabulário.

Tudo aqui exige o token de **operador** (``X-Operator-Token``); o de consumidor nunca vale.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.auditoria import AuditoriaArquivo
from langchain_seif.database import get_db
from langchain_seif.fluxo import FluxoInvalido
from langchain_seif.ligacoes import CAPACIDADES, LigacaoInvalida, ligar_capacidade
from langchain_seif.models import (
    Equipe,
    Invariante,
    LigacaoCapacidade,
    Objetivo,
    PerfilPapel,
    ToolkitRecord,
)
from langchain_seif.policy import Policy
from langchain_seif.projects import get_project_root
from langchain_seif.schemas import VocabularioUpdate
from langchain_seif.security import OperadorToken
from langchain_seif.services import fluxos as servico_fluxos
from langchain_seif.services import pacote as servico_pacote
from langchain_seif.services.perfis import associar_perfil_objetivo, criar_perfil_papel
from langchain_seif.seif_cli import SeifIndisponivel, gravar_perfil_capacidades

router = APIRouter(dependencies=[OperadorToken])


def _raiz():
    raiz = get_project_root()
    if raiz is None:
        raise HTTPException(status_code=404, detail="Nenhum projeto aberto.")
    return raiz


def _auditar(evento: str, **dados: Any) -> None:
    from langchain_seif.config import pasta_estado

    AuditoriaArquivo(pasta_estado(_raiz()) / "auditoria.jsonl").registrar(evento, **dados)


# --------------------------------------------------------------------------- perfis


class PerfilEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nome: str = Field(min_length=1, max_length=100)
    instrucoes: str = Field(default="", max_length=20_000)
    fluxo_id: str | None = None
    policy: dict[str, Any] = Field(default_factory=dict)
    toolkits: list[str] = Field(default_factory=list)
    invariantes: list[str] = Field(default_factory=list)
    role_capabilities: dict[str, Any] | None = None


def _perfil(perfil: PerfilPapel) -> dict[str, Any]:
    return {"id": perfil.id, "nome": perfil.nome, "instrucoes": perfil.instrucoes, "fluxo_id": perfil.fluxo_id,
            "policy": perfil.policy, "toolkits": sorted(t.nome for t in perfil.toolkits),
            "invariantes": sorted(i.codigo for i in perfil.invariantes)}


@router.get("/perfis")
def listar_perfis(sessao: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [_perfil(p) for p in sessao.scalars(select(PerfilPapel).order_by(PerfilPapel.nome))]


@router.post("/perfis", status_code=201)
def criar_perfil(dados: PerfilEntrada, sessao: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        payload = dados.model_dump()
        role_capabilities = payload.pop("role_capabilities")
        perfil = criar_perfil_papel(sessao, **payload)
        if role_capabilities is not None:
            gravar_perfil_capacidades(role_capabilities, _raiz())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SeifIndisponivel as exc:
        sessao.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sessao.commit()
    _auditar("perfil.alterado", perfil=perfil.nome, acao="criado")
    return _perfil(perfil)


def _obter_perfil(sessao: Session, perfil_id: int) -> PerfilPapel:
    perfil = sessao.get(PerfilPapel, perfil_id)
    if perfil is None:
        raise HTTPException(status_code=404, detail=f"Perfil id={perfil_id} inexistente")
    return perfil


@router.get("/perfis/{perfil_id}")
def obter_perfil(perfil_id: int = Path(...), sessao: Session = Depends(get_db)) -> dict[str, Any]:
    return _perfil(_obter_perfil(sessao, perfil_id))


@router.put("/perfis/{perfil_id}")
def atualizar_perfil(
    dados: PerfilEntrada, perfil_id: int = Path(...), sessao: Session = Depends(get_db)
) -> dict[str, Any]:
    from langchain_seif.fluxo import ID_RE

    perfil = _obter_perfil(sessao, perfil_id)
    if dados.fluxo_id is not None and not ID_RE.match(dados.fluxo_id):
        raise HTTPException(status_code=422, detail="id de fluxo inválido")
    outro = sessao.scalar(select(PerfilPapel).where(PerfilPapel.nome == dados.nome))
    if outro is not None and outro.id != perfil.id:
        raise HTTPException(status_code=409, detail=f"Perfil '{dados.nome}' já existe")
    toolkits = [sessao.scalar(select(ToolkitRecord).where(ToolkitRecord.nome == n)) for n in dados.toolkits]
    invariantes = [sessao.scalar(select(Invariante).where(Invariante.codigo == c)) for c in dados.invariantes]
    if None in toolkits or None in invariantes:
        raise HTTPException(status_code=404, detail="Toolkit ou invariante inexistente")
    perfil.nome, perfil.instrucoes, perfil.fluxo_id = dados.nome, dados.instrucoes, dados.fluxo_id
    perfil.policy = Policy.model_validate(dados.policy).model_dump(mode="json") if dados.policy else {}
    perfil.toolkits, perfil.invariantes = toolkits, invariantes
    if dados.role_capabilities is not None:
        try:
            gravar_perfil_capacidades(dados.role_capabilities, _raiz())
        except SeifIndisponivel as exc:
            sessao.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    sessao.commit()
    _auditar("perfil.alterado", perfil=perfil.nome, acao="atualizado")
    return _perfil(perfil)


@router.delete("/perfis/{perfil_id}")
def remover_perfil(perfil_id: int = Path(...), sessao: Session = Depends(get_db)) -> dict[str, bool]:
    perfil = _obter_perfil(sessao, perfil_id)
    for objetivo in sessao.scalars(select(Objetivo).where(Objetivo.perfil_papel_id == perfil.id)):
        objetivo.perfil_papel_id = None
    nome = perfil.nome
    sessao.delete(perfil)
    sessao.commit()
    _auditar("perfil.alterado", perfil=nome, acao="removido")
    return {"ok": True}


class PerfilDoObjetivo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    perfil_id: int | None


@router.put("/objetivos/{objetivo_id}/perfil")
def definir_perfil_do_objetivo(
    dados: PerfilDoObjetivo, objetivo_id: int = Path(...), sessao: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        associar_perfil_objetivo(sessao, objetivo_id, dados.perfil_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    sessao.commit()
    return {"objetivo_id": objetivo_id, "perfil_id": dados.perfil_id}


# --------------------------------------------------------------------------- ligações


class LigacaoEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, max_length=64)


@router.get("/capacidades-de-fluxo")
def listar_capacidades_de_fluxo() -> list[dict[str, str]]:
    return [{"nome": c.nome, "efeito": c.efeito, "descricao": c.descricao} for c in CAPACIDADES.values()]


@router.get("/ligacoes")
def listar_ligacoes(sessao: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [{"capacidade": lig.capacidade, "tool": lig.comando.nome_tool or lig.comando.nome,
             "liberada": lig.comando.liberacao == "liberado"}
            for lig in sessao.scalars(select(LigacaoCapacidade).order_by(LigacaoCapacidade.capacidade))]


@router.put("/ligacoes/{capacidade}")
def ligar(dados: LigacaoEntrada, capacidade: str = Path(...), sessao: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        ligar_capacidade(sessao, capacidade, dados.tool)
    except LigacaoInvalida as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sessao.commit()
    _auditar("ligacao.alterada", capacidade=capacidade, tool=dados.tool, acao="ligada")
    return {"capacidade": capacidade, "tool": dados.tool}


@router.delete("/ligacoes/{capacidade}")
def desligar(capacidade: str = Path(...), sessao: Session = Depends(get_db)) -> dict[str, bool]:
    ligacao = sessao.scalar(select(LigacaoCapacidade).where(LigacaoCapacidade.capacidade == capacidade))
    if ligacao is None:
        raise HTTPException(status_code=404, detail="Ligação inexistente")
    sessao.delete(ligacao)
    sessao.commit()
    _auditar("ligacao.alterada", capacidade=capacidade, tool=None, acao="removida")
    return {"ok": True}


# --------------------------------------------------------------------------- fluxos


class FluxoEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conteudo: str = Field(min_length=1, max_length=200_000)
    digest_esperado: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")


def _erro_fluxo(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, servico_fluxos.ConflitoFluxo):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/fluxos")
def listar_fluxos(sessao: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return servico_fluxos.listar_fluxos(_raiz(), sessao)


@router.get("/fluxos/{fluxo_id}")
def obter_fluxo(fluxo_id: str = Path(...), sessao: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return servico_fluxos.obter_fluxo(_raiz(), fluxo_id, sessao)
    except (LookupError, FluxoInvalido) as exc:
        raise _erro_fluxo(exc) from exc


@router.put("/fluxos/{fluxo_id}")
def gravar_fluxo(dados: FluxoEntrada, fluxo_id: str = Path(...), sessao: Session = Depends(get_db)) -> dict[str, Any]:
    """Cria (sem ``digest_esperado``) ou substitui; valida, grava e aceita o fluxo."""
    try:
        return servico_fluxos.gravar_fluxo(_raiz(), fluxo_id, dados.conteudo, dados.digest_esperado, sessao)
    except (FluxoInvalido, ValueError, servico_fluxos.ConflitoFluxo) as exc:
        raise _erro_fluxo(exc) from exc


@router.delete("/fluxos/{fluxo_id}")
def remover_fluxo(
    fluxo_id: str = Path(...),
    digest_esperado: str = Query(..., pattern=r"^sha256:[0-9a-f]{64}$"),
    sessao: Session = Depends(get_db),
) -> dict[str, bool]:
    try:
        servico_fluxos.remover_fluxo(_raiz(), fluxo_id, digest_esperado, sessao)
    except (LookupError, servico_fluxos.ConflitoFluxo, FluxoInvalido) as exc:
        raise _erro_fluxo(exc) from exc
    return {"ok": True}


@router.get("/fluxos/{fluxo_id}/historico")
def historico_do_fluxo(fluxo_id: str = Path(...)) -> list[dict[str, Any]]:
    return servico_fluxos.historico_do_fluxo(_raiz(), fluxo_id)


# --------------------------------------------------------------------------- pacote e vocabulário


@router.get("/equipes/{equipe_id}/pacote")
def exportar_pacote(equipe_id: int = Path(...), sessao: Session = Depends(get_db)) -> dict[str, Any]:
    """``.seif-equipe.json``: composição sem a liberação local."""
    try:
        return servico_pacote.exportar_pacote(sessao, _raiz(), equipe_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FluxoInvalido as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class PacoteEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pacote: dict[str, Any]
    nome: str | None = Field(default=None, min_length=1, max_length=300)


@router.post("/equipes/pacote", status_code=201)
def importar_pacote(dados: PacoteEntrada, sessao: Session = Depends(get_db)) -> dict[str, Any]:
    """Importa a equipe; tools novas em quarentena, fluxos pendentes de aceite."""
    try:
        return servico_pacote.importar_pacote(sessao, _raiz(), dados.pacote, nome=dados.nome)
    except servico_pacote.PacoteInvalido as exc:
        sessao.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (KeyError, TypeError) as exc:
        sessao.rollback()
        raise HTTPException(status_code=422, detail=f"pacote malformado: {exc}") from exc


@router.put("/equipes/{equipe_id}/vocabulario")
def definir_vocabulario(
    dados: VocabularioUpdate, equipe_id: int = Path(...), sessao: Session = Depends(get_db)
) -> dict[str, Any]:
    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise HTTPException(status_code=404, detail="Equipe inexistente")
    equipe.vocabulario = dados.vocabulario
    sessao.commit()
    return {"equipe_id": equipe.id, "vocabulario": equipe.vocabulario}
