"""Provedor CLI de tools: executa verbos via ``subprocess.run(..., shell=False)`` (S4/S5.1)."""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool, ToolException
from sqlalchemy.orm import Session

from langchain_seif.config import ambiente_seif, get_settings, validar_comando_fonte_permitido
from langchain_seif.models import Comando
from langchain_seif.schemas_tools import make_args_schema, make_args_schema_from_json
from langchain_seif.tools.base import formatar_saida_tool, garantir_liberado
from langchain_seif.tools.execution import (
    ExecutionStructuredTool,
    executar_com_registro,
    schema_com_call_id,
)
from langchain_seif.tools.mcp_provider import _ambiente_fonte

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_FLAG_RE = re.compile(r"(?<!\S)(--?[a-zA-Z0-9][a-zA-Z0-9_-]*)")
_FLAGS_PROIBIDAS_GLOBAIS = frozenset({"--token", "--token-file", "--with-token"})


def verbos_escrita_do_catalogo(sessao: Session) -> frozenset[str]:
    """Deriva do catálogo os ``cli_verbo`` classificados como ``efeito='write'``."""
    linhas = (
        sessao.query(Comando.cli_verbo)
        .filter(Comando.efeito == "write", Comando.cli_verbo.isnot(None))
        .all()
    )
    return frozenset(verbo.strip() for (verbo,) in linhas if verbo and verbo.strip())


def extrair_flags_declaradas(flags_str: str) -> frozenset[str]:
    """Extrai nomes de flags declarados em ``comando.flags``."""
    if not flags_str:
        return frozenset()
    limpo = flags_str.replace(",", " ").replace(";", " ")
    return frozenset(_FLAG_RE.findall(limpo))


def flags_proibidas_para_fonte(fonte_id: str, fonte: Any = None) -> frozenset[str]:
    """Retorna o conjunto de flags proibidas para uma fonte CLI."""
    por_fonte = get_settings().FLAGS_PROIBIDAS_POR_FONTE.get(fonte_id, [])
    cfg = getattr(fonte, "config", None) or {}
    extras = cfg.get("flags_proibidas") or []
    return _FLAGS_PROIBIDAS_GLOBAIS | frozenset(por_fonte) | frozenset(extras)


def _validar_e_dividir(texto: str, campo: str) -> list[str]:
    if not texto:
        return []
    if _CTRL_RE.search(texto):
        raise ValueError(f"Caracteres de controle não permitidos em '{campo}'.")
    return shlex.split(texto)


def _validar_input_posicional(tokens_input: list[str]) -> None:
    for tok in tokens_input:
        if tok.startswith("-"):
            raise ValueError(
                f"Opção '{tok}' iniciada por '-' não é permitida em 'input'; "
                "use apenas argumentos posicionais."
            )


def _validar_flags_declaradas(
    tokens_flags: list[str],
    *,
    declaradas: frozenset[str],
    proibidas: frozenset[str],
) -> None:
    espera_valor = False
    for tok in tokens_flags:
        if tok.startswith("-"):
            nome_flag = tok.split("=", 1)[0]
            if nome_flag in proibidas:
                raise ValueError(
                    f"Flag proibida pela política da fonte em 'flags': '{nome_flag}'."
                )
            if nome_flag not in declaradas:
                raise ValueError(
                    f"Flag não declarada em comando.flags: '{nome_flag}'."
                )
            espera_valor = "=" not in tok
        else:
            if not espera_valor:
                raise ValueError(
                    f"Token posicional '{tok}' não é permitido em 'flags'."
                )
            espera_valor = False


def _eh_verbo_escrita(verbo: str, verbos_escrita: frozenset[str]) -> bool:
    if not verbos_escrita:
        return False
    normalizado = " ".join(verbo.strip().split())
    return any(
        normalizado == alvo or normalizado.startswith(f"{alvo} ")
        for alvo in verbos_escrita
    )


