import pytest

from agent.shared.ids import TicketId
from agent.workflow.domain.ticket import Epic, Recommendation, Ticket, TicketError, TicketStatus

T1 = TicketId("PROJ-1")


def ticket() -> Ticket:
    return Ticket(T1, "ubah alamat")


def test_qa_starts_testing_from_ready_to_review() -> None:
    t = ticket()
    t.start_testing()
    assert t.status is TicketStatus.IN_TESTING


def test_cannot_start_testing_a_ticket_in_progress_or_done() -> None:
    for status in (TicketStatus.IN_PROGRESS, TicketStatus.DONE):
        t = ticket()
        t.status = status
        with pytest.raises(TicketError):
            t.start_testing()


def test_ticket_cannot_be_done_while_a_gate_is_pending() -> None:
    t = ticket()
    t.open_gate("g1")
    with pytest.raises(TicketError):
        t.mark_done("rina")
    t.close_gate("g1")
    t.mark_done("rina")
    assert t.status is TicketStatus.DONE


@pytest.mark.parametrize("who", ["", "  ", "qa-release", "qa-spv"])
def test_only_a_named_human_marks_done(who: str) -> None:
    with pytest.raises(TicketError):
        ticket().mark_done(who)


@pytest.mark.parametrize("who", ["", "qa-release"])
def test_return_to_in_progress_needs_a_human(who: str) -> None:
    with pytest.raises(TicketError):
        ticket().return_to_progress(who)


def test_returned_ticket_cannot_be_done_or_recommended_until_retested() -> None:
    t = ticket()
    t.return_to_progress("rina")
    assert t.status is TicketStatus.IN_PROGRESS
    with pytest.raises(TicketError):
        t.mark_done("rina")
    with pytest.raises(TicketError):
        t.recommend(Recommendation.LOLOS)


def test_no_gate_on_a_done_ticket_and_unknown_gate_cannot_close() -> None:
    t = ticket()
    with pytest.raises(TicketError):
        t.close_gate("nope")
    t.mark_done("rina")
    with pytest.raises(TicketError):
        t.open_gate("g1")


def test_recommendation_values_follow_the_specs() -> None:
    assert [r.value for r in Recommendation] == ["Lolos", "Gagal", "Tertahan"]


def test_epic_owns_tickets_without_duplicates() -> None:
    e = Epic("rilis-v1.2.0")
    e.add_ticket(T1)
    with pytest.raises(TicketError):
        e.add_ticket(T1)
    assert e.ticket(T1).ticket_id == T1
    with pytest.raises(TicketError):
        e.ticket(TicketId("PROJ-9"))


def test_epic_closes_only_without_pending_gates_and_then_accepts_nothing() -> None:
    e = Epic("rilis-v1.2.0")
    e.add_ticket(T1).open_gate("g1")
    with pytest.raises(TicketError):
        e.close()
    e.ticket(T1).close_gate("g1")
    e.close()
    with pytest.raises(TicketError):
        e.add_ticket(TicketId("PROJ-2"))


def test_epic_needs_an_id() -> None:
    with pytest.raises(TicketError):
        Epic(" ")


def test_ticket_id_is_validated() -> None:
    for bad in ("", "a b", "../x", "x/y"):
        with pytest.raises(ValueError):
            TicketId(bad)


# ---------- flow progress ----------
from agent.workflow.domain.ticket import FlowState  # noqa: E402


def state_of(t: Ticket) -> FlowState:
    assert t.progress is not None
    return t.progress.state


def test_flow_progress_advances_and_finishes() -> None:
    t = ticket()
    t.begin_flow("develop-tiket", 2)
    t.attempt_started("r1")
    t.step_passed()
    assert t.progress is not None and t.progress.step_index == 1 and t.progress.attempts == 0
    t.attempt_started("r2")
    t.step_failed("qa.md invalid")
    t.attempt_started("r3")
    assert t.progress.attempts == 2 and t.progress.current_run == "r3" and t.progress.note == "qa.md invalid"
    t.step_passed()
    assert t.progress.state is FlowState.DONE and t.progress.run_ids == ("r1", "r2", "r3")


def test_one_running_flow_at_a_time() -> None:
    t = ticket()
    t.begin_flow("develop-tiket", 2)
    with pytest.raises(TicketError):
        t.begin_flow("rilis-tiket", 2)
    with pytest.raises(TicketError):
        Ticket(T1).begin_flow("x", 0)


def test_flow_cannot_start_on_done_or_returned_ticket() -> None:
    t = ticket()
    t.return_to_progress("rina")
    with pytest.raises(TicketError):
        t.begin_flow("develop-tiket", 1)


def test_pause_opens_a_gate_and_blocks_done_until_resumed() -> None:
    t = ticket()
    t.begin_flow("develop-tiket", 2)
    t.attempt_started("r1")
    t.pause_flow("g1")
    assert t.progress is not None and t.progress.state is FlowState.PAUSED
    with pytest.raises(TicketError):
        t.attempt_started("r2")
    with pytest.raises(TicketError):
        t.mark_done("rina")
    with pytest.raises(TicketError):
        t.resume_flow("other")
    t.resume_flow("g1", reset_attempts=True)
    assert state_of(t) is FlowState.RUNNING and t.progress.attempts == 0 and not t.pending_gates


def test_rejected_escalation_stops_the_flow() -> None:
    t = ticket()
    t.begin_flow("develop-tiket", 2)
    t.attempt_started("r1")
    t.pause_flow("g1")
    t.stop_flow("g1", "rejected by rina")
    assert t.progress is not None and t.progress.state is FlowState.STOPPED
    with pytest.raises(TicketError):
        t.step_passed()
    t.begin_flow("develop-tiket", 2)  # a new flow may start after a stop
