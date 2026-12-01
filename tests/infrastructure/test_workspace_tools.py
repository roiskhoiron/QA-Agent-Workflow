from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from agent.execution.application.ports import ToolInputError
from agent.execution.domain.values import ToolCall, ToolResult
from agent.integration.infrastructure.handoff_validator import QaCheckValidator
from agent.integration.infrastructure.local_platforms import (
    LocalDocsPlatform,
    LocalTicketPlatform,
    TicketPlatformError,
)
from agent.integration.infrastructure.redaction import Redactor
from agent.integration.infrastructure.workspace_tools import ToolSettings, WorkspaceTools
from agent.shared.ids import RunId

REPO = Path(__file__).resolve().parents[2]
SECRET = "sk-ant-api03-SECRETSECRET"
RUN = RunId("r1")


def make(tmp_path: Path, **settings: Any) -> WorkspaceTools:
    ws = tmp_path / "ws"
    (ws / "docs").mkdir(parents=True)
    (ws / "src").mkdir()
    (ws / "src/Main.kt").write_text("fun main() {}\n")
    (ws / ".env").write_text(f"ANTHROPIC_API_KEY={SECRET}\n")
    env = {
        "PATH": os.environ["PATH"],
        "ANTHROPIC_API_KEY": SECRET,
        "QA_USER1_PASSWORD": "hunter2-pw",
        "OTHER": "not-passed",
    }
    s = ToolSettings(**{"env_passthrough": ("PATH", "QA_*"), "command_timeout_seconds": 5, **settings})
    return WorkspaceTools(
        ws,
        tickets=LocalTicketPlatform(ws / ".agent/tickets"),
        settings=s,
        redact=Redactor(env, ["ANTHROPIC_API_KEY", "*PASSWORD*"], [r"sk-ant-[A-Za-z0-9_-]{8,}"]),
        is_mutating=lambda argv: argv[:2] == ("git", "push"),
        env=env,
    )


def run(t: WorkspaceTools, tool: str, dry_run: bool = True, **args: Any) -> ToolResult:
    return t.execute(ToolCall.of("c1", tool, args), run_id=RUN, dry_run=dry_run)


@pytest.mark.parametrize(
    ("tool", "args", "message"),
    [
        ("read_file", {}, "'path' is a required property"),
        ("read_file", {"path": "a", "extra": 1}, "Additional properties"),
        ("run_command", {"argv": []}, "should be non-empty"),
        ("ticket_update", {"ticket_id": "P-1", "action": "mark_done"}, "is not one of"),
        ("rm_rf", {}, "unknown tool"),
    ],
)
def test_input_is_validated_against_the_schema(
    tmp_path: Path, tool: str, args: dict[str, Any], message: str
) -> None:
    with pytest.raises(ToolInputError, match=message):
        make(tmp_path).target(ToolCall.of("c", tool, args))


def test_targets_carry_path_argv_and_ticket_action(tmp_path: Path) -> None:
    t = make(tmp_path)
    assert t.target(ToolCall.of("c", "write_file", {"path": "a.md", "content": ""})).path == "a.md"
    assert t.target(ToolCall.of("c", "run_command", {"argv": ["git", "status"]})).argv == ("git", "status")
    kinds = {
        a: t.target(ToolCall.of("c", "ticket_update", {"ticket_id": "P-1", "action": a})).approval_kind
        for a in ("comment", "create_bug", "return_to_in_progress", "set_in_testing")
    }
    assert kinds == {
        "comment": "comment",
        "create_bug": "create_bug_ticket",
        "return_to_in_progress": "return_ticket",
        "set_in_testing": "set_in_testing",
    }


@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd", "docs/../../x", "a\x00b"])
def test_paths_cannot_escape_the_workspace(tmp_path: Path, path: str) -> None:
    t = make(tmp_path)
    assert run(t, "read_file", path=path).is_error
    assert run(t, "write_file", dry_run=False, path=path, content="x").is_error


def test_symlink_escape_is_blocked(tmp_path: Path) -> None:
    t = make(tmp_path)
    (tmp_path / "secret.txt").write_text("outside")
    (tmp_path / "ws/docs/link").symlink_to(tmp_path)
    r = run(t, "read_file", path="docs/link/secret.txt")
    assert r.is_error and "escapes the workspace" in r.output
    assert run(t, "write_file", dry_run=False, path="docs/link/new.txt", content="x").is_error
    assert not (tmp_path / "new.txt").exists()


