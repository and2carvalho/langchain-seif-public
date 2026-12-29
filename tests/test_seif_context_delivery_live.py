"""Opt-in end-to-end receipt check against a live SEIF session and local Ollama."""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import jcs
import pytest

from langchain_seif.config import get_settings
from langchain_seif.seif_context_delivery import (
    GovernedContextModel,
    governed_ollama_model,
    is_local_ollama_endpoint,
)

pytestmark = pytest.mark.seif


def test_live_seif_and_ollama_return_distinct_receipts_per_invocation():
    required = ("SEIF_START_SESSION_ID", "SEIF_EXECUTOR_ID", "LLM_BASE_URL", "LLM_MODEL")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        pytest.skip("live session/provider not configured: " + ", ".join(missing))

    settings = get_settings()
    if not is_local_ollama_endpoint(settings.LLM_BASE_URL):
        pytest.skip("live receipt integration requires a local Ollama endpoint")

    # Keep the actual canonical MCP `situate` result for bounded evidence. This
    # records what the current CLI resolved and composed without recording any
    # context payload text, credentials, or provider prompt. The constructor
    # callback receives a detached observation snapshot; the delivery object
    # itself remains immutable.
    situated: list[dict] = []
    model = governed_ollama_model(settings, observation_callback=situated.append)
    assert isinstance(model, GovernedContextModel)

    first = model.invoke_with_delivery("Reply with the single word: ready")
    second = model.invoke_with_delivery("Reply with the single word: ready")

    assert len(situated) == 2

    allow_decisions = [payload.get("authority_observation") for payload in situated]
    assert all(isinstance(item, dict) for item in allow_decisions)
    assert all(item["decision"] == "ALLOW" for item in allow_decisions)
    assert all(item["exact_composition_authorization"] == "ALLOW" for item in allow_decisions)
    assert all(item["request_id"] for item in allow_decisions)

    assert first.delivery.receipt_state == "CONSUMER_CONFIRMED"
    assert second.delivery.receipt_state == "CONSUMER_CONFIRMED"
    assert first.delivery.receipt_ref
    assert second.delivery.receipt_ref
    assert first.delivery.receipt_ref != second.delivery.receipt_ref
    assert first.delivery.delivery_attempt_id != second.delivery.delivery_attempt_id
    assert first.delivery.request_digest and second.delivery.request_digest
    assert first.delivery.identity_source == "engine_auth_me"
    assert second.delivery.identity_source == "engine_auth_me"
    assert first.delivery.authenticated_user_id and second.delivery.authenticated_user_id
    assert first.delivery.authenticated_principal_id and second.delivery.authenticated_principal_id
    assert first.delivery.session_id == os.environ["SEIF_START_SESSION_ID"]
    assert second.delivery.session_id == os.environ["SEIF_START_SESSION_ID"]
    assert first.delivery.lifecycle_id and second.delivery.lifecycle_id

    event_dir = Path(settings.SEIF_WORKSPACE) / ".seif" / "state" / "delivery-recorded-events"
    events = [
        json.loads((event_dir / f"{record.delivery.delivery_attempt_id}.json").read_text())
        for record in (first, second)
    ]
    for record, event in zip((first, second), events, strict=True):
        assert event["schema"] == "seif.delivery-recorded.v2"
        assert event["type"] == "delivery.recorded"
        assert event["delivery_attempt_id"] == record.delivery.delivery_attempt_id
        assert event["turn_id"] == record.delivery.turn_id
        assert event["consumer_receipt_id"] == record.delivery.receipt_ref
        assert event["request_digest"] == record.delivery.request_digest
        assert event["lifecycle_id"] == record.delivery.lifecycle_id
        assert event["authorization_decision_id"] == record.delivery.authorization_decision_id
        assert record.delivery.authorization_decision_id
        assert record.delivery.session_id == os.environ["SEIF_START_SESSION_ID"]

        binding_path = event_dir.parent / "delivery-identity-bindings" / f"{record.delivery.delivery_attempt_id}.json"
        binding = json.loads(binding_path.read_text(encoding="utf-8"))
        assert binding["schema"] == "seif.delivery-identity-binding.v2"
        assert binding["authorization_decision_id"] == event["authorization_decision_id"]
        assert binding["authorization_principal_id"] == record.delivery.authenticated_principal_id

    # The live call must have resolved the canonical profile and entry through
    # MCP, and the exact entry identity must be the one carried by each receipt.
    for record, payload in zip((first, second), situated, strict=True):
        authority = payload.get("authority_observation")
        assert isinstance(authority, dict)
        assert authority["request_id"] == record.delivery.delivery_attempt_id
        assert authority["decision_id"] == record.delivery.authorization_decision_id
        assert authority["principal_id"] == record.delivery.authenticated_principal_id
        profile = payload.get("profile")
        entry = payload.get("context_entry")
        assert isinstance(profile, dict) and profile.get("schema") == "seif.spatial-profile.v1"
        assert isinstance(profile.get("anchor"), dict)
        assert isinstance(profile.get("scope"), dict)
        assert isinstance(entry, dict) and entry.get("schema") == "seif.context-entry.v1"
        subject = entry.get("subject")
        assert isinstance(subject, dict)
        assert subject.get("session_id") == os.environ["SEIF_START_SESSION_ID"]
        assert subject.get("executor_id") == os.environ["SEIF_EXECUTOR_ID"]
        assert entry.get("classification_ceiling") == "INTERNAL"
        assert authority["requested_classification"] == entry["classification_ceiling"]
        assert payload.get("delivery_state") == "NOT_ATTEMPTED"
        delivery = payload.get("delivery")
        assert isinstance(delivery, dict)
        identity = delivery.get("context_entry")
        assert isinstance(identity, dict)
        assert identity.get("value") == record.delivery.context_entry_digest

    canonical_resolution_content = []
    for record, payload in zip((first, second), situated, strict=True):
        profile_bytes = jcs.canonicalize(payload["profile"])
        entry_for_digest = copy.deepcopy(payload["context_entry"])
        delivery_metadata = entry_for_digest.get("delivery")
        assert isinstance(delivery_metadata, dict)
        delivery_metadata.pop("digest", None)
        entry_bytes = jcs.canonicalize(entry_for_digest)
        profile_digest = "sha256:" + hashlib.sha256(profile_bytes).hexdigest()
        entry_digest = "sha256:" + hashlib.sha256(entry_bytes).hexdigest()
        assert profile_digest == payload["authority_observation"]["profile_digest"], (
            "independent profile JCS digest mismatch: "
            f"rehash={profile_digest} authority={payload['authority_observation']['profile_digest']}"
        )
        assert entry_digest == record.delivery.context_entry_digest, (
            "independent context entry JCS digest mismatch: "
            f"rehash={entry_digest} receipt={record.delivery.context_entry_digest}"
        )
        canonical_resolution_content.append({
            "attempt_id": record.delivery.delivery_attempt_id,
            "profile_canonical_jcs_base64": base64.b64encode(profile_bytes).decode("ascii"),
            "entry_canonical_jcs_base64": base64.b64encode(entry_bytes).decode("ascii"),
        })

    # Revoke the only explicit synthetic grant, then replay one exact request
    # ID and make a new situate call. Neither may reuse a prior ALLOW.
    admin_token = Path(os.environ["SEIF_G06_ADMIN_SESSION_TOKEN_PATH"]).read_text(
        encoding="utf-8"
    ).strip()
    admin_me_request = Request(
        os.environ["SEIF_ENGINE_URL"] + "/v1/auth/me",
        headers={"Authorization": "Bearer " + admin_token},
    )
    with urlopen(admin_me_request, timeout=5) as response:
        admin_me = json.loads(response.read())
    assert admin_me.get("principal_id") == os.environ["SEIF_G06_ADMIN_PRINCIPAL_ID"]
    assert admin_me.get("principal_id") != os.environ["SEIF_G06_WORKSPACE_OWNER_ID"]
    admin_access_request = Request(
        os.environ["SEIF_ENGINE_URL"] + "/v1/resolve-access",
        data=json.dumps({
            "principal_id": os.environ["SEIF_G06_ADMIN_PRINCIPAL_ID"],
            "principal_type": "user",
            "workspace_id": os.environ["SEIF_G06_WORKSPACE_ID"],
            "requested_classification": "INTERNAL",
        }).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + admin_token,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urlopen(admin_access_request, timeout=5) as response:
        admin_access = json.loads(response.read())
    assert admin_access.get("allowed") is True, (
        "synthetic admin's exact workspace grant was not recognized: "
        + json.dumps(admin_access, sort_keys=True)
    )
    assert admin_access.get("effective_role") == "admin", (
        "synthetic admin resolved with an unexpected role: "
        + json.dumps(admin_access, sort_keys=True)
    )
    revoke_request = Request(
        os.environ["SEIF_ENGINE_URL"]
        + f"/v1/workspaces/{os.environ['SEIF_G06_WORKSPACE_ID']}/grants/"
        + os.environ["SEIF_G06_PRINCIPAL_ID"],
        headers={"Authorization": "Bearer " + admin_token},
        method="DELETE",
    )
    try:
        with urlopen(revoke_request, timeout=5) as response:
            revoke_result = json.loads(response.read())
            revoke_status = response.status
    except HTTPError as exc:
        error_body = exc.read(2048).decode("utf-8", "replace")
        try:
            error_body = json.dumps(json.loads(error_body), sort_keys=True)
        except json.JSONDecodeError:
            pass
        raise AssertionError(
            f"governed workspace grant revoke failed with HTTP {exc.code}: "
            f"{error_body}"
        ) from exc
    assert revoke_status == 200
    assert type(revoke_result.get("deleted")) is bool
    assert revoke_result.get("deleted") is True
    assert revoke_result == {
        "workspace_id": os.environ["SEIF_G06_WORKSPACE_ID"],
        "principal_id": os.environ["SEIF_G06_PRINCIPAL_ID"],
        "deleted": True,
    }
    grant_delete_changed = revoke_result["deleted"]

    first_allow = allow_decisions[0]
    token_path = Path.home() / ".seif" / "session_token"
    token = token_path.read_text(encoding="utf-8").strip()
    replay_body = {
        "workspace_id": first_allow["workspace_id"],
        "profile_digest": first_allow["profile_digest"],
        "context_entry_digest": first_allow["context_entry_digest"],
        "requested_classification": first_allow["requested_classification"],
        "request_id": first_allow["request_id"],
    }
    replay_request = Request(
        settings.SEIF_ENGINE_URL + "/v1/context/authorize-composition",
        data=json.dumps(replay_body).encode("utf-8"),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(replay_request, timeout=5) as response:
            replay_status = response.status
            replay_decision = json.load(response)
    except HTTPError as exc:
        replay_status = exc.code
        replay_decision = json.load(exc)
    assert replay_status == 200
    assert replay_decision["decision"] == "DENY"
    assert replay_decision["event_type"] == "context.composition.denied"
    assert replay_decision["request_id"] == first_allow["request_id"]
    assert replay_decision["decision_id"] != first_allow["decision_id"]

    async def raw_denied_situate() -> dict:
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client

        async with (
            stdio_client(model._delivery._server()) as (read, write),
            ClientSession(read, write, client_info=None) as session,
        ):
            await session.initialize()
            result = await session.call_tool("situate", {"turn_id": "turn-post-revocation"})
        payload = getattr(result, "structuredContent", None)
        if not isinstance(payload, dict):
            for item in getattr(result, "content", []):
                text = getattr(item, "text", None)
                if not isinstance(text, str):
                    continue
                try:
                    candidate = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(candidate, dict):
                    payload = candidate
                    break
        if not isinstance(payload, dict):
            raise TypeError("denied situate returned no bounded structured result")
        nested = payload.get("result")
        if isinstance(nested, dict):
            payload = {**nested, "ok": payload.get("ok", True), "error": payload.get("error")}
        return payload

    denied_situate = asyncio.run(raw_denied_situate())
    denied_observation = denied_situate.get("authority_observation")
    assert isinstance(denied_observation, dict)
    assert denied_observation["decision"] == "DENY"
    assert denied_observation["exact_composition_authorization"] == "DENY"
    assert denied_observation["event_type"] == "context.composition.denied"
    assert denied_situate.get("ok") is False
    assert "delivery" not in denied_situate

    def decision_record(observation: dict, *, execution_kind: str) -> dict:
        return {
            "execution_kind": execution_kind,
            "request_id": observation["request_id"],
            "decision_id": observation["decision_id"],
            "session_reference": observation["session_reference"],
            "principal_id": observation["principal_id"],
            "workspace_id": observation["workspace_id"],
            "profile_digest": observation["profile_digest"],
            "context_entry_digest": observation["context_entry_digest"],
            "requested_classification": observation["requested_classification"],
            "decision": observation["decision"],
            "result": observation["decision"],
            "exact_composition_authorization": observation.get(
                "exact_composition_authorization", observation["decision"]
            ),
            "event_type": observation["event_type"],
        }

    authorization_decisions = [
        *(decision_record(item, execution_kind="situate") for item in allow_decisions),
        decision_record(replay_decision, execution_kind="allow_request_replayed_after_revoke"),
        decision_record(denied_observation, execution_kind="post_revocation_situate"),
    ]

    decision_ids = [item["decision_id"] for item in authorization_decisions]
    query_rows = (
        "import json, os, sys, psycopg\n"
        "ids=json.loads(sys.argv[1])\n"
        "with psycopg.connect(os.environ['SEIF_PG_DSN']) as conn:\n"
        "  with conn.cursor() as cur:\n"
        "    cur.execute('SELECT decision_id,decision_number,request_id,session_token_hash,principal_id::text,workspace_id,profile_digest,context_entry_digest,requested_classification,decision,event_type,effective_role,effective_ceiling,created_at FROM engine.context_composition_decisions WHERE decision_id=ANY(%s) ORDER BY decision_number', (ids,))\n"
        "    rows=cur.fetchall()\n"
        "print(json.dumps([{'decision_id':r[0],'decision_number':r[1],'request_id':r[2],'session_reference':'sha256:'+r[3].strip(),'principal_id':r[4],'workspace_id':r[5],'profile_digest':r[6],'context_entry_digest':r[7],'requested_classification':r[8],'decision':r[9],'event_type':r[10],'effective_role':r[11],'effective_ceiling':r[12],'decided_at':r[13].isoformat()} for r in rows]))\n"
    )
    rows_result = subprocess.run(
        [os.environ["SEIF_G06_ENGINE_PYTHON"], "-c", query_rows, json.dumps(decision_ids)],
        env=os.environ.copy(), text=True, capture_output=True, check=True,
    )
    authorization_decision_rows = json.loads(rows_result.stdout)
    assert len(authorization_decision_rows) == len(authorization_decisions)
    rows_by_id = {row["decision_id"]: row for row in authorization_decision_rows}
    for decision in authorization_decisions:
        row = rows_by_id[decision["decision_id"]]
        for field in (
            "request_id", "session_reference", "principal_id", "workspace_id",
            "profile_digest", "context_entry_digest", "requested_classification", "decision", "event_type",
        ):
            assert row[field] == decision[field]

    # Optional evidence output contains bounded metadata and digests, not raw
    # profile/grant/entry fields that may carry free-form text.
    evidence_path = os.environ.get("SEIF_G06_EVIDENCE_PATH")
    if evidence_path:
        def evidence_digest(value: object) -> str:
            canonical = json.dumps(
                value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
            return "sha256:" + hashlib.sha256(canonical).hexdigest()

        evidence = {
            "schema": "seif.langchain.g06-live-observation.v2",
            "observed_at": datetime.now(UTC).isoformat(),
            "owner_classification": "NOT_ASSESSED",
            "composition_authorized": allow_decisions[0]["decision"],
            "authorization_decisions": authorization_decisions,
            "authorization_decision_rows": authorization_decision_rows,
            "grant_revocation": {
                "workspace_id": os.environ["SEIF_G06_WORKSPACE_ID"],
                "grant_delete_changed": grant_delete_changed,
                "same_request_id_replay_result": replay_decision["decision"],
                "post_revocation_situate_result": denied_observation["decision"],
                "revocation_authority": {
                    "identity_source": "engine_auth_me",
                    "principal_id": admin_me["principal_id"],
                    "principal_is_workspace_owner": False,
                    "workspace_access_allowed": admin_access["allowed"] is True,
                    "workspace_access_role": admin_access["effective_role"],
                    "workspace_access_ceiling": admin_access["effective_ceiling"],
                },
            },
            "identity_source": "engine_auth_me",
            "principal_id": first.delivery.authenticated_principal_id,
            "user_id": first.delivery.authenticated_user_id,
            "session_id": os.environ["SEIF_START_SESSION_ID"],
            "executor_id": os.environ["SEIF_EXECUTOR_ID"],
            "cli_revision": os.environ.get("SEIF_CLI_REVISION", "not-declared"),
            "langchain_revision": os.environ.get("SEIF_LANGCHAIN_REVISION", "not-declared"),
            "langchain_source_tree_sha256": os.environ.get("SEIF_LANGCHAIN_SOURCE_TREE_SHA256", "not-declared"),
            "provider": "ollama-local",
            "resolution_and_composition": [
                {
                    "profile_anchor_digest": evidence_digest(payload["profile"]["anchor"]),
                    "profile_scope_mode": payload["profile"]["scope"].get("mode"),
                    "profile_scope_rule": payload["profile"]["scope"].get("rule"),
                    "profile_scope_ref_count": len(payload["profile"]["scope"].get("refs", [])),
                    "profile_scope_digest": evidence_digest(payload["profile"]["scope"]),
                    "authorization_basis_kind": payload["profile"].get("trust_basis", {}).get("kind"),
                    "profile_grant_count": len(payload["profile"].get("grants", [])),
                    "profile_grants_digest": evidence_digest(payload["profile"].get("grants", [])),
                    "entry_schema": payload["context_entry"]["schema"],
                    "profile_digest": payload["authority_observation"]["profile_digest"],
                    "entry_subject_digest": evidence_digest(payload["context_entry"]["subject"]),
                    "entry_profile_digest": payload["context_entry"]["profile"],
                    "entry_digest": record.delivery.context_entry_digest,
                    "governing_digest": evidence_digest(payload["context_entry"]["governing"]),
                }
                for record, payload in zip((first, second), situated, strict=True)
            ],
            "canonical_resolution_content": canonical_resolution_content,
            "consumer_receipts": [
                {
                    "attempt_id": record.delivery.delivery_attempt_id,
                    "turn_id": record.delivery.turn_id,
                    "context_entry_digest": record.delivery.context_entry_digest,
                    "authorization_decision_id": record.delivery.authorization_decision_id,
                    "authorization_request_id": allow_decisions[index]["request_id"],
                    "request_digest": record.delivery.request_digest,
                    "receipt_id": record.delivery.receipt_ref,
                    "session_id": record.delivery.session_id,
                    "principal_id": record.delivery.authenticated_principal_id,
                    "identity_source": record.delivery.identity_source,
                    "lifecycle_id": record.delivery.lifecycle_id,
                    "event_type": event["type"],
                    "workspace_id": event["workspace_id"],
                    "workspace_digest": evidence_digest(event["workspace_id"]),
                    "provider": event["provider"],
                    "model": event["model"],
                }
                for index, (record, event) in enumerate(zip((first, second), events, strict=True))
            ],
            "limitations": [
                "Observation is unsigned until included in a test-authority-signed bundle.",
                "Owner classification is not assessed by this test; Engine AuthMe identity alone does not establish it.",
                "The Engine binds caller-supplied profile/entry digests and the entry classification ceiling to the verified session grant; it does not independently resolve or verify the referenced local content.",
                "No formation-delivery event is established by this test.",
                "Receipt proves successful consumer transport, not model comprehension.",
            ],
        }
        target = Path(evidence_path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
