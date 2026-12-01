"""In-memory adapters for application tests."""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from agent.execution.application.ports import ToolInputError, ToolSpec, ToolTarget
from agent.execution.domain.events import RunEvent
from agent.execution.domain.values import ToolCall, ToolResult
from agent.governance.domain.gate import Gate
from agent.shared.ids import RunId
from agent.workflow.domain.ticket import Epic


class FixedClock:
    def __init__(self) -> None:
        self.t = datetime(2026, 12, 1, tzinfo=UTC)

    def now(self) -> datetime:
        self.t += timedelta(milliseconds=5)
        return self.t


class Ids:
    def __init__(self, prefix: str) -> None:
        self.prefix, self.n = prefix, itertools.count(1)

    def __call__(self) -> str:
        return f"{self.prefix}{next(self.n)}"


class MemoryRuns:
    def __init__(self) -> None:
        self.logs: dict[RunId, list[RunEvent]] = {}

    def append(self, run_id: RunId, events: Sequence[RunEvent]) -> None:
        self.logs.setdefault(run_id, []).extend(events)

    def load(self, run_id: RunId) -> list[RunEvent]:
        return list(self.logs[run_id])

    def list_ids(self) -> list[RunId]:
        return list(self.logs)


class MemoryGates:
    def __init__(self) -> None:
        self.gates: dict[str, Gate] = {}

    def save(self, gate: Gate) -> None:
        self.gates[gate.gate_id] = gate

    def get(self, gate_id: str) -> Gate | None:
        return self.gates.get(gate_id)

    def all(self) -> list[Gate]:
        return list(self.gates.values())


class MemoryEpics:
    def __init__(self) -> None:
        self.epics: dict[str, Epic] = {}

    def get(self, epic_id: str) -> Epic | None:
        return self.epics.get(epic_id)

    def save(self, epic: Epic) -> None:
        self.epics[epic.epic_id] = epic

    def all(self) -> list[Epic]:
        return list(self.epics.values())


class MemoryTools:
    """read_file / write_file / run_command over a dict; dry-run writes go to a staging dict."""

    def __init__(self, files: dict[str, str] | None = None) -> None:
        self.files = dict(files or {})
        self.staged: dict[str, dict[str, str]] = {}
        self.executed: list[ToolCall] = []

    def specs(self) -> tuple[ToolSpec, ...]:
        obj: dict[str, Any] = {"type": "object"}
        return tuple(ToolSpec(n, n, obj) for n in ("read_file", "write_file", "run_command", "ticket_update"))

    def target(self, call: ToolCall) -> ToolTarget:
        a = call.arguments
        if call.tool_name in ("read_file", "write_file"):
            if not isinstance(a.get("path"), str):
                raise ToolInputError("path is required")
            return ToolTarget(call.tool_name, path=a["path"])
        if call.tool_name == "run_command":
            argv = a.get("argv")
            if not isinstance(argv, list) or not all(isinstance(x, str) for x in argv):
                raise ToolInputError("argv must be a list of strings")
            return ToolTarget("run_command", argv=tuple(argv))
        if call.tool_name == "ticket_update":
            kind = {"create": "create_bug_ticket", "return": "return_ticket"}.get(
                str(a.get("action")), "comment"
            )
            return ToolTarget("ticket_update", approval_kind=kind)
        raise ToolInputError(f"unknown tool {call.tool_name}")

    def execute(self, call: ToolCall, *, run_id: RunId, dry_run: bool) -> ToolResult:
        self.executed.append(call)
        a = call.arguments
        if call.tool_name == "read_file":
            staged = self.staged.get(str(run_id), {})
            text = staged.get(a["path"], self.files.get(a["path"]))
            if text is None:
                return ToolResult(call.call_id, f"no such file: {a['path']}", is_error=True)
            return ToolResult(call.call_id, text)
        if call.tool_name == "write_file":
            if dry_run:
                self.staged.setdefault(str(run_id), {})[a["path"]] = a.get("content", "")
                return ToolResult(call.call_id, f"[dry-run] would write {a['path']}")
            self.files[a["path"]] = a.get("content", "")
            return ToolResult(call.call_id, f"wrote {a['path']}")
        return ToolResult(call.call_id, f"[{'dry-run' if dry_run else 'ran'}] {call.tool_name}")

    # HandoffLocator
    def locate(self, run_id: RunId, path: str) -> str | None:
        if path in self.staged.get(str(run_id), {}) or path in self.files:
            return path
        return None
