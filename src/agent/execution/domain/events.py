"""Events of the Run aggregate. The run's state is rebuilt from these (append-only log)."""

from __future__ import annotations

from dataclasses import dataclass

from agent.execution.domain.values import StopReason, TokenUsage, ToolCall, ToolResult
from agent.shared.events import DomainEvent
from agent.shared.ids import RunId


@dataclass(frozen=True)
class RunStarted(DomainEvent):
    run_id: RunId
    flow: str
    role: str
    subject: str  # TicketId or epic id the run works on
    max_steps: int
    max_input_tokens: int
    max_output_tokens: int
    dry_run: bool
    # the brief, so a resumed run is rebuilt from the log alone
    system: str = ""
    task: str = ""
    tools: tuple[str, ...] = ()
    profiles: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()


@dataclass(frozen=True)
class StepCompleted(DomainEvent):
    run_id: RunId
    index: int
    role: str
    text: str
    tool_calls: tuple[ToolCall, ...]
    tool_results: tuple[ToolResult, ...]
    usage: TokenUsage
    duration_ms: int
    context_trimmed: int = 0  # number of old tool results summarized/dropped before this step
    assistant_raw: str = ""  # opaque provider payload of the assistant turn, replayed unchanged


@dataclass(frozen=True)
class GateRequested(DomainEvent):
    run_id: RunId
    gate_id: str
    kind: str
    reason: str
    call_id: str = ""  # tool call waiting for the decision, if any


@dataclass(frozen=True)
class RunResumed(DomainEvent):
    """Execution-internal: a pending gate was decided and the run continues."""

    run_id: RunId
    gate_id: str
    approved: bool
    decided_by: str
    result: ToolResult | None = None  # outcome of the tool call that waited for this gate


@dataclass(frozen=True)
class HandoffProduced(DomainEvent):
    run_id: RunId
    role: str
    name: str
    location: str


@dataclass(frozen=True)
class RunCompleted(DomainEvent):
    run_id: RunId
    summary: str


@dataclass(frozen=True)
class RunFailed(DomainEvent):
    run_id: RunId
    stop_reason: StopReason
    detail: str


RunEvent = (
    RunStarted | StepCompleted | GateRequested | RunResumed | HandoffProduced | RunCompleted | RunFailed
)
