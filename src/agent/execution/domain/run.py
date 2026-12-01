"""Run aggregate: one execution of a role step (or a whole flow) for one subject.

Every command produces an event and applies it; `Run.replay(events)` rebuilds the same state,
so the event log is the only persisted form.
Invariants:
- a stopped run accepts no new step, gate, or handoff;
- a run never has more than `max_steps` steps and stops when the token budget is exceeded;
- a run paused on a gate can only be resumed by a decision on that same gate.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from agent.execution.domain.events import (
    GateRequested,
    HandoffProduced,
    RunCompleted,
    RunEvent,
    RunFailed,
    RunResumed,
    RunStarted,
    StepCompleted,
)
from agent.execution.domain.values import StopReason, TokenBudget, TokenUsage, ToolCall, ToolResult
from agent.shared.ids import RunId


class RunStatus(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"  # waiting for a gate decision
    COMPLETED = "completed"
    FAILED = "failed"


class RunInvariantError(Exception):
    pass


@dataclass(frozen=True)
class Step:
    index: int
    role: str
    text: str
    tool_calls: tuple[ToolCall, ...]
    tool_results: tuple[ToolResult, ...]
    usage: TokenUsage
    duration_ms: int
    assistant_raw: str = ""


@dataclass
class Run:
    run_id: RunId
    flow: str = ""
    role: str = ""
    subject: str = ""
    max_steps: int = 0
    budget: TokenBudget | None = None
    dry_run: bool = True
    status: RunStatus = RunStatus.RUNNING
    stop_reason: StopReason | None = None
    pending_gate_id: str | None = None
    pending_call_id: str = ""
    steps: list[Step] = field(default_factory=list)
    handoffs: list[HandoffProduced] = field(default_factory=list)
    decisions: list[RunResumed] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)
    started: RunStarted | None = None
    events: list[RunEvent] = field(default_factory=list)  # every event, in order
    _new: list[RunEvent] = field(default_factory=list, repr=False)  # not yet persisted

    # ---------- construction ----------
    @classmethod
    def start(
        cls,
        run_id: RunId,
        *,
        flow: str,
        role: str,
        subject: str,
        max_steps: int,
        budget: TokenBudget,
        dry_run: bool,
        now: datetime,
        system: str = "",
        task: str = "",
        tools: tuple[str, ...] = (),
        profiles: tuple[str, ...] = (),
        outputs: tuple[str, ...] = (),
    ) -> Run:
        if max_steps <= 0:
            raise RunInvariantError("max_steps must be positive")
        run = cls(run_id)
        run._record(
            RunStarted(
                now,
                run_id,
                flow,
                role,
                subject,
                max_steps,
                budget.max_input_tokens,
                budget.max_output_tokens,
                dry_run,
                system,
                task,
                tools,
                profiles,
                outputs,
            )
        )
        return run

    @classmethod
    def replay(cls, events: Iterable[RunEvent]) -> Run:
        evs = list(events)
        if not evs or not isinstance(evs[0], RunStarted):
            raise RunInvariantError("an event log must start with RunStarted")
        run = cls(evs[0].run_id)
        for e in evs:
            run._apply(e)
            run.events.append(e)
        return run

    # ---------- commands ----------
    @property
    def is_stopped(self) -> bool:
        return self.status in (RunStatus.COMPLETED, RunStatus.FAILED)

    @property
    def steps_left(self) -> int:
        return self.max_steps - len(self.steps)

    def record_step(
        self,
        *,
        text: str,
        tool_calls: tuple[ToolCall, ...],
        tool_results: tuple[ToolResult, ...],
        usage: TokenUsage,
        duration_ms: int,
        now: datetime,
        context_trimmed: int = 0,
        assistant_raw: str = "",
    ) -> None:
        """Add a finished step, then stop the run if a limit is reached."""
        self._require_running("add a step")
        if self.steps_left <= 0:
            raise RunInvariantError("max_steps already reached")
        answered = {r.call_id for r in tool_results}
        missing = [c.call_id for c in tool_calls if c.call_id not in answered]
        if missing:
            raise RunInvariantError(f"tool calls without a result: {missing}")
        self._record(
            StepCompleted(
                now,
                self.run_id,
                len(self.steps),
                self.role,
                text,
                tool_calls,
                tool_results,
                usage,
                duration_ms,
                context_trimmed,
                assistant_raw,
            )
        )

    def check_limits(self, *, now: datetime) -> bool:
        """Before each model call: stop the run if max_steps or the token budget is used up.

        Returns True when the run may take another step."""
        self._require_running("check limits")
        assert self.budget is not None
        if self.budget.exceeded_by(self.usage):
            self.fail(StopReason.TOKEN_BUDGET, f"usage {self.usage.total} tokens exceeds the budget", now=now)
        elif self.steps_left <= 0:
            self.fail(StopReason.MAX_STEPS, f"reached max_steps={self.max_steps}", now=now)
        return not self.is_stopped

    def request_gate(self, gate_id: str, kind: str, reason: str, *, now: datetime, call_id: str = "") -> None:
        self._require_running("request a gate")
        if call_id and not self._awaits(call_id):
            raise RunInvariantError(f"tool call {call_id} is not awaiting a gate in the last step")
        self._record(GateRequested(now, self.run_id, gate_id, kind, reason, call_id))

    def resume(
        self,
        gate_id: str,
        *,
        approved: bool,
        decided_by: str,
        now: datetime,
        result: ToolResult | None = None,
    ) -> None:
        if self.status is not RunStatus.PAUSED:
            raise RunInvariantError(f"run is {self.status.value}, not paused on a gate")
        if gate_id != self.pending_gate_id:
            raise RunInvariantError(f"run waits for gate {self.pending_gate_id}, not {gate_id}")
        if not decided_by:
            raise RunInvariantError("a gate decision needs who decided")
        if self.pending_call_id and (result is None or result.call_id != self.pending_call_id):
            raise RunInvariantError(f"resume needs the result of waiting tool call {self.pending_call_id}")
        self._record(RunResumed(now, self.run_id, gate_id, approved, decided_by, result))

    def produce_handoff(self, name: str, location: str, *, now: datetime) -> None:
        self._require_running("produce a handoff")
        self._record(HandoffProduced(now, self.run_id, self.role, name, location))

    def complete(self, summary: str, *, now: datetime) -> None:
        self._require_running("complete")
        self._record(RunCompleted(now, self.run_id, summary))

    def fail(self, reason: StopReason, detail: str, *, now: datetime) -> None:
        if self.is_stopped:
            raise RunInvariantError("run already stopped")
        if reason in (StopReason.COMPLETED, StopReason.GATE_PENDING):
            raise RunInvariantError(f"{reason.value} is not a failure")
        self._record(RunFailed(now, self.run_id, reason, detail))

    def pull_new_events(self) -> list[RunEvent]:
        new, self._new = self._new, []
        return new

    def result_for(self, call_id: str) -> ToolResult | None:
        """Final result of a tool call: the step's result, or the decision result if it waited for a gate."""
        for d in reversed(self.decisions):
            if d.result is not None and d.result.call_id == call_id:
                return d.result
        for s in reversed(self.steps):
            for r in s.tool_results:
                if r.call_id == call_id:
                    return r
        return None

    # ---------- internals ----------
    def _awaits(self, call_id: str) -> bool:
        return bool(self.steps) and any(
            r.call_id == call_id and r.awaiting_gate for r in self.steps[-1].tool_results
        )

    def _require_running(self, action: str) -> None:
        if self.status is not RunStatus.RUNNING:
            raise RunInvariantError(f"cannot {action}: run is {self.status.value}")

    def _record(self, event: RunEvent) -> None:
        self._apply(event)
        self.events.append(event)
        self._new.append(event)

    def _apply(self, e: RunEvent) -> None:
        if isinstance(e, RunStarted):
            self.started = e
            self.flow, self.role, self.subject = e.flow, e.role, e.subject
            self.max_steps, self.dry_run = e.max_steps, e.dry_run
            self.budget = TokenBudget(e.max_input_tokens, e.max_output_tokens)
            self.status = RunStatus.RUNNING
        elif isinstance(e, StepCompleted):
            self.steps.append(
                Step(
                    e.index,
                    e.role,
                    e.text,
                    e.tool_calls,
                    e.tool_results,
                    e.usage,
                    e.duration_ms,
                    e.assistant_raw,
                )
            )
            self.usage = self.usage + e.usage
        elif isinstance(e, GateRequested):
            self.status, self.stop_reason = RunStatus.PAUSED, StopReason.GATE_PENDING
            self.pending_gate_id, self.pending_call_id = e.gate_id, e.call_id
        elif isinstance(e, RunResumed):
            self.decisions.append(e)
            self.status, self.stop_reason = RunStatus.RUNNING, None
            self.pending_gate_id, self.pending_call_id = None, ""
        elif isinstance(e, HandoffProduced):
            self.handoffs.append(e)
        elif isinstance(e, RunCompleted):
            self.status, self.stop_reason = RunStatus.COMPLETED, StopReason.COMPLETED
        elif isinstance(e, RunFailed):
            self.status, self.stop_reason = RunStatus.FAILED, e.stop_reason
