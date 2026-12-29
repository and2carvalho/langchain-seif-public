"""Per-invocation transport receipt metadata for governed model calls."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from langchain_openai import ChatOpenAI

from langchain_seif.config import Settings
from langchain_seif.seif_context_delivery import (
    DeliveryReceipt,
    DeliveryTicket,
    GovernedContextModel,
    GovernedInvocationError,
    GovernedInvocationResult,
    InvocationDeliveryRecord,
    SeifContextDelivery,
    SeifDeliveryError,
    _AsyncReceiptTransport,
    _ReceiptTransport,
    is_authenticated_seif_delivery,
)

MODEL = "fixture-model"
BASE_URL = "http://provider-fixture/v1"
PRIVATE_PROMPT = "private prompt payload 4f88"
PRIVATE_CREDENTIAL = "fixture-secret-credential-781"
CONTEXT_ENTRY = {"entry_id": "entry-fixture", "selected_context": "governed fixture"}
CONTEXT_ENTRY_DIGEST = "sha256:" + "a" * 64
GO_CONTEXT_ENTRY = {
    "fraction": 1.5,
    "integer": 42,
    "markup": "<tag>&",
    "unicode": "café",
}
# SHA-256 of Go encoding/json.Marshal output, which escapes HTML-sensitive bytes:
# {"fraction":1.5,"integer":42,"markup":"\u003ctag\u003e\u0026","unicode":"café"}
GO_CONTEXT_ENTRY_DIGEST = "sha256:765eb4f0aafa316b168e2780a0d5e5d7a2c94f6a11b59cd63d49e6c9fa4902f7"
AUTH_DECISION_ID = "ctxdec_0123456789abcdef0123456789abcdef"
AUTH_SESSION_REFERENCE = "sha256:" + "c" * 64
AUTH_PRINCIPAL_ID = "principal-owner"


def _completion(content: str) -> dict[str, Any]:
    return {
        "id": "completion-fixture",
        "object": "chat.completion",
        "created": 1,
        "model": MODEL,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
    }


def _confirmed_event(
    arguments: dict[str, Any], receipt_id: str, context_digest: str = GO_CONTEXT_ENTRY_DIGEST
) -> dict[str, Any]:
    return {
        "schema": "seif.delivery-recorded.v2",
        "type": "delivery.recorded",
        "delivery_attempt_id": arguments["delivery_attempt_id"],
        "lifecycle_id": "lifecycle-current",
        "workspace_id": "workspace-current",
        "consumer_id": "consumer-current",
        "client": "codex",
        "adapter": "langchain-seif",
        "turn_id": arguments["turn_id"],
        "context_entry_digest": context_digest,
        "authorization_decision_id": AUTH_DECISION_ID,
        "authorization_session_reference": AUTH_SESSION_REFERENCE,
        "authorization_principal_id": AUTH_PRINCIPAL_ID,
        "request_digest": arguments["request_digest"],
        "provider": arguments["provider"],
        "provider_endpoint": arguments["provider_endpoint"],
        "model": arguments["model"],
        "model_version": arguments["model_version"],
        "consumer_receipt_id": receipt_id,
        "consumer_received_at": "2026-12-12T04:00:00Z",
    }


def _identity_sidecar(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": "seif.delivery-identity-binding.v2",
        "identity_source": "engine_auth_me",
        "authenticated_user_id": "user-owner",
        "authenticated_principal_id": "principal-owner",
        "session_id": "session-current",
        "lifecycle_id": event["lifecycle_id"],
        "attempt_id": event["delivery_attempt_id"],
        "turn_id": event["turn_id"],
        "context_entry_digest": event["context_entry_digest"],
        "authorization_decision_id": event["authorization_decision_id"],
        "authorization_session_reference": event["authorization_session_reference"],
        "authorization_principal_id": event["authorization_principal_id"],
        "request_digest": event["request_digest"],
        "consumer_receipt_id": event["consumer_receipt_id"],
        "workspace_id": event["workspace_id"],
        "consumer_id": event["consumer_id"],
        "client": event["client"],
        "adapter": event["adapter"],
        "provider": event["provider"],
        "provider_endpoint": event["provider_endpoint"],
        "model": event["model"],
        "model_version": event["model_version"],
        "received_at": event["consumer_received_at"],
    }


def test_server_pins_configured_engine_url_and_only_forwards_isolated_session_env(
    monkeypatch, tmp_path
):
    home = tmp_path / "synthetic-home"
    workspace = tmp_path / "synthetic-workspace"
    home.mkdir()
    workspace.mkdir()
    seif_home = home / ".seif"
    seif_home.mkdir()
    session_file = seif_home / "session_token"
    session_file.write_text("synthetic-session-token\n", encoding="utf-8")
    session_file.chmod(0o600)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("SEIF_HOME", str(seif_home))
    monkeypatch.setenv("SEIF_ENGINE_URL", "https://must-not-be-inherited.invalid")
    monkeypatch.setenv("SEIF_ENGINE_TOKEN", "synthetic-secret-must-not-be-forwarded")
    monkeypatch.setenv("SEIF_OWNER_TOKEN", "owner-secret-must-not-be-forwarded")
    monkeypatch.setenv("SEIF_START_SESSION_ID", "synthetic-session")
    monkeypatch.setenv("SEIF_EXECUTOR_ID", "sdk-lead-test")

    delivery = SeifContextDelivery(
        SimpleNamespace(
            SEIF_WORKSPACE=str(workspace),
            SEIF_BIN="/tmp/seif-test-bin",
            SEIF_ENGINE_URL="http://127.0.0.1:8765",
            LLM_BASE_URL="http://provider-fixture/v1",
        )
    )

    server = delivery._server()
    assert server.args == ["mcp", "serve", "--engine-url", "http://127.0.0.1:8765"]
    assert server.cwd == workspace.resolve()
    assert server.env["HOME"] == str(home)
    assert server.env["SEIF_HOME"] == str(seif_home)
    assert server.env["SEIF_START_SESSION_ID"] == "synthetic-session"
    assert server.env["SEIF_EXECUTOR_ID"] == "sdk-lead-test"
    assert "SEIF_ENGINE_URL" not in server.env
    assert "SEIF_ENGINE_TOKEN" not in server.env
    assert "SEIF_OWNER_TOKEN" not in server.env
    assert session_file.resolve() == home.resolve() / ".seif" / "session_token"
    assert session_file.read_text(encoding="utf-8") == "synthetic-session-token\n"


class _DeliveryHarness:
    def __init__(self) -> None:
        self.sequence = 0
        self.confirmed: list[tuple[str, str, str]] = []
        self.cancelled: list[str] = []

    def _ticket(self) -> DeliveryTicket:
        self.sequence += 1
        return DeliveryTicket(
            attempt_id=f"attempt-{self.sequence}",
            turn_id=f"turn-{self.sequence}",
            context_entry=dict(CONTEXT_ENTRY),
            context_entry_digest=CONTEXT_ENTRY_DIGEST,
            authorization_decision_id=AUTH_DECISION_ID,
            authorization_session_reference=AUTH_SESSION_REFERENCE,
            authorization_principal_id=AUTH_PRINCIPAL_ID,
        )

    def situate_sync(self) -> DeliveryTicket:
        return self._ticket()

    async def situate(self) -> DeliveryTicket:
        return self._ticket()

    def _make_receipt(self, ticket: DeliveryTicket, body: bytes) -> DeliveryReceipt:
        digest = "sha256:" + hashlib.sha256(body).hexdigest()
        ref = f"receipt-{ticket.attempt_id}"
        self.confirmed.append((ticket.attempt_id, digest, ref))
        return DeliveryReceipt(
            reference=ref,
            state="CONSUMER_CONFIRMED",
            lifecycle_id=f"lifecycle-{ticket.attempt_id}",
            session_id=f"session-{ticket.attempt_id}",
            identity_source="engine_auth_me",
            authenticated_user_id=f"user-{ticket.attempt_id}",
            authenticated_principal_id=f"principal-{ticket.attempt_id}",
        )

    def _confirm_sync(self, ticket: DeliveryTicket, body: bytes, model: str) -> DeliveryReceipt:
        assert model == MODEL
        return self._make_receipt(ticket, body)

    async def _confirm(self, ticket: DeliveryTicket, body: bytes, model: str) -> DeliveryReceipt:
        assert model == MODEL
        return self._make_receipt(ticket, body)

    def cancel_sync(self, ticket: DeliveryTicket) -> None:
        self.cancelled.append(ticket.attempt_id)

    async def cancel(self, ticket: DeliveryTicket) -> None:
        self.cancelled.append(ticket.attempt_id)


def _model(
    delivery: _DeliveryHarness,
    sync_script: list[dict[str, Any] | Exception] | None = None,
    async_script: list[dict[str, Any] | Exception] | None = None,
):
    sync_script = list(sync_script or [])
    async_script = list(async_script or [])
    requests: list[tuple[bytes, str | None]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = request.read()
        requests.append((body, request.headers.get("authorization")))
        response = sync_script.pop(0)
        if isinstance(response, Exception):
            raise response
        return httpx.Response(200, json=response)

    async def ahandle(request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        requests.append((body, request.headers.get("authorization")))
        response = async_script.pop(0)
        if isinstance(response, Exception):
            raise response
        return httpx.Response(200, json=response)

    sync_inner = httpx.MockTransport(handle)
    async_inner = httpx.MockTransport(ahandle)
    sync_client = httpx.Client(transport=_ReceiptTransport(delivery, MODEL, sync_inner))
    async_client = httpx.AsyncClient(transport=_AsyncReceiptTransport(delivery, MODEL, async_inner))
    provider = ChatOpenAI(
        model=MODEL,
        base_url=BASE_URL,
        api_key=PRIVATE_CREDENTIAL,
        http_client=sync_client,
        http_async_client=async_client,
        max_retries=0,
    )
    return (
        GovernedContextModel.for_test_only(provider, delivery),
        requests,
        sync_client,
        async_client,
    )


def _metadata_tuple(record: InvocationDeliveryRecord) -> tuple[type, ...]:
    return tuple(type(getattr(record, name)) for name in record.__dataclass_fields__)


def test_context_digest_and_receipt_reference_are_taken_from_bounded_canonical_data():
    delivery = SimpleNamespace(settings=SimpleNamespace(LLM_BASE_URL=BASE_URL), _logical_endpoint=lambda: BASE_URL)
    request: dict[str, Any] = {}
    request_body = b'{"exact":"provider request"}'
    identity = {
        "kind": "sha256",
        "value": GO_CONTEXT_ENTRY_DIGEST,
        "basis": "canonical-json:spatial-context-entry",
    }

    async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert name == "consumer_delivery_confirm"
        request.update(arguments)
        receipt_id = "seif-receipt-fixture"
        event = _confirmed_event(arguments, receipt_id)
        return {
            "delivery_attempt_id": arguments["delivery_attempt_id"],
            "authorization_decision_id": AUTH_DECISION_ID,
            "request_digest": arguments["request_digest"],
            "context_entry": identity,
            "delivery_identity": _identity_sidecar(event),
            "delivery_event": event,
            "delivery_state": "CONSUMER_CONFIRMED",
            "consumer_receipt_id": receipt_id,
        }

    delivery._call = call
    ticket = DeliveryTicket(
        "attempt-exact",
        "turn-exact",
        dict(GO_CONTEXT_ENTRY),
        GO_CONTEXT_ENTRY_DIGEST,
        AUTH_DECISION_ID,
        AUTH_SESSION_REFERENCE,
        AUTH_PRINCIPAL_ID,
    )
    receipt = asyncio.run(SeifContextDelivery._confirm(delivery, ticket, request_body, MODEL))

    assert receipt == DeliveryReceipt(
        reference="seif-receipt-fixture",
        state="CONSUMER_CONFIRMED",
        lifecycle_id="lifecycle-current",
        session_id="session-current",
        session_reference=AUTH_SESSION_REFERENCE,
        identity_source="engine_auth_me",
        authenticated_user_id="user-owner",
        authenticated_principal_id="principal-owner",
        authorization_decision_id=AUTH_DECISION_ID,
    )
    assert request["delivery_attempt_id"] == ticket.attempt_id
    assert request["turn_id"] == ticket.turn_id
    assert request["request_digest"] == "sha256:" + hashlib.sha256(request_body).hexdigest()
    assert ticket.context_entry_digest == identity["value"]


def test_delivery_is_registered_only_after_validated_authme_confirmation(monkeypatch):
    delivery = SeifContextDelivery(
        Settings(
            SEIF_WORKSPACE="workspace-confirmed",
            SEIF_BIN="seif",
            SEIF_ENGINE_URL="http://127.0.0.1:8765",
            LLM_BASE_URL=BASE_URL,
        )
    )
    assert is_authenticated_seif_delivery(delivery) is False
    ticket = DeliveryTicket(
        "attempt-confirmed",
        "turn-confirmed",
        dict(GO_CONTEXT_ENTRY),
        GO_CONTEXT_ENTRY_DIGEST,
        AUTH_DECISION_ID,
        AUTH_SESSION_REFERENCE,
        AUTH_PRINCIPAL_ID,
    )

    async def confirmed_call(_self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert name == "consumer_delivery_confirm"
        receipt_id = "receipt-authme-confirmed"
        event = _confirmed_event(arguments, receipt_id)
        return {
            "delivery_attempt_id": ticket.attempt_id,
            "authorization_decision_id": AUTH_DECISION_ID,
            "request_digest": arguments["request_digest"],
            "context_entry": {"kind": "sha256", "value": GO_CONTEXT_ENTRY_DIGEST},
            "delivery_identity": _identity_sidecar(event),
            "delivery_event": event,
            "delivery_state": "CONSUMER_CONFIRMED",
            "consumer_receipt_id": receipt_id,
        }

    monkeypatch.setattr(SeifContextDelivery, "_call", confirmed_call)
    asyncio.run(delivery._confirm(ticket, b"authenticated request bytes", MODEL))
    assert is_authenticated_seif_delivery(delivery) is True


def test_situate_preserves_go_context_entry_digest_instead_of_rehashing_in_python():
    delivery = SimpleNamespace(settings=SimpleNamespace(LLM_BASE_URL=BASE_URL), _logical_endpoint=lambda: BASE_URL)

    async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert name == "situate"
        identity = {
            "kind": "sha256",
            "value": GO_CONTEXT_ENTRY_DIGEST,
            "basis": "canonical-json:spatial-context-entry",
        }
        return {
            "delivery_state": "NOT_ATTEMPTED",
            "context_entry": dict(GO_CONTEXT_ENTRY),
            "delivery": {
                "delivery_attempt_id": "attempt-from-seif",
                "turn_id": arguments["turn_id"],
                "context_entry": identity,
                "authorization_decision_id": AUTH_DECISION_ID,
            },
            "authority_observation": {
                "decision": "ALLOW",
                "exact_composition_authorization": "ALLOW",
                "decision_id": AUTH_DECISION_ID,
                "session_reference": AUTH_SESSION_REFERENCE,
                "principal_id": AUTH_PRINCIPAL_ID,
            },
        }

    delivery._call = call
    ticket = asyncio.run(SeifContextDelivery.situate(delivery))

    assert ticket.context_entry == GO_CONTEXT_ENTRY
    assert ticket.context_entry_digest == GO_CONTEXT_ENTRY_DIGEST
    # Python's JSON rendering escapes these differently from Go encoding/json.
    python_digest = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(
                GO_CONTEXT_ENTRY, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
    )
    assert python_digest != ticket.context_entry_digest


def test_situate_observer_receives_detached_result_and_delivery_stays_immutable(monkeypatch):
    observed: list[dict[str, Any]] = []
    result = {
        "delivery_state": "NOT_ATTEMPTED",
        "context_entry": dict(GO_CONTEXT_ENTRY),
        "delivery": {
            "delivery_attempt_id": "attempt-observed",
            "turn_id": "turn-observed",
            "context_entry": {
                "kind": "sha256",
                "value": GO_CONTEXT_ENTRY_DIGEST,
                "basis": "canonical-json:spatial-context-entry",
            },
            "authorization_decision_id": AUTH_DECISION_ID,
        },
        "authority_observation": {
            "decision": "ALLOW",
            "exact_composition_authorization": "ALLOW",
            "decision_id": AUTH_DECISION_ID,
            "session_reference": AUTH_SESSION_REFERENCE,
            "principal_id": AUTH_PRINCIPAL_ID,
        },
    }
    delivery = SeifContextDelivery(
        Settings(
            SEIF_WORKSPACE="workspace-observed",
            SEIF_BIN="seif",
            SEIF_ENGINE_URL="http://127.0.0.1:8765",
            LLM_BASE_URL=BASE_URL,
        ),
        observation_callback=observed.append,
    )

    async def fake_call(_self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert name == "situate"
        assert arguments["turn_id"].startswith("turn-")
        result["delivery"]["turn_id"] = arguments["turn_id"]
        return result

    monkeypatch.setattr(SeifContextDelivery, "_call", fake_call)
    ticket = asyncio.run(delivery.situate())

    assert len(observed) == 1
    assert observed[0] == result
    observed[0]["context_entry"]["markup"] = "observer mutation"
    assert ticket.context_entry == GO_CONTEXT_ENTRY
    with pytest.raises(AttributeError, match="instances are immutable"):
        delivery._call = fake_call


def test_delivery_rejects_mutable_instance_attributes():
    delivery = SeifContextDelivery(
        Settings(
            SEIF_WORKSPACE="workspace-immutable",
            SEIF_BIN="seif",
            SEIF_ENGINE_URL="http://127.0.0.1:8765",
            LLM_BASE_URL=BASE_URL,
        )
    )
    with pytest.raises(AttributeError, match="instances are immutable"):
        delivery._call = object()


@pytest.mark.parametrize(
    "mismatch",
    [
        "result_attempt",
        "result_authorization",
        "result_request",
        "context_entry",
        "event_context",
        "event_attempt",
        "event_turn",
        "event_request",
        "event_receipt",
        "event_authorization",
        "event_schema_missing",
        "event_schema_mismatch",
        "event_type",
        "event_provider",
        "event_endpoint",
        "event_model",
        "event_model_version",
        "sidecar_schema",
        "sidecar_attempt",
        "sidecar_turn",
        "sidecar_context",
        "sidecar_authorization",
        "sidecar_request",
        "sidecar_receipt",
        "sidecar_lifecycle",
        "sidecar_workspace",
        "sidecar_consumer",
        "sidecar_client",
        "sidecar_adapter",
        "sidecar_provider",
        "sidecar_endpoint",
        "sidecar_model",
        "sidecar_model_version",
        "sidecar_received_at",
    ],
)
def test_confirm_rejects_mismatched_legacy_event_or_identity_sidecar(mismatch: str):
    delivery = SimpleNamespace(settings=SimpleNamespace(LLM_BASE_URL=BASE_URL), _logical_endpoint=lambda: BASE_URL)
    ticket = DeliveryTicket(
        "attempt-current",
        "turn-current",
        dict(CONTEXT_ENTRY),
        CONTEXT_ENTRY_DIGEST,
        AUTH_DECISION_ID,
        AUTH_SESSION_REFERENCE,
        AUTH_PRINCIPAL_ID,
    )
    request_body = b'{"request":"current"}'
    request_digest = "sha256:" + hashlib.sha256(request_body).hexdigest()

    async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert name == "consumer_delivery_confirm"
        receipt_id = "receipt-current"
        event = _confirmed_event(arguments, receipt_id, ticket.context_entry_digest)
        sidecar = _identity_sidecar(event)
        result = {
            "delivery_attempt_id": ticket.attempt_id,
            "authorization_decision_id": ticket.authorization_decision_id,
            "request_digest": request_digest,
            "context_entry": {
                "kind": "sha256",
                "value": ticket.context_entry_digest,
                "basis": "canonical-json:spatial-context-entry",
            },
            "delivery_identity": sidecar,
            "delivery_event": event,
            "delivery_state": "CONSUMER_CONFIRMED",
            "consumer_receipt_id": receipt_id,
        }
        if mismatch == "result_attempt":
            result["delivery_attempt_id"] = "attempt-stale"
        elif mismatch == "result_authorization":
            result["authorization_decision_id"] = "ctxdec_" + "0" * 32
        elif mismatch == "result_request":
            result["request_digest"] = "sha256:" + "0" * 64
        elif mismatch == "context_entry":
            result["context_entry"]["value"] = "sha256:" + "0" * 64
        elif mismatch == "event_context":
            event["context_entry_digest"] = "sha256:" + "0" * 64
        elif mismatch == "event_attempt":
            event["delivery_attempt_id"] = "attempt-stale"
        elif mismatch == "event_turn":
            event["turn_id"] = "turn-stale"
        elif mismatch == "event_request":
            event["request_digest"] = "sha256:" + "0" * 64
        elif mismatch == "event_receipt":
            event["consumer_receipt_id"] = "receipt-stale"
        elif mismatch == "event_authorization":
            event["authorization_decision_id"] = "ctxdec_" + "0" * 32
        elif mismatch == "event_schema_missing":
            event.pop("schema")
        elif mismatch == "event_schema_mismatch":
            event["schema"] = "seif.delivery-recorded.v0"
        elif mismatch == "event_type":
            event["type"] = "delivery.recorded.v0"
        elif mismatch == "event_provider":
            event["provider"] = "provider-stale"
        elif mismatch == "event_endpoint":
            event["provider_endpoint"] = "endpoint-stale"
        elif mismatch == "event_model":
            event["model"] = "model-stale"
        elif mismatch == "event_model_version":
            event["model_version"] = "version-stale"
        elif mismatch == "sidecar_schema":
            sidecar["schema"] = "seif.delivery-identity-binding.v0"
        elif mismatch == "sidecar_attempt":
            sidecar["attempt_id"] = "attempt-stale"
        elif mismatch == "sidecar_turn":
            sidecar["turn_id"] = "turn-stale"
        elif mismatch == "sidecar_context":
            sidecar["context_entry_digest"] = "sha256:" + "0" * 64
        elif mismatch == "sidecar_authorization":
            sidecar["authorization_decision_id"] = "ctxdec_" + "0" * 32
        elif mismatch == "sidecar_request":
            sidecar["request_digest"] = "sha256:" + "0" * 64
        elif mismatch == "sidecar_receipt":
            sidecar["consumer_receipt_id"] = "receipt-stale"
        elif mismatch == "sidecar_lifecycle":
            sidecar["lifecycle_id"] = "lifecycle-stale"
        elif mismatch == "sidecar_workspace":
            sidecar["workspace_id"] = "workspace-stale"
        elif mismatch == "sidecar_consumer":
            sidecar["consumer_id"] = "consumer-stale"
        elif mismatch == "sidecar_client":
            sidecar["client"] = "client-stale"
        elif mismatch == "sidecar_adapter":
            sidecar["adapter"] = "adapter-stale"
        elif mismatch == "sidecar_provider":
            sidecar["provider"] = "provider-stale"
        elif mismatch == "sidecar_endpoint":
            sidecar["provider_endpoint"] = "endpoint-stale"
        elif mismatch == "sidecar_model":
            sidecar["model"] = "model-stale"
        elif mismatch == "sidecar_model_version":
            sidecar["model_version"] = "version-stale"
        else:
            sidecar["received_at"] = "2026-12-11T04:00:00Z"
        return result

    delivery._call = call
    with pytest.raises(SeifDeliveryError, match="match|invalid"):
        asyncio.run(SeifContextDelivery._confirm(delivery, ticket, request_body, MODEL))


@pytest.mark.parametrize(
    "identity_fields",
    [
        {},
        {
            "identity_source": "executor_env",
            "authenticated_user_id": "fake",
            "authenticated_principal_id": "fake",
        },
        {
            "identity_source": "engine_auth_me",
            "authenticated_user_id": "",
            "authenticated_principal_id": "principal-fake",
        },
        {
            "session_id": "",
            "identity_source": "engine_auth_me",
            "authenticated_user_id": "user-owner",
            "authenticated_principal_id": "principal-owner",
        },
    ],
)
def test_confirm_does_not_promote_missing_or_invalid_identity(identity_fields):
    delivery = SimpleNamespace(settings=SimpleNamespace(LLM_BASE_URL=BASE_URL), _logical_endpoint=lambda: BASE_URL)
    ticket = DeliveryTicket(
        "attempt-current",
        "turn-current",
        dict(CONTEXT_ENTRY),
        CONTEXT_ENTRY_DIGEST,
        AUTH_DECISION_ID,
        AUTH_SESSION_REFERENCE,
        AUTH_PRINCIPAL_ID,
    )
    request_body = b'{"request":"current"}'
    request_digest = "sha256:" + hashlib.sha256(request_body).hexdigest()

    async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert name == "consumer_delivery_confirm"
        event = _confirmed_event(arguments, "receipt-current", ticket.context_entry_digest)
        sidecar = _identity_sidecar(event)
        for key in ("identity_source", "authenticated_user_id", "authenticated_principal_id"):
            sidecar.pop(key)
        sidecar.update(identity_fields)
        return {
            "delivery_attempt_id": ticket.attempt_id,
            "authorization_decision_id": ticket.authorization_decision_id,
            "request_digest": request_digest,
            "context_entry": {
                "kind": "sha256",
                "value": ticket.context_entry_digest,
                "basis": "canonical-json:spatial-context-entry",
            },
            "delivery_identity": sidecar,
            "delivery_event": event,
            "delivery_state": "CONSUMER_CONFIRMED",
            "consumer_receipt_id": "receipt-current",
        }

    delivery._call = call
    with pytest.raises(SeifDeliveryError, match="complete Engine AuthMe identity"):
        asyncio.run(SeifContextDelivery._confirm(delivery, ticket, request_body, MODEL))


def test_confirm_requires_identity_sidecar_for_g06():
    delivery = SimpleNamespace(settings=SimpleNamespace(LLM_BASE_URL=BASE_URL), _logical_endpoint=lambda: BASE_URL)
    delivery._logical_endpoint = lambda: "provider-fixture"
    ticket = DeliveryTicket(
        "attempt-current",
        "turn-current",
        dict(CONTEXT_ENTRY),
        CONTEXT_ENTRY_DIGEST,
        AUTH_DECISION_ID,
        AUTH_SESSION_REFERENCE,
        AUTH_PRINCIPAL_ID,
    )
    request_body = b'{"request":"current"}'
    request_digest = "sha256:" + hashlib.sha256(request_body).hexdigest()
    args = {
        "delivery_attempt_id": ticket.attempt_id,
        "authorization_decision_id": ticket.authorization_decision_id,
        "turn_id": ticket.turn_id,
        "request_digest": request_digest,
        "provider": "ollama",
        "provider_endpoint": "provider-fixture",
        "model": MODEL,
        "model_version": "not-reported-by-endpoint",
    }
    event = _confirmed_event(args, "receipt-current", ticket.context_entry_digest)

    async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert name == "consumer_delivery_confirm"
        return {
            "delivery_attempt_id": ticket.attempt_id,
            "authorization_decision_id": ticket.authorization_decision_id,
            "request_digest": request_digest,
            "context_entry": {
                "kind": "sha256",
                "value": ticket.context_entry_digest,
                "basis": "canonical-json:spatial-context-entry",
            },
            "delivery_event": event,
            "delivery_state": "CONSUMER_CONFIRMED",
            "consumer_receipt_id": "receipt-current",
        }

    delivery._call = call
    with pytest.raises(SeifDeliveryError, match="sidecar is required"):
        asyncio.run(SeifContextDelivery._confirm(delivery, ticket, request_body, MODEL))


def test_consecutive_sync_invocations_keep_exact_ticket_and_receipt_correlation():
    delivery = _DeliveryHarness()
    model, requests, sync_client, async_client = _model(
        delivery, [_completion("first"), _completion("second")]
    )
    try:
        first = model.invoke_with_delivery(PRIVATE_PROMPT)
        second = model.invoke_with_delivery(PRIVATE_PROMPT)

        assert isinstance(first, GovernedInvocationResult)
        assert isinstance(first.delivery, InvocationDeliveryRecord)
        assert first.result.content == "first"
        assert second.result.content == "second"
        assert first.delivery.turn_id == "turn-1"
        assert second.delivery.turn_id == "turn-2"
        assert first.delivery.delivery_attempt_id == "attempt-1"
        assert second.delivery.delivery_attempt_id == "attempt-2"
        assert first.delivery.context_entry_digest == CONTEXT_ENTRY_DIGEST
        assert second.delivery.context_entry_digest == CONTEXT_ENTRY_DIGEST
        assert first.delivery.receipt_ref == "receipt-attempt-1"
        assert second.delivery.receipt_ref == "receipt-attempt-2"
        assert first.delivery.receipt_state == second.delivery.receipt_state == "CONSUMER_CONFIRMED"
        assert [item[0] for item in delivery.confirmed] == ["attempt-1", "attempt-2"]
        assert first.delivery.request_digest == delivery.confirmed[0][1]
        assert second.delivery.request_digest == delivery.confirmed[1][1]
        assert (
            first.delivery.request_digest == "sha256:" + hashlib.sha256(requests[0][0]).hexdigest()
        )
        assert (
            second.delivery.request_digest == "sha256:" + hashlib.sha256(requests[1][0]).hexdigest()
        )
        assert all(auth == f"Bearer {PRIVATE_CREDENTIAL}" for _, auth in requests)
        for record in (first.delivery, second.delivery):
            assert PRIVATE_PROMPT not in repr(record)
            assert PRIVATE_CREDENTIAL not in repr(record)
        with pytest.raises(FrozenInstanceError):
            first.delivery.receipt_ref = "consumer-created"  # type: ignore[misc]
        assert not hasattr(first.delivery, "confirm")
        assert not hasattr(delivery, "confirm")
        assert not hasattr(delivery, "confirm_sync")
    finally:
        sync_client.close()
        asyncio.run(async_client.aclose())


def test_async_result_has_the_same_typed_delivery_record_as_sync():
    delivery = _DeliveryHarness()
    model, requests, sync_client, async_client = _model(
        delivery,
        [_completion("sync")],
        [_completion("async")],
    )

    async def run() -> None:
        try:
            sync = model.invoke_with_delivery(PRIVATE_PROMPT)
            asynchronous = await model.ainvoke_with_delivery(PRIVATE_PROMPT)

            assert sync.result.content == "sync"
            assert asynchronous.result.content == "async"
            assert type(sync.delivery) is type(asynchronous.delivery) is InvocationDeliveryRecord
            assert _metadata_tuple(sync.delivery) == _metadata_tuple(asynchronous.delivery)
            assert sync.delivery.turn_id != asynchronous.delivery.turn_id
            assert sync.delivery.delivery_attempt_id != asynchronous.delivery.delivery_attempt_id
            assert sync.delivery.receipt_ref == "receipt-attempt-1"
            assert asynchronous.delivery.receipt_ref == "receipt-attempt-2"
            assert [item[0] for item in delivery.confirmed] == ["attempt-1", "attempt-2"]
            assert all(
                PRIVATE_PROMPT not in repr(record)
                for record in (sync.delivery, asynchronous.delivery)
            )
            assert all(
                PRIVATE_CREDENTIAL not in repr(record)
                for record in (sync.delivery, asynchronous.delivery)
            )
            assert all(auth == f"Bearer {PRIVATE_CREDENTIAL}" for _, auth in requests)
        finally:
            sync_client.close()
            await async_client.aclose()

    asyncio.run(run())


def test_provider_failure_cancels_current_attempt_and_sanitizes_error_after_prior_receipt():
    delivery = _DeliveryHarness()
    model, requests, sync_client, async_client = _model(
        delivery,
        [
            _completion("confirmed first"),
            httpx.ConnectError(f"{PRIVATE_PROMPT}; Authorization: Bearer {PRIVATE_CREDENTIAL}"),
        ],
    )
    try:
        prior = model.invoke_with_delivery("ordinary prompt")
        with pytest.raises(GovernedInvocationError) as caught:
            model.invoke_with_delivery(PRIVATE_PROMPT)

        failed = caught.value.delivery
        assert prior.delivery.receipt_ref == "receipt-attempt-1"
        assert failed.turn_id == "turn-2"
        assert failed.delivery_attempt_id == "attempt-2"
        assert failed.receipt_ref is None
        assert failed.receipt_state == "CANCELLED"
        assert failed.request_digest is not None
        assert delivery.cancelled == ["attempt-2"]
        assert PRIVATE_PROMPT not in str(caught.value)
        assert PRIVATE_CREDENTIAL not in str(caught.value)
        assert "Authorization" not in str(caught.value)
        assert caught.value.__context__ is None
        assert caught.value.__cause__ is None
        assert PRIVATE_PROMPT not in repr(failed)
        assert PRIVATE_CREDENTIAL not in repr(failed)
        assert "Authorization" not in repr(failed)
        assert [item[0] for item in delivery.confirmed] == ["attempt-1"]
        assert PRIVATE_PROMPT in requests[1][0].decode()
        assert requests[1][1] == f"Bearer {PRIVATE_CREDENTIAL}"
    finally:
        sync_client.close()
        asyncio.run(async_client.aclose())


def test_async_provider_failure_reports_cancellation_without_receipt_or_secrets():
    delivery = _DeliveryHarness()
    model, requests, sync_client, async_client = _model(
        delivery,
        async_script=[
            httpx.ConnectError(f"{PRIVATE_PROMPT}; Authorization: Bearer {PRIVATE_CREDENTIAL}")
        ],
    )

    async def run() -> None:
        try:
            with pytest.raises(GovernedInvocationError) as caught:
                await model.ainvoke_with_delivery(PRIVATE_PROMPT)
            failed = caught.value.delivery
            assert failed.receipt_ref is None
            assert failed.receipt_state == "CANCELLED"
            assert failed.delivery_attempt_id == "attempt-1"
            assert delivery.cancelled == ["attempt-1"]
            assert PRIVATE_PROMPT not in str(caught.value)
            assert PRIVATE_CREDENTIAL not in str(caught.value)
            assert "Authorization" not in str(caught.value)
            assert caught.value.__context__ is None
            assert caught.value.__cause__ is None
            assert PRIVATE_PROMPT not in repr(failed)
            assert PRIVATE_CREDENTIAL not in repr(failed)
            assert "Authorization" not in repr(failed)
            assert PRIVATE_PROMPT in requests[0][0].decode()
            assert requests[0][1] == f"Bearer {PRIVATE_CREDENTIAL}"
            assert delivery.confirmed == []
        finally:
            sync_client.close()
            await async_client.aclose()

    asyncio.run(run())


def test_legacy_sync_and_async_methods_still_return_model_result():
    delivery = _DeliveryHarness()
    model, _, sync_client, async_client = _model(
        delivery, [_completion("sync result")], [_completion("async result")]
    )
    try:
        assert model.invoke("prompt").content == "sync result"
        assert asyncio.run(model.ainvoke("prompt")).content == "async result"
    finally:
        sync_client.close()
        asyncio.run(async_client.aclose())
