"""Versioned, pinned and non-authoritative collection of SEIF defaults.

Loading a collection is explicit. The manifest describes assets; it never grants
tool access or executes packaged files.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterable
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from langchain_seif.canonico import digest_json, digest_manifesto_pasta, ler_json

SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ITEM_ID_RE = re.compile(r"^[a-z0-9]+(?:[-/:][a-z0-9]+)*$")


class DefaultFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str = Field(min_length=1, max_length=400)
    sha256: str = Field(pattern=SHA256_RE.pattern)
    size: int = Field(ge=0)

    @model_validator(mode="after")
    def relative_path(self) -> DefaultFile:
        path = PurePosixPath(self.path)
        if path.is_absolute() or ".." in path.parts or "\\" in self.path or "." in path.parts:
            raise ValueError("default asset file paths must be normalized relative paths")
        return self


class SeifOrigin(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    system: Literal["seif"]
    workspace_id: str = Field(pattern=r"^ws_[a-z0-9]+$")
    asset_id: str = Field(min_length=1, max_length=128)
    source_path: str = Field(min_length=1, max_length=500)
    version_digest: str = Field(pattern=SHA256_RE.pattern)


class PromotionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision_id: str = Field(min_length=1, max_length=200)
    decision_digest: str = Field(pattern=SHA256_RE.pattern)
    environment: Literal["live"]
    label: Literal["production"]


class DeclarativeTool(BaseModel):
    """A command description only. This schema deliberately has no executor field."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    verb: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=1024)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    authorization: Literal["required"] = "required"


class DefaultItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=200)
    kind: Literal["skill", "context_policy", "tool"]
    origin: SeifOrigin
    version: str = Field(pattern=SHA256_RE.pattern)
    digest: str = Field(pattern=SHA256_RE.pattern)
    license: str = Field(min_length=1, max_length=100)
    classification: Literal["PUBLIC", "INTERNAL"]
    promotion: PromotionRecord
    package_path: str | None = None
    files: tuple[DefaultFile, ...] = ()
    tool: DeclarativeTool | None = None

    @model_validator(mode="after")
    def validate_kind(self) -> DefaultItem:
        if not ITEM_ID_RE.fullmatch(self.id):
            raise ValueError("default item id contains unsupported characters")
        if self.origin.asset_id != self.id:
            raise ValueError("default id must match the SEIF source asset id")
        if self.version != self.origin.version_digest:
            raise ValueError("default version must pin the SEIF asset version digest")
        if self.package_path is not None:
            path = PurePosixPath(self.package_path)
            if path.is_absolute() or ".." in path.parts or "\\" in self.package_path:
                raise ValueError("package_path must stay inside the package")
        if self.kind in {"skill", "context_policy"} and (
            self.package_path is None or not self.files or self.tool is not None
        ):
            raise ValueError(f"{self.kind} defaults require packaged files and no tool body")
        if self.kind == "tool":
            if self.package_path is not None or self.files or self.tool is None:
                raise ValueError("tool defaults must be declarative metadata without packaged code")
            if self.digest != digest_json(self.tool.model_dump(mode="json")):
                raise ValueError("tool digest must cover its declarative contract")
        return self


class DefaultsCollection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    protocol: Literal["LANGCHAIN-SEIF-DEFAULTS-v1"]
    collection_id: str = Field(min_length=1, max_length=128)
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    digest: str = Field(pattern=SHA256_RE.pattern)
    items: tuple[DefaultItem, ...]

    @model_validator(mode="after")
    def unique_items(self) -> DefaultsCollection:
        ids = [item.id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("default item IDs must be unique")
        return self

    def digest_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"digest"})


class DefaultsError(ValueError):
    """Invalid, unanchored, or unavailable defaults collection."""


class DefaultsAnchorRequired(DefaultsError):
    pass


class DefaultsIntegrityError(DefaultsError):
    pass


class DefaultNotFound(DefaultsError):
    pass


class PolicyWideningDenied(DefaultsError):
    pass


def _safe_package_path(value: str) -> tuple[str, ...]:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value:
        raise DefaultsIntegrityError("invalid package resource path")
    return path.parts


