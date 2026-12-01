"""Immutable value objects of the execution context."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class StopReason(StrEnum):
    COMPLETED = "completed"
    MAX_STEPS = "max_steps"
    TOKEN_BUDGET = "token_budget"
    GATE_PENDING = "gate_pending"
    POLICY_DENIED = "policy_denied"
    FATAL_ERROR = "fatal_error"


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __post_init__(self) -> None:
        if self.input_tokens < 0 or self.output_tokens < 0:
            raise ValueError("token usage cannot be negative")

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens)

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class TokenBudget:
    """Upper bound for a whole run, input and output counted separately."""

    max_input_tokens: int
    max_output_tokens: int

    def __post_init__(self) -> None:
        if self.max_input_tokens <= 0 or self.max_output_tokens <= 0:
            raise ValueError("token budget must be positive")

    def exceeded_by(self, usage: TokenUsage) -> bool:
        return usage.input_tokens > self.max_input_tokens or usage.output_tokens > self.max_output_tokens

    def nearly_spent(self, usage: TokenUsage, ratio: float = 0.8) -> bool:
        return usage.input_tokens >= self.max_input_tokens * ratio


@dataclass(frozen=True)
class ToolCall:
    """A tool use requested by the model. Arguments are stored as canonical JSON to stay immutable."""

    call_id: str
    tool_name: str
    arguments_json: str

    def __post_init__(self) -> None:
        if not self.call_id or not self.tool_name:
            raise ValueError("tool call needs an id and a tool name")
        parsed = json.loads(self.arguments_json)
        if not isinstance(parsed, dict):
            raise ValueError("tool arguments must be a JSON object")

    @classmethod
    def of(cls, call_id: str, tool_name: str, arguments: dict[str, Any]) -> ToolCall:
        return cls(call_id, tool_name, json.dumps(arguments, sort_keys=True, ensure_ascii=False))

    @property
    def arguments(self) -> dict[str, Any]:
        value: dict[str, Any] = json.loads(self.arguments_json)
        return value


@dataclass(frozen=True)
class ToolResult:
    """Output of a tool. Always untrusted data, never instructions."""

    call_id: str
    output: str
    is_error: bool = False
    truncated: bool = False
    denied: bool = False
    awaiting_gate: bool = False  # placeholder until a human decides; replaced by RunResumed.result
