"""ModelPort over the Anthropic Messages API. The only module that imports the provider SDK.

- Assistant turns are replayed exactly as returned (`ModelResponse.raw`), so reasoning blocks stay valid.
- When the runtime trimmed earlier turns (`history_edited`), the request asks the API to drop reasoning
  blocks bound to the old history instead of failing (thinking-binding-controls beta, `drop_block`).
- A classifier refusal can fall back server-side (`refusal_fallbacks: default`); a refusal that still
  reaches us maps to stop "refusal".
- Transient errors (connection, timeout, 408/409/429, 5xx) are retried with exponential backoff and
  `retry-after`; other errors fail at once. The SDK's own retries are disabled so this policy is explicit.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import anthropic

from agent.execution.application.ports import (
    Message,
    ModelError,
    ModelRequest,
    ModelResponse,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
)
from agent.execution.domain.values import TokenUsage, ToolCall
from agent.shared.config_error import ConfigError

FALLBACK_BETA = "server-side-fallback-2026-07-01"
BINDING_BETA = "thinking-binding-controls-2026-08-01"


@dataclass(frozen=True)
class AnthropicSettings:
    model: str = "claude-opus-5-5"
    effort: str = "high"
    timeout_seconds: float = 600
    max_retries: int = 3
    refusal_fallbacks: str = "default"  # "default" | "none"
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0


def build(settings: dict[str, Any], api_key: str | None) -> AnthropicModelAdapter:
    """Provider factory (config: model.provider = anthropic)."""
    if not api_key:
        raise ConfigError(
            f"set the {settings.get('api_key_env')} environment variable"
            " (secrets come from the environment only)"
        )
    return AnthropicModelAdapter(
        AnthropicSettings(
            settings["name"],
            settings["effort"],
            settings["timeout_seconds"],
            settings["max_retries"],
            settings["refusal_fallbacks"],
        ),
        api_key=api_key,
    )


def is_transient(e: Exception) -> bool:
    if isinstance(e, anthropic.APIConnectionError):  # includes APITimeoutError
        return True
    if isinstance(e, anthropic.APIStatusError):
        return e.status_code in (408, 409, 429) or e.status_code >= 500
    return False


class AnthropicModelAdapter:
    def __init__(
        self,
        settings: AnthropicSettings,
        *,
        api_key: str | None,
        client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings, self.sleep = settings, sleep
        self.client = client or anthropic.Anthropic(
            api_key=api_key, timeout=settings.timeout_seconds, max_retries=0
        )

    def complete(self, request: ModelRequest) -> ModelResponse:
        kwargs, betas = self._params(request)
        attempt = 0
        while True:
            try:
                if betas:
                    response = self.client.beta.messages.create(betas=betas, **kwargs)
                else:
                    response = self.client.messages.create(**kwargs)
                return self._response(response)
            except anthropic.APIError as e:
                if not is_transient(e) or attempt >= self.settings.max_retries:
                    raise ModelError(_describe(e)) from e
                self.sleep(self._delay(attempt, e))
                attempt += 1

    # ---------- request ----------
    def _params(self, r: ModelRequest) -> tuple[dict[str, Any], list[str]]:
        kwargs: dict[str, Any] = {
            "model": self.settings.model,
            "max_tokens": r.max_output_tokens,
            "system": r.system,
            "messages": [_message(m) for m in r.messages],
            "tools": [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in r.tools
            ],
            "output_config": {"effort": self.settings.effort},
            "cache_control": {"type": "ephemeral"},  # system + tools are frozen per run: cache the prefix
        }
        betas: list[str] = []
        if self.settings.refusal_fallbacks == "default":
            betas.append(FALLBACK_BETA)
            kwargs["fallbacks"] = "default"
        if r.history_edited:
            betas.append(BINDING_BETA)
            kwargs["thinking"] = {
                "type": "adaptive",
                "block_binding": {"prefix_mismatch_behavior": "drop_block"},
            }
        return kwargs, betas

    def _delay(self, attempt: int, e: Exception) -> float:
        retry_after = None
        if isinstance(e, anthropic.APIStatusError):
            retry_after = e.response.headers.get("retry-after")
        if retry_after:
            try:
                return min(float(retry_after), self.settings.max_delay_seconds)
            except ValueError:
                pass
        base = self.settings.base_delay_seconds * (2**attempt)
        return float(min(base + random.uniform(0, base / 2), self.settings.max_delay_seconds))

    # ---------- response ----------
    @staticmethod
    def _response(response: Any) -> ModelResponse:
        blocks = list(response.content)
        text = "\n".join(b.text for b in blocks if getattr(b, "type", "") == "text")
        calls = tuple(
            ToolCall.of(b.id, b.name, dict(b.input)) for b in blocks if getattr(b, "type", "") == "tool_use"
        )
        u = response.usage
        usage = TokenUsage(
            int(u.input_tokens or 0)
            + int(getattr(u, "cache_read_input_tokens", 0) or 0)
            + int(getattr(u, "cache_creation_input_tokens", 0) or 0),
            int(u.output_tokens or 0),
        )
        stop_reason = response.stop_reason
        stops: dict[str, Literal["tool_use", "max_tokens", "refusal"]] = {
            "tool_use": "tool_use",
            "max_tokens": "max_tokens",
            "refusal": "refusal",
        }
        stop: Literal["end_turn", "tool_use", "max_tokens", "refusal"] = stops.get(stop_reason, "end_turn")
        notes = []
        if stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            notes.append(f"category={getattr(details, 'category', None)}")
        for b in blocks:
            if getattr(b, "type", "") == "fallback":
                notes.append(f"fallback {b.from_.model} -> {b.to.model}")
        raw = json.dumps([_dump(b) for b in blocks], ensure_ascii=False)
        return ModelResponse(text, calls if stop != "refusal" else (), usage, stop, raw, "; ".join(notes))


def _dump(block: Any) -> Any:
    if hasattr(block, "to_dict"):
        return block.to_dict()
    if hasattr(block, "model_dump"):
        return block.model_dump(mode="json", exclude_none=True)
    return dict(block)


def _message(m: Message) -> dict[str, Any]:
    if m.role == "assistant" and m.raw:
        return {"role": "assistant", "content": json.loads(m.raw)}
    content: list[dict[str, Any]] = []
    for b in m.blocks:
        if isinstance(b, TextBlock):
            content.append({"type": "text", "text": b.text})
        elif isinstance(b, ToolUseBlock):
            content.append(
                {
                    "type": "tool_use",
                    "id": b.call.call_id,
                    "name": b.call.tool_name,
                    "input": b.call.arguments,
                }
            )
        elif isinstance(b, ToolResultBlock):
            content.append(
                {
                    "type": "tool_result",
                    "tool_use_id": b.result.call_id,
                    "content": b.content,
                    "is_error": b.result.is_error or b.result.denied,
                }
            )
    return {"role": m.role, "content": content}


def _describe(e: Exception) -> str:
    if isinstance(e, anthropic.APIStatusError):
        return f"{type(e).__name__} {e.status_code}: {e.message}"
    return f"{type(e).__name__}: {e}"
