"""ScriptedModel: a ModelPort that replays a fixed script. Used by tests and `agent eval`; no network."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from agent.execution.application.ports import ModelError, ModelRequest, ModelResponse

Turn = ModelResponse | Callable[[ModelRequest], ModelResponse]


class ScriptedModel:
    def __init__(self, turns: Sequence[Turn]) -> None:
        self.turns = list(turns)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if not self.turns:
            raise ModelError("scripted model has no more turns")
        turn = self.turns.pop(0)
        return turn(request) if callable(turn) else turn
