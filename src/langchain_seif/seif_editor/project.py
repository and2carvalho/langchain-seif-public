"""``Project`` model backed by ``seif workspace`` and ``seif init`` (INV-CLI-DISCIPLINE).

Environment Object Model (G3 slice): read-only Project resource enumeration
and inspection via canonical ``seif`` CLI verbs and declarative manifests.

G3.2 Contract-Driven Asset Slice (R1-R9): adds asset-specific canonical
inspection with Go-compatible references, UNKNOWN preservation, and
semantic consistency.
"""

from __future__ import annotations

import json
import logging
import re
import stat
import subprocess
import sys
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from langchain_seif.canonico import canonico, digest_json
from langchain_seif.seif_editor._cli import SeifCommandError, SeifRunner, get_runner

logger = logging.getLogger(__name__)

COMPOSITION_SCHEMA_V1 = "seif.composition.v1"
LEGACY_COMPOSITION_SCHEMA_V1 = "seif-composition.v1"
OBJECT_REF_SCHEMA_V1 = "seif.object-ref.v1"
SOURCE_COMPOSITION_LOCK_SCHEMA_V1 = "seif.runtime.source-composition-lock.v1"

_COMPOSITION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_COMPOSITION_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_COMPOSITION_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_COMPOSITION_REQUIRED_KEYS = frozenset({
    "schema",
    "id",
    "scope",
    "version",
    "digest",
    "target_ref",
    "project_ref",
    "composition_lock",
    "build_profile_ref",
    "members",
})
_COMPOSITION_PROTOCOL_INPUT_KEYS = frozenset({
    "id",
    "scope",
    "version",
    "target_ref",
    "project_ref",
    "composition_lock",
    "members",
})


def _warn_legacy_composition_schema(context: str, *, stacklevel: int = 3) -> None:
    msg = (
        f"Legacy composition schema {LEGACY_COMPOSITION_SCHEMA_V1!r} accepted for read "
        f"compatibility ({context}); writers emit only {COMPOSITION_SCHEMA_V1!r}."
    )
    logger.warning(msg)
    warnings.warn(msg, DeprecationWarning, stacklevel=stacklevel)


def _to_plain_json(value: Any, label: str = "value") -> Any:
    """Recursively copy ``Mapping``/``list``/``tuple`` trees into plain JSON dicts/lists."""
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, str):
            try:
                value.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ValueError(f"Invalid {label}: contains lone UTF-16 surrogate") from exc
        return value
    if isinstance(value, Mapping):
        plain: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError(f"Invalid {label}: non-string object key {k!r}")
            try:
                k.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ValueError(f"Invalid {label}: key contains lone UTF-16 surrogate") from exc
            plain[k] = _to_plain_json(v, f"{label}.{k}")
        return plain
    if isinstance(value, (list, tuple)):
        return [_to_plain_json(item, f"{label}[{idx}]") for idx, item in enumerate(value)]
    return value


def _check_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not (1 <= len(value) <= 512) or _COMPOSITION_CTRL_RE.search(value):
        raise ValueError(f"Invalid {label}: expected non-empty printable text (1..512 chars)")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"Invalid {label}: contains lone UTF-16 surrogate") from exc
    return value


def _check_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not (1 <= len(value) <= 128) or not _COMPOSITION_ID_RE.fullmatch(value):
        raise ValueError(f"Invalid {label}: expected pattern ^[a-z0-9][a-z0-9._-]*$ (1..128 chars)")
    return value


def _check_digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _COMPOSITION_DIGEST_RE.fullmatch(value):
        raise ValueError(f"Invalid {label}: expected sha256:<64 hex chars>")
    return value


def _check_closed_keys(mapping: Any, required: frozenset[str], optional: frozenset[str], label: str) -> Mapping[str, Any]:
    if not isinstance(mapping, Mapping):
        raise ValueError(f"Invalid {label}: expected object")
    for k in mapping.keys():
        if not isinstance(k, str):
            raise ValueError(f"Invalid {label}: unexpected non-string property {k!r}")
    keys = set(mapping.keys())
    missing = required - keys
    extra = keys - required - optional
    if missing:
        raise ValueError(f"Invalid {label}: missing required properties {sorted(missing)}")
    if extra:
        raise ValueError(f"Invalid {label}: unexpected properties {sorted(repr(k) for k in extra)}")
    return mapping


def _check_scope(value: Any, label: str) -> Mapping[str, Any]:
    scope = _check_closed_keys(value, frozenset({"kind", "id"}), frozenset(), label)
    _check_text(scope["kind"], f"{label}.kind")
    _check_text(scope["id"], f"{label}.id")
    return scope


def _check_object_ref(value: Any, label: str, *, pinned: bool = False, expected_kind: str | None = None) -> Mapping[str, Any]:
    required = frozenset({"schema", "kind", "id", "scope"})
    optional = frozenset({"version", "digest"})
    if pinned:
        required = required | optional
        optional = frozenset()
    ref = _check_closed_keys(value, required, optional, label)
    if ref["schema"] != OBJECT_REF_SCHEMA_V1:
        raise ValueError(f"Invalid {label}.schema: expected {OBJECT_REF_SCHEMA_V1!r}")
    _check_text(ref["kind"], f"{label}.kind")
    _check_text(ref["id"], f"{label}.id")
    _check_scope(ref["scope"], f"{label}.scope")
    if expected_kind is not None and ref["kind"] != expected_kind:
        raise ValueError(f"Invalid {label}.kind: expected {expected_kind!r}, got {ref['kind']!r}")
    if "version" in ref:
        _check_text(ref["version"], f"{label}.version")
    if "digest" in ref:
        _check_digest(ref["digest"], f"{label}.digest")
    return ref


def _composition_ref_key(ref: Mapping[str, Any]) -> tuple[bytes, bytes, bytes, bytes]:
    scope = ref["scope"]
    return tuple(part.encode("utf-8") for part in (scope["kind"], scope["id"], ref["kind"], ref["id"]))


def composition_digest_v1(document: Mapping[str, Any]) -> str:
    """Compute the RFC 8785 JCS SHA-256 digest of a composition document (excluding ``digest``)."""
    plain = _to_plain_json(document, "composition")
    if not isinstance(plain, dict):
        raise ValueError("Invalid composition: expected object")
    unsigned = {k: v for k, v in plain.items() if k != "digest"}
    return digest_json(unsigned)


