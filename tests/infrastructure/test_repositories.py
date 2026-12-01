from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent.execution.domain.run import Run
from agent.execution.domain.values import StopReason, TokenBudget, TokenUsage, ToolCall, ToolResult
from agent.execution.infrastructure.file_run_repository import CorruptLog, FileRunRepository
from agent.governance.domain.gate import Approval, Gate, GateKind
from agent.governance.infrastructure.file_gate_repository import FileGateRepository
from agent.shared.ids import RunId, TicketId
from agent.workflow.domain.ticket import Epic, Recommendation
from agent.workflow.infrastructure.file_epic_repository import FileEpicRepository

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def sample_run() -> Run:
    run = Run.start(
        RunId("r1"),
        flow="develop-tiket/design",
        role="qa-planner",
        subject="PROJ-1",
        max_steps=5,
        budget=TokenBudget(1000, 100),
        dry_run=True,
        now=NOW,
        system="S",
        task="T",
        tools=("read_file",),
        profiles=("blind",),
        outputs=("a.md",),
    )
    call = ToolCall.of("c1", "ticket_update", {"action": "create", "title": "Bug ü"})
    run.record_step(
        text="t",
        tool_calls=(call,),
        tool_results=(ToolResult("c1", "", awaiting_gate=True),),
        usage=TokenUsage(10, 2),
        duration_ms=3,
        now=NOW,
        assistant_raw='{"x": 1}',
    )
    run.request_gate("g1", "create_bug_ticket", "bug-1", now=NOW, call_id="c1")
    run.resume("g1", approved=True, decided_by="rina", now=NOW, result=ToolResult("c1", "created GH-9"))
    run.produce_handoff("a.md", ".agent/staged/a.md", now=NOW)
    run.fail(StopReason.TOKEN_BUDGET, "over", now=NOW)
    return run


def test_event_log_round_trips_every_event_type(tmp_path: Path) -> None:
    repo = FileRunRepository(tmp_path / "runs")
    run = sample_run()
    repo.append(run.run_id, run.pull_new_events())
    loaded = repo.load(RunId("r1"))
    assert loaded == run.events
    copy = Run.replay(loaded)
    assert (copy.status, copy.stop_reason, copy.result_for("c1")) == (
        run.status,
        run.stop_reason,
        run.result_for("c1"),
    )
    assert repo.list_ids() == [RunId("r1")]


def test_log_is_append_only(tmp_path: Path) -> None:
    repo = FileRunRepository(tmp_path / "runs")
    run = sample_run()
    events = run.pull_new_events()
    repo.append(run.run_id, events[:2])
    before = repo.path(run.run_id).read_text()
    repo.append(run.run_id, events[2:])
    assert repo.path(run.run_id).read_text().startswith(before)


def test_torn_last_line_is_ignored_but_corruption_elsewhere_is_an_error(tmp_path: Path) -> None:
    repo = FileRunRepository(tmp_path / "runs")
    run = sample_run()
    events = run.pull_new_events()
    repo.append(run.run_id, events)
    p = repo.path(run.run_id)
    p.write_text(p.read_text() + '{"$t": "StepComp')  # crash mid-write
    assert repo.load(run.run_id) == events
    lines = p.read_text().split("\n")
    lines[1] = "garbage"
    p.write_text("\n".join(lines))
    with pytest.raises(CorruptLog):
        repo.load(run.run_id)


def test_unknown_run(tmp_path: Path) -> None:
    with pytest.raises(KeyError):
        FileRunRepository(tmp_path).load(RunId("nope"))


def test_gate_repository_round_trip(tmp_path: Path) -> None:
    repo = FileGateRepository(tmp_path / "gates")
    g = Gate("g1", RunId("r1"), GateKind.RETURN_TICKET, "AC2 gagal", "PROJ-1")
    repo.save(g)
    assert repo.get("g1") == g
    g.decide(Approval("rina", False, NOW, "tunggu"))
    repo.save(g)
    loaded = repo.get("g1")
    assert loaded is not None and loaded.status == g.status and loaded.approval == g.approval
    assert [x.gate_id for x in repo.all()] == ["g1"] and repo.get("g2") is None
    assert not list((tmp_path / "gates").glob(".tmp-*"))


def test_epic_repository_round_trip(tmp_path: Path) -> None:
    repo = FileEpicRepository(tmp_path / "epics")
    e = Epic("rilis-v1.2.0", "Rilis")
    t = e.add_ticket(TicketId("PROJ-1"), "ubah alamat")
    t.begin_flow("develop-tiket", 3)
    t.attempt_started("r1")
    t.pause_flow("g1")
    t.recommend(Recommendation.GAGAL)
    e.add_ticket(TicketId("PROJ-2"))
    repo.save(e)
    loaded = repo.get("rilis-v1.2.0")
    assert loaded is not None
    assert loaded.tickets == e.tickets and loaded.title == "Rilis"
    assert [x.epic_id for x in repo.all()] == ["rilis-v1.2.0"]
    with pytest.raises(ValueError):
        repo.get("../etc")