def _resource_records(root: Any) -> list[dict[str, Any]]:
    """Read package resources without assuming they are extracted to a filesystem."""
    records: list[dict[str, Any]] = []

    def visit(node: Any, relative: PurePosixPath) -> None:
        for child in sorted(node.iterdir(), key=lambda item: item.name):
            child_relative = relative / child.name
            if child.is_dir():
                visit(child, child_relative)
            elif child.is_file():
                data = child.read_bytes()
                records.append({
                    "caminho": child_relative.as_posix(),
                    "sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
                    "tamanho": len(data),
                })

    visit(root, PurePosixPath())
    return records


def _path_records(root: Path) -> list[dict[str, Any]]:
    if root.is_symlink() or not root.is_dir():
        raise DefaultsIntegrityError("asset resource must be a real package directory")
    records: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise DefaultsIntegrityError("symlinks are not allowed in packaged defaults")
        if path.is_file():
            data = path.read_bytes()
            records.append({
                "caminho": path.relative_to(root).as_posix(),
                "sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
                "tamanho": len(data),
            })
    return records


def _records_equal(expected: Iterable[DefaultFile], actual: list[dict[str, Any]]) -> bool:
    return [item.model_dump(mode="json", by_alias=False) for item in expected] == [
        {"path": record["caminho"], "sha256": record["sha256"], "size": record["tamanho"]}
        for record in actual
    ]


def _collection_from_bytes(
    raw: bytes,
    resources: Any,
    expected_digest: str | None,
) -> DefaultsCollection:
    if expected_digest is None:
        raise DefaultsAnchorRequired("pass the collection digest pinned by the caller")
    if not SHA256_RE.fullmatch(expected_digest):
        raise DefaultsAnchorRequired("expected_digest must be sha256:<64 hex>")
    try:
        decoded = ler_json(raw.decode("utf-8"))
        collection = DefaultsCollection.model_validate(decoded)
    except (json.JSONDecodeError, ValueError) as exc:
        raise DefaultsIntegrityError(f"invalid defaults collection: {exc}") from exc
    calculated = digest_json(collection.digest_payload())
    if collection.digest != calculated or expected_digest != calculated:
        raise DefaultsIntegrityError("defaults collection digest does not match its external pin")

    for item in collection.items:
        if item.kind == "tool":
            # The item model admits only data fields; tools are never dispatched here.
            continue
        resource = resources.joinpath(*_safe_package_path(item.package_path or ""))
        records = _resource_records(resource)
        if not _records_equal(item.files, records):
            raise DefaultsIntegrityError(f"file list/digests differ for default asset {item.id}")
        calculated_item = digest_manifesto_pasta(records)
        if item.digest != calculated_item:
            raise DefaultsIntegrityError(f"content digest differs for default asset {item.id}")
    return collection


def load_default_collection(*, expected_digest: str | None = None) -> DefaultsCollection:
    """Load package defaults only when the caller supplies an external trust anchor."""
    package = files("langchain_seif.defaults")
    raw = package.joinpath("collection.json").read_bytes()
    return _collection_from_bytes(raw, package, expected_digest)


def load_collection_from_path(
    manifest_path: Path,
    *,
    assets_root: Path,
    expected_digest: str | None = None,
) -> DefaultsCollection:
    """Validate a collection fixture or release directory using the same loader."""
    manifest_path = Path(manifest_path)
    assets_root = Path(assets_root)
    raw = manifest_path.read_bytes()
    if expected_digest is None:
        raise DefaultsAnchorRequired("pass the collection digest pinned by the caller")
    if not SHA256_RE.fullmatch(expected_digest):
        raise DefaultsAnchorRequired("expected_digest must be sha256:<64 hex>")
    try:
        collection = DefaultsCollection.model_validate(ler_json(raw.decode("utf-8")))
    except (json.JSONDecodeError, ValueError) as exc:
        raise DefaultsIntegrityError(f"invalid defaults collection: {exc}") from exc
    calculated = digest_json(collection.digest_payload())
    if collection.digest != calculated or expected_digest != calculated:
        raise DefaultsIntegrityError("defaults collection digest does not match its external pin")
    for item in collection.items:
        if item.kind == "tool":
            continue
        resource_path = assets_root.joinpath(*_safe_package_path(item.package_path or ""))
        records = _path_records(resource_path)
        if not _records_equal(item.files, records):
            raise DefaultsIntegrityError(f"file list/digests differ for default asset {item.id}")
        if item.digest != digest_manifesto_pasta(records):
            raise DefaultsIntegrityError(f"content digest differs for default asset {item.id}")
    return collection


