"""
scripts/probe_mcp.py

Sonda JSON-RPC por stdio dos servidores MCP do SEIF:

- `seif mcp serve`        -> 54 tools (servidor principal)
- `seif ctx mcp --project context` -> 8 tools (servidor de contexto)

Grava `src/langchain_seif/seed/seif/mcp-tools.json` com, para cada tool: `name`, `description`,
`inputSchema` e `servidor` ("seif" ou "seif-context").

Protocolo MCP stdio (handshake obrigatório, senão o servidor fecha a conexao
com "server is closing: EOF"):
  1. initialize        (id=1)  -> ler resposta
  2. notifications/initialized  (notificacao, sem id)
  3. tools/list        (id=2)  -> ler resposta com a lista de tools

O stdin permanece aberto ate receber a resposta de tools/list.

O env passado ao subprocesso e um ambiente PERMITIDO (PATH, HOME, SEIF_NODE,
SEIF_ENGINE_URL, SEIF_ENGINE_TOKEN, SEIF_WORKSPACE_ID) e nao todo o
ambiente do processo pai, para evitar vazar segredos a servidores de
terceiros. O token do engine so entra para servidores do tipo "proprio".

Nunca usa `seif ctx ... --help` (issue seif-cli#537).
Nunca registra o valor do token em log, journal nem trace.

Uso:
    SEIF_NODE=~/.nvm/versions/node/v24.22.3/bin/node \
      uv run python scripts/probe_mcp.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

TIMEOUT_S = 30.0  # um servidor que não responde é encerrado (readline não bloqueia para sempre)
def _saida() -> Path:
    """``mcp-tools.json`` do seed real (``LANGCHAIN_SEIF_SEED_SEIF``); nunca o seed mínimo do pacote."""
    from langchain_seif.catalog_sync import SEMENTE_PACOTE, semente_seif

    destino = semente_seif()
    if destino == SEMENTE_PACOTE:
        raise SystemExit("Defina LANGCHAIN_SEIF_SEED_SEIF: a sonda grava no seed real, não no mínimo do pacote.")
    return destino / "mcp-tools.json"

# Servidores MCP do SEIF a sondar.
SERVIDORES = [
    ("seif", ["seif", "mcp", "serve"]),
    ("seif-context", ["seif", "ctx", "mcp", "--project", "context"]),
]


def _ambiente_permitido(*, incluir_token: bool = False) -> dict[str, str]:
    """Monta o ambiente minimo para um subprocesso `seif`.

    Repassa somente PATH, HOME, SEIF_NODE e variáveis de conexão ao engine.
    Nunca repassa os.environ inteiro.
    """
    env: dict[str, str] = {}
    for chave in ("PATH", "HOME"):
        valor = os.environ.get(chave, "")
        if valor:
            env[chave] = valor
    seif_node = os.environ.get("SEIF_NODE")
    if seif_node:
        env["SEIF_NODE"] = seif_node
        # Garante que o node do seif esteja no PATH para servidores filhos.
        env["PATH"] = f"{os.path.dirname(seif_node)}:{env.get('PATH', '')}"
    env["SEIF_ENGINE_URL"] = os.environ.get("SEIF_ENGINE_URL", "https://api.seifprotocol.com")
    if os.environ.get("SEIF_WORKSPACE_ID"):
        env["SEIF_WORKSPACE_ID"] = os.environ["SEIF_WORKSPACE_ID"]
    if incluir_token and os.environ.get("SEIF_ENGINE_TOKEN"):
        # O valor do token entra no ambiente do filho apenas aqui. Nunca logar.
        env["SEIF_ENGINE_TOKEN"] = os.environ["SEIF_ENGINE_TOKEN"]
    return env


def _ler_linha(proc: subprocess.Popen) -> str | None:
    """Lê uma linha de JSON-RPC do stdout do subprocesso."""
    assert proc.stdout is not None
    linha = proc.stdout.readline()
    if not linha:
        return None
    return linha.strip()


def _enviar(proc: subprocess.Popen, mensagem: dict) -> None:
    """Envia uma mensagem JSON-RPC para o stdin do subprocesso."""
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(mensagem) + "\n")
    proc.stdin.flush()


def _rpc_list_tools(cmd: list[str], *, incluir_token: bool) -> list[dict]:
    """
    Executa `cmd` como servidor MCP stdio, faz o handshake completo
    (initialize + initialized + tools/list) e retorna a lista de tools.
    """
    env = _ambiente_permitido(incluir_token=incluir_token)

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
    except FileNotFoundError as exc:
        print(f"AVISO: não foi iniciar {' '.join(cmd)}: {exc}", file=sys.stderr)
        return []

    vigia = threading.Timer(TIMEOUT_S, proc.kill)
    vigia.daemon = True
    vigia.start()
    try:
        # 1. initialize
        _enviar(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "langchain-seif-probe", "version": "0.1.0"},
                },
            },
        )
        resp = _ler_linha(proc)
        if resp is None:
            stderr = proc.stderr.read() if proc.stderr else ""
            print(
                f"AVISO: {cmd[0]} nao respondeu initialize. "
                f"stderr={stderr.strip()[:200]}",
                file=sys.stderr,
            )
            return []
        try:
            init_resp = json.loads(resp)
        except json.JSONDecodeError:
            print(
                f"AVISO: resposta nao-JSON a initialize de {' '.join(cmd)}: "
                f"{resp[:200]}",
                file=sys.stderr,
            )
            return []
        if "error" in init_resp:
            print(
                f"AVISO: initialize falhou em {' '.join(cmd)}: "
                f"{init_resp['error']}",
                file=sys.stderr,
            )
            return []

        # 2. notifications/initialized (notificacao, sem id, nao espera resposta)
        _enviar(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})

        # 3. tools/list
        _enviar(
            proc,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        resp = _ler_linha(proc)
        if resp is None:
            stderr = proc.stderr.read() if proc.stderr else ""
            print(
                f"AVISO: {cmd[0]} nao respondeu tools/list. "
                f"stderr={stderr.strip()[:200]}",
                file=sys.stderr,
            )
            return []

        try:
            resposta = json.loads(resp)
        except json.JSONDecodeError:
            print(
                f"AVISO: resposta nao-JSON a tools/list de {' '.join(cmd)}: "
                f"{resp[:200]}",
                file=sys.stderr,
            )
            return []

        if "error" in resposta:
            print(
                f"AVISO: tools/list falhou em {' '.join(cmd)}: {resposta['error']}",
                file=sys.stderr,
            )
            return []

        return resposta.get("result", {}).get("tools", [])
    finally:
        vigia.cancel()
        # Fecha stdin para sinalizar fim; aguarda o processo encerrar.
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def main() -> int:
    todas: list[dict] = []
    for servidor, cmd in SERVIDORES:
        # O servidor principal (seif mcp serve) e "proprio": pode receber token.
        # O servidor de contexto (seif ctx mcp) nao precisa de token.
        incluir_token = servidor == "seif"
        tools = _rpc_list_tools(cmd, incluir_token=incluir_token)
        for t in tools:
            todas.append(
                {
                    "name": t.get("name"),
                    "description": t.get("description", ""),
                    "inputSchema": t.get("inputSchema", {}),
                    "servidor": servidor,
                }
            )
        print(f"{servidor}: {len(tools)} tools sondadas")

    OUT = _saida()
    OUT.write_text(json.dumps(todas, indent=2, ensure_ascii=False) + "\n")
    print(f"Gravado em {OUT} ({len(todas)} tools no total)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
