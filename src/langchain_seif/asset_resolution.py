"""Consumer-side contract for authenticated, exact-scope SEIF asset resolution.

The requester calls the Engine's native ``POST /v1/assets/resolve`` operation
using an authenticated user session and a confirmed G06 AuthMe receipt.
"""

from __future__ import annotations

import hashlib
import re
import json
import urllib.error
import urllib.request
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from langchain_seif.behavior import ContextRecovery, ToolCompleted

REQUEST_SCHEMA = "seif.asset-resolution-request.v1"
RESPONSE_SCHEMA = "seif.asset-resolution.v1"
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_CANONICAL_ASSET_REF = re.compile(
    r"seif-asset://[A-Za-z0-9_-]{1,128}/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z"
)
_SCOPE_FIELDS = frozenset(
    {"workspace_id", "project_id", "simulation_id", "team_id", "agent_id", "session_id"}
)
_MAX_CONTENT_BYTES = 65_536
_MAX_SOURCES = 32
_MAX_LOCATOR_BYTES = 2_048


class AssetResolutionError(ValueError):
    """The resolver response is malformed, unbound, or unverified."""


@dataclass(frozen=True)
class AssetResolutionPreview:
    """Integrity-checked response data that is not necessarily live-authorized."""

    asset_ref: str
    revision: str | None
    capture_digest: str | None
    content_sha256: str
    content: str
    sources: tuple[dict[str, Any], ...]
    authorization: dict[str, Any]
    source_authentication: dict[str, Any]
    live: bool
    status: str
    denial_reason: str | None = None

    def to_context_recovery(self) -> ContextRecovery:
        """Convert only a response correlated to the authenticated Engine decision."""
        if self.status == "DENIED":
            return ContextRecovery(
                asset_ref=self.asset_ref, status="BLOCKED", revision=self.revision,
                sources=(), messages=(), unknowns=(self.denial_reason or "engine_denied",),
                authorization=dict(self.authorization),
            )
        if not self.live or self.source_authentication.get("status") != "VERIFIED":
            raise AssetResolutionError("Engine/AuthMe source authentication is not verified")
        return ContextRecovery(
            asset_ref=self.asset_ref, status="OK", revision=self.revision,
            sources=self.sources,
            messages=({"role": "system", "content": self.content},),
            authorization=dict(self.authorization),
        )


def _required_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AssetResolutionError(f"{label} must be a non-empty string")
    return value


def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or _DIGEST.fullmatch(value) is None:
        raise AssetResolutionError(f"{label} must be a sha256 digest")
    return value


def _asset_ref(value: Any, label: str = "asset_ref") -> str:
    if not isinstance(value, str) or _CANONICAL_ASSET_REF.fullmatch(value) is None:
        raise AssetResolutionError(f"{label} must be a canonical seif-asset:// ResourceRef")
    return value


def canonical_asset_workspace(asset_ref: str) -> str:
    """Return the workspace component from a canonical ResourceRef."""
    return _asset_ref(asset_ref).removeprefix("seif-asset://").split("/", 1)[0]


def _check_asset_workspace(asset_ref: str, scope: Mapping[str, Any]) -> None:
    workspace_id = asset_ref.removeprefix("seif-asset://").split("/", 1)[0]
    if workspace_id != scope.get("workspace_id"):
        raise AssetResolutionError("canonical asset_ref workspace does not match the exact scope")


def _scope(scope: Mapping[str, Any]) -> dict[str, str]:
    if not isinstance(scope, Mapping) or set(scope) != _SCOPE_FIELDS:
        raise AssetResolutionError("scope must contain the exact v1 scope fields")
    return {key: _required_string(scope[key], f"scope.{key}") for key in sorted(_SCOPE_FIELDS)}


def build_asset_resolution_request(
    asset_ref: str,
    scope: Mapping[str, Any],
) -> dict[str, Any]:
    """Build a v1 request from the exact canonical ResourceRef and scope."""
    exact_scope = _scope(scope)
    canonical_ref = _asset_ref(asset_ref)
    _check_asset_workspace(canonical_ref, exact_scope)
    return {
        "schema": REQUEST_SCHEMA,
        "asset_ref": canonical_ref,
        "scope": exact_scope,
    }


