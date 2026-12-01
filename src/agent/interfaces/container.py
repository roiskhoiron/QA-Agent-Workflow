"""Composition root: build the runtime from the spec root, the workspace, and config/runtime.yaml.

The only place that knows every context. State lives under `<workspace>/.agent/`."""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import os
import secrets
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path

from agent.execution.application.ports import ModelPort, ModelRequest, ModelResponse
from agent.execution.application.service import LoopSettings, RunService
from agent.execution.domain.values import TokenBudget
from agent.execution.infrastructure.file_run_repository import FileRunRepository
from agent.governance.application.services import GateService, PermissionService
from agent.governance.domain.policy import PermissionPolicy, Profile
from agent.governance.infrastructure.file_gate_repository import FileGateRepository
from agent.governance.infrastructure.policy_config import load_policies
from agent.integration.infrastructure.handoff_validator import QaCheckValidator
from agent.integration.infrastructure.local_platforms import LocalDocsPlatform, LocalTicketPlatform
from agent.integration.infrastructure.redaction import Redactor
from agent.integration.infrastructure.workspace_tools import ToolSettings, WorkspaceTools
from agent.interfaces.config import RuntimeConfig, load_runtime_config
from agent.interfaces.wiring import ExecutionRunner, GateEscalation
from agent.shared.ids import RunId
from agent.workflow.application.orchestrator import Workflow, validate_config
from agent.workflow.application.ports import SpecCatalog
from agent.workflow.infrastructure.file_epic_repository import FileEpicRepository
from agent.workflow.infrastructure.spec_catalog import SpecCatalogLoader

DEFAULT_SPEC_ROOT = Path(__file__).resolve().parents[3]  # repo root (src/agent/interfaces/container.py)


class _LazyModel:
    """Creates the provider adapter on the first model call, so read-only commands need no API key."""

    def __init__(self, factory: Callable[[], ModelPort]) -> None:
        self.factory = factory

    def complete(self, request: ModelRequest) -> ModelResponse:
        return self.factory().complete(request)


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


PROVIDER_PACKAGE = "agent.integration.infrastructure"


def provider_module(name: str) -> str:
    return f"{PROVIDER_PACKAGE}.{name}_model"


def provider_available(name: str) -> bool:
    module = provider_module(name)
    return module in sys.modules or importlib.util.find_spec(module) is not None


def known_providers() -> list[str]:
    import agent.integration.infrastructure as pkg

    return sorted(p.stem.removesuffix("_model") for p in Path(pkg.__path__[0]).glob("*_model.py"))


def new_run_id() -> RunId:
    return RunId(f"r-{datetime.now(UTC):%Y%m%d%H%M%S}-{secrets.token_hex(3)}")


def new_gate_id() -> str:
    return f"g-{secrets.token_hex(4)}"


