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

from dataclasses import dataclass, field, replace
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


class FlowState(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"  # a gate is pending
    DONE = "done"
    STOPPED = "stopped"  # a human rejected the escalation


@dataclass(frozen=True)
class FlowProgress:
    """Where a ticket is in its current flow. Owned by the Ticket."""

    flow: str
    total_steps: int
    step_index: int = 0
    attempts: int = 0  # attempts at the current step
    run_ids: tuple[str, ...] = ()
    state: FlowState = FlowState.RUNNING
    gate_id: str = ""
    note: str = ""

    @property
    def current_run(self) -> str:
        return self.run_ids[-1] if self.run_ids else ""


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
    progress: FlowProgress | None = None

    # ---------- flow progress ----------
    def begin_flow(self, flow: str, total_steps: int) -> None:
        if self.status in (TicketStatus.DONE, TicketStatus.IN_PROGRESS):
            raise TicketError(f"{self.ticket_id} is {self.status.value}; QA flows start from Ready To Review")
        if self.progress and self.progress.state in (FlowState.RUNNING, FlowState.PAUSED):
            raise TicketError(f"{self.ticket_id} is still in flow {self.progress.flow}")
        if total_steps <= 0:
            raise TicketError("a flow needs steps")
        self.progress = FlowProgress(flow, total_steps)

    def attempt_started(self, run_id: str) -> None:
        p = self._running_progress()
        self.progress = replace(p, attempts=p.attempts + 1, run_ids=(*p.run_ids, run_id))

    def step_passed(self) -> None:
        p = self._running_progress()
        nxt = p.step_index + 1
        state = FlowState.DONE if nxt >= p.total_steps else FlowState.RUNNING
        self.progress = replace(p, step_index=nxt, attempts=0, state=state, note="")

    def step_failed(self, note: str) -> None:
        self.progress = replace(self._running_progress(), note=note)

    def pause_flow(self, gate_id: str) -> None:
        p = self._running_progress()
        self.open_gate(gate_id)
        self.progress = replace(p, state=FlowState.PAUSED, gate_id=gate_id)

    def resume_flow(self, gate_id: str, *, reset_attempts: bool = False) -> None:
        p = self.progress
        if p is None or p.state is not FlowState.PAUSED or p.gate_id != gate_id:
            raise TicketError(f"{self.ticket_id} is not paused on gate {gate_id}")
        self.close_gate(gate_id)
        self.progress = replace(
            p, state=FlowState.RUNNING, gate_id="", attempts=0 if reset_attempts else p.attempts
        )

    def stop_flow(self, gate_id: str, note: str) -> None:
        p = self.progress
        if p is None or p.state is not FlowState.PAUSED or p.gate_id != gate_id:
            raise TicketError(f"{self.ticket_id} is not paused on gate {gate_id}")
        self.close_gate(gate_id)
        self.progress = replace(p, state=FlowState.STOPPED, gate_id="", note=note)

    def _running_progress(self) -> FlowProgress:
        if self.progress is None or self.progress.state is not FlowState.RUNNING:
            raise TicketError(f"{self.ticket_id} has no running flow")
        return self.progress

    # ---------- status ----------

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
