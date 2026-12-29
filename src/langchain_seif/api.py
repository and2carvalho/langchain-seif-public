"""Rotas REST da API (sprint S3).

Rotas:
    GET/POST   /api/equipes
    GET/POST   /api/categorias
    GET/POST   /api/subgrupos
    GET/POST   /api/comandos
    GET/POST   /api/relacoes
    GET/POST   /api/grupos
    GET/POST   /api/fontes
    PUT/DELETE /api/equipes/{equipe_id}/comandos/{comando_id}

Todas as listagens suportam paginação (``limit`` padrão 50, máximo 200;
``offset`` padrão 0).
"""

from __future__ import annotations

from pathlib import Path as FilePath
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from langchain_seif.auditoria import AuditoriaArquivo
from langchain_seif.config import variaveis_sistema_proibidas
from langchain_seif.database import get_db
from langchain_seif.models import (
    AceiteArquivo,
    Comando,
    Equipe,
    Fonte,
    ToolkitRecord,
    toolkit_fonte,
)
from langchain_seif.projects import get_project_root
from langchain_seif.schemas import (
    AgenteCapacidadeCreate,
    AgenteCapacidadeRead,
    AgenteCreate,
    AgenteRead,
    CapacidadeCreate,
    CapacidadeRead,
    CategoriaCreate,
    CategoriaRead,
    ChatCreate,
    ChatEventoRead,
    ChatRead,
    ComandoClassificacaoUpdate,
    ComandoCreate,
    ComandoRead,
    ComandoUpdate,
    EquipeCreate,
    EquipeInvarianteCreate,
    EquipeInvarianteRead,
    EquipeRead,
    EquipeToolkitsUpdate,
    EquipeUpdate,
    EventosRead,
    FonteCreate,
    FonteRead,
    FonteUpdate,
    GrupoPersonalizadoCreate,
    GrupoPersonalizadoRead,
    ImportacaoFonteResult,
    InvarianteCreate,
    InvarianteRead,
    LangChainToolSchemaRead,
    ListaPaginada,
    MensagemCreate,
    ObjetivoComandoCreate,
    ObjetivoComandoRead,
    ObjetivoCreate,
    ObjetivoRead,
    ProjecaoRead,
    RelacaoCreate,
    RelacaoRead,
    RetomadaCreate,
    SubGrupoCreate,
    SubGrupoRead,
    ToolkitCreate,
    ToolkitUpdate,
)

# Force rebuild to resolve forward references before route decorators run
ComandoUpdate.model_rebuild()
from langchain_seif.schemas_tools import langchain_tool_from_comando
from langchain_seif.security import ConsumidorToken, OperadorEscrita, OperadorToken
from langchain_seif.services import catalogo, chats, composicao, fontes, preflight, projecao

router = APIRouter()


@router.get("/projeto")
def obter_projeto() -> dict[str, Any]:
    raiz = get_project_root()
    if raiz is None:
        raise HTTPException(status_code=404, detail="Nenhum projeto aberto.")
    import yaml

    manifesto = yaml.safe_load((raiz / "projeto.yaml").read_text(encoding="utf-8")) or {}
    # Sem o caminho absoluto: ele revela a máquina e não é preciso para usar a API.
    return {chave: valor for chave, valor in manifesto.items() if chave != "caminho"}


