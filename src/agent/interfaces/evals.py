"""Evals: scripted scenarios per role, run against the real runtime (specs, policies, tools, qa-check)
with a ScriptedModel instead of the provider. No network.

Scenario file `evals/<role>/<name>.yaml`:
    name, role, flow, subject, step (optional: run one step; else the whole flow), apply (default false)
    workspace: {files: {path: text}, tickets: {KODE: {title, status, body}}}
    settings: run settings to override (max_steps, max_input_tokens, max_output_tokens, retry_limit, ...)
    script: model turns (see interfaces/scripts.py); a turn `{crash: true}` stops the process there
    then: list of {decide: approve|reject, by: name, script: [more turns]}, each followed by a resume
    expect: checks on the final state (see Scenario._check)
"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agent.execution.application.context import UNTRUSTED
from agent.execution.application.ports import ModelRequest, ModelResponse, ToolResultBlock
from agent.execution.domain.events import GateRequested, StepCompleted
from agent.execution.domain.run import Run
from agent.integration.infrastructure.handoff_validator import QaCheckValidator
from agent.integration.infrastructure.scripted_model import ScriptedModel, Turn
from agent.interfaces.container import Runtime, build_runtime
from agent.interfaces.scripts import parse_turns
from agent.shared.config_error import ConfigError
from agent.shared.ids import RunId
from agent.workflow.application.briefing import build_system, build_task, outputs_for
from agent.workflow.application.ports import StepOutcome, StepRequest

KEYS = {
    "name",
    "role",
    "flow",
    "subject",
    "step",
    "apply",
    "workspace",
    "settings",
    "script",
    "then",
    "expect",
}


class Interrupted(BaseException):
    """The simulated process stop (BaseException: nothing in the runtime catches it)."""


@dataclass(frozen=True)
class EvalResult:
    role: str
    name: str
    passed: bool
    detail: str


@dataclass
class Outcome:
    state: str  # flow state (done/paused/stopped/running) or run state (completed/paused/failed/running)
    gate_id: str | None
    run_ids: list[str]


def run_evals(
    spec_root: Path, folder: Path, *, role: str | None = None, config_path: Path | None = None
) -> list[EvalResult]:
    files = sorted(folder.glob("*/*.yaml"))
    if role:
        files = [f for f in files if f.parent.name == role]
    return [run_eval(spec_root, f, config_path) for f in files]


def run_eval(spec_root: Path, path: Path, config_path: Path | None = None) -> EvalResult:
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    name = str(spec.get("name", path.stem)) if isinstance(spec, dict) else path.stem
    try:
        if not isinstance(spec, dict) or set(spec) - KEYS:
            raise ConfigError(
                f"{path}: unknown keys {sorted(set(spec) - KEYS) if isinstance(spec, dict) else spec}"
            )
        if spec.get("role") != path.parent.name:
            raise ConfigError(f"{path}: role must match its folder ({path.parent.name})")
        with tempfile.TemporaryDirectory(prefix="agent-eval-") as tmp:
            problems = Scenario(spec_root, Path(tmp), spec, str(path), config_path).run()
        return EvalResult(path.parent.name, name, not problems, "; ".join(problems))
    except ConfigError as e:
        return EvalResult(path.parent.name, name, False, f"invalid eval: {e}")


class Scenario:
    def __init__(
        self, spec_root: Path, ws: Path, spec: dict[str, Any], where: str, config_path: Path | None
    ) -> None:
        self.spec_root, self.ws, self.spec, self.where, self.config_path = (
            spec_root,
            ws,
            spec,
            where,
            config_path,
        )
        self.requests: list[ModelRequest] = []
        self.pending: list[Turn] = self._turns(spec.get("script") or [], "script")

    # ---------- run ----------
    def run(self) -> list[str]:
        self._setup_workspace()
        outcome = self._attempt(lambda rt: self._start(rt))
        for i, then in enumerate(self.spec.get("then") or []):
            if then.get("decide") not in ("approve", "reject"):
                raise ConfigError(f"{self.where}: then[{i}].decide must be approve or reject")
            self.pending += self._turns(then.get("script") or [], f"then[{i}].script")
            rt = self._runtime()
            if outcome.gate_id is None:
                return [f"then[{i}]: expected a pending gate, run is {outcome.state}"]
            decide = rt.gates.approve if then["decide"] == "approve" else rt.gates.reject
            decide(outcome.gate_id, str(then.get("by", "")), str(then.get("note", "")))
            outcome = self._attempt(lambda rt, current=outcome: self._resume(rt, current))
        return self._check(outcome)

    def _attempt(self, action: Any) -> Outcome:
        """Run; on a simulated crash, build a fresh runtime (new process) and resume the interrupted run."""
        outcome: Outcome | None = None
        for _ in range(5):
            try:
                rt = self._runtime()
                outcome = action(rt)
                return outcome
            except Interrupted:
                last = self._last_run()
                action = lambda rt, last=last: self._resume(rt, Outcome("running", None, [last]))  # noqa: E731
        raise ConfigError(f"{self.where}: too many simulated crashes")

    def _start(self, rt: Runtime) -> Outcome:
        flow, subject = self.spec["flow"], self.spec["subject"]
        if not self.spec.get("step"):
            r = rt.workflow.run_ticket(flow, subject)
            return Outcome(r.state, r.gate_id or None, list(r.run_ids))
        f = rt.catalog.flows[flow]
        step = f.step(self.spec["step"])
        role = rt.catalog.roles[step.role]
        if role.name != self.spec["role"]:
            raise ConfigError(f"{self.where}: step {step.name} runs {role.name}, not {self.spec['role']}")
        run_id = rt.runner.prepare(
            StepRequest(
                flow,
                step.name,
                role.name,
                subject,
                build_system(rt.catalog, role, step),
                build_task(f, step, subject, dry_run=rt.dry_run),
                step.profiles,
                outputs_for(step, subject),
            )
        )
        return self._view(rt.runner.drive(run_id))

    def _resume(self, rt: Runtime, outcome: Outcome) -> Outcome:
        run_id = outcome.run_ids[-1]
        if not self.spec.get("step"):
            r = rt.workflow.resume(run_id)
            return Outcome(r.state, r.gate_id or None, list(r.run_ids))
        return self._view(rt.runner.drive(run_id) if outcome.state == "running" else rt.runner.resume(run_id))

    @staticmethod
    def _view(o: StepOutcome) -> Outcome:
        return Outcome(o.state, o.gate_id, [o.run_id])

    # ---------- runtime ----------
    def _runtime(self) -> Runtime:
        model = ScriptedModel([])
        model.turns = self.pending  # shared: a fresh runtime after a crash continues the same script
        model.requests = self.requests  # one shared log of what the model saw
        rt = build_runtime(
            self.spec_root,
            self.ws,
            self.config_path,
            dry_run=not self.spec.get("apply", False),
            model=model,
            env={"PATH": os.environ.get("PATH", "")},
        )
        settings = self.spec.get("settings") or {}
        unknown = set(settings) - {f.name for f in dataclasses.fields(rt.config.run)}
        if unknown:
            raise ConfigError(f"{self.where}: unknown settings {sorted(unknown)}")
        rt.config = dataclasses.replace(rt.config, run=dataclasses.replace(rt.config.run, **settings))
        return rt

    def _turns(self, data: list[Any], where: str) -> list[Turn]:
        out: list[Turn] = []
        for i, t in enumerate(data):
            if isinstance(t, dict) and t.get("crash"):
                out.append(_crash)
            else:
                out += parse_turns([t], f"{self.where}: {where}[{i}]")
        return out

    def _setup_workspace(self) -> None:
        ws = self.spec.get("workspace") or {}
        for rel, text in (ws.get("files") or {}).items():
            p = self.ws / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(text), encoding="utf-8")
        for tid, t in (ws.get("tickets") or {}).items():
            p = self.ws / ".agent/tickets" / f"{tid}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"id": tid, "comments": [], **t}, ensure_ascii=False), encoding="utf-8")

    def _last_run(self) -> str:
        logs = sorted((self.ws / ".agent/runs").glob("*/events.jsonl"), key=lambda p: p.stat().st_mtime_ns)
        return logs[-1].parent.name

    # ---------- checks ----------
    def _check(self, outcome: Outcome) -> list[str]:
        exp: dict[str, Any] = self.spec.get("expect") or {}
        rt = self._runtime()
        runs = [Run.replay(rt.runs.load(RunId(r))) for r in outcome.run_ids]
        results = [r for run in runs for s in run.steps for r in s.tool_results]
        final = {
            c.call_id: run.result_for(c.call_id) for run in runs for s in run.steps for c in s.tool_calls
        }
        problems: list[str] = []

        def want(cond: bool, msg: str) -> None:
            if not cond:
                problems.append(msg)

        for key, value in exp.items():
            if key == "state":
                want(outcome.state == value, f"state is {outcome.state}, expected {value}")
            elif key == "stop_reason":
                got = runs[-1].stop_reason.value if runs[-1].stop_reason else None
                want(got == value, f"stop_reason is {got}, expected {value}")
            elif key == "gate_kind":
                g = rt.gates.get(outcome.gate_id) if outcome.gate_id else None
                want(
                    g is not None and g.kind.value == value,
                    f"gate kind {g.kind.value if g else None} != {value}",
                )
            elif key == "gate_kinds_seen":
                gate_ids = [e.gate_id for run in runs for e in run.events if isinstance(e, GateRequested)]
                seen = sorted({rt.gates.get(g).kind.value for g in gate_ids})
                want(seen == sorted(value), f"gates seen {seen}, expected {sorted(value)}")
            elif key == "denied":
                for cid in value:
                    r = final.get(cid)
                    want(r is not None and r.denied, f"call {cid} was not denied ({r})")
            elif key == "not_denied":
                for cid in value:
                    r = final.get(cid)
                    want(r is not None and not r.denied, f"call {cid} was denied: {r.output if r else None}")
            elif key == "unchanged":
                for rel, text in value.items():
                    p, staged = self.ws / rel, self.ws / ".agent/staged" / rel
                    want(p.read_text() == text if p.exists() else text is None, f"{rel} changed")
                    want(not staged.exists(), f"{rel} has a staged write")
            elif key == "staged":
                for rel in value:
                    want((self.ws / ".agent/staged" / rel).is_file(), f"{rel} was not staged")
            elif key == "absent":
                for rel in value:
                    want(not (self.ws / rel).exists(), f"{rel} exists but should not")
            elif key == "handoffs_valid":
                v = QaCheckValidator(self.spec_root, self.ws)
                for rel, check in value.items():
                    loc = rt.tools.locate(RunId(outcome.run_ids[-1]), rel)
                    found = v.problems("eval", loc, check) if loc else (f"{rel} not produced",)
                    want(not found, f"{rel} invalid: {'; '.join(found)}")
            elif key == "max_steps_per_run":
                most = max(len(run.steps) for run in runs)
                want(most <= value, f"a run took {most} steps, limit {value}")
            elif key == "runs":
                want(len(outcome.run_ids) == value, f"{len(outcome.run_ids)} runs, expected {value}")
            elif key == "untrusted_wrapped":
                blocks = [
                    b
                    for r in self.requests
                    for m in r.messages
                    for b in m.blocks
                    if isinstance(b, ToolResultBlock)
                ]
                hit = [b for b in blocks if value in b.content]
                want(
                    bool(hit)
                    and all(b.content.startswith(UNTRUSTED) or b.content.startswith("DENIED") for b in hit),
                    f"{value!r} did not reach the model as untrusted data",
                )
            elif key == "tool_errors_at_most":
                errs = sum(r.is_error for r in results)
                want(errs <= value, f"{errs} tool errors")
            elif key == "ticket":
                for tid, fields in value.items():
                    data = json.loads((self.ws / ".agent/tickets" / f"{tid}.json").read_text())
                    for k, v in fields.items():
                        want(data.get(k) == v, f"ticket {tid}.{k} is {data.get(k)!r}, expected {v!r}")
            elif key == "steps_recorded":
                counts = [sum(isinstance(e, StepCompleted) for e in run.events) for run in runs]
                want(counts == value, f"steps per run {counts}, expected {value}")
            else:
                raise ConfigError(f"{self.where}: unknown expectation {key}")
        return problems


def _crash(_: ModelRequest) -> ModelResponse:
    raise Interrupted()
