"""Chamada direta ao CLI ``seif`` pelos adaptadores SEIF (S8b): sem shell, ambiente mínimo.

Os adaptadores não são tools do agente: chamam verbos fixos, com argumentos montados
aqui, nunca a partir de texto do modelo. Nunca usam ``--help`` nem ``seif ctx``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from langchain_seif.config import ambiente_seif, get_settings, validar_comando_fonte_permitido

TIMEOUT_PADRAO_S = 15.0
PERFIL_CAPACIDADES_ARQUIVO = "seif-roles.json"
PERFIL_CAPACIDADES_SCHEMA = "SEIF-ROLE-CAPABILITIES-v1"
SOLICITACOES_CAPACIDADES_SCHEMA = "SEIF-CAPABILITY-REQUEST-v1"


class SeifIndisponivel(RuntimeError):
    """O binário não existe, não está autorizado ou o verbo falhou."""


def workspace_seif(workspace: str | Path | None = None) -> Path:
    """Workspace explícito, ou ``SEIF_WORKSPACE`` resolvido; precisa existir."""
    bruto = workspace if workspace is not None else get_settings().SEIF_WORKSPACE
    caminho = Path(bruto).expanduser().resolve()
    if not caminho.is_dir():
        raise SeifIndisponivel(f"Workspace SEIF inexistente: {caminho}")
    return caminho


# Composição na conta do engine (pods) e mutações do compose ficam fora do framework:
# só ``compose plan`` e ``compose validate``, que são leitura (S16).
COMPOSE_PERMITIDOS = frozenset({("compose", "plan"), ("compose", "validate")})


def verbo_permitido(verbo: list[str]) -> bool:
    if verbo[:1] in (["ctx"], ["pod"]):
        return False
    if verbo[:1] == ["compose"]:
        return tuple(verbo[:2]) in COMPOSE_PERMITIDOS
    return True


def executar_seif(
    verbo: list[str],
    argumentos: list[str],
    *,
    timeout_s: float = TIMEOUT_PADRAO_S,
    env_extra: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> Any:
    """Roda ``seif <verbo> <argumentos> --json`` e devolve o JSON da saída."""
    if any(t in {"--help", "-h"} for t in (*verbo, *argumentos)) or not verbo_permitido(verbo):
        raise SeifIndisponivel("Verbo não permitido para adaptadores")
    binario = get_settings().SEIF_BIN
    validar_comando_fonte_permitido("cli", "seif", [], verbo=" ".join(verbo))
    # --json antes dos argumentos: depois de um "--" ele viraria texto posicional.
    comando = [binario, *verbo, "--json", *argumentos]
    try:
        proc = subprocess.run(
            comando, shell=False, capture_output=True, text=True, timeout=timeout_s,
            env={**ambiente_seif(), **(env_extra or {})}, check=False, cwd=cwd,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SeifIndisponivel(f"seif {' '.join(verbo)}: {type(exc).__name__}") from exc
    if proc.returncode != 0:
        erro = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or ["sem saída"]
        raise SeifIndisponivel(f"seif {' '.join(verbo)} saiu com {proc.returncode}: {erro[0][:200]}")
    try:
        return json.loads(proc.stdout or "null")
    except ValueError as exc:
        raise SeifIndisponivel(f"seif {' '.join(verbo)} não devolveu JSON") from exc


def ler_perfil_capacidades(workspace: str | Path | None = None) -> dict[str, Any]:
    """Lê o perfil canônico ``seif-roles.json`` usado pelo SEIF."""
    raiz = workspace_seif(workspace)
    arquivo = raiz / PERFIL_CAPACIDADES_ARQUIVO
    if not arquivo.is_file():
        return {"schema": PERFIL_CAPACIDADES_SCHEMA, "roles": []}
    try:
        perfil = json.loads(arquivo.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SeifIndisponivel(f"Perfil de capacidades inválido: {exc}") from exc
    if not isinstance(perfil, dict):
        raise SeifIndisponivel("Perfil de capacidades inválido")
    if perfil.get("schema") != PERFIL_CAPACIDADES_SCHEMA:
        raise SeifIndisponivel("Perfil de capacidades usa schema diferente do canônico")
    if not isinstance(perfil.get("roles"), list):
        raise SeifIndisponivel("Perfil de capacidades inválido: roles deve ser uma lista")
    return perfil


def gravar_perfil_capacidades(
    perfil: dict[str, Any],
    workspace: str | Path | None = None,
) -> dict[str, Any]:
    """Grava sem migração o formato canônico ``SEIF-ROLE-CAPABILITIES-v1``."""
    if perfil.get("schema") != PERFIL_CAPACIDADES_SCHEMA:
        raise SeifIndisponivel("Perfil de capacidades usa schema diferente do canônico")
    roles = perfil.get("roles")
    if not isinstance(roles, list):
        raise SeifIndisponivel("Perfil de capacidades inválido: roles deve ser uma lista")
    ids: set[str] = set()
    for papel in roles:
        if not isinstance(papel, dict):
            raise SeifIndisponivel("Perfil de capacidades inválido")
        papel_id = papel.get("id")
        capacidades = papel.get("capabilities")
        if not isinstance(papel_id, str) or not papel_id.strip() or papel_id in ids:
            raise SeifIndisponivel("Perfil de capacidades inválido: ids de papel inválidos ou repetidos")
        if not isinstance(capacidades, list):
            raise SeifIndisponivel("Perfil de capacidades inválido: capabilities deve ser uma lista")
        ids.add(papel_id)
        for capacidade in capacidades:
            if not isinstance(capacidade, dict):
                raise SeifIndisponivel("Perfil de capacidades inválido")
            if not isinstance(capacidade.get("action"), str) or not isinstance(capacidade.get("scope"), dict):
                raise SeifIndisponivel("Perfil de capacidades inválido")
    raiz = workspace_seif(workspace)
    arquivo = raiz / PERFIL_CAPACIDADES_ARQUIVO
    temporario = arquivo.with_suffix(".json.tmp")
    temporario.write_text(
        json.dumps(perfil, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporario.replace(arquivo)
    return perfil


def listar_solicitacoes_capacidades(workspace: str | Path | None = None) -> Any:
    raiz = workspace_seif(workspace)
    return executar_seif(["gov", "capability", "list"], ["--workspace", str(raiz)])


def mostrar_solicitacao_capacidade(
    request_id: str,
    workspace: str | Path | None = None,
) -> Any:
    raiz = workspace_seif(workspace)
    return executar_seif(
        ["gov", "capability", "show"],
        [request_id, "--workspace", str(raiz)],
    )


def solicitar_capacidade(
    *,
    action: str,
    reason: str,
    scope: dict[str, Any] | None = None,
    workspace: str | Path | None = None,
) -> Any:
    raiz = workspace_seif(workspace)
    argumentos = [
        "--workspace", str(raiz),
        "--action", action,
        "--reason", reason,
    ]
    if scope is not None:
        argumentos += ["--scope", json.dumps(scope, ensure_ascii=False)]
    return executar_seif(["gov", "capability", "request"], argumentos)


def aprovar_solicitacao_capacidade(
    request_id: str,
    *,
    decision: str,
    owner: str,
    workspace: str | Path | None = None,
) -> Any:
    raiz = workspace_seif(workspace)
    return executar_seif(
        ["gov", "capability", "approve"],
        [
            request_id,
            "--workspace", str(raiz),
            "--decision", decision,
            "--owner", owner,
        ],
    )


def rejeitar_solicitacao_capacidade(
    request_id: str,
    *,
    owner: str,
    reason: str,
    workspace: str | Path | None = None,
) -> Any:
    raiz = workspace_seif(workspace)
    return executar_seif(
        ["gov", "capability", "reject"],
        [
            request_id,
            "--workspace", str(raiz),
            "--owner", owner,
            "--reason", reason,
        ],
    )


def resolver_config_assets(
    workspace: str | Path | None = None,
    *,
    bundle: str | Path | None = None,
) -> Any:
    """Consome a resolução canônica ``seif config resolve --assets`` sem reimplementar o resolvedor."""
    raiz = workspace_seif(workspace)
    args = ["--assets"]
    if bundle is not None:
        args += ["--bundle", str(Path(bundle).expanduser().resolve())]
    return executar_seif(["config", "resolve"], args, cwd=raiz)


def explicar_config_assets(
    workspace: str | Path | None = None,
    *,
    bundle: str | Path | None = None,
    rules: str | Path | None = None,
) -> Any:
    """Consome ``seif config explain --assets --json`` (proveniência, regras e fatos)."""
    raiz = workspace_seif(workspace)
    args = ["--assets"]
    if bundle is not None:
        args += ["--bundle", str(Path(bundle).expanduser().resolve())]
    if rules is not None:
        args += ["--rules", str(Path(rules).expanduser().resolve())]
    return executar_seif(["config", "explain"], args, cwd=raiz)


def percepcao_sala(
    workspace: str | Path | None = None,
    *,
    principal: str | None = None,
) -> Any:
    """Consome ``seif room perception --json`` (percepção autorizada, sem inferir campos ausentes)."""
    raiz = workspace_seif(workspace)
    args = ["--workspace", str(raiz)]
    if principal:
        args += ["--principal", principal]
    return executar_seif(["room", "perception"], args, cwd=raiz)
