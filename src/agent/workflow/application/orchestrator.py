"""Use cases RunTicket, RunEpic, ResumeRun (flow level), and ValidateConfig.

Epic → tickets → role dispatch following the skill flow. Each step runs one role with only its brief.
Failure policy: a step that fails or produces invalid handoffs is retried with feedback up to
`retry_limit` times, then escalated to a human gate (`retry_exhausted`).
"""

from __future__ import annotations

from dataclasses import dataclass

from agent.shared.ids import TicketId
from agent.workflow.application.briefing import build_system, build_task, outputs_for
from agent.workflow.application.ports import (
    EpicRepository,
    EscalationPort,
    HandoffValidatorPort,
    RunnerPort,
    SpecCatalog,
    StepOutcome,
    StepRequest,
)
from agent.workflow.domain.catalog import SkillFlow
from agent.workflow.domain.ticket import Epic, FlowState, Ticket


class WorkflowError(Exception):
    pass


@dataclass(frozen=True)
class FlowReport:
    epic_id: str
    subject: str
    flow: str
    state: str
    step: str
    gate_id: str
    run_ids: tuple[str, ...]
    note: str


class Workflow:
    def __init__(
        self,
        catalog: SpecCatalog,
        epics: EpicRepository,
        runner: RunnerPort,
        escalation: EscalationPort,
        validator: HandoffValidatorPort,
        *,
        retry_limit: int = 2,
        dry_run: bool = True,
    ) -> None:
        self.catalog, self.epics, self.runner = catalog, epics, runner
        self.escalation, self.validator = escalation, validator
        self.retry_limit, self.dry_run = retry_limit, dry_run

    # ---------- use cases ----------
    def run_ticket(self, flow_name: str, ticket_id: str, epic_id: str | None = None) -> FlowReport:
        """RunTicket: start a flow for one ticket, inside an epic (a single-ticket epic by default)."""
        flow = self._flow(flow_name)
        tid = TicketId(ticket_id)
        epic = self._epic(epic_id or f"ticket-{tid}")
        ticket = epic.tickets.get(tid) or epic.add_ticket(tid)
        ticket.begin_flow(flow.name, len(flow.steps))
        self.epics.save(epic)
        return self._advance(epic, ticket)

    def run_epic(self, epic_id: str, flow_name: str, ticket_ids: list[str]) -> list[FlowReport]:
        """RunEpic: run the flow per ticket in turn; a paused or stopped ticket does not stop the others."""
        epic = self._epic(epic_id)
        for t in ticket_ids:
            if TicketId(t) not in epic.tickets:
                epic.add_ticket(TicketId(t))
        self.epics.save(epic)
        return [self.run_ticket(flow_name, t, epic_id) for t in ticket_ids]

    def resume(self, run_id: str) -> FlowReport:
        """ResumeRun: continue the flow whose current run is `run_id`, after its gate was decided,
        or after the process stopped mid-flow (the run is resumed, or its finished outcome is applied)."""
        epic, ticket = self._find_by_run(run_id)
        p = ticket.progress
        assert p is not None
        if p.state is FlowState.RUNNING:
            state = self.runner.state(run_id)
            outcome = self.runner.resume(run_id) if state == "running" else self.runner.outcome(run_id)
            self._handle(ticket, outcome)
            self.epics.save(epic)
            return self._advance(epic, ticket)
        if p.state is not FlowState.PAUSED:
            raise WorkflowError(f"{ticket.ticket_id} is {p.state.value}, not waiting for a gate")
        if self.runner.state(run_id) == "paused":
            outcome = self.runner.resume(run_id)  # raises if the gate is still pending
            ticket.resume_flow(p.gate_id)
            self._handle(ticket, outcome)
        else:
            decision = self.escalation.decision_of(p.gate_id)
            if decision is None:
                raise WorkflowError(f"gate {p.gate_id} is still pending; approve or reject it first")
            if decision:
                ticket.resume_flow(p.gate_id, reset_attempts=True)
            else:
                ticket.stop_flow(p.gate_id, "escalation rejected by a human")
        self.epics.save(epic)
        return self._advance(epic, ticket)

    def report(self, epic: Epic, ticket: Ticket) -> FlowReport:
        p = ticket.progress
        assert p is not None
        flow = self._flow(p.flow)
        step = flow.steps[p.step_index].name if p.step_index < len(flow.steps) else "-"
        return FlowReport(
            epic.epic_id, str(ticket.ticket_id), p.flow, p.state.value, step, p.gate_id, p.run_ids, p.note
        )

    # ---------- orchestration ----------
    def _advance(self, epic: Epic, ticket: Ticket) -> FlowReport:
        p = ticket.progress
        assert p is not None
        flow = self._flow(p.flow)
        while p.state is FlowState.RUNNING and p.step_index < len(flow.steps):
            if p.attempts >= 1 + self.retry_limit:
                reason = f"step {flow.steps[p.step_index].name} failed {p.attempts} times: {p.note}"
                gate = self.escalation.open_gate(
                    p.current_run, "retry_exhausted", reason, str(ticket.ticket_id)
                )
                ticket.pause_flow(gate)
            else:
                step = flow.steps[p.step_index]
                role = self.catalog.roles[step.role]
                subject = str(ticket.ticket_id)
                run_id = self.runner.prepare(
                    StepRequest(
                        flow.name,
                        step.name,
                        role.name,
                        subject,
                        build_system(self.catalog, role, step),
                        build_task(flow, step, subject, dry_run=self.dry_run, feedback=p.note),
                        step.profiles,
                        outputs_for(step, subject),
                    )
                )
                ticket.attempt_started(run_id)
                self.epics.save(epic)  # the ticket knows its run before the model is called
                self._handle(ticket, self.runner.drive(run_id))
            self.epics.save(epic)
            p = ticket.progress
            assert p is not None
        return self.report(epic, ticket)

    def _handle(self, ticket: Ticket, outcome: StepOutcome) -> None:
        if outcome.state == "paused":
            assert outcome.gate_id
            ticket.pause_flow(outcome.gate_id)
            return
        if outcome.state != "completed":
            ticket.step_failed(f"run {outcome.run_id} stopped: {outcome.detail}")
            return
        p = ticket.progress
        assert p is not None
        step = self._flow(p.flow).steps[p.step_index]
        produced = dict(outcome.handoffs)
        problems: list[str] = []
        for name in outputs_for(step, str(ticket.ticket_id)):
            location = produced.get(name)
            if location is None:
                problems.append(f"missing output {name}")
                continue
            template_name = name.replace(str(ticket.ticket_id), "{subject}")
            problems += [
                f"{name}: {x}"
                for x in self.validator.problems(outcome.run_id, location, step.check_for(template_name))
            ]
        if problems:
            ticket.step_failed("\n".join(problems))
        else:
            ticket.step_passed()

    # ---------- lookups ----------
    def _flow(self, name: str) -> SkillFlow:
        try:
            return self.catalog.flows[name]
        except KeyError:
            raise WorkflowError(f"unknown flow {name}; known: {sorted(self.catalog.flows)}") from None

    def _epic(self, epic_id: str) -> Epic:
        return self.epics.get(epic_id) or Epic(epic_id)

    def _find_by_run(self, run_id: str) -> tuple[Epic, Ticket]:
        for epic in self.epics.all():
            for t in epic.tickets.values():
                if t.progress and t.progress.current_run == run_id:
                    return epic, t
        raise WorkflowError(f"no ticket's current run is {run_id}")


def validate_config(
    catalog: SpecCatalog, policy_roles: frozenset[str], profiles: frozenset[str]
) -> list[str]:
    """ValidateConfig: every problem that would make a run unsafe or impossible. Empty list = valid."""
    problems = list(catalog.problems)
    roles, skills = frozenset(catalog.roles), frozenset(catalog.skills)
    problems += [f"policy for unknown role {r}" for r in sorted(policy_roles - roles)]
    for flow in catalog.flows.values():
        problems += flow.problems(roles, skills)
        for step in flow.steps:
            if step.role not in policy_roles:
                problems.append(f"{flow.name}/{step.name}: role {step.role} has no permission policy")
            problems += [
                f"{flow.name}/{step.name}: unknown profile {p}" for p in step.profiles if p not in profiles
            ]
    flow_skills = {s.name for s in catalog.skills.values() if s.is_flow}
    problems += [f"skill flow {f} has no flow definition" for f in sorted(flow_skills - set(catalog.flows))]
    return problems
