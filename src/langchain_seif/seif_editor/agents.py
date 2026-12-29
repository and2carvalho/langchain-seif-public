"""Declarative ``Role``, ``Team``, ``FlowBinding``, and ``Remote`` models for ``seif_editor``.

Follows ``INV-CLI-DISCIPLINE``:
- ``Remote`` delegates exclusively to sanctioned ``seif remote`` CLI verbs.
- ``Role.governance_rules()`` delegates to ``seif role governance --json``.
- ``Team.to_layer2_candidate()`` delegates to ``langchain_seif.framework_assets.exportar_layer2_candidato``.
- ``Role.apply()`` delegates to ``seif role propose --charter ... --apply --json``.
- ``Team.apply()`` delegates to ``seif squad create|propose --charter ... --json``.
- Direct writes inside ``.seif/`` (including via symlink targets) are refused.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from langchain_seif.framework_assets import exportar_layer2_candidato, gravar_candidato
from langchain_seif.seif_editor._cli import (
    SeifCommandError,
    SeifEditorError,
    SeifRunner,
    get_runner,
)
from langchain_seif.seif_editor.boot import BootstrapProfile, _reject_secret_like_value

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_LAYER2_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")
_REMOTE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CHARTER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_CLASSIFICATION_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_MAX_DESCRIPTION_LEN = 4000


def _check_charter_id(value: str, field_name: str = "charter") -> str:
    if not isinstance(value, str) or not _CHARTER_ID_RE.fullmatch(value):
        raise ValueError(f"{field_name} inválido: esperado ^[a-z0-9][a-z0-9._-]{{0,63}}$")
    return _reject_secret_like_value(value, field_name)


def _check_objective_file(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 240
        or value.startswith("/")
        or "\\" in value
        or _CONTROL_CHAR_RE.search(value)
        or re.match(r"^[A-Za-z]:", value)
        or any(part in ("", ".", "..") for part in value.split("/"))
    ):
        raise ValueError("objective_file inválido: esperado caminho relativo dentro do workspace")
    return _reject_secret_like_value(value, "objective_file")


def _check_positive_int(value: int | None, field_name: str, *, upper: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > upper:
        raise ValueError(f"{field_name} inválido: esperado inteiro entre 1 e {upper}")
    return value

RemoteScope = Literal["workspace", "sovereign"]


class UnknownToolError(SeifEditorError):
    """Raised when a ``Role`` or ``Team`` references a tool not in the authorized set."""


class _StrictAgentModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _check_id_token(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not _LAYER2_ID_RE.fullmatch(value):
        raise ValueError(f"{field_name} inválido: esperado ^[A-Za-z0-9][A-Za-z0-9._:-]{{0,199}}$")
    return _reject_secret_like_value(value, field_name)


def _check_description(value: str, field_name: str) -> str:
    if len(value) > _MAX_DESCRIPTION_LEN:
        raise ValueError(f"{field_name} excede {_MAX_DESCRIPTION_LEN} caracteres")
    if _CONTROL_CHAR_RE.search(value.replace("\n", "").replace("\t", "")):
        raise ValueError(f"{field_name} não pode conter caracteres de controle")
    return _reject_secret_like_value(value, field_name)


def _check_remote_name(value: str, field_name: str = "remote.name") -> str:
    if not isinstance(value, str) or not _REMOTE_NAME_RE.fullmatch(value):
        raise ValueError(f"{field_name} inválido: esperado ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$")
    return _reject_secret_like_value(value, field_name)


def _normalize_unique_ids(values: tuple[str, ...], field_name: str) -> tuple[str, ...]:
    checked = [_check_id_token(item, field_name) for item in values]
    return tuple(sorted(set(checked)))


def _reject_dot_seif_destination(path: Path | str) -> Path:
    target = Path(path).expanduser()
    if any(part.lower() == ".seif" for part in target.parts):
        raise SeifEditorError("Escrita direta em .seif/ recusada; use verbos oficiais seif gov.")
    if target.is_symlink():
        raise SeifEditorError("Destino de escrita não pode ser symlink.")
    resolved = target.resolve(strict=False)
    if any(part.lower() == ".seif" for part in resolved.parts):
        raise SeifEditorError("Destino resolve para dentro de .seif/; escrita direta recusada.")
    return resolved


class Role(_StrictAgentModel):
    """Declarative agent role aligned with ``seif.layer2.declaration.v0``."""

    id: str
    description: str = ""
    prompt_id: str
    skills: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    capabilities_requested: tuple[str, ...] = ()
    onboarding_profile: BootstrapProfile | None = None

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        return _check_id_token(value, "role.id")

    @field_validator("prompt_id")
    @classmethod
    def _validate_prompt_id(cls, value: str) -> str:
        return _check_id_token(value, "role.prompt_id")

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str) -> str:
        return _check_description(value, "role.description")

    @field_validator("skills")
    @classmethod
    def _validate_skills(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _normalize_unique_ids(value, "role.skills")

    @field_validator("tools")
    @classmethod
    def _validate_tools(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _normalize_unique_ids(value, "role.tools")

    @field_validator("capabilities_requested")
    @classmethod
    def _validate_capabilities(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _normalize_unique_ids(value, "role.capabilities_requested")

    def validate_tools(self, authorized_tools: set[str] | frozenset[str]) -> None:
        """Fail closed if any declared tool is not in ``authorized_tools``."""
        unknown = sorted(set(self.tools) - set(authorized_tools))
        if unknown:
            raise UnknownToolError(f"Role {self.id!r} declara tools não autorizadas/desconhecidas: {unknown}")

    def to_layer2_dict(self) -> dict[str, Any]:
        """Return the ``exportar_layer2_candidato`` role entry (data only; grants no authority)."""
        return {
            "id": self.id,
            "description": self.description,
            "prompt_id": self.prompt_id,
            "skills": list(self.skills),
        }

    @classmethod
    def governance_rules(
        cls,
        *,
        runner: SeifRunner | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        """Load the canonical governance role guidance via ``seif role governance --json``."""
        result = get_runner(runner).run(["role", "governance", "--json"], cwd=cwd, check=True)
        payload = result.json()
        if (
            not isinstance(payload, dict)
            or payload.get("role") != "governance"
            or not isinstance(payload.get("rules"), list)
            or not all(isinstance(item, str) for item in payload["rules"])
        ):
            raise SeifCommandError(
                "seif role governance --json devolveu formato inesperado",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return payload

    def apply(
        self,
        *,
        charter: str,
        workspace: Path | str | None = None,
        capabilities: tuple[str, ...] | None = None,
        classification: str | None = None,
        apply_changes: bool = True,
        executor_id: str | None = None,
        caller_role: str | None = None,
        runner: SeifRunner | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        """Propose (or ``--apply``) this role via ``seif role propose --charter`` (seif-cli#1008/#1011).

        Symmetric with ``Team.apply(apply_changes=...)``: defaults to ``apply_changes=True``.
        The ``seif`` CLI is the final authority (enforces charter limits and records
        ``executor_id``/``caller_role`` as claimed metadata, never as proof of identity).
        """
        charter_id = _check_charter_id(charter, "charter")
        caps_source = self.capabilities_requested if capabilities is None else capabilities
        if not caps_source:
            raise ValueError("Role.apply() exige capabilities (ou capabilities_requested preenchido)")
        clean_caps = _normalize_unique_ids(tuple(caps_source), "role.capabilities")
        args = ["role", "propose", self.id, "--charter", charter_id]
        if workspace is not None:
            args.extend(["--workspace", str(Path(workspace))])
        args.extend(["--capabilities", ",".join(clean_caps), "--json"])
        if classification is not None:
            if not isinstance(classification, str) or not _CLASSIFICATION_RE.fullmatch(classification):
                raise ValueError("classification inválida")
            args.extend(["--classification", classification])
        if apply_changes:
            args.append("--apply")
        if executor_id is not None:
            args.extend(["--executor-id", _check_id_token(executor_id, "executor_id")])
        if caller_role is not None:
            args.extend(["--caller-role", _check_id_token(caller_role, "caller_role")])
        result = get_runner(runner).run(args, cwd=cwd, check=True)
        payload = result.json()
        if (
            not isinstance(payload, dict)
            or payload.get("role_id") != self.id
            or payload.get("charter_id") != charter_id
        ):
            raise SeifCommandError(
                "seif role propose --json devolveu resposta inesperada",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return payload


class FlowBinding(_StrictAgentModel):
    """Declarative step binding linking a ``Role`` to a declared tool action."""

    id: str
    role_id: str
    action: str
    input_ref: str | None = None
    requires_approval: bool = True

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        return _check_id_token(value, "flow.id")

    @field_validator("role_id")
    @classmethod
    def _validate_role_id(cls, value: str) -> str:
        return _check_id_token(value, "flow.role_id")

    @field_validator("action")
    @classmethod
    def _validate_action(cls, value: str) -> str:
        return _check_id_token(value, "flow.action")

    @field_validator("input_ref")
    @classmethod
    def _validate_input_ref(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _check_id_token(value, "flow.input_ref")


class Team(_StrictAgentModel):
    """Declarative team composing ``Role`` definitions, ``FlowBinding`` steps, and named remotes."""

    id: str
    description: str = ""
    roles: tuple[Role, ...]
    flows: tuple[FlowBinding, ...] = ()
    remotes: tuple[str, ...] = ()

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        return _check_id_token(value, "team.id")

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str) -> str:
        return _check_description(value, "team.description")

    @field_validator("remotes")
    @classmethod
    def _validate_remotes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        checked = [_check_remote_name(name, "team.remotes") for name in value]
        return tuple(sorted(set(checked)))

    @model_validator(mode="after")
    def _validate_composition(self) -> Team:
        if not self.roles:
            raise ValueError("Team exige ao menos um Role")
        roles_by_id: dict[str, Role] = {}
        for role in self.roles:
            if role.id in roles_by_id:
                raise ValueError(f"Team {self.id!r}: duplicate role id {role.id!r}")
            roles_by_id[role.id] = role

        seen_flows: set[str] = set()
        for flow in self.flows:
            if flow.id in seen_flows:
                raise ValueError(f"Team {self.id!r}: duplicate flow id {flow.id!r}")
            seen_flows.add(flow.id)
            role = roles_by_id.get(flow.role_id)
            if role is None:
                raise ValueError(f"Flow {flow.id!r} references undeclared role {flow.role_id!r}")
            if flow.action not in role.tools:
                raise ValueError(
                    f"Flow {flow.id!r} references action {flow.action!r} not declared on role {role.id!r}"
                )
        return self

    def validate_tools(self, authorized_tools: set[str] | frozenset[str]) -> None:
        """Fail closed if any role or flow references a tool outside ``authorized_tools``."""
        allowed = set(authorized_tools)
        for role in self.roles:
            role.validate_tools(allowed)
        for flow in self.flows:
            if flow.action not in allowed:
                raise UnknownToolError(f"Flow {flow.id!r} declara tool não autorizada/desconhecida: {flow.action!r}")

    def to_layer2_candidate(
        self,
        *,
        prompts: dict[str, str],
        skills: dict[str, dict[str, Any]],
        source_revision: str,
        prompt_classifications: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Export a ``seif.layer2.declaration.v0`` candidate via ``exportar_layer2_candidato``."""
        if not isinstance(source_revision, str) or not (1 <= len(source_revision.strip()) <= 200) or len(source_revision) > 200:
            raise ValueError("source_revision deve ter entre 1 e 200 caracteres")
        if len(self.roles) > 256:
            raise ValueError("Team excede o limite Layer 2 de 256 roles")
        if isinstance(prompts, dict) and len(prompts) > 256:
            raise ValueError("Declaração Layer 2 excede o limite de 256 prompts")
        for role in self.roles:
            if len(role.skills) > 256:
                raise ValueError(f"Role {role.id!r} excede o limite Layer 2 de 256 skills")
        return exportar_layer2_candidato(
            team={"id": self.id, "description": self.description},
            roles=[role.to_layer2_dict() for role in self.roles],
            prompts=prompts,
            prompt_classifications=prompt_classifications,
            skills=skills,
            source_revision=source_revision,
        )

    def write_layer2_candidate(
        self,
        path: Path | str,
        *,
        prompts: dict[str, str],
        skills: dict[str, dict[str, Any]],
        source_revision: str,
        prompt_classifications: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Write a Layer 2 candidate JSON outside ``.seif/`` and return the emitted document."""
        target = _reject_dot_seif_destination(path)
        candidate = self.to_layer2_candidate(
            prompts=prompts,
            skills=skills,
            source_revision=source_revision,
            prompt_classifications=prompt_classifications,
        )
        gravar_candidato(target, candidate)
        return candidate

    def apply(
        self,
        *,
        charter: str,
        objective_file: str,
        workspace: Path | str | None = None,
        preset: str | None = None,
        max_members: int | None = None,
        budget: int | None = None,
        ttl_seconds: int | None = None,
        classification: str | None = None,
        apply_changes: bool = True,
        executor_id: str | None = None,
        caller_role: str | None = None,
        runner: SeifRunner | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        """Create (or propose when ``apply_changes=False``) this team via ``seif squad create|propose --charter`` (seif-cli#1008/#1011).

        Symmetric with ``Role.apply(apply_changes=...)``: defaults to ``apply_changes=True``.
        When ``preset`` is supplied, the CLI resolves the preset roles (``--roles`` is omitted).
        The ``seif`` CLI is the final authority (resolves ``objective_file`` symlinks inside
        the workspace and records ``executor_id``/``caller_role`` as claimed metadata).
        """
        charter_id = _check_charter_id(charter, "charter")
        obj_file = _check_objective_file(objective_file)
        verb = "create" if apply_changes else "propose"
        args = ["squad", verb, self.id, "--charter", charter_id]
        if workspace is not None:
            args.extend(["--workspace", str(Path(workspace))])
        args.extend(["--objective-file", obj_file, "--json"])
        if preset is not None:
            args.extend(["--preset", _check_id_token(preset, "preset")])
        else:
            args.extend(["--roles", ",".join(role.id for role in self.roles)])
        mm = _check_positive_int(max_members, "max_members", upper=256)
        if mm is not None:
            args.extend(["--max-members", str(mm)])
        bg = _check_positive_int(budget, "budget", upper=10_000_000)
        if bg is not None:
            args.extend(["--budget", str(bg)])
        ttl = _check_positive_int(ttl_seconds, "ttl_seconds", upper=30 * 24 * 3600)
        if ttl is not None:
            args.extend(["--ttl-seconds", str(ttl)])
        if classification is not None:
            if not isinstance(classification, str) or not _CLASSIFICATION_RE.fullmatch(classification):
                raise ValueError("classification inválida")
            args.extend(["--classification", classification])
        if executor_id is not None:
            args.extend(["--executor-id", _check_id_token(executor_id, "executor_id")])
        if caller_role is not None:
            args.extend(["--caller-role", _check_id_token(caller_role, "caller_role")])
        result = get_runner(runner).run(args, cwd=cwd, check=True)
        payload = result.json()
        if (
            not isinstance(payload, dict)
            or payload.get("team_id") != self.id
            or payload.get("charter_id") != charter_id
        ):
            raise SeifCommandError(
                f"seif squad {verb} --json devolveu resposta inesperada",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return payload


@dataclass(frozen=True)
class RemoteEntry:
    """Entry returned by ``seif remote list --json`` (mirrors Go ``remote.Entry``)."""

    name: str
    url: str
    scope: str
    is_default: bool
    token_file: str | None = None


@dataclass(frozen=True)
class RemoteResolution:
    """Result returned by ``seif remote get-default --json`` (mirrors Go ``remote.Resolution``)."""

    url: str
    source: str
    name: str | None = None


class Remote(_StrictAgentModel):
    """Engine remote endpoint backed exclusively by ``seif remote`` CLI verbs."""

    name: str
    url: str
    scope: RemoteScope = "sovereign"
    allow_http: bool = False
    token_file: str | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return _check_remote_name(value, "remote.name")

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        if not isinstance(value, str) or not value or _CONTROL_CHAR_RE.search(value) or any(ch.isspace() for ch in value):
            raise ValueError("remote.url inválida: deve ser URL HTTP(S) sem espaços ou caracteres de controle")
        _reject_secret_like_value(value, "remote.url")
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError("remote.url inválida: deve usar esquema http:// ou https:// com host válido")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("remote.url não pode conter credentials embutidas; use token_file")
        try:
            _ = parsed.port
        except ValueError as exc:
            raise ValueError(f"remote.url inválida: porta inválida ({exc})") from exc
        return value

    @field_validator("token_file")
    @classmethod
    def _validate_token_file(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip() or value != value.strip() or _CONTROL_CHAR_RE.search(value):
            raise ValueError("remote.token_file inválido (não deve ter espaços externos ou caracteres de controle)")
        return _reject_secret_like_value(value, "remote.token_file")

    @model_validator(mode="after")
    def _validate_scheme_policy(self) -> Remote:
        if urlsplit(self.url).scheme.lower() == "http" and not self.allow_http:
            raise ValueError("remote.url com http:// exige allow_http=True explícito")
        return self

    def _scope_flags(self) -> list[str]:
        return ["--workspace"] if self.scope == "workspace" else ["--global"]

    def add(
        self,
        *,
        runner: SeifRunner | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        """Register this remote via ``seif remote add``."""
        args = ["remote", "add", self.name, self.url, *self._scope_flags()]
        if self.allow_http:
            args.append("--allow-http")
        if self.token_file is not None:
            args.extend(["--token-file", self.token_file])
        args.append("--json")
        result = get_runner(runner).run(args, cwd=cwd, check=True)
        payload = result.json()
        if not isinstance(payload, dict) or payload.get("action") != "add":
            raise SeifCommandError(
                "seif remote add --json devolveu resposta inesperada",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return payload

    def remove(
        self,
        *,
        runner: SeifRunner | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        """Remove this remote via ``seif remote remove``."""
        args = ["remote", "remove", self.name, *self._scope_flags(), "--json"]
        result = get_runner(runner).run(args, cwd=cwd, check=True)
        payload = result.json()
        if not isinstance(payload, dict) or payload.get("action") != "remove":
            raise SeifCommandError(
                "seif remote remove --json devolveu resposta inesperada",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return payload

    def rename(
        self,
        new_name: str,
        *,
        runner: SeifRunner | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        """Rename this remote via ``seif remote rename``."""
        target_name = _check_remote_name(new_name, "new_name")
        args = ["remote", "rename", self.name, target_name, *self._scope_flags(), "--json"]
        result = get_runner(runner).run(args, cwd=cwd, check=True)
        payload = result.json()
        if not isinstance(payload, dict) or payload.get("action") != "rename":
            raise SeifCommandError(
                "seif remote rename --json devolveu resposta inesperada",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return payload

    def set_default(
        self,
        *,
        runner: SeifRunner | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        """Mark this remote as default for its scope via ``seif remote set-default``."""
        args = ["remote", "set-default", self.name, *self._scope_flags(), "--json"]
        result = get_runner(runner).run(args, cwd=cwd, check=True)
        payload = result.json()
        if not isinstance(payload, dict) or payload.get("action") != "set-default":
            raise SeifCommandError(
                "seif remote set-default --json devolveu resposta inesperada",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return payload

    @classmethod
    def list(
        cls,
        *,
        runner: SeifRunner | None = None,
        cwd: Path | None = None,
    ) -> list[RemoteEntry]:
        """List merged remotes via ``seif remote list --json``."""
        result = get_runner(runner).run(["remote", "list", "--json"], cwd=cwd, check=True)
        payload = result.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
            raise SeifCommandError(
                "seif remote list --json devolveu campo 'entries' ausente ou inválido",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        entries: list[RemoteEntry] = []
        for idx, raw in enumerate(payload["entries"]):
            if not isinstance(raw, dict):
                raise SeifCommandError(
                    f"seif remote list --json: entries[{idx}] não é objeto",
                    argv=result.argv,
                    returncode=result.returncode,
                    stdout=result.stdout,
                    stderr=result.stderr,
                )
            name = raw.get("name")
            url = raw.get("url")
            scope = raw.get("scope")
            is_default = raw.get("is_default")
            token_file = raw.get("token_file")
            if (
                not isinstance(name, str)
                or not name
                or not isinstance(url, str)
                or not url
                or not isinstance(scope, str)
                or not scope
                or not isinstance(is_default, bool)
                or (token_file is not None and not isinstance(token_file, str))
            ):
                raise SeifCommandError(
                    f"seif remote list --json: entries[{idx}] com campos ausentes ou de tipo inválido",
                    argv=result.argv,
                    returncode=result.returncode,
                    stdout=result.stdout,
                    stderr=result.stderr,
                )
            entries.append(
                RemoteEntry(
                    name=name,
                    url=url,
                    scope=scope,
                    is_default=is_default,
                    token_file=token_file,
                )
            )
        return entries

    @classmethod
    def get_default(
        cls,
        *,
        runner: SeifRunner | None = None,
        cwd: Path | None = None,
    ) -> RemoteResolution:
        """Resolve active engine URL via ``seif remote get-default --json``.

        Forwards the caller's actual ``SEIF_ENGINE_URL`` (or ``""`` if unset) so
        cached defaults from ``ambiente_seif()`` cannot mask either configured
        remotes or an explicit caller environment override.
        """
        env_extra = {"SEIF_ENGINE_URL": os.environ.get("SEIF_ENGINE_URL", "")}
        result = get_runner(runner).run(
            ["remote", "get-default", "--json"],
            cwd=cwd,
            check=True,
            env_extra=env_extra,
        )
        payload = result.json()
        url = payload.get("url") if isinstance(payload, dict) else None
        source = payload.get("source") if isinstance(payload, dict) else None
        name = payload.get("name") if isinstance(payload, dict) else None
        if (
            not isinstance(url, str)
            or not url
            or not isinstance(source, str)
            or not source
            or (name is not None and not isinstance(name, str))
        ):
            raise SeifCommandError(
                "seif remote get-default --json devolveu formato inesperado",
                argv=result.argv,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return RemoteResolution(url=url, source=source, name=name or None)


__all__ = [
    "FlowBinding",
    "Remote",
    "RemoteEntry",
    "RemoteResolution",
    "RemoteScope",
    "Role",
    "Team",
    "UnknownToolError",
]
