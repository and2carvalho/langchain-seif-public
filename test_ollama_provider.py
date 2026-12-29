"""Deterministic tests for the SEIF context/receipt boundary; no Ollama process."""

from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace

import httpx
from langchain_core.messages import HumanMessage, SystemMessage

from langchain_seif.seif_context_delivery import (
    DeliveryTicket,
    GovernedContextModel,
    SeifContextDelivery,
    SeifDeliveryError,
    _active_ticket,
    _ReceiptTransport,
    is_local_ollama_endpoint,
)


def test_endpoint_detection_is_local_and_narrow():
    assert is_local_ollama_endpoint("http://127.0.0.1:11434/v1")
    assert is_local_ollama_endpoint("http://localhost:11434/v1")
    assert not is_local_ollama_endpoint("http://ollama:11434/v1")
    assert not is_local_ollama_endpoint("http://ollama:8080/v1")
    assert not is_local_ollama_endpoint("https://ollama:11434/v1")
    assert not is_local_ollama_endpoint("https://127.0.0.1:11434/v1")
    assert not is_local_ollama_endpoint("http://127.0.0.1/v1")
    assert not is_local_ollama_endpoint("https://api.example/v1")
    assert not is_local_ollama_endpoint("http://localhost:8000/v1")


def test_situate_requires_a_seif_issued_attempt_ticket():
    issued_turn_ids: list[str] = []

    class FixtureDelivery(SeifContextDelivery):
        async def _call(self, name, arguments):
            assert name == "situate"
            assert arguments["turn_id"].startswith("turn-")
            issued_turn_ids.append(arguments["turn_id"])
            return {
                "ok": True,
                "delivery_state": "NOT_ATTEMPTED",
                "delivery": {
                    "delivery_attempt_id": "delivery-0123456789abcdef0123456789abcdef",
                    "turn_id": arguments["turn_id"],
                },
                "context_entry": {"fixture": "authorized"},
            }

    ticket = asyncio.run(FixtureDelivery().situate())
    assert ticket.attempt_id.startswith("delivery-")
    assert ticket.turn_id.startswith("turn-")
    assert ticket.turn_id == issued_turn_ids[0]
    assert ticket.context_entry == {"fixture": "authorized"}


def test_situate_rejects_a_ticket_for_a_different_turn():
    class MismatchedDelivery(SeifContextDelivery):
        async def _call(self, name, arguments):
            assert name == "situate"
            return {
                "delivery_state": "NOT_ATTEMPTED",
                "delivery": {
                    "delivery_attempt_id": "delivery-0123456789abcdef0123456789abcdef",
                    "turn_id": "turn-other",
                },
                "context_entry": {"fixture": "authorized"},
            }

    try:
        asyncio.run(MismatchedDelivery().situate())
    except SeifDeliveryError as exc:
        assert "different model turn" in str(exc)
    else:
        raise AssertionError("mismatched SEIF turn ID was accepted")


def test_provider_endpoint_receipt_drops_scheme_path_and_credentials():
    delivery = SeifContextDelivery()
    delivery.settings = SimpleNamespace(LLM_BASE_URL="http://user:secret@localhost:11434/v1")
    assert delivery._logical_endpoint() == "localhost:11434"


def test_consumer_receipt_and_cancel_use_the_mcp_ticket_contract():
    calls: list[tuple[str, dict[str, str]]] = []

    class FixtureDelivery(SeifContextDelivery):
        async def _call(self, name, arguments):
            calls.append((name, arguments))
            if name == "consumer_delivery_confirm":
                return {"delivery_state": "CONSUMER_CONFIRMED"}
            return {"delivery_state": "CANCELLED"}

    delivery = FixtureDelivery()
    delivery.settings = SimpleNamespace(LLM_BASE_URL="http://user:secret@localhost:11434/v1")
    ticket = DeliveryTicket("delivery-ticket", "turn-ticket", {"fixture": "entry"})
    request_body = b'{"model":"fixture","messages":[]}'
    asyncio.run(delivery.confirm(ticket, request_body, "fixture-model"))
    asyncio.run(delivery.cancel(ticket))
    assert calls[0][0] == "consumer_delivery_confirm"
    assert calls[0][1]["delivery_attempt_id"] == ticket.attempt_id
    assert calls[0][1]["turn_id"] == ticket.turn_id
    assert calls[0][1]["provider_endpoint"] == "localhost:11434"
    assert calls[0][1]["request_digest"] == "sha256:" + hashlib.sha256(request_body).hexdigest()
    assert calls[1] == ("consumer_delivery_cancel", {"delivery_attempt_id": ticket.attempt_id})


