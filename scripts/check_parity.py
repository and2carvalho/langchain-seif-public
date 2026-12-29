"""Relatório de paridade entre o catálogo e o ``tools/list`` dos servidores MCP do SEIF (S10).

Compara as tools MCP do catálogo (``seed/seif/catalogo/mcp-*.json``, vindo do HTML) com a lista
real de ``seif mcp serve`` e ``seif ctx mcp``. Lista tools **novas** (no servidor, fora do
catálogo), **removidas** (no catálogo, fora do servidor), **mcp_only** (sem verbo CLI em
``cli_verbos.yaml``) e a deriva de descrição contra a última sonda (``mcp-tools.json``).
Referências: seif-cli#538 e #539.

Fontes da lista real:
- padrão (offline): a última sonda gravada em ``seed/seif/mcp-tools.json``;
- ``--vivo``: roda os servidores com o handshake de ``scripts/probe_mcp.py`` numa área
  descartável em ``/tmp``, com ``HOME`` e ``SEIF_HOME`` isolados. Se o ``seif``
  faltar ou um servidor não responder, cai para a sonda gravada e registra o motivo.

Nunca usa ``seif ctx ... --help`` nem ``seif ctx init`` (incidente #537). Termina com 0 e
grava ``docs/relatorio-paridade.md`` (ou ``--saida``).

Uso:
    uv run python -m scripts.check_parity [--vivo] [--saida docs/relatorio-paridade.md]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from langchain_seif.catalog_sync import semente_seif

RAIZ = Path(__file__).resolve().parents[1]
# Seed real (LANGCHAIN_SEIF_SEED_SEIF) quando houver; senão, o mínimo do pacote.
SEED = semente_seif()
SAIDA_PADRAO = RAIZ / "docs" / "relatorio-paridade.md"
SERVIDORES: list[tuple[str, list[str]]] = [
    ("seif", ["seif", "mcp", "serve"]),
    ("seif-context", ["seif", "ctx", "mcp", "--project", "context"]),
]


def tools_do_catalogo(seed: Path = SEED) -> dict[str, dict[str, Any]]:
    tools: dict[str, dict[str, Any]] = {}
    for arquivo in sorted((seed / "catalogo").glob("mcp-*.json")):
        for no in json.loads(arquivo.read_text(encoding="utf-8")).get("NOS", []):
            if no.get("tipo") == "tool" and no.get("super") == "mcp":
                tools[str(no.get("label") or no["id"])] = {"categoria": arquivo.stem, "desc": no.get("desc", "")}
    return tools


def verbos_cli(seed: Path = SEED) -> dict[str, str | None]:
    dados = yaml.safe_load((seed / "cli_verbos.yaml").read_text(encoding="utf-8")) or {}
    return dict(dados.get("cli_verbos") or {})


def sonda_gravada(seed: Path = SEED) -> list[dict[str, Any]]:
    return json.loads((seed / "mcp-tools.json").read_text(encoding="utf-8"))


def sonda_viva(
    servidores: list[tuple[str, list[str]]] = SERVIDORES,
    listar: Callable[..., list[dict[str, Any]]] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Roda cada servidor numa área descartável com HOME e SEIF_HOME isolados."""
    if listar is None:
        if str(RAIZ) not in sys.path:
            sys.path.insert(0, str(RAIZ))  # rodado como "python scripts/check_parity.py"
        from scripts.probe_mcp import _rpc_list_tools as listar
    avisos: list[str] = []
    tools: list[dict[str, Any]] = []
    if shutil.which(servidores[0][1][0]) is None:
        return [], [f"binário '{servidores[0][1][0]}' fora do PATH"]
    with tempfile.TemporaryDirectory(prefix="paridade-seif-") as area:
        casa = Path(area) / "home"
        casa.mkdir()
        (Path(area) / "context").mkdir()
        anterior = {k: os.environ.get(k) for k in ("HOME", "SEIF_HOME")}
        cwd = Path.cwd()
        os.environ["HOME"] = str(casa)
        os.environ["SEIF_HOME"] = str(casa / ".seif")
        os.chdir(area)
        try:
            for servidor, comando in servidores:
                encontradas = listar(comando, incluir_token=False)
                if not encontradas:
                    avisos.append(f"{servidor}: sem resposta de tools/list")
                tools += [{**t, "servidor": servidor} for t in encontradas]
        finally:
            os.chdir(cwd)
            for chave, valor in anterior.items():
                if valor is None:
                    os.environ.pop(chave, None)
                else:
                    os.environ[chave] = valor
    return tools, avisos