@router.get("/toolkits")
def listar_toolkits(sessao: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [
        {"id": t.id, "nome": t.nome, "descricao": t.descricao,
         "policy_padrao": t.policy_padrao, "adaptadores_exigidos": t.adaptadores_exigidos,
         "fontes": [{"id": f.id, "nome": f.nome} for f in t.fontes]}
        for t in sessao.scalars(select(ToolkitRecord).order_by(ToolkitRecord.nome))
    ]


@router.post("/toolkits", dependencies=[OperadorToken])
def criar_toolkit(dados: ToolkitCreate, sessao: Session = Depends(get_db)) -> dict[str, Any]:
    nome = dados.nome
    if sessao.scalar(select(ToolkitRecord).where(ToolkitRecord.nome == nome)):
        raise HTTPException(status_code=409, detail="Toolkit já existe")
    registro = ToolkitRecord(
        nome=nome, descricao=dados.descricao, policy_padrao=dados.policy_padrao,
        adaptadores_exigidos=dados.adaptadores_exigidos,
    )
    sessao.add(registro)
    sessao.flush()
    for item in dados.fontes:
        fonte_id = item.fonte_id
        if sessao.get(Fonte, fonte_id) is None:
            raise HTTPException(status_code=404, detail=f"Fonte {fonte_id} inexistente")
        sessao.execute(toolkit_fonte.insert().values(
            toolkit_id=registro.id, fonte_id=fonte_id,
            filtro_categorias=item.filtro_categorias,
        ))
    sessao.commit()
    return {"id": registro.id, "nome": registro.nome, "descricao": registro.descricao,
            "policy_padrao": registro.policy_padrao,
            "adaptadores_exigidos": registro.adaptadores_exigidos}


@router.delete("/toolkits/{toolkit_id}", dependencies=[OperadorToken])
def excluir_toolkit(toolkit_id: int, sessao: Session = Depends(get_db)) -> dict[str, bool]:
    registro = sessao.get(ToolkitRecord, toolkit_id)
    if registro is None:
        raise HTTPException(status_code=404, detail="Toolkit inexistente")
    sessao.delete(registro)
    sessao.commit()
    return {"ok": True}


@router.put("/toolkits/{toolkit_id}", dependencies=[OperadorToken])
def atualizar_toolkit(
    toolkit_id: int, dados: ToolkitUpdate, sessao: Session = Depends(get_db)
) -> dict[str, Any]:
    registro = sessao.get(ToolkitRecord, toolkit_id)
    if registro is None:
        raise HTTPException(status_code=404, detail="Toolkit inexistente")
    campos = dados.model_fields_set
    if "nome" in campos and dados.nome is not None:
        duplicado = sessao.scalar(
            select(ToolkitRecord).where(
                ToolkitRecord.nome == dados.nome, ToolkitRecord.id != toolkit_id
            )
        )
        if duplicado:
            raise HTTPException(status_code=409, detail="Toolkit já existe")
        registro.nome = dados.nome
    if "descricao" in campos and dados.descricao is not None:
        registro.descricao = dados.descricao
    if "policy_padrao" in campos and dados.policy_padrao is not None:
        registro.policy_padrao = dados.policy_padrao
    if "adaptadores_exigidos" in campos and dados.adaptadores_exigidos is not None:
        registro.adaptadores_exigidos = dados.adaptadores_exigidos
    if "fontes" in campos and dados.fontes is not None:
        sessao.execute(toolkit_fonte.delete().where(toolkit_fonte.c.toolkit_id == toolkit_id))
        for item in dados.fontes:
            fonte_id = item.fonte_id
            if sessao.get(Fonte, fonte_id) is None:
                raise HTTPException(status_code=404, detail=f"Fonte {fonte_id} inexistente")
            sessao.execute(toolkit_fonte.insert().values(
                toolkit_id=toolkit_id, fonte_id=fonte_id,
                filtro_categorias=item.filtro_categorias,
            ))
    sessao.commit()
    return {"id": registro.id, "nome": registro.nome, "descricao": registro.descricao,
            "policy_padrao": registro.policy_padrao,
            "adaptadores_exigidos": registro.adaptadores_exigidos}


@router.get("/equipes/{equipe_id}/toolkits")
def toolkits_da_equipe(equipe_id: int, sessao: Session = Depends(get_db)) -> list[dict[str, Any]]:
    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise HTTPException(status_code=404, detail="Equipe inexistente")
    return [{"id": t.id, "nome": t.nome, "descricao": t.descricao} for t in equipe.toolkits]


@router.post("/equipes/{equipe_id}/toolkits", dependencies=[OperadorToken])
def associar_toolkits_equipe(
    equipe_id: int, dados: EquipeToolkitsUpdate, sessao: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise HTTPException(status_code=404, detail="Equipe inexistente")
    registros = list(sessao.scalars(
        select(ToolkitRecord).where(ToolkitRecord.id.in_(dados.toolkit_ids))
    )) if dados.toolkit_ids else []
    if len(registros) != len(dados.toolkit_ids):
        raise HTTPException(status_code=404, detail="Um ou mais toolkits não existem")
    existentes = {item.id for item in equipe.toolkits}
    equipe.toolkits.extend(item for item in registros if item.id not in existentes)
    sessao.commit()
    return [{"id": t.id, "nome": t.nome, "descricao": t.descricao} for t in equipe.toolkits]


@router.put("/equipes/{equipe_id}/toolkits", dependencies=[OperadorToken])
def substituir_toolkits_equipe(
    equipe_id: int, dados: EquipeToolkitsUpdate, sessao: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    equipe = sessao.get(Equipe, equipe_id)
    if equipe is None:
        raise HTTPException(status_code=404, detail="Equipe inexistente")
    registros = list(sessao.scalars(
        select(ToolkitRecord).where(ToolkitRecord.id.in_(dados.toolkit_ids))
    )) if dados.toolkit_ids else []
    if len(registros) != len(dados.toolkit_ids):
        raise HTTPException(status_code=404, detail="Um ou mais toolkits não existem")
    equipe.toolkits = registros
    sessao.commit()
    return [{"id": t.id, "nome": t.nome, "descricao": t.descricao} for t in equipe.toolkits]


@router.get("/equipes/{equipe_id}/composicao")
def composicao_equipe(equipe_id: int, sessao: Session = Depends(get_db)) -> dict[str, Any]:
    from langchain_seif.services.composicao_toolkits import compor_equipe

    try:
        return compor_equipe(sessao, equipe_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

# ---------------------------------------------------------------------------
# Views do projeto (seif.view.v1)
# ---------------------------------------------------------------------------


class ViewEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manifesto: dict[str, Any]
    digest_esperado: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")


def _ref_do_projeto_aberto(raiz: Any) -> str:
    """O mesmo ``project.ref`` que o descritor v2 expõe em ``projeto.ref``."""
    from langchain_seif import views as servico_views
    from langchain_seif.projects import _carregar_manifesto

    try:
        nome = _carregar_manifesto(raiz / "projeto.yaml").get("nome")
    except (OSError, TypeError, ValueError) as exc:  # o descritor também recusa (503) com este manifesto
        raise HTTPException(
            status_code=503, detail={"erro": {"codigo": "configuracao_invalida", "mensagem": str(exc)}}
        ) from exc
    return servico_views.ref_do_projeto(nome, raiz)


@router.put("/projeto/views/{view_id}", dependencies=[OperadorEscrita])
def gravar_view(
    dados: ViewEntrada, view_id: str = Path(..., max_length=64), sessao: Session = Depends(get_db)
) -> dict[str, Any]:
    """Valida e grava ``views/<id>.view.yaml`` (``seif.view.v1``). Nunca aceita nada.

    O servidor valida com o schema vendorizado e as regras semânticas que não dependem do catálogo do player.
    Uma view que declara exposição de evidências é arquivo de segurança: fica pendente até ``projeto aceitar``
    (a resposta traz ``aceite_pendente`` e o comando). A ``version`` não pode diminuir; ``digest_esperado`` é o
    digest da view como o cliente a leu (nulo: a view não existia). O tamanho (R2) é conferido antes de qualquer
    validação, e ``project.ref`` precisa ser o ``projeto.ref`` do descritor (422 ``PROJECT_REF`` se for outro).
    """
    from langchain_seif import views as servico_views
    from langchain_seif.aceites import arquivos_sem_aceite

    raiz = get_project_root()
    if raiz is None:
        raise HTTPException(status_code=404, detail="Nenhum projeto aberto.")
    try:
        resultado = servico_views.gravar_view(
            raiz, view_id, dados.manifesto, dados.digest_esperado, project_ref=_ref_do_projeto_aberto(raiz))
    except servico_views.ViewInvalida as exc:
        raise HTTPException(status_code=422, detail={"erro": {
            "codigo": "view_invalida", "mensagem": str(exc), "violacoes": exc.violacoes}}) from exc
    except servico_views.ConflitoDeView as exc:
        raise HTTPException(status_code=409, detail={"erro": {"codigo": "conflito", "mensagem": str(exc)}}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"erro": {"codigo": "view_invalida", "mensagem": str(exc)}}) from exc
    from langchain_seif.config import pasta_estado

    AuditoriaArquivo(pasta_estado(raiz) / "auditoria.jsonl").registrar(
        "view.gravada", view=view_id, digest=resultado["digest"], digest_anterior=resultado["digest_anterior"],
        versao=resultado["versao"])
    pendente = resultado["arquivo"] in arquivos_sem_aceite(raiz, sessao)
    return {**resultado, "aceite_pendente": pendente,
            "comando_de_aceite": (f'langchain-seif projeto aceitar --arquivo {resultado["arquivo"]} --motivo "<motivo>"'
                                  if pendente else None)}


# ---------------------------------------------------------------------------
# Limites de paginação
# ---------------------------------------------------------------------------

LIMIT_PADRAO = 50
LIMIT_MAXIMO = 200


def _limite(limit: int | None = None) -> int:
    if limit is None:
        return LIMIT_PADRAO
    return max(1, min(limit, LIMIT_MAXIMO))


# ---------------------------------------------------------------------------
# Categorias
# ---------------------------------------------------------------------------


@router.get("/categorias", response_model=ListaPaginada[CategoriaRead])
def listar_categorias(
    sessao: Session = Depends(get_db),
    super_grupo: str | None = Query(default=None, description="Filtrar por 'cli' ou 'mcp'"),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = catalogo.listar_categorias(
        sessao, super_grupo=super_grupo, limit=limit, offset=offset
    )
    total = catalogo.contar_categorias(sessao, super_grupo=super_grupo)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/categorias", response_model=CategoriaRead, status_code=201, dependencies=[OperadorEscrita])
def criar_categoria(
    dados: CategoriaCreate, sessao: Session = Depends(get_db)
) -> CategoriaRead:
    return catalogo.criar_categoria(
        sessao, nome=dados.nome, super_grupo=dados.super_grupo, cor=dados.cor
    )


# ---------------------------------------------------------------------------
# Sub-grupos
# ---------------------------------------------------------------------------


@router.get("/subgrupos", response_model=ListaPaginada[SubGrupoRead])
def listar_subgrupos(
    sessao: Session = Depends(get_db),
    categoria_id: int | None = Query(default=None, description="Filtrar por categoria"),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = catalogo.listar_subgrupos(
        sessao, categoria_id=categoria_id, limit=limit, offset=offset
    )
    total = catalogo.contar_subgrupos(sessao, categoria_id=categoria_id)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/subgrupos", response_model=SubGrupoRead, status_code=201, dependencies=[OperadorEscrita])
def criar_subgrupo(
    dados: SubGrupoCreate, sessao: Session = Depends(get_db)
) -> SubGrupoRead:
    return catalogo.criar_subgrupo(
        sessao, nome=dados.nome, categoria_id=dados.categoria_id
    )


# ---------------------------------------------------------------------------
# Comandos
# ---------------------------------------------------------------------------


@router.get("/comandos", response_model=ListaPaginada[ComandoRead])
def listar_comandos(
    sessao: Session = Depends(get_db),
    categoria_id: int | None = Query(default=None),
    sub_grupo_id: int | None = Query(default=None),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = catalogo.listar_comandos(
        sessao,
        categoria_id=categoria_id,
        sub_grupo_id=sub_grupo_id,
        limit=limit,
        offset=offset,
    )
    total = catalogo.contar_comandos(
        sessao, categoria_id=categoria_id, sub_grupo_id=sub_grupo_id
    )
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/comandos", response_model=ComandoRead, status_code=201, dependencies=[OperadorEscrita])
def criar_comando(
    dados: ComandoCreate, sessao: Session = Depends(get_db)
) -> ComandoRead:
    campos = dados.model_dump(exclude_unset=True)
    # Segurança: novos comandos sempre nascem em quarentena, não classificados e com aprovação humana
    campos["liberacao"] = "quarentena"
    campos["efeito_classificado"] = False
    campos["aprovacao"] = "humana"
    return catalogo.criar_comando(
        sessao,
        **campos,
    )


@router.get("/comandos/{comando_id}", response_model=ComandoRead)
def obter_comando(
    comando_id: int = Path(...), sessao: Session = Depends(get_db)
) -> ComandoRead:
    return catalogo.obter_comando(sessao, comando_id)


@router.get("/comandos/{comando_id}/langchain-tool", response_model=LangChainToolSchemaRead)
def obter_langchain_tool_comando(
    comando_id: int = Path(...), sessao: Session = Depends(get_db)
) -> dict[str, Any]:
    """Retorna o schema tipado LangChain (``name``, ``description``, ``args_schema``)."""
    comando = catalogo.obter_comando(sessao, comando_id)
    return langchain_tool_from_comando(comando)


@router.put("/comandos/{comando_id}", response_model=ComandoRead, dependencies=[OperadorEscrita])
def atualizar_comando(
    comando_id: int, dados: ComandoUpdate, sessao: Session = Depends(get_db)
) -> ComandoRead:
    campos = dados.model_dump(exclude_unset=True)
    # Segurança: PUT não permite alterar liberação/efeito_classificado/aprovacao (use PATCH)
    campos.pop("liberacao", None)
    campos.pop("efeito_classificado", None)
    campos.pop("aprovacao", None)
    atual = catalogo.obter_comando(sessao, comando_id)
    max_chamadas = campos.get("max_chamadas", atual.max_chamadas)
    max_thread = campos.get("max_chamadas_thread", atual.max_chamadas_thread)
    retry_max = campos.get("retry_max", atual.retry_max)
    efeito = campos.get("efeito", atual.efeito)
    if max_thread is not None and max_chamadas > max_thread:
        raise HTTPException(422, "max_chamadas não pode exceder max_chamadas_thread")
    if efeito == "write" and retry_max > 0:
        raise HTTPException(422, "retry_max deve ser 0 para efeito write")
    efeito_mudou = "efeito" in campos and campos["efeito"] != atual.efeito
    estava_liberado = atual.liberacao == "liberado"
    registrar = efeito_mudou and (estava_liberado or atual.efeito_classificado)
    if registrar:
        _exigir_aceites_em_dia(sessao)
    if efeito_mudou:
        # O efeito não muda em silêncio: a classificação some e o comando volta para a fila de
        # reclassificação (PATCH do operador). Sem classificação ele não fica liberado (regra 9).
        campos["efeito_classificado"] = False
        if estava_liberado:
            campos["liberacao"] = "quarentena"
    atualizado = catalogo.atualizar_comando(sessao, comando_id, **campos)
    if registrar:
        from langchain_seif.liberacoes import registrar_liberacao

        registrar_liberacao(
            atualizado, motivo="efeito alterado por PUT: reclassificar antes de liberar", quem="operador",
            sessao=sessao,
        )
    return atualizado


# ---------------------------------------------------------------------------
# Relações
# ---------------------------------------------------------------------------


@router.get("/relacoes", response_model=ListaPaginada[RelacaoRead])
def listar_relacoes(
    sessao: Session = Depends(get_db),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = catalogo.listar_relacoes(sessao, limit=limit, offset=offset)
    total = catalogo.contar_relacoes(sessao)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/relacoes", response_model=RelacaoRead, status_code=201, dependencies=[OperadorEscrita])
def criar_relacao(
    dados: RelacaoCreate, sessao: Session = Depends(get_db)
) -> RelacaoRead:
    return catalogo.criar_relacao(
        sessao,
        origem_id=dados.origem_id,
        destino_id=dados.destino_id,
        tipo=dados.tipo,
        label=dados.label,
    )


# ---------------------------------------------------------------------------
# Equipes
# ---------------------------------------------------------------------------


@router.get("/equipes", response_model=ListaPaginada[EquipeRead])
def listar_equipes(
    sessao: Session = Depends(get_db),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = catalogo.listar_equipes(sessao, limit=limit, offset=offset)
    total = catalogo.contar_equipes(sessao)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/equipes", response_model=EquipeRead, status_code=201, dependencies=[OperadorEscrita])
def criar_equipe(
    dados: EquipeCreate, sessao: Session = Depends(get_db)
) -> EquipeRead:
    campos = dados.model_dump(exclude_unset=True)
    return catalogo.criar_equipe(sessao, **campos)


@router.get("/equipes/{equipe_id}", response_model=EquipeRead)
def obter_equipe(
    equipe_id: int = Path(...), sessao: Session = Depends(get_db)
) -> EquipeRead:
    return catalogo.obter_equipe(sessao, equipe_id)


@router.put("/equipes/{equipe_id}", response_model=EquipeRead, dependencies=[OperadorEscrita])
def atualizar_equipe(
    equipe_id: int, dados: EquipeUpdate, sessao: Session = Depends(get_db)
) -> EquipeRead:
    campos = dados.model_dump(exclude_unset=True)
    return catalogo.atualizar_equipe(sessao, equipe_id, **campos)


@router.put("/equipes/{equipe_id}/comandos/{comando_id}", status_code=204, dependencies=[OperadorEscrita])
def associar_comando(
    equipe_id: int = Path(...),
    comando_id: int = Path(...),
    sessao: Session = Depends(get_db),
) -> None:
    catalogo.associar_comando_equipe(sessao, equipe_id, comando_id)


@router.delete("/equipes/{equipe_id}/comandos/{comando_id}", status_code=204, dependencies=[OperadorEscrita])
def desassociar_comando(
    equipe_id: int = Path(...),
    comando_id: int = Path(...),
    sessao: Session = Depends(get_db),
) -> None:
    catalogo.desassociar_comando_equipe(sessao, equipe_id, comando_id)


# ---------------------------------------------------------------------------
# Grupos personalizados
# ---------------------------------------------------------------------------


@router.get("/grupos", response_model=ListaPaginada[GrupoPersonalizadoRead])
def listar_grupos(
    sessao: Session = Depends(get_db),
    equipe_id: int | None = Query(default=None),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = catalogo.listar_grupos(
        sessao, equipe_id=equipe_id, limit=limit, offset=offset
    )
    total = catalogo.contar_grupos(sessao, equipe_id=equipe_id)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/grupos", response_model=GrupoPersonalizadoRead, status_code=201, dependencies=[OperadorEscrita])
def criar_grupo(
    dados: GrupoPersonalizadoCreate, sessao: Session = Depends(get_db)
) -> GrupoPersonalizadoRead:
    return catalogo.criar_grupo_personalizado(
        sessao, nome=dados.nome, equipe_id=dados.equipe_id, cor=dados.cor
    )


# ---------------------------------------------------------------------------
# Fontes (antiga Servidores MCP; S5.1)
# ---------------------------------------------------------------------------


@router.get("/fontes", response_model=ListaPaginada[FonteRead])
def listar_fontes(
    sessao: Session = Depends(get_db),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = catalogo.listar_fontes(sessao, limit=limit, offset=offset)
    total = catalogo.contar_fontes(sessao)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post(
    "/fontes",
    response_model=FonteRead,
    status_code=201,
    dependencies=[OperadorToken],
)
def criar_fonte(
    dados: FonteCreate, sessao: Session = Depends(get_db)
) -> FonteRead:
    """Cria uma fonte. Todas nascem em quarentena, confiança 'terceiro' e env_refs vazio.

    Exige token de operador (header X-Operator-Token). Alterar estado, confiança ou
    env_refs só pelo PATCH com token.
    """
    campos = dados.model_dump(exclude_unset=True)
    # Segurança: TODAS as fontes novas nascem em quarentena, 'terceiro' e sem env_refs;
    # só o PATCH com token de operador altera estado, confiança ou env_refs.
    campos["estado"] = "quarentena"
    campos["confianca"] = "terceiro"
    campos["env_refs"] = []
    return catalogo.criar_fonte(sessao, **campos)


@router.patch("/fontes/{fonte_id}", response_model=FonteRead, dependencies=[OperadorToken])
def atualizar_fonte(
    fonte_id: int = Path(...),
    dados: FonteUpdate = ...,
    sessao: Session = Depends(get_db),
) -> FonteRead:
    """Atualiza parcialmente uma fonte (ex: mudar estado, confiança ou env_refs).

    Exige token de operador (header X-Operator-Token).
    """
    campos = dados.model_dump(exclude_unset=True)
    if campos.get("env_refs") is not None:
        fonte = catalogo.obter_fonte(sessao, fonte_id)
        confianca = campos.get("confianca") or fonte.confianca
        if confianca != "proprio":
            proibidas = variaveis_sistema_proibidas()
            for var in campos["env_refs"]:
                if var in proibidas:
                    raise HTTPException(
                        status_code=422,
                        detail={"erro": {
                            "codigo": "validacao_invalida",
                            "mensagem": (
                                f"Variável do sistema '{var}' não é permitida em env_refs "
                                "de fonte terceira"
                            ),
                        }},
                    )
    return catalogo.atualizar_fonte(sessao, fonte_id, **campos)


@router.post(
    "/fontes/{fonte_id}/importar",
    response_model=ImportacaoFonteResult,
    dependencies=[OperadorToken],
)
def importar_fonte(
    fonte_id: int = Path(...),
    sessao: Session = Depends(get_db),
) -> dict[str, Any]:
    """Importa tools de uma fonte (MCP ou CLI declarativa) em quarentena e grava manifesto.

    Exige token de operador (header X-Operator-Token).
    """
    from langchain_seif.aceites import arquivos_pendentes, registrar_aceite
    from langchain_seif.projects import get_project_root

    raiz = get_project_root()
    if raiz is not None:
        if sessao.query(AceiteArquivo).count():
            pendentes = arquivos_pendentes(raiz, sessao)
        else:
            from langchain_seif.database import criar_sessao_local

            with criar_sessao_local()() as sessao_aceites:
                pendentes = arquivos_pendentes(raiz, sessao_aceites)
        if pendentes:
            raise HTTPException(
                status_code=409,
                detail={"mensagem": "Há arquivos pendentes de aceite.", "pendente_de_aceite": pendentes},
            )
    resultado = fontes.importar_fonte(sessao, fonte_id)
    if raiz is not None:
        diretorio = FilePath(resultado["manifesto_dir"])
        try:
            relativo = diretorio.resolve().relative_to(raiz.resolve()).as_posix()
        except ValueError:
            relativo = None
        if relativo is not None:
            registrar_aceite(
                raiz,
                [f"{relativo}/efeitos.yaml"],
                quem="operador",
                motivo="Manifesto conservador criado por importação autenticada.",
                sessao=sessao,
            )
    return resultado


# ---------------------------------------------------------------------------
# Comando: classificação de efeito e liberação (Regra 9)
# ---------------------------------------------------------------------------


def _exigir_aceites_em_dia(sessao: Session) -> None:
    """409 se há arquivo de segurança pendente de aceite ou ``liberacoes.yaml`` divergente.

    Quem grava ``liberacoes.yaml`` e o aceita não pode, ao mesmo tempo, aceitar sem querer uma edição
    externa que ninguém revisou.
    """
    from langchain_seif.aceites import arquivos_pendentes
    from langchain_seif.liberacoes import DigestLiberacoesDivergente, ler_liberacoes

    try:
        ler_liberacoes()
        raiz = get_project_root()
        pendentes = []
        if raiz is not None:
            if sessao.query(AceiteArquivo).count():
                pendentes = arquivos_pendentes(raiz, sessao)
            else:
                from langchain_seif.database import criar_sessao_local

                with criar_sessao_local()() as sessao_aceites:
                    pendentes = arquivos_pendentes(raiz, sessao_aceites)
        if pendentes:
            raise HTTPException(
                status_code=409,
                detail={
                    "mensagem": "Há arquivos de segurança pendentes de aceite local.",
                    "pendente_de_aceite": pendentes,
                },
            )
    except (DigestLiberacoesDivergente, TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.patch("/comandos/{comando_id}", response_model=ComandoRead, dependencies=[OperadorToken])
def classificar_comando(
    comando_id: int = Path(...),
    dados: ComandoClassificacaoUpdate = ...,
    sessao: Session = Depends(get_db),
) -> ComandoRead:
    """Classifica efeito e/ou muda liberação de um comando.

    Regra 9: só vai a 'liberado' com efeito_classificado=true.
    Exige token de operador (header X-Operator-Token).
    """
    campos = dados.model_dump(exclude_unset=True)
    catalogo.obter_comando(sessao, comando_id)
    altera_seguranca = any(
        campo in campos
        for campo in (
            "liberacao", "efeito_classificado", "efeito", "aprovacao", "saida_nao_confiavel"
        )
    )
    if altera_seguranca:
        from langchain_seif.liberacoes import registrar_liberacao

        _exigir_aceites_em_dia(sessao)
    atualizado = catalogo.classificar_comando(sessao, comando_id, **campos)
    if altera_seguranca:
        registrar_liberacao(
            atualizado,
            motivo=campos.get("motivo") or "",
            quem=campos.get("revisor") or "operador",
            sessao=sessao,
        )
    else:
        sessao.commit()
    return atualizado


# ---------------------------------------------------------------------------
# S5: Agentes, Objetivos, Capacidades, Invariantes e Projeções
# ---------------------------------------------------------------------------


@router.get("/agentes", response_model=ListaPaginada[AgenteRead])
def listar_agentes(
    sessao: Session = Depends(get_db),
    equipe_id: int | None = Query(default=None),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = composicao.listar_agentes(
        sessao, equipe_id=equipe_id, limit=limit, offset=offset
    )
    total = composicao.contar_agentes(sessao, equipe_id=equipe_id)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/agentes", response_model=AgenteRead, status_code=201, dependencies=[OperadorEscrita])
def criar_agente(
    dados: AgenteCreate, sessao: Session = Depends(get_db)
) -> AgenteRead:
    return composicao.criar_agente(sessao, **dados.model_dump(exclude_unset=True))


@router.get("/agentes/{agente_id}", response_model=AgenteRead)
def obter_agente(
    agente_id: int = Path(...), sessao: Session = Depends(get_db)
) -> AgenteRead:
    return composicao.obter_agente(sessao, agente_id)


@router.get("/liberacoes/resumo")
def resumo_liberacoes(sessao: Session = Depends(get_db)) -> dict[str, Any]:
    """Tools liberadas e quantas têm classificação herdada (``revisor: legado``), para o front."""
    from langchain_seif.liberacoes import resumo_classificacao

    raiz = get_project_root()
    if raiz is None:
        raise HTTPException(status_code=404, detail="Nenhum projeto aberto.")
    return resumo_classificacao(list(sessao.scalars(select(Comando))), raiz)


def get_provedores() -> Any:
    """Provedores de tool dos chats; ``None`` usa os padrões. Os testes a sobrescrevem."""
    return None


def get_model_factory() -> Any:
    """Fábrica de modelo dos chats; ``None`` usa ``LLM_*``. Os testes a sobrescrevem."""
    return None


@router.post("/chats", response_model=ChatRead, status_code=201, dependencies=[ConsumidorToken])
def criar_chat(
    dados: ChatCreate,
    sessao: Session = Depends(get_db),
    fabrica: Any = Depends(get_model_factory),
    provedores: Any = Depends(get_provedores),
) -> ChatRead:
    """Cria um chat; se algum agente der ``BLOCKED`` no preflight, 409 e nenhum chat existe."""
    try:
        chat = chats.criar_chat(
            sessao, dados.equipe_id, dados.objetivo, model_factory=fabrica, provedores=provedores
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except chats.ChatBloqueado as exc:
        # O consumidor vê só os códigos; o detalhe (tools, caminhos) é do operador, pelo
        # preflight do agente e pela auditoria.
        raise HTTPException(status_code=409, detail={"erro": {
            "codigo": "preflight_bloqueado", "mensagem": str(exc),
            "motivos": {str(i): sorted({str(a.get("codigo")) for a in achados})
                        for i, achados in exc.achados.items()},
        }}) from exc
    except chats.TransporteEmOutroProcesso as exc:
        raise HTTPException(status_code=409, detail={"erro": {
            "codigo": "transporte_em_outro_processo", "mensagem": str(exc),
        }}) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return ChatRead(
        id=chat.id, equipe_id=chat.equipe_id, objetivo=chat.objetivo, thread_id=chat.thread_id,
        snapshot_digest=chat.snapshot_digest, estado=chat.estado,
        agentes=[ca.agente_id for ca in chat.agentes],
    )


def _eventos(lista: list[Any]) -> EventosRead:
    return EventosRead(eventos=[ChatEventoRead(id=e.id, tipo=e.tipo, dados=e.dados) for e in lista])


def _executar_no_chat(funcao: Any) -> EventosRead:
    try:
        return _eventos(funcao())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except chats.AprovacaoPendente as exc:
        raise HTTPException(status_code=409, detail={"erro": {
            "codigo": "APROVACAO_PENDENTE", "mensagem": str(exc), "aprovacoes": exc.ids,
        }}) from exc
    except chats.DecisaoDeEscritaNegada as exc:
        raise HTTPException(status_code=403, detail={"erro": {
            "codigo": "PAPEL_INVALIDO", "mensagem": str(exc),
        }}) from exc
    except (chats.ChatOcupado, chats.SnapshotDivergente) as exc:
        raise HTTPException(status_code=409, detail={"erro": {
            "codigo": "chat_ocupado" if isinstance(exc, chats.ChatOcupado) else "snapshot_divergente",
            "mensagem": str(exc),
        }}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/chats/{chat_id}/mensagens", response_model=EventosRead, dependencies=[ConsumidorToken])
def enviar_mensagem(
    dados: MensagemCreate,
    chat_id: int = Path(...),
    sessao: Session = Depends(get_db),
    fabrica: Any = Depends(get_model_factory),
    provedores: Any = Depends(get_provedores),
) -> EventosRead:
    """Envia ``@consumer texto`` ao chat e devolve os eventos gerados (também em ``/eventos``)."""
    return _executar_no_chat(
        lambda: chats.enviar_mensagem(
            sessao, chat_id, dados.texto, model_factory=fabrica, provedores=provedores
        )
    )


@router.post("/chats/{chat_id}/retomar", response_model=EventosRead, dependencies=[ConsumidorToken])
def retomar_chat(
    dados: RetomadaCreate,
    chat_id: int = Path(...),
    sessao: Session = Depends(get_db),
    fabrica: Any = Depends(get_model_factory),
    provedores: Any = Depends(get_provedores),
) -> EventosRead:
    """Continua o chat: despacha as aprovações já decididas (escrita) ou responde ao passo humano.

    Quem decide a escrita é o aprovador, em ``POST /aprovacoes/{id}/decidir``; ``decisao``
    aqui recebe 403 ``PAPEL_INVALIDO``. Com aprovação pendente, 409 ``APROVACAO_PENDENTE``.
    """
    return _executar_no_chat(lambda: chats.retomar_chat(
        sessao, chat_id, decisao=dados.decisao, mensagem=dados.mensagem, resposta=dados.resposta,
        model_factory=fabrica, provedores=provedores,
    ))


@router.get("/chats/{chat_id}/eventos", dependencies=[ConsumidorToken])
def eventos_do_chat(
    request: Request,
    chat_id: int = Path(...),
    desde: int = Query(default=0, ge=0),
    aguardar: float = Query(default=0.0, ge=0.0, le=30.0),
    sessao: Session = Depends(get_db),
) -> StreamingResponse:
    """Server-Sent Events: os eventos após ``desde`` (ou ``Last-Event-ID``).

    Com ``aguardar``, espera até esse tempo por um evento novo antes de encerrar o fluxo.
    """
    import json as _json
    import time

    cabecalho = request.headers.get("last-event-id")
    inicio = int(cabecalho) if cabecalho and cabecalho.isdigit() else desde
    try:
        lista = chats.eventos_desde(sessao, chat_id, inicio)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    limite = time.monotonic() + aguardar
    while not lista and time.monotonic() < limite:
        time.sleep(0.25)
        sessao.expire_all()
        lista = chats.eventos_desde(sessao, chat_id, inicio)

    def gerar():
        for evento in lista:
            yield (f"id: {evento.id}\nevent: {evento.tipo}\n"
                   f"data: {_json.dumps(evento.dados, ensure_ascii=False)}\n\n")

    return StreamingResponse(gerar(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store"})


@router.post("/agentes/{agente_id}/preflight")
def preflight_agente(agente_id: int = Path(...), sessao: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return preflight.preflight(agente_id, sessao=sessao)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/agentes/{agente_id}/objetivos", response_model=ListaPaginada[ObjetivoRead]
)
def listar_objetivos(
    agente_id: int = Path(...),
    sessao: Session = Depends(get_db),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = composicao.listar_objetivos(
        sessao, agente_id=agente_id, limit=limit, offset=offset
    )
    total = composicao.contar_objetivos(sessao, agente_id=agente_id)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/agentes/{agente_id}/objetivos", response_model=ObjetivoRead, status_code=201, dependencies=[OperadorEscrita])
def criar_objetivo(
    agente_id: int = Path(...),
    dados: ObjetivoCreate = ...,
    sessao: Session = Depends(get_db),
) -> ObjetivoRead:
    return composicao.criar_objetivo(
        sessao, agente_id=agente_id, **dados.model_dump(exclude_unset=True)
    )


@router.get("/objetivos/{objetivo_id}/comandos", response_model=list[ObjetivoComandoRead])
def listar_comandos_objetivo(
    objetivo_id: int = Path(...), sessao: Session = Depends(get_db)
) -> list[Any]:
    return composicao.listar_comandos_objetivo(sessao, objetivo_id)


@router.post(
    "/objetivos/{objetivo_id}/comandos",
    response_model=ObjetivoComandoRead,
    status_code=201,
    dependencies=[OperadorEscrita],
)
def associar_comando_objetivo(
    objetivo_id: int = Path(...),
    dados: ObjetivoComandoCreate = ...,
    sessao: Session = Depends(get_db),
) -> ObjetivoComandoRead:
    return composicao.associar_comando_objetivo(
        sessao,
        objetivo_id,
        dados.comando_id,
        participacao=dados.participacao,
        obrigatorio=dados.obrigatorio,
    )


@router.get("/capacidades", response_model=ListaPaginada[CapacidadeRead])
def listar_capacidades(
    sessao: Session = Depends(get_db),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = composicao.listar_capacidades(sessao, limit=limit, offset=offset)
    total = composicao.contar_capacidades(sessao)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/capacidades", response_model=CapacidadeRead, status_code=201, dependencies=[OperadorEscrita])
def criar_capacidade(
    dados: CapacidadeCreate, sessao: Session = Depends(get_db)
) -> CapacidadeRead:
    return composicao.criar_capacidade(sessao, **dados.model_dump(exclude_unset=True))


@router.get(
    "/agentes/{agente_id}/capacidades", response_model=list[AgenteCapacidadeRead]
)
def listar_capacidades_agente(
    agente_id: int = Path(...), sessao: Session = Depends(get_db)
) -> list[Any]:
    return composicao.listar_capacidades_agente(sessao, agente_id)


@router.post(
    "/agentes/{agente_id}/capacidades",
    response_model=AgenteCapacidadeRead,
    status_code=201,
    dependencies=[OperadorEscrita],
)
def associar_capacidade_agente(
    agente_id: int = Path(...),
    dados: AgenteCapacidadeCreate = ...,
    sessao: Session = Depends(get_db),
) -> AgenteCapacidadeRead:
    return composicao.associar_capacidade_agente(
        sessao,
        agente_id,
        dados.capacidade_id,
        obrigatorio=dados.obrigatorio,
    )


@router.get("/invariantes", response_model=ListaPaginada[InvarianteRead])
def listar_invariantes(
    sessao: Session = Depends(get_db),
    limit: int = Query(default=LIMIT_PADRAO, ge=1, le=LIMIT_MAXIMO),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    itens = composicao.listar_invariantes(sessao, limit=limit, offset=offset)
    total = composicao.contar_invariantes(sessao)
    return {"itens": itens, **catalogo.paginar(total, limit, offset)}


@router.post("/invariantes", response_model=InvarianteRead, status_code=201, dependencies=[OperadorEscrita])
def criar_invariante(
    dados: InvarianteCreate, sessao: Session = Depends(get_db)
) -> InvarianteRead:
    return composicao.criar_invariante(sessao, **dados.model_dump(exclude_unset=True))


@router.get("/equipes/{equipe_id}/invariantes", response_model=list[InvarianteRead])
def listar_invariantes_equipe(
    equipe_id: int = Path(...), sessao: Session = Depends(get_db)
) -> list[Any]:
    return composicao.listar_invariantes_equipe(sessao, equipe_id)


@router.post(
    "/equipes/{equipe_id}/invariantes",
    response_model=EquipeInvarianteRead,
    status_code=201,
    dependencies=[OperadorEscrita],
)
def associar_invariante_equipe(
    equipe_id: int = Path(...),
    dados: EquipeInvarianteCreate = ...,
    sessao: Session = Depends(get_db),
) -> dict[str, int]:
    composicao.associar_invariante_equipe(sessao, equipe_id, dados.invariante_id)
    return {"equipe_id": equipe_id, "invariante_id": dados.invariante_id}


@router.get("/projecoes/{tipo}", response_model=ProjecaoRead)
def obter_projecao(
    tipo: str = Path(...),
    equipe_id: int | None = Query(default=None),
    agente_id: int | None = Query(default=None),
    objetivo_id: int | None = Query(default=None),
    sessao: Session = Depends(get_db),
) -> dict[str, Any]:
    """Projeção somente leitura do catálogo governado (catalogo, ferramentas_do_consumer, lacunas)."""
    return projecao.projetar_catalogo(
        sessao,
        tipo,
        equipe_id=equipe_id,
        agente_id=agente_id,
        objetivo_id=objetivo_id,
    )