def select_defaults(
    collection: DefaultsCollection,
    *,
    include_ids: Iterable[str] | None = None,
) -> tuple[DefaultItem, ...]:
    """Explicit selection; an override can only narrow the pinned collection."""
    if include_ids is None:
        return collection.items
    requested = tuple(include_ids)
    if len(requested) != len(set(requested)):
        raise DefaultsError("duplicate default IDs in project override")
    by_id = {item.id: item for item in collection.items}
    unknown = sorted(set(requested) - set(by_id))
    if unknown:
        raise DefaultNotFound(f"unknown or unapproved default items: {', '.join(unknown)}")
    return tuple(by_id[item_id] for item_id in requested)


def resolve_context_policy(
    collection: DefaultsCollection,
    item_id: str,
    *,
    override: dict[str, Any] | None = None,
    assets_root: Path | None = None,
) -> dict[str, Any]:
    """Load an explicit policy reference and intersect limits with an optional project override."""
    item = next((candidate for candidate in collection.items if candidate.id == item_id), None)
    if item is None or item.kind != "context_policy" or item.package_path is None:
        raise DefaultNotFound(f"context policy default not found: {item_id}")
    if assets_root is None:
        package = files("langchain_seif.defaults")
        resource = package.joinpath(*_safe_package_path(item.package_path))
    else:
        resource = Path(assets_root).joinpath(*_safe_package_path(item.package_path))
    return _merge_policy_reference(item, resource, override)


def _merge_policy_reference(item: DefaultItem, resource: Any, override: dict[str, Any] | None) -> dict[str, Any]:
    records = _path_records(resource) if isinstance(resource, Path) else _resource_records(resource)
    if not _records_equal(item.files, records) or item.digest != digest_manifesto_pasta(records):
        raise DefaultsIntegrityError(f"context policy digest differs for {item.id}")
    if len(records) != 1:
        raise DefaultsIntegrityError("context policy asset must contain exactly one JSON document")
    policy_path = resource / records[0]["caminho"] if isinstance(resource, Path) else resource.joinpath(records[0]["caminho"])
    try:
        source = json.loads(policy_path.read_bytes())
    except json.JSONDecodeError as exc:
        raise DefaultsIntegrityError(f"invalid context policy JSON: {exc}") from exc
    if not isinstance(source, dict) or not isinstance(source.get("verbs"), dict):
        raise DefaultsIntegrityError("context policy must contain a verbs map")
    allowed_keys = {"expand", "layer_limits", "budget", "max_age_seconds", "min_relevance", "required_layers"}
    source_verbs = source["verbs"]
    for verb, parent in source_verbs.items():
        if not isinstance(verb, str) or not isinstance(parent, dict) or set(parent) - allowed_keys:
            raise DefaultsIntegrityError(f"invalid policy verb: {verb}")
        if "expand" in parent and type(parent["expand"]) is not bool:
            raise DefaultsIntegrityError(f"invalid expand value in source policy for {verb}")
        limits = parent.get("layer_limits", {})
        if not isinstance(limits, dict) or any(
            not isinstance(name, str) or type(limit) is not int or limit < 0
            for name, limit in limits.items()
        ):
            raise DefaultsIntegrityError(f"invalid layer_limits in source policy for {verb}")
        for key in ("budget", "max_age_seconds"):
            if key in parent and (type(parent[key]) is not int or parent[key] < 0):
                raise DefaultsIntegrityError(f"invalid {key} in source policy for {verb}")
        if "min_relevance" in parent and (
            type(parent["min_relevance"]) not in (int, float)
            or not math.isfinite(float(parent["min_relevance"]))
        ):
            raise DefaultsIntegrityError(f"invalid min_relevance in source policy for {verb}")
        required = parent.get("required_layers", [])
        if not isinstance(required, list) or any(not isinstance(layer, str) for layer in required):
            raise DefaultsIntegrityError(f"invalid required_layers in source policy for {verb}")
    if override is None:
        return source
    if set(override) - {"verbs"}:
        raise PolicyWideningDenied("project policy override may only restrict the verbs map")
    if not isinstance(override.get("verbs", {}), dict):
        raise PolicyWideningDenied("project policy verbs must be a map")
    effective = dict(source)
    override_verbs = override.get("verbs", {})
    unknown_verbs = set(override_verbs) - set(source_verbs)
    if unknown_verbs:
        raise PolicyWideningDenied(f"project override adds verbs: {', '.join(sorted(unknown_verbs))}")
    effective_verbs: dict[str, Any] = {}
    for verb, parent in source_verbs.items():
        child = override_verbs.get(verb)
        if child is None:
            continue  # omission narrows the available policy verbs
        if not isinstance(parent, dict) or not isinstance(child, dict):
            raise DefaultsIntegrityError(f"invalid policy verb: {verb}")
        if set(child) - allowed_keys:
            raise PolicyWideningDenied(f"project override adds policy fields for {verb}")
        if "expand" in child and type(child["expand"]) is not bool:
            raise PolicyWideningDenied(f"invalid expand override for {verb}")
        parent_limits = parent.get("layer_limits", {})
        child_limits = child.get("layer_limits", {})
        if not isinstance(child_limits, dict) or any(
            not isinstance(name, str) or type(limit) is not int or limit < 0
            for name, limit in child_limits.items()
        ):
            raise PolicyWideningDenied(f"invalid layer_limits override for {verb}")
        if set(child_limits) - set(parent_limits):
            raise PolicyWideningDenied(f"project override adds layers for {verb}")
        merged = dict(parent)
        merged["expand"] = parent.get("expand", False) and child.get("expand", False)
        for key in ("budget", "max_age_seconds"):
            if key in child:
                if type(child[key]) is not int or child[key] < 0:
                    raise PolicyWideningDenied(f"invalid {key} override for {verb}")
                merged[key] = min(parent.get(key, child[key]), child[key])
        if "min_relevance" in child:
            if (
                type(child["min_relevance"]) not in (int, float)
                or not math.isfinite(float(child["min_relevance"]))
            ):
                raise PolicyWideningDenied(f"invalid min_relevance override for {verb}")
            merged["min_relevance"] = max(
                float(parent.get("min_relevance", child["min_relevance"])),
                float(child["min_relevance"]),
            )
        merged["layer_limits"] = {
            key: min(parent_limits[key], child_limits.get(key, parent_limits[key]))
            for key in parent_limits
        }
        if "required_layers" in child:
            required = child["required_layers"]
            if not isinstance(required, list) or any(not isinstance(layer, str) for layer in required):
                raise PolicyWideningDenied(f"invalid required_layers override for {verb}")
            added = set(required) - set(parent.get("required_layers", []))
            if added:
                raise PolicyWideningDenied(f"project override adds required layers for {verb}")
        effective_verbs[verb] = merged
    effective["verbs"] = effective_verbs
    return effective


