"""Composição de contexto com o SEIF (S16): exportar, planejar e ler membros; nunca compor.

O projeto pode declarar, em ``projeto.yaml``, os workspaces que a equipe espera ter à mão:

    composicao:
      workspaces:
        - {workspace: ws_docs, relacao: PEER, caminho: ../docs}   # caminho: dica local (overlay)
        - {workspace: ws_infra, relacao: IMPLEMENTATION_TARGET, acesso: READ}

**P-a.** ``exportar`` gera um ``context-compose.yaml`` (``context-compose/v0`` do ``seif``):
a composição portável (os workspaces), o overlay do host (os caminhos locais) e a perspectiva
(o objetivo e o perfil de contexto da equipe). ``planejar`` roda ``seif compose plan --json``,
que só normaliza e compara com a projeção de leitura (auditado como leitura); o preflight
transforma o plano em achados: pendências ficam ``READY_WITH_UNKNOWNS``, porque a autoridade
da composição é do engine e nenhum padrão preenche autoridade.

**P-b.** ``membros_do_workspace`` lê ``seif workspace member list --json`` (leitura), fonte da
condição de fluxo ``membro_presente``.

**P-c.** O pod do engine entra só como referência (``owner/name``) em
``extensoes.release["x-seif"]["pod"]``. Os verbos ``pod`` e as mutações do ``compose``
(``up``, ``push``, ``pull``...) são recusados pelo executor do ``seif``.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

VERSAO = "context-compose/v0"
RELACOES = frozenset({"CONTROL_OF", "IMPLEMENTATION_TARGET", "PEER", "WORKSPACE_RESOURCE"})
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
TIMEOUT_S = 30.0


class ComposicaoInvalida(ValueError):
    pass


def ler_declaracao(raiz: Path) -> list[dict[str, Any]] | None:
    """Os workspaces declarados em ``projeto.yaml``; ``None`` se o projeto não declara composição."""
    arquivo = Path(raiz) / "projeto.yaml"
    dados = yaml.safe_load(arquivo.read_text(encoding="utf-8")) if arquivo.is_file() else {}
    bloco = (dados or {}).get("composicao")
    if bloco is None:
        return None
    if not isinstance(bloco, dict) or not isinstance(bloco.get("workspaces"), list):
        raise ComposicaoInvalida("composicao.workspaces deve ser uma lista")
    saida = []
    for item in bloco["workspaces"]:
        if not isinstance(item, dict) or not _ID.match(str(item.get("workspace") or "")):
            raise ComposicaoInvalida(f"workspace inválido: {item!r}")
        if item.get("relacao") not in RELACOES:
            raise ComposicaoInvalida(f"relacao de {item['workspace']} deve ser uma de {sorted(RELACOES)}")
        caminho = item.get("caminho")
        if caminho is not None and (not isinstance(caminho, str) or PurePosixPath(caminho).is_absolute()):
            raise ComposicaoInvalida(f"caminho de {item['workspace']} deve ser relativo ao projeto")
        saida.append(item)
    return saida


def documento(raiz: Path, equipe: Any, objetivo: Any | None = None) -> dict[str, Any]:
    """O ``context-compose.yaml`` da equipe (e do objetivo, se informado)."""
    workspaces = ler_declaracao(raiz)
    if workspaces is None:
        raise ComposicaoInvalida("o projeto não declara composicao em projeto.yaml")
    projeto = (yaml.safe_load((Path(raiz) / "projeto.yaml").read_text(encoding="utf-8")) or {}).get("nome")
    doc: dict[str, Any] = {
        "version": VERSAO,
        "composition": {"name": f"{projeto or Path(raiz).name}/{equipe.nome}", "workspaces": []},
    }
    locators = {}
    for item in workspaces:
        entrada: dict[str, Any] = {"workspace": item["workspace"], "relation": item["relacao"]}
        if item.get("desejado"):
            entrada["desired"] = str(item["desejado"])
        requer = {k: str(item[c]) for k, c in (("access", "acesso"), ("materialization", "materializacao"))
                  if item.get(c)}
        if requer:
            entrada["requires"] = requer
        doc["composition"]["workspaces"].append(entrada)
        if item.get("caminho"):
            locators[item["workspace"]] = item["caminho"]
    if locators:
        doc["host"] = {"locators": locators}
    if objetivo is not None:
        doc["perspective"] = {"objective": objetivo.nome, **(
            {"profile": objetivo.perfil_contexto} if objetivo.perfil_contexto else {})}
    return doc


def exportar(raiz: Path, equipe: Any, destino: Path, objetivo: Any | None = None) -> Path:
    texto = "# Gerado por `langchain-seif composicao exportar`; só planejamento, nunca concede.\n" + yaml.safe_dump(
        documento(raiz, equipe, objetivo), sort_keys=False, allow_unicode=True)
    Path(destino).write_text(texto, encoding="utf-8")
    return Path(destino)


def planejar(raiz: Path, doc: dict[str, Any], *, workspace: Path | None = None) -> dict[str, Any]:
    """``seif compose plan --json`` sobre o documento (arquivo temporário; nada é gravado no projeto)."""
    from langchain_seif.seif_cli import executar_seif, workspace_seif

    alvo = Path(workspace) if workspace is not None else workspace_seif()
    with tempfile.TemporaryDirectory(prefix="compose-plan-") as area:
        arquivo = Path(area) / "context-compose.yaml"
        arquivo.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
        plano = executar_seif(["compose", "plan"], [str(arquivo), "--workspace", str(alvo)], timeout_s=TIMEOUT_S)
    if not isinstance(plano, dict) or not isinstance(plano.get("items"), list):
        raise ComposicaoInvalida("seif compose plan devolveu um plano inválido")
    return plano


def achados_do_plano(plano: dict[str, Any]) -> list[dict[str, Any]]:
    achados = []
    if plano.get("pure") is not True:
        achados.append({"status": "READY_WITH_UNKNOWNS", "codigo": "COMPOSICAO_NAO_PURA",
                        "mensagem": "seif compose plan não se declarou puro; plano ignorado."})
    for item in plano["items"]:
        if item.get("blocker") or item.get("delta") not in (None, "", "NO_CHANGE"):
            achados.append({
                "status": "READY_WITH_UNKNOWNS", "codigo": "COMPOSICAO_PENDENTE",
                "workspace": item.get("workspace_id"), "delta": item.get("delta"),
                "mensagem": f"{item.get('workspace_id')}: {item.get('blocker') or item.get('delta')}"
                            f" (próximo: {item.get('next_edge') or '?'}; dono: {item.get('resolution_owner') or '?'})",
            })
    return achados


def verificar_no_preflight(raiz: Path | None, equipe: Any, objetivo: Any | None = None) -> list[dict[str, Any]]:
    """Achados do preflight; projeto sem ``composicao`` não gera nenhum."""
    import shutil

    from langchain_seif.config import get_settings
    from langchain_seif.seif_cli import SeifIndisponivel

    if raiz is None:
        return []
    try:
        if ler_declaracao(raiz) is None:
            return []
        doc = documento(raiz, equipe, objetivo)
    except (ComposicaoInvalida, OSError, yaml.YAMLError) as exc:
        return [{"status": "BLOCKED", "codigo": "COMPOSICAO_INVALIDA", "mensagem": str(exc)}]
    if shutil.which(get_settings().SEIF_BIN) is None:
        return [{"status": "READY_WITH_UNKNOWNS", "codigo": "COMPOSICAO_NAO_VERIFICADA",
                 "mensagem": "sem o binário seif, a composição declarada não foi planejada"}]
    try:
        return achados_do_plano(planejar(raiz, doc))
    except (SeifIndisponivel, ComposicaoInvalida, PermissionError) as exc:
        return [{"status": "READY_WITH_UNKNOWNS", "codigo": "COMPOSICAO_NAO_VERIFICADA", "mensagem": str(exc)[:300]}]


def membros_do_workspace(workspace: Path) -> frozenset[str] | None:
    """Nomes dos membros do contêiner (``seif workspace member list --json``); ``None`` se não deu."""
    from langchain_seif.seif_cli import SeifIndisponivel, executar_seif

    try:
        linhas = executar_seif(["workspace", "member", "list"], [], cwd=Path(workspace), timeout_s=TIMEOUT_S)
    except (SeifIndisponivel, PermissionError, OSError):
        return None
    if not isinstance(linhas, list):
        return None
    return frozenset(str(item["name"]) for item in linhas if isinstance(item, dict) and item.get("name"))
