"""ScriptedModel: a ModelPort that replays a fixed script. Used by tests and `agent eval`; no network."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from agent.execution.application.ports import ModelError, ModelRequest, ModelResponse
from agent.shared.config_error import ConfigError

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


def build(settings: dict[str, object], api_key: str | None) -> ScriptedModel:
    """Provider factory (config: model.provider = scripted); turns come from `agent ... --script <file>`."""
    raise ConfigError("model.provider 'scripted' needs its turns: pass --script <file>")
