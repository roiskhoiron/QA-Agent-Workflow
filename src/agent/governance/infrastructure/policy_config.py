"""Load config/policies.yaml into PermissionPolicy and Profile objects (deny by default)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from agent.governance.domain.policy import CommandRule, Effect, PathScope, PermissionPolicy, Profile
from agent.shared.config_error import ConfigError

TOOLS = {"read_file", "list_dir", "search_text", "write_file", "run_command", "ticket_read", "ticket_update"}
TOP_KEYS = {"mutating_commands", "approval_actions", "path_sets", "command_sets", "roles", "profiles"}
ROLE_KEYS = {"tools", "write", "commands", "write_requires_approval"}
PROFILE_KEYS = {"commands", "read_only", "write"}


def load_policies(path: Path) -> tuple[dict[str, PermissionPolicy], dict[str, Profile]]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"{path}: {e}") from e
    where = path.name
    _keys(data, TOP_KEYS, where)
    path_sets = {
        k: tuple(_strs(v, f"{where}: path_sets.{k}")) for k, v in (data.get("path_sets") or {}).items()
    }
    command_sets = {
        k: _rules(v, f"{where}: command_sets.{k}") for k, v in (data.get("command_sets") or {}).items()
    }
    mutating = tuple(
        CommandRule(Effect.ALLOW, tuple(_strs(p, f"{where}: mutating_commands")))
        for p in data.get("mutating_commands") or []
    )
    approval = frozenset(_strs(data.get("approval_actions") or [], f"{where}: approval_actions"))

    def scope(names: list[str], at: str) -> PathScope:
        patterns: list[str] = []
        for n in names:
            patterns += path_sets[n] if n in path_sets else _literal(n, at, path_sets)
        return PathScope(tuple(patterns))

    policies: dict[str, PermissionPolicy] = {}
    for role, spec in (data.get("roles") or {}).items():
        at = f"{where}: roles.{role}"
        _keys(spec, ROLE_KEYS, at)
        tools = set(_strs(spec.get("tools", []), f"{at}.tools"))
        if tools - TOOLS:
            raise ConfigError(f"{at}.tools: unknown tool(s) {sorted(tools - TOOLS)}; known: {sorted(TOOLS)}")
        rules: list[CommandRule] = []
        for name in _strs(spec.get("commands", []), f"{at}.commands"):
            if name not in command_sets:
                raise ConfigError(f"{at}.commands: unknown command set {name}")
            rules += command_sets[name]
        if "run_command" in tools and not rules:
            raise ConfigError(f"{at}: has run_command but no command set")
        policies[role] = PermissionPolicy(
            role,
            frozenset(tools),
            scope(_strs(spec.get("write", []), f"{at}.write"), f"{at}.write"),
            tuple(rules),
            bool(spec.get("write_requires_approval", False)),
            mutating,
            approval,
        )

    profiles: dict[str, Profile] = {}
    for name, spec in (data.get("profiles") or {}).items():
        at = f"{where}: profiles.{name}"
        _keys(spec, PROFILE_KEYS, at)
        write = spec.get("write")
        profiles[name] = Profile(
            name,
            tuple(_rules(spec.get("commands", []), f"{at}.commands")),
            bool(spec.get("read_only", False)),
            None if write is None else scope(_strs(write, f"{at}.write"), f"{at}.write"),
        )
    return policies, profiles


def _literal(name: str, at: str, sets: dict[str, tuple[str, ...]]) -> list[str]:
    if "/" not in name and "*" not in name:
        raise ConfigError(f"{at}: unknown path set {name}; known: {sorted(sets)}")
    return [name]


def _rules(value: Any, at: str) -> list[CommandRule]:
    if not isinstance(value, list):
        raise ConfigError(f"{at}: must be a list of [allow|deny, [argv...]]")
    out = []
    for i, item in enumerate(value):
        if not (isinstance(item, list) and len(item) == 2 and item[0] in ("allow", "deny")):
            raise ConfigError(f"{at}[{i}]: must be [allow|deny, [argv...]]")
        out.append(CommandRule(Effect(item[0]), tuple(_strs(item[1], f"{at}[{i}]"))))
    return out


def _keys(value: Any, allowed: set[str], at: str) -> None:
    if not isinstance(value, dict):
        raise ConfigError(f"{at}: must be a mapping")
    unknown = set(value) - allowed
    if unknown:
        raise ConfigError(f"{at}: unknown keys {sorted(unknown)}; allowed: {sorted(allowed)}")


def _strs(value: Any, at: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{at}: must be a list of strings")
    return value
