"""Model scripts for the scripted provider and evals (YAML list of turns, no network).

- text: "reading the ticket"
  calls: [[c1, ticket_read, {ticket_id: PROJ-1}]]   # [id, tool, arguments]
  stop: tool_use            # optional: end_turn | tool_use | max_tokens | refusal (default from calls)
  usage: [1200, 150]        # optional input/output tokens
"""

from __future__ import annotations

from typing import Any, Literal, cast

from agent.execution.application.ports import ModelResponse
from agent.execution.domain.values import TokenUsage, ToolCall
from agent.shared.config_error import ConfigError

STOPS = ("end_turn", "tool_use", "max_tokens", "refusal")


def parse_turns(data: Any, where: str) -> list[ModelResponse]:
    if not isinstance(data, list):
        raise ConfigError(f"{where}: a script is a list of turns")
    turns = []
    for i, t in enumerate(data):
        at = f"{where}[{i}]"
        if not isinstance(t, dict) or set(t) - {"text", "calls", "stop", "usage", "note"}:
            raise ConfigError(f"{at}: a turn has text, calls, stop, usage, note")
        calls = []
        for c in t.get("calls") or []:
            if not (isinstance(c, list) and len(c) == 3 and isinstance(c[2], dict)):
                raise ConfigError(f"{at}.calls: each call is [id, tool, {{arguments}}]")
            calls.append(ToolCall.of(str(c[0]), str(c[1]), c[2]))
        stop = t.get("stop") or ("tool_use" if calls else "end_turn")
        if stop not in STOPS:
            raise ConfigError(f"{at}.stop: one of {STOPS}")
        usage = t.get("usage") or [100, 20]
        turns.append(
            ModelResponse(
                str(t.get("text", "")),
                tuple(calls),
                TokenUsage(int(usage[0]), int(usage[1])),
                cast(Literal["end_turn", "tool_use", "max_tokens", "refusal"], stop),
                note=str(t.get("note", "")),
            )
        )
    return turns
