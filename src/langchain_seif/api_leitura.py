"""Superfícies HTTP de leitura do projeto (F1): descritor, grafo e registros de execução.

Todas são ``GET`` **sem efeito colateral**: não criam ``.langchain-seif/`` nem rodam ``init_db()``, abrem o
banco só em modo leitura e, sem banco, respondem com o que vem dos arquivos e ``unknowns`` com código.
Exigem ``X-Operator-Token`` **ou** ``X-Observer-Token`` (papel somente leitura); nunca abertas, em
qualquer bind. ``GET /projeto/views/pacote`` monta o pacote ``seif.view-app.v1`` das views do projeto (leitura). Os formatos são ``langchain-seif.project-descriptor.v2``, ``langchain-seif.project-graph.v2`` e
``langchain-seif.execucao.v1`` (JSON Schema em ``docs/``: ``ProjectDescriptor.v2``, ``ProjectGraph.v2`` e ``Execucao.v1``).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Path, Query
from sqlalchemy.exc import SQLAlchemyError

from langchain_seif import execucao as servico_execucao
from langchain_seif.database import sessao_somente_leitura
from langchain_seif.projects import _carregar_manifesto, get_project_root
from langchain_seif.security import LeituraDoProjeto

router = APIRouter(tags=["leitura"], dependencies=[LeituraDoProjeto])


def _raiz():
    raiz = get_project_root()
    if raiz is None:
        raise HTTPException(status_code=404, detail="Nenhum projeto aberto.")
    return raiz


@router.get("/projeto/descritor")
def descritor_do_projeto(
    preflight: bool = Query(True, description="Roda o preflight das equipes (mais lento)"),
) -> dict[str, Any]:
    """Descritor ``langchain-seif.project-descriptor.v2``: só leitura."""
    from langchain_seif.descritor import descrever_projeto

    raiz = _raiz()
    try:
        manifesto = _carregar_manifesto(raiz / "projeto.yaml")
    except (OSError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=503, detail={"erro": {"codigo": "configuracao_invalida", "mensagem": str(exc)}}
        ) from exc
    with sessao_somente_leitura(raiz) as sessao:
        return descrever_projeto(sessao, raiz, manifesto, com_preflight=preflight, formato="v2")


@router.get("/projeto/grafo")
def grafo_do_projeto(
    equipe_id: int | None = Query(None, description="Limita o grafo a uma equipe (id do banco)"),
    max_nos: int = Query(500, ge=1, le=100_000),
) -> dict[str, Any]:
    """Grafo de recursos ``langchain-seif.project-graph.v2``: só leitura."""
    from langchain_seif.grafo_recursos import grafo_de_recursos

    raiz = _raiz()
    with sessao_somente_leitura(raiz) as sessao:
        try:
            return grafo_de_recursos(sessao, raiz, equipe_id=equipe_id, max_nos=max_nos, formato="v2")
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/projeto/views/pacote")
def pacote_de_views(versao: int = Query(1, ge=1, le=1_000_000, description="Versão do pacote")) -> dict[str, Any]:
    """Pacote ``seif.view-app.v1`` do projeto, como lista de arquivos (``caminho``, ``conteudo``). Só leitura.

    Recusa (409) view inválida, view que declara exposição de evidências e está pendente de aceite local, ou source type
    desconhecido; nunca omite a view em silêncio. Não leva credencial nem caminho absoluto.
    """
    from langchain_seif.aceites import arquivos_sem_aceite
    from langchain_seif.views_export import ExportacaoRecusada, digest_do_pacote, montar_pacote

    raiz = _raiz()
    try:
        manifesto = _carregar_manifesto(raiz / "projeto.yaml")
    except (OSError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=503, detail={"erro": {"codigo": "configuracao_invalida", "mensagem": str(exc)}}
        ) from exc
    with sessao_somente_leitura(raiz) as sessao:
        try:
            pendentes = arquivos_sem_aceite(raiz, sessao)
        except (ValueError, SQLAlchemyError):
            pendentes = arquivos_sem_aceite(raiz, None)  # banco ilegível ou de outro projeto: ninguém tem aceite
    try:
        arquivos = montar_pacote(raiz, manifesto.get("nome"), versao=versao, pendentes=pendentes)
    except ExportacaoRecusada as exc:
        raise HTTPException(
            status_code=409, detail={"erro": {"codigo": "exportacao_recusada", "mensagem": str(exc)}}
        ) from exc
    return {"digest": digest_do_pacote(arquivos),
            "arquivos": [{"caminho": c, "conteudo": t} for c, t in arquivos.items()]}


@router.get("/execucoes")
def listar_execucoes(
    limit: int = Query(50, ge=1, le=servico_execucao.LIMITE_LISTA),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """Resumo dos registros ``.langchain-seif/execucoes/*.json``, mais recentes primeiro."""
    return servico_execucao.listar_registros(_raiz(), limit=limit, offset=offset)


@router.get("/execucoes/{execucao_id}")
def obter_execucao(execucao_id: str = Path(..., max_length=128)) -> dict[str, Any]:
    """Registro ``langchain-seif.execucao.v1`` como está no disco."""
    try:
        registro = servico_execucao.ler_registro(_raiz(), execucao_id)
    except servico_execucao.RegistroInvalido as exc:
        raise HTTPException(
            status_code=422, detail={"erro": {"codigo": "registro_invalido", "mensagem": str(exc)}}
        ) from exc
    if registro is None:
        raise HTTPException(status_code=404, detail=f"Execução '{execucao_id}' inexistente.")
    return registro
