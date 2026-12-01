from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent.governance.application.services import PermissionService
from agent.governance.infrastructure.policy_config import load_policies
from agent.shared.config_error import ConfigError
from agent.workflow.application.orchestrator import validate_config
from agent.workflow.infrastructure.spec_catalog import SpecCatalogLoader, rules_map

REPO = Path(__file__).resolve().parents[2]


class Target:
    def __init__(
        self, tool: str, path: str | None = None, argv: tuple[str, ...] = (), kind: str = ""
    ) -> None:
        self.tool, self.path, self.argv, self.approval_kind = tool, path, argv, kind


def real() -> tuple[PermissionService, list[str]]:
    cat = SpecCatalogLoader(REPO, REPO / "config/flows.yaml").load()
    policies, profiles = load_policies(REPO / "config/policies.yaml")
    return PermissionService(policies, profiles), validate_config(
        cat, frozenset(policies), frozenset(profiles)
    )


def test_the_real_specs_and_config_are_valid() -> None:
    _, problems = real()
    assert problems == []
    cat = SpecCatalogLoader(REPO, REPO / "config/flows.yaml").load()
    assert len(cat.roles) == 11 and len(cat.skills) == 31
    assert sorted(s for s, k in cat.skills.items() if k.is_flow) == sorted(cat.flows)
    assert cat.roles["qa-planner"].model_alias == "claude-fable-5-2"
    assert any("Menulis atau memperbaiki kode produk" in m for m in cat.roles["qa-tester"].must_not)


@pytest.mark.parametrize(
    ("role", "target", "profiles", "verdict"),
    [
        ("qa-tester", Target("write_file", "src/main/Login.kt"), (), "deny"),
        ("qa-tester", Target("write_file", "app/e2e/login.spec.ts"), (), "allow"),
        ("qa-tester", Target("write_file", ".agent/work/PROJ-1/qa.md"), (), "allow"),
        ("qa-tester", Target("write_file", "docs/tickets/PROJ-1/qa.md"), (), "deny"),
        ("qa-tester", Target("ticket_update", kind="comment"), (), "deny"),
        ("qa-planner", Target("run_command", argv=("git", "status")), (), "deny"),
        ("qa-tester", Target("run_command", argv=("git", "diff", "HEAD~1")), ("blind",), "deny"),
        (
            "qa-tester",
            Target("run_command", argv=("git", "diff", "--name-only", "a...b")),
            ("blind",),
            "allow",
        ),
        ("qa-tester", Target("run_command", argv=("git", "show", "HEAD:openapi.yaml")), ("blind",), "allow"),
        ("qa-tester", Target("run_command", argv=("git", "log", "-p")), ("blind",), "deny"),
        ("qa-tester", Target("run_command", argv=("git", "push", "origin", "qa/PROJ-1")), (), "deny"),
        ("qa-release", Target("run_command", argv=("git", "push", "origin", "qa/PROJ-1")), (), "allow"),
        ("qa-release", Target("run_command", argv=("git", "push", "upstream", "qa/PROJ-1")), (), "deny"),
        ("qa-release", Target("run_command", argv=("git", "push", "origin", "main")), (), "deny"),
        ("qa-release", Target("run_command", argv=("gh", "pr", "merge", "1")), (), "deny"),
        ("qa-release", Target("ticket_update", kind="comment"), (), "allow"),
        ("qa-release", Target("ticket_update", kind="create_bug_ticket"), (), "require_approval"),
        ("qa-validator", Target("ticket_update", kind="return_ticket"), (), "require_approval"),
        ("qa-spv", Target("write_file", ".agent/work/audit/s/laporan.md"), ("audit",), "allow"),
        ("qa-spv", Target("write_file", "docs/tickets/PROJ-1/x.md"), ("audit",), "deny"),
        ("qa-auditor", Target("run_command", argv=("maestro", "test", "f.yaml")), ("audit",), "allow"),
        ("qa-tester", Target("read_file", "../secrets"), (), "deny"),
    ],
)
def test_real_policies_follow_the_spec_rules(
    role: str, target: Target, profiles: tuple[str, ...], verdict: str
) -> None:
    svc, _ = real()
    assert svc.check(role, target, profiles).verdict == verdict


def copy_specs(tmp_path: Path) -> Path:
    root = tmp_path / "specs"
    for d in ("agents", "skills", "templates", "config"):
        shutil.copytree(REPO / d, root / d)
    return root


def test_drift_between_flows_yaml_and_rules_md_is_reported(tmp_path: Path) -> None:
    root = copy_specs(tmp_path)
    flows = root / "config/flows.yaml"
    flows.write_text(
        flows.read_text().replace(
            "skills: [check-testable, check-build, find-related]", "skills: [check-testable, check-build]"
        )
    )
    cat = SpecCatalogLoader(root, flows).load()
    assert any("find-related" in p and "/validate-tiket" in p for p in cat.problems)


def test_role_name_mismatch_and_unknown_step_keys(tmp_path: Path) -> None:
    root = copy_specs(tmp_path)
    p = root / "agents/qa-pjm.md"
    p.write_text(p.read_text().replace("name: qa-pjm", "name: pjm"))
    flows = root / "config/flows.yaml"
    flows.write_text(
        flows.read_text().replace("next_role: qa-planner", "next_role: qa-planner\n        typo: 1", 1)
    )
    cat = SpecCatalogLoader(root, flows).load()
    assert any("qa-pjm.md: frontmatter name 'pjm'" in p for p in cat.problems)
    assert any("unknown keys ['typo']" in p for p in cat.problems)


def test_unknown_check_kind(tmp_path: Path) -> None:
    root = copy_specs(tmp_path)
    flows = root / "config/flows.yaml"
    flows.write_text(flows.read_text().replace(": validasi}", ": validation}"))
    assert any("unknown check kind" in p for p in SpecCatalogLoader(root, flows).load().problems)


def test_rules_map_needs_its_section() -> None:
    with pytest.raises(ConfigError, match="Skill flow dan skill set"):
        rules_map("# rules\n")
    assert rules_map("## Skill flow dan skill set\n| `/a` dan `/b --x` | `s1`, `s2` |\n") == {
        ("a", "b"): ("s1", "s2")
    }


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            (
                "qa-pdm:\n    tools: [read_file, list_dir, search_text, write_file, ticket_read]",
                "qa-pdm:\n    tools: [read_file, shell]",
            ),
            "unknown tool(s) ['shell']",
        ),
        (
            ("commands: [read_git]\n  qa-auditor", "commands: [nope]\n  qa-auditor"),
            "unknown command set nope",
        ),
        (
            ("    write: [work]\n    commands: [read_git]\n  qa-auditor", "    write: [work]\n  qa-auditor"),
            "has run_command but no command set",
        ),
        (("  audit:\n    read_only: true", "  audit:\n    readonly: true"), "unknown keys ['readonly']"),
        (
            (
                "write: [work, test_code]\n    commands: [read_git, qa_check, test_tools]",
                "write: [work, tests]\n    commands: [read_git, qa_check, test_tools]",
            ),
            "unknown path set tests",
        ),
    ],
)
def test_policy_config_errors_are_clear(tmp_path: Path, edit: tuple[str, str], message: str) -> None:
    src = (REPO / "config/policies.yaml").read_text()
    assert src.count(edit[0]) == 1, edit[0]
    p = tmp_path / "policies.yaml"
    p.write_text(src.replace(edit[0], edit[1]))
    with pytest.raises(ConfigError) as e:
        load_policies(p)
    assert message in str(e.value)
