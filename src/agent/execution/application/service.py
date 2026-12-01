"""Use cases of the execution context: StartRun and ResumeRun, and the agent loop they share.

Loop: model → tool_use → policy check → execute → tool_result → record event → repeat, until a StopReason.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from agent.execution.application.context import build_context
from agent.execution.application.ports import (
    GatePort,
    HandoffLocator,
    ModelError,
    ModelPort,
    ModelRequest,
    PermissionPort,
    RunRepository,
    ToolInputError,
    ToolPort,
    ToolSpec,
)
from agent.execution.domain.run import Run, RunStatus
from agent.execution.domain.values import StopReason, TokenBudget, ToolCall, ToolResult
from agent.shared.clock import Clock
from agent.shared.ids import RunId

REQUEST_GATE = ToolSpec(
    name="request_gate",
    description=(
        "Stop and ask a human (rules.md, 'Selalu berhenti dan tanya'). Use it for: unclear acceptance "
        "criteria, build not matching the PR, missing credentials or a production environment, a busy "
        "device or account. The run pauses until a human approves or rejects; you then get their answer "
        "as this tool's result."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": [
                    "unclear_ac",
                    "build_mismatch",
                    "missing_credentials",
                    "resource_busy",
                    "readiness_stop",
                ],
            },
            "reason": {"type": "string", "minLength": 1, "maxLength": 2000},
        },
        "required": ["kind", "reason"],
        "additionalProperties": False,
    },
)
DEFAULT_BUDGET = TokenBudget(400_000, 40_000)
GATE_KINDS = set(REQUEST_GATE.input_schema["properties"]["kind"]["enum"])


@dataclass(frozen=True)
class RunBrief:
    """Everything a role needs for one run, built by the workflow context. Nothing else reaches the model."""

    flow: str
    step: str
    role: str
    subject: str
    system: str
    task: str
    profiles: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    max_steps: int = 30
    budget: TokenBudget = DEFAULT_BUDGET
    dry_run: bool = True


@dataclass(frozen=True)
class LoopSettings:
    context_tokens: int = 150_000
    max_output_tokens_per_turn: int = 16_000
    max_denials_in_a_row: int = 3


@dataclass(frozen=True)
class RunOutcome:
    run_id: RunId
    status: RunStatus
    stop_reason: StopReason | None
    gate_id: str | None
    handoffs: tuple[tuple[str, str], ...]  # (expected output, location)
    detail: str


class RunNotResumable(Exception):
    pass


class RunService:
    def __init__(
        self,
        *,
        model: ModelPort,
        tools: ToolPort,
        permissions: PermissionPort,
        gates: GatePort,
        runs: RunRepository,
        handoffs: HandoffLocator,
        clock: Clock,
        new_run_id: Callable[[], RunId],
        settings: LoopSettings = LoopSettings(),
    ) -> None:
        self.model, self.tools, self.permissions, self.gates = model, tools, permissions, gates
        self.runs, self.handoffs, self.clock, self.new_run_id, self.settings = (
            runs,
            handoffs,
            clock,
            new_run_id,
            settings,
        )

    # ---------- use cases ----------
    def start(self, brief: RunBrief) -> RunOutcome:
        """StartRun: create a run for one role step and drive it until it stops or pauses."""
        return self.resume(self.prepare(brief))

    def prepare(self, brief: RunBrief) -> RunId:
        """Create and persist a run without calling the model, so callers can record its id first."""
        offered = self._offered_tools(brief.role)
        run = Run.start(
            self.new_run_id(),
            flow=f"{brief.flow}/{brief.step}",
            role=brief.role,
            subject=brief.subject,
            max_steps=brief.max_steps,
            budget=brief.budget,
            dry_run=brief.dry_run,
            now=self.clock.now(),
            system=brief.system,
            task=brief.task,
            tools=tuple(t.name for t in offered),
            profiles=brief.profiles,
            outputs=brief.outputs,
        )
        self._save(run)
        return run.run_id

    def resume(self, run_id: RunId) -> RunOutcome:
        """ResumeRun: apply the human decision on the pending gate, then continue the loop.

        A run that stopped mid-flight (process killed while `running`) continues from its last recorded
        step; a step that was not recorded runs again."""
        run = Run.replay(self.runs.load(run_id))
        if run.status is RunStatus.RUNNING:
            return self._drive(run)
        if run.status is not RunStatus.PAUSED or run.pending_gate_id is None:
            raise RunNotResumable(f"run {run_id} is {run.status.value}, not waiting for a gate")
        decision = self.gates.decision(run.pending_gate_id)
        if decision is None:
            raise RunNotResumable(f"gate {run.pending_gate_id} is still pending; approve or reject it first")
        result: ToolResult | None = None
        if run.pending_call_id:
            call = self._pending_call(run)
            who = f"{'approved' if decision.approved else 'rejected'} by {decision.decided_by}"
            note = f": {decision.note}" if decision.note else ""
            if call.tool_name == REQUEST_GATE.name:
                result = ToolResult(call.call_id, f"Human answer — {who}{note}")
            elif decision.approved:
                result = self._execute(call, run)
            else:
                result = ToolResult(call.call_id, f"Not executed — {who}{note}", denied=True)
        run.resume(
            run.pending_gate_id,
            approved=decision.approved,
            decided_by=decision.decided_by,
            now=self.clock.now(),
            result=result,
        )
        self._save(run)
        return self._drive(run)

    def outcome(self, run_id: RunId) -> RunOutcome:
        return self._outcome(Run.replay(self.runs.load(run_id)))

    # ---------- the loop ----------
    def _drive(self, run: Run) -> RunOutcome:
        denials = 0
        while run.status is RunStatus.RUNNING and run.check_limits(now=self.clock.now()):
            ctx = build_context(run, context_tokens=self.settings.context_tokens)
            started = self.clock.now()
            try:
                response = self.model.complete(
                    ModelRequest(
                        run.started.system if run.started else "",
                        ctx.messages,
                        self._offered_tools(run.role, run.started.tools if run.started else ()),
                        self.settings.max_output_tokens_per_turn,
                        history_edited=ctx.trimmed > 0,
                    )
                )
            except ModelError as e:
                run.fail(StopReason.FATAL_ERROR, f"model error: {e}", now=self.clock.now())
                break
            elapsed = int((self.clock.now() - started).total_seconds() * 1000)
            if response.stop in ("refusal", "max_tokens") and not (
                response.stop == "max_tokens" and response.tool_calls
            ):
                # a refusal may carry partial output: record what was said, run none of its tool calls
                run.record_step(
                    text=response.text,
                    tool_calls=(),
                    tool_results=(),
                    usage=response.usage,
                    duration_ms=elapsed,
                    now=self.clock.now(),
                    context_trimmed=ctx.trimmed,
                )
                why = "the model refused" if response.stop == "refusal" else "the answer hit max_tokens"
                run.fail(
                    StopReason.FATAL_ERROR,
                    f"{why}{': ' + response.note if response.note else ''}",
                    now=self.clock.now(),
                )
                break
            results: list[ToolResult] = []
            gate: tuple[ToolCall, str, str] | None = None  # (call, kind, reason)
            for call in response.tool_calls:
                result, wants_gate = self._handle(call, run, gate_taken=gate is not None)
                results.append(result)
                if wants_gate is not None:
                    gate = (call, *wants_gate)
            denials = denials + 1 if results and all(r.denied for r in results) else 0
            elapsed = int((self.clock.now() - started).total_seconds() * 1000)  # model + tools
            run.record_step(
                text=response.text,
                tool_calls=response.tool_calls,
                tool_results=tuple(results),
                usage=response.usage,
                duration_ms=elapsed,
                now=self.clock.now(),
                context_trimmed=ctx.trimmed,
                assistant_raw=response.raw,
            )
            if gate is not None:
                call, kind, reason = gate
                gate_id = self.gates.open_gate(run.run_id, kind, reason, run.subject)
                run.request_gate(gate_id, kind, reason, now=self.clock.now(), call_id=call.call_id)
            elif denials >= self.settings.max_denials_in_a_row:
                run.fail(
                    StopReason.POLICY_DENIED,
                    f"{denials} turns in a row with only denied tool calls",
                    now=self.clock.now(),
                )
            elif not response.tool_calls:
                self._finish(run, response.text)
            self._save(run)
        self._save(run)
        return self._outcome(run)

    def _handle(
        self, call: ToolCall, run: Run, *, gate_taken: bool
    ) -> tuple[ToolResult, tuple[str, str] | None]:
        offered = run.started.tools if run.started else ()
        if call.tool_name not in offered:
            return ToolResult(call.call_id, f"unknown tool {call.tool_name}", denied=True), None
        if call.tool_name == REQUEST_GATE.name:
            kind, reason = str(call.arguments.get("kind", "")), str(call.arguments.get("reason", "")).strip()
            if kind not in GATE_KINDS or not reason:
                return ToolResult(
                    call.call_id,
                    "invalid input: kind must be one of the listed kinds and reason must not be empty",
                    is_error=True,
                ), None
            return self._await(call, kind, reason, gate_taken)
        try:
            target = self.tools.target(call)
        except ToolInputError as e:
            return ToolResult(call.call_id, f"invalid input: {e}", is_error=True), None
        answer = self.permissions.check(run.role, target, run.started.profiles if run.started else ())
        if answer.verdict == "allow":
            return self._execute(call, run), None
        if answer.verdict == "require_approval":
            return self._await(call, target.approval_kind or "write_approval", answer.reason, gate_taken)
        return ToolResult(call.call_id, f"denied by policy: {answer.reason}", denied=True), None

    @staticmethod
    def _await(
        call: ToolCall, kind: str, reason: str, gate_taken: bool
    ) -> tuple[ToolResult, tuple[str, str] | None]:
        if gate_taken:
            return ToolResult(
                call.call_id,
                "not executed: another call in this turn is waiting for a human; "
                "call it again after the decision",
                is_error=True,
            ), None
        return ToolResult(call.call_id, "", awaiting_gate=True), (kind, reason)

    def _execute(self, call: ToolCall, run: Run) -> ToolResult:
        try:
            return self.tools.execute(call, run_id=run.run_id, dry_run=run.dry_run)
        except Exception as e:  # a failing tool is reported to the model, not a crash of the run
            return ToolResult(call.call_id, f"tool failed: {type(e).__name__}: {e}", is_error=True)

    def _finish(self, run: Run, text: str) -> None:
        for output in run.started.outputs if run.started else ():
            location = self.handoffs.locate(run.run_id, output)
            if location is not None:
                run.produce_handoff(output, location, now=self.clock.now())
        run.complete(text[:2000], now=self.clock.now())

    # ---------- helpers ----------
    def _offered_tools(self, role: str, names: tuple[str, ...] = ()) -> tuple[ToolSpec, ...]:
        allowed = self.permissions.allowed_tools(role)
        specs = [s for s in self.tools.specs() if s.name in allowed] + [REQUEST_GATE]
        return tuple(s for s in specs if not names or s.name in names)

    def _pending_call(self, run: Run) -> ToolCall:
        for call in run.steps[-1].tool_calls:
            if call.call_id == run.pending_call_id:
                return call
        raise RunNotResumable(f"waiting tool call {run.pending_call_id} not found")

    def _save(self, run: Run) -> None:
        new = run.pull_new_events()
        if new:
            self.runs.append(run.run_id, new)

    def _outcome(self, run: Run) -> RunOutcome:
        detail = ""
        if run.events and run.is_stopped:
            last = run.events[-1]
            detail = getattr(last, "detail", "") or getattr(last, "summary", "")
        return RunOutcome(
            run.run_id,
            run.status,
            run.stop_reason,
            run.pending_gate_id,
            tuple((h.name, h.location) for h in run.handoffs),
            detail,
        )
