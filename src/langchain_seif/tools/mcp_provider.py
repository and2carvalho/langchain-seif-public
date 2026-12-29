"""Provedor MCP de tools: isola ``langchain.mcp.MCPAdapter`` atrás de ``ToolProvider`` (S4)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import warnings
from collections.abc import Coroutine
from typing import Any, TypeVar

from fastmcp import Client as FastMCPClient
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
from langchain_core.tools import BaseTool

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from langchain.mcp import MCPAdapter

from langchain_seif.config import (
    ambiente_seif,
    get_settings,
    validar_comando_fonte_permitido,
    variaveis_sistema_proibidas,
)
from langchain_seif.tools.base import formatar_saida_tool, garantir_liberado
from langchain_seif.tools.execution import (
    ExecutionStructuredTool,
    executar_com_registro,
    schema_com_call_id,
)

T = TypeVar("T")
logger = logging.getLogger(__name__)


class _LoopRunner:
    """Mantém um event loop dedicado para o ciclo de vida dos adaptadores MCP."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._fechado = False

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def run_sync(self, coro: Coroutine[Any, Any, T]) -> T:
        if self._fechado:
            raise RuntimeError("McpToolProvider já foi fechado.")
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result()

    async def run_async(self, coro: Coroutine[Any, Any, T]) -> T:
        if self._fechado:
            raise RuntimeError("McpToolProvider já foi fechado.")
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return await asyncio.wrap_future(fut)

    def stop(self) -> None:
        if self._fechado:
            return
        self._fechado = True
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=2.0)
        if not self._loop.is_closed():
            self._loop.close()


def _ambiente_fonte(fonte: Any) -> dict[str, str]:
    """Monta ambiente explícito e mínimo para fontes externas (mcp-stdio, http, cli).

    Repassa apenas ``SEIF_NODE``, ``PATH``, ``HOME``, variáveis listadas em
    ``fonte.env_refs`` (lidas somente de ``os.environ``, nunca de ``Settings``)
    e credenciais do engine somente se ``confianca == 'proprio'``.
    """
    incluir_engine = getattr(fonte, "confianca", "terceiro") == "proprio"
    if incluir_engine:
        env = ambiente_seif(incluir_token=True)
    else:
        settings = get_settings()
        env = {}
        for chave in ("PATH", "HOME"):
            valor = os.environ.get(chave, "")
            if valor:
                env[chave] = valor
        if settings.SEIF_NODE:
            env["SEIF_NODE"] = settings.SEIF_NODE

    if env.get("SEIF_NODE"):
        node_dir = os.path.dirname(env["SEIF_NODE"])
        if node_dir and node_dir not in env.get("PATH", ""):
            env["PATH"] = f"{node_dir}:{env.get('PATH', '')}"

    proibidas = variaveis_sistema_proibidas()
    for var in getattr(fonte, "env_refs", []) or []:
        if var in env:
            continue
        if not incluir_engine and var in proibidas:
            continue
        # Nunca lê segredos/campos de Settings aqui; apenas ambiente explícito permitido
        if var in ("OPERATOR_TOKEN", "LLM_API_KEY", "DATABASE_URL"):
            continue
        valor = os.environ.get(var)
        if valor:
            env[var] = valor

    return env


def construir_client_mcp(fonte: Any, *, keep_alive: bool = True) -> FastMCPClient[Any]:
    """Cria um ``fastmcp.Client`` para ``mcp-stdio`` ou ``mcp-http`` sem herdar o ambiente todo."""
    tipo = getattr(fonte, "tipo", None)
    transporte = getattr(fonte, "transporte", "http" if tipo == "mcp-http" else "stdio")
    if tipo == "mcp-stdio" or transporte == "stdio":
        binario = getattr(fonte, "binario", None) or getattr(fonte, "comando", None)
        args = list(getattr(fonte, "args", []) or [])
        validar_comando_fonte_permitido("mcp-stdio", binario, args)
        assert binario is not None
        env = _ambiente_fonte(fonte)
        return FastMCPClient(
            StdioTransport(command=binario, args=args, env=env, keep_alive=keep_alive)
        )
    if tipo == "mcp-http" or transporte == "http":
        url = getattr(fonte, "url", None)
        if not url:
            raise ValueError(
                f"Fonte MCP '{fonte.nome}' http não possui 'url' configurada."
            )
        headers: dict[str, str] = {}
        env = _ambiente_fonte(fonte)
        for var in getattr(fonte, "env_refs", []) or []:
            if var in env and "TOKEN" in var.upper():
                headers["Authorization"] = f"Bearer {env[var]}"
                break
        return FastMCPClient(StreamableHttpTransport(url=url, headers=headers or None))
    raise ValueError(f"Transporte/tipo MCP não suportado: tipo={tipo!r}, transporte={transporte!r}")


