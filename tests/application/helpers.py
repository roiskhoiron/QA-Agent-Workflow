from __future__ import annotations

from typing import Any

from agent.execution.application.ports import ModelResponse
from agent.execution.domain.values import TokenUsage, ToolCall
from agent.governance.domain.policy import CommandRule, Effect, PathScope, PermissionPolicy, Profile


def say(text: str, *calls: tuple[str, str, dict[str, Any]], usage: int = 100) -> ModelResponse:
    tool_calls = tuple(ToolCall.of(cid, name, args) for cid, name, args in calls)
    return ModelResponse(
        text, tool_calls, TokenUsage(usage, usage // 10), "tool_use" if calls else "end_turn"
    )


POLICIES = {
    "qa-tester": PermissionPolicy(
        "qa-tester",
        frozenset({"read_file", "write_file", "run_command"}),
        PathScope((".agent/work/*", "docs/tickets/*", "e2e/*")),
        (
            CommandRule(Effect.ALLOW, ("git", "diff", "**")),
            CommandRule(Effect.ALLOW, ("git", "push", "origin", "qa/*")),
            CommandRule(Effect.ALLOW, ("maestro", "**")),
        ),
        mutating_commands=(CommandRule(Effect.ALLOW, ("git", "push", "**")),),
    ),
    "qa-release": PermissionPolicy(
        "qa-release",
        frozenset({"read_file", "write_file", "ticket_update"}),
        PathScope(("docs/tickets/*", ".agent/work/*")),
        approval_actions=frozenset({"create_bug_ticket", "return_ticket"}),
    ),
}
PROFILES = {
    "blind": Profile(
        "blind",
        (
            CommandRule(Effect.ALLOW, ("git", "diff", "--name-only", "**")),
            CommandRule(Effect.DENY, ("git", "diff", "**")),
        ),
    ),
    "audit": Profile("audit", read_only=True, write_scope=PathScope((".agent/work/audit/*",))),
}
