"""``Boot``, ``View``, and unified ``Studio`` surface models for ``seif.boot.v1``."""

from __future__ import annotations

import json
import os
import re
import tempfile
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from langchain_seif.seif_editor._cli import (
    BootValidationError,
    SeifCommandError,
    SeifRunner,
    extract_diagnostics,
    get_runner,
    resolve_workspace_arg,
    resolve_workspace_dir,
)

AdapterId = Literal["opencode", "claude-code", "codex", "gemini", "antigravity"]
BootstrapProfile = Literal["minimal", "standard", "full"]
SurfaceName = Literal["workstation", "studio"]

_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_SKILL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_SECRET_VALUE_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bBearer\s+\S{10,}", re.IGNORECASE),
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def _reject_secret_like_value(value: str, field_name: str) -> str:
    for pattern in _SECRET_VALUE_PATTERNS:
        if pattern.search(value):
            raise ValueError(f"{field_name} contém padrão semelhante a segredo literal (recusado)")
    return value


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise BootValidationError(f"Chave JSON duplicada em init.seif: '{key}'")
        seen[key] = value
    return seen


def _format_pydantic_errors(exc: ValidationError) -> list[str]:
    diagnostics: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ())) or "<root>"
        diagnostics.append(f"{loc}: {err.get('msg', 'valor inválido')}")
    return diagnostics


class _StrictBootModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class AdapterConfig(_StrictBootModel):
    """Adapter declaration inside ``seif.boot.v1``."""

    id: AdapterId = "opencode"
    model_env: str | None = None

    @field_validator("model_env")
    @classmethod
    def _validate_model_env(cls, value: str | None) -> str | None:
        if value is None:
            return None
        _reject_secret_like_value(value, "adapter.model_env")
        if not _ENV_NAME_RE.match(value):
            raise ValueError(
                "adapter.model_env deve ser nome de variável de ambiente (^[A-Z][A-Z0-9_]*$)"
            )
        return value