def listar_tools_fonte(fonte: Any) -> list[dict[str, Any]]:
    """Conecta à fonte MCP e retorna as tools com nome, descrição, esquema e anotações."""
    client = construir_client_mcp(fonte, keep_alive=False)

    async def _listar() -> list[dict[str, Any]]:
        async with client:
            tools = await client.list_tools(cache_mode="bypass")
            resultado: list[dict[str, Any]] = []
            for tool in tools:
                annotations = None
                if getattr(tool, "annotations", None) is not None:
                    annotations = tool.annotations.model_dump(exclude_none=True, by_alias=True)
                input_schema = (
                    getattr(tool, "input_schema", None)
                    or {"type": "object", "properties": {}}
                )
                resultado.append(
                    {
                        "name": tool.name,
                        "description": tool.description or "",
                        "inputSchema": input_schema,
                        "annotations": annotations,
                    }
                )
            return resultado

    runner = _LoopRunner()
    try:
        return runner.run_sync(_listar())
    finally:
        runner.stop()


def _serializar_resultado_mcp(resultado: Any) -> str:
    if isinstance(resultado, str):
        return resultado
    if isinstance(resultado, list):
        textos = [
            b["text"]
            for b in resultado
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
        ]
        if textos and len(textos) == len(resultado):
            return "\n".join(textos)
        return json.dumps(resultado, ensure_ascii=False)
    if isinstance(resultado, dict):
        return json.dumps(resultado, ensure_ascii=False)
    if isinstance(resultado, tuple) and len(resultado) >= 1:
        return _serializar_resultado_mcp(resultado[0])
    return "" if resultado is None else str(resultado)


