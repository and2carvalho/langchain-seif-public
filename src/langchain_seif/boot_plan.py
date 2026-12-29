"""Leitura estrita de ``init.seif`` (``seif.boot.v1``) e plano ``seif.boot-plan.v1``."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from langchain_seif.config import get_settings
from langchain_seif.projects import get_project_root

BOOT_SCHEMA = "seif.boot.v1"
BOOT_PLAN_SCHEMA = "seif.boot-plan.v1"
CONTEXT_SOURCE_SCHEMA = "seif.agent-context.v1"
MAX_MANIFEST_BYTES = 1 << 20
MAX_PROMPT_BYTES = 64 << 10

_VALID_ADAPTERS = frozenset({"opencode", "claude-code", "codex", "gemini", "antigravity"})
_VALID_PROFILES = frozenset({"minimal", "standard", "full"})
_VALID_SURFACES = frozenset({"workstation", "studio"})
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_SKILL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_SECRET_PATTERNS = (
    re.compile(r"sk_seif_[A-Za-z0-9]{16,}"),
    re.compile(r"ghp_[A-Za-z0-9]{36}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{40,}"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}"),
    re.compile(r"xai-[A-Za-z0-9]{16,}"),
    re.compile(r"npm_[A-Za-z0-9]{36}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
)
_SCRUB_KEYS = ("secret", "token", "credential", "password", "private", "bearer", "auth", "key")


class BootManifestError(ValueError):
    """Erro de validação de ``init.seif`` ou prompt associado."""


def _contem_segredo(texto: str) -> bool:
    return any(p.search(texto) for p in _SECRET_PATTERNS)


def _json_sem_chaves_duplicadas(raw: str) -> Any:
    def _hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise BootManifestError(f"chave duplicada em init.seif: {k}")
            out[k] = v
        return out

    try:
        return json.loads(raw, object_pairs_hook=_hook)
    except BootManifestError:
        raise
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise BootManifestError(f"init.seif inválido: {exc}") from exc


def _default_manifest() -> dict[str, Any]:
    return {
        "schema": BOOT_SCHEMA,
        "adapter": {"id": "opencode"},
        "context": {"source": CONTEXT_SOURCE_SCHEMA, "bootstrap_profile": "standard"},
        "room": {"enabled": True, "scope": "workspace-only"},
        "views": [],
        "secrets": [],
    }


def _validar_caminho_relativo(rel: str) -> None:
    if (
        not isinstance(rel, str)
        or not rel
        or rel.startswith("/")
        or "\\" in rel
        or ".." in Path(rel).parts
        or Path(rel).is_absolute()
    ):
        raise BootManifestError("caminho de prompt deve ser relativo à raiz do workspace sem '..'")


def _validar_manifesto(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise BootManifestError("init.seif deve ser um objeto JSON")
    if set(data) - {"schema", "adapter", "context", "room", "views", "secrets"}:
        raise BootManifestError("campo desconhecido na raiz de init.seif")
    if data.get("schema") != BOOT_SCHEMA:
        raise BootManifestError("schema de init.seif deve ser seif.boot.v1")

    adapter = data.get("adapter")
    if not isinstance(adapter, dict) or set(adapter) - {"id", "model_env"}:
        raise BootManifestError("adapter inválido em init.seif")
    if adapter.get("id") not in _VALID_ADAPTERS:
        raise BootManifestError("adapter.id desconhecido em init.seif")
    model_env = adapter.get("model_env")
    if model_env is not None and (not isinstance(model_env, str) or not _ENV_NAME_RE.match(model_env)):
        raise BootManifestError("adapter.model_env inválido em init.seif")

    context = data.get("context")
    if not isinstance(context, dict) or set(context) - {"source", "bootstrap_profile", "role"}:
        raise BootManifestError("context inválido em init.seif")
    if context.get("source") != CONTEXT_SOURCE_SCHEMA:
        raise BootManifestError("context.source deve ser seif.agent-context.v1")
    if context.get("bootstrap_profile") not in _VALID_PROFILES:
        raise BootManifestError("context.bootstrap_profile inválido")
    role = context.get("role")
    if role is not None and (not isinstance(role, str) or not role.strip()):
        raise BootManifestError("context.role inválido")

    room = data.get("room")
    if not isinstance(room, dict) or set(room) - {"enabled", "scope"}:
        raise BootManifestError("room inválido em init.seif")
    if not isinstance(room.get("enabled"), bool) or room.get("scope") != "workspace-only":
        raise BootManifestError("room.enabled/scope inválido")

    raw_secrets = data.get("secrets", [])
    if not isinstance(raw_secrets, list) or len(raw_secrets) != len(set(raw_secrets)):
        raise BootManifestError("secrets deve ser lista de nomes únicos")
    for s in raw_secrets:
        if not isinstance(s, str) or not _ENV_NAME_RE.match(s):
            raise BootManifestError("secrets deve conter apenas nomes de variáveis de ambiente")

    raw_views = data.get("views", [])
    if not isinstance(raw_views, list):
        raise BootManifestError("views deve ser uma lista")
    seen_views: set[tuple[str, str]] = set()
    views: list[dict[str, Any]] = []
    for item in raw_views:
        if not isinstance(item, dict) or set(item) - {
            "surface",
            "view_id",
            "adapter",
            "prompt",
            "skill",
            "context_profile",
        }:
            raise BootManifestError("item inválido em views[]")
        surface = item.get("surface")
        view_id = item.get("view_id")
        if surface not in _VALID_SURFACES or not isinstance(view_id, str) or not view_id.strip():
            raise BootManifestError("surface ou view_id inválido em views[]")
        if (surface, view_id) in seen_views:
            raise BootManifestError("par (surface, view_id) duplicado em views[]")
        seen_views.add((surface, view_id))

        v_adapter = item.get("adapter")
        if v_adapter is not None and v_adapter not in _VALID_ADAPTERS:
            raise BootManifestError("views[].adapter inválido")
        v_profile = item.get("context_profile")
        if v_profile is not None and v_profile not in _VALID_PROFILES:
            raise BootManifestError("views[].context_profile inválido")

        prompt = item.get("prompt")
        skill = item.get("skill")
        if bool(prompt is not None) == bool(skill is not None):
            raise BootManifestError("views[] exige exatamente um de prompt ou skill")
        if prompt is not None:
            _validar_caminho_relativo(prompt)
        if skill is not None and (not isinstance(skill, str) or not _SKILL_ID_RE.match(skill)):
            raise BootManifestError("views[].skill inválido")
        views.append(item)

    return {
        "schema": BOOT_SCHEMA,
        "adapter": {"id": adapter["id"], **({"model_env": model_env} if model_env else {})},
        "context": {
            "source": CONTEXT_SOURCE_SCHEMA,
            "bootstrap_profile": context["bootstrap_profile"],
            **({"role": role} if role else {}),
        },
        "room": {"enabled": room["enabled"], "scope": room["scope"]},
        "views": views,
        "secrets": list(raw_secrets),
    }


def resolve_boot_workspace() -> Path | None:
    settings = get_settings()
    if settings.BOOT_WORKSPACE is not None:
        return settings.BOOT_WORKSPACE.resolve()
    root = get_project_root()
    return root.resolve() if root is not None else None


def load_manifest(workspace: Path) -> tuple[dict[str, Any], bool]:
    inside = workspace / ".seif" / "init.seif"
    if inside.exists() or inside.is_symlink():
        raise BootManifestError("init.seif deve ficar na raiz do workspace, nunca em .seif/")
    manifest_path = workspace / "init.seif"
    if not manifest_path.exists() and not manifest_path.is_symlink():
        return _default_manifest(), False
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise BootManifestError("init.seif deve ser um arquivo regular")
    if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise BootManifestError("init.seif excede o tamanho máximo")
    raw = manifest_path.read_text(encoding="utf-8")
    if _contem_segredo(raw):
        raise BootManifestError("init.seif não pode conter valores de segredo")
    parsed = _json_sem_chaves_duplicadas(raw)
    return _validar_manifesto(parsed), True


def build_boot_plan(workspace: Path) -> dict[str, Any]:
    manifest, present = load_manifest(workspace)
    top_adapter = manifest["adapter"]["id"]
    top_profile = manifest["context"]["bootstrap_profile"]
    resolved_views: list[dict[str, Any]] = []
    for v in manifest.get("views", []):
        entry: dict[str, Any] = {
            "surface": v["surface"],
            "view_id": v["view_id"],
            "adapter": v.get("adapter") or top_adapter,
            "context_profile": v.get("context_profile") or top_profile,
        }
        if "prompt" in v:
            entry["prompt"] = v["prompt"]
        if "skill" in v:
            entry["skill"] = v["skill"]
        resolved_views.append(entry)

    required_set = set(manifest.get("secrets", []))
    model_env = manifest["adapter"].get("model_env")
    if model_env:
        required_set.add(model_env)
    required_envs = sorted(required_set)
    missing_envs = [name for name in required_envs if not os.environ.get(name, "").strip()]

    return {
        "schema": BOOT_PLAN_SCHEMA,
        "workspace": str(workspace),
        "out_dir": str(workspace),
        "manifest_present": present,
        "adapter": manifest["adapter"],
        "context": manifest["context"],
        "room": manifest["room"],
        "files": [],
        "views": resolved_views,
        "required_envs": required_envs,
        "missing_envs": missing_envs,
    }


def _scrub(value: Any, root: Path) -> Any:
    if isinstance(value, dict):
        return {
            k: _scrub(v, root)
            for k, v in value.items()
            if not any(tok in k.lower() for tok in _SCRUB_KEYS)
        }
    if isinstance(value, list):
        return [_scrub(v, root) for v in value]
    if isinstance(value, str):
        p = Path(value)
        if p.is_absolute():
            try:
                if p.resolve() != root.resolve():
                    return "REDACTED_PATH"
            except OSError:
                return "REDACTED_PATH"
        if _contem_segredo(value):
            return "REDACTED_SECRET"
    return value


def _read_artifact(path: Path, root: Path) -> Any:
    if not path.is_file() or path.is_symlink():
        return "UNKNOWN"
    try:
        return _scrub(json.loads(path.read_text(encoding="utf-8")), root)
    except (OSError, ValueError):
        return {"status": "INVALID_JSON"}


def _build_agent_context(workspace: Path, adapter: str, role: str | None, profile: str) -> dict[str, Any]:
    skills_dir = workspace / "skills"
    skills = (
        sorted(e.name for e in skills_dir.iterdir() if e.is_dir())
        if skills_dir.is_dir()
        else "UNKNOWN"
    )
    return {
        "schema": CONTEXT_SOURCE_SCHEMA,
        "client": {"id": adapter or "UNKNOWN"},
        "role": {
            "id": role or "UNKNOWN",
            "capabilities": _read_artifact(workspace / "seif-roles.json", workspace) if role else "UNKNOWN",
        },
        "formation": {
            "profile": profile or "UNKNOWN",
            "declaration": _read_artifact(workspace / "seif-formation.json", workspace),
        },
        "perception": _read_artifact(workspace / "seif-perception.json", workspace),
        "workspace": {
            "root": str(workspace),
            "classification": _read_artifact(workspace / "workspace.seif.json", workspace),
            "config": _read_artifact(workspace / ".seif" / "config.json", workspace),
            "orchestration": _read_artifact(workspace / ".seif" / "orchestration.json", workspace),
            "lease": "UNKNOWN",
        },
        "skills": {
            "task": "UNKNOWN",
            "declared": skills,
            "usable": "UNKNOWN",
        },
    }


def _read_workspace_prompt(workspace: Path, rel: str) -> str:
    _validar_caminho_relativo(rel)
    root_resolved = workspace.resolve()
    target = workspace / rel
    if target.is_symlink() or not target.is_file():
        raise BootManifestError("prompt declarado não encontrado ou inválido")
    if target.stat().st_size > MAX_PROMPT_BYTES:
        raise BootManifestError("prompt excede o tamanho máximo")
    resolved = target.resolve()
    if root_resolved not in resolved.parents:
        raise BootManifestError("prompt fora da raiz do workspace")
    text = resolved.read_text(encoding="utf-8")
    if _contem_segredo(text):
        raise BootManifestError("prompt contém padrão de segredo não permitido")
    return text


def compose_view_context(workspace: Path, surface: str, view_id: str) -> tuple[dict[str, Any], str]:
    plan = build_boot_plan(workspace)
    approach: dict[str, Any] = {
        "surface": surface,
        "view_id": view_id,
        "declared": False,
        "adapter": plan["adapter"]["id"],
        "context_profile": plan["context"]["bootstrap_profile"],
    }
    if plan["context"].get("role"):
        approach["role"] = plan["context"]["role"]
    if plan["context"].get("source"):
        approach["context_source"] = plan["context"]["source"]
    if plan["adapter"].get("model_env"):
        approach["model_env"] = plan["adapter"]["model_env"]

    for view in plan["views"]:
        if view["surface"] == surface and view["view_id"] == view_id:
            approach["declared"] = True
            approach["adapter"] = view["adapter"]
            approach["context_profile"] = view["context_profile"]
            if "prompt" in view:
                approach["prompt"] = view["prompt"]
            if "skill" in view:
                approach["skill"] = view["skill"]
            break

    prompt_body = ""
    if "prompt" in approach:
        prompt_body = _read_workspace_prompt(workspace, approach["prompt"])

    ctx_doc = _build_agent_context(
        workspace,
        approach["adapter"],
        approach.get("role"),
        approach["context_profile"],
    )

    lines = [
        "# SEIF View Chat Context",
        "",
        f"- surface: `{approach['surface']}`",
        f"- view_id: `{approach['view_id']}`",
        f"- declared: `{str(approach['declared']).lower()}`",
        f"- adapter: `{approach['adapter']}`",
        f"- context_profile: `{approach['context_profile']}`",
    ]
    if approach.get("role"):
        lines.append(f"- role: `{approach['role']}`")
    if approach.get("skill"):
        lines.append(f"- skill: `{approach['skill']}`")
    if approach.get("prompt"):
        lines.append(f"- prompt_path: `{approach['prompt']}`")
    if prompt_body.strip():
        lines.extend(["", "## View Prompt", "", prompt_body.strip()])
    lines.extend(
        [
            "",
            "## Agent Context (`seif.agent-context.v1`)",
            "",
            "```json",
            json.dumps(ctx_doc, indent=2, ensure_ascii=False),
            "```",
            "",
        ]
    )
    return approach, "\n".join(lines)
