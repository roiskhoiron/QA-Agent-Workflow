"""Load config/runtime.yaml (strict: unknown keys and wrong types are errors that name the field)."""

from __future__ import annotations

from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import yaml

from agent.shared.config_error import ConfigError


@dataclass(frozen=True)
class ModelConfig:
    provider: str = "anthropic"
    name: str = "claude-opus-5-5"
    effort: str = "high"
    max_output_tokens: int = 16000
    timeout_seconds: int = 600
    max_retries: int = 3
    refusal_fallbacks: str = "default"
    api_key_env: str = "ANTHROPIC_API_KEY"
    price_per_mtok: dict[str, float] | None = None


@dataclass(frozen=True)
class RunConfig:
    dry_run: bool = True
    max_steps: int = 40
    max_input_tokens: int = 2_000_000
    max_output_tokens: int = 200_000
    context_tokens: int = 200_000
    retry_limit: int = 2
    max_denials_in_a_row: int = 3


@dataclass(frozen=True)
class ToolsConfig:
    max_output_chars: int = 20000
    command_timeout_seconds: int = 300
    command_aliases: dict[str, list[str]] | None = None
    env_passthrough: list[str] | None = None
    read_deny: list[str] | None = None


@dataclass(frozen=True)
class NetworkConfig:
    allowed_hosts: list[str] | None = None


@dataclass(frozen=True)
class PlatformsConfig:
    ticket: str = "local"
    docs: str = "local"


@dataclass(frozen=True)
class SecretsConfig:
    env_patterns: list[str] | None = None
    value_patterns: list[str] | None = None


@dataclass(frozen=True)
class RuntimeConfig:
    model: ModelConfig
    run: RunConfig
    tools: ToolsConfig
    network: NetworkConfig
    platforms: PlatformsConfig
    secrets: SecretsConfig


SECTIONS: dict[str, type[Any]] = {
    "model": ModelConfig,
    "run": RunConfig,
    "tools": ToolsConfig,
    "network": NetworkConfig,
    "platforms": PlatformsConfig,
    "secrets": SecretsConfig,
}
CHOICES = {
    ("model", "provider"): {"anthropic", "scripted"},
    ("model", "effort"): {"low", "medium", "high", "xhigh", "max"},
    ("model", "refusal_fallbacks"): {"default", "none"},
    ("platforms", "ticket"): {"local"},
    ("platforms", "docs"): {"local"},
}


def load_runtime_config(path: Path) -> RuntimeConfig:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"{path}: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: must be a mapping")
    unknown = set(data) - set(SECTIONS)
    if unknown:
        raise ConfigError(f"{path.name}: unknown sections {sorted(unknown)}; known: {sorted(SECTIONS)}")
    built: dict[str, Any] = {}
    for section, cls in SECTIONS.items():
        values = data.get(section) or {}
        if not isinstance(values, dict):
            raise ConfigError(f"{path.name}: {section} must be a mapping")
        known = {f.name: f for f in fields(cls)}
        bad = set(values) - set(known)
        if bad:
            raise ConfigError(f"{path.name}: {section}: unknown keys {sorted(bad)}; known: {sorted(known)}")
        for key, value in values.items():
            wanted = _type_ok(value, getattr(cls(), key), str(known[key].type))
            if wanted:
                raise ConfigError(f"{path.name}: {section}.{key} must be {wanted}, not {value!r}")
            choices = CHOICES.get((section, key))
            if choices and value not in choices:
                raise ConfigError(
                    f"{path.name}: {section}.{key} must be one of {sorted(choices)}, not {value!r}"
                )
            if isinstance(value, int) and not isinstance(value, bool) and value <= 0 and key != "retry_limit":
                raise ConfigError(f"{path.name}: {section}.{key} must be positive")
        built[section] = cls(**values)
    return RuntimeConfig(**built)


def _type_ok(value: Any, default: Any, annotation: str) -> str:
    """Empty string when `value` fits the field; otherwise the expected type in words."""
    if isinstance(default, bool):
        return "" if isinstance(value, bool) else "true or false"
    if isinstance(default, int):
        return "" if isinstance(value, int) and not isinstance(value, bool) else "an integer"
    if isinstance(default, str):
        return "" if isinstance(value, str) else "a string"
    if annotation.startswith("dict"):
        return "" if isinstance(value, dict) else "a mapping"
    if annotation.startswith("list"):
        ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
        return "" if ok else "a list of strings"
    return ""
