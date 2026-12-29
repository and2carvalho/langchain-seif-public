"""Pedidos de mudança do daemon do SEIF (S8b): só com confirmação e razão, sempre auditados.

O framework (e o front) apenas *pede*: habilitar ou desabilitar uma capacidade do daemon.
Nada muda sem ``confirmado=True`` e uma razão; o pedido e o resultado vão à auditoria.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from langchain_seif.auditoria import Auditoria
from langchain_seif.seif_cli import SeifIndisponivel, executar_seif

CAPACIDADE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class PedidoInvalido(ValueError):
    pass


def pedir_mudanca_daemon(
    acao: Literal["enable", "disable"],
    capacidade: str,
    *,
    razao: str,
    confirmado: bool,
    auditoria: Auditoria,
) -> dict[str, Any]:
    if acao not in {"enable", "disable"}:
        raise PedidoInvalido("acao deve ser enable ou disable")
    if not CAPACIDADE_RE.match(capacidade):
        raise PedidoInvalido(f"capacidade inválida: {capacidade!r}")
    razao = (razao or "").strip()
    if not razao or len(razao) > 200:
        raise PedidoInvalido("razao obrigatória (até 200 caracteres)")
    if not confirmado:
        auditoria.registrar(
            "daemon.pedido", acao=acao, capacidade=capacidade, razao=razao, resultado="sem_confirmacao"
        )
        raise PedidoInvalido("a mudança do daemon exige confirmação explícita")
    argumentos = [capacidade]
    if acao == "disable":
        argumentos += ["--reason", razao]  # `enable` não aceita --reason; a razão fica na auditoria
    try:
        saida = executar_seif(["daemon", acao], argumentos)
    except SeifIndisponivel as exc:
        auditoria.registrar(
            "daemon.pedido", acao=acao, capacidade=capacidade, razao=razao, resultado="falhou"
        )
        raise PedidoInvalido(str(exc)) from exc
    auditoria.registrar("daemon.pedido", acao=acao, capacidade=capacidade, razao=razao, resultado="ok")
    return saida if isinstance(saida, dict) else {"resultado": saida}