def validate_asset_resolution_response(
    response: Mapping[str, Any],
    *,
    asset_ref: str,
    expected_scope: Mapping[str, Any],
    authenticated_engine: bool = False,
) -> AssetResolutionPreview:
    """Validate a response as source data without asserting live provenance.

    ``revision`` is the governed SEIF version digest. ``capture_digest`` is the
    capture coordinate, and ``content_sha256`` hashes only returned UTF-8 bytes;
    they are separate values and are never substituted for one another.
    """
    asset_ref = _asset_ref(asset_ref, "expected asset_ref")
    if not isinstance(response, Mapping) or response.get("schema") != RESPONSE_SCHEMA:
        raise AssetResolutionError("unsupported asset-resolution response schema")
    required = {
        "schema",
        "request",
        "asset_ref",
        "revision",
        "capture_digest",
        "authorization",
        "source_authentication",
        "asset",
        "sources",
        "live",
        "status",
        "denial_reason",
    }
    if set(response) != required:
        raise AssetResolutionError(
            "asset-resolution response does not match the closed v1 envelope"
        )
    if response.get("asset_ref") != asset_ref:
        raise AssetResolutionError("resolved canonical asset_ref does not match the request")
    revision_value = response.get("revision")
    capture_value = response.get("capture_digest")
    expected = _scope(expected_scope)
    _check_asset_workspace(asset_ref, expected)

    request = response.get("request")
    if not isinstance(request, Mapping) or set(request) != {"schema", "asset_ref", "scope"}:
        raise AssetResolutionError("request echo is missing or malformed")
    if request.get("schema") != REQUEST_SCHEMA or request.get("asset_ref") != asset_ref:
        raise AssetResolutionError("request echo does not match the canonical asset reference")
    if _scope(request.get("scope", {})) != expected:
        raise AssetResolutionError("request scope does not match the expected scope")

    authorization = response.get("authorization")
    auth_fields = {
        "decision",
        "decision_id",
        "capability",
        "asset_ref",
        "revision",
        "capture_digest",
        "scope",
        "principal_id",
        "session_reference",
        "grant_id",
        "grant_revision",
        "grant_state",
        "revoked",
        "exact_scope",
    }
    if not isinstance(authorization, Mapping) or set(authorization) != auth_fields:
        raise AssetResolutionError("Engine authorization does not match the v1 shape")
    if revision_value is None and capture_value is None:
        if authorization.get("decision") != "DENY":
            raise AssetResolutionError("only a missing-resource denial may omit asset digests")
        revision = capture_digest = None
    else:
        revision = _digest(revision_value, "revision")
        capture_digest = _digest(capture_value, "capture_digest")
    if (
        authorization.get("asset_ref") != asset_ref
        or authorization.get("revision") != revision
        or authorization.get("capture_digest") != capture_digest
    ):
        raise AssetResolutionError("Engine decision is not bound to this asset version and capture")
    if authorization.get("capability") != "asset.resolve":
        raise AssetResolutionError("Engine capability is not asset.resolve")
    if _scope(authorization.get("scope", {})) != expected:
        raise AssetResolutionError("Engine decision scope does not match the request")
    for field in ("decision_id", "principal_id", "grant_id"):
        _required_string(authorization.get(field), f"authorization.{field}")
    _digest(authorization.get("session_reference"), "authorization.session_reference")
    _digest(authorization.get("grant_revision"), "authorization.grant_revision")
    if authorization.get("decision") not in {"ALLOW", "DENY"}:
        raise AssetResolutionError("Engine decision must be ALLOW or DENY")
    if authorization.get("grant_state") not in {"ACTIVE", "REVOKED"}:
        raise AssetResolutionError("Engine grant state is invalid")
    if not isinstance(authorization.get("revoked"), bool) or not isinstance(
        authorization.get("exact_scope"), bool
    ):
        raise AssetResolutionError("Engine revocation and exact-scope fields must be boolean")
    if (authorization.get("grant_state") == "REVOKED") != authorization.get("revoked"):
        raise AssetResolutionError("Engine revocation marker conflicts with grant state")

    source_auth = response.get("source_authentication")
    source_fields = {
        "status",
        "identity_source",
        "principal_id",
        "session_id",
        "session_reference",
        "decision_id",
        "identity_event_ref",
        "authorization_event_ref",
    }
    if not isinstance(source_auth, Mapping) or set(source_auth) != source_fields:
        raise AssetResolutionError("AuthMe source authentication does not match v1 shape")
    if source_auth.get("status") not in {"VERIFIED", "NOT_PROVEN"}:
        raise AssetResolutionError("source authentication status is invalid")
    if source_auth.get("status") == "VERIFIED":
        if (
            source_auth.get("identity_source") != "engine_auth_me"
            or source_auth.get("principal_id") != authorization.get("principal_id")
            or source_auth.get("session_id") != expected["session_id"]
            or source_auth.get("session_reference") != authorization.get("session_reference")
            or source_auth.get("decision_id") != authorization.get("decision_id")
        ):
            raise AssetResolutionError(
                "AuthMe identity/session does not correlate with Engine decision"
            )
        _required_string(source_auth.get("identity_event_ref"), "identity_event_ref")
        _required_string(source_auth.get("authorization_event_ref"), "authorization_event_ref")

    if not isinstance(response.get("live"), bool):
        raise AssetResolutionError("live must be boolean")
    if response["live"] != (source_auth.get("status") == "VERIFIED"):
        raise AssetResolutionError(
            "live status must match verified AuthMe/Engine source authentication"
        )
    status = response.get("status")
    if status not in {"RESOLVED", "DENIED"}:
        raise AssetResolutionError("resolution status is invalid")
    if authorization.get("decision") == "DENY" or status == "DENIED":
        if (
            authorization.get("decision") != "DENY"
            or status != "DENIED"
            or response.get("asset") is not None
            or response.get("sources") != []
        ):
            raise AssetResolutionError("DENY response must not disclose asset content")
        reason = _required_string(response.get("denial_reason"), "denial_reason")
        return AssetResolutionPreview(
            asset_ref,
            revision,
            capture_digest,
            "",
            "",
            (),
            dict(authorization),
            dict(source_auth),
            response["live"],
            "DENIED",
            reason,
        )
    if (
        authorization.get("decision") != "ALLOW"
        or status != "RESOLVED"
        or authorization.get("grant_state") != "ACTIVE"
        or authorization.get("revoked")
        or authorization.get("exact_scope") is not True
        or response.get("denial_reason") is not None
    ):
        raise AssetResolutionError("ALLOW conflicts with deny, revocation, or scope state")

    asset = response.get("asset")
    asset_fields = {
        "asset_ref",
        "revision",
        "capture_digest",
        "media_type",
        "content_sha256",
        "content",
    }
    if not isinstance(asset, Mapping) or set(asset) != asset_fields:
        raise AssetResolutionError("ALLOW response is missing the resolved asset")
    if (
        asset.get("asset_ref") != asset_ref
        or asset.get("revision") != revision
        or asset.get("capture_digest") != capture_digest
    ):
        raise AssetResolutionError("asset payload does not match the canonical version")
    content = asset.get("content")
    if not isinstance(content, str) or not content:
        raise AssetResolutionError("asset content must be non-empty UTF-8 text")
    content_bytes = content.encode("utf-8")
    if len(content_bytes) > _MAX_CONTENT_BYTES:
        raise AssetResolutionError("asset content exceeds the v1 64 KiB limit")
    content_sha256 = _digest(asset.get("content_sha256"), "content_sha256")
    if "sha256:" + hashlib.sha256(content_bytes).hexdigest() != content_sha256:
        raise AssetResolutionError("asset bytes do not match content_sha256")
    if asset.get("media_type") not in {"text/plain", "text/markdown", "application/json"}:
        raise AssetResolutionError("asset media type is unsupported")

    sources = response.get("sources")
    if not isinstance(sources, list) or not sources:
        raise AssetResolutionError("ALLOW response requires a verified source")
    safe_sources: list[dict[str, Any]] = []
    for index, source in enumerate(sources):
        source_fields = {"asset_ref", "revision", "capture_digest", "content_sha256", "locator"}
        if not isinstance(source, Mapping) or set(source) != source_fields:
            raise AssetResolutionError(f"source {index} does not match the v1 shape")
        if (
            source.get("asset_ref") != asset_ref
            or source.get("revision") != revision
            or source.get("capture_digest") != capture_digest
            or source.get("content_sha256") != content_sha256
        ):
            raise AssetResolutionError(f"source {index} does not match asset/version/content")
        safe_sources.append(
            {
                "asset_ref": asset_ref,
                "revision": revision,
                "capture_digest": capture_digest,
                "content_sha256": content_sha256,
                "sha256": content_sha256,
                "locator": _locator(source.get("locator"), f"sources[{index}].locator"),
            }
        )
        if len(safe_sources) > _MAX_SOURCES:
            raise AssetResolutionError("asset resolution exceeds the 32-source limit")
    if sum(len(item["locator"].encode("utf-8")) for item in safe_sources) > 8_192:
        raise AssetResolutionError("asset source locators exceed the 8 KiB aggregate limit")
    return AssetResolutionPreview(
        asset_ref,
        revision,
        capture_digest,
        content_sha256,
        content,
        tuple(safe_sources),
        dict(authorization),
        dict(source_auth),
        bool(response["live"] and authenticated_engine),
        "RESOLVED",
    )


