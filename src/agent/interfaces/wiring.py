"""Composition adapters: connect the workflow context's ports to the execution and governance
application layers. Contexts never import each other's domain; this module is the only meeting point."""

from __future__ import annotations

from dataclasses import dataclass

from agent.execution.application.service import RunBrief, RunOutcome, RunService
from agent.execution.domain.run import RunStatus
from agent.execution.domain.values import TokenBudget
from agent.governance.application.services import GateService
from agent.shared.ids import RunId
from agent.workflow.application.ports import StepOutcome, StepRequest


@dataclass
class ExecutionRunner:
    """RunnerPort → RunService."""

    service: RunService
    max_steps: int
    budget: TokenBudget
    dry_run: bool

    def start(self, request: StepRequest) -> StepOutcome:
        return _view(
            self.service.start(
                RunBrief(
                    request.flow,
                    request.step,
                    request.role,
                    request.subject,
                    request.system,
                    request.task,
                    request.profiles,
                    request.outputs,
                    self.max_steps,
                    self.budget,
                    self.dry_run,
                )
            )
        )

    def resume(self, run_id: str) -> StepOutcome:
        return _view(self.service.resume(RunId(run_id)))

    def state(self, run_id: str) -> str:
        return _state(self.service.outcome(RunId(run_id)).status)


@dataclass
class GateEscalation:
    """EscalationPort → GateService."""

    gates: GateService

    def open_gate(self, run_id: str, kind: str, reason: str, subject: str) -> str:
        return self.gates.open_gate(RunId(run_id), kind, reason, subject)

    def decision_of(self, gate_id: str) -> bool | None:
        d = self.gates.decision(gate_id)
        return None if d is None else d.approved


def _state(status: RunStatus) -> str:
    return {RunStatus.COMPLETED: "completed", RunStatus.PAUSED: "paused"}.get(status, "failed")


def _view(o: RunOutcome) -> StepOutcome:
    return StepOutcome(str(o.run_id), _state(o.status), o.gate_id, o.handoffs, o.detail)
