"""GateRepository on disk: `.agent/gates/<gate_id>.json`, written atomically."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from agent.governance.domain.gate import Approval, Gate, GateKind, GateStatus
from agent.shared.ids import RunId


def write_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class FileGateRepository:
    def __init__(self, root: Path) -> None:
        self.root = root  # <workspace>/.agent/gates

    def save(self, gate: Gate) -> None:
        a = gate.approval
        write_atomic(
            self.root / f"{gate.gate_id}.json",
            {
                "gate_id": gate.gate_id,
                "run_id": str(gate.run_id),
                "kind": gate.kind.value,
                "reason": gate.reason,
                "subject": gate.subject,
                "status": gate.status.value,
                "approval": None
                if a is None
                else {
                    "approver": a.approver,
                    "approved": a.approved,
                    "decided_at": a.decided_at.isoformat(),
                    "note": a.note,
                },
            },
        )

    def get(self, gate_id: str) -> Gate | None:
        p = self.root / f"{gate_id}.json"
        if not p.is_file():
            return None
        d = json.loads(p.read_text(encoding="utf-8"))
        a = d["approval"]
        return Gate(
            d["gate_id"],
            RunId(d["run_id"]),
            GateKind(d["kind"]),
            d["reason"],
            d["subject"],
            GateStatus(d["status"]),
            None
            if a is None
            else Approval(a["approver"], a["approved"], datetime.fromisoformat(a["decided_at"]), a["note"]),
        )

    def all(self) -> list[Gate]:
        if not self.root.exists():
            return []
        return [g for p in sorted(self.root.glob("*.json")) if (g := self.get(p.stem)) is not None]