class ContextConfig(_StrictBootModel):
    """Context declaration inside ``seif.boot.v1``."""

    source: Literal["seif.agent-context.v1"] = "seif.agent-context.v1"
    bootstrap_profile: BootstrapProfile = "standard"
    role: str | None = None

    @field_validator("role")
    @classmethod
    def _validate_role(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("context.role não pode ser vazio")
        return _reject_secret_like_value(stripped, "context.role")


class RoomConfig(_StrictBootModel):
    """Room declaration inside ``seif.boot.v1``."""

    enabled: bool = True
    scope: Literal["workspace-only"] = "workspace-only"


class View(_StrictBootModel):
    """Single view entry in ``views[]`` of ``seif.boot.v1``."""

    surface: SurfaceName
    view_id: str
    adapter: AdapterId | None = None
    prompt: str | None = None
    skill: str | None = None
    context_profile: BootstrapProfile | None = None

    @field_validator("view_id")
    @classmethod
    def _validate_view_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("view_id não pode ser vazio")
        return _reject_secret_like_value(stripped, "view_id")

    @field_validator("prompt")
    @classmethod
    def _validate_prompt(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _CONTROL_CHAR_RE.search(value):
            raise ValueError("prompt não pode conter caracteres de controle")
        if "\\" in value:
            raise ValueError("prompt deve usar '/' e não pode conter '\\'")
        stripped = value.strip()
        if not stripped:
            raise ValueError("prompt não pode ser vazio")
        if stripped == ".":
            raise ValueError("prompt não pode ser '.'")
        _reject_secret_like_value(stripped, "prompt")
        if stripped.startswith("/") or ":" in stripped.split("/")[0]:
            raise ValueError("prompt deve ser caminho relativo na shelter, sem '/' inicial")
        parts = Path(stripped).parts
        if ".." in parts:
            raise ValueError("prompt não pode conter traversal '..'")
        return stripped

    @field_validator("skill")
    @classmethod
    def _validate_skill(cls, value: str | None) -> str | None:
        if value is None:
            return None
        _reject_secret_like_value(value, "skill")
        if not _SKILL_ID_RE.match(value):
            raise ValueError("skill deve casar com ^[a-z0-9][a-z0-9-]*$")
        return value

    @model_validator(mode="after")
    def _validate_exactly_one_target(self) -> View:
        has_prompt = self.prompt is not None
        has_skill = self.skill is not None
        if has_prompt == has_skill:
            raise ValueError("View exige exatamente um de 'prompt' ou 'skill'")
        return self

    def to_manifest_dict(self) -> dict[str, Any]:
        """Serialize view entry omitting unset optional fields."""
        return self.model_dump(exclude_none=True)


@dataclass(frozen=True)
class BootPlan:
    """Resolved boot plan returned by ``seif boot plan --json`` (``seif.boot-plan.v1``).

    Every section is typed with the same models used by ``Boot``. ``raw`` keeps the
    untouched CLI payload for callers that still read dictionary keys.
    """

    schema: str
    adapter: AdapterConfig
    context: ContextConfig
    room: RoomConfig
    views: tuple[View, ...]
    secrets: tuple[str, ...]
    files: tuple[Any, ...]
    required_env: tuple[str, ...]
    missing_env: tuple[str, ...]
    raw: dict[str, Any]

    @property
    def bootstrap_profile(self) -> BootstrapProfile:
        """Resolved bootstrap profile (``context.bootstrap_profile``)."""
        return self.context.bootstrap_profile

    @classmethod
    def from_cli_payload(cls, payload: dict[str, Any]) -> BootPlan:
        """Parse and validate a ``seif.boot-plan.v1`` dictionary."""
        schema = str(payload.get("schema") or "seif.boot-plan.v1")
        if schema != "seif.boot-plan.v1":
            raise SeifCommandError(
                f"Schema inesperado em seif boot plan: {schema!r} (esperado 'seif.boot-plan.v1')"
            )
        adapter = AdapterConfig.model_validate(payload.get("adapter") or {})
        context = ContextConfig.model_validate(payload.get("context") or {})
        room = RoomConfig.model_validate(payload.get("room") or {})
        secrets = tuple(str(v) for v in (payload.get("secrets") or ()))
        raw_views = payload.get("views") or []
        views = tuple(View.model_validate(item) for item in raw_views)
        files = tuple(payload.get("files") or payload.get("generated_files") or ())
        raw_required = payload.get("required_envs")
        if raw_required is None:
            raw_required = payload.get("required_env")
        raw_missing = payload.get("missing_envs")
        if raw_missing is None:
            raw_missing = payload.get("missing_env")
        required_env = tuple(str(v) for v in (raw_required or ()))
        missing_env = tuple(str(v) for v in (raw_missing or ()))
        return cls(
            schema=schema,
            adapter=adapter,
            context=context,
            room=room,
            views=views,
            secrets=secrets,
            files=files,
            required_env=required_env,
            missing_env=missing_env,
            raw=dict(payload),
        )


@dataclass(frozen=True)
class BootApplyResult:
    """Result returned by ``Boot.apply()`` / ``seif boot apply``."""

    config_path: Path | None
    stdout: str
    argv: tuple[str, ...]
    raw: dict[str, Any] | None = None


class Boot(_StrictBootModel):
    """Typed declarative view over ``init.seif`` (``seif.boot.v1``) and ``seif boot``."""

    schema_id: Literal["seif.boot.v1"] = Field(default="seif.boot.v1", alias="schema")
    adapter: AdapterConfig = Field(default_factory=AdapterConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    room: RoomConfig = Field(default_factory=RoomConfig)
    views: list[View] = Field(default_factory=list)
    secrets: list[str] = Field(default_factory=list)

    workspace: Any = Field(default=None, exclude=True)
    plan: BootPlan | None = Field(default=None, exclude=True)
    runner: Any = Field(default=None, exclude=True)

    @field_validator("secrets")
    @classmethod
    def _validate_secrets(cls, values: list[str]) -> list[str]:
        seen: set[str] = set()
        for name in values:
            _reject_secret_like_value(name, "secrets[]")
            if not _ENV_NAME_RE.match(name):
                raise ValueError(
                    f"secrets[] aceita apenas nomes de env (^[A-Z][A-Z0-9_]*$), recebido {name!r}"
                )
            if name in seen:
                raise ValueError(f"secrets[] contém nome duplicado: {name!r}")
            seen.add(name)
        return values

    @model_validator(mode="after")
    def _validate_unique_views(self) -> Boot:
        seen: set[tuple[str, str]] = set()
        for view in self.views:
            key = (view.surface, view.view_id)
            if key in seen:
                raise ValueError(f"views[] contém par (surface, view_id) duplicado: {key}")
            seen.add(key)
        return self

    @classmethod
    def from_json(
        cls,
        raw_json: str,
        *,
        workspace: Any = None,
        runner: SeifRunner | None = None,
    ) -> Boot:
        """Parse ``init.seif`` JSON with fail-closed duplicate-key and schema checks."""
        try:
            data = json.loads(raw_json, object_pairs_hook=_reject_duplicate_json_keys)
        except BootValidationError:
            raise
        except ValueError as exc:
            raise BootValidationError(
                f"init.seif JSON inválido: {exc}",
                diagnostics=[str(exc)],
            ) from exc
        if not isinstance(data, dict):
            raise BootValidationError(
                "init.seif deve ser um objeto JSON",
                diagnostics=["raiz deve ser objeto JSON"],
            )
        try:
            boot = cls.model_validate(data)
        except ValidationError as exc:
            diags = _format_pydantic_errors(exc)
            raise BootValidationError(
                "init.seif inválido: " + "; ".join(diags),
                diagnostics=diags,
            ) from exc

        missing_required: list[str] = []
        for req_key in ("schema", "adapter", "context", "room"):
            if req_key not in data:
                missing_required.append(f"{req_key}: Field required")
        if isinstance(data.get("adapter"), dict) and "id" not in data["adapter"]:
            missing_required.append("adapter.id: Field required")
        if isinstance(data.get("context"), dict):
            for req_key in ("source", "bootstrap_profile"):
                if req_key not in data["context"]:
                    missing_required.append(f"context.{req_key}: Field required")
        if isinstance(data.get("room"), dict):
            for req_key in ("enabled", "scope"):
                if req_key not in data["room"]:
                    missing_required.append(f"room.{req_key}: Field required")
        if missing_required:
            raise BootValidationError(
                "init.seif inválido: " + "; ".join(missing_required),
                diagnostics=missing_required,
            )

        boot.workspace = workspace
        boot.runner = runner
        return boot

    @classmethod
    def load(
        cls,
        workspace: Any = None,
        *,
        runner: SeifRunner | None = None,
    ) -> Boot:
        """Read-only load of ``seif boot plan --json`` without writing to disk.

        Preserves declared ``init.seif`` fields when the manifest exists on disk,
        attaching the resolved ``seif.boot-plan.v1`` payload to ``boot.plan``.
        """
        cli = get_runner(runner)
        ws_arg = resolve_workspace_arg(workspace)
        args = ["boot", "plan", "--json"]
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])
        result = cli.run(args)
        payload = result.json()
        if not isinstance(payload, dict):
            raise SeifCommandError(
                "seif boot plan devolveu resposta não-objeto",
                argv=result.argv,
                stdout=result.stdout,
            )
        try:
            plan = BootPlan.from_cli_payload(payload)
        except ValidationError as exc:
            diags = _format_pydantic_errors(exc)
            raise BootValidationError(
                "Plano de boot inválido: " + "; ".join(diags),
                argv=result.argv,
                stdout=result.stdout,
                diagnostics=diags,
            ) from exc

        ws_dir = resolve_workspace_dir(workspace)
        if ws_dir is None and isinstance(payload.get("workspace"), str):
            candidate = Path(payload["workspace"])
            if candidate.is_dir():
                ws_dir = candidate
        if ws_dir is not None and payload.get("manifest_present", True):
            manifest_path = ws_dir / "init.seif"
            if manifest_path.is_file():
                declared = cls.from_json(
                    manifest_path.read_text(encoding="utf-8"),
                    workspace=workspace,
                    runner=cli,
                )
                declared.plan = plan
                return declared

        return cls(
            adapter=plan.adapter,
            context=plan.context,
            room=plan.room,
            views=list(plan.views),
            secrets=list(plan.secrets),
            workspace=workspace,
            plan=plan,
            runner=cli,
        )

    def to_manifest_dict(self) -> dict[str, Any]:
        """Serialize this ``Boot`` configuration to a ``seif.boot.v1`` dictionary."""
        payload: dict[str, Any] = {
            "schema": self.schema_id,
            "adapter": self.adapter.model_dump(exclude_none=True),
            "context": self.context.model_dump(exclude_none=True),
            "room": self.room.model_dump(exclude_none=True),
            "views": [view.to_manifest_dict() for view in self.views],
            "secrets": list(self.secrets),
        }
        return payload

    def to_json(self, *, indent: int = 2) -> str:
        """Serialize this ``Boot`` configuration to UTF-8 ``init.seif`` JSON."""
        return json.dumps(self.to_manifest_dict(), indent=indent, ensure_ascii=False) + "\n"

    def _resolve_target_dir(self, workspace: Any) -> Path:
        target = workspace if workspace is not None else self.workspace
        ws_dir = resolve_workspace_dir(target)
        if ws_dir is not None:
            resolved = ws_dir.expanduser().resolve()
            if ".seif" in resolved.parts:
                raise BootValidationError(
                    "init.seif nunca pode ficar dentro de .seif/ (c17-rt-boot-manifest-design)",
                    diagnostics=["init.seif deve ficar na raiz do projeto (shelter)"],
                )
            return resolved
        ws_arg = resolve_workspace_arg(target)
        if ws_arg is not None:
            cli = get_runner(self.runner)
            result = cli.run(["workspace", "describe", "--json", ws_arg])
            payload = result.json()
            root = payload.get("root") if isinstance(payload, dict) else None
            if isinstance(root, str) and root.strip():
                return Path(root).expanduser().resolve()
        raise BootValidationError(
            "Workspace de destino não resolvido para gravar init.seif",
            diagnostics=["informe um diretório de workspace válido ou Project"],
        )

    def validate(
        self,
        workspace: Any = None,
        *,
        runner: SeifRunner | None = None,
    ) -> dict[str, Any]:
        """Run ``seif boot validate`` and surface configuration diagnostics clearly."""
        cli = get_runner(runner or self.runner)
        target = workspace if workspace is not None else self.workspace
        ws_arg = resolve_workspace_arg(target)
        args = ["boot", "validate"]
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])
        result = cli.run(args, check=False)
        if result.returncode != 0:
            diags = extract_diagnostics(result.stdout, result.stderr)
            detail = "; ".join(diags) if diags else f"exit code {result.returncode}"
            raise BootValidationError(
                f"seif boot validate rejeitou a configuração: {detail}",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
                diagnostics=diags,
            )
        text = result.stdout.strip()
        parsed: dict[str, Any] | None = None
        if text.startswith("{"):
            try:
                candidate = json.loads(text)
            except ValueError:
                candidate = None
            if isinstance(candidate, dict):
                parsed = candidate
        if parsed is None:
            return {"ok": True, "stdout": text}

        # Exit 0 is not enough: the CLI may report problems in ``diagnostics``
        # (absent means none) or flag ``ok: false``. Both fail closed.
        raw_diags = parsed.get("diagnostics")
        if raw_diags is None:
            diags: list[str] = []
        elif isinstance(raw_diags, list):
            diags = [str(item) for item in raw_diags]
        else:
            diags = [str(raw_diags)]
        if diags or parsed.get("ok") is False:
            detail = "; ".join(diags) if diags else "ok=false"
            raise BootValidationError(
                f"seif boot validate rejeitou a configuração: {detail}",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
                diagnostics=diags or ["ok=false"],
            )
        return parsed

    def save(
        self,
        workspace: Any = None,
        *,
        validate: bool = True,
        runner: SeifRunner | None = None,
    ) -> Path:
        """Validate candidate ``init.seif`` in staging and atomically persist it."""
        # Re-validate model invariants before generating JSON.
        try:
            Boot.model_validate(self.to_manifest_dict())
        except ValidationError as exc:
            diags = _format_pydantic_errors(exc)
            raise BootValidationError(
                "Configuração Boot inválida: " + "; ".join(diags),
                diagnostics=diags,
            ) from exc

        target_dir = self._resolve_target_dir(workspace)
        manifest_path = target_dir / "init.seif"
        rendered = self.to_json()

        if validate:
            with tempfile.TemporaryDirectory(prefix="seif-boot-validate-") as staging_dir:
                staging_path = Path(staging_dir)
                (staging_path / "init.seif").write_text(rendered, encoding="utf-8")
                self.validate(staging_path, runner=runner)

        fd, tmp_name = tempfile.mkstemp(
            prefix=".init.seif.",
            suffix=".tmp",
            dir=str(target_dir),
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(rendered)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, manifest_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        return manifest_path

    def apply(
        self,
        workspace: Any = None,
        *,
        out_dir: str | Path | None = None,
        runner: SeifRunner | None = None,
    ) -> BootApplyResult:
        """Materialize boot artifacts via ``seif boot apply``."""
        cli = get_runner(runner or self.runner)
        target = workspace if workspace is not None else self.workspace
        ws_arg = resolve_workspace_arg(target)
        args = ["boot", "apply"]
        if ws_arg is not None:
            args.extend(["--workspace", ws_arg])
        if out_dir is not None:
            args.extend(["--out-dir", str(out_dir)])
        result = cli.run(args)
        stdout = result.stdout.strip()
        raw_json: dict[str, Any] | None = None
        config_path: Path | None = None
        if stdout.startswith("{"):
            try:
                parsed = json.loads(stdout)
                if isinstance(parsed, dict):
                    raw_json = parsed
                    cfg = parsed.get("config_path") or parsed.get("opencode_config")
                    if isinstance(cfg, str) and cfg.strip():
                        config_path = Path(cfg.strip())
            except ValueError:
                pass
        elif stdout:
            last_line = stdout.splitlines()[-1].strip()
            if last_line:
                config_path = Path(last_line)
        return BootApplyResult(
            config_path=config_path,
            stdout=stdout,
            argv=result.argv,
            raw=raw_json,
        )


@dataclass(frozen=True)
class BootPreset:
    """Named Python preset defining views and profile for a surface."""

    name: str
    surface: SurfaceName
    views: tuple[View, ...]
    bootstrap_profile: BootstrapProfile = "standard"
    adapter: AdapterId | None = None
    model_env: str | None = None
    role: str | None = None
    secrets: tuple[str, ...] = ()

    def apply_to(self, boot: Boot) -> Boot:
        """Return a new ``Boot`` applying this preset to ``boot`` without touching disk."""
        other_views = [v for v in boot.views if v.surface != self.surface]
        merged_views = [*other_views, *self.views]

        adapter_cfg = boot.adapter.model_copy()
        if self.adapter is not None:
            adapter_cfg.id = self.adapter
        if self.model_env is not None:
            adapter_cfg.model_env = self.model_env

        context_cfg = boot.context.model_copy()
        context_cfg.bootstrap_profile = self.bootstrap_profile
        if self.role is not None:
            context_cfg.role = self.role

        merged_secrets = list(dict.fromkeys([*boot.secrets, *self.secrets]))

        return Boot(
            schema=boot.schema_id,
            adapter=adapter_cfg,
            context=context_cfg,
            room=boot.room.model_copy(),
            views=merged_views,
            secrets=merged_secrets,
            workspace=boot.workspace,
            plan=boot.plan,
            runner=boot.runner,
        )


WORKSTATION_REMOVAL_DATE = "2027-01-31"

_LEGACY_STUDIO_VIEW_IDS = {
    "home": "/",
    "graph": "/graph",
    "mundo": "/explore",
}
_LEGACY_STUDIO_SKILLS = {
    "seif-workstation-home": "seif-studio-home",
    "seif-workstation-graph": "seif-studio-graph",
    "seif-workstation-explore": "seif-studio-explore",
}


def _studio_compatible_boot(boot: Boot) -> Boot:
    """Normalize known legacy Workstation views in memory before merging a Studio preset."""
    views = []
    changed = False
    for view in boot.views:
        if view.surface != "workstation":
            views.append(view)
            continue
        skill = _LEGACY_STUDIO_SKILLS.get(view.skill, view.skill)
        view_id = _LEGACY_STUDIO_VIEW_IDS.get(view.view_id, view.view_id)
        views.append(view.model_copy(update={"surface": "studio", "view_id": view_id, "skill": skill}))
        changed = True
    return boot.model_copy(update={"views": views}) if changed else boot


class SurfaceBootManager:
    """Class/instance accessor ``<Surface>.boot`` for loading, saving, and applying presets.

    Defaults to ``Studio`` (the unified surface, rule 21). Passing the deprecated
    ``Workstation`` alias emits a ``DeprecationWarning`` and boots ``Studio`` instead.
    """

    def __init__(
        self,
        surface_cls: type[Surface] | None = None,
        *,
        _warning_stacklevel: int = 2,
    ) -> None:
        resolved = Studio if surface_cls is None else surface_cls
        if resolved is Workstation:
            warnings.warn(
                f"Workstation está deprecado (remoção em {WORKSTATION_REMOVAL_DATE}); "
                "SurfaceBootManager usa Studio como superfície única.",
                DeprecationWarning,
                stacklevel=_warning_stacklevel,
            )
            resolved = Studio
        self.surface_cls = resolved

    @property
    def presets(self) -> dict[str, BootPreset]:
        return dict(self.surface_cls.presets)

    def build(
        self,
        *,
        preset: str,
        workspace: Any = None,
        runner: SeifRunner | None = None,
    ) -> Boot:
        """Build a ``Boot`` purely from a Python preset declaration."""
        preset_obj = self.surface_cls.get_preset(preset)
        base = Boot(workspace=workspace, runner=runner)
        return preset_obj.apply_to(base)

    def load(
        self,
        *,
        preset: str | None = None,
        workspace: Any = None,
        runner: SeifRunner | None = None,
    ) -> Boot:
        """Read-only load of ``seif boot plan --json`` with optional in-memory preset."""
        boot = Boot.load(workspace, runner=runner)
        if issubclass(self.surface_cls, Studio):
            boot = _studio_compatible_boot(boot)
        if preset is None:
            return boot
        preset_obj = self.surface_cls.get_preset(preset)
        return preset_obj.apply_to(boot)

    def save(
        self,
        *,
        preset: str,
        workspace: Any,
        validate: bool = True,
        runner: SeifRunner | None = None,
    ) -> Path:
        """Generate ``init.seif`` from a preset ``Boot`` and validate via ``seif boot validate``.

        .. deprecated::
            Prefer the instance form, which makes the target explicit::

                Studio.boot.load(preset="compose", workspace=ws).save(ws)
        """
        warnings.warn(
            "Surface.boot.save(preset=...) está obsoleto; use "
            "Surface.boot.load(preset=..., workspace=...).save(workspace)",
            DeprecationWarning,
            stacklevel=2,
        )
        boot = self.load(preset=preset, workspace=workspace, runner=runner)
        return boot.save(workspace, validate=validate, runner=runner)

    def apply(
        self,
        *,
        preset: str | None = None,
        workspace: Any = None,
        out_dir: str | Path | None = None,
        persist: bool = False,
        runner: SeifRunner | None = None,
    ) -> BootApplyResult:
        """Apply boot configuration via ``seif boot apply``.

        When ``preset`` is provided, ``persist=True`` is required because
        ``seif boot apply`` reads ``init.seif`` from disk and does not accept an
        unpersisted in-memory manifest.
        """
        if preset is not None and not persist:
            raise BootValidationError(
                "SurfaceBootManager.apply(preset=...) exige persist=True: 'seif boot apply' lê init.seif em disco e não aplica composição apenas em memória",
                diagnostics=[
                    "passe persist=True para validar e gravar init.seif antes de executar 'seif boot apply', ou preset=None para aplicar o manifesto atual em disco"
                ],
            )
        boot = self.load(preset=preset, workspace=workspace, runner=runner)
        if persist:
            boot.save(workspace, validate=True, runner=runner)
        return boot.apply(workspace, out_dir=out_dir, runner=runner)


class _SurfaceBootDescriptor:
    def __get__(
        self,
        instance: Surface | None,
        owner: type[Surface],
    ) -> SurfaceBootManager:
        return SurfaceBootManager(owner, _warning_stacklevel=3)


class Surface:
    """Base class for the unified ``Studio`` surface and project subclasses."""

    surface: ClassVar[SurfaceName]
    presets: ClassVar[dict[str, BootPreset]] = {}
    boot: ClassVar[SurfaceBootManager] = _SurfaceBootDescriptor()  # type: ignore[assignment]

    @classmethod
    def get_preset(cls, name: str) -> BootPreset:
        """Return a declared preset by name, failing closed when unknown."""
        if name not in cls.presets:
            available = ", ".join(sorted(cls.presets)) or "<nenhum>"
            raise KeyError(
                f"Preset '{name}' não declarado em {cls.__name__} (disponíveis: {available})"
            )
        return cls.presets[name]


class Studio(Surface):
    """Unified SEIF Studio surface with named Python boot presets (rule 21)."""

    surface: ClassVar[SurfaceName] = "studio"
    presets: ClassVar[dict[str, BootPreset]] = {
        "home": BootPreset(
            name="home",
            surface="studio",
            bootstrap_profile="standard",
            views=(
                View(
                    surface="studio",
                    view_id="/",
                    skill="seif-studio-home",
                    context_profile="standard",
                ),
            ),
        ),
        "compose": BootPreset(
            name="compose",
            surface="studio",
            bootstrap_profile="standard",
            views=(
                View(
                    surface="studio",
                    view_id="/",
                    prompt="prompts/studio-compose.md",
                    context_profile="standard",
                ),
            ),
        ),
        "graph": BootPreset(
            name="graph",
            surface="studio",
            bootstrap_profile="standard",
            views=(
                View(
                    surface="studio",
                    view_id="/graph",
                    skill="seif-studio-graph",
                    context_profile="standard",
                ),
            ),
        ),
        "explore": BootPreset(
            name="explore",
            surface="studio",
            bootstrap_profile="minimal",
            views=(
                View(
                    surface="studio",
                    view_id="/explore",
                    skill="seif-studio-explore",
                    context_profile="minimal",
                ),
            ),
        ),
    }


class Workstation(Studio):
    """Deprecated alias for :class:`Studio` (scheduled for removal on ``2027-01-31``)."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        warnings.warn(
            f"Workstation está deprecado (remoção em {WORKSTATION_REMOVAL_DATE}); "
            "herde de Studio.",
            DeprecationWarning,
            stacklevel=2,
        )
        super().__init_subclass__(**kwargs)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        warnings.warn(
            f"Workstation está deprecado (remoção em {WORKSTATION_REMOVAL_DATE}); "
            "use Studio.",
            DeprecationWarning,
            stacklevel=2,
        )
        super().__init__(*args, **kwargs)
