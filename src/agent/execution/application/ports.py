"""Ports of the execution context and the provider-neutral message types the loop speaks.

Adapters translate these to and from provider SDK types; SDK types never appear here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from agent.execution.domain.events import RunEvent
from agent.execution.domain.values import TokenUsage, ToolCall, ToolResult
from agent.shared.ids import RunId


# ---------- model ----------
@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any] = field(hash=False)


@dataclass(frozen=True)
class TextBlock:
    text: str


@dataclass(frozen=True)
class ToolUseBlock:
    call: ToolCall


@dataclass(frozen=True)
class ToolResultBlock:
    result: ToolResult
    content: str  # what the model sees (untrusted-data wrapper applied, maybe trimmed)


Block = TextBlock | ToolUseBlock | ToolResultBlock


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    blocks: tuple[Block, ...]
    raw: str = ""  # assistant turn exactly as the provider returned it (opaque); adapters replay it unchanged


@dataclass(frozen=True)
class ModelRequest:
    system: str
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...]
    max_output_tokens: int
    history_edited: bool = False  # earlier turns were trimmed; provider-bound reasoning may no longer match


@dataclass(frozen=True)
class ModelResponse:
    text: str
    tool_calls: tuple[ToolCall, ...]
    usage: TokenUsage
    stop: Literal["end_turn", "tool_use", "max_tokens", "refusal"] = "end_turn"
    raw: str = ""  # opaque provider payload of this assistant turn
    note: str = ""  # provider detail worth logging (e.g. refusal category, fallback model)


class ModelError(Exception):
    """Raised by a ModelPort after its own retries are used up."""


class ModelPort(Protocol):
    def complete(self, request: ModelRequest) -> ModelResponse: ...


# ---------- tools ----------
class ToolInputError(Exception):
    pass


@dataclass(frozen=True)
class ToolTarget:
    """What a tool call touches, for the permission check."""

    tool: str
    path: str | None = None
    argv: tuple[str, ...] = ()
    approval_kind: str = (
        ""  # action name; also the gate kind if a human must approve (default write_approval)
    )


class ToolPort(Protocol):
    def specs(self) -> tuple[ToolSpec, ...]: ...

    def target(self, call: ToolCall) -> ToolTarget:
        """Validate the input against the tool's schema; raise ToolInputError if invalid."""
        ...

    def execute(self, call: ToolCall, *, run_id: RunId, dry_run: bool) -> ToolResult: ...


# ---------- governance (implemented by governance.application) ----------
class PermissionAnswer(Protocol):
    @property
    def verdict(self) -> str: ...  # "allow" | "deny" | "require_approval"

    @property
    def reason(self) -> str: ...


class PermissionPort(Protocol):
    def check(self, role: str, target: ToolTarget, profiles: tuple[str, ...]) -> PermissionAnswer: ...

    def allowed_tools(self, role: str) -> frozenset[str]: ...


class GateDecisionView(Protocol):
    @property
    def approved(self) -> bool: ...

    @property
    def decided_by(self) -> str: ...

    @property
    def note(self) -> str: ...


class GatePort(Protocol):
    def open_gate(self, run_id: RunId, kind: str, reason: str, subject: str) -> str: ...

    def decision(self, gate_id: str) -> GateDecisionView | None: ...


# ---------- persistence ----------
class RunRepository(Protocol):
    def append(self, run_id: RunId, events: Sequence[RunEvent]) -> None: ...

    def load(self, run_id: RunId) -> list[RunEvent]: ...

    def list_ids(self) -> list[RunId]: ...


class HandoffLocator(Protocol):
    def locate(self, run_id: RunId, path: str) -> str | None:
        """Where an expected output was written (the staged copy in dry-run), or None."""
        ...
