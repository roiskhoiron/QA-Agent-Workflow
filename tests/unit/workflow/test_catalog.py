import pytest

from agent.workflow.domain.catalog import FlowStep, Role, Skill, SkillFlow
from agent.workflow.domain.handoff import Handoff, HandoffError, HandoffStatus


def flow() -> SkillFlow:
    return SkillFlow(
        "develop-tiket",
        (
            FlowStep("gate", "qa-spv", ("gate-validation",), ("ticket",), ("gerbang.md",), "qa-planner"),
            FlowStep(
                "design", "qa-planner", ("design-tests",), ("gerbang.md",), ("test-cases.md",), "qa-tester"
            ),
            FlowStep("execute", "qa-tester", ("run-flow",), ("test-cases.md",), ("qa.md",), "qa-reviewer"),
        ),
        external_inputs=("ticket",),
    )


def test_flow_navigation() -> None:
    f = flow()
    assert f.step("design").role == "qa-planner"
    nxt = f.after("design")
    assert nxt is not None and nxt.name == "execute"
    assert f.after("execute") is None
    with pytest.raises(KeyError):
        f.step("nope")


def test_flow_inputs_must_be_produced_earlier() -> None:
    with pytest.raises(ValueError, match="inputs not produced earlier"):
        SkillFlow("x", (FlowStep("a", "qa-spv", ("s",), inputs=("qa.md",)),))


def test_flow_needs_steps_unique_names_and_skills() -> None:
    with pytest.raises(ValueError):
        SkillFlow("x", ())
    with pytest.raises(ValueError):
        SkillFlow("x", (FlowStep("a", "qa-spv", ("s",)), FlowStep("a", "qa-spv", ("s",))))
    with pytest.raises(ValueError):
        FlowStep("a", "qa-spv", ())


def test_flow_problems_name_unknown_roles_and_skills() -> None:
    problems = flow().problems(
        frozenset({"qa-spv", "qa-planner"}), frozenset({"gate-validation", "run-flow"})
    )
    assert "develop-tiket/design: unknown skill design-tests" in problems
    assert "develop-tiket/execute: unknown role qa-tester" in problems
    assert "develop-tiket/design: unknown next role qa-tester" in problems
    assert (
        flow().problems(
            frozenset({"qa-spv", "qa-planner", "qa-tester", "qa-reviewer"}),
            frozenset({"gate-validation", "design-tests", "run-flow"}),
        )
        == []
    )


def test_role_and_skill_validation() -> None:
    with pytest.raises(ValueError):
        Role("spv", "d", "do things")
    with pytest.raises(ValueError):
        Role("qa-spv", "d", "  ")
    with pytest.raises(ValueError):
        Skill("", "d", "x")
    assert Role("qa-spv", "d", "x", model_alias="opus").model_alias == "opus"


def test_handoff_lifecycle() -> None:
    h = Handoff("qa.md", "execute", "qa-tester", "qa-reviewer", ("test-cases.md",), ("qa.md",))
    with pytest.raises(HandoffError):
        h.validated(())
    with pytest.raises(HandoffError):
        h.produced("")
    p = h.produced("docs/tickets/PROJ-1/qa.md")
    assert p.status is HandoffStatus.PRODUCED and h.status is HandoffStatus.EXPECTED
    with pytest.raises(HandoffError):
        p.produced("again")
    bad = p.validated(("AC1: tidak punya test case berjenis normal",))
    assert bad.status is HandoffStatus.INVALID and not bad.usable
    good = p.validated(())
    assert good.usable and good.next_role == "qa-reviewer"


def test_step_checks_must_name_its_outputs() -> None:
    s = FlowStep("execute", "qa-tester", ("run-flow",), outputs=("qa.md",), checks=(("qa.md", "report"),))
    assert s.check_for("qa.md") == "report" and s.check_for("other.md") == "exists"
    with pytest.raises(ValueError):
        FlowStep("x", "qa-tester", ("run-flow",), outputs=("a.md",), checks=(("b.md", "report"),))
