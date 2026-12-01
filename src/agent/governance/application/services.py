"""PermissionService (answers the execution context) and GateService (opens and decides gates)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from agent.governance.application.ports import GateRepository
from agent.governance.domain.gate import Approval, Gate, GateError, GateKind, GateStatus
from agent.governance.domain.policy import Decision, PermissionPolicy, Profile, ToolRequest, Verdict
from agent.shared.clock import Clock
from agent.shared.events import DomainEvent
from agent.shared.ids import RunId


class TargetLike(Protocol):
    @property
    def tool(self) -> str: ...

    @property
    def path(self) -> str | None: ...

    @property
    def argv(self) -> tuple[str, ...]: ...

    @property
    def approval_kind(self) -> str: ...


@dataclass(frozen=True)
class PermissionAnswer:
    verdict: str
    reason: str


class PermissionService:
    """Deny by default: unknown role, unknown profile, or a tool outside the role's list is denied."""

    def __init__(self, policies: Mapping[str, PermissionPolicy], profiles: Mapping[str, Profile]) -> None:
        self.policies, self.profiles = dict(policies), dict(profiles)

    def allowed_tools(self, role: str) -> frozenset[str]:
        policy = self.policies.get(role)
        return policy.allowed_tools if policy else frozenset()

    def check(self, role: str, target: TargetLike, profiles: tuple[str, ...]) -> PermissionAnswer:
        policy = self.policies.get(role)
        if policy is None:
            return PermissionAnswer(Verdict.DENY.value, f"no permission policy for role {role}")
        unknown = [p for p in profiles if p not in self.profiles]
        if unknown:
            return PermissionAnswer(Verdict.DENY.value, f"unknown profile(s): {unknown}")
        mutating = target.tool == "run_command" and policy.is_mutating(target.argv)
        decision: Decision = policy.decide(
            ToolRequest(target.tool, target.path, target.argv, mutating, target.approval_kind),
            tuple(self.profiles[p] for p in profiles),
        )
        return PermissionAnswer(decision.verdict.value, decision.reason)


@dataclass(frozen=True)
class GateDecision:
    approved: bool
    decided_by: str
    note: str


class GateNotFound(Exception):
    pass


class GateService:
    def __init__(self, repo: GateRepository, clock: Clock, new_gate_id: Callable[[], str]) -> None:
        self.repo, self.clock, self.new_gate_id = repo, clock, new_gate_id

    def open_gate(self, run_id: RunId, kind: str, reason: str, subject: str) -> str:
        gate = Gate(self.new_gate_id(), run_id, GateKind(kind), reason, subject)
        self.repo.save(gate)
        return gate.gate_id

    def decision(self, gate_id: str) -> GateDecision | None:
        gate = self._get(gate_id)
        if gate.status is GateStatus.PENDING or gate.approval is None:
            return None
        return GateDecision(gate.approval.approved, gate.approval.approver, gate.approval.note)

    def pending(self) -> list[Gate]:
        return [g for g in self.repo.all() if g.status is GateStatus.PENDING]

    def get(self, gate_id: str) -> Gate:
        return self._get(gate_id)

    # ---------- use cases ----------
    def approve(self, gate_id: str, approver: str, note: str = "") -> list[DomainEvent]:
        """ApproveGate."""
        return self._decide(gate_id, approver, True, note)

    def reject(self, gate_id: str, approver: str, note: str = "") -> list[DomainEvent]:
        """RejectGate."""
        return self._decide(gate_id, approver, False, note)

    def _decide(self, gate_id: str, approver: str, approved: bool, note: str) -> list[DomainEvent]:
        gate = self._get(gate_id)
        gate.decide(Approval(approver, approved, self.clock.now(), note))
        self.repo.save(gate)
        return gate.pull_new_events()

    def _get(self, gate_id: str) -> Gate:
        gate = self.repo.get(gate_id)
        if gate is None:
            raise GateNotFound(f"no gate {gate_id}")
        return gate


__all__ = [
    "GateDecision",
    "GateError",
    "GateNotFound",
    "GateService",
    "PermissionAnswer",
    "PermissionService",
]