def comparar(
    catalogo: dict[str, dict[str, Any]], reais: list[dict[str, Any]], verbos: dict[str, str | None],
    referencia: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    por_nome = {str(t["name"]): t for t in reais}
    por_servidor: dict[str, int] = {}
    for tool in reais:
        por_servidor[tool.get("servidor", "?")] = por_servidor.get(tool.get("servidor", "?"), 0) + 1
    anteriores = {str(t["name"]): t for t in referencia or []}
    deriva = sorted(
        nome for nome, tool in por_nome.items()
        if nome in anteriores and (tool.get("description") or "") != (anteriores[nome].get("description") or "")
    )
    return {
        "catalogo": len(catalogo), "reais": len(por_nome), "por_servidor": dict(sorted(por_servidor.items())),
        "novas": sorted((n, por_nome[n].get("servidor", "?")) for n in set(por_nome) - set(catalogo)),
        "removidas": sorted(set(catalogo) - set(por_nome)),
        "mcp_only": sorted(n for n in set(catalogo) | set(por_nome) if n in verbos and verbos[n] is None),
        "sem_verbo_mapeado": sorted(n for n in set(por_nome) if n not in verbos),
        "deriva_descricao": deriva,
    }


def relatorio(resultado: dict[str, Any], *, origem: str, avisos: list[str]) -> str:
    linhas = [
        "# Relatório de paridade do catálogo MCP",
        "",
        "Gerado por `scripts/check_parity.py` (S10); não editar à mão.",
        "",
        f"- Gerado em: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- Lista real: {origem}",
        f"- Tools no catálogo (HTML): {resultado['catalogo']}",
        (f"- Tools nos servidores: {resultado['reais']} "
        f"({', '.join(f'{s}: {n}' for s, n in resultado['por_servidor'].items()) or 'nenhuma'})"),
        "",
    ]
    if avisos:
        linhas += ["## Avisos", "", *[f"- {a}" for a in avisos], ""]
    secoes = (
        ("Novas (no servidor, fora do catálogo)", [f"`{n}` ({s})" for n, s in resultado["novas"]]),
        ("Removidas (no catálogo, fora do servidor)", [f"`{n}`" for n in resultado["removidas"]]),
        ("mcp_only (sem verbo CLI; seif-cli#538)", [f"`{n}`" for n in resultado["mcp_only"]]),
        ("Sem verbo mapeado em `cli_verbos.yaml` (seif-cli#539)",
         [f"`{n}`" for n in resultado["sem_verbo_mapeado"]]),
        ("Deriva de descrição contra a última sonda", [f"`{n}`" for n in resultado["deriva_descricao"]]),
    )
    for titulo, itens in secoes:
        linhas += [f"## {titulo} ({len(itens)})", ""]
        linhas += [f"- {i}" for i in itens] if itens else ["Nenhuma."]
        linhas.append("")
    return "\n".join(linhas)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--vivo", action="store_true", help="Sonda os servidores reais em /tmp isolado")
    parser.add_argument("--saida", type=Path, default=SAIDA_PADRAO)
    argumentos = parser.parse_args(argv)

    gravada = sonda_gravada()
    avisos: list[str] = []
    origem = "última sonda gravada (`seed/seif/mcp-tools.json`)"
    reais = gravada
    if argumentos.vivo:
        vivas, avisos = sonda_viva()
        if vivas:
            reais, origem = vivas, "servidores reais (`seif mcp serve`, `seif ctx mcp`) em /tmp isolado"
        else:
            avisos.append("sonda viva indisponível; usada a sonda gravada")
    resultado = comparar(tools_do_catalogo(), reais, verbos_cli(), referencia=gravada)
    argumentos.saida.parent.mkdir(parents=True, exist_ok=True)
    argumentos.saida.write_text(relatorio(resultado, origem=origem, avisos=avisos), encoding="utf-8")
    print(f"Relatório em {argumentos.saida}: {len(resultado['novas'])} novas, "
          f"{len(resultado['removidas'])} removidas, {len(resultado['mcp_only'])} mcp_only")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