@dataclass
class Runtime:
    spec_root: Path
    workspace: Path
    config: RuntimeConfig
    catalog: SpecCatalog
    policies: dict[str, PermissionPolicy]
    profiles: dict[str, Profile]
    env: Mapping[str, str]
    dry_run: bool
    model_override: ModelPort | None = None
    state: Path = field(init=False)

    def __post_init__(self) -> None:
        self.state = self.workspace / ".agent"

    # ---------- adapters ----------
    @cached_property
    def redact(self) -> Redactor:
        s = self.config.secrets
        return Redactor(self.env, s.env_patterns or [], s.value_patterns or [])

    @cached_property
    def tickets(self) -> LocalTicketPlatform:
        return LocalTicketPlatform(self.state / "tickets")

    @cached_property
    def docs(self) -> LocalDocsPlatform:
        return LocalDocsPlatform(self.workspace)

    @cached_property
    def runs(self) -> FileRunRepository:
        return FileRunRepository(self.state / "runs")

    @cached_property
    def epics(self) -> FileEpicRepository:
        return FileEpicRepository(self.state / "epics")

    @cached_property
    def gates(self) -> GateService:
        return GateService(FileGateRepository(self.state / "gates"), SystemClock(), new_gate_id)

    @cached_property
    def permissions(self) -> PermissionService:
        return PermissionService(self.policies, self.profiles)

    @cached_property
    def tools(self) -> WorkspaceTools:
        t, root = self.config.tools, str(self.spec_root)
        aliases = {
            k: tuple(a.replace("{spec_root}", root) for a in v) for k, v in (t.command_aliases or {}).items()
        }
        mutating = [r for p in self.policies.values() for r in p.mutating_commands]
        return WorkspaceTools(
            self.workspace,
            tickets=self.tickets,
            redact=self.redact,
            env=self.env,
            is_mutating=lambda argv: any(r.matches(argv) for r in mutating),
            settings=ToolSettings(
                t.max_output_chars,
                t.command_timeout_seconds,
                aliases,
                tuple(t.env_passthrough or ()),
                tuple(t.read_deny or ()),
                tuple(self.config.network.allowed_hosts or ()),
            ),
        )

    @cached_property
    def model(self) -> ModelPort:
        if self.model_override is not None:
            return self.model_override
        # The provider is chosen by config alone: model.provider = "x" loads
        # agent/integration/infrastructure/x_model.py and calls its build(settings, api_key).
        m = self.config.model
        module = importlib.import_module(provider_module(m.provider))
        key = self.env.get(m.api_key_env) if m.api_key_env else None
        model: ModelPort = module.build(dataclasses.asdict(m), key)
        return model

    # ---------- application services ----------
    @cached_property
    def run_service(self) -> RunService:
        r = self.config.run
        return RunService(
            model=_LazyModel(lambda: self.model),
            tools=self.tools,
            permissions=self.permissions,
            gates=self.gates,
            runs=self.runs,
            handoffs=self.tools,
            clock=SystemClock(),
            new_run_id=new_run_id,
            settings=LoopSettings(
                r.context_tokens, self.config.model.max_output_tokens, r.max_denials_in_a_row
            ),
        )

    @cached_property
    def runner(self) -> ExecutionRunner:
        r = self.config.run
        return ExecutionRunner(
            self.run_service, r.max_steps, TokenBudget(r.max_input_tokens, r.max_output_tokens), self.dry_run
        )

    @cached_property
    def workflow(self) -> Workflow:
        return Workflow(
            self.catalog,
            self.epics,
            self.runner,
            GateEscalation(self.gates),
            QaCheckValidator(self.spec_root, self.workspace),
            retry_limit=self.config.run.retry_limit,
            dry_run=self.dry_run,
        )

    # ---------- ValidateConfig ----------
    def problems(self) -> list[str]:
        out = validate_config(self.catalog, frozenset(self.policies), frozenset(self.profiles))
        if not (self.spec_root / "bin/qa-check.py").is_file():
            out.append(f"{self.spec_root}/bin/qa-check.py not found (handoff checks need it)")
        if not provider_available(self.config.model.provider):
            out.append(
                f"model.provider {self.config.model.provider!r} has no adapter; known: {known_providers()}"
            )
        if not self.workspace.is_dir():
            out.append(f"workspace {self.workspace} is not a folder")
        return out

    def notes(self) -> list[str]:
        declared = sorted({r.model_alias for r in self.catalog.roles.values() if r.model_alias})
        return [
            f"roles declare models {declared}; 1.0 runs every role on {self.config.model.name} (no routing)"
        ]


def build_runtime(
    spec_root: Path | None = None,
    workspace: Path | None = None,
    config_path: Path | None = None,
    *,
    dry_run: bool | None = None,
    model: ModelPort | None = None,
    env: Mapping[str, str] | None = None,
) -> Runtime:
    root = (spec_root or DEFAULT_SPEC_ROOT).resolve()
    config = load_runtime_config(config_path or root / "config/runtime.yaml")
    catalog = SpecCatalogLoader(root, root / "config/flows.yaml").load()
    policies, profiles = load_policies(root / "config/policies.yaml")
    return Runtime(
        root,
        (workspace or Path.cwd()).resolve(),
        config,
        catalog,
        policies,
        profiles,
        dict(os.environ if env is None else env),
        config.run.dry_run if dry_run is None else dry_run,
        model,
    )
