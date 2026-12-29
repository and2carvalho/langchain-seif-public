"""Provedor Python de tools: executa funções locais registradas por nome (S4)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from langchain_core.tools import BaseTool

from langchain_seif.schemas_tools import make_args_schema
from langchain_seif.tools.base import formatar_saida_tool, garantir_liberado
from langchain_seif.tools.execution import (
    ExecutionStructuredTool,
    executar_com_registro,
    schema_com_call_id,
)


class PythonToolProvider:
    """Constrói ``BaseTool`` a partir de funções Python registradas por nome."""

    def __init__(self, funcoes: dict[str, Callable[..., Any]] | None = None) -> None:
        self._funcoes: dict[str, Callable[..., Any]] = dict(funcoes or {})

    def registrar(self, nome: str, funcao: Callable[..., Any]) -> None:
        self._funcoes[nome] = funcao

    def _resolver_funcao(self, comando: Any) -> Callable[..., Any] | None:
        nome_tool = getattr(comando, "nome_tool", None)
        if nome_tool and nome_tool in self._funcoes:
            return self._funcoes[nome_tool]
        return self._funcoes.get(getattr(comando, "nome", ""))

    def healthcheck(self, comando: Any) -> bool:
        return (
            getattr(comando, "executor", None) == "python"
            and self._resolver_funcao(comando) is not None
        )

    def build_tool(self, comando: Any) -> BaseTool:
        garantir_liberado(comando)
        if getattr(comando, "executor", None) != "python":
            raise ValueError(
                f"PythonToolProvider requer executor='python', recebeu {comando.executor!r}"
            )
        fn = self._resolver_funcao(comando)
        if fn is None:
            nome = getattr(comando, "nome_tool", None) or comando.nome
            raise KeyError(f"Função Python não registrada para a tool '{nome}'.")

        input_schema = getattr(comando, "input_schema", None)
        args_schema = make_args_schema(comando)
        nome_tool = getattr(comando, "nome_tool", None) or comando.nome
        descricao = getattr(comando, "descricao", "") or comando.nome
        saida_nao_confiavel = bool(getattr(comando, "saida_nao_confiavel", False))

        def _executar_impl(input: str, flags: str = "") -> str:
            res = fn(input=input, flags=flags) if flags else fn(input)
            if isinstance(res, (dict, list)):
                texto = json.dumps(res, ensure_ascii=False)
            else:
                texto = "" if res is None else str(res)
            return formatar_saida_tool(texto, saida_nao_confiavel=saida_nao_confiavel)

        def _executar(
            input: str, flags: str = "", tool_call_id: str | None = None
        ) -> str:
            argumentos = {"input": input, "flags": flags}
            return executar_com_registro(
                comando,
                argumentos,
                lambda: _executar_impl(input, flags),
                call_id=tool_call_id,
            )

        def _executar_json(tool_call_id: str | None = None, **argumentos: Any) -> str:
            def _despachar() -> str:
                res = fn(**argumentos)
                if isinstance(res, (dict, list)):
                    texto = json.dumps(res, ensure_ascii=False)
                else:
                    texto = "" if res is None else str(res)
                return formatar_saida_tool(texto, saida_nao_confiavel=saida_nao_confiavel)

            return executar_com_registro(comando, argumentos, _despachar, call_id=tool_call_id)

        if input_schema:
            return ExecutionStructuredTool.from_function(
                func=_executar_json,
                name=nome_tool,
                description=descricao,
                args_schema=schema_com_call_id(input_schema),
            )

        return ExecutionStructuredTool.from_function(
            func=_executar,
            name=nome_tool,
            description=descricao,
            args_schema=schema_com_call_id(args_schema),
        )
