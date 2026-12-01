"""`agent` command line. Exit codes: 0 done, 1 failed or problems found, 2 configuration/usage error,
3 paused at a gate (a human decision is needed)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from agent.execution.application.service import RunNotResumable
from agent.governance.application.services import GateNotFound
from agent.governance.domain.gate import GateError
from agent.integration.infrastructure.scripted_model import ScriptedModel
from agent.interfaces.container import Runtime, build_runtime
from agent.interfaces.observability import run_summary, step_lines, to_jsonl
from agent.interfaces.scripts import parse_turns
from agent.shared.config_error import ConfigError
from agent.shared.ids import RunId
from agent.workflow.application.orchestrator import FlowReport, WorkflowError
from agent.workflow.domain.ticket import TicketError

EXIT = {"done": 0, "completed": 0, "paused": 3, "stopped": 1, "running": 1, "failed": 1}


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    except (WorkflowError, TicketError, GateError, GateNotFound, RunNotResumable, KeyError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent", description="QA agent runtime: runs the QA workflow specs.")
    p.add_argument("--specs", type=Path, help="spec root (default: this repository)")
    p.add_argument("--workspace", type=Path, help="project folder under test (default: current folder)")
    p.add_argument("--config", type=Path, help="runtime config (default: <specs>/config/runtime.yaml)")
    sub = p.add_subparsers(required=True, metavar="command")

    def cmd(name: str, handler: Any, help_text: str) -> argparse.ArgumentParser:
        c = sub.add_parser(name, help=help_text, description=help_text)
        c.set_defaults(handler=handler)
        return c

    cmd("validate-config", validate, "Load the specs and config and report every problem.")
    r = cmd("run", run, "Run a skill flow for one ticket, or for several as an epic. Dry-run unless --apply.")
    r.add_argument("flow")
    r.add_argument("subjects", nargs="+", metavar="subject", help="ticket code(s) or audit slug")
    r.add_argument("--epic", help="epic id (default: one epic per ticket)")
    r.add_argument("--apply", action="store_true", help="apply writes and state changes (default: dry-run)")
    r.add_argument("--script", type=Path, help="use a scripted model (YAML turns) instead of the provider")
    s = cmd(
        "resume", resume, "Continue the flow of a run after its gate was decided or after an interruption."
    )
    s.add_argument("run_id")
    s.add_argument("--script", type=Path)
    for name, handler in (("approve", approve), ("reject", reject)):
        g = cmd(name, handler, f"{name.capitalize()} a pending gate as a named human.")
        g.add_argument("gate_id")
        g.add_argument("--by", required=True, help="your name (a person, not an agent role)")
        g.add_argument("--note", default="")
    st = cmd("status", status, "Show flows per ticket and the pending gates.")
    st.add_argument("--json", action="store_true")
    lg = cmd("logs", logs, "Print the run's steps as JSON lines, then its summary.")
    lg.add_argument("run_id")
    lg.add_argument("--summary", action="store_true", help="print only the summary")
    ev = cmd("eval", evaluate, "Run the evals (scripted model, no network).")
    ev.add_argument("--role", help="only this role's evals")
    ev.add_argument("--evals", type=Path, help="eval folder (default: <specs>/evals)")
    return p


def _runtime(args: argparse.Namespace, *, dry_run: bool | None = None) -> Runtime:
    script = getattr(args, "script", None)
    model = (
        ScriptedModel(parse_turns(yaml.safe_load(script.read_text(encoding="utf-8")), str(script)))
        if script
        else None
    )
    return build_runtime(args.specs, args.workspace, args.config, dry_run=dry_run, model=model)


def validate(args: argparse.Namespace) -> int:
    rt = _runtime(args)
    problems = rt.problems()
    for p in problems:
        print(f"problem: {p}")
    for n in rt.notes():
        print(f"note: {n}")
    print(
        f"{len(rt.catalog.roles)} roles, {len(rt.catalog.skills)} skills, {len(rt.catalog.flows)} flows, "
        f"{len(rt.policies)} policies, {len(rt.profiles)} profiles: {'INVALID' if problems else 'valid'}"
    )
    return 1 if problems else 0


def run(args: argparse.Namespace) -> int:
    rt = _runtime(args, dry_run=False if args.apply else None)
    if rt.problems():
        raise ConfigError("configuration is invalid; run `agent validate-config`")
    rt.model  # noqa: B018 - fail early (missing API key) before anything is printed or started
    print(f"mode: {'dry-run (writes staged under .agent/staged/)' if rt.dry_run else 'APPLY'}")
    if len(args.subjects) > 1 or args.epic:
        reports = rt.workflow.run_epic(
            args.epic or f"epic-{args.subjects[0]}", args.flow, list(args.subjects)
        )
    else:
        reports = [rt.workflow.run_ticket(args.flow, args.subjects[0])]
    for r in reports:
        _print_report(r, rt)
    return max(EXIT.get(r.state, 1) for r in reports)


def resume(args: argparse.Namespace) -> int:
    rt = _runtime(args)
    report = rt.workflow.resume(args.run_id)
    _print_report(report, rt)
    return EXIT.get(report.state, 1)


def approve(args: argparse.Namespace) -> int:
    return _decide(args, True)


def reject(args: argparse.Namespace) -> int:
    return _decide(args, False)


def _decide(args: argparse.Namespace, approved: bool) -> int:
    rt = _runtime(args)
    gate = rt.gates.get(args.gate_id)
    print(f"gate {gate.gate_id} ({gate.kind.value}) for {gate.subject}, run {gate.run_id}: {gate.reason}")
    (rt.gates.approve if approved else rt.gates.reject)(args.gate_id, args.by, args.note)
    print(f"{'approved' if approved else 'rejected'} by {args.by}. Continue with: agent resume {gate.run_id}")
    return 0


def status(args: argparse.Namespace) -> int:
    rt = _runtime(args)
    rows = [
        rt.workflow.report(e, t).__dict__ for e in rt.epics.all() for t in e.tickets.values() if t.progress
    ]
    pending = [
        {
            "gate_id": g.gate_id,
            "kind": g.kind.value,
            "subject": g.subject,
            "run_id": str(g.run_id),
            "reason": g.reason,
        }
        for g in rt.gates.pending()
    ]
    if args.json:
        print(json.dumps({"flows": rows, "pending_gates": pending}, ensure_ascii=False, indent=2))
        return 0
    for r in rows:
        print(
            f"{r['epic_id']}  {r['subject']}  {r['flow']}  {r['state']}  step={r['step']}  "
            f"runs={len(r['run_ids'])}{'  gate=' + r['gate_id'] if r['gate_id'] else ''}"
        )
    for g in pending:
        print(f"pending gate {g['gate_id']} ({g['kind']}) {g['subject']}: {g['reason']}")
    if not rows and not pending:
        print("nothing yet")
    return 0


def logs(args: argparse.Namespace) -> int:
    rt = _runtime(args)
    events = rt.runs.load(RunId(args.run_id))
    prices = rt.config.model.price_per_mtok
    if not args.summary:
        sys.stdout.write(to_jsonl(step_lines(events, prices, rt.redact)))
    print(json.dumps({"summary": run_summary(events, prices)}, ensure_ascii=False))
    return 0


def evaluate(args: argparse.Namespace) -> int:
    from agent.interfaces.evals import run_evals

    root = (args.specs or build_runtime(args.specs, args.workspace, args.config).spec_root).resolve()
    results = run_evals(root, args.evals or root / "evals", role=args.role, config_path=args.config)
    for r in results:
        print(
            f"{'PASS' if r.passed else 'FAIL'}  {r.role}/{r.name}"
            + ("" if r.passed else f"\n      {r.detail}")
        )
    failed = sum(not r.passed for r in results)
    print(f"{len(results) - failed}/{len(results)} evals passed")
    return 1 if failed or not results else 0


def _print_report(r: FlowReport, rt: Runtime) -> None:
    print(f"{r.subject}: {r.flow} {r.state} at step {r.step} (runs: {', '.join(r.run_ids) or '-'})")
    if r.gate_id:
        g = rt.gates.get(r.gate_id)
        print(f"  waiting for a human: gate {g.gate_id} ({g.kind.value}) {g.reason}")
        print(
            f"  decide with: agent approve {g.gate_id} --by <name>  |  agent reject {g.gate_id} --by <name>"
        )
    if r.note and r.state != "done":
        print(f"  note: {r.note}")


if __name__ == "__main__":
    sys.exit(main())