def test_model_input_contains_governed_entry_without_claiming_comprehension():
    entry = {"context": {"digest": "sha256:fixture"}}
    messages = GovernedContextModel._with_context([HumanMessage(content="question")], entry)
    assert isinstance(messages[0], SystemMessage)
    assert "sha256:fixture" in messages[0].content
    assert "does not attest comprehension" in messages[0].content
    assert messages[1].content == "question"


def test_failed_model_invocation_cancels_pending_delivery_ticket():
    ticket = DeliveryTicket("delivery-fixture", "turn-fixture", {"fixture": "entry"})

    class Delivery:
        def __init__(self):
            self.cancelled: list[str] = []

        def situate_sync(self):
            return ticket

        def cancel_sync(self, issued):
            self.cancelled.append(issued.attempt_id)

    class UnavailableModel:
        def invoke(self, *args, **kwargs):
            raise httpx.ConnectError("fixture endpoint unavailable")

    delivery = Delivery()
    governed = GovernedContextModel(UnavailableModel(), delivery)
    try:
        governed.invoke("fixture input")
    except httpx.ConnectError:
        pass
    else:
        raise AssertionError("unavailable provider unexpectedly returned a result")
    assert delivery.cancelled == [ticket.attempt_id]


def test_async_model_cancellation_cancels_pending_delivery_ticket():
    ticket = DeliveryTicket("delivery-fixture", "turn-fixture", {"fixture": "entry"})

    class Delivery:
        def __init__(self):
            self.cancelled: list[str] = []

        async def situate(self):
            return ticket

        async def cancel(self, issued):
            self.cancelled.append(issued.attempt_id)

    class WaitingModel:
        def __init__(self):
            self.started = asyncio.Event()

        async def ainvoke(self, *args, **kwargs):
            self.started.set()
            await asyncio.Event().wait()

    async def exercise_cancellation():
        delivery = Delivery()
        model = WaitingModel()
        governed = GovernedContextModel(model, delivery)
        task = asyncio.create_task(governed.ainvoke("fixture input"))
        await model.started.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("cancelled model invocation unexpectedly returned")
        assert delivery.cancelled == [ticket.attempt_id]

    asyncio.run(exercise_cancellation())


def test_successful_provider_transport_confirms_exact_body_digest():
    calls: list[tuple[str, str]] = []

    class Delivery:
        def confirm_sync(self, ticket, body, model):
            calls.append((hashlib.sha256(body).hexdigest(), model))

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True})

    transport = _ReceiptTransport(Delivery(), "fixture-model", httpx.MockTransport(reply))
    client = httpx.Client(transport=transport)
    ticket = DeliveryTicket("delivery-fixture", "turn-fixture", {})
    token = _active_ticket.set(ticket)
    body = b'{"model":"fixture-model","messages":[{"content":"authorized context"}]}'
    try:
        response = client.post("http://ollama/v1/chat/completions", content=body)
        assert response.status_code == 200
    finally:
        _active_ticket.reset(token)
        client.close()
    assert calls == [(hashlib.sha256(body).hexdigest(), "fixture-model")]


def test_unavailable_provider_does_not_emit_consumer_receipt():
    calls: list[bytes] = []

    class Delivery:
        def confirm_sync(self, ticket, body, model):
            calls.append(body)

    def fail(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    client = httpx.Client(
        transport=_ReceiptTransport(Delivery(), "fixture", httpx.MockTransport(fail))
    )
    token = _active_ticket.set(DeliveryTicket("delivery-fixture", "turn-fixture", {}))
    try:
        response = client.post("http://ollama/v1/chat/completions", content=b"{}")
    finally:
        _active_ticket.reset(token)
        client.close()
    assert response.status_code == 503
    assert calls == []
