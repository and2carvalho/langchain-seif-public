"""LangChain transport adapter for governed SEIF context delivery to Ollama.

The SEIF MCP server selects context and issues a one-use delivery coordinate.
This module puts that exact entry into the provider request and confirms only
after the HTTP transport receives a successful response. Receipts contain a
request-body digest and bounded provider metadata, never prompt or credentials.
"""

from __future__ import annotations

import asyncio
import contextvars
import copy
import hashlib
import json
import logging
import os
import re
import shutil
import uuid
import weakref
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from langchain_core.messages import BaseMessage, SystemMessage
from langchain_openai import ChatOpenAI
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from langchain_seif.config import Settings, get_settings

_log = logging.getLogger(__name__)

_DELIVERY_SETTINGS: weakref.WeakKeyDictionary[Any, Any] = weakref.WeakKeyDictionary()
_AUTHENTICATED_DELIVERIES: weakref.WeakSet[Any] = weakref.WeakSet()
_TEST_ONLY_WRAPPERS: weakref.WeakSet[Any] = weakref.WeakSet()


@dataclass(frozen=True)
class _DeliverySettings:
    """Immutable scalar snapshot; never retains a mutable Pydantic Settings object."""

    SEIF_WORKSPACE: str
    SEIF_BIN: str
    SEIF_ENGINE_URL: str
    LLM_BASE_URL: str


def is_authenticated_seif_delivery(value: Any) -> bool:
    """Check external producer registration, not mutable attributes on a delivery object."""
    return type(value) is SeifContextDelivery and value in _AUTHENTICATED_DELIVERIES


def is_test_only_governed_model(value: Any) -> bool:
    """Check fixture provenance from an external weak identity registry."""
    return type(value) is GovernedContextModel and value in _TEST_ONLY_WRAPPERS


@dataclass(frozen=True)
class DeliveryTicket:
    attempt_id: str
    turn_id: str
    context_entry: dict[str, Any]
    context_entry_digest: str
    authorization_decision_id: str = ""
    authorization_session_reference: str = ""
    authorization_principal_id: str = ""


@dataclass(frozen=True)
class DeliveryReceipt:
    """Receipt reference returned by SEIF after authenticated transport confirmation."""

    reference: str
    state: Literal["CONSUMER_CONFIRMED"]
    lifecycle_id: str | None = None
    session_id: str | None = None
    identity_source: Literal["engine_auth_me"] | None = None
    authenticated_user_id: str | None = None
    authenticated_principal_id: str | None = None
    authorization_decision_id: str | None = None
    session_reference: str | None = None


DeliveryState = Literal[
    "NOT_ATTEMPTED",
    "ATTEMPTED",
    "RECEIPT_UNCONFIRMED",
    "CONSUMER_CONFIRMED",
    "CANCELLED",
    "CANCELLATION_UNCONFIRMED",
]


@dataclass(frozen=True)
class InvocationDeliveryRecord:
    """Read-only transport evidence; confirmation does not attest model comprehension."""

    turn_id: str
    delivery_attempt_id: str
    context_entry_digest: str
    request_digest: str | None
    receipt_ref: str | None
    receipt_state: DeliveryState
    lifecycle_id: str | None = None
    session_id: str | None = None
    identity_source: Literal["engine_auth_me"] | None = None
    authenticated_user_id: str | None = None
    authenticated_principal_id: str | None = None
    authorization_decision_id: str | None = None
    session_reference: str | None = None
    evidence_type: Literal["TEST_ONLY"] | None = None

    def as_message_metadata(self) -> dict[str, Any]:
        """Return a bounded, JSON-safe record for its corresponding assistant message."""
        return {"schema": "seif.invocation-delivery.v1", **asdict(self)}


@dataclass(frozen=True)
class GovernedInvocationResult:
    """Underlying model result paired with its exact invocation delivery record."""

    result: Any
    delivery: InvocationDeliveryRecord


