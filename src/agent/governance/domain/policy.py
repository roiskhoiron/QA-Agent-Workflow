"""PermissionPolicy: deny by default.

Mirrors the QA guard rules in `skills/_shared/rules.md` ("Selalu diblokir"): each role gets an explicit
set of tools, a write PathScope, ordered command rules, and whether writes need a human approval.
Profiles (`qa`, `blind`, `audit`) add rules on top of the role's policy.
"""

from __future__ import annotations

import fnmatch
import posixpath
from dataclasses import dataclass, field
from enum import StrEnum

WRITE_TOOLS = frozenset({"write_file", "ticket_update"})


class Effect(StrEnum):
    ALLOW = "allow"
    DENY = "deny"


class Verdict(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str

    @property
    def allowed(self) -> bool:
        return self.verdict is Verdict.ALLOW


def normalize_relative(path: str) -> str | None:
    """Workspace-relative POSIX path, or None if it is absolute or escapes the workspace."""
    if not path or path.startswith("/") or "\\" in path or "\x00" in path:
        return None
    norm = posixpath.normpath(path)
    if norm == ".." or norm.startswith("../"):
        return None
    return norm


@dataclass(frozen=True)
class PathScope:
    """Glob patterns (fnmatch; `*` also matches `/`) relative to the workspace root."""

    patterns: tuple[str, ...]

    def allows(self, path: str) -> bool:
        rel = normalize_relative(path)
        return rel is not None and any(fnmatch.fnmatchcase(rel, p) for p in self.patterns)


@dataclass(frozen=True)
class CommandRule:
    """`pattern` is a list of argv tokens (fnmatch per token). A trailing `**` matches any remaining args."""

    effect: Effect
    pattern: tuple[str, ...]

    def matches(self, argv: tuple[str, ...]) -> bool:
        pat = self.pattern
        if pat and pat[-1] == "**":
            head = pat[:-1]
            return len(argv) >= len(head) and all(
                fnmatch.fnmatchcase(a, p) for a, p in zip(argv, head, strict=False)
            )
        return len(argv) == len(pat) and all(
            fnmatch.fnmatchcase(a, p) for a, p in zip(argv, pat, strict=True)
        )


@dataclass(frozen=True)
class ToolRequest:
    tool: str
    path: str | None = None  # for file tools
    argv: tuple[str, ...] = ()  # for run_command
    mutating: bool = False  # run_command whose rule is a write, or any write tool
    action: str = ""  # e.g. "create_bug_ticket", "return_ticket" for ticket_update


@dataclass(frozen=True)
class Profile:
    """Extra rules switched on for part of a flow (rules.md → Mode kerja)."""

    name: str
    command_rules: tuple[CommandRule, ...] = ()  # checked before the role's rules
    read_only: bool = False  # no repository writes and no state-changing commands
    write_scope: PathScope | None = None  # when set, writes must ALSO match it (e.g. the audit work folder)


@dataclass(frozen=True)
class PermissionPolicy:
    role: str
    allowed_tools: frozenset[str]
    write_scope: PathScope = field(default_factory=lambda: PathScope(()))
    command_rules: tuple[CommandRule, ...] = ()  # first match wins; no match = deny
    write_requires_approval: bool = False
    mutating_commands: tuple[CommandRule, ...] = ()  # allowed commands that change state
    approval_actions: frozenset[str] = frozenset()  # actions that always need a human, for any role

    def decide(self, request: ToolRequest, profiles: tuple[Profile, ...] = ()) -> Decision:
        if request.tool not in self.allowed_tools:
            return Decision(Verdict.DENY, f"role {self.role} may not use tool {request.tool}")
        read_only = any(p.read_only for p in profiles)
        if request.tool in WRITE_TOOLS:
            return self._decide_write(request, read_only, profiles)
        if request.tool == "run_command":
            return self._decide_command(request.argv, read_only, profiles)
        if request.path is not None and normalize_relative(request.path) is None:
            return Decision(Verdict.DENY, f"path outside the workspace: {request.path}")
        return Decision(Verdict.ALLOW, "read inside the workspace")

    def is_mutating(self, argv: tuple[str, ...]) -> bool:
        return any(r.matches(argv) for r in self.mutating_commands)

    def _decide_write(self, request: ToolRequest, read_only: bool, profiles: tuple[Profile, ...]) -> Decision:
        if request.tool != "write_file":
            if read_only:
                names = ", ".join(p.name for p in profiles if p.read_only)
                return Decision(Verdict.DENY, f"{request.tool} denied: read-only profile ({names})")
        else:
            if request.path is None or not self.write_scope.allows(request.path):
                return Decision(Verdict.DENY, f"write outside the role's path scope: {request.path}")
            for p in profiles:
                narrowed = p.write_scope is not None and p.write_scope.allows(request.path)
                if (p.read_only or p.write_scope is not None) and not narrowed:
                    return Decision(Verdict.DENY, f"write to {request.path} denied by profile {p.name}")
        if request.action and request.action in self.approval_actions:
            return Decision(Verdict.REQUIRE_APPROVAL, f"{request.action} always needs a human approval")
        if self.write_requires_approval:
            return Decision(Verdict.REQUIRE_APPROVAL, f"{request.tool} needs a human approval")
        return Decision(Verdict.ALLOW, "write inside the path scope")

    def _decide_command(
        self, argv: tuple[str, ...], read_only: bool, profiles: tuple[Profile, ...]
    ) -> Decision:
        if not argv:
            return Decision(Verdict.DENY, "empty command")
        shown = " ".join(argv)
        for profile in profiles:
            for rule in profile.command_rules:
                if rule.matches(argv):
                    if rule.effect is Effect.DENY:
                        return Decision(Verdict.DENY, f"`{shown}` denied by profile {profile.name}")
                    break
        for rule in self.command_rules:
            if rule.matches(argv):
                if rule.effect is Effect.DENY:
                    return Decision(Verdict.DENY, f"`{shown}` denied for role {self.role}")
                if self.is_mutating(argv):
                    if read_only:
                        return Decision(Verdict.DENY, f"`{shown}` changes state: read-only profile")
                    if self.write_requires_approval:
                        return Decision(
                            Verdict.REQUIRE_APPROVAL, f"`{shown}` changes state and needs approval"
                        )
                return Decision(Verdict.ALLOW, f"`{shown}` allowed for role {self.role}")
        return Decision(Verdict.DENY, f"`{shown}` is not on the command allowlist of role {self.role}")
