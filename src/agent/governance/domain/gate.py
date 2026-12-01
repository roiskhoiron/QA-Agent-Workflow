"""Gate: a human decision point ("Selalu berhenti dan tanya" in rules.md). Approval is its answer."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from agent.shared.events import DomainEvent
from agent.shared.ids import RunId


class GateKind(StrEnum):
    CREATE_BUG_TICKET = "create_bug_ticket"
    RETURN_TICKET = "return_ticket"
    BUILD_MISMATCH = "build_mismatch"
    MISSING_CREDENTIALS = "missing_credentials"
    UNCLEAR_AC = "unclear_ac"
    RESOURCE_BUSY = "resource_busy"
    WRITE_APPROVAL = "write_approval"
    RETRY_EXHAUSTED = "retry_exhausted"
    READINESS_STOP = "readiness_stop"


class GateStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class GateError(Exception):
    pass


@dataclass(frozen=True)
class Approval:
    """A human's answer. `approver` names a person, never an agent role."""

    approver: str
    approved: bool
    decided_at: datetime
    note: str = ""

    def __post_init__(self) -> None:
        if not self.approver.strip():
            raise GateError("an approval needs the person who decided")
        if self.approver.startswith("qa-"):
            raise GateError(f"{self.approver} is an agent role; gates are decided by humans")


@dataclass(frozen=True)
class GateApproved(DomainEvent):
    gate_id: str
    run_id: RunId
    approver: str
    note: str


@dataclass(frozen=True)
class GateRejected(DomainEvent):
    gate_id: str
    run_id: RunId
    approver: str
    note: str


@dataclass
class Gate:
    gate_id: str
    run_id: RunId
    kind: GateKind
    reason: str
    subject: str = ""
    status: GateStatus = GateStatus.PENDING
    approval: Approval | None = None
    _new: list[DomainEvent] = field(default_factory=list, repr=False)

    def decide(self, approval: Approval) -> None:
        if self.status is not GateStatus.PENDING:
            raise GateError(f"gate {self.gate_id} is already {self.status.value}")
        self.approval = approval
        if approval.approved:
            self.status = GateStatus.APPROVED
            self._new.append(
                GateApproved(approval.decided_at, self.gate_id, self.run_id, approval.approver, approval.note)
            )
        else:
            self.status = GateStatus.REJECTED
            self._new.append(
                GateRejected(approval.decided_at, self.gate_id, self.run_id, approval.approver, approval.note)
            )

    def pull_new_events(self) -> list[DomainEvent]:
        new, self._new = self._new, []
        return new
