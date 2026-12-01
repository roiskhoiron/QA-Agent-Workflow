import pytest

from agent.governance.domain.policy import (
    CommandRule,
    Effect,
    PathScope,
    PermissionPolicy,
    Profile,
    ToolRequest,
    Verdict,
    normalize_relative,
)

QA_PATHS = PathScope(("docs/tickets/*", "e2e/*", "*/e2e/*", "*.spec.*", ".maestro/*"))
ALLOW, DENY = Effect.ALLOW, Effect.DENY


def make_policy(**kw: object) -> PermissionPolicy:
    base: dict[str, object] = dict(
        role="qa-tester",
        allowed_tools=frozenset({"read_file", "list_dir", "search_text", "write_file", "run_command"}),
        write_scope=QA_PATHS,
        command_rules=(
            CommandRule(ALLOW, ("git", "status")),
            CommandRule(ALLOW, ("git", "diff", "**")),
            CommandRule(ALLOW, ("git", "push", "origin", "qa/*")),
            CommandRule(DENY, ("git", "push", "**")),
            CommandRule(ALLOW, ("maestro", "**")),
        ),
        mutating_commands=(CommandRule(ALLOW, ("git", "push", "**")),),
    )
    base.update(kw)
    return PermissionPolicy(**base)  # type: ignore[arg-type]


BLIND = Profile(
    "blind",
    command_rules=(
        CommandRule(ALLOW, ("git", "diff", "--name-only", "**")),
        CommandRule(DENY, ("git", "diff", "**")),
    ),
)
AUDIT = Profile("audit", read_only=True)
AUDIT_WORK = Profile("audit", read_only=True, write_scope=PathScope((".agent/work/audit/*",)))


def decide(policy: PermissionPolicy, req: ToolRequest, *profiles: Profile) -> Verdict:
    return policy.decide(req, profiles).verdict


def test_unknown_tool_is_denied_by_default() -> None:
    assert decide(make_policy(), ToolRequest("ticket_update")) is Verdict.DENY
    assert decide(PermissionPolicy("x", frozenset()), ToolRequest("read_file", path="a")) is Verdict.DENY


def test_write_only_inside_path_scope() -> None:
    p = make_policy()
    assert decide(p, ToolRequest("write_file", path="docs/tickets/PROJ-1/qa.md")) is Verdict.ALLOW
    assert decide(p, ToolRequest("write_file", path="app/e2e/login.spec.ts")) is Verdict.ALLOW
    assert decide(p, ToolRequest("write_file", path="src/Main.kt")) is Verdict.DENY
    assert decide(p, ToolRequest("write_file")) is Verdict.DENY


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "../outside/e2e/a.spec.ts", "e2e/../../x", "e2e\\a", "a\x00b", ""]
)
def test_path_traversal_is_denied(path: str) -> None:
    assert normalize_relative(path) is None
    assert decide(make_policy(), ToolRequest("write_file", path=path)) is Verdict.DENY
    if path:
        assert decide(make_policy(), ToolRequest("read_file", path=path)) is Verdict.DENY


def test_traversal_that_stays_inside_is_normalized() -> None:
    assert normalize_relative("e2e/x/../a.spec.ts") == "e2e/a.spec.ts"


def test_write_requires_approval_when_configured() -> None:
    p = make_policy(write_requires_approval=True)
    assert decide(p, ToolRequest("write_file", path="e2e/a.spec.ts")) is Verdict.REQUIRE_APPROVAL
    assert (
        decide(p, ToolRequest("run_command", argv=("git", "push", "origin", "qa/PROJ-1")))
        is Verdict.REQUIRE_APPROVAL
    )
    assert decide(p, ToolRequest("run_command", argv=("git", "status"))) is Verdict.ALLOW


