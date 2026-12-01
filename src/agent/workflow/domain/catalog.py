"""Role, Skill, FlowStep, SkillFlow: the specs (`agents/`, `skills/`) as immutable domain objects."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Role:
    """`agents/qa-<role>.md`: name, declared model alias, description, instructions, must-not list."""

    name: str
    description: str
    instructions: str
    model_alias: str = ""
    must_not: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.name.startswith("qa-"):
            raise ValueError(f"QA role names start with 'qa-': {self.name!r}")
        if not self.instructions.strip():
            raise ValueError(f"role {self.name} has no instructions")


@dataclass(frozen=True)
class Skill:
    """`skills/<name>/SKILL.md`. `is_flow` marks the five commands (skill flows)."""

    name: str
    description: str
    instructions: str
    is_flow: bool = False

    def __post_init__(self) -> None:
        if not self.name or not self.instructions.strip():
            raise ValueError(f"skill {self.name!r} needs a name and instructions")


@dataclass(frozen=True)
class FlowStep:
    """One position of a flow: which role runs which skills, what it reads and what it hands off."""

    name: str
    role: str
    skills: tuple[str, ...]
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    next_role: str = ""
    profiles: tuple[str, ...] = ()  # policy profiles for this step, e.g. ("blind",) or ("audit",)
    checks: tuple[tuple[str, str], ...] = ()  # (output, check kind) for the handoff validator

    def __post_init__(self) -> None:
        if not self.skills:
            raise ValueError(f"step {self.name} runs no skill")
        unknown = [o for o, _ in self.checks if o not in self.outputs]
        if unknown:
            raise ValueError(f"step {self.name} checks outputs it does not produce: {unknown}")

    def check_for(self, output: str) -> str:
        return dict(self.checks).get(output, "exists")


@dataclass(frozen=True)
class SkillFlow:
    """A command such as `develop-tiket`: ordered steps. Invariant: every input is available when needed."""

    name: str
    steps: tuple[FlowStep, ...]
    external_inputs: tuple[str, ...] = ()  # available before the first step (e.g. the ticket id)

    def __post_init__(self) -> None:
        if not self.steps:
            raise ValueError(f"flow {self.name} has no steps")
        names = [s.name for s in self.steps]
        if len(set(names)) != len(names):
            raise ValueError(f"flow {self.name} has duplicate step names")
        available = set(self.external_inputs)
        for s in self.steps:
            missing = [i for i in s.inputs if i not in available]
            if missing:
                raise ValueError(f"flow {self.name}, step {s.name}: inputs not produced earlier: {missing}")
            available.update(s.outputs)

    def step(self, name: str) -> FlowStep:
        for s in self.steps:
            if s.name == name:
                return s
        raise KeyError(f"flow {self.name} has no step {name}")

    def after(self, name: str) -> FlowStep | None:
        names = [s.name for s in self.steps]
        i = names.index(name)
        return self.steps[i + 1] if i + 1 < len(self.steps) else None

    def problems(self, roles: frozenset[str], skills: frozenset[str]) -> list[str]:
        """Cross-check against the loaded specs; empty list = consistent."""
        out: list[str] = []
        for s in self.steps:
            if s.role not in roles:
                out.append(f"{self.name}/{s.name}: unknown role {s.role}")
            if s.next_role and s.next_role not in roles:
                out.append(f"{self.name}/{s.name}: unknown next role {s.next_role}")
            out += [f"{self.name}/{s.name}: unknown skill {k}" for k in s.skills if k not in skills]
        return out
