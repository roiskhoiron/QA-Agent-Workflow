import pytest

from agent.execution.application.ports import ToolTarget
from agent.governance.application.services import GateNotFound, GateService, PermissionService
from agent.governance.domain.gate import GateError
from agent.shared.ids import RunId
from tests.application.fakes import FixedClock, Ids, MemoryGates
from tests.application.helpers import POLICIES, PROFILES


def test_unknown_role_and_profile_are_denied() -> None:
    svc = PermissionService(POLICIES, PROFILES)
    assert svc.check("qa-ghost", ToolTarget("read_file", path="a"), ()).verdict == "deny"
    assert svc.check("qa-tester", ToolTarget("read_file", path="a"), ("bogus",)).verdict == "deny"
    assert svc.allowed_tools("qa-ghost") == frozenset()


def test_mutating_command_is_classified_by_the_policy() -> None:
    svc = PermissionService(POLICIES, PROFILES)
    push = ToolTarget("run_command", argv=("git", "push", "origin", "qa/PROJ-1"))
    assert svc.check("qa-tester", push, ()).verdict == "allow"
    assert svc.check("qa-tester", push, ("audit",)).verdict == "deny"


def test_gate_lifecycle_through_the_service() -> None:
    svc = GateService(MemoryGates(), FixedClock(), Ids("g"))
    gid = svc.open_gate(RunId("r1"), "create_bug_ticket", "bug-1 S2", "PROJ-1")
    assert svc.decision(gid) is None and [g.gate_id for g in svc.pending()] == [gid]
    events = svc.approve(gid, "rina", "ok")
    assert type(events[0]).__name__ == "GateApproved"
    d = svc.decision(gid)
    assert d is not None and (d.approved, d.decided_by, d.note) == (True, "rina", "ok")
    assert svc.pending() == []
    with pytest.raises(GateError):
        svc.reject(gid, "rina")
    with pytest.raises(GateNotFound):
        svc.approve("nope", "rina")
    with pytest.raises(ValueError):
        svc.open_gate(RunId("r1"), "merge_pr", "x", "PROJ-1")
