"""RunRepository on disk: `.agent/runs/<run_id>/events.jsonl`, one event per line, append-only."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path

from agent.execution.domain.events import RunEvent
from agent.execution.infrastructure.event_codec import decode_event, encode_event
from agent.shared.ids import RunId


class CorruptLog(Exception):
    pass


class FileRunRepository:
    def __init__(self, root: Path) -> None:
        self.root = root  # <workspace>/.agent/runs

    def path(self, run_id: RunId) -> Path:
        return self.root / str(run_id) / "events.jsonl"

    def append(self, run_id: RunId, events: Sequence[RunEvent]) -> None:
        if not events:
            return
        p = self.path(run_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = "".join(json.dumps(encode_event(e), ensure_ascii=False) + "\n" for e in events)
        with p.open("a", encoding="utf-8") as f:
            f.write(lines)
            f.flush()
            os.fsync(f.fileno())

    def load(self, run_id: RunId) -> list[RunEvent]:
        """Events in order. A torn last line (crash mid-write) is ignored; the step it held re-runs."""
        p = self.path(run_id)
        if not p.exists():
            raise KeyError(f"no run {run_id}")
        text = p.read_text(encoding="utf-8")
        lines = text.split("\n")
        events: list[RunEvent] = []
        for i, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                events.append(decode_event(json.loads(line)))
            except (json.JSONDecodeError, TypeError, ValueError) as e:
                torn_tail = i == len(lines) - 1 and not text.endswith("\n")
                if torn_tail:
                    break
                raise CorruptLog(f"{p}:{i + 1}: {e}") from e
        return events

    def list_ids(self) -> list[RunId]:
        if not self.root.exists():
            return []
        return [RunId(d.name) for d in sorted(self.root.iterdir()) if (d / "events.jsonl").exists()]
