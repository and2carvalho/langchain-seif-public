"""Deriva entre os verbos CLI do seed e o catálogo de capacidades do ``seif-cli`` (S6d).

O catálogo do CLI (``internal/capability/catalog.json``) é lido de um clone, quando houver,
ou extraído do próprio binário (o JSON vai embutido com ``go:embed``); o binário não é
executado para isso. Os verbos do motor de contexto (``seif ctx <verbo>``) vêm de
``internal/contextengine/ENGINE_COMMANDS``. Só leitura: nada é gravado no seed nem no clone.

Normalização dos rótulos do seed: ``seif config <get|set|list>`` vira ``config``;
argumentos (``<x>``, ``[x]``, ``"x"``, ``--flag``, ``...``) encerram o verbo. Um verbo do
seed que é grupo de verbos do CLI (``gov memo`` para ``gov memo classify``) não conta como
removido. O efeito vem só de ``efeitos.yaml``; sem classificação, o verbo aparece como
``desconhecido``. A classe do CLI (``effect``: ``read``, ``write_local``, ``write_remote``,
``account``, ``unknown``; e ``writes``) é lida só como **alerta de divergência** com a nossa
classificação, nunca como liberação; ``unknown`` não diz nada (vale o mais restritivo).
O campo ``danger`` não é usado. A classe ``engine`` (``none``, ``optional``, ``required``,
``unknown``) também é só informação: aparece na contagem e em cada verbo novo.

Com ``commit=`` (por exemplo, o pin do seed), o catálogo e a lista do motor são lidos do
**commit** no clone (``git show <commit>:internal/capability/catalog.json``), e não do que
estiver no checkout. Sem clone, ou com o commit ausente nele, o catálogo fica indisponível.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

MARCA_CATALOGO = b'{\n  "version": 1,\n  "entries": ['
LIMITE_BINARIO = 200_000_000
# Verbos de ``seif ctx`` que rodam em Go, fora do motor (internal/cli/ctx.go).
CTX_NATIVOS = frozenset({"compile-store", "select", "expand"})
_FIM_DO_VERBO = re.compile(r"""^[<\[("'.-]|[/|]""")
_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")
ARQUIVO_CATALOGO = "internal/capability/catalog.json"
ARQUIVO_MOTOR = "internal/contextengine/ENGINE_COMMANDS"


def normalizar_verbo(rotulo: str) -> str:
    partes = rotulo.strip().split()
    if partes[:1] == ["seif"]:
        partes = partes[1:]
    verbo = []
    for parte in partes:
        if _FIM_DO_VERBO.search(parte):
            break
        verbo.append(parte)
    return " ".join(verbo)


def verbos_do_seed(fontes_dir: Path) -> set[str]:
    verbos = set()
    for arquivo in sorted((fontes_dir / "catalogo").glob("cli-*.json")):
        for no in json.loads(arquivo.read_text(encoding="utf-8")).get("NOS", []):
            if no.get("tipo") == "cmd" and (verbo := normalizar_verbo(str(no.get("id") or no.get("label") or ""))):
                verbos.add(verbo)
    return verbos


def _clone_padrao() -> Path | None:
    bruto = os.environ.get("SEIF_CLI_CLONE")
    candidato = Path(bruto) if bruto else Path(__file__).resolve().parents[4] / "seif-cli"
    return candidato if (candidato / "internal" / "capability" / "catalog.json").is_file() else None


def _do_commit(clone: Path, commit: str, arquivo: str) -> str | None:
    """Conteúdo de ``arquivo`` no ``commit`` do clone (``git show``, só leitura), ou ``None``."""
    if not _COMMIT.match(commit) or shutil.which("git") is None:
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(clone), "show", f"{commit}:{arquivo}"], capture_output=True, text=True,
            timeout=30, check=False, env={"PATH": os.environ.get("PATH", ""), "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def catalogo_do_cli(
    clone: Path | None = None, binario: str | None = None, *, commit: str | None = None,
) -> tuple[dict[str, dict], str]:
    """``(verbo → entrada, origem)``; origem ``indisponível`` quando não há clone nem binário.

    Com ``commit``, só o clone serve, e o catálogo vem desse commit.
    """
    clone = clone or _clone_padrao()
    if commit is not None:
        texto = _do_commit(clone, commit, ARQUIVO_CATALOGO) if clone is not None else None
        if texto is None:
            return {}, f"indisponível (commit {commit} fora do clone)"
        try:
            dados = json.loads(texto)
        except ValueError:
            return {}, f"indisponível (catálogo inválido em {commit})"
        return {str(e["verb"]): e for e in dados.get("entries", [])}, f"clone {clone.name} @ {commit}"
    if clone is not None and (clone / "internal" / "capability" / "catalog.json").is_file():
        dados = json.loads((clone / "internal" / "capability" / "catalog.json").read_text(encoding="utf-8"))
        return {str(e["verb"]): e for e in dados.get("entries", [])}, f"clone {clone.name}"
    caminho = binario if binario and Path(binario).is_file() else shutil.which(binario or "seif")
    if caminho is not None and Path(caminho).stat().st_size <= LIMITE_BINARIO:
        conteudo = Path(caminho).read_bytes()
        inicio = conteudo.find(MARCA_CATALOGO)
        if inicio >= 0:
            texto = conteudo[inicio:].decode("utf-8", errors="replace")
            dados, _ = json.JSONDecoder().raw_decode(texto)
            return {str(e["verb"]): e for e in dados.get("entries", [])}, "binário (catálogo embutido)"
    return {}, "indisponível"


def comandos_do_motor(clone: Path | None = None, *, commit: str | None = None) -> set[str] | None:
    clone = clone or _clone_padrao()
    if commit is not None:
        texto = _do_commit(clone, commit, ARQUIVO_MOTOR) if clone is not None else None
        return None if texto is None else {linha.strip() for linha in texto.splitlines() if linha.strip()}
    arquivo = clone / "internal" / "contextengine" / "ENGINE_COMMANDS" if clone else None
    if arquivo is None or not arquivo.is_file():
        return None
    return {linha.strip() for linha in arquivo.read_text(encoding="utf-8").splitlines() if linha.strip()}


CLASSES_DE_ESCRITA = frozenset({"write_local", "write_remote", "account"})


def divergencia(nosso: str | None, classe_cli: str | None) -> str | None:
    """Motivo da divergência entre o nosso efeito e a classe do CLI, ou ``None``."""
    if nosso is None or classe_cli in (None, "unknown"):
        return None
    if nosso == "read" and classe_cli in CLASSES_DE_ESCRITA:
        return f"nós: read; CLI: {classe_cli}"
    if nosso == "write" and classe_cli == "read":
        return "nós: write; CLI: read (revisar; continua write até a reauditoria)"
    return None


def _presente_no_cli(verbo: str, cli: set[str], motor: set[str] | None) -> bool:
    if verbo in cli or any(c.startswith(verbo + " ") for c in cli):
        return True
    partes = verbo.split()
    if partes[:1] == ["ctx"]:
        # Sem a lista do motor não dá para afirmar remoção: conta como presente.
        return motor is None or len(partes) == 1 or partes[1] in motor or partes[1] in CTX_NATIVOS
    return False


def classificacoes_cli(fontes_dir: Path) -> dict[str, dict]:
    dados = yaml.safe_load((fontes_dir / "efeitos.yaml").read_text(encoding="utf-8")) or {}
    itens = dados.get("classificacoes") or {}
    if isinstance(itens, dict):
        itens = [dict(v, nome=v.get("nome", k)) for k, v in itens.items()]
    return {normalizar_verbo(str(i["nome"])): i for i in itens if i.get("tipo") == "cli"}


def pin_do_seed(fontes_dir: Path) -> dict[str, Any]:
    dados = yaml.safe_load((fontes_dir / "fonte.yaml").read_text(encoding="utf-8")) or {}
    return dict(dados.get("pin") or {})


def commit_do_binario(binario: str | None = None) -> str | None:
    caminho = shutil.which(binario or "seif")
    if caminho is None:
        return None
    try:
        saida = subprocess.run(
            [caminho, "--version"], capture_output=True, text=True, timeout=10, check=False,
            env={"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""), "SEIF_NO_UPDATE_CHECK": "1"},
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    achado = re.search(r"\(commit ([0-9a-f]{7,40})", saida) or re.search(r"\+([0-9a-f]{7,40})", saida)
    return achado.group(1) if achado else None


def deriva_verbos(
    fontes_dir: Path, *, clone: Path | None = None, binario: str | None = None,
    catalogo: dict[str, dict] | None = None, motor: set[str] | None = None, commit: str | None = None,
) -> dict[str, Any]:
    """Verbos novos (no CLI, fora do seed), removidos e só em ``cli_verbos.yaml``.

    ``commit="pin"`` compara com o commit do pin do seed; outro valor, com aquele commit.
    """
    origem = "fornecido"
    if commit == "pin":
        commit = str(pin_do_seed(fontes_dir).get("seif_cli_commit") or "") or None
        if commit is None:
            return {"origem": "indisponível (seed sem pin)", "pin": {}, "novos": [], "removidos": [],
                    "so_em_cli_verbos": [], "aviso": "seed sem pin"}
    if catalogo is None:
        catalogo, origem = catalogo_do_cli(clone, binario, commit=commit)
        motor = comandos_do_motor(clone, commit=commit)
    seed = verbos_do_seed(fontes_dir)
    classificados = classificacoes_cli(fontes_dir)
    mapeados = {str(v) for v in (yaml.safe_load((fontes_dir / "cli_verbos.yaml").read_text(encoding="utf-8"))
                                 or {}).get("cli_verbos", {}).values() if v}
    pin = pin_do_seed(fontes_dir)
    resultado: dict[str, Any] = {"origem": origem, "pin": pin, "verbos_cli": len(catalogo), "verbos_seed": len(seed)}
    if not catalogo:
        resultado.update(novos=[], removidos=[], so_em_cli_verbos=[], aviso="catálogo do CLI indisponível")
        return resultado
    cli = set(catalogo)
    novos = []
    for verbo in sorted(cli - seed):
        classificacao = classificados.get(verbo)
        novos.append({
            "verbo": verbo, "resumo": str(catalogo[verbo].get("summary_nl") or "")[:200],
            "efeito": classificacao["efeito"] if classificacao else "desconhecido",
            "em_cli_verbos": verbo in mapeados, "engine": catalogo[verbo].get("engine", "unknown"),
        })
    resultado["novos"] = novos
    divergencias = []
    for verbo, item in sorted(classificados.items()):
        entrada = catalogo.get(verbo)
        motivo = divergencia(item.get("efeito"), (entrada or {}).get("effect"))
        if motivo:
            divergencias.append({"verbo": verbo, "nosso": item.get("efeito"), "cli": entrada.get("effect"),
                                 "writes": entrada.get("writes"), "motivo": motivo})
    resultado["divergencias_de_efeito"] = divergencias
    resultado["classes_do_cli"] = dict(sorted(
        {c: sum(1 for e in catalogo.values() if e.get("effect", "unknown") == c)
         for c in {e.get("effect", "unknown") for e in catalogo.values()}}.items()))
    resultado["engine_do_cli"] = dict(sorted(Counter(str(e.get("engine", "unknown")) for e in catalogo.values()).items()))
    resultado["removidos"] = sorted(v for v in seed if not _presente_no_cli(v, cli, motor))
    # Falso positivo conhecido: mapeado a uma tool MCP, mas sem nó na árvore catalogo/.
    resultado["so_em_cli_verbos"] = sorted(v for v in mapeados - seed if v in cli)
    if binario is not False:
        atual = commit_do_binario(binario) if origem != "fornecido" else None
        esperado = str(pin.get("seif_cli_commit") or "")
        resultado["binario_commit"] = atual
        resultado["compatibilidade"] = (
            "prometida" if atual and esperado and (atual.startswith(esperado) or esperado.startswith(atual))
            else "não prometida (binário fora do pin)" if atual else "não verificada (sem binário)"
        )
    return resultado