def _locator(value: Any, label: str) -> str:
    locator = _required_string(value, label)
    encoded = locator.encode("utf-8")
    if len(encoded) > _MAX_LOCATOR_BYTES or any(ord(char) < 0x20 for char in locator):
        raise AssetResolutionError(f"{label} is invalid or exceeds 2048 bytes")
    parsed = urllib.parse.urlsplit(locator)
    if parsed.scheme.lower() in {"file", "data", "javascript"}:
        raise AssetResolutionError(f"{label} uses a prohibited locator scheme")
    if locator.startswith(("/", "\\")) or "\x00" in locator:
        raise AssetResolutionError(f"{label} must not disclose a local filesystem path")
    return locator


class SeifAssetResolutionRequester:
    """Call the Engine's authenticated exact-scope asset resolution operation."""

    def __init__(self, workspace_id: str, asset_ref: str | None = None):
        self.workspace_id = _required_string(workspace_id, "workspace_id")
        self.asset_ref = _asset_ref(asset_ref) if asset_ref is not None else None

    @classmethod
    def for_asset_ref(cls, asset_ref: str) -> SeifAssetResolutionRequester:
        canonical_ref = _asset_ref(asset_ref)
        workspace_id = canonical_asset_workspace(canonical_ref)
        return cls(workspace_id, canonical_ref)

    def __call__(
        self, consumer: str, objective: str, asset_ref: str, event: ToolCompleted
    ) -> ContextRecovery:
        _required_string(consumer, "consumer")
        _required_string(objective, "objective")
        requested_ref = _asset_ref(asset_ref)
        if self.asset_ref is not None and requested_ref != self.asset_ref:
            raise AssetResolutionError("requested asset does not match the bound canonical ref")
        if self.workspace_id != canonical_asset_workspace(requested_ref):
            raise AssetResolutionError("requested asset is outside the bound workspace")
        if not all((event.auth_me_session_id, event.auth_me_session_reference,
                    event.auth_me_principal_id, event.auth_me_receipt_ref)):
            raise AssetResolutionError("a confirmed G06 AuthMe receipt is required for asset recovery")
        scope = {
            "workspace_id": self.workspace_id,
            "project_id": event.project_id,
            "simulation_id": event.simulation_id,
            "team_id": event.team_id,
            "agent_id": event.agent_id,
            "session_id": event.auth_me_session_id,
        }
        request = build_asset_resolution_request(requested_ref, scope)
        from langchain_seif.config import get_settings

        settings = get_settings()
        if settings.SEIF_ENGINE_TOKEN is None:
            raise AssetResolutionError("SEIF_ENGINE_TOKEN must be set to an authenticated user session")
        token = settings.SEIF_ENGINE_TOKEN.get_secret_value()
        url = settings.SEIF_ENGINE_URL.rstrip("/") + "/v1/assets/resolve"
        parsed_url = urllib.parse.urlsplit(url)
        if parsed_url.scheme != "https" and parsed_url.hostname not in {"127.0.0.1", "::1", "localhost"}:
            raise AssetResolutionError("authenticated asset resolution requires HTTPS outside loopback")
        body = json.dumps(request, separators=(",", ":")).encode("utf-8")
        http_request = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(http_request, timeout=15) as response:
                payload = json.loads(response.read(1_000_000).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                error_payload = json.loads(exc.read(65_536).decode("utf-8"))
                error_code = error_payload.get("error", {}).get("code", "engine_error")
            except (ValueError, AttributeError):
                error_code = "engine_error"
            raise AssetResolutionError(f"Engine asset.resolve returned HTTP {exc.code} ({error_code})") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise AssetResolutionError("Engine asset.resolve request failed") from exc
        preview = validate_asset_resolution_response(
            payload, asset_ref=requested_ref, expected_scope=scope,
            authenticated_engine=True,
        )
        recovery = preview.to_context_recovery()
        source_auth = dict(preview.source_authentication)
        if (
            source_auth.get("principal_id") != event.auth_me_principal_id
            or source_auth.get("session_id") != event.auth_me_session_id
            or source_auth.get("session_reference") != event.auth_me_session_reference
            or not event.auth_me_receipt_ref
        ):
            raise AssetResolutionError("Engine decision does not correlate with the confirmed G06 receipt")
        authorization = dict(recovery.authorization or {})
        authorization["source_authentication"] = source_auth
        authorization["g06_auth_me_receipt_ref"] = event.auth_me_receipt_ref
        return ContextRecovery(
            asset_ref=recovery.asset_ref, status=recovery.status, revision=recovery.revision,
            sources=recovery.sources, messages=recovery.messages, unknowns=recovery.unknowns,
            authorization=authorization,
        )
