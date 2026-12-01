"""Epic (aggregate root) owns Tickets.

QA specs: agents work from Ready To Review, may move a ticket to In Testing, may return it to
In Progress only after a human approval, and never move it to Done; Done is a human decision.
Invariants:
- a ticket cannot be done while a gate on it is pending, and only a named human marks it done;
- a ticket cannot return to In Progress without a human approval;
- an epic accepts no new ticket after it is closed, and closes only without pending gates.
An Epic groups tickets tested together (one build/batch, or one release ticket); see docs/glossary.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from agent.shared.ids import TicketId


class TicketStatus(StrEnum):
    READY_TO_REVIEW = "ready_to_review"
    IN_TESTING = "in_testing"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class Recommendation(StrEnum):
    LOLOS = "Lolos"
    GAGAL = "Gagal"
    TERTAHAN = "Tertahan"


class TicketError(Exception):
    pass


AGENT_PREFIX = "qa-"


def _require_human(who: str, action: str) -> None:
    if not who.strip() or who.startswith(AGENT_PREFIX):
        raise TicketError(f"{action} needs a named human, got {who!r}")


@dataclass
class Ticket:
    ticket_id: TicketId
    title: str = ""
    status: TicketStatus = TicketStatus.READY_TO_REVIEW
    recommendation: Recommendation | None = None
    pending_gates: set[str] = field(default_factory=set)

    def start_testing(self) -> None:
        if self.status not in (TicketStatus.READY_TO_REVIEW, TicketStatus.IN_TESTING):
            raise TicketError(f"{self.ticket_id} is {self.status.value}; QA tests Ready To Review tickets")
        self.status = TicketStatus.IN_TESTING

    def recommend(self, recommendation: Recommendation) -> None:
        if self.status not in (TicketStatus.READY_TO_REVIEW, TicketStatus.IN_TESTING):
            raise TicketError(f"cannot recommend on a ticket that is {self.status.value}")
        self.recommendation = recommendation

    def open_gate(self, gate_id: str) -> None:
        if self.status is TicketStatus.DONE:
            raise TicketError(f"{self.ticket_id} is done")
        self.pending_gates.add(gate_id)

    def close_gate(self, gate_id: str) -> None:
        if gate_id not in self.pending_gates:
            raise TicketError(f"gate {gate_id} is not pending on {self.ticket_id}")
        self.pending_gates.discard(gate_id)

    def return_to_progress(self, approved_by: str) -> None:
        _require_human(approved_by, "returning a ticket to In Progress")
        if self.status not in (TicketStatus.READY_TO_REVIEW, TicketStatus.IN_TESTING):
            raise TicketError(f"cannot return a ticket that is {self.status.value}")
        self.status = TicketStatus.IN_PROGRESS

    def mark_done(self, approved_by: str) -> None:
        _require_human(approved_by, "Done")
        if self.pending_gates:
            raise TicketError(f"{self.ticket_id} has pending gates: {sorted(self.pending_gates)}")
        if self.status is TicketStatus.IN_PROGRESS:
            raise TicketError(f"{self.ticket_id} is back in progress; it must be tested again first")
        self.status = TicketStatus.DONE


@dataclass
class Epic:
    epic_id: str
    title: str = ""
    tickets: dict[TicketId, Ticket] = field(default_factory=dict)
    closed: bool = False

    def __post_init__(self) -> None:
        if not self.epic_id.strip():
            raise TicketError("an epic needs an id")

    def add_ticket(self, ticket_id: TicketId, title: str = "") -> Ticket:
        if self.closed:
            raise TicketError(f"epic {self.epic_id} is closed")
        if ticket_id in self.tickets:
            raise TicketError(f"{ticket_id} is already in epic {self.epic_id}")
        t = Ticket(ticket_id, title)
        self.tickets[ticket_id] = t
        return t

    def ticket(self, ticket_id: TicketId) -> Ticket:
        try:
            return self.tickets[ticket_id]
        except KeyError:
            raise TicketError(f"{ticket_id} is not in epic {self.epic_id}") from None

    @property
    def pending_gates(self) -> set[str]:
        return {g for t in self.tickets.values() for g in t.pending_gates}

    def close(self) -> None:
        if self.pending_gates:
            raise TicketError(f"epic {self.epic_id} has pending gates: {sorted(self.pending_gates)}")
        self.closed = True
