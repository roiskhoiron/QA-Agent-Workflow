"""Load the specs as configuration: agents/*.md, skills/*/SKILL.md, skills/_shared/*.md, templates/*.md,
and config/flows.yaml. Cross-check flows.yaml against the flow → skill-set map in rules.md."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from agent.shared.config_error import ConfigError
from agent.workflow.application.ports import SpecCatalog
from agent.workflow.domain.catalog import FlowStep, Role, Skill, SkillFlow

STEP_KEYS = {"name", "role", "skills", "inputs", "outputs", "next_role", "profiles", "checks"}
CHECK_KINDS = {"exists", "validasi", "report", "report --final", "bug", "signoff"}


def split_frontmatter(text: str, source: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        raise ConfigError(f"{source}: missing frontmatter (--- ... ---)")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ConfigError(f"{source}: frontmatter is not closed")
    meta: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ConfigError(f"{source}: frontmatter line without ':': {line!r}")
        meta[key.strip()] = value.strip().strip('"')
    return meta, text[end + 5 :].strip()


def must_not(body: str) -> tuple[str, ...]:
    m = re.search(r"^## (Tidak boleh|Tidak pernah)\s*$(.*?)(?=^## |\Z)", body, re.M | re.S)
    if not m:
        return ()
    return tuple(line[2:].strip() for line in m.group(2).splitlines() if line.startswith("- "))


def rules_map(rules: str) -> dict[tuple[str, ...], tuple[str, ...]]:
    """`## Skill flow dan skill set` table: (flow names) → skills."""
    m = re.search(r"^## Skill flow dan skill set\s*$(.*?)(?=^## |\Z)", rules, re.M | re.S)
    if not m:
        raise ConfigError("skills/_shared/rules.md: section '## Skill flow dan skill set' not found")
    out: dict[tuple[str, ...], tuple[str, ...]] = {}
    for line in m.group(1).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 2 or not cells[0].startswith("`/"):
            continue
        flows = tuple(re.findall(r"`/([a-z0-9-]+)", cells[0]))
        out[flows] = tuple(re.findall(r"`([a-z0-9-]+)`", cells[1]))
    if not out:
        raise ConfigError("skills/_shared/rules.md: the flow → skill-set table is empty")
    return out


class SpecCatalogLoader:
    """CatalogPort over the spec files in `spec_root`."""

    def __init__(self, spec_root: Path, flows_file: Path) -> None:
        self.root, self.flows_file = spec_root, flows_file

    def load(self) -> SpecCatalog:
        problems: list[str] = []
        roles = self._roles(problems)
        skills = self._skills(problems)
        shared = {
            p.name: p.read_text(encoding="utf-8") for p in sorted((self.root / "skills/_shared").glob("*.md"))
        }
        templates = {
            p.name: p.read_text(encoding="utf-8") for p in sorted((self.root / "templates").glob("*.md"))
        }
        if "rules.md" not in shared:
            raise ConfigError(f"{self.root}/skills/_shared/rules.md not found")
        mapping = rules_map(shared["rules.md"])
        flow_names = {f for fs in mapping for f in fs}
        skills = {n: Skill(s.name, s.description, s.instructions, n in flow_names) for n, s in skills.items()}
        flows, replaced = self._flows(problems)
        for flow_group, skill_set in mapping.items():
            used = {k for f in flow_group if f in flows for s in flows[f].steps for k in s.skills}
            for k in skill_set:
                if k not in used and k not in replaced:
                    problems.append(
                        f"rules.md lists skill {k} for /{' and /'.join(flow_group)}, "
                        "but config/flows.yaml never runs it"
                    )
        problems += [
            f"config/flows.yaml: flow {f} is not a skill flow in rules.md"
            for f in sorted(set(flows) - flow_names)
        ]
        return SpecCatalog(roles, skills, flows, shared, templates, tuple(problems))

    def _roles(self, problems: list[str]) -> dict[str, Role]:
        roles: dict[str, Role] = {}
        files = sorted((self.root / "agents").glob("*.md"))
        if not files:
            raise ConfigError(f"no role files in {self.root}/agents")
        for p in files:
            meta, body = split_frontmatter(p.read_text(encoding="utf-8"), str(p))
            name = meta.get("name", "")
            if name != p.stem:
                problems.append(f"{p.name}: frontmatter name {name!r} differs from the file name")
            try:
                roles[name] = Role(
                    name, meta.get("description", ""), body, meta.get("model", ""), must_not(body)
                )
            except ValueError as e:
                problems.append(f"{p.name}: {e}")
        return roles

    def _skills(self, problems: list[str]) -> dict[str, Skill]:
        skills: dict[str, Skill] = {}
        for p in sorted((self.root / "skills").glob("*/SKILL.md")):
            if p.parent.name.startswith("_"):
                continue
            meta, body = split_frontmatter(p.read_text(encoding="utf-8"), str(p))
            name = meta.get("name", "")
            if name != p.parent.name:
                problems.append(f"skills/{p.parent.name}: frontmatter name {name!r} differs from the folder")
                continue
            skills[name] = Skill(name, meta.get("description", ""), body)
        return skills

    def _flows(self, problems: list[str]) -> tuple[dict[str, SkillFlow], set[str]]:
        try:
            data = yaml.safe_load(self.flows_file.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as e:
            raise ConfigError(f"{self.flows_file}: {e}") from e
        if not isinstance(data, dict) or not isinstance(data.get("flows"), dict):
            raise ConfigError(f"{self.flows_file}: needs a top-level 'flows' mapping")
        unknown = set(data) - {"flows", "replaced_by_config"}
        if unknown:
            raise ConfigError(f"{self.flows_file}: unknown keys {sorted(unknown)}")
        flows: dict[str, SkillFlow] = {}
        for name, spec in data["flows"].items():
            where = f"{self.flows_file.name}: flows.{name}"
            try:
                flows[name] = SkillFlow(
                    name,
                    tuple(
                        self._step(f"{where}.steps[{i}]", s)
                        for i, s in enumerate(_list(spec, "steps", where))
                    ),
                    tuple(_strs(spec.get("external_inputs", []), f"{where}.external_inputs")),
                )
            except (ValueError, ConfigError) as e:
                problems.append(f"{where}: {e}")
        return flows, set(_strs(data.get("replaced_by_config", []), "replaced_by_config"))

    @staticmethod
    def _step(where: str, s: Any) -> FlowStep:
        if not isinstance(s, dict):
            raise ConfigError(f"{where}: a step must be a mapping")
        unknown = set(s) - STEP_KEYS
        if unknown:
            raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")
        checks = s.get("checks", {}) or {}
        if not isinstance(checks, dict):
            raise ConfigError(f"{where}.checks: must map output → check kind")
        bad = {k: v for k, v in checks.items() if v not in CHECK_KINDS}
        if bad:
            raise ConfigError(f"{where}.checks: unknown check kind(s) {bad}; known: {sorted(CHECK_KINDS)}")
        return FlowStep(
            str(s.get("name", "")),
            str(s.get("role", "")),
            tuple(_strs(s.get("skills", []), f"{where}.skills")),
            tuple(_strs(s.get("inputs", []), f"{where}.inputs")),
            tuple(_strs(s.get("outputs", []), f"{where}.outputs")),
            str(s.get("next_role", "")),
            tuple(_strs(s.get("profiles", []), f"{where}.profiles")),
            tuple((str(k), str(v)) for k, v in checks.items()),
        )


def _list(spec: Any, key: str, where: str) -> list[Any]:
    if not isinstance(spec, dict) or not isinstance(spec.get(key), list):
        raise ConfigError(f"{where}: '{key}' must be a list")
    value: list[Any] = spec[key]
    return value


def _strs(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where}: must be a list of strings")
    return value