@pytest.mark.parametrize(
    "path", [".env", "app/.env.local", "qa.local.properties", ".agent/runs/r1/events.jsonl"]
)
def test_secret_and_state_files_are_never_read(tmp_path: Path, path: str) -> None:
    t = make(tmp_path, read_deny=(".env", ".env.*", "qa.local.properties", ".agent/runs/*"))
    r = run(t, "read_file", path=path)
    assert r.is_error and "not allowed" in r.output


def test_dry_run_write_is_staged_and_visible_to_later_reads(tmp_path: Path) -> None:
    t = make(tmp_path)
    r = run(t, "write_file", path="docs/tickets/P-1/qa.md", content="# Uji")
    assert "[dry-run] staged" in r.output
    assert not (tmp_path / "ws/docs/tickets/P-1/qa.md").exists()
    assert run(t, "read_file", path="docs/tickets/P-1/qa.md").output == "# Uji"
    assert "qa.md" in run(t, "list_dir", path="docs/tickets/P-1").output
    loc = t.locate(RUN, "docs/tickets/P-1/qa.md")
    assert loc is not None and "/.agent/staged/" in loc
    run(t, "write_file", dry_run=False, path="docs/x.md", content="real")
    assert (tmp_path / "ws/docs/x.md").read_text() == "real"
    assert t.locate(RUN, "docs/missing.md") is None


def test_runtime_state_is_not_writable_but_work_folder_is(tmp_path: Path) -> None:
    t = make(tmp_path)
    assert run(t, "write_file", dry_run=False, path=".agent/runs/r1/events.jsonl", content="{}").is_error
    assert not run(t, "write_file", dry_run=False, path=".agent/work/P-1/tiket.md", content="x").is_error


def test_commands_run_without_a_shell(tmp_path: Path) -> None:
    t = make(tmp_path)
    r = run(t, "run_command", argv=["echo", "$HOME;", "touch", "pwned"])
    assert r.output.startswith("exit=0") and "$HOME; touch pwned" in r.output
    assert not (tmp_path / "ws/pwned").exists()


def test_command_environment_is_scrubbed_and_output_redacted(tmp_path: Path) -> None:
    t = make(tmp_path)
    out = run(
        t,
        "run_command",
        argv=[
            sys.executable,
            "-c",
            "import os; print(sorted(os.environ)); print(os.environ.get('QA_USER1_PASSWORD'))",
        ],
    ).output
    assert "ANTHROPIC_API_KEY" not in out and "OTHER" not in out
    assert "QA_USER1_PASSWORD" in out and "hunter2-pw" not in out and "***QA_USER1_PASSWORD***" in out


def test_secret_values_in_files_are_redacted(tmp_path: Path) -> None:
    t = make(tmp_path)
    (tmp_path / "ws/docs/leak.md").write_text(f"token {SECRET} here")
    out = run(t, "read_file", path="docs/leak.md").output
    assert SECRET not in out and "***ANTHROPIC_API_KEY***" in out


def test_network_hosts_are_allowlisted(tmp_path: Path) -> None:
    t = make(tmp_path)
    r = run(t, "run_command", argv=["echo", "https://evil.example.com/x"])
    assert r.is_error and "evil.example.com" in r.output
    assert not run(t, "run_command", argv=["echo", "--base-url=http://localhost:8080/api"]).is_error


def test_mutating_commands_are_simulated_in_dry_run(tmp_path: Path) -> None:
    t = make(tmp_path)
    assert run(t, "run_command", argv=["git", "push", "origin", "qa/P-1"]).output.startswith(
        "[dry-run] would run"
    )


def test_failures_timeouts_and_missing_commands_are_errors(tmp_path: Path) -> None:
    t = make(tmp_path, command_timeout_seconds=1)
    assert run(t, "run_command", argv=[sys.executable, "-c", "import sys; sys.exit(3)"]).output.startswith(
        "exit=3"
    )
    assert (
        "timed out" in run(t, "run_command", argv=[sys.executable, "-c", "import time; time.sleep(5)"]).output
    )
    assert "command not found" in run(t, "run_command", argv=["no-such-binary-xyz"]).output


def test_aliases_expand(tmp_path: Path) -> None:
    t = make(tmp_path, command_aliases={"qa-check": (sys.executable, str(REPO / "bin/qa-check.py"))})
    r = run(t, "run_command", argv=["qa-check", "nope", "x"])
    assert r.is_error and r.output.startswith("exit=2")


def test_large_output_is_truncated_and_marked(tmp_path: Path) -> None:
    t = make(tmp_path, max_output_chars=100)
    (tmp_path / "ws/docs/big.md").write_text("x" * 500)
    r = run(t, "read_file", path="docs/big.md")
    assert r.truncated and r.output.endswith("[truncated: 400 more characters not shown]")


