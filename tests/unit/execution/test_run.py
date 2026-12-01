from datetime import UTC, datetime

import pytest

from agent.execution.domain.events import GateRequested, RunFailed, RunStarted, StepCompleted
from agent.execution.domain.run import Run, RunInvariantError, RunStatus
from agent.execution.domain.values import StopReason, TokenBudget, TokenUsage, ToolCall, ToolResult
from agent.shared.ids import RunId

NOW = datetime(2026, 12, 1, tzinfo=UTC)
USAGE = TokenUsage(10, 5)


def new_run(max_steps: int = 3, budget: TokenBudget | None = None) -> Run:
    return Run.start(
        RunId("r1"),
        flow="develop-tiket",
        role="qa-tester",
        subject="PROJ-1",
        max_steps=max_steps,
        budget=budget or TokenBudget(10_000, 2_000),
        dry_run=True,
        now=NOW,
    )


def step(
    run: Run,
    *,
    calls: tuple[ToolCall, ...] = (),
    results: tuple[ToolResult, ...] = (),
    usage: TokenUsage = USAGE,
) -> None:
    run.record_step(text="ok", tool_calls=calls, tool_results=results, usage=usage, duration_ms=1, now=NOW)


CALL = ToolCall.of("c1", "write_file", {"path": "docs/tickets/PROJ-1/qa.md"})


def test_start_emits_run_started() -> None:
    run = new_run()
    events = run.pull_new_events()
    assert isinstance(events[0], RunStarted)
    assert run.status is RunStatus.RUNNING
    assert run.pull_new_events() == []


def test_max_steps_must_be_positive() -> None:
    with pytest.raises(RunInvariantError):
        new_run(max_steps=0)


def test_cannot_add_step_after_completed() -> None:
    run = new_run()
    run.complete("done", now=NOW)
    with pytest.raises(RunInvariantError):
        step(run)


def test_cannot_add_step_after_failed() -> None:
    run = new_run()
    run.fail(StopReason.FATAL_ERROR, "boom", now=NOW)
    with pytest.raises(RunInvariantError):
        step(run)


def test_reaching_max_steps_stops_the_run_before_the_next_step() -> None:
    run = new_run(max_steps=2)
    assert run.check_limits(now=NOW)
    step(run)
    step(run)
    assert run.status is RunStatus.RUNNING  # the last step may still complete the run
    assert not run.check_limits(now=NOW)
    assert run.status is RunStatus.FAILED
    assert run.stop_reason is StopReason.MAX_STEPS


def test_final_step_at_the_limit_can_complete() -> None:
    run = new_run(max_steps=1)
    step(run)
    run.complete("done", now=NOW)
    assert run.stop_reason is StopReason.COMPLETED


def test_never_more_than_max_steps() -> None:
    run = new_run(max_steps=1)
    step(run)
    with pytest.raises(RunInvariantError):
        step(run)


def test_exceeding_token_budget_stops_the_run() -> None:
    run = new_run(budget=TokenBudget(100, 100))
    step(run, usage=TokenUsage(101, 1))
    assert not run.check_limits(now=NOW)
    assert run.stop_reason is StopReason.TOKEN_BUDGET
    with pytest.raises(RunInvariantError):
        step(run)


def test_brief_is_kept_in_the_log() -> None:
    run = Run.start(
        RunId("r2"),
        flow="f",
        role="qa-spv",
        subject="PROJ-1",
        max_steps=1,
        budget=TokenBudget(1, 1),
        dry_run=False,
        now=NOW,
        system="sys",
        task="do",
        tools=("read_file",),
        profiles=("blind",),
        outputs=("a.md",),
    )
    copy = Run.replay(run.events)
    assert copy.started is not None
    assert (
        copy.started.system,
        copy.started.tools,
        copy.started.profiles,
        copy.started.outputs,
        copy.dry_run,
    ) == ("sys", ("read_file",), ("blind",), ("a.md",), False)


def test_every_tool_call_needs_a_result() -> None:
    run = new_run()
    with pytest.raises(RunInvariantError):
        step(run, calls=(CALL,))


def test_gate_pauses_run_and_blocks_new_steps() -> None:
    run = new_run()
    step(run, calls=(CALL,), results=(ToolResult("c1", "", awaiting_gate=True),))
    run.request_gate("g1", "write_approval", "write outside dry-run", now=NOW, call_id="c1")
    assert run.status is RunStatus.PAUSED
    assert run.stop_reason is StopReason.GATE_PENDING
    with pytest.raises(RunInvariantError):
        step(run)
    with pytest.raises(RunInvariantError):
        run.complete("no", now=NOW)


