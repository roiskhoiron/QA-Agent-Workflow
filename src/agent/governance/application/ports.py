"""Ports of the governance context."""

from __future__ import annotations

from typing import Protocol

from agent.governance.domain.gate import Gate


class GateRepository(Protocol):
    def save(self, gate: Gate) -> None: ...

    def get(self, gate_id: str) -> Gate | None: ...

    def all(self) -> list[Gate]: ...
