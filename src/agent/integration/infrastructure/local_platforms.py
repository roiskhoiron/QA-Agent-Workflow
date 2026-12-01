"""File-based ticket and docs platforms (1.0 has no real platform API). Tickets live in
`.agent/tickets/<KODE>.json`: {"id", "title", "status", "body", "comments": [...]}."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
AGENT_STATUSES = {"in_testing", "in_progress"}  # rules.md: agents never move a ticket to Done


class TicketPlatformError(Exception):
    pass


@dataclass(frozen=True)
class TicketRecord:
    ticket_id: str
    title: str
    status: str
    body: str
    comments: tuple[str, ...]


class LocalTicketPlatform:
    def __init__(self, root: Path) -> None:
        self.root = root  # <workspace>/.agent/tickets

    def read(self, ticket_id: str) -> TicketRecord:
        d = self._load(ticket_id)
        return TicketRecord(
            d["id"],
            d.get("title", ""),
            d.get("status", ""),
            d.get("body", ""),
            tuple(str(c) for c in d.get("comments", [])),
        )

    def comment(self, ticket_id: str, text: str) -> str:
        d = self._load(ticket_id)
        d.setdefault("comments", []).append(text)
        self._save(d)
        return f"{ticket_id}#comment-{len(d['comments'])}"

    def set_status(self, ticket_id: str, status: str) -> None:
        if status not in AGENT_STATUSES:
            raise TicketPlatformError(
                f"status {status!r} is not allowed for agents (Done is a human decision)"
            )
        d = self._load(ticket_id)
        d["status"] = status
        self._save(d)

    def create(self, title: str, body: str, related_to: str) -> str:
        self.root.mkdir(parents=True, exist_ok=True)
        n = 1 + sum(1 for _ in self.root.glob("BUG-*.json"))
        new_id = f"BUG-{n}"
        self._save(
            {
                "id": new_id,
                "title": title,
                "status": "todo",
                "body": body,
                "comments": [],
                "related_to": related_to,
            }
        )
        return new_id

    def _path(self, ticket_id: str) -> Path:
        if not _ID.match(ticket_id):
            raise TicketPlatformError(f"invalid ticket id {ticket_id!r}")
        return self.root / f"{ticket_id}.json"

    def _load(self, ticket_id: str) -> dict[str, Any]:
        p = self._path(ticket_id)
        if not p.is_file():
            raise TicketPlatformError(f"no ticket {ticket_id}: create {p} (local ticket platform)")
        data: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
        return data

    def _save(self, d: dict[str, Any]) -> None:
        p = self._path(str(d["id"]))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


class LocalDocsPlatform:
    """Documents stay in the workspace (`docs/...`); the link is the workspace-relative path."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace

    def publish(self, title: str, path: str) -> str:
        target = (self.workspace / path).resolve()
        if not target.is_relative_to(self.workspace.resolve()) or not target.is_file():
            raise FileNotFoundError(f"cannot publish {path!r}: not a file in the workspace")
        return target.relative_to(self.workspace.resolve()).as_posix()
