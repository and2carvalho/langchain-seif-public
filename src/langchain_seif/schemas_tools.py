"""Geração e validação de esquemas Pydantic para tools LangChain/SEIF (S4)."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, create_model

_CHAVES_PROIBIDAS_SEIF = frozenset({"$ref", "$defs", "anyOf", "oneOf", "allOf", "pattern"})


class SchemaSeifError(ValueError):
    """Schema viola o subconjunto de JSON Schema aceito pelo SEIF."""


def _inspecionar_schema(no: Any, caminho: str, *, dentro_de_properties: bool = False) -> None:
    if isinstance(no, dict):
        for chave, valor in no.items():
            subcaminho = f"{caminho}.{chave}" if caminho else chave
            if not dentro_de_properties and chave in _CHAVES_PROIBIDAS_SEIF:
                raise SchemaSeifError(
                    f"Construção proibida no subconjunto SEIF em '{subcaminho}': '{chave}'"
                )
            _inspecionar_schema(
                valor,
                subcaminho,
                dentro_de_properties=(not dentro_de_properties and chave == "properties"),
            )
    elif isinstance(no, list):
        for idx, item in enumerate(no):
            _inspecionar_schema(item, f"{caminho}[{idx}]", dentro_de_properties=False)


def assert_seif_schema_subset(schema: dict[str, Any]) -> None:
    """Falha com ``SchemaSeifError`` se o JSON Schema usar construções proibidas pelo SEIF.

    Rejeita ``$ref``, ``$defs``, ``anyOf``, ``oneOf``, ``allOf`` e ``pattern``.
    """
    if not isinstance(schema, dict):
        raise SchemaSeifError("Schema deve ser um objeto JSON (dict).")
    _inspecionar_schema(schema, "")


def _nome_classe_seguro(nome: str) -> str:
    limpo = re.sub(r"[^a-zA-Z0-9_]", "_", nome).strip("_") or "Comando"
    if limpo[0].isdigit():
        limpo = f"Tool_{limpo}"
    return f"{limpo}Args"


def make_args_schema(comando: Any) -> type[BaseModel]:
    """Gera um BaseModel plano para um comando (sem Optional/uniões/modelos aninhados)."""
    nome_modelo = _nome_classe_seguro(getattr(comando, "nome_tool", None) or comando.nome)
    descricao_cmd = getattr(comando, "descricao", "") or comando.nome
    flags_cmd = getattr(comando, "flags", "") or ""
    desc_flags = (
        f"Flags opcionais (disponíveis: {flags_cmd})"
        if flags_cmd
        else "Flags adicionais para o comando"
    )
    return create_model(
        nome_modelo,
        __config__=ConfigDict(extra="forbid"),
        input=(str, Field(..., description=f"Argumentos para '{descricao_cmd}'")),
        flags=(str, Field(default="", description=desc_flags)),
    )


_TIPO_JSON_MAP: dict[str, type[Any]] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
}


def make_args_schema_from_json(
    nome_tool: str,
    input_schema: dict[str, Any],
    *,
    flags_cmd: str = "",
) -> type[BaseModel]:
    """Constrói um BaseModel plano (extra='forbid') a partir de um JSON Schema plano SEIF."""
    assert_seif_schema_subset(input_schema)
    nome_modelo = _nome_classe_seguro(nome_tool)
    props = input_schema.get("properties") or {}
    obrigatorios = set(input_schema.get("required") or [])
    campos: dict[str, tuple[Any, Any]] = {}
    for prop_nome, meta in props.items():
        if not isinstance(meta, dict):
            continue
        tipo_json = str(meta.get("type") or "string")
        if tipo_json not in _TIPO_JSON_MAP:
            raise SchemaSeifError(
                f"Tipo '{tipo_json}' na propriedade '{prop_nome}' não suportado no esquema plano."
            )
        py_tipo = _TIPO_JSON_MAP[tipo_json]
        desc = str(meta.get("description") or prop_nome)
        if prop_nome in obrigatorios:
            campos[prop_nome] = (py_tipo, Field(..., description=desc))
        else:
            default = meta.get("default")
            if default is None:
                default = (
                    ""
                    if py_tipo is str
                    else (0 if py_tipo in (int, float) else False)
                )
            campos[prop_nome] = (py_tipo, Field(default=default, description=desc))
    if not campos:
        desc_flags = (
            f"Flags opcionais (disponíveis: {flags_cmd})"
            if flags_cmd
            else "Flags adicionais para o comando"
        )
        campos["input"] = (
            str,
            Field(default="", description="Argumentos posicionais"),
        )
        campos["flags"] = (str, Field(default="", description=desc_flags))
    return create_model(nome_modelo, __config__=ConfigDict(extra="forbid"), **campos)


def schema_para_comando(comando: Any) -> dict[str, Any]:
    """Devolve o JSON Schema para a tool: ``inputSchema`` explícito ou esquema plano."""
    if getattr(comando, "input_schema", None):
        return dict(comando.input_schema)
    return make_args_schema(comando).model_json_schema()


def langchain_tool_from_comando(comando: Any) -> dict[str, Any]:
    """Retorna a representação ``{name, description, args_schema}`` para a API/registry."""
    return {
        "name": getattr(comando, "nome_tool", None) or comando.nome,
        "description": getattr(comando, "descricao", "") or "",
        "args_schema": schema_para_comando(comando),
    }
