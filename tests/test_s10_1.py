"""S10.1: MCP por HTTP com token, Host e Origin validados, e limite em
``executar_comando`` (por processo e por tool, com o chamador na auditoria)."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from helpers_agente import Cenario
from typer.testing import CliRunner

from langchain_seif import mcp_server
from langchain_seif.auditoria import AuditoriaArquivo
from langchain_seif.database import criar_sessao_local

OPERADOR, CONSUMIDOR = "op-s10-1", "co-s10-1"


@pytest.fixture
def cenario(projeto_isolado):
    with criar_sessao_local()() as s:
        c = Cenario(s, consumer="atendimento")
        c.tool("ler", efeito="read", aprovacao="nenhuma")
        c.tool("fora", efeito="read", aprovacao="nenhuma", no_objetivo=False)
        s.commit()
        ids = {n: cmd.id for n, cmd in c.comandos.items()}
        equipe_id = c.equipe.id
        provedores = c.provedores()
    # "fora" não pertence à equipe: tira a associação criada pelo Cenario.
    from langchain_seif.models import equipe_comando

    with criar_sessao_local()() as s:
        s.execute(equipe_comando.delete().where(equipe_comando.c.comando_id == ids["fora"]))
        s.commit()
    return {"c": c, "ids": ids, "equipe_id": equipe_id, "provedores": provedores}


@pytest.fixture
def tokens(monkeypatch):
    from langchain_seif.config import get_settings

    monkeypatch.setenv("OPERATOR_TOKEN", OPERADOR)
    monkeypatch.setenv("CONSUMER_TOKEN", CONSUMIDOR)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def chamar(servidor, nome, argumentos):
    async def _rodar():
        async with Client(servidor) as cliente:
            return await cliente.call_tool(nome, argumentos, raise_on_error=False)

    return asyncio.run(_rodar())


def auditoria(raiz):
    return AuditoriaArquivo(raiz / ".langchain-seif" / "auditoria.jsonl").ler()


# --------------------------------------------------------------------------- limite


def test_tres_chamadas_acima_do_limite_dao_limite_excedido(cenario, projeto_isolado):
    servidor = mcp_server.criar_servidor(provedores=cenario["provedores"], transporte="stdio")
    codigos = [chamar(servidor, "executar_comando", {"comando_id": cenario["ids"]["ler"], "input": {"input": "x"}})
               .structured_content.get("codigo") for _ in range(6)]
    assert codigos == [None, None, None, "LIMITE_EXCEDIDO", "LIMITE_EXCEDIDO", "LIMITE_EXCEDIDO"]
    assert cenario["c"].despachos["ler"] == 3
    eventos = [e for e in auditoria(projeto_isolado) if e["evento"] == "mcp.executar_comando"]
    assert {e["chamador"] for e in eventos} == {"stdio"}
    assert [e["codigo"] for e in eventos][-1] == "LIMITE_EXCEDIDO"


def test_limite_nunca_passa_o_max_chamadas_da_tool_e_equipe_restringe(cenario):
    with criar_sessao_local()() as s:
        from langchain_seif.models import Comando

        s.get(Comando, cenario["ids"]["ler"]).max_chamadas = 1
        s.commit()
    servidor = mcp_server.criar_servidor(provedores=cenario["provedores"], limite_por_tool=10,
                                         equipe_id=cenario["equipe_id"], transporte="stdio")
    argumentos = {"comando_id": cenario["ids"]["ler"], "input": {"input": "x"}}
    assert chamar(servidor, "executar_comando", argumentos).structured_content["ok"] is True
    assert chamar(servidor, "executar_comando", argumentos).structured_content["codigo"] == "LIMITE_EXCEDIDO"
    fora = chamar(servidor, "executar_comando", {"comando_id": cenario["ids"]["fora"], "input": {"input": "x"}})
    assert fora.structured_content["codigo"] == "FORA_DA_EQUIPE" and cenario["c"].despachos["fora"] == 0


# --------------------------------------------------------------------------- HTTP


def test_http_sem_token_configurado_nao_inicia(projeto_isolado, monkeypatch):
    from langchain_seif.config import get_settings

    iniciou = []
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: iniciou.append(1))
    for operador, consumidor in (("", ""), (OPERADOR, ""), ("igual", "igual")):
        monkeypatch.setenv("OPERATOR_TOKEN", operador)
        monkeypatch.setenv("CONSUMER_TOKEN", consumidor)
        get_settings.cache_clear()
        with pytest.raises(ValueError):
            mcp_server.servir(http=True)
        resultado = CliRunner().invoke(__import__("langchain_seif.cli", fromlist=["app"]).app,
                                       ["mcp", "serve", "--http"])
        assert resultado.exit_code != 0
    assert iniciou == []
    get_settings.cache_clear()


def _porta_livre() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def servidor_http(cenario, tokens):
    import uvicorn

    porta = _porta_livre()
    app = mcp_server.app_http(mcp_server.criar_servidor(provedores=cenario["provedores"], transporte="http"))
    servidor = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="warning"))
    linha = threading.Thread(target=servidor.run, daemon=True)
    linha.start()
    for _ in range(200):
        if servidor.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{porta}/mcp"
    servidor.should_exit = True
    linha.join(timeout=10)


INICIO = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "teste", "version": "1"}}}
CABECALHOS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def test_http_sem_token_ou_com_token_errado_da_401_e_nao_executa(servidor_http, cenario):
    chamada = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "executar_comando", "arguments": {"comando_id": cenario["ids"]["ler"], "input": {"input": "x"}}}}
    for extra in ({}, {"X-Consumer-Token": "errado"}, {"X-Operator-Token": CONSUMIDOR},
                  {"X-Consumer-Token": OPERADOR}):
        for corpo in (INICIO, chamada):
            resposta = httpx.post(servidor_http, json=corpo, headers={**CABECALHOS, **extra}, timeout=10)
            assert resposta.status_code == 401, (extra, resposta.text)
    assert cenario["c"].despachos["ler"] == 0


def test_http_recusa_host_e_origin_estranhos(servidor_http):
    host = httpx.post(servidor_http, json=INICIO, timeout=10,
                      headers={**CABECALHOS, "X-Consumer-Token": CONSUMIDOR, "Host": "atacante.example"})
    assert host.status_code in {401, 421} and host.status_code != 200
    host_ok_token = httpx.post(servidor_http, json=INICIO, timeout=10,
                               headers={**CABECALHOS, "X-Consumer-Token": CONSUMIDOR, "Host": "atacante.example:80"})
    assert host_ok_token.status_code == 421
    origem = httpx.post(servidor_http, json=INICIO, timeout=10, headers={
        **CABECALHOS, "X-Consumer-Token": CONSUMIDOR, "Origin": "https://atacante.example"})
    assert origem.status_code == 403


def test_http_com_token_executa_e_governanca_de_escrita_exige_operador(servidor_http, cenario, projeto_isolado):
    async def rodar(token: dict[str, str]):
        async with Client(StreamableHttpTransport(servidor_http, headers=token)) as cliente:
            nomes = {t.name for t in await cliente.list_tools()}
            executar = await cliente.call_tool(
                "executar_comando", {"comando_id": cenario["ids"]["ler"], "input": {"input": "x"}},
                raise_on_error=False)
            propor = await cliente.call_tool(
                "propor_classificacao", {"comando_id": cenario["ids"]["ler"], "efeito": "read"},
                raise_on_error=False)
            return nomes, executar, propor

    nomes, executar, propor = asyncio.run(rodar({"X-Consumer-Token": CONSUMIDOR}))
    assert nomes == mcp_server.FERRAMENTAS_PERMITIDAS
    assert executar.structured_content["ok"] is True and cenario["c"].despachos["ler"] == 1
    assert propor.is_error and "X-Operator-Token" in propor.content[0].text
    _, executar_op, propor_op = asyncio.run(rodar({"X-Operator-Token": OPERADOR}))
    assert executar_op.is_error and "X-Consumer-Token" in executar_op.content[0].text  # papéis separados
    assert cenario["c"].despachos["ler"] == 1
    assert not propor_op.is_error and propor_op.structured_content["aplicada"] is False
    eventos = auditoria(projeto_isolado)
    assert {e.get("chamador") for e in eventos if e["evento"] == "mcp.executar_comando"} == {"consumidor"}
    assert [e["chamador"] for e in eventos if e["evento"] == "mcp.proposta_classificacao"] == ["operador"]
    assert OPERADOR not in json.dumps(eventos) and CONSUMIDOR not in json.dumps(eventos)


# --------------------------------------------------------------------------- negar por padrão


def test_servidor_sem_transporte_declarado_nega_tools_com_papel(cenario):
    servidor = mcp_server.criar_servidor(provedores=cenario["provedores"])
    resultado = chamar(servidor, "executar_comando", {"comando_id": cenario["ids"]["ler"], "input": {"input": "x"}})
    assert resultado.is_error and cenario["c"].despachos.get("ler", 0) == 0
    governanca = chamar(servidor, "importar_fonte", {"fonte_id": 1})
    assert governanca.is_error and "X-Operator-Token" in str(governanca.content)


def test_servidor_http_fora_de_requisicao_http_nao_vira_stdio(cenario):
    servidor = mcp_server.criar_servidor(provedores=cenario["provedores"], transporte="http")
    resultado = chamar(servidor, "executar_comando", {"comando_id": cenario["ids"]["ler"], "input": {"input": "x"}})
    assert resultado.is_error and cenario["c"].despachos.get("ler", 0) == 0


def test_papel_da_chamada_sem_requisicao_so_e_stdio_quando_declarado():
    assert mcp_server.papel_da_chamada("stdio") == "stdio"
    assert mcp_server.papel_da_chamada() == "anonimo"
    assert mcp_server.papel_da_chamada("http") == "anonimo"


def test_app_http_recusa_servidor_sem_transporte_http(tokens):
    for transporte in (None, "stdio"):
        with pytest.raises(ValueError, match="transporte"):
            mcp_server.app_http(mcp_server.criar_servidor(transporte=transporte))
    with pytest.raises(ValueError):
        mcp_server.criar_servidor(transporte="websocket")