class McpToolProvider:
    """Constrói ``BaseTool`` via ``langchain.mcp.MCPAdapter`` com cache e fechamento."""

    def __init__(self) -> None:
        self._runner: _LoopRunner | None = None
        self._adapters: dict[tuple[Any, ...], MCPAdapter] = {}
        self._tools_cache: dict[tuple[Any, ...], dict[str, BaseTool]] = {}

    def _obter_runner(self) -> _LoopRunner:
        if self._runner is None:
            self._runner = _LoopRunner()
        return self._runner

    @staticmethod
    def _chave_fonte(fonte: Any) -> tuple[Any, ...]:
        return (
            getattr(fonte, "id", id(fonte)),
            getattr(fonte, "nome", ""),
            getattr(fonte, "tipo", "mcp-stdio"),
            getattr(fonte, "transporte", "stdio"),
            getattr(fonte, "binario", None) or getattr(fonte, "comando", None),
            tuple(getattr(fonte, "args", []) or []),
            getattr(fonte, "url", None),
        )

    def _obter_tools_fonte(self, fonte: Any) -> dict[str, BaseTool]:
        chave = self._chave_fonte(fonte)
        if chave in self._tools_cache:
            return self._tools_cache[chave]

        client = construir_client_mcp(fonte, keep_alive=True)
        adapter = MCPAdapter(client)

        async def _carregar() -> list[BaseTool]:
            return await adapter.list_tools()

        tools = self._obter_runner().run_sync(_carregar())
        self._adapters[chave] = adapter
        mapa = {t.name: t for t in tools}
        self._tools_cache[chave] = mapa
        return mapa

    def healthcheck(self, comando: Any) -> bool:
        if getattr(comando, "executor", None) != "mcp":
            return False
        if getattr(comando, "liberacao", "quarentena") != "liberado":
            return False
        fonte = getattr(comando, "fonte", None)
        if fonte is None or getattr(fonte, "estado", "quarentena") != "liberado":
            return False
        if getattr(fonte, "tipo", None) == "mcp-stdio" or getattr(fonte, "transporte", "stdio") == "stdio":
            return bool(getattr(fonte, "binario", None) or getattr(fonte, "comando", None))
        return bool(getattr(fonte, "url", None))

    def build_tool(self, comando: Any) -> BaseTool:
        garantir_liberado(comando)
        if getattr(comando, "executor", None) != "mcp":
            raise ValueError(f"McpToolProvider requer executor='mcp', recebeu {comando.executor!r}")
        fonte = getattr(comando, "fonte", None)
        if fonte is None:
            raise ValueError(f"Comando MCP '{comando.nome}' sem fonte associada.")
        if getattr(fonte, "estado", "quarentena") != "liberado":
            raise PermissionError(
                f"Fonte '{fonte.nome}' não está liberada (estado={fonte.estado})."
            )

        nome_tool = getattr(comando, "nome_tool", None) or comando.nome
        tools_fonte = self._obter_tools_fonte(fonte)
        tool_remota = tools_fonte.get(nome_tool)
        if tool_remota is None:
            raise LookupError(
                f"Tool '{nome_tool}' não encontrada na fonte MCP '{fonte.nome}'."
            )

        saida_nao_confiavel = bool(getattr(comando, "saida_nao_confiavel", False))
        descricao = getattr(comando, "descricao", "") or tool_remota.description or nome_tool
        runner = self._obter_runner()
        timeout_s = max(0.1, float(getattr(comando, "timeout_ms", 5000)) / 1000)

        async def _invocar_no_runner(**kwargs: Any) -> str:
            res = await asyncio.wait_for(tool_remota.ainvoke(kwargs), timeout=timeout_s)
            return formatar_saida_tool(
                _serializar_resultado_mcp(res),
                saida_nao_confiavel=saida_nao_confiavel,
            )

        async def _arun_adaptado(tool_call_id: str | None = None, **kwargs: Any) -> str:
            return executar_com_registro(
                comando,
                kwargs,
                lambda: runner.run_sync(_invocar_no_runner(**kwargs)),
                call_id=tool_call_id,
            )

        def _run_adaptado(tool_call_id: str | None = None, **kwargs: Any) -> str:
            return executar_com_registro(
                comando,
                kwargs,
                lambda: runner.run_sync(_invocar_no_runner(**kwargs)),
                call_id=tool_call_id,
            )

        return ExecutionStructuredTool(
            name=nome_tool,
            description=descricao,
            args_schema=schema_com_call_id(tool_remota.args_schema),
            func=_run_adaptado,
            coroutine=_arun_adaptado,
        )

    async def aclose(self) -> None:
        """Fecha todos os adaptadores MCP em cache."""
        adapters = list(self._adapters.values())
        self._adapters.clear()
        self._tools_cache.clear()
        if adapters and self._runner is not None:
            async def _fechar() -> None:
                for adapter in adapters:
                    try:
                        await adapter.__aexit__(None, None, None)
                    except (OSError, RuntimeError) as exc:
                        logger.warning("Erro ao fechar adaptador MCP: %s", exc)

            await self._runner.run_async(_fechar())
        if self._runner is not None:
            self._runner.stop()
            self._runner = None

    def close(self) -> None:
        """Versão síncrona de fechamento para shutdown."""
        adapters = list(self._adapters.values())
        self._adapters.clear()
        self._tools_cache.clear()
        if adapters and self._runner is not None:
            async def _fechar() -> None:
                for adapter in adapters:
                    try:
                        await adapter.__aexit__(None, None, None)
                    except (OSError, RuntimeError) as exc:
                        logger.warning("Erro ao fechar adaptador MCP: %s", exc)

            try:
                self._runner.run_sync(_fechar())
            except (OSError, RuntimeError) as exc:
                logger.warning("Erro ao encerrar runner MCP: %s", exc)
        if self._runner is not None:
            self._runner.stop()
            self._runner = None