def stage_local_candidate(
    path: Path,
    *,
    format: Literal["agent-skill", "agents-md", "catalog-json"],
    source: str,
    license: str,
) -> dict[str, Any]:
    """Inspect a local import candidate without networking, copying, or executing it."""
    from langchain_seif.skills.validador import validar_skill

    path = Path(path)
    if not source.strip() or not license.strip():
        raise DefaultsError("candidate source and license are required")
    if format == "agent-skill":
        manifesto = validar_skill(path)
        files = _path_records(path)
        candidate_id = manifesto.nome
    elif format == "agents-md":
        if path.name != "AGENTS.md" or path.is_symlink() or not path.is_file():
            raise DefaultsError("agents-md candidate must be a local AGENTS.md file")
        data = path.read_bytes()
        files = [{"caminho": "AGENTS.md", "sha256": "sha256:" + hashlib.sha256(data).hexdigest(), "tamanho": len(data)}]
        candidate_id = "agents-md"
    else:
        if path.is_symlink() or not path.is_file():
            raise DefaultsError("catalog candidate must be a local JSON file")
        try:
            catalog = json.loads(path.read_bytes())
        except json.JSONDecodeError as exc:
            raise DefaultsError("catalog candidate must be valid JSON") from exc
        if not isinstance(catalog, (dict, list)):
            raise DefaultsError("catalog candidate must be a JSON object or array")
        data = path.read_bytes()
        files = [{"caminho": path.name, "sha256": "sha256:" + hashlib.sha256(data).hexdigest(), "tamanho": len(data)}]
        candidate_id = path.stem
    digest = digest_manifesto_pasta(files)
    return {
        "status": "candidate",
        "id": candidate_id,
        "format": format,
        "source": source,
        "license": license,
        "digest": digest,
        "files": files,
        "promoted": False,
        "included_in_defaults": False,
    }


def collection_schema() -> dict[str, Any]:
    """Return the versioned JSON Schema used by integrations and documentation."""
    return DefaultsCollection.model_json_schema()
