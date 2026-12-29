"""Versioned resolver fixtures; none of these fixtures is a live G07 proof."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource

from langchain_seif.asset_resolution import (
    RESPONSE_SCHEMA,
    AssetResolutionError,
    SeifAssetResolutionRequester,
    build_asset_resolution_request,
    validate_asset_resolution_response,
)

ASSET = "seif-asset://ws_15f35ea51399c068/golden-kernel-guru"
VERSION_DIGEST = "sha256:5560252ff846dc800b4b4391d8b705bcefd8dcc3b721a243ee2ec9038499ccaf"
CAPTURE_DIGEST = "sha256:8160d8f948c3e46457fa32074cdf305805d4cc8e764324693f6909d17672069c"
CONTENT = "Fixture bytes only; this is not the governed asset content."
CONTENT_DIGEST = "sha256:" + hashlib.sha256(CONTENT.encode("utf-8")).hexdigest()
SCOPE = {
    "workspace_id": "ws_15f35ea51399c068",
    "project_id": "project-fixture",
    "simulation_id": "simulation-fixture",
    "team_id": "team-fixture",
    "agent_id": "agent-fixture",
    "session_id": "session-fixture",
}


@pytest.fixture
def deterministic_resolution_fixture():
    """Canonical source coordinates plus synthetic bytes; live is explicitly false."""
    return {
        "fixture_marker": "DETERMINISTIC_TEST_FIXTURE_NOT_LIVE",
        "source_coordinates": {
            "asset_ref": ASSET,
            "version_digest": VERSION_DIGEST,
            "capture_digest": CAPTURE_DIGEST,
            "content_sha256": CONTENT_DIGEST,
        },
        "response": {
            "schema": RESPONSE_SCHEMA,
            "request": build_asset_resolution_request(ASSET, SCOPE),
            "asset_ref": ASSET,
            "revision": VERSION_DIGEST,
            "capture_digest": CAPTURE_DIGEST,
            "authorization": {
                "decision": "ALLOW",
                "decision_id": "decision-fixture-1",
                "capability": "asset.resolve",
                "asset_ref": ASSET,
                "revision": VERSION_DIGEST,
                "capture_digest": CAPTURE_DIGEST,
                "scope": dict(SCOPE),
                "principal_id": "principal-fixture-1",
                "session_reference": "sha256:" + "1" * 64,
                "grant_id": "grant-fixture-1",
                "grant_revision": "sha256:" + "2" * 64,
                "grant_state": "ACTIVE",
                "revoked": False,
                "exact_scope": True,
            },
            "source_authentication": {
                "status": "NOT_PROVEN",
                "identity_source": None,
                "principal_id": None,
                "session_id": None,
                "session_reference": None,
                "decision_id": None,
                "identity_event_ref": None,
                "authorization_event_ref": None,
            },
            "asset": {
                "asset_ref": ASSET,
                "revision": VERSION_DIGEST,
                "capture_digest": CAPTURE_DIGEST,
                "media_type": "text/markdown",
                "content_sha256": CONTENT_DIGEST,
                "content": CONTENT,
            },
            "sources": [
                {
                    "asset_ref": ASSET,
                    "revision": VERSION_DIGEST,
                    "capture_digest": CAPTURE_DIGEST,
                    "content_sha256": CONTENT_DIGEST,
                    "locator": "fixture://not-live/golden-kernel-guru/SKILL.md",
                }
            ],
            "live": False,
            "status": "RESOLVED",
            "denial_reason": None,
        },
    }


def _response_validator():
    docs = Path(__file__).parents[1] / "docs" / "contracts"
    request_schema = json.loads((docs / "seif.asset-resolution-request.v1.schema.json").read_text())
    response_schema = json.loads((docs / "seif.asset-resolution.v1.schema.json").read_text())
    registry = Registry().with_resource(
        request_schema["$id"], Resource.from_contents(request_schema)
    )
    return request_schema, Draft202012Validator(response_schema, registry=registry)


def test_versioned_schemas_validate_canonical_source_fixture(deterministic_resolution_fixture):
    fixture = deterministic_resolution_fixture
    assert fixture["fixture_marker"] == "DETERMINISTIC_TEST_FIXTURE_NOT_LIVE"
    request_schema, response_validator = _response_validator()
    Draft202012Validator(request_schema).validate(fixture["response"]["request"])
    response_validator.validate(fixture["response"])


def test_fixture_separates_asset_version_capture_and_content_digest(
    deterministic_resolution_fixture,
):
    fixture = deterministic_resolution_fixture
    preview = validate_asset_resolution_response(
        fixture["response"],
        asset_ref=ASSET,
        expected_scope=SCOPE,
    )
    assert preview.revision == VERSION_DIGEST
    assert preview.capture_digest == CAPTURE_DIGEST
    assert preview.content_sha256 == CONTENT_DIGEST
    assert len({preview.revision, preview.capture_digest, preview.content_sha256}) == 3
    assert preview.live is False
    with pytest.raises(AssetResolutionError, match="not verified"):
        preview.to_context_recovery()


def test_alias_without_governed_binding_is_rejected(deterministic_resolution_fixture):
    with pytest.raises(AssetResolutionError, match="canonical seif-asset://"):
        build_asset_resolution_request("#GOLDEN_KERNEL_GURU", SCOPE)
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    response["asset_ref"] = "#GOLDEN_KERNEL_GURU"
    with pytest.raises(AssetResolutionError, match="canonical asset_ref"):
        validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)


def test_alias_or_other_resource_cannot_be_echoed_as_requested_asset(
    deterministic_resolution_fixture,
):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    response["request"]["asset_ref"] = "seif-asset://ws_15f35ea51399c068/other-asset"
    with pytest.raises(AssetResolutionError, match="request echo"):
        validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)


def test_denial_schema_requires_empty_asset_payload(deterministic_resolution_fixture):
    _, response_validator = _response_validator()
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    response["authorization"].update(
        decision="DENY",
        grant_state="REVOKED",
        revoked=True,
    )
    response["source_authentication"] = copy.deepcopy(
        deterministic_resolution_fixture["response"]["source_authentication"]
    )
    response["asset"] = None
    response["sources"] = []
    response["status"] = "DENIED"
    response["denial_reason"] = "grant_revoked"
    response_validator.validate(response)
    response["asset"] = copy.deepcopy(deterministic_resolution_fixture["response"]["asset"])
    with pytest.raises(ValidationError):
        response_validator.validate(response)


@pytest.mark.parametrize(
    "mutation, message",
    [
        (
            lambda value: value.update(asset_ref="seif-asset://ws_15f35ea51399c068/other"),
            "canonical asset_ref",
        ),
        (lambda value: value["asset"].update(content="tampered"), "content_sha256"),
        (
            lambda value: value["sources"][0].update(
                asset_ref="seif-asset://ws_15f35ea51399c068/other"
            ),
            "source 0",
        ),
        (lambda value: value["asset"].update(revision=CONTENT_DIGEST), "asset payload"),
        (lambda value: value["sources"][0].update(revision=CONTENT_DIGEST), "source 0"),
    ],
)
def test_asset_resolution_rejects_reference_and_digest_mismatch(
    deterministic_resolution_fixture,
    mutation,
    message,
):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    mutation(response)
    with pytest.raises(AssetResolutionError, match=message):
        validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)


@pytest.mark.parametrize(
    "change",
    [
        lambda response: response["request"]["scope"].update(workspace_id="other-workspace"),
        lambda response: response["authorization"]["scope"].update(team_id="other-team"),
        lambda response: response["authorization"].update(exact_scope=False),
        lambda response: response["authorization"].update(grant_state="REVOKED", revoked=True),
    ],
)
def test_asset_resolution_rejects_request_scope_and_revocation_mismatch(
    deterministic_resolution_fixture,
    change,
):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    change(response)
    with pytest.raises(AssetResolutionError):
        validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)


def test_scope_denial_never_produces_content(deterministic_resolution_fixture):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    response["authorization"].update(decision="DENY", exact_scope=False)
    response["asset"] = None
    response["sources"] = []
    response["live"] = False
    response["status"] = "DENIED"
    response["denial_reason"] = "scope_mismatch"
    preview = validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)
    assert preview.status == "DENIED"
    assert preview.content == ""
    assert preview.sources == ()


def test_missing_asset_deny_does_not_invent_digest_coordinates(deterministic_resolution_fixture):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    response["authorization"].update(
        decision="DENY", grant_state="REVOKED", revoked=True, exact_scope=False,
        revision=None, capture_digest=None,
    )
    response["revision"] = response["capture_digest"] = None
    response["asset"] = None
    response["sources"] = []
    response["status"] = "DENIED"
    response["denial_reason"] = "asset_not_found"
    preview = validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)
    assert preview.revision is None and preview.capture_digest is None
    assert preview.to_context_recovery().status == "BLOCKED"


def test_live_claim_requires_verified_authme_and_engine_event_correlation(
    deterministic_resolution_fixture,
):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    response["live"] = True
    with pytest.raises(AssetResolutionError, match="AuthMe/Engine"):
        validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)


def test_self_asserted_live_authentication_never_becomes_context_recovery(
    deterministic_resolution_fixture,
):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    auth = response["authorization"]
    response["source_authentication"] = {
        "status": "VERIFIED",
        "identity_source": "engine_auth_me",
        "principal_id": auth["principal_id"],
        "session_id": SCOPE["session_id"],
        "session_reference": auth["session_reference"],
        "decision_id": auth["decision_id"],
        "identity_event_ref": "self-asserted-identity-event",
        "authorization_event_ref": "self-asserted-authorization-event",
    }
    response["live"] = True
    preview = validate_asset_resolution_response(
        response, asset_ref=ASSET, expected_scope=SCOPE
    )
    assert preview.live is False
    with pytest.raises(AssetResolutionError, match="not verified"):
        preview.to_context_recovery()


def test_request_requires_exact_v1_scope_and_canonical_ref():
    with pytest.raises(AssetResolutionError, match="exact v1 scope"):
        build_asset_resolution_request(ASSET, {**SCOPE, "extra": "must fail"})
    with pytest.raises(AssetResolutionError, match="canonical seif-asset://"):
        build_asset_resolution_request("#GOLDEN_KERNEL_GURU", SCOPE)


def test_asset_resolution_enforces_bounded_content(deterministic_resolution_fixture):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    content = "x" * 65_537
    digest = "sha256:" + hashlib.sha256(content.encode()).hexdigest()
    response["asset"].update(content=content, content_sha256=digest)
    response["sources"][0].update(content_sha256=digest)
    with pytest.raises(AssetResolutionError, match="64 KiB"):
        validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)


def test_asset_resolution_rejects_unsafe_and_oversized_locators(
    deterministic_resolution_fixture,
):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    response["sources"][0]["locator"] = "file://" + "/" + "Users/owner/private.txt"
    with pytest.raises(AssetResolutionError, match="prohibited locator scheme"):
        validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)
    response["sources"][0]["locator"] = "fixture://" + "x" * 2_049
    with pytest.raises(AssetResolutionError, match="2048 bytes"):
        validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)


def test_asset_resolution_rejects_excessive_source_lists(deterministic_resolution_fixture):
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    response["sources"] *= 33
    with pytest.raises(AssetResolutionError, match="32-source limit"):
        validate_asset_resolution_response(response, asset_ref=ASSET, expected_scope=SCOPE)


def test_requester_does_not_accept_arbitrary_callback():
    with pytest.raises(AssetResolutionError, match="canonical seif-asset://"):
        SeifAssetResolutionRequester("ws_15f35ea51399c068", lambda _request: {})


def test_requester_binds_asset_ref_and_requires_authenticated_engine_session(monkeypatch):
    requester = SeifAssetResolutionRequester.for_asset_ref(ASSET)
    with pytest.raises(AssetResolutionError, match="bound canonical ref"):
        requester("consumer", "objective", ASSET + "-other", object())
    monkeypatch.delenv("SEIF_ENGINE_TOKEN", raising=False)
    from langchain_seif.config import get_settings
    get_settings.cache_clear()
    from datetime import UTC, datetime
    from langchain_seif.behavior import ToolCompleted
    event = ToolCompleted(
        session_id=SCOPE["session_id"], agent_id=SCOPE["agent_id"],
        project_id=SCOPE["project_id"], simulation_id=SCOPE["simulation_id"],
        team_id=SCOPE["team_id"], operation_id="tool-1", arguments={}, outcome={},
        error_code="deterministic", retryable=False, input_revision="r1",
        output_revision="r1", attempt=1, effect="read", occurred_at=datetime.now(UTC),
        auth_me_session_id=SCOPE["session_id"], auth_me_session_reference="sha256:" + "1" * 64,
        auth_me_principal_id="principal-fixture-1", auth_me_receipt_ref="ref-receipt-fixture",
    )
    with pytest.raises(AssetResolutionError, match="SEIF_ENGINE_TOKEN"):
        requester("consumer", "objective", ASSET, event)


def test_requester_posts_exact_scope_and_accepts_engine_allow(
    deterministic_resolution_fixture, monkeypatch
):
    import json
    from datetime import UTC, datetime
    from langchain_seif import asset_resolution
    from langchain_seif.behavior import ToolCompleted
    from langchain_seif.config import get_settings

    monkeypatch.setenv("SEIF_ENGINE_TOKEN", "synthetic-session-secret")
    monkeypatch.setenv("SEIF_ENGINE_URL", "http://127.0.0.1:7331")
    get_settings.cache_clear()
    response = copy.deepcopy(deterministic_resolution_fixture["response"])
    response["live"] = True
    auth = response["authorization"]
    response["source_authentication"] = {
        "status": "VERIFIED", "identity_source": "engine_auth_me",
        "principal_id": auth["principal_id"], "session_id": SCOPE["session_id"],
        "session_reference": auth["session_reference"], "decision_id": auth["decision_id"],
        "identity_event_ref": "ref-identity-test", "authorization_event_ref": "ref-authorization-test",
    }
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return json.dumps(response).encode()

    def open_url(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(asset_resolution.urllib.request, "urlopen", open_url)
    event = ToolCompleted(
        session_id=SCOPE["session_id"], agent_id=SCOPE["agent_id"],
        project_id=SCOPE["project_id"], simulation_id=SCOPE["simulation_id"],
        team_id=SCOPE["team_id"], operation_id="tool-1", arguments={}, outcome={},
        error_code="deterministic", retryable=False, input_revision="r1",
        output_revision="r1", attempt=1, effect="read", occurred_at=datetime.now(UTC),
        auth_me_session_id=SCOPE["session_id"], auth_me_session_reference="sha256:" + "1" * 64,
        auth_me_principal_id="principal-fixture-1", auth_me_receipt_ref="ref-receipt-fixture",
    )
    recovery = SeifAssetResolutionRequester.for_asset_ref(ASSET)(
        "consumer", "objective", ASSET, event
    )
    assert recovery.status == "OK"
    posted = json.loads(captured["request"].data)
    assert posted["scope"] == dict(SCOPE)
    assert captured["request"].full_url == "http://127.0.0.1:7331/v1/assets/resolve"
    assert captured["request"].get_header("Authorization") == "Bearer synthetic-session-secret"
