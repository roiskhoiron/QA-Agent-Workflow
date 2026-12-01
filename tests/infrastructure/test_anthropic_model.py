from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
from anthropic.types import TextBlock as SdkText
from anthropic.types import ToolUseBlock as SdkToolUse
from anthropic.types import Usage

from agent.execution.application.ports import (
    Message,
    ModelError,
    ModelRequest,
    TextBlock,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
)
from agent.execution.domain.values import ToolCall, ToolResult
from agent.integration.infrastructure.anthropic_model import AnthropicModelAdapter, AnthropicSettings

REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(
    cls: type[anthropic.APIStatusError], code: int, headers: dict[str, str] | None = None
) -> Exception:
    return cls("boom", response=httpx2.Response(code, request=REQ, headers=headers or {}), body=None)


def reply(*blocks: Any, stop: str = "end_turn", **extra: Any) -> Any:
    usage = Usage(
        input_tokens=100, output_tokens=20, cache_read_input_tokens=900, cache_creation_input_tokens=10
    )
    return SimpleNamespace(content=list(blocks), usage=usage, stop_reason=stop, **extra)


class FakeClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls: list[tuple[bool, dict[str, Any]]] = []
        self.messages = SimpleNamespace(create=lambda **kw: self._call(False, kw))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: self._call(True, kw)))

    def _call(self, beta: bool, kw: dict[str, Any]) -> Any:
        self.calls.append((beta, kw))
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def adapter(outcomes: list[Any], **settings: Any) -> tuple[AnthropicModelAdapter, FakeClient, list[float]]:
    client, sleeps = FakeClient(outcomes), list[float]()
    a = AnthropicModelAdapter(AnthropicSettings(**settings), api_key="x", client=client, sleep=sleeps.append)
    return a, client, sleeps


CALL = ToolCall.of("toolu_1", "read_file", {"path": "a.md"})
REQUEST = ModelRequest(
    "SYSTEM",
    (
        Message("user", (TextBlock("task"),)),
        Message("assistant", (TextBlock("reading"), ToolUseBlock(CALL))),
        Message("user", (ToolResultBlock(ToolResult("toolu_1", "x", denied=True), "DENIED: x"),)),
    ),
    (ToolSpec("read_file", "Read", {"type": "object"}),),
    16000,
)


def test_request_shape_and_fallback_beta_by_default() -> None:
    a, client, _ = adapter([reply(SdkText(type="text", text="done"))])
    a.complete(REQUEST)
    beta, kw = client.calls[0]
    assert beta and kw["betas"] == ["server-side-fallback-2026-07-01"] and kw["fallbacks"] == "default"
    assert kw["model"] == "claude-opus-5-5" and kw["system"] == "SYSTEM" and kw["max_tokens"] == 16000
    assert kw["output_config"] == {"effort": "high"} and kw["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in kw  # Opus 5.5: thinking is always on; omit the parameter
    assert kw["tools"] == [{"name": "read_file", "description": "Read", "input_schema": {"type": "object"}}]
    assert kw["messages"][1]["content"][1] == {
        "type": "tool_use",
        "id": "toolu_1",
        "name": "read_file",
        "input": {"path": "a.md"},
    }
    assert kw["messages"][2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "toolu_1",
        "content": "DENIED: x",
        "is_error": True,
    }


def test_no_betas_when_fallbacks_are_off() -> None:
    a, client, _ = adapter([reply(SdkText(type="text", text="ok"))], refusal_fallbacks="none")
    a.complete(REQUEST)
    beta, kw = client.calls[0]
    assert not beta and "fallbacks" not in kw and "betas" not in kw


def test_trimmed_history_asks_to_drop_stale_reasoning() -> None:
    a, client, _ = adapter([reply(SdkText(type="text", text="ok"))], refusal_fallbacks="none")
    a.complete(ModelRequest(REQUEST.system, REQUEST.messages, REQUEST.tools, 1000, history_edited=True))
    beta, kw = client.calls[0]
    assert beta and kw["betas"] == ["thinking-binding-controls-2026-08-01"]
    assert kw["thinking"] == {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}


def test_response_parsing_and_raw_replay() -> None:
    blocks = (
        SdkText(type="text", text="I will read"),
        SdkToolUse(type="tool_use", id="toolu_2", name="read_file", input={"path": "b.md"}),
    )
    a, client, _ = adapter([reply(*blocks, stop="tool_use"), reply(SdkText(type="text", text="ok"))])
    r = a.complete(REQUEST)
    assert r.text == "I will read" and r.stop == "tool_use"
    assert r.tool_calls == (ToolCall.of("toolu_2", "read_file", {"path": "b.md"}),)
    assert (r.usage.input_tokens, r.usage.output_tokens) == (1010, 20)
    assert json.loads(r.raw)[1]["id"] == "toolu_2"
    a.complete(
        ModelRequest("S", (Message("user", (TextBlock("t"),)), Message("assistant", (), r.raw)), (), 10)
    )
    assert client.calls[1][1]["messages"][1] == {"role": "assistant", "content": json.loads(r.raw)}


def test_refusal_carries_category_and_no_tool_calls() -> None:
    blocks = (SdkToolUse(type="tool_use", id="t", name="read_file", input={}),)
    a, _, _ = adapter([reply(*blocks, stop="refusal", stop_details=SimpleNamespace(category="cyber"))])
    r = a.complete(REQUEST)
    assert r.stop == "refusal" and r.tool_calls == () and r.note == "category=cyber"


def test_fallback_block_is_noted() -> None:
    fb = SimpleNamespace(
        type="fallback",
        from_=SimpleNamespace(model="claude-opus-5-5"),
        to=SimpleNamespace(model="claude-opus-5"),
        to_dict=lambda: {"type": "fallback"},
    )
    a, _, _ = adapter([reply(fb, SdkText(type="text", text="ok"))])
    assert a.complete(REQUEST).note == "fallback claude-opus-5-5 -> claude-opus-5"


def test_transient_errors_are_retried_with_backoff_and_retry_after() -> None:
    ok = reply(SdkText(type="text", text="ok"))
    a, client, sleeps = adapter(
        [
            status_error(anthropic.RateLimitError, 429, {"retry-after": "2"}),
            anthropic.APIConnectionError(request=REQ),
            status_error(anthropic.InternalServerError, 529),
            ok,
        ]
    )
    assert a.complete(REQUEST).text == "ok"
    assert len(client.calls) == 4 and sleeps[0] == 2.0 and 2.0 <= sleeps[1] <= 3.0 and 4.0 <= sleeps[2] <= 6.0


@pytest.mark.parametrize(
    "error",
    [
        status_error(anthropic.BadRequestError, 400),
        status_error(anthropic.AuthenticationError, 401),
        status_error(anthropic.NotFoundError, 404),
    ],
)
def test_non_transient_errors_fail_at_once(error: Exception) -> None:
    a, client, sleeps = adapter([error])
    with pytest.raises(ModelError):
        a.complete(REQUEST)
    assert len(client.calls) == 1 and sleeps == []


def test_retries_are_bounded() -> None:
    a, client, sleeps = adapter([anthropic.APITimeoutError(request=REQ)] * 3, max_retries=2)
    with pytest.raises(ModelError, match="APITimeoutError"):
        a.complete(REQUEST)
    assert len(client.calls) == 3 and len(sleeps) == 2
