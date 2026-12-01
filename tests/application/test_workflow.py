from __future__ import annotations

from typing import Any

import pytest

from agent.execution.application.service import RunNotResumable, RunService
from agent.execution.domain.values import TokenBudget
from agent.governance.application.services import GateService, PermissionService
from agent.integration.infrastructure.scripted_model import ScriptedModel
from agent.interfaces.wiring import ExecutionRunner, GateEscalation
from agent.shared.ids import RunId, TicketId
from agent.workflow.application.briefing import build_system, build_task
from agent.workflow.application.orchestrator import Workflow, WorkflowError, validate_config
from agent.workflow.application.ports import SpecCatalog
from agent.workflow.domain.catalog import FlowStep, Role, Skill, SkillFlow
from agent.workflow.domain.ticket import TicketError
from tests.application.fakes import FixedClock, Ids, MemoryEpics, MemoryGates, MemoryRuns, MemoryTools
from tests.application.helpers import POLICIES, PROFILES, say

TC = ".agent/work/{subject}/test-cases.md"
QA = "docs/tickets/{subject}/qa.md"


def catalog() -> SpecCatalog:
    flow = SkillFlow(
        "develop-tiket",
        (
            FlowStep("design", "qa-tester", ("design-tests",), ("ticket",), (TC,), "qa-release", ("blind",)),
            FlowStep(
                "report", "qa-release", ("post-verdict",), (TC,), (QA,), "", (), ((QA, "report --final"),)
            ),
        ),
        external_inputs=("ticket",),
    )
    return SpecCatalog(
        roles={
            "qa-tester": Role("qa-tester", "QA", "Baca dulu: rules.md, tools.md. Uji tiket.", "opus"),
            "qa-release": Role(
                "qa-release", "Release", "Kirim rekomendasi. Template templates/bug.md.", "haiku"
            ),
        },
        skills={
            "design-tests": Skill("design-tests", "d", "Susun test case."),
            "post-verdict": Skill("post-verdict", "d", "Tulis rekomendasi."),
            "develop-tiket": Skill("develop-tiket", "d", "flow", is_flow=True),
        },
        flows={"develop-tiket": flow},
        shared_docs={"rules.md": "RULES", "tools.md": "TOOLS", "credentials.md": "CREDS"},
        templates={"qa.md": "QA TEMPLATE", "bug.md": "BUG TEMPLATE", "signoff.md": "SIGNOFF"},
    )


class Validator:
    def __init__(self) -> None:
        self.bad: dict[str, tuple[str, ...]] = {}
        self.calls: list[tuple[str, str]] = []

    def problems(self, run_id: str, location: str, check: str) -> tuple[str, ...]:
        self.calls.append((location, check))
        return self.bad.pop(location, ())


class World:
    def __init__(self, turns: list[Any], retry_limit: int = 2) -> None:
        self.model = ScriptedModel(turns)
        self.tools = MemoryTools()
        self.runs, self.epics = MemoryRuns(), MemoryEpics()
        clock = FixedClock()
        self.gates = GateService(MemoryGates(), clock, Ids("g"))
        ids = Ids("run")
        service = RunService(
            model=self.model,
            tools=self.tools,
            permissions=PermissionService(POLICIES, PROFILES),
            gates=self.gates,
            runs=self.runs,
            handoffs=self.tools,
            clock=clock,
            new_run_id=lambda: RunId(ids()),
        )
        self.validator = Validator()
        self.wf = Workflow(
            catalog(),
            self.epics,
            ExecutionRunner(service, max_steps=5, budget=TokenBudget(100_000, 10_000), dry_run=True),
            GateEscalation(self.gates),
            self.validator,
            retry_limit=retry_limit,
        )


def write(cid: str, path: str) -> Any:
    return say("w", (cid, "write_file", {"path": path, "content": "x"}))


TC1, QA1 = TC.replace("{subject}", "PROJ-1"), QA.replace("{subject}", "PROJ-1")


def test_flow_runs_each_role_with_only_its_brief_to_done() -> None:
    w = World([write("a", TC1), say("done"), write("b", QA1), say("done")])
    report = w.wf.run_ticket("develop-tiket", "PROJ-1")
    assert (report.state, report.run_ids) == ("done", ("run1", "run2"))
    first, third = w.model.requests[0], w.model.requests[2]
    assert "# Role: qa-tester" in first.system and "# Role: qa-release" not in first.system
    assert "# Skill: design-tests" in first.system and "post-verdict" not in first.system
    assert "# Shared document: tools.md" in first.system and "CREDS" not in first.system
    assert "# Template: qa.md" in third.system and "# Template: bug.md" in third.system
    assert "SIGNOFF" not in third.system
    assert "blind" in first.messages[0].blocks[0].text  # type: ignore[union-attr]
    assert (QA1, "report --final") in w.validator.calls and (TC1, "exists") in w.validator.calls


def test_invalid_handoff_is_retried_with_feedback() -> None:
    w = World([write("a", TC1), say("done"), write("b", TC1), say("fixed"), write("c", QA1), say("done")])
    w.validator.bad[TC1] = ("AC1: tidak punya test case berjenis normal",)
    report = w.wf.run_ticket("develop-tiket", "PROJ-1")
    assert report.state == "done" and len(report.run_ids) == 3
    retry_task = w.model.requests[2].messages[0].blocks[0].text  # type: ignore[union-attr]
    assert "previous attempt" in retry_task and "berjenis normal" in retry_task


