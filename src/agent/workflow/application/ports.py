"""Ports of the workflow context."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from agent.workflow.domain.catalog import Role, Skill, SkillFlow
from agent.workflow.domain.ticket import Epic


@dataclass(frozen=True)
class SpecCatalog:
    """The specs as loaded configuration."""

    roles: dict[str, Role]
    skills: dict[str, Skill]
    flows: dict[str, SkillFlow]
    shared_docs: dict[str, str]  # "rules.md" -> text (skills/_shared)
    templates: dict[str, str]  # "qa.md" -> text (templates/)
    problems: tuple[str, ...] = ()  # found while loading (e.g. drift between flows.yaml and rules.md)


class CatalogPort(Protocol):
    def load(self) -> SpecCatalog: ...


class EpicRepository(Protocol):
    def get(self, epic_id: str) -> Epic | None: ...

    def save(self, epic: Epic) -> None: ...

    def all(self) -> list[Epic]: ...


@dataclass(frozen=True)
class TicketView:
    ticket_id: str
    title: str
    status: str
    body: str
    comments: tuple[str, ...] = ()


class TicketPlatformPort(Protocol):
    def read(self, ticket_id: str) -> TicketView: ...

    def comment(self, ticket_id: str, text: str) -> str: ...

    def set_status(self, ticket_id: str, status: str) -> None: ...

    def create(self, title: str, body: str, related_to: str) -> str: ...


class DocsPlatformPort(Protocol):
    def publish(self, title: str, path: str) -> str:
        """Publish a checked document; return its link."""
        ...


class HandoffValidatorPort(Protocol):
    def problems(self, run_id: str, location: str, check: str) -> tuple[str, ...]:
        """Problems of a produced handoff (empty = valid); `check` names the rule set (`report --final`)."""
        ...


# ---------- execution and governance, seen from the workflow ----------
@dataclass(frozen=True)
class StepOutcome:
    run_id: str
    state: str  # "completed" | "paused" | "failed"
    gate_id: str | None
    handoffs: tuple[tuple[str, str], ...]
    detail: str


@dataclass(frozen=True)
class StepRequest:
    flow: str
    step: str
    role: str
    subject: str
    system: str
    task: str
    profiles: tuple[str, ...]
    outputs: tuple[str, ...]


class RunnerPort(Protocol):
    def prepare(self, request: StepRequest) -> str:
        """Create the run and return its id without calling the model."""
        ...

    def drive(self, run_id: str) -> StepOutcome: ...

    def resume(self, run_id: str) -> StepOutcome: ...

    def state(self, run_id: str) -> str: ...

    def outcome(self, run_id: str) -> StepOutcome: ...


class EscalationPort(Protocol):
    def open_gate(self, run_id: str, kind: str, reason: str, subject: str) -> str: ...

    def decision_of(self, gate_id: str) -> bool | None:
        """True approved, False rejected, None pending."""
        ...