def _validate_composition_body(
    document: Mapping[str, Any],
    *,
    expected_schema: str,
    composition_lock_doc: Mapping[str, Any] | None = None,
    package_docs: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    if not isinstance(document, Mapping):
        raise ValueError("Invalid composition: expected object")
    plain_doc = _to_plain_json(document, "composition")
    _check_closed_keys(plain_doc, _COMPOSITION_REQUIRED_KEYS, frozenset(), "composition")
    if plain_doc["schema"] != expected_schema:
        raise ValueError(f"Invalid composition schema: expected {expected_schema!r}, got {plain_doc['schema']!r}")
    _check_id(plain_doc["id"], "id")
    _check_scope(plain_doc["scope"], "scope")
    _check_text(plain_doc["version"], "version")
    declared_digest = _check_digest(plain_doc["digest"], "digest")
    expected_digest = digest_json({k: v for k, v in plain_doc.items() if k != "digest"})
    if declared_digest != expected_digest:
        raise ValueError(f"Invalid composition digest: expected {expected_digest}, got {declared_digest}")

    _check_object_ref(plain_doc["target_ref"], "target_ref")
    _check_object_ref(plain_doc["project_ref"], "project_ref", pinned=True, expected_kind="project")

    lock = _check_closed_keys(
        plain_doc["composition_lock"],
        frozenset({"schema", "digest"}),
        frozenset(),
        "composition_lock",
    )
    if lock["schema"] != SOURCE_COMPOSITION_LOCK_SCHEMA_V1:
        raise ValueError(
            f"Invalid composition_lock.schema: expected {SOURCE_COMPOSITION_LOCK_SCHEMA_V1!r}, "
            f"got {lock['schema']!r}"
        )
    lock_digest = _check_digest(lock["digest"], "composition_lock.digest")
    if composition_lock_doc is not None:
        plain_lock_doc = _to_plain_json(composition_lock_doc, "composition_lock_doc")
        if not isinstance(plain_lock_doc, dict):
            raise ValueError("Invalid composition_lock_doc: expected object")
        expected_lock_digest = digest_json(plain_lock_doc)
        if lock_digest != expected_lock_digest:
            raise ValueError(
                f"Invalid composition_lock.digest: expected {expected_lock_digest}, got {lock_digest}"
            )

    if plain_doc["build_profile_ref"] is not None:
        _check_object_ref(plain_doc["build_profile_ref"], "build_profile_ref", pinned=True)

    members = plain_doc["members"]
    if not isinstance(members, list) or len(members) < 1:
        raise ValueError("Invalid members: expected non-empty array")

    packages_by_key: dict[tuple[str, str, str, str, str], set[str]] | None = None
    if package_docs is not None:
        packages_by_key = {}
        for pkg_idx, raw_pkg in enumerate(package_docs):
            pkg = _to_plain_json(raw_pkg, f"package_docs[{pkg_idx}]")
            if not isinstance(pkg, dict):
                raise ValueError(f"Invalid package_docs[{pkg_idx}]: expected object")
            for req in ("schema", "id", "scope", "version", "digest", "composition_points"):
                if req not in pkg:
                    raise ValueError(f"Invalid package_docs[{pkg_idx}]: missing required property {req!r}")
            if pkg["schema"] != "seif.package.v1":
                raise ValueError(
                    f"Invalid package_docs[{pkg_idx}].schema: expected 'seif.package.v1', got {pkg['schema']!r}"
                )
            pkg_id = _check_id(pkg["id"], f"package_docs[{pkg_idx}].id")
            scope = _check_scope(pkg["scope"], f"package_docs[{pkg_idx}].scope")
            pkg_version = _check_text(pkg["version"], f"package_docs[{pkg_idx}].version")
            pkg_digest = _check_digest(pkg["digest"], f"package_docs[{pkg_idx}].digest")
            expected_pkg_digest = digest_json({k: v for k, v in pkg.items() if k != "digest"})
            if pkg_digest != expected_pkg_digest:
                raise ValueError(
                    f"Invalid package_docs[{pkg_idx}].digest: expected {expected_pkg_digest}, got {pkg_digest}"
                )
            points = pkg["composition_points"]
            if not isinstance(points, list):
                raise ValueError(f"Invalid package_docs[{pkg_idx}].composition_points: expected array")
            point_ids: set[str] = set()
            for pt_idx, point in enumerate(points):
                if not isinstance(point, dict) or "id" not in point:
                    raise ValueError(f"Invalid package_docs[{pkg_idx}].composition_points[{pt_idx}]: missing 'id'")
                point_id = _check_id(point["id"], f"package_docs[{pkg_idx}].composition_points[{pt_idx}].id")
                if point_id in point_ids:
                    raise ValueError(
                        f"Invalid package_docs[{pkg_idx}].composition_points[{pt_idx}]: "
                        f"duplicate composition point id {point_id!r}"
                    )
                point_ids.add(point_id)
            key = (pkg_id, scope["kind"], scope["id"], pkg_version, pkg_digest)
            if key in packages_by_key:
                raise ValueError(f"Invalid package_docs[{pkg_idx}]: duplicate package pin {pkg_id!r}@{pkg_version}")
            packages_by_key[key] = point_ids

    order_keys: list[tuple[tuple[bytes, bytes, bytes, bytes], bytes, bytes]] = []
    binding_keys: list[bytes] = []
    for idx, member in enumerate(members):
        m = _check_closed_keys(
            member,
            frozenset({"package_ref", "composition_point_id", "target_ref"}),
            frozenset(),
            f"members[{idx}]",
        )
        pkg_ref = _check_object_ref(m["package_ref"], f"members[{idx}].package_ref", pinned=True, expected_kind="package")
        point_id = _check_id(m["composition_point_id"], f"members[{idx}].composition_point_id")
        target_ref = _check_object_ref(m["target_ref"], f"members[{idx}].target_ref")
        if packages_by_key is not None:
            pkg_scope = pkg_ref["scope"]
            pkg_key = (pkg_ref["id"], pkg_scope["kind"], pkg_scope["id"], pkg_ref["version"], pkg_ref["digest"])
            declared_points = packages_by_key.get(pkg_key)
            if declared_points is None:
                raise ValueError(f"Invalid members[{idx}].package_ref: package pin not found in supplied manifests")
            if point_id not in declared_points:
                raise ValueError(f"Invalid members[{idx}].composition_point_id: {point_id!r} not declared by package")
        order_keys.append((_composition_ref_key(pkg_ref), point_id.encode("utf-8"), canonico(target_ref)))
        binding_keys.append(canonico(m))

    if len(binding_keys) != len(set(binding_keys)):
        raise ValueError("Invalid members: duplicate member binding detected")
    if len(order_keys) != len(set(order_keys)):
        raise ValueError(
            "Invalid members: duplicate or conflicting binding for same package identity, "
            "composition_point_id, and target_ref"
        )
    if order_keys != sorted(order_keys):
        raise ValueError("Invalid members: entries must be in canonical sort order")
    return plain_doc


def validate_composition_v1(
    document: Mapping[str, Any],
    *,
    composition_lock_doc: Mapping[str, Any] | None = None,
    package_docs: Sequence[Mapping[str, Any]] | None = None,
) -> None:
    """Strictly validate a normative ``seif.composition.v1`` document."""
    _validate_composition_body(
        document,
        expected_schema=COMPOSITION_SCHEMA_V1,
        composition_lock_doc=composition_lock_doc,
        package_docs=package_docs,
    )


def _parse_composition_v1(
    document: Mapping[str, Any],
    *,
    composition_lock_doc: Mapping[str, Any] | None = None,
    package_docs: Sequence[Mapping[str, Any]] | None = None,
    warning_stacklevel: int = 3,
) -> dict[str, Any]:
    if not isinstance(document, Mapping):
        raise ValueError("Invalid composition document: expected object")
    plain_doc = _to_plain_json(document, "composition")
    schema = plain_doc.get("schema")
    if schema == COMPOSITION_SCHEMA_V1:
        return _validate_composition_body(
            plain_doc,
            expected_schema=COMPOSITION_SCHEMA_V1,
            composition_lock_doc=composition_lock_doc,
            package_docs=package_docs,
        )
    if schema == LEGACY_COMPOSITION_SCHEMA_V1:
        normalized = _validate_composition_body(
            plain_doc,
            expected_schema=LEGACY_COMPOSITION_SCHEMA_V1,
            composition_lock_doc=composition_lock_doc,
            package_docs=package_docs,
        )
        _warn_legacy_composition_schema("parse_composition_v1", stacklevel=warning_stacklevel)
        normalized["schema"] = COMPOSITION_SCHEMA_V1
        normalized["digest"] = digest_json({k: v for k, v in normalized.items() if k != "digest"})
        validate_composition_v1(
            normalized,
            composition_lock_doc=composition_lock_doc,
            package_docs=package_docs,
        )
        return normalized
    raise ValueError(f"Unsupported composition schema: {schema!r}")


def parse_composition_v1(
    document: Mapping[str, Any],
    *,
    composition_lock_doc: Mapping[str, Any] | None = None,
    package_docs: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Parse a ``seif.composition.v1`` document with legacy read compatibility.

    Accepts ``seif-composition.v1`` after verifying the input document's digest
    and semantic rules, emits a deprecation warning, and returns the canonical
    ``seif.composition.v1`` representation with recomputed digest.
    """
    return _parse_composition_v1(
        document,
        composition_lock_doc=composition_lock_doc,
        package_docs=package_docs,
        warning_stacklevel=4,
    )


# ============================================================================
# Upstream G3 Framework: ResourceRef, ResourceInspection, ProjectResources
# ============================================================================

# ─── Reference Types ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class ResourceRef:
    """Cross-language logical resource reference (workspace-scoped).

    Compatible with Go ``ContextResourceRef`` format for context resources:
    ``context-resource/v0:<workspace_id>:<resource_id>``

    For other resource kinds, uses a namespaced URI format.
    """

    workspace_id: str
    resource_id: str
    kind: Literal[
        "asset",
        "context_project",
        "simulation",
        "service",
        "volume",
        "node",
        "design_memo",
        "context_policy",
        "skill",
        "tool",
        "prompt",
        "agent",
        "team",
    ]

    def __str__(self) -> str:
        if self.kind in ("asset", "skill", "context_policy", "tool", "prompt", "agent", "team"):
            return f"seif-asset://{self.workspace_id}/{self.resource_id}"
        elif self.kind == "context_project":
            return f"context-resource/v0:{self.workspace_id}:{self.resource_id}"
        elif self.kind == "design_memo":
            return f"seif-memo://{self.workspace_id}/{self.resource_id}"
        else:
            return f"seif-resource://{self.workspace_id}/{self.kind}/{self.resource_id}"

    @classmethod
    def parse(cls, s: str) -> "ResourceRef":
        """Parse a resource reference string."""
        if s.startswith("context-resource/v0:"):
            _, rest = s.split("context-resource/v0:", 1)
            ws_id, res_id = rest.split(":", 1)
            return cls(workspace_id=ws_id, resource_id=res_id, kind="context_project")
        elif s.startswith("seif-asset://"):
            _, rest = s.split("seif-asset://", 1)
            ws_id, res_id = rest.split("/", 1)
            return cls(workspace_id=ws_id, resource_id=res_id, kind="asset")
        elif s.startswith("seif-memo://"):
            _, rest = s.split("seif-memo://", 1)
            ws_id, res_id = rest.split("/", 1)
            return cls(workspace_id=ws_id, resource_id=res_id, kind="design_memo")
        elif s.startswith("seif-resource://"):
            _, rest = s.split("seif-resource://", 1)
            ws_id, kind, res_id = rest.split("/", 2)
            return cls(workspace_id=ws_id, resource_id=res_id, kind=kind)  # type: ignore[arg-type]
        raise ValueError(f"Unknown resource reference format: {s}")

    def resolve(self, project: "Project") -> Any:
        """Resolve this reference to a typed object via the owning Project."""
        return project.resolve_resource(self)


@dataclass(frozen=True)
class ResourceInspection:
    """Declared / Effective / Observed state of a resource.

    - **declared**: What the manifests/declarations state (static)
    - **effective**: What the composition/configuration resolves to (computed)
    - **observed**: What a legitimate observation/source reports (runtime)
    """

    ref: ResourceRef
    declared: dict[str, Any] | None
    effective: dict[str, Any] | None
    observed: dict[str, Any] | None
    provenance: dict[str, Any]
    last_checked: str

    @property
    def is_consistent(self) -> bool:
        """True if declared, effective, and observed are all present and consistent."""
        return all(v is not None for v in (self.declared, self.effective, self.observed))


# ─── Project Resources Enumeration ────────────────────────────────────────

@dataclass
class ProjectResources:
    """Read-only enumeration of Project resources via canonical ``seif`` CLI.

    - Assets: ``seif artifact read`` for envelope + replayed View
    - Context projects: ``seif workspace member list`` (governed CLI verb)
    - Simulations: filesystem scan of ``dev-pod/workspaces/``
    - Runtime declarations: ``ProjectTopology.load()`` from ``seif-project.json``
    - Design memos: filesystem scan of ``.seif/memos/``

    All methods are read-only. No mutations, no absorptions, no promotions.
    """

    project: "Project"
    project_root: Path | None = None  # Override for project instances

    def _get_project_root(self) -> Path:
        """Get the project root (where seif-project.json lives)."""
        if self.project_root is not None:
            return self.project_root
        if (self.project.root / "seif-project.json").is_file():
            return self.project.root
        return self.project.root

    def _cli(self) -> SeifRunner:
        return get_runner(self.project._runner)

    def _workspace_arg(self) -> str:
        return str(self.project.root)

    def _run_in_workspace(self, args: list[str]) -> Any:
        """Run a ``seif <args>`` command in the project's workspace root directory."""
        cli = self._cli()
        return cli.run(args, cwd=self._workspace_arg())

    def _run_seif_json(self, args: list[str]) -> dict[str, Any] | list[Any]:
        """Run a seif command and return parsed JSON output."""
        result = self._run_in_workspace(args + ["--json"])
        return result.json()

    # ── Assets (canonical: seif artifact read) ──

    def _scan_asset_envelopes(self) -> list[Path]:
        """Scan .seif/assets/items/*.seif for asset envelopes (read-only filesystem scan)."""
        assets_dir = self.project.root / ".seif" / "assets" / "items"
        if not assets_dir.is_dir():
            return []
        return [entry for entry in assets_dir.iterdir() if entry.is_file() and entry.suffix == ".seif"]

    def assets(self, *, from_source: str | None = None) -> list[ResourceRef]:
        """List governed assets by scanning .seif/assets/items/ (read-only filesystem scan).
        
        Note: seif CLI has no list verb for assets; we enumerate envelope files directly.
        """
        envelopes = self._scan_asset_envelopes()
        refs = []
        for env_path in envelopes:
            # Parse envelope to get asset_id and workspace_id
            try:
                # Use seif artifact read to get canonical asset info
                result = self._run_seif_json(["artifact", "read", str(env_path)])
                body = result.get("body", {}) if isinstance(result, dict) else {}
                asset_id = body.get("asset_id") or env_path.stem
                workspace_id = body.get("workspace_id") or self.project.workspace_id
                refs.append(ResourceRef(
                    workspace_id=workspace_id,
                    resource_id=str(asset_id),
                    kind="asset",
                ))
            except (SeifCommandError, ValueError, KeyError):
                # Skip unparseable envelopes
                pass
        return refs

    def skills(self) -> list[ResourceRef]:
        """List skills (assets with protocol SEIF-SKILL-v1)."""
        # Filter assets by protocol using seif artifact read
        refs = []
        for ref in self.assets():
            try:
                result = self._run_seif_json(["artifact", "read", f".seif/assets/items/{ref.resource_id}.seif"])
                body = result.get("body", {}) if isinstance(result, dict) else {}
                if body.get("image") == "seif-skill":  # SEIF-SKILL-v1 protocol
                    refs.append(ref)
            except (SeifCommandError, ValueError, KeyError):
                pass
        return refs

    def context_policies(self) -> list[ResourceRef]:
        """List context policies (assets with protocol SEIF-CONTEXT-POLICY-v1)."""
        refs = []
        for ref in self.assets():
            try:
                result = self._run_seif_json(["artifact", "read", f".seif/assets/items/{ref.resource_id}.seif"])
                body = result.get("body", {}) if isinstance(result, dict) else {}
                # Check protocol from frontmatter
                protocol = result.get("frontmatter", {}).get("protocol") if isinstance(result, dict) else None
                if protocol == "SEIF-CONTEXT-POLICY-v1":
                    refs.append(ref)
            except (SeifCommandError, ValueError, KeyError):
                pass
        return refs

    def design_memos(self) -> list[ResourceRef]:
        """List design memos from .seif/memos/ (read-only filesystem scan)."""
        memos_dir = self.project.root / ".seif" / "memos"
        if not memos_dir.is_dir():
            return []
        refs = []
        for entry in memos_dir.iterdir():
            if entry.is_file() and entry.name.startswith("DESIGN-MEMO-") and entry.name.endswith(".md"):
                memo_id = entry.stem
                refs.append(ResourceRef(
                    workspace_id=self.project.workspace_id,
                    resource_id=memo_id,
                    kind="design_memo",
                ))
        return refs

    # ── Context Projects & Simulations ──

    def context_projects(self) -> list[ResourceRef]:
        """List context projects (workspace members) via governed CLI verb."""
        args = ["workspace", "member", "list", "--json"]
        result = self._run_in_workspace(args)
        payload = result.json()
        if not isinstance(payload, list):
            return []
        refs = []
        for item in payload:
            if isinstance(item, dict):
                name = item.get("name")
                if name:
                    refs.append(ResourceRef(
                        workspace_id=self.project.workspace_id,
                        resource_id=str(name),
                        kind="context_project",
                    ))
        return refs

    def simulations(self) -> list[ResourceRef]:
        """List simulations (dev-pod workspaces) via filesystem scan."""
        sim_dir = self.project.root / "dev-pod" / "workspaces"
        if not sim_dir.is_dir():
            return []
        refs = []
        for entry in sim_dir.iterdir():
            if entry.is_dir():
                refs.append(ResourceRef(
                    workspace_id=self.project.workspace_id,
                    resource_id=entry.name,
                    kind="simulation",
                ))
        return refs

    # ── Runtime Declarations ──

    def _get_project_root(self) -> Path:
        if self.project_root is not None:
            return self.project_root
        if (self.project.root / "seif-project.json").is_file():
            return self.project.root
        return self.project.root

    def services(self) -> list[dict[str, Any]]:
        """Return service specs from ``seif-project.json`` (read-only, no CLI)."""
        from langchain_seif.seif_editor.environment import ProjectTopology
        project_root = self._get_project_root()
        spec_path = project_root / "seif-project.json"
        if not spec_path.is_file():
            return []
        topology = ProjectTopology.load(spec_path)
        return [
            {
                "name": svc.name,
                "role": svc.role,
                "placement": svc.placement,
                "components": list(svc.components),
                "image_reference": svc.image_reference,
                "image_pin_kind": svc.image_pin_kind,
                "image_pin_value": svc.image_pin_value,
                "ports": [dict(p) for p in svc.ports],
                "volumes": [{"name": v.name, "target": v.target, "kind": v.kind, "access": v.access} for v in svc.volumes],
                "depends_on": list(svc.depends_on),
            }
            for svc in topology.services
        ]

    def volumes(self) -> list[dict[str, Any]]:
        """Return volume specs from ``seif-project.json``."""
        from langchain_seif.seif_editor.environment import ProjectTopology
        project_root = self._get_project_root()
        spec_path = project_root / "seif-project.json"
        if not spec_path.is_file():
            return []
        topology = ProjectTopology.load(spec_path)
        return [
            {"name": v.name, "target": v.target, "kind": v.kind, "access": v.access}
            for v in topology.volumes
        ]

    def nodes(self) -> list[dict[str, Any]]:
        """Return node profiles from ``seif-project.json``."""
        from langchain_seif.seif_editor.environment import ProjectTopology
        project_root = self._get_project_root()
        spec_path = project_root / "seif-project.json"
        if not spec_path.is_file():
            return []
        topology = ProjectTopology.load(spec_path)
        return [
            {
                "name": n.name,
                "memory_budget": n.memory_budget,
                "host_ports": dict(n.host_ports),
                "resources": {k: dict(v) for k, v in n.resources.items()},
                "k8s": dict(n.k8s) if n.k8s else None,
            }
            for n in topology.nodes
        ]

    # ── Resolution & Inspection (canonical) ──

    def resolve_resource(self, ref: ResourceRef) -> Any:
        """Resolve a ResourceRef to a typed object via canonical sources."""
        if ref.workspace_id != self.project.workspace_id:
            raise ValueError(f"ResourceRef workspace_id {ref.workspace_id} != project {self.project.workspace_id}")

        project_root = self._get_project_root()

        if ref.kind == "asset":
            # Canonical: seif artifact read <file> --json
            asset_path = self.project.root / ".seif" / "assets" / "items" / f"{ref.resource_id}.seif"
            if not asset_path.is_file():
                raise KeyError(f"Asset '{ref.resource_id}' not found in .seif/assets/items/")
            result = self._run_seif_json(["artifact", "read", str(asset_path)])
            body = result.get("body", {}) if isinstance(result, dict) else {}
            return body

        elif ref.kind == "design_memo":
            # Read memo file directly (read-only)
            memo_path = self.project.root / ".seif" / "memos" / f"{ref.resource_id}.md"
            if not memo_path.is_file():
                raise KeyError(f"Design memo '{ref.resource_id}' not found")
            return {"memo_id": ref.resource_id, "path": str(memo_path), "content": memo_path.read_text(encoding="utf-8")}

        elif ref.kind == "context_project":
            # Governed CLI verb for workspace member
            args = ["workspace", "member", "get", ref.resource_id, "--json"]
            result = self._run_in_workspace(args)
            return result.json()

        elif ref.kind == "simulation":
            # Read simulation workspace.seif.json directly
            sim_root = self.project.root / "dev-pod" / "workspaces" / ref.resource_id
            ws_path = sim_root / "workspace.seif.json"
            if not ws_path.is_file():
                raise KeyError(f"Simulation '{ref.resource_id}' workspace.seif.json not found")
            import json
            return json.loads(ws_path.read_text(encoding="utf-8"))

        elif ref.kind in ("service", "volume", "node"):
            from langchain_seif.seif_editor.environment import ProjectTopology
            spec_path = project_root / "seif-project.json"
            if not spec_path.is_file():
                raise KeyError(f"seif-project.json not found in {project_root}")
            topology = ProjectTopology.load(spec_path)
            if ref.kind == "service":
                for svc in topology.services:
                    if svc.name == ref.resource_id:
                        return svc
            elif ref.kind == "volume":
                for vol in topology.volumes:
                    if vol.name == ref.resource_id:
                        return vol
            elif ref.kind == "node":
                for node in topology.nodes:
                    if node.name == ref.resource_id:
                        return node
            raise KeyError(f"{ref.kind} '{ref.resource_id}' not found in ProjectTopology")

        elif ref.kind in ("context_policy", "skill", "tool", "prompt", "agent", "team"):
            # These are asset subtypes; resolve via artifact read
            asset_path = self.project.root / ".seif" / "assets" / "items" / f"{ref.resource_id}.seif"
            if not asset_path.is_file():
                raise KeyError(f"Asset '{ref.resource_id}' not found")
            result = self._run_seif_json(["artifact", "read", str(asset_path)])
            body = result.get("body", {}) if isinstance(result, dict) else {}
            return body

        raise ValueError(f"Unsupported resource kind: {ref.kind}")

    def inspect_resource(self, ref: ResourceRef) -> ResourceInspection:
        """Return Declared / Effective / Observed state for a resource."""
        # Delegate to asset-specific inspection for asset kinds (G3.2 consolidation)
        if ref.kind in ("asset", "skill", "context_policy", "tool", "prompt", "agent", "team"):
            # Use the contract-driven asset inspection via Project.inspect_asset()
            # Convert ResourceRef to asset path reference
            asset_path = self.project.root / ".seif" / "assets" / "items" / f"{ref.resource_id}.seif"
            if not asset_path.exists():
                raise KeyError(f"Asset '{ref.resource_id}' not found in .seif/assets/items/")
            
            # Delegate to Project's canonical inspection
            asset_inspection = self.project.inspect_asset(asset_path)
            
            return ResourceInspection(
                ref=ref,
                declared=asset_inspection.declared,
                effective=asset_inspection.effective,
                observed=asset_inspection.observed,
                provenance={"method": "artifact_read", "workspace_id": self.project.workspace_id},
                last_checked=datetime.now(timezone.utc).isoformat(),
            )

        # For other resource kinds, use the general inspection logic
        declared = None
        effective = None
        observed = None
        provenance = {"method": "unknown", "workspace_id": self.project.workspace_id}

        # Observed: from canonical source
        try:
            resolved = self.resolve_resource(ref)
            observed = resolved if isinstance(resolved, dict) else {"value": str(resolved)}
            provenance["method"] = "read"
            provenance["source"] = "artifact_read" if ref.kind in ("asset", "skill", "context_policy", "tool", "prompt", "agent", "team") else "cli" if ref.kind == "context_project" else "manifest" if ref.kind in ("service", "volume", "node") else "filesystem"
        except (SeifCommandError, KeyError, ValueError, FileNotFoundError) as exc:
            observed = {"error": str(exc), "available": False}
            provenance["observed_error"] = str(exc)
            provenance["method"] = "read_failed"

        # Declared: from project manifests/declarations
        declared = None
        project_root = self._get_project_root()

        if ref.kind in ("service", "volume", "node"):
            from langchain_seif.seif_editor.environment import ProjectTopology
            spec_path = project_root / "seif-project.json"
            if spec_path.is_file():
                topology = ProjectTopology.load(spec_path)
                if ref.kind == "service":
                    for svc in topology.services:
                        if svc.name == ref.resource_id:
                            declared = {
                                "name": svc.name, "role": svc.role, "placement": svc.placement,
                                "components": list(svc.components), "image_reference": svc.image_reference,
                                "image_pin_kind": svc.image_pin_kind, "image_pin_value": svc.image_pin_value,
                            }
                            break
                elif ref.kind == "volume":
                    for vol in topology.volumes:
                        if vol.name == ref.resource_id:
                            declared = {"name": vol.name, "target": vol.target, "kind": vol.kind, "access": vol.access}
                            break
                elif ref.kind == "node":
                    for node in topology.nodes:
                        if node.name == ref.resource_id:
                            declared = {"name": node.name, "memory_budget": node.memory_budget}
                            break

        elif ref.kind in ("asset", "skill", "context_policy", "tool", "prompt", "agent", "team"):
            # Declared = what the asset envelope declares
            asset_path = self.project.root / ".seif" / "assets" / "items" / f"{ref.resource_id}.seif"
            if asset_path.is_file():
                try:
                    result = self._run_seif_json(["artifact", "read", str(asset_path)])
                    body = result.get("body", {}) if isinstance(result, dict) else {}
                    declared = {
                        "asset_id": body.get("asset_id") or body.get("item"),
                        "version_digest": body.get("version_digest"),
                        "workspace_id": body.get("workspace_id"),
                        "image": body.get("image"),
                        "protocol": result.get("frontmatter", {}).get("protocol") if isinstance(result, dict) else None,
                    }
                except (SeifCommandError, ValueError, KeyError):
                    pass

        # Effective: for now, same as declared (composition not computed here)
        effective = declared

        return ResourceInspection(
            ref=ref,
            declared=declared,
            effective=effective,
            observed=observed,
            provenance=provenance,
            last_checked=datetime.now(timezone.utc).isoformat(),
        )


# ============================================================================
# G3.2 Contract-Driven Asset Slice: ContextResourceRef, AssetRef, etc. (R7)
# ============================================================================

CONTEXT_RESOURCE_REF_PREFIX = "context-resource/v0:"
CONTEXT_PROJECT_REF_PREFIX = "context-project/v0:"


@dataclass(frozen=True)
class ContextResourceRef:
    """Typed, workspace-scoped logical-resource coordinate (R7).

    Ratified contract: Go parser requires resource_id with res_ prefix.
    """

    workspace_id: str
    resource_id: str  # Must have res_ prefix per Go parser

    def __str__(self) -> str:
        return f"{CONTEXT_RESOURCE_REF_PREFIX}{self.workspace_id}:{self.resource_id}"


@dataclass(frozen=True)
class ContextProjectRef:
    """Typed, workspace-scoped project coordinate (R7)."""

    workspace_id: str
    project_id: str

    def __str__(self) -> str:
        return f"{CONTEXT_PROJECT_REF_PREFIX}{self.workspace_id}:{self.project_id}"


def parse_context_resource_ref(value: str) -> ContextResourceRef:
    """Parse context-resource/v0 reference (R7).

    Go parser requires resource_id with res_ prefix and splits on ALL colons.
    """
    if not value.startswith(CONTEXT_RESOURCE_REF_PREFIX):
        raise ValueError(f"Invalid context resource ref: missing prefix {CONTEXT_RESOURCE_REF_PREFIX!r}")
    rest = value[len(CONTEXT_RESOURCE_REF_PREFIX):]
    parts = rest.split(":")  # Go uses Split on all colons
    if len(parts) != 2:
        raise ValueError(f"Invalid context resource ref: expected workspace_id:resource_id, got {rest!r}")
    workspace_id, resource_id = parts
    if not workspace_id.strip():
        raise ValueError("Invalid context resource ref: empty workspace_id")
    if not resource_id.startswith("res_"):
        raise ValueError(f"Invalid context resource ref: resource_id must have 'res_' prefix, got {resource_id!r}")
    return ContextResourceRef(workspace_id=workspace_id, resource_id=resource_id)


def parse_context_project_ref(value: str) -> ContextProjectRef:
    """Parse context-project/v0 reference (R7)."""
    if not value.startswith(CONTEXT_PROJECT_REF_PREFIX):
        raise ValueError(f"Invalid context project ref: missing prefix {CONTEXT_PROJECT_REF_PREFIX!r}")
    rest = value[len(CONTEXT_PROJECT_REF_PREFIX):]
    parts = rest.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid context project ref: expected workspace_id:project_id, got {rest!r}")
    workspace_id, project_id = parts
    if not workspace_id.strip():
        raise ValueError("Invalid context project ref: empty workspace_id")
    if not project_id.strip():
        raise ValueError("Invalid context project ref: empty project_id")
    return ContextProjectRef(workspace_id=workspace_id, project_id=project_id)


def format_context_resource_ref(workspace_id: str, resource_id: str) -> str:
    """Format context resource ref (R7)."""
    return str(ContextResourceRef(workspace_id=workspace_id, resource_id=resource_id))


# ============================================================================
# Asset Reference - thin adapter over canonical seif-asset:// (seif.object-ref.v1)
# ============================================================================

ASSET_REF_CONVERGENCE_DECISION_ID = "c20-decision-2026-12-28-sweep-lote-1#14"


@dataclass(frozen=True)
class AssetRef:
    """Thin adapter pairing canonical ``seif-asset://`` identity with a revision digest.

    Converged onto canonical ``ResourceRef(kind="asset")`` per
    ``c20-decision-2026-12-28-sweep-lote-1#14`` (``seif.object-ref.v1``).
    """

    asset_id: str
    version_digest: str
    workspace_id: str

    def to_resource_ref(self) -> ResourceRef:
        return ResourceRef(
            workspace_id=self.workspace_id,
            resource_id=self.asset_id,
            kind="asset",
        )

    @property
    def canonical_uri(self) -> str:
        return str(self.to_resource_ref())

    @classmethod
    def from_resource_ref(cls, ref: ResourceRef, *, version_digest: str) -> "AssetRef":
        if ref.kind != "asset":
            raise ValueError(f"ResourceRef kind must be 'asset', got {ref.kind!r}")
        return cls(
            asset_id=ref.resource_id,
            version_digest=version_digest,
            workspace_id=ref.workspace_id,
        )

    def __str__(self) -> str:
        return self.canonical_uri


# ============================================================================
# Asset-Slice Resource Inspection (R1-R6) - canonical semantics
# ============================================================================

@dataclass(frozen=True)
class AssetInspection:
    """Result of inspect_asset for asset slice: declared, effective, observed, provenance (R1-R6).

    Distinct from general ResourceInspection: uses canonical asset.labels for effective,
    preserves UNKNOWN, validates identity before access, consumes CLI's Resolved semantics.
    """

    reference: str
    declared: dict[str, Any] | None
    effective: dict[str, Any] | None
    observed: dict[str, Any] | None
    provenance: str  # "artifact_read" | "local_admin" | "governed_observation"

    def is_consistent(self) -> bool:
        """Check semantic consistency (R4).

        Returns False for:
        - Declared and effective diverge in comparable dimension
        - Observed contains error
        - Observation absent
        - Provenance insufficient (not canonical artifact_read)
        - States semantically incompatible (e.g., different kinds)
        """
        # Provenance must be canonical
        if self.provenance != "artifact_read":
            return False

        # Observation must be present and error-free
        if self.observed is None:
            return False
        if isinstance(self.observed, dict) and self.observed.get("error"):
            return False

        # Both declared and effective must be present for comparison
        if self.declared is None or self.effective is None:
            return False

        # Compare comparable dimensions
        for key in ("asset_id", "version_digest", "kind", "protocol"):
            declared_val = self.declared.get(key)
            effective_val = self.effective.get(key)
            if declared_val is not None and effective_val is not None and declared_val != effective_val:
                return False

        return True


# ============================================================================
# Project Class
# ============================================================================

@dataclass
class Project:
    """Declarative handle for a SEIF workspace opened through the official CLI."""

    workspace_id: str
    root: Path
    name: str
    store: Path | None = None
    binding: str | None = None
    currentness: str | None = None
    current: bool = False
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    _runner: SeifRunner | None = field(default=None, repr=False, compare=False)

    @classmethod
    def open(
        cls,
        path: str | Path = ".",
        *,
        runner: SeifRunner | None = None,
    ) -> Project:
        """Open an existing workspace via ``seif workspace describe --json``."""
        cli = get_runner(runner)
        target = Path(path).expanduser().resolve()
        result = cli.run(["workspace", "describe", "--json", str(target)])
        payload = result.json()
        if not isinstance(payload, dict):
            raise SeifCommandError(
                "seif workspace describe devolveu resposta não-objeto",
                argv=result.argv,
                stdout=result.stdout,
            )
        workspace_id = payload.get("workspace_id")
        if not isinstance(workspace_id, str) or not workspace_id.strip():
            raise SeifCommandError(
                f"Workspace em '{target}' sem workspace_id válido na saída do CLI",
                argv=result.argv,
                stdout=result.stdout,
            )
        root_raw = payload.get("root")
        root_path = Path(root_raw).expanduser().resolve() if root_raw else target
        store_raw = payload.get("store")
        store_path = Path(store_raw).expanduser().resolve() if store_raw else None
        name = str(payload.get("name") or root_path.name)
        return cls(
            workspace_id=workspace_id.strip(),
            root=root_path,
            name=name,
            store=store_path,
            binding=payload.get("binding"),
            currentness=payload.get("currentness"),
            current=bool(payload.get("current", False)),
            raw=dict(payload),
            _runner=cli,
        )

    @classmethod
    def open_instance(
        cls,
        path: str | Path = ".",
        *,
        runner: SeifRunner | None = None,
    ) -> Project:
        """Open a project instance (directory with seif-project.json) directly.

        Unlike ``open()`` which uses ``seif workspace describe`` to find the
        containing workspace, this method opens the directory directly as a
        project instance, using its ``seif-project.json`` for identity.

        R8: Does NOT fabricate workspace_id. Requires resolved sovereign identity
        or preserves UNKNOWN. Rejects operation if identity not resolved.
        """
        target = Path(path).expanduser().resolve()
        spec_path = target / "seif-project.json"
        if not spec_path.is_file():
            raise SeifCommandError(f"seif-project.json not found in {target}")

        # Read the project manifest to get identity
        import json
        with spec_path.open("r", encoding="utf-8") as f:
            spec = json.load(f)

        # R8: Does NOT fabricate workspace_id. Requires resolved sovereign identity.
        workspace_id = spec.get("workspace_id")
        if not workspace_id or not workspace_id.strip():
            raise ValueError(
                "Instance spec requires resolved sovereign workspace_id; "
                "fabricated identities (ws_{name}) are not permitted. "
                "Resolve identity via proprietor mechanism or use UNKNOWN."
            )

        project_meta = spec.get("project") if isinstance(spec.get("project"), dict) else {}
        name = project_meta.get("name") or target.name

        return cls(
            workspace_id=workspace_id,
            root=target,
            name=name,
            store=None,
            binding=None,
            currentness=None,
            current=False,
            raw={"source": "instance", "path": str(target)},
            _runner=get_runner(runner),
        )

    @classmethod
    def init(
        cls,
        path: str | Path = ".",
        *,
        standalone: bool = False,
        lite: bool = False,
        runner: SeifRunner | None = None,
    ) -> Project:
        """Initialize a SEIF workspace via ``seif init`` and open it."""
        cli = get_runner(runner)
        target = Path(path).expanduser().resolve()
        args = ["init"]
        if standalone:
            args.append("--standalone")
        if lite:
            args.append("--lite")
        args.append(str(target))
        cli.run(args)
        return cls.open(target, runner=cli)

    def status(self) -> dict[str, Any]:
        """Read workspace status via ``seif status --json``."""
        cli = get_runner(self._runner)
        result = cli.run(["status", "--workspace", str(self.root), "--json"])
        payload = result.json()
        if not isinstance(payload, dict):
            raise SeifCommandError(
                "seif status devolveu resposta não-objeto",
                argv=result.argv,
                stdout=result.stdout,
            )
        return payload

    def load_boot(self) -> Any:
        """Load the workspace's ``Boot`` plan via ``seif boot plan --json``."""
        from langchain_seif.seif_editor.boot import Boot

        return Boot.load(self, runner=self._runner)

    @property
    def resources(self) -> ProjectResources:
        """Access the project's resources for enumeration and inspection."""
        # Detect if we're in a project instance (has seif-project.json in root)
        project_root = None
        if (self.root / "seif-project.json").is_file():
            project_root = self.root
        return ProjectResources(self, project_root=project_root)

    def resolve_resource(self, ref: ResourceRef) -> Any:
        """Resolve a ResourceRef to a typed object via the project's resources."""
        return self.resources.resolve_resource(ref)

    def inspect_resource(self, ref: ResourceRef) -> ResourceInspection:
        """Return Declared / Effective / Observed state for a resource."""
        return self.resources.inspect_resource(ref)

    # ========================================================================
    # G3.3 Project Composition & Environment Identity
    # ========================================================================

    def composition(self) -> Composition:
        """Discover and return this project's composition (G3.3).

        Returns a Composition object representing the project as an aggregation
        of N sovereign workspaces per E37 ratification.
        """
        return discover_composition(self)

    def list_workspaces(self) -> list[WorkspaceRelation]:
        """List all workspaces in this project's composition."""
        return list(self.composition().declared_workspaces)

    def get_workspace(self, workspace_id: str) -> WorkspaceRelation | None:
        """Get a specific workspace by its sovereign workspace_id."""
        return self.composition().get_workspace(workspace_id)

    # ========================================================================
    # G3.2 Contract-Driven Asset Slice Methods (R1-R9)
    # ========================================================================

    # R1: resolve_asset - canonical artifact read preserving all three fields
    def resolve_asset(self, asset_path: str | Path) -> dict[str, Any]:
        """Resolve an asset via canonical ``seif artifact read --json``.

        Returns the FULL canonical response with all three fields:
        - frontmatter: envelope metadata
        - body: raw envelope body (with _amendments)
        - asset: replayed governed view (versions, labels, history)

        This preserves the governed view that the CLI reconstructs via replay.
        """
        cli = get_runner(self._runner)
        target = Path(asset_path).expanduser().resolve()

        # Validate identity and scope BEFORE any artifact access (R5, R6)
        self._validate_asset_reference(target)

        result = cli.run(["artifact", "read", str(target), "--json"])
        payload = result.json()

        if not isinstance(payload, dict):
            raise SeifCommandError(
                "seif artifact read devolveu resposta não-objeto",
                argv=result.argv,
                stdout=result.stdout,
            )

        # Verify canonical contract: must have frontmatter, body, asset
        for field in ("frontmatter", "body", "asset"):
            if field not in payload:
                raise SeifCommandError(
                    f"seif artifact read resposta incompleta: campo '{field}' ausente",
                    argv=result.argv,
                    stdout=result.stdout,
                )

        # Verify asset field has governed view structure
        asset = payload["asset"]
        if not isinstance(asset, dict):
            raise SeifCommandError(
                "seif artifact read: campo 'asset' deve ser objeto com visão governada",
                argv=result.argv,
                stdout=result.stdout,
            )

        required_asset_fields = ("asset_id", "workspace_id", "protocol", "revision", "versions", "labels", "history")
        for field in required_asset_fields:
            if field not in asset:
                raise SeifCommandError(
                    f"seif artifact read: asset governado incompleto, faltando '{field}'",
                    argv=result.argv,
                    stdout=result.stdout,
                )

        return payload

    # R2, R3: inspect_asset - declared/effective/observed/provenance
    def inspect_asset(self, reference: str | Path) -> AssetInspection:
        """Inspect an asset reference, returning declared/effective/observed/provenance.

        - declared: from artifact read body (raw envelope)
        - effective: from artifact read asset.labels using CLI's Resolved semantics
        - observed: record of the artifact read operation itself
        - provenance: "artifact_read" (canonical) or "local_admin" (if local only)

        R2: Effective is NOT assumed from declared; comes from canonical asset.labels.
        R3: Observed proves only record reading, not runtime behavior.
        R5: Validates identity/scope before any access.
        R6: Distinguishes local admin inspection from governed disclosure.
        """
        # Resolve reference to asset path
        if isinstance(reference, str) and reference.startswith(CONTEXT_RESOURCE_REF_PREFIX):
            parsed = parse_context_resource_ref(reference)
            # Cross-workspace reference: reject (R5)
            if parsed.workspace_id != self.workspace_id:
                raise ValueError(
                    f"Cross-workspace reference rejected: {parsed.workspace_id} != {self.workspace_id}"
                )
            # Context resource ref is NOT an asset ref - require explicit asset_id
            # The resource_id in ContextResourceRef is a logical coordinate, not an asset_id
            raise ValueError(
                f"Context resource reference cannot be directly resolved to asset. "
                f"Use asset file path or asset_id directly: {reference}"
            )
        elif isinstance(reference, (str, Path)):
            asset_path = Path(reference).expanduser().resolve()
        else:
            raise ValueError(f"Unsupported reference type: {type(reference)}")

        # Canonical artifact read (single call, no duplicates)
        canonical = self.resolve_asset(asset_path)

        # Declared: from body (raw envelope with _amendments)
        declared = dict(canonical["body"])

        # Effective: from asset.labels using CLI's Resolved semantics (R2)
        asset_view = canonical["asset"]
        effective = None
        if asset_view.get("labels"):
            # Select the first production label that is active
            for label in asset_view["labels"]:
                if not label.get("active", False):
                    continue
                if label.get("environment") == "live" and label.get("label") == "production":
                    effective = {
                        "asset_id": asset_view.get("asset_id"),
                        "version_digest": label.get("version_digest"),
                        "environment": label.get("environment"),
                        "label": label.get("label"),
                        "decision_ref": label.get("decision_ref"),
                        "decision_revision": label.get("decision_revision"),
                        "ratified_by": label.get("ratified_by"),
                        "ratified_at": label.get("ratified_at"),
                        "approval_assurance": label.get("approval_assurance"),
                        "dependencies": label.get("dependencies", []),
                        "active": label.get("active", False),
                        "reason": label.get("reason"),
                        "action": label.get("action"),
                        "event_id": label.get("event_id"),
                    }
                    break

        # Observed: record of this read operation only - R3
        observed = {
            "artifact_read": True,
            "record_read_at": datetime.now(timezone.utc).isoformat(),
            "reference": str(reference),
            "provenance": "artifact_read",
        }

        return AssetInspection(
            reference=str(reference),
            declared=declared,
            effective=effective,
            observed=observed,
            provenance="artifact_read",
        )

    def _validate_asset_reference(self, asset_path: Path) -> None:
        """Validate identity and scope before artifact access (R5, R6).

        Ensures the asset path is within this workspace's .seif/assets/items/.
        """
        try:
            asset_path_resolved = asset_path.resolve()
            items_dir = (self.root / ".seif" / "assets" / "items").resolve()
            # Check if asset_path is under items_dir
            asset_path_resolved.relative_to(items_dir)
        except (ValueError, OSError):
            raise SeifCommandError(
                f"Asset reference outside workspace scope: {asset_path} not in {self.root}/.seif/assets/items/",
                argv=["artifact", "read", str(asset_path)],
            )

    # R9: list_assets - NOT SUPPORTED (no seif asset list verb in CLI)
    def list_assets(self) -> list[dict[str, Any]]:
        """List governed assets.

        R9: NOT SUPPORTED — seif CLI has no ``asset list`` verb.
        Use ``Project.resources.assets()`` for filesystem-based enumeration.
        """
        raise NotImplementedError(
            "seif CLI has no 'asset list' verb. "
            "Use Project.resources.assets() for filesystem-based enumeration of asset envelopes."
        )


# ============================================================================
# G3.3 Project Composition & Environment Identity
# ============================================================================

WORKSPACE_MEMBER_KINDS = (
    "code",           # Git repository with code
    "context",        # Context project (seif.yaml)
    "simulation",     # Simulation workspace (dev-pod)
    "lite",           # Lite workspace (no git)
    "standalone",     # Standalone workspace
)

WORKSPACE_RELATION_KINDS = (
    "member",         # Direct workspace member (from workspace.seif.json)
    "composed",       # Workspace composed into project (E37)
    "referenced",     # Referenced by resource binding
    "shared",         # Shared via store/asset
    "external",       # External dependency
)


@dataclass(frozen=True)
class WorkspaceIdentity:
    """Sovereign workspace identity — immutable and globally unique.

    Per E37: workspace is the unit of governance. Identity is NOT the path,
    NOT the name, NOT a hash of content — it is the workspace_id assigned
    by the sovereign mechanism at initialization.
    """

    workspace_id: str | None
    workspace_type: Literal["umbrella", "standalone", "lite", "project_instance"]
    name: str
    root_path: str
    store_path: str | None
    declared_at: str | None = None  # When this identity was declared in this composition
    binding: str | None = None      # How it relates to the composition


@dataclass(frozen=True)
class WorkspaceRelation:
    """Relation between a composition and a workspace (E37).

    Distinguishes:
    - Git dependency (code sharing) vs environment composition (governance)
    - Declared member vs resolved at runtime
    - Binding authority vs resource reference
    """

    workspace: WorkspaceIdentity
    relation_kind: Literal["member", "composed", "referenced", "shared", "external"]
    declared_in: Literal["workspace.seif.json", "seif-project.json", "seif.yaml", "resource_binding", "discovered"]
    authority_ref: str | None = None          # e.g., decision_ref, binding_id
    governance_scope: str | None = None       # "local", "composition", "global"
    is_sovereign: bool = True                 # False if this workspace's identity is delegated
    binding_status: Literal["declared", "resolved", "materialized", "unavailable", "unknown"] = "declared"


@dataclass(frozen=True)
class Composition:
    """Project composition per E37 and ``seif.composition.v1``.

    The composition is the OUTER object that aggregates multiple SOVEREIGN workspaces.
    Each workspace retains its independent identity, store, and governance.
    Legacy ``seif-composition.v1`` is accepted on read with a warning; writers always
    emit ``seif.composition.v1``.
    """

    composition_id: str                    # Stable identifier for this composition
    project_root: Path                     # Where seif-project.json lives
    project_name: str
    declared_workspaces: tuple[WorkspaceRelation, ...]  # Workspaces in this composition
    workspace_id: str                      # The composition's own workspace_id (umbrella)
    schema: str = COMPOSITION_SCHEMA_V1
    declared_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    scope: dict[str, str] | None = None
    version: str | None = None
    digest: str | None = None
    target_ref: dict[str, Any] | None = None
    project_ref: dict[str, Any] | None = None
    composition_lock: dict[str, str] | None = None
    build_profile_ref: dict[str, Any] | None = None
    members: tuple[dict[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if self.schema == LEGACY_COMPOSITION_SCHEMA_V1:
            _warn_legacy_composition_schema("Composition.__init__", stacklevel=4)
            object.__setattr__(self, "schema", COMPOSITION_SCHEMA_V1)
        elif self.schema != COMPOSITION_SCHEMA_V1:
            raise ValueError(f"Unsupported composition schema: {self.schema!r}")

    @property
    def workspace_count(self) -> int:
        return len(self.declared_workspaces)

    def get_workspace(self, workspace_id: str) -> WorkspaceRelation | None:
        """Find a workspace relation by its sovereign workspace_id."""
        matches = [
            rel for rel in self.declared_workspaces
            if rel.workspace.workspace_id == workspace_id
        ]
        # A duplicate ID is ambiguous. Do not let callers open either path by
        # identity when multiple roots claim the same sovereign ID.
        return matches[0] if len(matches) == 1 else None

    def get_workspaces_by_kind(self, kind: Literal["code", "context", "simulation", "lite", "standalone"]) -> list[WorkspaceRelation]:
        """Filter workspaces by their type."""
        return [r for r in self.declared_workspaces if r.workspace.workspace_type == kind]

    def to_protocol_dict(self) -> dict[str, Any]:
        """Serialize strictly as normative ``seif.composition.v1``.

        Fails closed when required contract fields are absent; never fabricates
        placeholder digests or composition locks.
        """
        values = {
            "id": self.composition_id,
            "scope": self.scope,
            "version": self.version,
            "target_ref": self.target_ref,
            "project_ref": self.project_ref,
            "composition_lock": self.composition_lock,
            "members": list(self.members) if self.members else None,
        }
        missing = sorted(k for k in _COMPOSITION_PROTOCOL_INPUT_KEYS if values[k] is None)
        if missing:
            raise ValueError(f"Composition missing required seif.composition.v1 fields: {missing}")
        unsigned: dict[str, Any] = {
            "schema": COMPOSITION_SCHEMA_V1,
            "id": self.composition_id,
            "scope": _to_plain_json(self.scope, "scope"),
            "version": self.version,
            "target_ref": _to_plain_json(self.target_ref, "target_ref"),
            "project_ref": _to_plain_json(self.project_ref, "project_ref"),
            "composition_lock": _to_plain_json(self.composition_lock, "composition_lock"),
            "build_profile_ref": (
                None if self.build_profile_ref is None else _to_plain_json(self.build_profile_ref, "build_profile_ref")
            ),
            "members": _to_plain_json(list(self.members), "members"),
        }
        doc = dict(unsigned)
        doc["digest"] = digest_json(unsigned)
        if self.digest is not None and doc["digest"] != self.digest:
            raise ValueError(f"Invalid composition digest: expected {doc['digest']}, got {self.digest}")
        validate_composition_v1(doc)
        return doc

    @classmethod
    def _from_protocol_dict(
        cls,
        data: Mapping[str, Any],
        *,
        project_root: Path | None = None,
        composition_lock_doc: Mapping[str, Any] | None = None,
        package_docs: Sequence[Mapping[str, Any]] | None = None,
        warning_stacklevel: int = 4,
    ) -> Composition:
        doc = _parse_composition_v1(
            data,
            composition_lock_doc=composition_lock_doc,
            package_docs=package_docs,
            warning_stacklevel=warning_stacklevel,
        )
        raw_copy = json.loads(json.dumps(doc))
        root = project_root if project_root is not None else Path(".")
        return cls(
            composition_id=doc["id"],
            project_root=root,
            project_name=doc["project_ref"]["id"],
            declared_workspaces=(),
            workspace_id=doc["target_ref"]["id"],
            schema=COMPOSITION_SCHEMA_V1,
            raw=raw_copy,
            scope=doc["scope"],
            version=doc["version"],
            digest=doc["digest"],
            target_ref=doc["target_ref"],
            project_ref=doc["project_ref"],
            composition_lock=doc["composition_lock"],
            build_profile_ref=doc["build_profile_ref"],
            members=tuple(doc["members"]),
        )

    @classmethod
    def from_protocol_dict(
        cls,
        data: Mapping[str, Any],
        *,
        project_root: Path | None = None,
        composition_lock_doc: Mapping[str, Any] | None = None,
        package_docs: Sequence[Mapping[str, Any]] | None = None,
    ) -> Composition:
        """Load a normative ``seif.composition.v1`` document (with legacy read compat)."""
        return cls._from_protocol_dict(
            data,
            project_root=project_root,
            composition_lock_doc=composition_lock_doc,
            package_docs=package_docs,
            warning_stacklevel=5,
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Composition:
        """Read a composition dict (protocol v1 or legacy umbrella format).

        Legacy ``seif-composition.v1`` is accepted with a deprecation warning and
        normalized so subsequent writes emit only ``seif.composition.v1``.
        """
        if not isinstance(data, Mapping):
            raise ValueError("Invalid composition dict: expected object")
        plain = _to_plain_json(data, "composition")
        schema = plain.get("schema")
        if schema not in {COMPOSITION_SCHEMA_V1, LEGACY_COMPOSITION_SCHEMA_V1}:
            raise ValueError(f"Unsupported composition schema: {schema!r}")
        protocol_markers = _COMPOSITION_PROTOCOL_INPUT_KEYS | {"build_profile_ref"}
        if "composition_id" not in plain and (protocol_markers & plain.keys()):
            return cls._from_protocol_dict(plain, warning_stacklevel=5)
        umbrella_required = ("composition_id", "project_root", "project_name", "workspace_id")
        missing_umbrella = [k for k in umbrella_required if k not in plain]
        if missing_umbrella:
            raise ValueError(f"Invalid umbrella composition: missing required properties {missing_umbrella}")
        raw_workspaces = plain.get("workspaces", [])
        if not isinstance(raw_workspaces, list):
            raise ValueError("Invalid umbrella composition: 'workspaces' must be a list")
        if schema == LEGACY_COMPOSITION_SCHEMA_V1:
            _warn_legacy_composition_schema("Composition.from_dict", stacklevel=3)
        relations: list[WorkspaceRelation] = []
        for item in raw_workspaces:
            if not isinstance(item, Mapping):
                continue
            identity = WorkspaceIdentity(
                workspace_id=item.get("workspace_id"),
                workspace_type=item.get("type", "unknown"),
                name=item.get("name", ""),
                root_path=item.get("root_path", ""),
                store_path=item.get("store_path"),
                declared_at=str(plain.get("declared_at", "")),
                binding=item.get("binding", "composition_member"),
            )
            relations.append(
                WorkspaceRelation(
                    workspace=identity,
                    relation_kind=item.get("relation_kind", "member"),
                    declared_in=item.get("declared_in", "discovered"),
                    authority_ref=item.get("authority_ref"),
                    governance_scope=item.get("governance_scope"),
                    is_sovereign=bool(item.get("is_sovereign", True)),
                    binding_status=item.get("binding_status", "declared"),
                )
            )
        raw_copy = json.loads(json.dumps(plain))
        return cls(
            composition_id=str(plain["composition_id"]),
            project_root=Path(str(plain["project_root"])),
            project_name=str(plain["project_name"]),
            declared_workspaces=tuple(relations),
            workspace_id=str(plain["workspace_id"]),
            schema=COMPOSITION_SCHEMA_V1,
            declared_at=str(plain.get("declared_at") or datetime.now(timezone.utc).isoformat()),
            raw=raw_copy,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to dict for transport/inspection (always emits ``seif.composition.v1``)."""
        return {
            "schema": COMPOSITION_SCHEMA_V1,
            "composition_id": self.composition_id,
            "project_name": self.project_name,
            "project_root": str(self.project_root),
            "workspace_id": self.workspace_id,
            "declared_at": self.declared_at,
            "workspace_count": self.workspace_count,
            "workspaces": [
                {
                    "workspace_id": rel.workspace.workspace_id,
                    "name": rel.workspace.name,
                    "type": rel.workspace.workspace_type,
                    "root_path": rel.workspace.root_path,
                    "store_path": rel.workspace.store_path,
                    "relation_kind": rel.relation_kind,
                    "declared_in": rel.declared_in,
                    "authority_ref": rel.authority_ref,
                    "governance_scope": rel.governance_scope,
                    "is_sovereign": rel.is_sovereign,
                    "binding_status": rel.binding_status,
                }
                for rel in self.declared_workspaces
            ],
        }


def discover_composition(project: Project) -> Composition:
    """Discover the project's composition by reading all legitimate declarations.

    Per E37: Project is a composition of N sovereign workspaces.
    Sources of truth (in priority order):
    1. The umbrella workspace itself (workspace.seif.json) — the composition root
    2. Project instances from .seif/instances/ — composed workspaces with generated identity
    3. Workspace members that have their own workspace.seif.json — sovereign workspaces
    3. dev-pod/workspaces/ — simulation workspaces (observed)
    4. seif.yaml sources — context project workspaces
    5. Resource bindings — externally linked workspaces

    Each discovered workspace is verified for sovereign identity (workspace_id).
    Code repositories (git dependencies without workspace.seif.json) are NOT workspaces.
    """
    project_root = project.root
    relations: list[WorkspaceRelation] = []

    # 1. The umbrella workspace itself — always the composition root
    umbrella_ws_id = project.workspace_id
    umbrella_store = _find_store_path(project_root)
    ws_identity = WorkspaceIdentity(
        workspace_id=umbrella_ws_id,
        workspace_type="umbrella",
        name=project.name,
        root_path=str(project_root),
        store_path=umbrella_store,
        declared_at=datetime.now(timezone.utc).isoformat(),
        binding="composition_root",
    )
    relations.append(WorkspaceRelation(
        workspace=ws_identity,
        relation_kind="member",
        declared_in="workspace.seif.json",
        authority_ref=None,
        governance_scope="composition",
        is_sovereign=True,
        binding_status="materialized",
    ))

    # 2. Project instances from .seif/instances/ (composed workspaces)
    instances_dir = project_root / ".seif" / "instances"
    if instances_dir.is_dir():
        for instance_entry in instances_dir.iterdir():
            if not instance_entry.is_dir():
                continue
            instance_spec = instance_entry / "seif-project.json"
            if not instance_spec.is_file():
                continue
            try:
                spec = json.loads(instance_spec.read_text(encoding="utf-8"))
                # Each workspace in the instance's workspaces array is a composed workspace
                for ws in spec.get("workspaces", []):
                    if not isinstance(ws, dict):
                        continue
                    raw_ws_id = ws.get("workspace_id")
                    ws_id = raw_ws_id.strip() if isinstance(raw_ws_id, str) and raw_ws_id.strip() else None

                    # Find the workspace root (may not exist until materialized)
                    ws_root = _find_workspace_root(ws_id, project_root) if ws_id is not None else None
                    store_path = _find_store_path(ws_root) if ws_root else None
                    binding_status = (
                        "materialized" if store_path else
                        "declared" if ws_id is not None else
                        "unavailable"
                    )
                    ws_identity = WorkspaceIdentity(
                        workspace_id=ws_id,
                        workspace_type="project_instance",
                        name=ws.get("title") or ws.get("key") or ws_id or "unknown workspace",
                        root_path=str(ws_root) if ws_root else f"pending:{instance_entry.name}",
                        store_path=store_path,
                        declared_at=datetime.now(timezone.utc).isoformat(),
                        binding="project_instance",
                    )
                    relations.append(WorkspaceRelation(
                        workspace=ws_identity,
                        relation_kind="composed",
                        declared_in="seif-project.json (instance)",
                        authority_ref=instance_entry.name,
                        governance_scope="composition",
                        is_sovereign=ws_id is not None,
                        binding_status=binding_status,
                    ))
            except (OSError, ValueError):
                pass

    # 3. Workspace members that have their own workspace.seif.json (sovereign workspaces)
    ws_manifest_path = project_root / "workspace.seif.json"
    if ws_manifest_path.is_file():
        try:
            ws_data = json.loads(ws_manifest_path.read_text(encoding="utf-8"))
            for member in ws_data.get("members", []):
                if not isinstance(member, dict):
                    continue
                member_name = member.get("name")
                member_path = member.get("path")
                if not member_name or not member_path:
                    continue

                # Resolve member path
                if Path(member_path).is_absolute():
                    member_root = Path(member_path).expanduser().resolve()
                else:
                    member_root = (project_root / member_path).expanduser().resolve()

                # Only process if member has its own workspace.seif.json (is a sovereign workspace)
                member_ws_id = _read_workspace_id(member_root)
                if not member_ws_id:
                    # This is a code dependency, not a workspace — skip for composition
                    # (but could be tracked separately as code dependency)
                    continue

                ws_identity = WorkspaceIdentity(
                    workspace_id=member_ws_id,
                    workspace_type=_detect_workspace_type(member_root),
                    name=member_name,
                    root_path=str(member_root),
                    store_path=_find_store_path(member_root),
                    declared_at=datetime.now(timezone.utc).isoformat(),
                    binding="workspace_member",
                )
                relations.append(WorkspaceRelation(
                    workspace=ws_identity,
                    relation_kind="composed",
                    declared_in="workspace.seif.json (member with workspace.seif.json)",
                    authority_ref=None,
                    governance_scope="composition",
                    is_sovereign=True,
                    binding_status="declared",
                ))
        except (OSError, ValueError):
            pass

    # 4. Scan dev-pod/workspaces/ for simulation workspaces. The directory
    # name is a display label/location only; sovereign identity comes from a
    # valid workspace.seif.json marker.
    sim_dir = project_root / "dev-pod" / "workspaces"
    if sim_dir.is_dir():
        for entry in sim_dir.iterdir():
            try:
                entry_info = entry.lstat()
            except OSError:
                continue
            root_is_symlink = stat.S_ISLNK(entry_info.st_mode)
            if root_is_symlink:
                try:
                    resolved_entry = entry.resolve(strict=True)
                    resolved_entry.relative_to(project_root.resolve())
                except (OSError, RuntimeError, ValueError):
                    if not entry.is_dir():
                        continue
                    # An external root link is visible as an unresolved
                    # location, but cannot import identity or Store evidence.
                    ws_id, marker_status, store_path = None, "unknown", None
                else:
                    if not resolved_entry.is_dir():
                        continue
                    ws_id, marker_status = _read_simulation_workspace_identity(entry)
                    # Even an in-project root link is a declaration only; the
                    # target Store is not counted as materialized through it.
                    store_path = None
            elif stat.S_ISDIR(entry_info.st_mode):
                ws_id, marker_status = _read_simulation_workspace_identity(entry)
                store_path = _find_store_path(entry)
            else:
                continue
            sim_name = entry.name

            # Check if already in relations
            if ws_id is not None and any(
                r.workspace.workspace_id == ws_id
                and r.workspace.root_path == str(entry)
                for r in relations
            ):
                continue

            ws_identity = WorkspaceIdentity(
                workspace_id=ws_id,
                workspace_type="simulation",
                name=sim_name,
                root_path=str(entry),
                store_path=store_path,
                declared_at=datetime.now(timezone.utc).isoformat(),
                binding="simulation",
            )
            relations.append(WorkspaceRelation(
                workspace=ws_identity,
                relation_kind="composed",
                declared_in="dev-pod/workspaces/",
                authority_ref=None,
                governance_scope="local",
                is_sovereign=ws_id is not None,
                binding_status=(
                    "materialized" if ws_id is not None and store_path else
                    "declared" if ws_id is not None else marker_status
                ),
            ))

    # 5. Read seif.yaml for context project workspaces
    seif_yaml_path = project_root / "seif.yaml"
    if seif_yaml_path.is_file():
        try:
            import yaml
            seif_data = yaml.safe_load(seif_yaml_path.read_text(encoding="utf-8"))
            for source in seif_data.get("sources", []):
                if not isinstance(source, dict):
                    continue
                source_id = source.get("id")
                if not source_id:
                    continue
                # Try to find workspace
                ws_root = _find_workspace_root(source_id, project_root)
                ws_identity = WorkspaceIdentity(
                    workspace_id=source_id,
                    workspace_type="context",
                    name=source.get("name", source_id),
                    root_path=str(ws_root) if ws_root else "UNKNOWN",
                    store_path=_find_store_path(ws_root) if ws_root else None,
                    declared_at=datetime.now(timezone.utc).isoformat(),
                    binding="context_source",
                )
                relations.append(WorkspaceRelation(
                    workspace=ws_identity,
                    relation_kind="composed",
                    declared_in="seif.yaml",
                    authority_ref=None,
                    governance_scope="composition",
                    is_sovereign=True,
                    binding_status="declared" if ws_root else "unavailable",
                ))
        except (OSError, ValueError, yaml.YAMLError):
            pass

    # 6. Check resource bindings for external references
    # This would read from .seif/bindings/ or similar - placeholder for now

    # If distinct roots claim the same workspace ID, preserve the observations
    # but mark every colliding relation unresolved and non-sovereign.
    roots_by_id: dict[str, set[str]] = {}
    for rel in relations:
        ws_id = rel.workspace.workspace_id
        if ws_id is not None:
            roots_by_id.setdefault(ws_id, set()).add(rel.workspace.root_path)
    duplicate_ids = {ws_id for ws_id, roots in roots_by_id.items() if len(roots) > 1}
    if duplicate_ids:
        relations = [
            replace(rel, is_sovereign=False, binding_status="unknown")
            if rel.workspace.workspace_id in duplicate_ids else rel
            for rel in relations
        ]

    # Deduplicate repeated declarations of the same identity at the same root.
    # Unknown identities are kept separate by location, never by a path-derived ID.
    seen = set()
    unique_relations = []
    for rel in relations:
        ws_id = rel.workspace.workspace_id
        key = (ws_id, rel.workspace.root_path) if ws_id is None or ws_id in duplicate_ids else ws_id
        if key not in seen:
            seen.add(key)
            unique_relations.append(rel)

    return Composition(
        composition_id=f"comp-{project.workspace_id}",
        project_root=project_root,
        project_name=project.name,
        declared_workspaces=tuple(unique_relations),
        workspace_id=project.workspace_id,
        raw={"source_project": project.raw},
    )


def _read_simulation_workspace_identity(
    root: Path,
) -> tuple[str | None, Literal["declared", "unavailable", "unknown"]]:
    """Read a simulation's declared identity without inferring it from its path.

    An absent marker is unavailable; an unreadable or malformed marker is
    unknown. Only a non-empty string in a regular in-root marker can identify
    the workspace; symlink targets do not provide identity evidence.
    """
    marker = root / "workspace.seif.json"
    try:
        marker_info = marker.lstat()
    except FileNotFoundError:
        return None, "unavailable"
    except OSError:
        return None, "unknown"
    if not stat.S_ISREG(marker_info.st_mode):
        return None, "unknown"
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None, "unknown"
    if not isinstance(data, dict):
        return None, "unknown"
    workspace_id = data.get("workspace_id")
    if not isinstance(workspace_id, str) or not workspace_id.strip():
        return None, "unknown"
    return workspace_id.strip(), "declared"


def _read_workspace_id(root: Path) -> str | None:
    """Read workspace_id from a workspace's .seif/store or workspace.seif.json."""
    # Try workspace.seif.json first
    ws_path = root / "workspace.seif.json"
    if ws_path.is_file():
        try:
            ws_data = json.loads(ws_path.read_text(encoding="utf-8"))
            ws_id = ws_data.get("workspace_id")
            if ws_id and ws_id.strip():
                return ws_id.strip()
        except (OSError, ValueError):
            pass
    # Try .seif/identity or similar
    identity_path = root / ".seif" / "identity"
    if identity_path.is_file():
        try:
            return identity_path.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return None


def _find_workspace_root(workspace_id: str, project_root: Path) -> Path | None:
    """Find a workspace root by its workspace_id within the project."""
    # Check workspace members
    ws_manifest_path = project_root / "workspace.seif.json"
    if ws_manifest_path.is_file():
        try:
            ws_data = json.loads(ws_manifest_path.read_text(encoding="utf-8"))
            for member in ws_data.get("members", []):
                if not isinstance(member, dict):
                    continue
                member_path = member.get("path")
                if not member_path:
                    continue
                if Path(member_path).is_absolute():
                    member_root = Path(member_path).expanduser().resolve()
                else:
                    member_root = (project_root / member_path).expanduser().resolve()
                if _read_workspace_id(member_root) == workspace_id:
                    return member_root
        except (OSError, ValueError):
            pass
    # Check dev-pod/workspaces/
    sim_dir = project_root / "dev-pod" / "workspaces"
    if sim_dir.is_dir():
        for entry in sim_dir.iterdir():
            if entry.is_dir():
                ws_path = entry / "workspace.seif.json"
                if ws_path.is_file():
                    try:
                        ws_data = json.loads(ws_path.read_text(encoding="utf-8"))
                        if ws_data.get("workspace_id") == workspace_id:
                            return entry
                    except (OSError, ValueError):
                        pass
    return None


def _find_store_path(root: Path) -> str | None:
    """Find an in-root .seif directory without following a symlink."""
    try:
        root_info = root.lstat()
    except OSError:
        return None
    if not stat.S_ISDIR(root_info.st_mode):
        return None
    store_path = root / ".seif"
    try:
        store_info = store_path.lstat()
    except OSError:
        return None
    if stat.S_ISDIR(store_info.st_mode):
        return str(store_path)
    return None


def _detect_workspace_type(root: Path) -> Literal["code", "context", "simulation", "lite", "standalone"]:
    """Detect workspace type from its structure."""
    if (root / "seif.yaml").is_file():
        return "context"
    if (root / "dev-pod").is_dir() or (root / "workspace.seif.json").is_file():
        # Check if it's a simulation
        if (root / "workspace.seif.json").is_file():
            try:
                ws_data = json.loads((root / "workspace.seif.json").read_text(encoding="utf-8"))
                if ws_data.get("workspace_type") == "standalone":
                    return "simulation"
            except (OSError, ValueError):
                pass
        return "simulation"
    if (root / ".git").is_dir():
        return "code"
    return "standalone"


# ============================================================================
# Workspace Resolution (G3.3) - open a workspace by its sovereign identity
# ============================================================================

def open_workspace_by_id(project: Project, workspace_id: str) -> Project | None:
    """Open a workspace by its sovereign workspace_id.

    Returns a Project handle for the workspace, allowing independent inspection.
    Returns None if workspace_id not found in composition.
    """
    rel = project.get_workspace(workspace_id)
    if not rel:
        return None

    # If the workspace has a materialized root, open it directly
    if rel.workspace.root_path and rel.workspace.root_path != "UNKNOWN" and not rel.workspace.root_path.startswith("pending:"):
        ws_root = Path(rel.workspace.root_path).expanduser().resolve()
        if ws_root.is_dir():
            # Try to open as workspace (for workspaces with workspace.seif.json)
            if (ws_root / "workspace.seif.json").is_file():
                return Project.open(ws_root, runner=project._runner)
            # Try to open as project instance (for instances with seif-project.json)
            if (ws_root / "seif-project.json").is_file():
                return Project.open_instance(ws_root, runner=project._runner)

    return None


def list_workspace_resources(project: Project, workspace_id: str) -> ProjectResources | None:
    """Get a ProjectResources handle for a specific workspace by its workspace_id.

    Allows inspecting resources scoped to that workspace's store.
    """
    rel = project.get_workspace(workspace_id)
    if not rel:
        return None

    ws_root = None
    if rel.workspace.root_path and rel.workspace.root_path != "UNKNOWN" and not rel.workspace.root_path.startswith("pending:"):
        ws_root = Path(rel.workspace.root_path).expanduser().resolve()

    # Create a temporary Project handle for the workspace
    if ws_root and ws_root.is_dir():
        try:
            if (ws_root / "workspace.seif.json").is_file():
                ws_project = Project.open(ws_root, runner=project._runner)
            elif (ws_root / "seif-project.json").is_file():
                ws_project = Project.open_instance(ws_root, runner=project._runner)
            else:
                return None
            return ws_project.resources
        except (SeifCommandError, ValueError):
            pass

    # Fallback: use project's resources with workspace_id filter
    return ProjectResources(project, project_root=ws_root)


# ============================================================================
# Project Extension Methods for G3.3
# ============================================================================

# Add composition methods to Project class via extension
# (We'll monkey-patch in __init__.py or add directly to the class)

def _project_composition(self) -> Composition:
    """Discover and return this project's composition (G3.3)."""
    return discover_composition(self)


def _project_list_workspaces(self) -> list[WorkspaceRelation]:
    """List all workspaces in this project's composition."""
    return list(self.composition().declared_workspaces)


def _project_get_workspace(self, workspace_id: str) -> WorkspaceRelation | None:
    """Get a specific workspace by its sovereign workspace_id."""
    return self.composition().get_workspace(workspace_id)


# ============================================================================
# Module exports (updated)
# ============================================================================

__all__ = [
    # G3 Framework
    "ResourceRef",
    "ResourceInspection",
    "ProjectResources",
    # G3.2 Asset Slice
    "ContextResourceRef",
    "ContextProjectRef",
    "AssetRef",
    "AssetInspection",
    "Project",
    "parse_context_resource_ref",
    "parse_context_project_ref",
    "format_context_resource_ref",
    "CONTEXT_RESOURCE_REF_PREFIX",
    "CONTEXT_PROJECT_REF_PREFIX",
    # G3.3 Project Composition
    "COMPOSITION_SCHEMA_V1",
    "LEGACY_COMPOSITION_SCHEMA_V1",
    "WorkspaceIdentity",
    "WorkspaceRelation",
    "Composition",
    "composition_digest_v1",
    "parse_composition_v1",
    "validate_composition_v1",
    "WORKSPACE_MEMBER_KINDS",
    "WORKSPACE_RELATION_KINDS",
    "discover_composition",
    "open_workspace_by_id",
    "list_workspace_resources",
]