def _executar_subprocesso(
    *,
    binario: str,
    args_fonte: list[str],
    verbo_tokens: list[str],
    tokens_input: list[str],
    tokens_flags: list[str],
    suporta_json: bool,
    inserir_ddash: bool,
    proibidas: frozenset[str],
    env: dict[str, str],
    cwd: str | None,
    timeout_s: float,
    nome_tool: str,
    saida_nao_confiavel: bool,
) -> str:
    args: list[str] = [binario, *args_fonte, *verbo_tokens]
    if (
        suporta_json
        and "--json" not in tokens_flags
        and "--json" not in proibidas
    ):
        args.append("--json")
    args.extend(tokens_flags)
    if tokens_input:
        if inserir_ddash:
            args.append("--")
        args.extend(tokens_input)

    try:
        proc = subprocess.run(
            args,
            shell=False,
            timeout=timeout_s,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(
            f"Timeout ({timeout_s:.1f}s) ao executar '{nome_tool}'."
        ) from exc
    except OSError as exc:
        raise ToolException(
            f"Falha ao executar '{nome_tool}': {exc}"
        ) from exc

    if proc.returncode != 0:
        detalhe = (proc.stderr or proc.stdout or "").strip()
        raise ToolException(
            f"Comando '{nome_tool}' falhou (código {proc.returncode}): {detalhe[:500]}"
        )

    bruto = (proc.stdout or "").strip()
    if bruto:
        try:
            dado = json.loads(bruto)
            bruto = json.dumps(dado, ensure_ascii=False)
        except json.JSONDecodeError:
            pass

    return formatar_saida_tool(bruto, saida_nao_confiavel=saida_nao_confiavel)


class CliToolProvider:
    """Constrói ``BaseTool`` para comandos com ``executor='cli'``."""

    def __init__(
        self,
        *,
        verbos_escrita: Iterable[str] | None = None,
        fonte_id: str = "seif",
        inserir_fim_opcoes: bool = False,
    ) -> None:
        self._verbos_escrita = frozenset(verbos_escrita or ())
        self._fonte_id = fonte_id
        self._inserir_fim_opcoes = inserir_fim_opcoes

    def healthcheck(self, comando: Any) -> bool:
        if getattr(comando, "executor", None) != "cli":
            return False
        verbo = getattr(comando, "cli_verbo", None)
        if not verbo:
            return False
        fonte = getattr(comando, "fonte", None)
        if fonte is not None:
            if getattr(fonte, "estado", "quarentena") != "liberado":
                return False
            binario = getattr(fonte, "binario", None) or getattr(fonte, "comando", None)
            return bool(binario and shutil.which(str(binario)))
        settings = get_settings()
        return shutil.which(settings.SEIF_BIN) is not None

    def build_tool(self, comando: Any) -> BaseTool:
        garantir_liberado(comando)
        if getattr(comando, "executor", None) != "cli":
            raise ValueError(
                f"CliToolProvider requer executor='cli', recebeu {comando.executor!r}"
            )
        cli_verbo = getattr(comando, "cli_verbo", None)
        if not cli_verbo:
            raise ValueError(
                f"Comando '{comando.nome}' não possui cli_verbo definido."
            )

        fonte = getattr(comando, "fonte", None)
        if fonte is not None:
            if getattr(fonte, "estado", "quarentena") != "liberado":
                raise PermissionError(
                    f"Fonte '{fonte.nome}' não está liberada (estado={fonte.estado})."
                )
            binario_fonte = getattr(fonte, "binario", None) or getattr(fonte, "comando", None)
            args_fonte = list(getattr(fonte, "args", []) or [])
            validar_comando_fonte_permitido(
                getattr(fonte, "tipo", "cli"),
                binario_fonte,
                args_fonte,
                verbo=cli_verbo,
            )

        nome_tool = getattr(comando, "nome_tool", None) or comando.nome
        descricao = getattr(comando, "descricao", "") or comando.nome
        flags_str = getattr(comando, "flags", "") or ""
        flags_declaradas = extrair_flags_declaradas(flags_str)
        suporta_json = "--json" in flags_declaradas
        timeout_ms = getattr(comando, "timeout_ms", None)
        timeout_s = max(
            0.1, float(timeout_ms if timeout_ms is not None else 5000) / 1000.0
        )
        incluir_token = bool(getattr(comando, "engine", False))
        efeito = getattr(comando, "efeito", "read")
        saida_nao_confiavel = bool(getattr(comando, "saida_nao_confiavel", False))
        fonte_cmd = (
            getattr(fonte, "nome", None)
            if fonte is not None
            else (getattr(comando, "fonte_id", None) or self._fonte_id)
        )
        anotacoes = getattr(comando, "annotations", None) or {}
        inserir_ddash = bool(
            getattr(comando, "aceita_fim_opcoes", False)
            or (isinstance(anotacoes, dict) and anotacoes.get("aceita_fim_opcoes"))
            or self._inserir_fim_opcoes
        )
        verbo_tokens = shlex.split(cli_verbo)
        verbos_escrita = self._verbos_escrita
        input_schema = getattr(comando, "input_schema", None)

        def _resolver_execucao() -> tuple[str, list[str], dict[str, str], str | None, frozenset[str]]:
            settings = get_settings()
            proibidas = flags_proibidas_para_fonte(str(fonte_cmd), fonte)
            if fonte is not None:
                binario_exec = str(getattr(fonte, "binario", None) or getattr(fonte, "comando", None))
                args_base = [str(a) for a in (getattr(fonte, "args", []) or [])]
                validar_comando_fonte_permitido(
                    getattr(fonte, "tipo", "cli"),
                    binario_exec,
                    args_base,
                    verbo=cli_verbo,
                )
                eh_proprio = getattr(fonte, "confianca", "terceiro") == "proprio"
                env = (
                    ambiente_seif(incluir_token=incluir_token)
                    if eh_proprio
                    else _ambiente_fonte(fonte)
                )
                cwd = (
                    settings.SEIF_WORKSPACE
                    if eh_proprio and Path(settings.SEIF_WORKSPACE).is_dir()
                    else None
                )
                return binario_exec, args_base, env, cwd, proibidas

            env = ambiente_seif(incluir_token=incluir_token)
            cwd = (
                settings.SEIF_WORKSPACE
                if Path(settings.SEIF_WORKSPACE).is_dir()
                else None
            )
            return settings.SEIF_BIN, [], env, cwd, proibidas

        if input_schema:
            args_schema = make_args_schema_from_json(
                nome_tool, input_schema, flags_cmd=flags_str
            )

            def _executar_tipado_impl(**kwargs: Any) -> str:
                if _eh_verbo_escrita(cli_verbo, verbos_escrita) and efeito != "write":
                    raise ToolException(
                        f"Verbo de escrita do catálogo '{cli_verbo}' bloqueado: exige efeito='write'."
                    )
                binario_exec, args_base, env, cwd, proibidas = _resolver_execucao()
                tokens_input: list[str] = []
                tokens_flags: list[str] = []

                for chave, valor in kwargs.items():
                    if valor is None or valor == "":
                        continue
                    if isinstance(valor, str) and _CTRL_RE.search(valor):
                        raise ValueError(
                            f"Caracteres de controle não permitidos em '{chave}'."
                        )
                    if chave == "flags":
                        tokens_flags.extend(shlex.split(str(valor)))
                        continue
                    cand_hifen = f"--{chave.replace('_', '-')}"
                    cand_raw = f"--{chave}"
                    flag_mapeada = (
                        cand_hifen
                        if cand_hifen in flags_declaradas
                        else (cand_raw if cand_raw in flags_declaradas else None)
                    )
                    if flag_mapeada is not None:
                        if flag_mapeada in proibidas:
                            raise ValueError(
                                f"Flag proibida pela política da fonte: '{flag_mapeada}'."
                            )
                        if isinstance(valor, bool):
                            if valor:
                                tokens_flags.append(flag_mapeada)
                        else:
                            tokens_flags.extend([flag_mapeada, str(valor)])
                    else:
                        toks = (
                            shlex.split(str(valor))
                            if chave == "input"
                            else [str(valor)]
                        )
                        _validar_input_posicional(toks)
                        tokens_input.extend(toks)

                _validar_flags_declaradas(
                    tokens_flags, declaradas=flags_declaradas, proibidas=proibidas
                )
                return _executar_subprocesso(
                    binario=binario_exec,
                    args_fonte=args_base,
                    verbo_tokens=verbo_tokens,
                    tokens_input=tokens_input,
                    tokens_flags=tokens_flags,
                    suporta_json=suporta_json,
                    inserir_ddash=inserir_ddash,
                    proibidas=proibidas,
                    env=env,
                    cwd=cwd,
                    timeout_s=timeout_s,
                    nome_tool=nome_tool,
                    saida_nao_confiavel=saida_nao_confiavel,
                )

            def _executar_tipado(tool_call_id: str | None = None, **kwargs: Any) -> str:
                return executar_com_registro(
                    comando, kwargs, lambda: _executar_tipado_impl(**kwargs), call_id=tool_call_id
                )

            return ExecutionStructuredTool.from_function(
                func=_executar_tipado,
                name=nome_tool,
                description=descricao,
                args_schema=schema_com_call_id(args_schema),
            )

        args_schema = make_args_schema(comando)

        def _executar_impl(input: str, flags: str = "") -> str:
            if _eh_verbo_escrita(cli_verbo, verbos_escrita) and efeito != "write":
                raise ToolException(
                    f"Verbo de escrita do catálogo '{cli_verbo}' bloqueado: exige efeito='write'."
                )
            binario_exec, args_base, env, cwd, proibidas = _resolver_execucao()
            tokens_input = _validar_e_dividir(input, "input")
            _validar_input_posicional(tokens_input)

            tokens_flags = _validar_e_dividir(flags, "flags")
            _validar_flags_declaradas(
                tokens_flags, declaradas=flags_declaradas, proibidas=proibidas
            )

            return _executar_subprocesso(
                binario=binario_exec,
                args_fonte=args_base,
                verbo_tokens=verbo_tokens,
                tokens_input=tokens_input,
                tokens_flags=tokens_flags,
                suporta_json=suporta_json,
                inserir_ddash=inserir_ddash,
                proibidas=proibidas,
                env=env,
                cwd=cwd,
                timeout_s=timeout_s,
                nome_tool=nome_tool,
                saida_nao_confiavel=saida_nao_confiavel,
            )

        def _executar(input: str, flags: str = "", tool_call_id: str | None = None) -> str:
            argumentos = {"input": input, "flags": flags}
            return executar_com_registro(
                comando, argumentos, lambda: _executar_impl(input, flags), call_id=tool_call_id
            )

        return ExecutionStructuredTool.from_function(
            func=_executar,
            name=nome_tool,
            description=descricao,
            args_schema=schema_com_call_id(args_schema),
        )