def test_gate_call_id_must_await_in_last_step() -> None:
    run = new_run()
    step(run, calls=(CALL,), results=(ToolResult("c1", "written"),))
    with pytest.raises(RunInvariantError):
        run.request_gate("g1", "write_approval", "x", now=NOW, call_id="c1")


def test_resume_only_for_the_pending_gate_with_the_waiting_result() -> None:
    run = new_run()
    step(run, calls=(CALL,), results=(ToolResult("c1", "", awaiting_gate=True),))
    run.request_gate("g1", "write_approval", "x", now=NOW, call_id="c1")
    with pytest.raises(RunInvariantError):
        run.resume("g2", approved=True, decided_by="rina", now=NOW, result=ToolResult("c1", "ok"))
    with pytest.raises(RunInvariantError):
        run.resume("g1", approved=True, decided_by="rina", now=NOW)
    with pytest.raises(RunInvariantError):
        run.resume("g1", approved=True, decided_by="", now=NOW, result=ToolResult("c1", "ok"))
    run.resume("g1", approved=True, decided_by="rina", now=NOW, result=ToolResult("c1", "written"))
    assert run.status is RunStatus.RUNNING
    assert run.result_for("c1") == ToolResult("c1", "written")


def test_cannot_resume_a_running_run() -> None:
    with pytest.raises(RunInvariantError):
        new_run().resume("g1", approved=True, decided_by="rina", now=NOW)


def test_no_handoff_after_stop() -> None:
    run = new_run()
    run.complete("done", now=NOW)
    with pytest.raises(RunInvariantError):
        run.produce_handoff("qa.md", "docs/tickets/PROJ-1/qa.md", now=NOW)


def test_completed_and_gate_pending_are_not_failures() -> None:
    run = new_run()
    for reason in (StopReason.COMPLETED, StopReason.GATE_PENDING):
        with pytest.raises(RunInvariantError):
            run.fail(reason, "x", now=NOW)


def test_cannot_stop_twice() -> None:
    run = new_run()
    run.fail(StopReason.POLICY_DENIED, "denied", now=NOW)
    with pytest.raises(RunInvariantError):
        run.fail(StopReason.FATAL_ERROR, "again", now=NOW)


def test_replay_rebuilds_the_same_state() -> None:
    run = new_run()
    step(run, calls=(CALL,), results=(ToolResult("c1", "", awaiting_gate=True),))
    run.request_gate("g1", "write_approval", "x", now=NOW, call_id="c1")
    run.resume(
        "g1", approved=False, decided_by="rina", now=NOW, result=ToolResult("c1", "rejected", denied=True)
    )
    run.produce_handoff("qa.md", "docs/tickets/PROJ-1/qa.md", now=NOW)
    run.complete("done", now=NOW)
    copy = Run.replay(run.events)
    assert (copy.status, copy.steps, copy.usage, copy.handoffs, copy.decisions) == (
        run.status,
        run.steps,
        run.usage,
        run.handoffs,
        run.decisions,
    )
    assert copy.pull_new_events() == []


def test_replay_needs_run_started_first() -> None:
    run = new_run()
    step(run)
    with pytest.raises(RunInvariantError):
        Run.replay([e for e in run.events if not isinstance(e, RunStarted)])


def test_value_objects_are_immutable_and_validated() -> None:
    with pytest.raises(AttributeError):
        CALL.tool_name = "x"  # type: ignore[misc]
    args = CALL.arguments
    args["path"] = "/etc/passwd"
    assert CALL.arguments["path"] == "docs/tickets/PROJ-1/qa.md"
    with pytest.raises(ValueError):
        ToolCall("c", "t", "[1]")
    with pytest.raises(ValueError):
        TokenBudget(0, 1)
    with pytest.raises(ValueError):
        TokenUsage(-1, 0)
    with pytest.raises(ValueError):
        RunId("../x")


def test_events_carry_step_data() -> None:
    run = new_run()
    step(run, calls=(CALL,), results=(ToolResult("c1", "ok"),))
    kinds = [type(e) for e in run.events]
    assert kinds == [RunStarted, StepCompleted]
    run.request_gate("g", "unclear_ac", "AC2 kabur", now=NOW)
    run.resume("g", approved=False, decided_by="rina", now=NOW)
    run.fail(StopReason.FATAL_ERROR, "x", now=NOW)
    assert [type(e).__name__ for e in run.events][-1] == RunFailed.__name__
    assert any(isinstance(e, GateRequested) for e in run.events)
