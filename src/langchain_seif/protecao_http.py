"""Host e Origin da API REST (F1), no mesmo padrão do MCP por HTTP.

Sem isto, uma página web chega à API local por DNS rebinding (o navegador manda o ``Host`` do
atacante para ``127.0.0.1``). Regras, aplicadas a toda requisição HTTP:

- ``Host`` precisa ser um nome de loopback (``127.0.0.1``, ``localhost``, ``[::1]``) **com a porta
  do bind** (``API_PORTA``; ``servir`` a define). Com o servidor exposto (``--host`` fora do
  loopback) valem também os nomes de ``API_HOSTS_PERMITIDOS`` (``nome`` usa a porta do bind;
  ``nome:porta`` fixa a porta). Qualquer outro ``Host`` recebe 421.
- ``Origin`` presente precisa estar em ``API_ORIGENS_PERMITIDAS`` (vazia por padrão); senão 403.
  Requisição sem ``Origin`` (``curl``, cliente de servidor) passa por esta checagem.
- Não há CORS aberto. Só uma origem da lista recebe ``Access-Control-Allow-Origin`` (a própria
  origem, nunca ``*``, sem credenciais) e a resposta ao *preflight*. Lista vazia: nenhum cabeçalho CORS.

A autenticação por token continua valendo depois desta checagem; uma não substitui a outra.
"""

from __future__ import annotations

import json
from typing import Any

from langchain_seif.config import get_settings

HOSTS_DE_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
CABECALHOS_PERMITIDOS = "Content-Type, X-Operator-Token, X-Consumer-Token, X-Approver-Token, X-Observer-Token"
METODOS_PERMITIDOS = "GET, POST, PUT, PATCH, DELETE, OPTIONS"


def _separar_host(valor: str, porta_padrao: int | None) -> tuple[str, int | None] | None:
    """``(nome, porta)`` de um ``Host``/entrada da lista, ou ``None`` se malformado."""
    valor = valor.strip().lower()
    if not valor or any(c in valor for c in "/@ \\?#"):
        return None
    if valor.startswith("["):
        fim = valor.find("]")
        if fim == -1:
            return None
        nome, resto = valor[1:fim], valor[fim + 1:]
        if resto and not resto.startswith(":"):
            return None
        porta_texto = resto[1:]
    else:
        nome, _, porta_texto = valor.partition(":")
        if ":" in porta_texto:
            return None
    if not nome:
        return None
    if not porta_texto:
        return nome, porta_padrao
    if not porta_texto.isdigit() or not 1 <= int(porta_texto) <= 65535:
        return None
    return nome, int(porta_texto)


def host_permitido(host: str | None) -> bool:
    configuracao = get_settings()
    if not host:
        return False
    porta_do_bind = configuracao.API_PORTA
    # Sem porta no cabeçalho o navegador usa a do esquema: 80.
    recebido = _separar_host(host, 80)
    if recebido is None:
        return False
    nome, porta = recebido
    if nome in HOSTS_DE_LOOPBACK and porta == porta_do_bind:
        return True
    if configuracao.SERVIDOR_EXPOSTO:
        for entrada in configuracao.API_HOSTS_PERMITIDOS:
            permitido = _separar_host(entrada, porta_do_bind)
            if permitido is not None and permitido == (nome, porta):
                return True
    # O proxy do tailnet encaminha :8443 ao bind local :8000. A declaração do projeto
    # autoriza esse Host sem exigir que o processo escute fora do loopback.
    from langchain_seif.rede_confiavel import host_rede_permitido

    return bool(host_rede_permitido(host, 8443))


def origem_permitida(origem: str) -> bool:
    from langchain_seif.rede_confiavel import _origem_valida, declaracoes_rede

    normalizada = _origem_valida(origem)
    return normalizada is not None and normalizada in set(declaracoes_rede()["origens"])


def _cabecalhos(scope: dict[str, Any]) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}


async def _recusar(send: Any, status: int, codigo: str, mensagem: str) -> None:
    corpo = json.dumps({"erro": {"codigo": codigo, "mensagem": mensagem}}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(corpo)).encode())]})
    await send({"type": "http.response.body", "body": corpo})


class ProtecaoHostOrigem:
    """ASGI: valida ``Host`` e ``Origin`` antes de qualquer rota, inclusive documentação e ``static/``."""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cabecalhos = _cabecalhos(scope)
        if not host_permitido(cabecalhos.get("host")):
            await _recusar(send, 421, "host_invalido",
                           "Host fora do loopback com a porta do servidor (ou fora de API_HOSTS_PERMITIDOS)")
            return
        origem = cabecalhos.get("origin")
        if origem is None:
            await self.app(scope, receive, send)
            return
        if not origem_permitida(origem):
            await _recusar(send, 403, "origem_invalida", "Origin fora de API_ORIGENS_PERMITIDAS")
            return
        cors = [(b"access-control-allow-origin", origem.encode("latin-1")), (b"vary", b"Origin")]
        if scope["method"] == "OPTIONS" and "access-control-request-method" in cabecalhos:
            await send({"type": "http.response.start", "status": 204, "headers": [
                *cors, (b"access-control-allow-methods", METODOS_PERMITIDOS.encode()),
                (b"access-control-allow-headers", CABECALHOS_PERMITIDOS.encode()),
                (b"access-control-max-age", b"600"), (b"content-length", b"0")]})
            await send({"type": "http.response.body", "body": b""})
            return

        async def enviar(mensagem: dict[str, Any]) -> None:
            if mensagem["type"] == "http.response.start":
                mensagem = {**mensagem, "headers": [*mensagem.get("headers", []), *cors]}
            await send(mensagem)

        await self.app(scope, receive, enviar)
