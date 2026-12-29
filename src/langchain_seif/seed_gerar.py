"""Gera o seed completo do toolkit ``seif`` a partir do binário instalado (S13a).

O pacote leva só um seed mínimo (formato e exemplo). O catálogo completo vem do ambiente
de quem usa: os verbos do catálogo de capacidades embutido no binário (lido sem executá-lo,
como na deriva de verbos) e as tools de ``seif mcp serve`` e ``seif ctx mcp`` (``tools/list``).
O resultado vai para ``<projeto>/fontes/seif``; ``projeto reconstruir`` e ``projeto aceitar``
o aplicam, como qualquer mudança nos arquivos de segurança.

Sem uma base de classificações (``--base``, um seed com ``efeitos.yaml`` auditado), todo
verbo e toda tool nascem ``write`` com aprovação humana e em quarentena. Com a base, as
classificações são reaproveitadas pelo verbo normalizado (CLI) ou pelo nome (MCP).
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from langchain_seif.catalog_sync import SEMENTE_PACOTE
from langchain_seif.deriva_cli import catalogo_do_cli, commit_do_binario, normalizar_verbo

SERVIDORES_MCP = (("seif", ["mcp", "serve"]), ("seif-context", ["ctx", "mcp", "--project", "context"]))
PADROES = {
    "mcp": {"efeito": "write", "aprovacao": "humana", "motivo": "Escrita presumida até classificação explícita.",
            "revisor": "padrão", "data": None},
    "cli": {"efeito": "write", "aprovacao": "humana", "motivo": "Escrita presumida até classificação explícita.",
            "revisor": "padrão", "data": None},
}


class SeedIndisponivel(RuntimeError):
    pass


def _slug(texto: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", texto.lower()).strip("-") or "geral"


def _listar_mcp_padrao(servidor: str, args: list[str], *, timeout_s: float = 60.0) -> list[dict[str, Any]]:
    """``tools/list`` do servidor MCP do ``seif`` numa área descartável.

    ``HOME`` e ``SEIF_HOME`` apontam para uma pasta temporária e o diretório de trabalho é
    outra (com ``context/`` vazio para o ``seif ctx mcp``): o binário real nunca roda no
    ambiente do usuário.
    """
    import asyncio
    import os
    import tempfile

    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    from langchain_seif.config import get_settings, validar_comando_fonte_permitido

    configuracao = get_settings()
    validar_comando_fonte_permitido("mcp-stdio", "seif", args)
    with tempfile.TemporaryDirectory(prefix="seed-gerar-") as area:
        casa = Path(area) / "home"
        (casa / ".seif").mkdir(parents=True)
        (Path(area) / "context").mkdir()
        ambiente = {"PATH": os.environ.get("PATH", ""), "HOME": str(casa), "SEIF_HOME": str(casa / ".seif"),
                    "SEIF_NO_UPDATE_CHECK": "1", "CI": "1"}
        if configuracao.SEIF_NODE:
            ambiente["SEIF_NODE"] = configuracao.SEIF_NODE
        transporte = StdioTransport(command=configuracao.SEIF_BIN, args=args, env=ambiente, cwd=area,
                                    keep_alive=False)

        async def listar() -> list[dict[str, Any]]:
            async with Client(transporte) as cliente:
                return [t.model_dump(by_alias=True, exclude_none=True) for t in await cliente.list_tools()]

        return asyncio.run(asyncio.wait_for(listar(), timeout_s))


def _no(identificador: str, desc: str, flags: str, sub: list[dict], categoria: str, super_grupo: str,
        tipo: str) -> dict[str, Any]:
    return {"id": identificador, "label": identificador, "nivel": 4, "tipo": tipo, "desc": desc, "flags": flags,
            "sub": sub, "parent": categoria, "categoria": categoria, "subgrupo": None, "paid": False,
            "skeleton": False, "engine": False, "local": False, "super": super_grupo}


_COMMIT_NO_REVISOR = re.compile(r"seif-cli ([0-9a-f]{7,40})")


def commit_da_classificacao(item: dict[str, Any]) -> str | None:
    """Commit do seif-cli em que a classificação foi auditada (campo próprio ou o do revisor)."""
    if item.get("auditado_em_commit"):
        return str(item["auditado_em_commit"])
    achado = _COMMIT_NO_REVISOR.search(str(item.get("revisor") or ""))
    return achado.group(1) if achado else None


def _mesmo_commit(a: str | None, b: str | None) -> bool:
    return bool(a and b and (a.startswith(b) or b.startswith(a)))


def _classificacoes_da_base(
    base: Path | None, verbos: set[str], tools: set[str], commit_atual: str | None, aceitar_diferente: bool,
) -> tuple[dict, dict, list[str]]:
    """Classificações da base que valem para o binário atual.

    Uma classificação auditada em outro commit (ou sem commit conhecido) não é reaplicada: o
    verbo pode ter passado de leitura a escrita. Fica no padrão (``write``, aprovação humana),
    a menos que ``aceitar_diferente``.
    """
    if base is None:
        return {}, {}, []
    efeitos = yaml.safe_load((base / "efeitos.yaml").read_text(encoding="utf-8")) or {}
    classificacoes: dict[str, Any] = {}
    de_outro_commit: list[str] = []
    for chave, item in (efeitos.get("classificacoes") or {}).items():
        nome = str(item.get("nome", chave))
        if item.get("tipo") == "cli" and normalizar_verbo(nome) in verbos:
            novo = f"seif {normalizar_verbo(nome)}"
        elif item.get("tipo") == "mcp" and nome in tools:
            novo = nome
        else:
            continue
        auditado = commit_da_classificacao(item)
        if not _mesmo_commit(auditado, commit_atual) and not aceitar_diferente:
            de_outro_commit.append(novo)
            continue
        classificacoes[novo] = {**item, "nome": novo, "auditado_em_commit": auditado}
    arquivo_verbos = base / "cli_verbos.yaml"
    verbos_mcp = (yaml.safe_load(arquivo_verbos.read_text(encoding="utf-8")) or {}).get("cli_verbos", {}) \
        if arquivo_verbos.is_file() else {}
    return classificacoes, {k: v for k, v in verbos_mcp.items() if k in tools}, sorted(de_outro_commit)


def gerar_seed(
    destino: Path, *, base: Path | None = None, binario: str | None = None, clone: Path | None = None,
    com_mcp: bool = True, listar_mcp: Callable[[str, list[str]], list[dict[str, Any]]] | None = None,
    forcar: bool = False, aceitar_base_diferente: bool = False, commit_atual: str | None = None,
) -> dict[str, Any]:
    destino = Path(destino)
    if destino.exists() and any(destino.iterdir()) and not forcar:
        raise SeedIndisponivel(f"{destino} não está vazia (use --forcar para substituir)")
    catalogo, origem = catalogo_do_cli(clone, binario)
    if not catalogo:
        raise SeedIndisponivel("catálogo do seif indisponível: instale o binário ou informe um clone")
    tools: list[dict[str, Any]] = []
    avisos: list[str] = []
    if com_mcp:
        for servidor, args in SERVIDORES_MCP:
            try:
                encontradas = (listar_mcp or _listar_mcp_padrao)(servidor, args)
            except Exception as exc:  # noqa: BLE001 - servidor que não responde vira aviso
                avisos.append(f"{servidor}: tools/list falhou ({type(exc).__name__})")
                continue
            tools += [{"name": str(t["name"]), "description": str(t.get("description") or ""),
                       "inputSchema": t.get("inputSchema") or t.get("input_schema") or {"type": "object"},
                       "servidor": servidor} for t in encontradas]

    grupos: dict[str, list[dict]] = {}
    for verbo, entrada in sorted(catalogo.items()):
        grupo = str(entrada.get("group") or verbo.split()[0])
        flags = [f for f in entrada.get("flags") or [] if isinstance(f, dict) and f.get("name")]
        grupos.setdefault(grupo, []).append(_no(
            f"seif {verbo}", str(entrada.get("summary_nl") or "")[:500],
            ", ".join(f"--{f['name']}" for f in flags),
            [{"name": f"--{f['name']}", "desc": str(f.get("description") or "")[:300]} for f in flags],
            f"cat:cli:{_slug(grupo)}", "cli", "cmd",
        ))
    por_servidor: dict[str, list[dict]] = {}
    for tool in tools:
        por_servidor.setdefault(tool["servidor"], []).append(_no(
            tool["name"], tool["description"][:500], "", [], f"cat:mcp:{_slug(tool['servidor'])}", "mcp", "tool"))

    temporario = destino.with_name(destino.name + ".gerando")
    if temporario.exists():
        shutil.rmtree(temporario)
    (temporario / "catalogo").mkdir(parents=True)
    categorias = [{"id": f"cat:cli:{_slug(g)}", "label": f"CLI: {g}", "super": "cli", "nivel": 2,
                   "cor": "#9fd6ff", "tipo": "categoria"} for g in sorted(grupos)]
    categorias += [{"id": f"cat:mcp:{_slug(s)}", "label": f"MCP: {s}", "super": "mcp", "nivel": 2,
                    "cor": "#34d399", "tipo": "categoria"} for s in sorted(por_servidor)]
    taxonomia = {
        "SUPERGRUPOS": [{"id": "super:cli", "label": "CLI", "desc": "Comandos do binário `seif`", "nivel": 1,
                         "cor": "#3b82f6", "tipo": "super"},
                        {"id": "super:mcp", "label": "MCP", "desc": "Tools dos servidores MCP do `seif`", "nivel": 1,
                         "cor": "#6366f1", "tipo": "super"}],
        "CATEGORIAS": categorias, "SUBGRUPOS": [],
        "extraido_em": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "fonte": f"gerado de {origem}",
    }
    (temporario / "taxonomia.yaml").write_text(
        "# Gerado por `langchain-seif seed gerar`; não editar à mão.\n"
        + "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in taxonomia.items()), encoding="utf-8")
    for grupo, nos in grupos.items():
        (temporario / "catalogo" / f"cli-{_slug(grupo)}.json").write_text(
            json.dumps({"NOS": nos, "ARISTAS": []}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for servidor, nos in por_servidor.items():
        (temporario / "catalogo" / f"mcp-{_slug(servidor)}.json").write_text(
            json.dumps({"NOS": nos, "ARISTAS": []}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (temporario / "mcp-tools.json").write_text(json.dumps(tools, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if commit_atual is None and origem.startswith("binário"):
        commit_atual = commit_do_binario(binario)
    classificacoes, verbos_mcp, de_outro_commit = _classificacoes_da_base(
        base, set(catalogo), {t["name"] for t in tools}, commit_atual, aceitar_base_diferente)
    if de_outro_commit:
        avisos.append(f"{len(de_outro_commit)} classificação(ões) da base auditadas noutro commit do seif-cli "
                      f"(binário em {commit_atual or 'desconhecido'}) ficaram write com aprovação humana; "
                      "revise ou use --aceitar-base-diferente")
    (temporario / "efeitos.yaml").write_text(yaml.safe_dump(
        {"versao": 1, "padroes": PADROES, "classificacoes": classificacoes}, sort_keys=False, allow_unicode=True),
        encoding="utf-8")
    # A classe do CLI (effect, writes) vai só como proposta: nunca vira classificação nem liberação.
    propostas = {f"seif {v}": {"effect": e.get("effect"), "writes": e.get("writes")}
                 for v, e in sorted(catalogo.items()) if e.get("effect") not in (None, "unknown")}
    (temporario / "efeitos_propostos.yaml").write_text(
        "# Classe de efeito declarada pelo seif-cli: só proposta, nunca aplicada nem liberada.\n"
        + yaml.safe_dump({"propostas": propostas}, sort_keys=False, allow_unicode=True), encoding="utf-8")
    (temporario / "cli_verbos.yaml").write_text(
        yaml.safe_dump({"cli_verbos": verbos_mcp}, sort_keys=False, allow_unicode=True), encoding="utf-8")
    fonte = yaml.safe_load((SEMENTE_PACOTE / "fonte.yaml").read_text(encoding="utf-8")) or {}
    fonte["pin"] = {"seif_cli_commit": (commit_atual or "desconhecido")[:12], "gerado_de": origem,
                    "gerado_em": taxonomia["extraido_em"]}
    (temporario / "fonte.yaml").write_text(yaml.safe_dump(fonte, sort_keys=False, allow_unicode=True), encoding="utf-8")
    if destino.exists():
        shutil.rmtree(destino)
    temporario.rename(destino)
    return {"destino": str(destino), "origem": origem, "verbos_cli": len(catalogo), "tools_mcp": len(tools),
            "classificadas": len(classificacoes), "propostas_do_cli": len(propostas),
            "de_outro_commit": de_outro_commit,
            "commit_atual": commit_atual, "avisos": avisos}
