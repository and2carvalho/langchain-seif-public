"""Registry de tools LangChain carregadas a partir do banco (S4)."""

from __future__ import annotations

from collections.abc import Mapping

from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from langchain_seif.models import Comando
from langchain_seif.services.catalogo import obter_equipe
from langchain_seif.tools.base import ToolProvider
from langchain_seif.tools.cli_provider import CliToolProvider, verbos_escrita_do_catalogo
from langchain_seif.tools.contexto_tool import funcoes_python_padrao
from langchain_seif.tools.mcp_provider import McpToolProvider
from langchain_seif.tools.python_provider import PythonToolProvider


def comando_pode_executar(comando: Comando) -> bool:
    """Retorna True apenas se a tool e sua fonte (quando vinculada) estiverem liberadas."""
    if comando.obsoleto or comando.liberacao != "liberado" or not comando.efeito_classificado:
        return False
    if comando.executor == "mcp":
        if comando.fonte is None or comando.fonte.estado != "liberado":
            return False
    elif (
        comando.executor == "cli"
        and comando.fonte is not None
        and comando.fonte.estado != "liberado"
    ):
        return False
    return True


def criar_provedores_padrao(sessao: Session | None = None) -> dict[str, ToolProvider]:
    """Cria o conjunto padrão de provedores (cli, mcp, python)."""
    verbos_escrita = verbos_escrita_do_catalogo(sessao) if sessao is not None else ()
    return {
        "cli": CliToolProvider(verbos_escrita=verbos_escrita),
        "mcp": McpToolProvider(),
        "python": PythonToolProvider(funcoes_python_padrao()),
    }


def construir_tool(
    comando: Comando,
    *,
    provedores: Mapping[str, ToolProvider] | None = None,
) -> BaseTool:
    """Constrói uma ``BaseTool`` para um comando liberado usando seu provedor."""
    if not comando_pode_executar(comando):
        raise PermissionError(
            f"Tool '{comando.nome_tool or comando.nome}' não está liberada para execução."
        )
    mapa = provedores if provedores is not None else criar_provedores_padrao()
    provedor = mapa.get(comando.executor)
    if provedor is None:
        raise ValueError(f"Provedor não registrado para executor={comando.executor!r}.")
    return provedor.build_tool(comando)


def tools_da_equipe(
    sessao: Session,
    equipe_id: int,
    *,
    provedores: Mapping[str, ToolProvider] | None = None,
) -> list[BaseTool]:
    """Carrega todas as ``BaseTool``s liberadas associadas a uma equipe.

    Tools em ``quarentena`` ou ``bloqueado``, sem ``efeito_classificado``, ou de
    servidor MCP não liberado são sempre omitidas.
    """
    equipe = obter_equipe(sessao, equipe_id)
    mapa = provedores if provedores is not None else criar_provedores_padrao(sessao)
    tools: list[BaseTool] = []
    for comando in equipe.comandos:
        if not comando_pode_executar(comando):
            continue
        tools.append(construir_tool(comando, provedores=mapa))
    return tools