def test_search_skips_denied_and_staged_files(tmp_path: Path) -> None:
    t = make(tmp_path, read_deny=(".env",))
    run(t, "write_file", path="docs/staged.md", content="needle")
    (tmp_path / "ws/docs/a.md").write_text("one\nneedle here\n")
    out = run(t, "search_text", pattern="needle|sk-ant").output
    assert "docs/a.md:2: needle here" in out and ".env" not in out and "staged" not in out


def test_ticket_tools_never_set_done(tmp_path: Path) -> None:
    t = make(tmp_path)
    (tmp_path / "ws/.agent/tickets").mkdir(parents=True)
    (tmp_path / "ws/.agent/tickets/P-1.json").write_text(
        json.dumps(
            {
                "id": "P-1",
                "title": "Ubah alamat",
                "status": "ready_to_review",
                "body": "AC1 ...",
                "comments": [],
            }
        )
    )
    assert "status: ready_to_review" in run(t, "ticket_read", ticket_id="P-1").output
    assert run(t, "ticket_update", ticket_id="P-1", action="comment", text="hi").output.startswith(
        "[dry-run]"
    )
    run(t, "ticket_update", dry_run=False, ticket_id="P-1", action="comment", text="halo")
    run(t, "ticket_update", dry_run=False, ticket_id="P-1", action="set_in_testing")
    created = run(
        t, "ticket_update", dry_run=False, ticket_id="P-1", action="create_bug", title="b", text="steps"
    )
    data = json.loads((tmp_path / "ws/.agent/tickets/P-1.json").read_text())
    assert data["comments"] == ["halo"] and data["status"] == "in_testing" and "BUG-1" in created.output
    store = LocalTicketPlatform(tmp_path / "ws/.agent/tickets")
    with pytest.raises(TicketPlatformError):
        store.set_status("P-1", "done")
    assert run(t, "ticket_read", ticket_id="P-404").is_error


def test_local_docs_publish_returns_a_workspace_link(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "docs").mkdir(parents=True)
    (ws / "docs/qa.md").write_text("x")
    docs = LocalDocsPlatform(ws)
    assert docs.publish("Uji", "docs/qa.md") == "docs/qa.md"
    with pytest.raises(FileNotFoundError):
        docs.publish("x", "../etc/passwd")


def test_validator_checks_staged_docs_with_real_evidence(tmp_path: Path) -> None:
    t = make(tmp_path)
    ws = tmp_path / "ws"
    v = QaCheckValidator(REPO, ws)
    report = (REPO / "templates/qa.md").read_text()
    run(t, "write_file", path=".agent/work/P-1/qa.md", content=report)
    loc = t.locate(RUN, ".agent/work/P-1/qa.md")
    assert loc is not None
    problems = v.problems("r1", loc, "report")
    assert problems and any("placeholder" in p for p in problems)
    assert v.problems("r1", loc, "exists") == ()
    assert v.problems("r1", str(ws / "nope.md"), "exists") == (f"{ws / 'nope.md'} is missing or empty",)
    assert v.problems("r1", loc, "nope") == ("unknown check 'nope'",)


def test_validator_passes_a_valid_staged_report_using_real_screenshots(tmp_path: Path) -> None:
    t = make(tmp_path)
    ws = tmp_path / "ws"
    (ws / ".agent/work/P-1/img").mkdir(parents=True)
    (ws / ".agent/work/P-1/img/TC1-01.png").write_bytes(b"png")
    report = """# Uji P-1 — ubah alamat

- Tiket: P-1
- Role: mobile
- Build: 1234
- Lingkungan: staging
- Penguji: Yanti (QA1)
- Test case disusun tanpa diff: ya

## Rekomendasi
**Rekomendasi: Lolos**

## Acceptance criteria
| AC | Isi | Hasil |
|---|---|---|
| AC1 | simpan | Lulus |

## Test case
| TC | AC | Jenis | Langkah | Harapan | Hasil | Bukti |
|---|---|---|---|---|---|---|
| TC1 | AC1 | normal | simpan | tersimpan | Lulus | img/TC1-01.png |
| TC2 | AC1 | batas | 50 huruf | diterima | Lulus | img/TC1-01.png |

## Uji eksploratif
Batas waktu: 30 menit

## Bug
Tidak ada.
"""
    run(t, "write_file", path=".agent/work/P-1/qa.md", content=report)
    loc = t.locate(RUN, ".agent/work/P-1/qa.md")
    assert loc is not None and QaCheckValidator(REPO, ws).problems("r1", loc, "report") == ()
