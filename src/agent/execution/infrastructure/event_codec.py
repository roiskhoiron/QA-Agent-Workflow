"""JSON codec for run events. Every event is a frozen dataclass; nested values are dataclasses,
enums, datetimes, RunId, tuples, and primitives."""

from __future__ import annotations

import dataclasses
from datetime import datetime
from enum import Enum
from typing import Any

from agent.execution.domain import events as ev
from agent.execution.domain.values import StopReason, TokenUsage, ToolCall, ToolResult
from agent.shared.ids import RunId

_CLASSES: dict[str, type[Any]] = {
    c.__name__: c
    for c in (
        ev.RunStarted,
        ev.StepCompleted,
        ev.GateRequested,
        ev.RunResumed,
        ev.HandoffProduced,
        ev.RunCompleted,
        ev.RunFailed,
        ToolCall,
        ToolResult,
        TokenUsage,
        RunId,
    )
}
_ENUMS: dict[str, type[Enum]] = {"StopReason": StopReason}


class CodecError(Exception):
    pass


def encode(value: Any) -> Any:
    if isinstance(value, datetime):
        return {"$t": "datetime", "v": value.isoformat()}
    if isinstance(value, Enum):
        return {"$t": type(value).__name__, "v": value.value}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        name = type(value).__name__
        if name not in _CLASSES:
            raise CodecError(f"cannot encode {name}")
        return {"$t": name, **{f.name: encode(getattr(value, f.name)) for f in dataclasses.fields(value)}}
    if isinstance(value, tuple | list):
        return [encode(v) for v in value]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    raise CodecError(f"cannot encode {type(value).__name__}")


def decode(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(decode(v) for v in value)
    if not isinstance(value, dict):
        return value
    tag = value.get("$t")
    if tag == "datetime":
        return datetime.fromisoformat(value["v"])
    if tag in _ENUMS:
        return _ENUMS[tag](value["v"])
    cls = _CLASSES.get(str(tag))
    if cls is None:
        raise CodecError(f"unknown type tag {tag!r}")
    return cls(**{k: decode(v) for k, v in value.items() if k != "$t"})


def encode_event(event: ev.RunEvent) -> dict[str, Any]:
    out: dict[str, Any] = encode(event)
    return out


def decode_event(data: dict[str, Any]) -> ev.RunEvent:
    event = decode(data)
    if not isinstance(
        event,
        ev.RunStarted
        | ev.StepCompleted
        | ev.GateRequested
        | ev.RunResumed
        | ev.HandoffProduced
        | ev.RunCompleted
        | ev.RunFailed,
    ):
        raise CodecError(f"not a run event: {type(event).__name__}")
    return event
