"""Logs derived from the event log: one JSON object per step/event, and a run summary.
Nothing here is stored separately; the event log stays the single source."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

from agent.execution.domain.events import (
    GateRequested,
    HandoffProduced,
    RunCompleted,
    RunEvent,
    RunFailed,
    RunResumed,
    RunStarted,
    StepCompleted,
)
from agent.execution.domain.values import TokenUsage

Prices = dict[str, float]


def cost_usd(usage: TokenUsage, prices: Prices | None) -> float | None:
    if not prices:
        return None
    return round(
        usage.input_tokens / 1e6 * prices.get("input", 0)
        + usage.output_tokens / 1e6 * prices.get("output", 0),
        6,
    )


def _short(text: str, n: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def step_lines(
    events: Sequence[RunEvent], prices: Prices | None, redact: Callable[[str], str]
) -> list[dict[str, Any]]:
    started = next((e for e in events if isinstance(e, RunStarted)), None)
    run_id = str(started.run_id) if started else ""
    out: list[dict[str, Any]] = []
    for e in events:
        base: dict[str, Any] = {"run_id": run_id, "at": e.occurred_at.isoformat(), "event": type(e).__name__}
        if isinstance(e, RunStarted):
            base |= {
                "flow": e.flow,
                "role": e.role,
                "subject": e.subject,
                "dry_run": e.dry_run,
                "max_steps": e.max_steps,
            }
        elif isinstance(e, StepCompleted):
            base |= {
                "role": e.role,
                "step": e.index,
                "tools": [c.tool_name for c in e.tool_calls],
                "input": [redact(_short(f"{c.tool_name} {c.arguments_json}")) for c in e.tool_calls]
                or [redact(_short(e.text))],
                "output": [
                    redact(_short(("DENIED " if r.denied else "ERROR " if r.is_error else "") + r.output))
                    for r in e.tool_results
                ],
                "duration_ms": e.duration_ms,
                "tokens": {"input": e.usage.input_tokens, "output": e.usage.output_tokens},
                "cost_usd": cost_usd(e.usage, prices),
                "context_trimmed": e.context_trimmed,
            }
        elif isinstance(e, GateRequested):
            base |= {"gate_id": e.gate_id, "kind": e.kind, "reason": redact(_short(e.reason))}
        elif isinstance(e, RunResumed):
            base |= {"gate_id": e.gate_id, "approved": e.approved, "decided_by": e.decided_by}
        elif isinstance(e, HandoffProduced):
            base |= {"role": e.role, "handoff": e.name, "location": e.location}
        elif isinstance(e, RunCompleted):
            base |= {"summary": redact(_short(e.summary))}
        elif isinstance(e, RunFailed):
            base |= {"stop_reason": e.stop_reason.value, "detail": redact(_short(e.detail))}
        out.append(base)
    return out


def run_summary(events: Sequence[RunEvent], prices: Prices | None) -> dict[str, Any]:
    started = next(e for e in events if isinstance(e, RunStarted))
    steps = [e for e in events if isinstance(e, StepCompleted)]
    usage = sum((s.usage for s in steps), TokenUsage())
    last = events[-1]
    status = (
        "completed"
        if isinstance(last, RunCompleted)
        else "failed"
        if isinstance(last, RunFailed)
        else "paused"
        if isinstance(last, GateRequested)
        else "running"
    )
    return {
        "run_id": str(started.run_id),
        "flow": started.flow,
        "role": started.role,
        "subject": started.subject,
        "dry_run": started.dry_run,
        "status": status,
        "stop_reason": last.stop_reason.value
        if isinstance(last, RunFailed)
        else "completed"
        if isinstance(last, RunCompleted)
        else "gate_pending"
        if status == "paused"
        else None,
        "steps": len(steps),
        "tool_calls": sum(len(s.tool_calls) for s in steps),
        "denied": sum(r.denied for s in steps for r in s.tool_results),
        "tokens": {"input": usage.input_tokens, "output": usage.output_tokens},
        "cost_usd_estimate": cost_usd(usage, prices),
        "duration_ms": sum(s.duration_ms for s in steps),
        "gates": [e.gate_id for e in events if isinstance(e, GateRequested)],
        "handoffs": [e.name for e in events if isinstance(e, HandoffProduced)],
        "context_trimmed": sum(s.context_trimmed for s in steps),
    }


def to_jsonl(lines: Sequence[dict[str, Any]]) -> str:
    return "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
