"""EpicRepository on disk: `.agent/epics/<epic_id>.json`, written atomically."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from agent.shared.ids import TicketId
from agent.workflow.domain.ticket import Epic, FlowProgress, FlowState, Recommendation, Ticket, TicketStatus

_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class FileEpicRepository:
    def __init__(self, root: Path) -> None:
        self.root = root  # <workspace>/.agent/epics

    def _path(self, epic_id: str) -> Path:
        if not _SAFE.match(epic_id):
            raise ValueError(f"unsafe epic id for a file name: {epic_id!r}")
        return self.root / f"{epic_id}.json"

    def save(self, epic: Epic) -> None:
        data = {
            "epic_id": epic.epic_id,
            "title": epic.title,
            "closed": epic.closed,
            "tickets": [_ticket(t) for t in epic.tickets.values()],
        }
        path = self._path(epic.epic_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def get(self, epic_id: str) -> Epic | None:
        p = self._path(epic_id)
        if not p.is_file():
            return None
        d = json.loads(p.read_text(encoding="utf-8"))
        epic = Epic(d["epic_id"], d["title"], closed=d["closed"])
        for t in d["tickets"]:
            ticket = Ticket(
                TicketId(t["ticket_id"]),
                t["title"],
                TicketStatus(t["status"]),
                Recommendation(t["recommendation"]) if t["recommendation"] else None,
                set(t["pending_gates"]),
                _progress(t["progress"]),
            )
            epic.tickets[ticket.ticket_id] = ticket
        return epic

    def all(self) -> list[Epic]:
        if not self.root.exists():
            return []
        return [e for p in sorted(self.root.glob("*.json")) if (e := self.get(p.stem)) is not None]


def _ticket(t: Ticket) -> dict[str, Any]:
    p = t.progress
    return {
        "ticket_id": str(t.ticket_id),
        "title": t.title,
        "status": t.status.value,
        "recommendation": t.recommendation.value if t.recommendation else None,
        "pending_gates": sorted(t.pending_gates),
        "progress": None
        if p is None
        else {
            "flow": p.flow,
            "total_steps": p.total_steps,
            "step_index": p.step_index,
            "attempts": p.attempts,
            "run_ids": list(p.run_ids),
            "state": p.state.value,
            "gate_id": p.gate_id,
            "note": p.note,
        },
    }


def _progress(d: dict[str, Any] | None) -> FlowProgress | None:
    if d is None:
        return None
    return FlowProgress(
        d["flow"],
        d["total_steps"],
        d["step_index"],
        d["attempts"],
        tuple(d["run_ids"]),
        FlowState(d["state"]),
        d["gate_id"],
        d["note"],
    )
