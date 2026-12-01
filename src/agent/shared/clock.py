"""Time source. Domain methods receive `now` as an argument; the clock lives at the edges."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...
