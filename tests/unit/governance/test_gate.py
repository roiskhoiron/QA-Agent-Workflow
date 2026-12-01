from datetime import UTC, datetime

import pytest

from agent.governance.domain.gate import (
    Approval,
    Gate,
    GateApproved,
    GateError,
    GateKind,
    GateRejected,
    GateStatus,
)
from agent.shared.ids import RunId

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def gate() -> Gate:
    return Gate("g1", RunId("r1"), GateKind.CREATE_BUG_TICKET, "bug-1 S2", subject="PROJ-1")


def test_approve_emits_gate_approved() -> None:
    g = gate()
    g.decide(Approval("rina", True, NOW, "ok"))
    assert g.status is GateStatus.APPROVED
    events = g.pull_new_events()
    assert len(events) == 1 and isinstance(events[0], GateApproved)
    assert g.pull_new_events() == []


def test_reject_emits_gate_rejected() -> None:
    g = gate()
    g.decide(Approval("rina", False, NOW))
    assert g.status is GateStatus.REJECTED
    assert isinstance(g.pull_new_events()[0], GateRejected)


def test_gate_is_decided_once() -> None:
    g = gate()
    g.decide(Approval("rina", True, NOW))
    with pytest.raises(GateError):
        g.decide(Approval("rina", False, NOW))


@pytest.mark.parametrize("approver", ["", "   ", "qa-spv", "qa-release"])
def test_only_a_named_human_can_approve(approver: str) -> None:
    with pytest.raises(GateError):
        Approval(approver, True, NOW)
