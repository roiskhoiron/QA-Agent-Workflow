"""Remove secret values from text before it is stored, logged, or shown to the model."""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Mapping, Sequence


class Redactor:
    def __init__(
        self, env: Mapping[str, str], env_patterns: Sequence[str], value_patterns: Sequence[str]
    ) -> None:
        self.values = sorted(
            (
                (name, v)
                for name, v in env.items()
                if len(v) >= 6 and any(fnmatch.fnmatchcase(name, p) for p in env_patterns)
            ),
            key=lambda nv: -len(nv[1]),  # longest first, so a secret containing another is fully removed
        )
        self.patterns = [re.compile(p) for p in value_patterns]

    def __call__(self, text: str) -> str:
        for name, value in self.values:
            text = text.replace(value, f"***{name}***")
        for p in self.patterns:
            text = p.sub("***REDACTED***", text)
        return text
