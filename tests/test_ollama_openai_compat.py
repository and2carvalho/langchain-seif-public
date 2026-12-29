"""OpenAI-compatible provider contract tests; no Ollama process or model is used.

The mocked HTTP boundary exercises the same ChatOpenAI serializer used by the
runtime for an Ollama OpenAI-compatible endpoint. These tests establish wire
compatibility only; they do not prove governed context delivery, receipt
recording, or model comprehension.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

MODEL = "fixture-ollama-model"
BASE_URL = "http://ollama-fixture/v1"
API_KEY = "synthetic-test-key"
CONTEXT_MARKER = "SUNFLOWER-CONTEXT-FIXTURE-7d31"


def _completion(
    message: dict[str, Any],
    completion_id: str = "chatcmpl-fixture",
    finish_reason: str = "stop",
) -> dict[str, Any]:
    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": 1,
        "model": MODEL,
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _client(script: list[dict[str, Any] | Exception]):
    requests: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        requests.append(body)
        result = script.pop(0)
        if isinstance(result, Exception):
            raise result
        return httpx.Response(200, json=result)

    http_client = httpx.Client(transport=httpx.MockTransport(handle))
    model = ChatOpenAI(
        model=MODEL,
        base_url=BASE_URL,
        api_key=API_KEY,
        http_client=http_client,
        max_retries=0,
    )
    return model, requests, http_client


@tool
def lookup_fixture() -> str:
    """Return the known synthetic fixture value."""
    return "fixture-result-42"


def test_structured_tool_call_round_trips_call_id_and_context_without_json_mode():
    model, requests, http_client = _client([
        _completion({
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call_fixture_01",
                "type": "function",
                "function": {"name": "lookup_fixture", "arguments": "{}"},
            }],
        }, finish_reason="tool_calls"),
        _completion({"role": "assistant", "content": '{"answer":"fixture-result-42"}'}),
    ])
    try:
        # Ollama's tested OpenAI-compatible API accepts tool definitions but
        # does not expose OpenAI's tool_choice selector.
        tools_model = model.bind_tools([lookup_fixture])
        context_and_question = [HumanMessage(content=f"{CONTEXT_MARKER}\nWhat is the fixture value?")]
        requested = tools_model.invoke(context_and_question)

        assert isinstance(requested, AIMessage)
        assert requested.tool_calls == [{
            "name": "lookup_fixture", "args": {}, "id": "call_fixture_01", "type": "tool_call"
        }]
        first = requests[0]
        assert CONTEXT_MARKER in json.dumps(first)
        assert "tool_choice" not in first
        assert first["tools"][0]["function"]["name"] == "lookup_fixture"
        assert "response_format" not in first

        # The harness executes only the structured call and returns its exact call id.
        tool_result = ToolMessage(
            content="fixture-result-42", tool_call_id=requested.tool_calls[0]["id"]
        )
        final = model.bind(response_format={"type": "json_object"}).invoke(
            [*context_and_question, requested, tool_result]
        )
        assert final.content == '{"answer":"fixture-result-42"}'

        second = requests[1]
        assistant_call = next(m for m in second["messages"] if m.get("tool_calls"))
        result_message = next(m for m in second["messages"] if m["role"] == "tool")
        assert assistant_call["tool_calls"][0]["id"] == "call_fixture_01"
        assert result_message["tool_call_id"] == "call_fixture_01"
        assert second["response_format"] == {"type": "json_object"}
        assert "tools" not in second
    finally:
        http_client.close()


def test_transport_failure_is_distinct_from_response_parsing_failure():
    model, _, http_client = _client([httpx.ConnectError("fixture endpoint unavailable")])
    try:
        with pytest.raises(Exception) as caught:
            model.invoke("synthetic request")
        chain: list[BaseException] = []
        current: BaseException | None = caught.value
        while current is not None and current not in chain:
            chain.append(current)
            current = current.__cause__ or current.__context__
        assert any(isinstance(error, httpx.ConnectError) for error in chain)
    finally:
        http_client.close()

    model, _, http_client = _client([{"object": "chat.completion", "choices": "malformed"}])
    try:
        with pytest.raises(Exception) as caught:
            model.invoke("synthetic request")
        assert isinstance(caught.value, TypeError)
        assert "string indices must be integers" in str(caught.value)
    finally:
        http_client.close()
