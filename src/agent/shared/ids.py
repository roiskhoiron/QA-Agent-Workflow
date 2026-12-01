"""Identifiers used by more than one bounded context."""

from __future__ import annotations

import re
from dataclasses import dataclass

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_TICKET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


@dataclass(frozen=True)
class RunId:
    value: str

    def __post_init__(self) -> None:
        if not _RUN_ID.match(self.value):
            raise ValueError(f"invalid run id: {self.value!r}")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class TicketId:
    """KODE: `PROJ-123`, `GH-42`, `GL-42`, or a free code when there is no ticket platform."""

    value: str

    def __post_init__(self) -> None:
        if not _TICKET_ID.match(self.value):
            raise ValueError(f"invalid ticket id (KODE): {self.value!r}")

    def __str__(self) -> str:
        return self.value
