"""Ponto de entrada da API FastAPI.

Configura:
- ``lifespan`` que chama ``init_db()`` ao iniciar;
- ``ProtecaoHostOrigem``: Host só loopback com a porta do bind e Origin fora da lista é 403 (F1);
- roteadores da API REST (``langchain_seif.api``) e as leituras do projeto (``api_leitura``);
- ``StaticFiles`` servindo ``static/`` (usado no S9 pelo front mínimo);
- tratamento padronizado de erros (404, 409, 422).
"""

import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError

# Importa os modelos para registrar as tabelas no Base.metadata antes de
# criar o esquema no lifespan.
from langchain_seif.api import router as api_router
from langchain_seif.api_aprovacoes import router as api_aprovacoes_router
from langchain_seif.api_boot_chat import router as api_boot_chat_router
from langchain_seif.api_health import router as api_health_router
from langchain_seif.api_leitura import router as api_leitura_router
from langchain_seif.api_operador import router as api_operador_router
from langchain_seif.api_principais import router as api_principais_router
from langchain_seif.database import init_db
from langchain_seif.langchain_tools import criar_provedores_padrao
from langchain_seif.protecao_http import ProtecaoHostOrigem
from langchain_seif.rede_confiavel import rede_confiavel_publica
from langchain_seif.security import (
    protecao_servidor_exposto,
    validar_aprovadores_na_partida,
    verificar_token_operador,
)
from langchain_seif.services.catalogo import (
    ErroImportacaoFonte,
    NaoAutorizado,
    NaoEncontrado,
    ServicoError,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    validar_aprovadores_na_partida()
    provedores = criar_provedores_padrao()
    app.state.provedores = provedores
    try:
        yield
    finally:
        mcp = provedores.get("mcp")
        if mcp is not None and hasattr(mcp, "aclose"):
            await mcp.aclose()


app = FastAPI(
    title="SEIF Grafo Hierárquico — API REST",
    version="0.1.0",
    lifespan=lifespan,
    root_path=os.environ.get("LANGCHAIN_SEIF_ROOT_PATH", ""),
    description=(
        "API do langchain-seif: catálogo governado de tools (CLI, MCP e Python), equipes de "
        "agentes, chats e operação (quarentena, classificação, aceite local)."
    ),
)


@app.get("/api/rede-confiavel", tags=["rede confiável"])
def enderecos_rede_confiavel() -> dict[str, list[str]]:
    """Publica só endereços HTTPS declarados; não inclui tokens nem caminhos locais."""
    return rede_confiavel_publica()

# --- Documentação da API no modo exposto (K2) -------------------
ROTAS_DE_DOCUMENTACAO = ("/docs", "/redoc", "/openapi.json")


@app.middleware("http")
async def _proteger_documentacao(request: Request, call_next):
    """Com o servidor exposto, a documentação interativa só com o token de operador.

    No loopback segue aberta. O contrato público é o ``docs/openapi.json`` versionado.
    """
    from langchain_seif.config import get_settings

    caminho = request.url.path
    if get_settings().SERVIDOR_EXPOSTO and caminho.startswith(ROTAS_DE_DOCUMENTACAO):
        try:
            verificar_token_operador(request.headers.get("X-Operator-Token"))
        except NaoAutorizado as exc:
            return JSONResponse(status_code=401, content={
                "erro": {"codigo": "token_operador_invalido", "mensagem": str(exc)}
            })
        except HTTPException as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.detail)
    return await call_next(request)


# Host e Origin (F1): a mais externa das camadas, antes de qualquer rota, documentação ou static/.
app.add_middleware(ProtecaoHostOrigem)

# --- Roteadores da API ---------------------------------------------------
app.include_router(api_health_router, prefix="/api")
app.include_router(api_router, prefix="/api", dependencies=[Depends(protecao_servidor_exposto)])
app.include_router(api_leitura_router, prefix="/api", dependencies=[Depends(protecao_servidor_exposto)])
app.include_router(api_operador_router, prefix="/api")
app.include_router(api_principais_router, prefix="/api", dependencies=[Depends(protecao_servidor_exposto)])
app.include_router(api_aprovacoes_router, prefix="/api", dependencies=[Depends(protecao_servidor_exposto)])
app.include_router(api_boot_chat_router, prefix="/api", dependencies=[Depends(protecao_servidor_exposto)])

# --- Frontend estático (S9) ----------------------------------------------
if os.path.isdir("static"):
    app.mount("/", StaticFiles(directory="static", html=True), name="static")


# --- Tratamento padronizado de erros -------------------------------------


@app.exception_handler(NaoEncontrado)
async def _nao_encontrado(_request: Request, exc: NaoEncontrado):
    return JSONResponse(
        status_code=404,
        content={"erro": {"codigo": "recurso_nao_encontrado", "mensagem": str(exc)}},
    )


@app.exception_handler(NaoAutorizado)
async def _nao_autorizado(_request: Request, exc: NaoAutorizado):
    return JSONResponse(
        status_code=401,
        content={"erro": {"codigo": "token_operador_invalido", "mensagem": str(exc)}},
    )


@app.exception_handler(ServicoError)
async def _servico_error(_request: Request, exc: ServicoError):
    return JSONResponse(
        status_code=409,
        content={"erro": {"codigo": "conflito", "mensagem": str(exc)}},
    )


@app.exception_handler(ErroImportacaoFonte)
async def _erro_importacao_fonte(_request: Request, exc: ErroImportacaoFonte):
    return JSONResponse(
        status_code=502,
        content={"erro": {"codigo": "falha_importacao_fonte", "mensagem": str(exc)}},
    )


@app.exception_handler(PermissionError)
async def _permission_error(_request: Request, exc: PermissionError):
    return JSONResponse(
        status_code=403,
        content={"erro": {"codigo": "acesso_negado", "mensagem": str(exc)}},
    )


@app.exception_handler(HTTPException)
async def _http_exception(_request: Request, exc: HTTPException):
    if isinstance(exc.detail, dict) and "erro" in exc.detail:
        return JSONResponse(status_code=exc.status_code, content=exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        content={"erro": {"codigo": f"http_{exc.status_code}", "mensagem": str(exc.detail)}},
    )


@app.exception_handler(IntegrityError)
async def _integrity_error(_request: Request, exc: IntegrityError):
    return JSONResponse(
        status_code=409,
        content={
            "erro": {
                "codigo": "integridade_violada",
                "mensagem": "Violação de restrição de integridade do banco de dados.",
            }
        },
    )


@app.exception_handler(RequestValidationError)
async def _erro_validacao(_request: Request, exc: RequestValidationError):
    """Retorna erro de validacao (422) no padrao padronizado da API."""
    mensagens = []
    for erro in exc.errors():
        local = " -> ".join(str(loc) for loc in erro["loc"] if loc != "body")
        mensagens.append(f"{local}: {erro['msg']}")
    return JSONResponse(
        status_code=422,
        content={
            "erro": {
                "codigo": "validacao_invalida",
                "mensagem": "; ".join(mensagens) or str(exc),
            }
        },
    )