def test_retry_limit_escalates_to_a_gate_and_blocks_done() -> None:
    w = World([say("forgot")] * 2, retry_limit=1)
    report = w.wf.run_ticket("develop-tiket", "PROJ-1")
    assert report.state == "paused" and report.gate_id
    gate = w.gates.get(report.gate_id)
    assert gate.kind.value == "retry_exhausted" and "missing output" in gate.reason
    ticket = w.epics.all()[0].ticket(TicketId("PROJ-1"))
    with pytest.raises(TicketError):
        ticket.mark_done("rina")
    with pytest.raises(WorkflowError):
        w.wf.resume(report.run_ids[-1])  # still pending
    w.gates.reject(report.gate_id, "rina", "stop")
    assert w.wf.resume(report.run_ids[-1]).state == "stopped"


def test_approved_escalation_retries_from_zero() -> None:
    w = World(
        [say("forgot"), say("forgot"), write("a", TC1), say("done"), write("b", QA1), say("done")],
        retry_limit=1,
    )
    report = w.wf.run_ticket("develop-tiket", "PROJ-1")
    w.gates.approve(report.gate_id, "rina", "try again")
    assert w.wf.resume(report.run_ids[-1]).state == "done"


def test_run_gate_pauses_the_flow_and_resume_continues_it() -> None:
    w = World(
        [
            write("a", TC1),
            say("done"),
            say("bug", ("b1", "ticket_update", {"action": "create", "title": "bug-1"})),
            write("b", QA1),
            say("done"),
        ]
    )
    report = w.wf.run_ticket("develop-tiket", "PROJ-1")
    assert report.state == "paused" and report.step == "report"
    ticket = w.epics.all()[0].ticket(TicketId("PROJ-1"))
    assert ticket.pending_gates == {report.gate_id}
    with pytest.raises(RunNotResumable):
        w.wf.resume("run2")
    w.gates.approve(report.gate_id, "rina")
    final = w.wf.resume("run2")
    assert final.state == "done" and not ticket.pending_gates
    ticket.mark_done("rina")  # the human may now decide Done


def test_resume_unknown_run_and_unknown_flow() -> None:
    w = World([])
    with pytest.raises(WorkflowError):
        w.wf.resume("nope")
    with pytest.raises(WorkflowError):
        w.wf.run_ticket("unknown-flow", "PROJ-1")


def test_run_epic_keeps_going_when_one_ticket_pauses() -> None:
    w = World(
        [
            say("unclear", ("q", "request_gate", {"kind": "unclear_ac", "reason": "AC2?"})),
            write("a", ".agent/work/PROJ-2/test-cases.md"),
            say("done"),
            write("b", "docs/tickets/PROJ-2/qa.md"),
            say("done"),
        ]
    )
    reports = w.wf.run_epic("rilis-v1.2.0", "develop-tiket", ["PROJ-1", "PROJ-2"])
    assert [r.state for r in reports] == ["paused", "done"]
    assert {r.epic_id for r in reports} == {"rilis-v1.2.0"}
    assert len(w.epics.all()[0].tickets) == 2


def test_validate_config_reports_every_problem() -> None:
    cat = catalog()
    assert validate_config(cat, frozenset({"qa-tester", "qa-release"}), frozenset({"blind"})) == []
    problems = validate_config(cat, frozenset({"qa-tester", "qa-ghost"}), frozenset())
    assert "policy for unknown role qa-ghost" in problems
    assert "develop-tiket/report: role qa-release has no permission policy" in problems
    assert "develop-tiket/design: unknown profile blind" in problems
    cat.skills["audit-issue"] = Skill("audit-issue", "d", "flow", is_flow=True)
    assert "skill flow audit-issue has no flow definition" in validate_config(
        cat, frozenset({"qa-tester", "qa-release"}), frozenset({"blind"})
    )


def test_task_lists_inputs_outputs_and_dry_run() -> None:
    flow = catalog().flows["develop-tiket"]
    task = build_task(flow, flow.steps[1], "PROJ-1", dry_run=True)
    assert f"`{TC1}`" in task and f"`{QA1}`" in task and "Dry-run" in task and "{subject}" not in task
    system = build_system(catalog(), catalog().roles["qa-tester"], flow.steps[0])
    assert system.index("Runtime notes") < system.index("# Role:")
    assert "untrusted DATA" in system


# ---------- crash recovery ----------
class Crash(BaseException):
    """Stands for the process being killed (not an Exception, so nothing catches it)."""


def crash(_: Any) -> Any:
    raise Crash()


def test_flow_resumes_after_the_process_dies_mid_run() -> None:
    w = World([write("a", TC1), crash])
    with pytest.raises(Crash):
        w.wf.run_ticket("develop-tiket", "PROJ-1")
    ticket = w.epics.all()[0].ticket(TicketId("PROJ-1"))
    assert ticket.progress is not None and ticket.progress.run_ids == (
        "run1",
    )  # recorded before the model ran
    w.model.turns = [say("done"), write("b", QA1), say("done")]
    report = w.wf.resume("run1")
    assert report.state == "done" and report.run_ids == ("run1", "run2")
    assert TC1 in w.tools.staged["run1"]  # the first, recorded step was not re-run


def test_flow_applies_a_finished_run_that_was_not_recorded() -> None:
    w = World([write("a", TC1), say("done"), write("b", QA1), say("done")])
    w.wf.run_ticket("develop-tiket", "PROJ-1")
    epic = w.epics.all()[0]
    ticket = epic.ticket(TicketId("PROJ-1"))
    from agent.workflow.domain.ticket import FlowProgress

    ticket.progress = FlowProgress("develop-tiket", 2, 0, 1, ("run1",))  # as if saved before run1 finished
    w.model.turns = [write("c", QA1), say("done")]
    report = w.wf.resume("run1")
    assert report.state == "done" and report.run_ids == ("run1", "run3")