class GovernedInvocationError(RuntimeError):
    """Provider invocation failed; ``delivery`` reports its bounded cleanup outcome."""

    def __init__(self, delivery: InvocationDeliveryRecord) -> None:
        super().__init__("governed provider invocation failed")
        self.delivery = delivery


@dataclass
class _InvocationState:
    ticket: DeliveryTicket
    context_entry_digest: str
    request_digest: str | None = None
    receipt_ref: str | None = None
    receipt_state: DeliveryState = "NOT_ATTEMPTED"
    lifecycle_id: str | None = None
    session_id: str | None = None
    identity_source: Literal["engine_auth_me"] | None = None
    authenticated_user_id: str | None = None
    authenticated_principal_id: str | None = None
    evidence_type: Literal["TEST_ONLY"] | None = None

    def record(self) -> InvocationDeliveryRecord:
        return InvocationDeliveryRecord(
            turn_id=self.ticket.turn_id,
            delivery_attempt_id=self.ticket.attempt_id,
            context_entry_digest=self.context_entry_digest,
            request_digest=self.request_digest,
            receipt_ref=self.receipt_ref,
            receipt_state=self.receipt_state,
            lifecycle_id=self.lifecycle_id,
            session_id=self.session_id,
            session_reference=self.ticket.authorization_session_reference or None,
            identity_source=self.identity_source,
            authenticated_user_id=self.authenticated_user_id,
            authenticated_principal_id=self.authenticated_principal_id,
            authorization_decision_id=self.ticket.authorization_decision_id or None,
            evidence_type=self.evidence_type,
        )


_active_invocation: contextvars.ContextVar[_InvocationState | None] = contextvars.ContextVar(
    "seif_active_invocation", default=None
)


def _confirm_invocation(
    state: _InvocationState,
    delivery: SeifContextDelivery,
    request_body: bytes,
    model: str,
) -> None:
    state.request_digest = "sha256:" + hashlib.sha256(request_body).hexdigest()
    state.receipt_state = "ATTEMPTED"
    try:
        receipt = delivery._confirm_sync(state.ticket, request_body, model)
    except Exception:
        state.receipt_state = "RECEIPT_UNCONFIRMED"
        raise
    state.receipt_ref = receipt.reference
    state.receipt_state = receipt.state
    state.lifecycle_id = receipt.lifecycle_id
    state.session_id = receipt.session_id
    state.identity_source = receipt.identity_source
    state.authenticated_user_id = receipt.authenticated_user_id
    state.authenticated_principal_id = receipt.authenticated_principal_id


async def _aconfirm_invocation(
    state: _InvocationState,
    delivery: SeifContextDelivery,
    request_body: bytes,
    model: str,
) -> None:
    state.request_digest = "sha256:" + hashlib.sha256(request_body).hexdigest()
    state.receipt_state = "ATTEMPTED"
    try:
        receipt = await delivery._confirm(state.ticket, request_body, model)
    except Exception:
        state.receipt_state = "RECEIPT_UNCONFIRMED"
        raise
    state.receipt_ref = receipt.reference
    state.receipt_state = receipt.state
    state.lifecycle_id = receipt.lifecycle_id
    state.session_id = receipt.session_id
    state.identity_source = receipt.identity_source
    state.authenticated_user_id = receipt.authenticated_user_id
    state.authenticated_principal_id = receipt.authenticated_principal_id


class SeifDeliveryError(RuntimeError):
    """The governed context or its transport receipt could not be established."""


