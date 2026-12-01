"""Handoff: the artifact one step produces for the next role (e.g. `test-cases.md`, `qa.md`)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum


class HandoffStatus(StrEnum):
    EXPECTED = "expected"
    PRODUCED = "produced"
    VALID = "valid"
    INVALID = "invalid"


class HandoffError(Exception):
    pass


@dataclass(frozen=True)
class Handoff:
    name: str
    step: str
    produced_by: str
    next_role: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    status: HandoffStatus = HandoffStatus.EXPECTED
    location: str = ""
    problems: tuple[str, ...] = ()

    def produced(self, location: str) -> Handoff:
        if self.status is not HandoffStatus.EXPECTED:
            raise HandoffError(f"handoff {self.name} is already {self.status.value}")
        if not location:
            raise HandoffError("a produced handoff needs a location")
        return replace(self, status=HandoffStatus.PRODUCED, location=location)

    def validated(self, problems: tuple[str, ...]) -> Handoff:
        """Result of the handoff check (e.g. bin/qa-check.py). Only produced handoffs can be checked."""
        if self.status is not HandoffStatus.PRODUCED:
            raise HandoffError(f"handoff {self.name} must be produced before validation")
        status = HandoffStatus.INVALID if problems else HandoffStatus.VALID
        return replace(self, status=status, problems=problems)

    @property
    def usable(self) -> bool:
        return self.status is HandoffStatus.VALID
