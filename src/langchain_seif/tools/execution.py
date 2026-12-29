"""Registro de intenção, deduplicação e envelope comum de execução."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from typing import Annotated, Any

from langchain_core.tools import InjectedToolCallId, StructuredTool
from pydantic import ConfigDict, create_model
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import object_session, sessionmaker

from langchain_seif.canonico import digest_json
from langchain_seif.database import criar_sessao_local
from langchain_seif.models import ChamadaTool


class ExecutionStructuredTool(StructuredTool):
    """StructuredTool que gera UUID para invocação direta, fora de ToolCall do grafo."""

    def _parse_input(self, tool_input: Any, tool_call_id: str | None) -> Any:
        return super()._parse_input(tool_input, tool_call_id or str(uuid.uuid4()))

    @classmethod
    def from_function(cls, **kwargs: Any) -> ExecutionStructuredTool:
        tool = StructuredTool.from_function(**kwargs)
        return cls(
            name=tool.name,
            description=tool.description,
            args_schema=tool.args_schema,
            func=tool.func,
            coroutine=tool.coroutine,
        )


def schema_com_call_id(schema: type | dict[str, Any]) -> type:
    """Acrescenta o campo de injeção oculto do LangChain ao schema de argumentos."""
    if isinstance(schema, dict):
        tipos = {"string": str, "integer": int, "number": float, "boolean": bool}
        fields: dict[str, Any] = {}
        for nome, prop in schema.get("properties", {}).items():
            tipo = tipos.get(prop.get("type"), Any)
            fields[nome] = (tipo, ... if nome in schema.get("required", []) else None)
        return create_model(
            "McpArgsComCallId",
            __config__=ConfigDict(extra="forbid"),
            **fields,
            tool_call_id=(Annotated[str | None, InjectedToolCallId], None),
        )
    return create_model(
        f"{schema.__name__}ComCallId",
        __base__=schema,
        tool_call_id=(Annotated[str | None, InjectedToolCallId], None),
    )


def _envelope(call_id: str, estado: str, resultado: str | None, retriavel: bool) -> str:
    return json.dumps(
        {"call_id": call_id, "estado": estado, "resultado": resultado, "retriavel": retriavel},
        ensure_ascii=False,
    )


def executar_com_registro(
    comando: Any,
    argumentos: dict[str, Any],
    despachar: Callable[[], str],
    *,
    call_id: str | None = None,
) -> str:
    """Persiste intenção antes do I/O e nunca repete IDs já registrados."""
    identificador = call_id or str(uuid.uuid4())
    registrar = getattr(comando, "idempotencia", "registro") == "registro"
    sessao_origem = object_session(comando)
    factory = (
        criar_sessao_local()
        if sessao_origem is None
        else sessionmaker(bind=sessao_origem.get_bind())
    )
    comando_id = getattr(comando, "id", None)

    if registrar and comando_id is not None:
        with factory() as sessao:
            existente = sessao.scalar(
                select(ChamadaTool).where(
                    ChamadaTool.comando_id == comando_id,
                    ChamadaTool.call_id == identificador,
                )
            )
            if existente:
                return _envelope(identificador, existente.estado, None, existente.estado == "falhou")
            sessao.add(
                ChamadaTool(
                    comando_id=comando_id,
                    call_id=identificador,
                    digest_args=digest_json(argumentos),
                    estado="pendente",
                )
            )
            try:
                sessao.commit()
            except IntegrityError:
                sessao.rollback()
                existente = sessao.scalar(
                    select(ChamadaTool).where(
                        ChamadaTool.comando_id == comando_id,
                        ChamadaTool.call_id == identificador,
                    )
                )
                return _envelope(
                    identificador,
                    existente.estado if existente else "pendente",
                    None,
                    False,
                )

    efeito = getattr(comando, "efeito", "read")
    tentativas = 1 + ((getattr(comando, "retry_max", 0) or 0) if efeito == "read" else 0)
    saida: str | None = None
    estado = "ok"
    retriavel = False
    for numero in range(tentativas):
        try:
            saida = despachar()
            estado, retriavel = "ok", False
            break
        except (TimeoutError, OSError):
            if efeito == "write":
                estado = "desconhecido"
                break
            estado, retriavel = "falhou", True
            if numero + 1 < tentativas:
                time.sleep(0.05)
                continue
            break
        except ValueError:
            raise
        except Exception:  # noqa: BLE001 - provedores externos têm exceções variadas
            estado, retriavel = "falhou", efeito == "read"
            if efeito == "read" and numero + 1 < tentativas:
                time.sleep(0.05)
                continue
            break

    if registrar and comando_id is not None:
        with factory() as sessao:
            registro = sessao.scalar(
                select(ChamadaTool).where(
                    ChamadaTool.comando_id == comando_id,
                    ChamadaTool.call_id == identificador,
                )
            )
            if registro:
                registro.estado = estado
                sessao.commit()
    return _envelope(identificador, estado, saida, retriavel)
