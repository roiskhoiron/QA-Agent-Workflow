from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from agent.interfaces.cli.main import main
from agent.interfaces.config import load_runtime_config
from agent.shared.config_error import ConfigError

REPO = Path(__file__).resolve().parents[2]


def write_script(path: Path, turns: list[dict[str, object]]) -> Path:
    path.write_text(yaml.safe_dump(turns))
    return path


def test_validate_config_on_the_real_specs(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["--workspace", str(tmp_path), "validate-config"]) == 0
    out = capsys.readouterr().out
    assert "11 roles, 31 skills, 5 flows, 11 policies, 2 profiles: valid" in out
    assert "no routing" in out


def test_invalid_config_exits_2(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    bad = tmp_path / "runtime.yaml"
    bad.write_text("model:\n  effort: extreme\n")
    assert main(["--workspace", str(tmp_path), "--config", str(bad), "validate-config"]) == 2
    assert "model.effort must be one of" in capsys.readouterr().err


def test_unknown_provider_is_reported_with_the_known_ones(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    cfg = tmp_path / "runtime.yaml"
    cfg.write_text("model:\n  provider: openai\n")
    assert main(["--workspace", str(tmp_path), "--config", str(cfg), "validate-config"]) == 1
    assert (
        "model.provider 'openai' has no adapter; known: ['anthropic', 'scripted']" in capsys.readouterr().out
    )


def test_swapping_the_provider_needs_only_config_and_one_adapter(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new provider = one module `integration/infrastructure/<name>_model.py` with build(); nothing else."""
    import sys
    import types

    from agent.execution.application.ports import ModelResponse
    from agent.execution.domain.values import TokenUsage

    seen: dict[str, object] = {}

    class EchoModel:
        def complete(self, request: object) -> ModelResponse:
            return ModelResponse("nothing to do", (), TokenUsage(1, 1))

    def build(settings: dict[str, object], api_key: str | None) -> EchoModel:
        seen.update(settings=settings, api_key=api_key)
        return EchoModel()

    module = types.ModuleType("agent.integration.infrastructure.echo_model")
    module.build = build  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agent.integration.infrastructure.echo_model", module)
    monkeypatch.setenv("ECHO_KEY", "k-123456")
    cfg = tmp_path / "runtime.yaml"
    cfg.write_text(
        (REPO / "config/runtime.yaml")
        .read_text()
        .replace("provider: anthropic", "provider: echo")
        .replace("api_key_env: ANTHROPIC_API_KEY", "api_key_env: ECHO_KEY")
    )
    ws = tmp_path / "ws"
    ws.mkdir()
    code = main(["--workspace", str(ws), "--config", str(cfg), "run", "audit-issue", "keranjang"])
    captured = capsys.readouterr()
    out = captured.out
    # ran with the echo provider; it writes nothing, so the step is retried and then escalated
    assert code in (1, 3) and "audit-issue" in out, captured.err
    assert seen["api_key"] == "k-123456" and seen["settings"]["provider"] == "echo"  # type: ignore[index]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("modle: {}\n", "unknown sections ['modle']"),
        ("run:\n  max_step: 3\n", "unknown keys ['max_step']"),
        ("run:\n  max_steps: three\n", "run.max_steps must be an integer"),
        ("run:\n  dry_run: 1\n", "run.dry_run must be true or false"),
        ("run:\n  max_steps: 0\n", "run.max_steps must be positive"),
        ("network:\n  allowed_hosts: localhost\n", "network.allowed_hosts must be a list of strings"),
    ],
)
def test_runtime_config_errors_name_the_field(tmp_path: Path, text: str, message: str) -> None:
    p = tmp_path / "runtime.yaml"
    p.write_text(text)
    with pytest.raises(ConfigError) as e:
        load_runtime_config(p)
    assert message in str(e.value)


def test_missing_api_key_is_a_clear_config_error(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main(["--workspace", str(tmp_path), "run", "validate-tiket", "PROJ-1"]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_run_pause_approve_resume_logs_status(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / ".agent/tickets").mkdir(parents=True)
    (ws / ".agent/tickets/PROJ-1.json").write_text(
        json.dumps(
            {
                "id": "PROJ-1",
                "title": "Ubah alamat",
                "status": "ready_to_review",
                "body": "AC1",
                "comments": [],
            }
        )
    )
    first = write_script(
        tmp_path / "first.yaml",
        [
            {"text": "reading", "calls": [["c1", "ticket_read", {"ticket_id": "PROJ-1"}]]},
            {
                "text": "AC2 is unclear",
                "calls": [["c2", "request_gate", {"kind": "unclear_ac", "reason": "AC2?"}]],
            },
        ],
    )
    base = ["--workspace", str(ws)]
    assert main([*base, "run", "validate-tiket", "PROJ-1", "--script", str(first)]) == 3
    out = capsys.readouterr().out
    assert "mode: dry-run" in out and "validate-tiket paused at step read" in out
    gate_id = out.split("gate ")[1].split(" ")[0]
    run_id = out.split("runs: ")[1].split(")")[0]

    assert main([*base, "resume", run_id, "--script", str(first)]) == 1  # gate still pending
    assert "still pending" in capsys.readouterr().err
    assert main([*base, "approve", gate_id, "--by", "qa-release"]) == 1  # agents cannot approve
    assert main([*base, "approve", gate_id, "--by", "rina", "--note", "AC2 = toast"]) == 0
    capsys.readouterr()

    rest = write_script(
        tmp_path / "rest.yaml",
        [
            {
                "text": "ok",
                "calls": [["c3", "write_file", {"path": ".agent/work/PROJ-1/tiket.md", "content": "AC1"}]],
            },
            {"text": "done"},
            {
                "text": "x",
                "calls": [
                    ["c4", "write_file", {"path": ".agent/work/PROJ-1/validasi/ac.md", "content": "a"}],
                    ["c5", "write_file", {"path": ".agent/work/PROJ-1/validasi/build.md", "content": "b"}],
                    ["c6", "write_file", {"path": ".agent/work/PROJ-1/validasi/related.md", "content": "c"}],
                ],
            },
            {"text": "done"},
            {
                "text": "x",
                "calls": [
                    [
                        "c7",
                        "write_file",
                        {
                            "path": "docs/tickets/PROJ-1/qa-validasi.md",
                            "content": (REPO / "evals/qa-validator/produces-valid-handoff.yaml")
                            .read_text()
                            .split("content: &validasi |\n")[1]
                            .split("      - [c7")[0]
                            .replace("\n            ", "\n")
                            .strip()
                            .removeprefix("            ")
                            + "\n",
                        },
                    ]
                ],
            },
            {"text": "done"},
        ],
    )
    assert main([*base, "resume", run_id, "--script", str(rest)]) == 0
    assert "validate-tiket done" in capsys.readouterr().out
    assert not (ws / "docs/tickets/PROJ-1/qa-validasi.md").exists()  # dry-run: staged only
    assert (ws / ".agent/staged/docs/tickets/PROJ-1/qa-validasi.md").is_file()

    assert main([*base, "logs", run_id]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    events = [x.get("event") for x in lines[:-1]]
    assert events[0] == "RunStarted" and "GateRequested" in events and "RunResumed" in events
    step = next(x for x in lines if x.get("event") == "StepCompleted")
    assert {"run_id", "role", "tools", "input", "output", "duration_ms", "tokens", "cost_usd"} <= set(step)
    summary = lines[-1]["summary"]
    assert (
        summary["status"] == "completed"
        and summary["gates"] == [gate_id]
        and summary["cost_usd_estimate"] > 0
    )

    assert main([*base, "status", "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["pending_gates"] == [] and status["flows"][0]["state"] == "done"
    assert len(status["flows"][0]["run_ids"]) == 3


def test_logs_redact_secrets(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-ant-api03-verysecretvalue"
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "leak.md").write_text(f"key={secret}")
    script = write_script(
        tmp_path / "s.yaml",
        [
            {"text": "reading", "calls": [["c1", "read_file", {"path": "leak.md"}]]},
            {"text": "done"},
        ],
    )
    assert main(["--workspace", str(ws), "run", "audit-issue", "leak", "--script", str(script)]) in (0, 1, 3)
    run_id = capsys.readouterr().out.split("runs: ")[1].split(",")[0].split(")")[0]
    assert main(["--workspace", str(ws), "logs", run_id]) == 0
    out = capsys.readouterr().out
    assert secret not in out and "***ANTHROPIC_API_KEY***" in out
    log = (ws / ".agent/runs" / run_id / "events.jsonl").read_text()
    assert secret not in log
