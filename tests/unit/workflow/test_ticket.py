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
