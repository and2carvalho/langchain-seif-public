"""Receipt metadata survives the documented release.grafo LangGraph path."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from helpers_release import RUNTIME_FIXO, montar_projeto_exemplo
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command
from test_seif_context_delivery import (
    AUTH_SESSION_REFERENCE,
    MODEL,
    _completion,
    _DeliveryHarness,
    _model,
)

from langchain_seif.database import criar_sessao_local, fechar_engines_projeto
from langchain_seif.projects import set_active_project
from langchain_seif.release import RuntimeRelease
from langchain_seif.release_build import construir_release
from langchain_seif.runtime import carregar
from langchain_seif.seif_context_delivery import (
    GovernedContextModel,
    InvocationDeliveryRecord,
    SeifDeliveryError,
)
from langchain_seif.tools.python_provider import PythonToolProvider


def _tool_call(name: str, call_id: str, argument: str) -> dict[str, Any]:
    return {
        "id": f"completion-{call_id}",
        "object": "chat.completion",
        "created": 1,
        "model": MODEL,
        "choices": [{
            "index": 0,
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": '{"input":"fixture"}'},
                }],
            },
            "finish_reason": "tool_calls",
        }],
        "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
    }


def _agent(tmp_path: Path, sync_script: list[dict[str, Any]], async_script: list[dict[str, Any]] | None = None):
    root = (tmp_path / "release-project").resolve()
    team_id = montar_projeto_exemplo(root)
    with criar_sessao_local()() as session:
        package, manifest = construir_release(
            session, root, team_id, runtime=RuntimeRelease(**RUNTIME_FIXO)
        )
    set_active_project(None)
    release = carregar(package, digest_esperado=manifest.digest)
    delivery = _DeliveryHarness()
    model, _, sync_client, async_client = _model(delivery, sync_script, async_script)
    calls: list[str] = []
    agent = release.grafo(
        model_factory=lambda _agent: model,
        provedores={"python": PythonToolProvider({
            "consultar_pedido": lambda input, flags="": (calls.append(input) or "pedido-42"),
            "registrar_nota": lambda input, flags="": (calls.append(input) or "nota-registrada"),
            "saude": lambda input="", flags="": "ok",
        })},
    )
    return root, release, agent, delivery, calls, sync_client, async_client


def _receipt(message: AIMessage) -> dict[str, Any]:
    value = message.response_metadata.get("seif_delivery")
    assert isinstance(value, dict)
    assert value["schema"] == "seif.invocation-delivery.v1"
    assert value["evidence_type"] == "TEST_ONLY"
    return value


def test_release_graph_keeps_each_receipt_on_its_assistant_message_across_tool_pause_and_resume(tmp_path):
    root, release, agent, delivery, calls, sync_client, async_client = _agent(
        tmp_path,
        [
            _tool_call("registrar_nota", "write-call-1", "fixture"),
            _completion("nota registrada"),
            _completion("continuação concluída"),
        ],
    )
    try:
        thread = "agent-delivery-sync"
        config = {**release.config_de_execucao(thread_id=thread), "configurable": {"thread_id": thread}}
        paused = agent.invoke(
            {"messages": [HumanMessage("registre a nota")], "inputs": {"workspace": str(tmp_path)}},
            config,
        )
        assert paused["__interrupt__"]
        assert delivery.sequence == 1
        assert calls == []

        resumed = agent.invoke(Command(resume={"decisions": [{"type": "approve"}]}), config)
        assistant_messages = [m for m in resumed["messages"] if isinstance(m, AIMessage)]
        first, second = map(_receipt, assistant_messages)
        assert assistant_messages[0].tool_calls[0]["id"] == "write-call-1"
        assert assistant_messages[-1].content == "nota registrada"
        assert calls == ["fixture"]
        assert first["delivery_attempt_id"] != second["delivery_attempt_id"]
        assert first["turn_id"] != second["turn_id"]
        assert first["receipt_ref"] != second["receipt_ref"]
        assert first["identity_source"] == "engine_auth_me"
        assert first["authenticated_user_id"] == "user-attempt-1"
        assert first["authenticated_principal_id"] == "principal-attempt-1"
        assert second["authenticated_principal_id"] == "principal-attempt-2"
        assert first["lifecycle_id"] == "lifecycle-attempt-1"
        assert first["session_id"] == "session-attempt-1"
        assert second["session_id"] == "session-attempt-2"
        assert first["session_reference"] == second["session_reference"] == AUTH_SESSION_REFERENCE
        assert len(delivery.confirmed) == 2
        tool_result = next(m for m in resumed["messages"] if getattr(m, "tool_call_id", None))
        assert tool_result.tool_call_id == "write-call-1"
        assert json.loads(tool_result.content) == {
            "call_id": "write-call-1",
            "estado": "ok",
            "resultado": "nota-registrada",
            "retriavel": False,
        }

        continued = agent.invoke(
            {"messages": [HumanMessage("continue")], "inputs": {"workspace": str(tmp_path)}}, config
        )
        all_assistant = [m for m in continued["messages"] if isinstance(m, AIMessage)]
        records = list(map(_receipt, all_assistant))
        assert [item["receipt_ref"] for item in records[:2]] == [first["receipt_ref"], second["receipt_ref"]]
        assert records[2]["receipt_ref"] == "receipt-attempt-3"
        assert [item["session_id"] for item in records] == [
            "session-attempt-1", "session-attempt-2", "session-attempt-3"
        ]
        assert [item["authenticated_principal_id"] for item in records] == [
            "principal-attempt-1", "principal-attempt-2", "principal-attempt-3"
        ]
        assert len({item["delivery_attempt_id"] for item in records}) == 3
        assert all(item["receipt_state"] == "CONSUMER_CONFIRMED" for item in records)
        assert all(item["request_digest"] for item in records)
        assert "fixture" not in str(records)
    finally:
        sync_client.close()
        asyncio.run(async_client.aclose())
        release.fechar()
        fechar_engines_projeto(str(root))
        shutil.rmtree(root, ignore_errors=True)


def test_release_graph_async_path_attaches_its_receipt_to_the_returned_ai_message(tmp_path):
    root, release, agent, delivery, _calls, sync_client, async_client = _agent(
        tmp_path, [], [_completion("async answer")]
    )

    async def run() -> None:
        try:
            thread = "agent-delivery-async"
            config = {**release.config_de_execucao(thread_id=thread), "configurable": {"thread_id": thread}}
            result = await agent.ainvoke(
                {"messages": [HumanMessage("answer asynchronously")], "inputs": {"workspace": str(tmp_path)}},
                config,
            )
            assistant = next(m for m in result["messages"] if isinstance(m, AIMessage))
            receipt = _receipt(assistant)
            assert assistant.content == "async answer"
            assert receipt["delivery_attempt_id"] == "attempt-1"
            assert receipt["receipt_ref"] == "receipt-attempt-1"
            assert receipt["receipt_state"] == "CONSUMER_CONFIRMED"
            assert receipt["identity_source"] == "engine_auth_me"
            assert receipt["authenticated_principal_id"] == "principal-attempt-1"
            assert receipt["lifecycle_id"] == "lifecycle-attempt-1"
            assert receipt["session_id"] == "session-attempt-1"
            assert len(delivery.confirmed) == 1
        finally:
            sync_client.close()
            await async_client.aclose()
            release.fechar()
            fechar_engines_projeto(str(root))
            shutil.rmtree(root, ignore_errors=True)

    asyncio.run(run())


def test_agent_opt_in_preserves_direct_model_shape_and_rejects_reserved_metadata():
    delivery = _DeliveryHarness()
    model, _, sync_client, async_client = _model(
        delivery, [_completion("direct result"), _completion("agent result")]
    )
    try:
        direct = model.invoke("input")
        assert "seif_delivery" not in direct.response_metadata

        agent_message = model.for_agent().invoke("input")
        assert agent_message.content == "agent result"
        assert _receipt(agent_message)["receipt_ref"] == "receipt-attempt-2"
        assert _receipt(agent_message)["authenticated_principal_id"] == "principal-attempt-2"

        record = InvocationDeliveryRecord(
            "turn-reserved", "attempt-reserved", "sha256:" + "a" * 64,
            "sha256:" + "b" * 64, "receipt-reserved", "CONSUMER_CONFIRMED",
        )
        reserved = AIMessage(content="provider supplied", response_metadata={"seif_delivery": {"fake": True}})
        with pytest.raises(SeifDeliveryError, match="reserved"):
            GovernedContextModel._attach_delivery(reserved, record)
        unconfirmed = InvocationDeliveryRecord(
            "turn-unconfirmed", "attempt-unconfirmed", "sha256:" + "a" * 64,
            None, None, "RECEIPT_UNCONFIRMED",
        )
        assert unconfirmed.identity_source is None
        assert unconfirmed.authenticated_user_id is None
        assert unconfirmed.authenticated_principal_id is None
        assert unconfirmed.lifecycle_id is None
        assert unconfirmed.session_id is None
        with pytest.raises(SeifDeliveryError, match="confirmed"):
            GovernedContextModel._attach_delivery(AIMessage(content="failed"), unconfirmed)
    finally:
        sync_client.close()
        asyncio.run(async_client.aclose())