def _authenticated_identity(payload: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """Return identity only when all fields are present and marked Engine AuthMe."""
    source = payload.get("identity_source")
    user_id = payload.get("authenticated_user_id")
    principal_id = payload.get("authenticated_principal_id")
    if (
        source == "engine_auth_me"
        and isinstance(user_id, str)
        and user_id.strip()
        and isinstance(principal_id, str)
        and principal_id.strip()
    ):
        return source, user_id, principal_id
    # Missing or malformed server fields stay UNKNOWN. Never infer identity from
    # executor IDs, environment variables, provider metadata, or model output.
    return None, None, None


def _require_sidecar_matches_event(
    sidecar: dict[str, Any], event: dict[str, Any], expected: dict[str, Any]
) -> None:
    """Bind the authenticated identity sidecar to its immutable delivery event."""
    if sidecar.get("schema") != "seif.delivery-identity-binding.v2":
        raise SeifDeliveryError("SEIF delivery identity sidecar schema is invalid")
    fields = {
        "attempt_id": (expected["delivery_attempt_id"], "delivery_attempt_id"),
        "turn_id": (expected["turn_id"], "turn_id"),
        "context_entry_digest": (expected["context_entry_digest"], "context_entry_digest"),
        "authorization_decision_id": (
            expected["authorization_decision_id"],
            "authorization_decision_id",
        ),
        "authorization_session_reference": (
            event.get("authorization_session_reference"),
            "authorization_session_reference",
        ),
        "authorization_principal_id": (
            event.get("authorization_principal_id"),
            "authorization_principal_id",
        ),
        "request_digest": (expected["request_digest"], "request_digest"),
        "consumer_receipt_id": (expected["consumer_receipt_id"], "consumer_receipt_id"),
        "lifecycle_id": (event.get("lifecycle_id"), "lifecycle_id"),
        "workspace_id": (event.get("workspace_id"), "workspace_id"),
        "consumer_id": (event.get("consumer_id"), "consumer_id"),
        "client": (event.get("client"), "client"),
        "adapter": (event.get("adapter"), "adapter"),
        "provider": (expected["provider"], "provider"),
        "provider_endpoint": (expected["provider_endpoint"], "provider_endpoint"),
        "model": (expected["model"], "model"),
        "model_version": (expected["model_version"], "model_version"),
        "received_at": (event.get("consumer_received_at"), "received_at"),
    }
    for sidecar_name, (expected_value, event_name) in fields.items():
        actual = sidecar.get(sidecar_name)
        if (
            not isinstance(expected_value, str)
            or not expected_value.strip()
            or actual != expected_value
        ):
            raise SeifDeliveryError(
                f"SEIF delivery identity sidecar {sidecar_name} does not match {event_name}"
            )


def _optional_correlation(value: Any) -> str | None:
    """Return a bounded non-empty correlation ID, otherwise leave it UNKNOWN."""
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > 256:
        return None
    return value


class SeifContextDelivery:
    __slots__ = ("__weakref__", "_observation_callback")

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        observation_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if observation_callback is not None and not callable(observation_callback):
            raise TypeError("observation_callback must be callable")
        source = settings or get_settings()
        snapshot = _DeliverySettings(
            SEIF_WORKSPACE=str(source.SEIF_WORKSPACE),
            SEIF_BIN=str(source.SEIF_BIN),
            SEIF_ENGINE_URL=str(source.SEIF_ENGINE_URL),
            LLM_BASE_URL=str(source.LLM_BASE_URL),
        )
        _DELIVERY_SETTINGS[self] = snapshot
        object.__setattr__(self, "_observation_callback", observation_callback)

    @property
    def settings(self) -> _DeliverySettings:
        return _DELIVERY_SETTINGS[self]

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("SeifContextDelivery instances are immutable")

    def _server(self) -> StdioServerParameters:
        root = Path(self.settings.SEIF_WORKSPACE).expanduser().resolve()
        binary = shutil.which(self.settings.SEIF_BIN) or self.settings.SEIF_BIN
        inherited = os.environ
        names = (
            "PATH",
            "HOME",
            "TMPDIR",
            "XDG_RUNTIME_DIR",
            "SEIF_HOME",
            "SEIF_DAEMON_SOCK",
            "SEIF_START_SESSION_ID",
            "SEIF_EXECUTOR_ID",
            "SEIF_AGENT",
        )
        env = {name: inherited[name] for name in names if inherited.get(name)}
        # Pass the configured Engine endpoint explicitly. The adapter intentionally
        # filters identity and credential environment variables, so relying on
        # SEIF_ENGINE_URL inheritance would silently fall back to the public Engine.
        return StdioServerParameters(
            command=binary,
            args=["mcp", "serve", "--engine-url", self.settings.SEIF_ENGINE_URL],
            cwd=root,
            env=env,
        )

    async def _call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            async with (
                stdio_client(self._server()) as (read, write),
                ClientSession(read, write, client_info=None) as session,
            ):
                await session.initialize()
                result = await session.call_tool(name, arguments)
        except Exception as exc:
            raise SeifDeliveryError(f"SEIF MCP {name} failed") from exc
        if getattr(result, "isError", False):
            raise SeifDeliveryError(f"SEIF MCP {name} refused the request")
        structured = getattr(result, "structuredContent", None)
        if isinstance(structured, dict):
            payload = structured
        else:
            payload = None
            for item in getattr(result, "content", []):
                text = getattr(item, "text", None)
                if isinstance(text, str):
                    try:
                        candidate = json.loads(text)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(candidate, dict):
                        payload = candidate
                        break
        if not isinstance(payload, dict) or payload.get("ok") is False:
            raise SeifDeliveryError(f"SEIF MCP {name} returned no accepted result")
        nested = payload.get("result")
        if isinstance(nested, dict):
            payload = {**nested, "ok": payload.get("ok", True)}
        return payload

    async def situate(self) -> DeliveryTicket:
        turn_id = "turn-" + uuid.uuid4().hex
        result = await self._call("situate", {"turn_id": turn_id})
        delivery = result.get("delivery")
        entry = result.get("context_entry")
        identity = delivery.get("context_entry") if isinstance(delivery, dict) else None
        entry_digest = identity.get("value") if isinstance(identity, dict) else None
        if (
            result.get("delivery_state") != "NOT_ATTEMPTED"
            or not isinstance(delivery, dict)
            or not isinstance(entry, dict)
            or not isinstance(identity, dict)
            or not isinstance(delivery.get("delivery_attempt_id"), str)
            or not isinstance(delivery.get("turn_id"), str)
            or identity.get("kind") != "sha256"
            or identity.get("basis") != "canonical-json:spatial-context-entry"
            or not isinstance(entry_digest, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", entry_digest) is None
        ):
            raise SeifDeliveryError("SEIF did not issue an authenticated delivery coordinate")
        authority = result.get("authority_observation")
        if (
            not isinstance(authority, dict)
            or authority.get("decision") != "ALLOW"
            or authority.get("exact_composition_authorization") != "ALLOW"
            or not isinstance(authority.get("decision_id"), str)
            or re.fullmatch(r"ctxdec_[0-9a-f]{32}", authority["decision_id"]) is None
            or delivery.get("authorization_decision_id") != authority.get("decision_id")
            or not isinstance(authority.get("session_reference"), str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", authority["session_reference"]) is None
            or not isinstance(authority.get("principal_id"), str)
            or not authority["principal_id"].strip()
        ):
            raise SeifDeliveryError("SEIF did not issue a native exact composition authorization")
        if delivery["turn_id"] != turn_id:
            raise SeifDeliveryError("SEIF returned a delivery ticket for a different model turn")
        observation_callback = getattr(self, "_observation_callback", None)
        if observation_callback is not None:
            # Give observers an isolated snapshot so observation cannot mutate the
            # data used to build the delivery ticket or weaken this object's immutability.
            observation_callback(copy.deepcopy(result))
        return DeliveryTicket(
            delivery["delivery_attempt_id"],
            delivery["turn_id"],
            entry,
            entry_digest,
            authority["decision_id"],
            authority["session_reference"],
            authority["principal_id"],
        )

    async def _confirm(
        self, ticket: DeliveryTicket, request_body: bytes, model: str
    ) -> DeliveryReceipt:
        if not request_body:
            raise SeifDeliveryError("provider request body is empty")
        request_digest = "sha256:" + hashlib.sha256(request_body).hexdigest()
        result = await self._call(
            "consumer_delivery_confirm",
            {
                "delivery_attempt_id": ticket.attempt_id,
                "turn_id": ticket.turn_id,
                "provider_endpoint": self._logical_endpoint(),
                "request_digest": request_digest,
                "provider": "ollama",
                "model": model,
                "model_version": "not-reported-by-endpoint",
            },
        )
        if result.get("delivery_attempt_id") != ticket.attempt_id:
            raise SeifDeliveryError("SEIF confirmation does not match the active delivery attempt")
        if result.get("authorization_decision_id") != ticket.authorization_decision_id:
            raise SeifDeliveryError(
                "SEIF confirmation does not match the native context authorization decision"
            )
        if result.get("request_digest") != request_digest:
            raise SeifDeliveryError("SEIF confirmation does not match the active provider request")
        identity = result.get("context_entry")
        event = result.get("delivery_event")
        if (
            not isinstance(identity, dict)
            or identity.get("kind") != "sha256"
            or identity.get("value") != ticket.context_entry_digest
            or not isinstance(event, dict)
            or event.get("schema") != "seif.delivery-recorded.v2"
            or event.get("type") != "delivery.recorded"
            or event.get("context_entry_digest") != ticket.context_entry_digest
            or event.get("authorization_decision_id") != ticket.authorization_decision_id
            or event.get("authorization_session_reference")
            != ticket.authorization_session_reference
            or event.get("authorization_principal_id") != ticket.authorization_principal_id
        ):
            raise SeifDeliveryError("SEIF confirmation does not match the active context entry")
        if (
            event.get("delivery_attempt_id") != ticket.attempt_id
            or event.get("turn_id") != ticket.turn_id
            or event.get("request_digest") != request_digest
            or event.get("provider") != "ollama"
            or event.get("provider_endpoint") != self._logical_endpoint()
            or event.get("model") != model
            or event.get("model_version") != "not-reported-by-endpoint"
        ):
            raise SeifDeliveryError(
                "SEIF delivery event does not match the active attempt, turn, request, or provider"
            )
        if result.get("delivery_state") != "CONSUMER_CONFIRMED":
            raise SeifDeliveryError("SEIF did not confirm consumer transport receipt")
        receipt_ref = result.get("consumer_receipt_id")
        if not isinstance(receipt_ref, str) or not receipt_ref.strip():
            raise SeifDeliveryError("SEIF confirmed delivery without a receipt reference")
        if event.get("consumer_receipt_id") != receipt_ref:
            raise SeifDeliveryError(
                "SEIF delivery event receipt does not match the confirmation result"
            )
        lifecycle_id = _optional_correlation(event.get("lifecycle_id"))
        sidecar = result.get("delivery_identity")
        if not isinstance(sidecar, dict):
            raise SeifDeliveryError(
                "SEIF delivery identity sidecar is required for G06 confirmation"
            )
        _require_sidecar_matches_event(
            sidecar,
            event,
            {
                "delivery_attempt_id": ticket.attempt_id,
                "turn_id": ticket.turn_id,
                "context_entry_digest": ticket.context_entry_digest,
                "authorization_decision_id": ticket.authorization_decision_id,
                "request_digest": request_digest,
                "consumer_receipt_id": receipt_ref,
                "provider": "ollama",
                "provider_endpoint": self._logical_endpoint(),
                "model": model,
                "model_version": "not-reported-by-endpoint",
            },
        )
        session_id = _optional_correlation(sidecar.get("session_id"))
        auth_identity = _authenticated_identity(sidecar)
        if session_id is None or auth_identity[0] is None:
            raise SeifDeliveryError(
                "SEIF delivery identity sidecar lacks a complete Engine AuthMe identity"
            )
        if auth_identity[2] != ticket.authorization_principal_id:
            raise SeifDeliveryError(
                "SEIF delivery identity does not match the composition authorization principal"
            )
        receipt = DeliveryReceipt(
            reference=receipt_ref,
            state="CONSUMER_CONFIRMED",
            lifecycle_id=lifecycle_id,
            session_id=session_id,
            session_reference=ticket.authorization_session_reference,
            identity_source=auth_identity[0],
            authenticated_user_id=auth_identity[1],
            authenticated_principal_id=auth_identity[2],
            authorization_decision_id=ticket.authorization_decision_id,
        )
        if type(self) is SeifContextDelivery:
            _AUTHENTICATED_DELIVERIES.add(self)
        return receipt

    async def cancel(self, ticket: DeliveryTicket) -> None:
        result = await self._call(
            "consumer_delivery_cancel", {"delivery_attempt_id": ticket.attempt_id}
        )
        if result.get("delivery_state") != "CANCELLED":
            raise SeifDeliveryError("SEIF did not cancel the unconfirmed delivery ticket")

    def _logical_endpoint(self) -> str:
        parsed = urlparse(self.settings.LLM_BASE_URL)
        host = parsed.hostname
        if not host:
            raise SeifDeliveryError("provider endpoint has no host")
        if ":" in host:
            host = f"[{host}]"
        return f"{host}:{parsed.port}" if parsed.port is not None else host

    def situate_sync(self) -> DeliveryTicket:
        return asyncio.run(self.situate())

    def _confirm_sync(
        self, ticket: DeliveryTicket, request_body: bytes, model: str
    ) -> DeliveryReceipt:
        return asyncio.run(self._confirm(ticket, request_body, model))

    def cancel_sync(self, ticket: DeliveryTicket) -> None:
        asyncio.run(self.cancel(ticket))


class _ReceiptTransport(httpx.BaseTransport):
    def __init__(
        self,
        delivery: SeifContextDelivery,
        model: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._inner = transport or httpx.HTTPTransport()
        self._delivery = delivery
        self._model = model

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        invocation = _active_invocation.get()
        if invocation is not None:
            invocation.request_digest = "sha256:" + hashlib.sha256(body).hexdigest()
            invocation.receipt_state = "ATTEMPTED"
        forwarded = httpx.Request(
            request.method,
            request.url,
            headers=request.headers,
            content=body,
            extensions=request.extensions,
        )
        response = self._inner.handle_request(forwarded)
        if invocation is not None and 200 <= response.status_code < 300:
            _confirm_invocation(invocation, self._delivery, body, self._model)
        return response

    def close(self) -> None:
        self._inner.close()


class _AsyncReceiptTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        delivery: SeifContextDelivery,
        model: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._inner = transport or httpx.AsyncHTTPTransport()
        self._delivery = delivery
        self._model = model

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        invocation = _active_invocation.get()
        if invocation is not None:
            invocation.request_digest = "sha256:" + hashlib.sha256(body).hexdigest()
            invocation.receipt_state = "ATTEMPTED"
        forwarded = httpx.Request(
            request.method,
            request.url,
            headers=request.headers,
            content=body,
            extensions=request.extensions,
        )
        response = await self._inner.handle_async_request(forwarded)
        if invocation is not None and 200 <= response.status_code < 300:
            await _aconfirm_invocation(invocation, self._delivery, body, self._model)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


class GovernedContextModel:
    """Runnable wrapper that injects SEIF-selected context for every model call."""

    __slots__ = ("__weakref__", "_delivery", "_include_delivery_in_message", "_model")

    def __init__(
        self,
        model: Any,
        delivery: SeifContextDelivery,
        *,
        include_delivery_in_message: bool = False,
        _test_only: bool = False,
    ) -> None:
        if not _test_only and type(delivery) is not SeifContextDelivery:
            raise TypeError("GovernedContextModel requires the concrete SeifContextDelivery")
        object.__setattr__(self, "_model", model)
        object.__setattr__(self, "_delivery", delivery)
        object.__setattr__(self, "_include_delivery_in_message", include_delivery_in_message)
        if _test_only:
            _TEST_ONLY_WRAPPERS.add(self)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("GovernedContextModel instances are immutable")

    @classmethod
    def for_test_only(
        cls, model: Any, delivery: Any, *, include_delivery_in_message: bool = False
    ) -> GovernedContextModel:
        """Construct a synthetic fixture wrapper that G07 always rejects."""
        return cls(
            model,
            delivery,
            include_delivery_in_message=include_delivery_in_message,
            _test_only=True,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._model, name)

    @property
    def attaches_delivery_record(self) -> bool:
        """Whether each returned assistant message carries this wrapper's G06 receipt."""
        return self._include_delivery_in_message

    @property
    def test_only(self) -> bool:
        """Whether this wrapper uses synthetic delivery data and cannot authorize G07."""
        return is_test_only_governed_model(self)

    def bind_tools(self, tools: list[Any], **kwargs: Any) -> GovernedContextModel:
        model = self._model.bind_tools(tools, **kwargs)
        factory = self.for_test_only if is_test_only_governed_model(self) else GovernedContextModel
        return factory(model, self._delivery, include_delivery_in_message=self._include_delivery_in_message)

    def bind(self, **kwargs: Any) -> GovernedContextModel:
        model = self._model.bind(**kwargs)
        factory = self.for_test_only if is_test_only_governed_model(self) else GovernedContextModel
        return factory(model, self._delivery, include_delivery_in_message=self._include_delivery_in_message)

    def for_agent(self) -> GovernedContextModel:
        """Opt in to attaching bounded delivery evidence to each returned message."""
        factory = self.for_test_only if is_test_only_governed_model(self) else GovernedContextModel
        return factory(self._model, self._delivery, include_delivery_in_message=True)

    @staticmethod
    def _with_context(value: Any, entry: dict[str, Any]) -> Any:
        message = SystemMessage(
            content="SEIF governed context entry (transport receipt does not attest comprehension):\n"
            + json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        )
        if isinstance(value, str):
            return [message, value]
        if isinstance(value, list):
            return [message, *value]
        if isinstance(value, dict) and isinstance(value.get("messages"), list):
            return {**value, "messages": [message, *value["messages"]]}
        raise SeifDeliveryError("unsupported LangChain model input shape")

    def _cancel_sync(self, invocation: _InvocationState) -> None:
        if invocation.receipt_state == "CONSUMER_CONFIRMED":
            return
        try:
            self._delivery.cancel_sync(invocation.ticket)
        except Exception:  # noqa: BLE001 - preserve cancellation outcome for any transport failure.
            invocation.receipt_ref = None
            invocation.receipt_state = "CANCELLATION_UNCONFIRMED"
            _log.debug("SEIF pending delivery cancellation was not confirmed")
        else:
            invocation.receipt_ref = None
            invocation.receipt_state = "CANCELLED"

    async def _cancel_async(self, invocation: _InvocationState) -> None:
        if invocation.receipt_state == "CONSUMER_CONFIRMED":
            return
        try:
            await self._delivery.cancel(invocation.ticket)
        except Exception:  # noqa: BLE001 - preserve cancellation outcome for any transport failure.
            invocation.receipt_ref = None
            invocation.receipt_state = "CANCELLATION_UNCONFIRMED"
            _log.debug("SEIF pending delivery cancellation was not confirmed")
        else:
            invocation.receipt_ref = None
            invocation.receipt_state = "CANCELLED"

    def invoke_with_delivery(
        self, input: Any, config: Any = None, **kwargs: Any
    ) -> GovernedInvocationResult:
        ticket = self._delivery.situate_sync()
        invocation = _InvocationState(
            ticket,
            ticket.context_entry_digest,
            evidence_type="TEST_ONLY" if is_test_only_governed_model(self) else None,
        )
        token = _active_invocation.set(invocation)
        error_record: InvocationDeliveryRecord | None = None
        try:
            result = self._model.invoke(
                self._with_context(input, ticket.context_entry), config=config, **kwargs
            )
        except Exception:  # noqa: BLE001 - sanitize provider errors that may include request data.
            self._cancel_sync(invocation)
            error_record = invocation.record()
        finally:
            _active_invocation.reset(token)
        if error_record is not None:
            raise GovernedInvocationError(error_record)
        return GovernedInvocationResult(result=result, delivery=invocation.record())

    async def ainvoke_with_delivery(
        self, input: Any, config: Any = None, **kwargs: Any
    ) -> GovernedInvocationResult:
        ticket = await self._delivery.situate()
        invocation = _InvocationState(
            ticket,
            ticket.context_entry_digest,
            evidence_type="TEST_ONLY" if is_test_only_governed_model(self) else None,
        )
        token = _active_invocation.set(invocation)
        error_record: InvocationDeliveryRecord | None = None
        try:
            result = await self._model.ainvoke(
                self._with_context(input, ticket.context_entry), config=config, **kwargs
            )
        except asyncio.CancelledError:
            await asyncio.shield(self._cancel_async(invocation))
            raise
        except Exception:  # noqa: BLE001 - sanitize provider errors that may include request data.
            await self._cancel_async(invocation)
            error_record = invocation.record()
        finally:
            _active_invocation.reset(token)
        if error_record is not None:
            raise GovernedInvocationError(error_record)
        return GovernedInvocationResult(result=result, delivery=invocation.record())

    @staticmethod
    def _attach_delivery(result: Any, delivery: InvocationDeliveryRecord) -> BaseMessage:
        """Carry receipt provenance on the exact AIMessage LangGraph appends to state."""
        if not isinstance(result, BaseMessage):
            raise SeifDeliveryError("governed agent model returned no assistant message")
        if delivery.receipt_state != "CONSUMER_CONFIRMED" or not delivery.receipt_ref:
            raise SeifDeliveryError(
                "governed agent model returned without a confirmed delivery receipt"
            )
        metadata = dict(result.response_metadata or {})
        if "seif_delivery" in metadata:
            raise SeifDeliveryError("model response metadata uses the reserved seif_delivery key")
        metadata["seif_delivery"] = delivery.as_message_metadata()
        return result.model_copy(update={"response_metadata": metadata})

    def invoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        """Preserve AIMessage/tool semantics and annotate that message for graph persistence."""
        invocation = self.invoke_with_delivery(input, config=config, **kwargs)
        if self._include_delivery_in_message:
            return self._attach_delivery(invocation.result, invocation.delivery)
        return invocation.result

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        """Async counterpart of invoke; metadata stays on the exact assistant message."""
        invocation = await self.ainvoke_with_delivery(input, config=config, **kwargs)
        if self._include_delivery_in_message:
            return self._attach_delivery(invocation.result, invocation.delivery)
        return invocation.result


def governed_ollama_model(
    settings: Settings | None = None,
    *,
    observation_callback: Callable[[dict[str, Any]], None] | None = None,
) -> GovernedContextModel:
    settings = settings or get_settings()
    if not settings.LLM_BASE_URL or not settings.LLM_MODEL:
        raise SeifDeliveryError("Ollama-compatible base URL and model must be configured")
    delivery = SeifContextDelivery(settings, observation_callback=observation_callback)
    transport = _ReceiptTransport(delivery, settings.LLM_MODEL)
    async_transport = _AsyncReceiptTransport(delivery, settings.LLM_MODEL)
    model = ChatOpenAI(
        model=settings.LLM_MODEL,
        base_url=settings.LLM_BASE_URL,
        api_key=settings.LLM_API_KEY or "local-ollama",
        http_client=httpx.Client(transport=transport),
        http_async_client=httpx.AsyncClient(transport=async_transport),
        max_retries=0,
    )
    return GovernedContextModel(model, delivery)


def is_local_ollama_endpoint(base_url: str) -> bool:
    parsed = urlparse(base_url)
    host = (parsed.hostname or "").lower()
    return (
        parsed.scheme == "http"
        and host in {"localhost", "127.0.0.1", "::1"}
        and parsed.port == 11434
    )