def test_commands_first_match_wins_default_deny() -> None:
    p = make_policy()
    assert decide(p, ToolRequest("run_command", argv=("git", "push", "origin", "qa/PROJ-1"))) is Verdict.ALLOW
    assert (
        decide(p, ToolRequest("run_command", argv=("git", "push", "upstream", "qa/PROJ-1"))) is Verdict.DENY
    )
    assert decide(p, ToolRequest("run_command", argv=("git", "push", "origin", "main"))) is Verdict.DENY
    assert decide(p, ToolRequest("run_command", argv=("rm", "-rf", "/"))) is Verdict.DENY
    assert decide(p, ToolRequest("run_command", argv=())) is Verdict.DENY
    assert decide(p, ToolRequest("run_command", argv=("git", "status", "--porcelain"))) is Verdict.DENY


def test_blind_profile_denies_diff_but_keeps_names() -> None:
    p = make_policy()
    assert decide(p, ToolRequest("run_command", argv=("git", "diff", "HEAD~1"))) is Verdict.ALLOW
    assert decide(p, ToolRequest("run_command", argv=("git", "diff", "HEAD~1")), BLIND) is Verdict.DENY
    assert (
        decide(p, ToolRequest("run_command", argv=("git", "diff", "--name-only", "a...b")), BLIND)
        is Verdict.ALLOW
    )


def test_profile_allow_cannot_widen_the_role() -> None:
    wide = Profile("x", command_rules=(CommandRule(ALLOW, ("rm", "**")),))
    assert decide(make_policy(), ToolRequest("run_command", argv=("rm", "-rf", "x")), wide) is Verdict.DENY


def test_audit_profile_is_read_only() -> None:
    p = make_policy()
    assert decide(p, ToolRequest("write_file", path="e2e/a.spec.ts"), AUDIT) is Verdict.DENY
    assert (
        decide(p, ToolRequest("run_command", argv=("git", "push", "origin", "qa/PROJ-1")), AUDIT)
        is Verdict.DENY
    )
    assert decide(p, ToolRequest("read_file", path="e2e/a.spec.ts"), AUDIT) is Verdict.ALLOW
    assert decide(p, ToolRequest("run_command", argv=("maestro", "test", "f.yaml")), AUDIT) is Verdict.ALLOW


def test_profile_write_scope_only_narrows() -> None:
    p = make_policy(write_scope=PathScope(("docs/tickets/*", ".agent/work/*")))
    assert (
        decide(p, ToolRequest("write_file", path=".agent/work/audit/s/temuan.md"), AUDIT_WORK)
        is Verdict.ALLOW
    )
    assert decide(p, ToolRequest("write_file", path="docs/tickets/PROJ-1/qa.md"), AUDIT_WORK) is Verdict.DENY
    outside_role = Profile("x", write_scope=PathScope(("src/*",)))
    assert decide(p, ToolRequest("write_file", path="src/Main.kt"), outside_role) is Verdict.DENY
    with_ticket = make_policy(allowed_tools=frozenset({"ticket_update"}))
    assert decide(with_ticket, ToolRequest("ticket_update")) is Verdict.ALLOW
    assert with_ticket.decide(ToolRequest("ticket_update"), (AUDIT_WORK,)).reason.endswith(
        "read-only profile (audit)"
    )


def test_some_actions_always_need_a_human() -> None:
    p = make_policy(
        allowed_tools=frozenset({"ticket_update"}),
        approval_actions=frozenset({"create_bug_ticket", "return_ticket"}),
    )
    assert decide(p, ToolRequest("ticket_update", action="comment")) is Verdict.ALLOW
    assert decide(p, ToolRequest("ticket_update", action="create_bug_ticket")) is Verdict.REQUIRE_APPROVAL
    assert decide(p, ToolRequest("ticket_update", action="return_ticket")) is Verdict.REQUIRE_APPROVAL
    assert decide(p, ToolRequest("ticket_update", action="return_ticket"), AUDIT) is Verdict.DENY


def test_policy_is_immutable() -> None:
    p = make_policy()
    with pytest.raises(AttributeError):
        p.role = "qa-spv"  # type: ignore[misc]
