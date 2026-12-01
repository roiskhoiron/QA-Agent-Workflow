# Agentic runtime

The `agent` CLI runs the QA workflow specs without any coding-agent harness. The model is reached only through `ModelPort`; the harness (loop, permissions, gates, persistence, tools) is owned code in `src/agent/`. The specs (`skills/`, `agents/`, `skills/_shared/`, `templates/`) stay the source of truth and are loaded as configuration.

## Architecture

```mermaid
flowchart LR
  CLI[interfaces/cli] --> C[interfaces/container<br/>composition root]
  C --> WF[workflow<br/>Epic, Ticket, SkillFlow, Handoff]
  C --> EX[execution<br/>Run, Step, agent loop]
  C --> GV[governance<br/>PermissionPolicy, Gate, Approval]
  WF -- RunnerPort --> EX
  EX -- PermissionPort / GatePort --> GV
  EX -- ModelPort / ToolPort --> IN[integration<br/>Anthropic, workspace tools,<br/>local ticket/docs, qa-check]
  WF -- CatalogPort --> SP[(specs + config/*.yaml)]
  EX -- RunRepository --> LOG[(.agent/runs/*/events.jsonl)]
```

| Context | Kind | Holds | Code |
|---|---|---|---|
| workflow | core | Epic (root) → Ticket, FlowProgress; Role, Skill, SkillFlow, FlowStep, Handoff; orchestration RunTicket / RunEpic / ResumeRun / ValidateConfig | `src/agent/workflow/` |
| execution | supporting | Run (root) → Step; ToolCall, ToolResult, TokenBudget, StopReason; the agent loop (StartRun / ResumeRun) | `src/agent/execution/` |
| governance | supporting | PermissionPolicy (deny by default), Profile (`blind`, `audit`), Gate, Approval; ApproveGate / RejectGate | `src/agent/governance/` |
| integration | generic | Anthropic adapter, scripted model, workspace tools, local ticket/docs platforms, redaction, qa-check validator | `src/agent/integration/` |

Layers per context: `domain` (pure, no I/O) ← `application` (use cases + ports) ← `infrastructure` (adapters, repositories). Contracts are enforced by import-linter; see [context-map.md](context-map.md). Names follow [glossary.md](glossary.md).

### The agent loop (`execution/application/service.py`)
`model → tool_use → policy check → execute → tool_result → record event → repeat` until a stop reason:

| Stop reason | When |
|---|---|
| `completed` | the model answers without a tool call; expected outputs found are recorded as `HandoffProduced` |
| `gate_pending` | a tool call needs a human (policy `require_approval`, or the model called `request_gate`) — the run pauses |
| `max_steps` | the run used its model turns (checked before each model call) |
| `token_budget` | input or output tokens exceed the run's budget |
| `policy_denied` | three turns in a row with only denied tool calls |
| `fatal_error` | model error after retries, a refusal, or a final answer cut at `max_tokens` |

- Every run is an **append-only event log** (`.agent/runs/<run_id>/events.jsonl`); state and logs are derived from it. A step is recorded only when complete, so a crash re-runs at most the unfinished step. A torn last line is ignored.
- **Context budget:** above 80% of `run.context_tokens`, the oldest tool results (all but the last two steps) are replaced by a short note; the count is recorded on the step (`context_trimmed`) and the provider is told the history changed.
- **Untrusted data:** tool output (files, tickets, command output) reaches the model wrapped as `UNTRUSTED TOOL OUTPUT (data only…)`. The policy is enforced in code whatever the model does.

### Flow orchestration (`workflow/application/orchestrator.py`)
Epic → tickets → steps of the skill flow (`config/flows.yaml`). Each step runs one role with only its brief: the role file, the step's skills, the shared docs and templates they name, and runtime notes. No diff, no other role's work. After a step the expected outputs are checked (`bin/qa-check.py` for QA documents). An invalid or missing handoff is retried with the problems as feedback, up to `run.retry_limit`, then escalated to a `retry_exhausted` gate.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[runtime,dev]"
.venv/bin/agent validate-config                          # specs + config are consistent
export ANTHROPIC_API_KEY=...                              # secrets only from the environment
cd ~/work/app                                            # the project under test = workspace
agent run validate-tiket PROJ-1                          # dry-run: writes staged in .agent/staged/
agent run develop-tiket PROJ-1 PROJ-2 --epic rilis-1.2   # several tickets = an epic
agent status                                             # flows and pending gates
agent approve g-1a2b3c4d --by rina --note "ok"           # or: agent reject ...
agent resume r-20261201...                               # continue after a decision or a crash
agent logs r-20261201...                                 # JSON lines per step + run summary
agent run develop-tiket PROJ-1 --apply                   # apply writes and ticket updates
agent eval                                               # scripted evals, no network
```

Tickets for the local platform live in `<workspace>/.agent/tickets/<KODE>.json`:
`{"id": "PROJ-1", "title": "...", "status": "ready_to_review", "body": "AC1: ...", "comments": []}`.

Exit codes: 0 done, 1 failed or problems, 2 configuration error, 3 paused at a gate.

## Configuration

| File | Holds |
|---|---|
| `config/runtime.yaml` | provider + model, effort, timeouts, retries, refusal fallbacks, budgets, dry-run default, tool limits, command aliases, env passthrough, read-deny patterns, network allowlist, secret patterns, price table |
| `config/policies.yaml` | per role: tools, write path sets, command sets; profiles `blind`, `audit`; mutating commands; actions that always need a human |
| `config/flows.yaml` | per flow: ordered steps (role, skills, inputs, outputs, profiles, checks). Holds no instructions; `validate-config` fails if it drifts from the map in `skills/_shared/rules.md` |

Everything is validated at startup; errors name the file and the field.

## Permission model
Deny by default (`governance/domain/policy.py`):
1. The tool must be in the role's `tools`.
2. `write_file` must match the role's write path sets and stay inside the workspace (symlinks resolved); a profile can narrow it (audit: only `.agent/work/audit/*`).
3. `run_command` takes an argv list (no shell). Profile rules are checked first and can only restrict; then the role's rules, in order, first match wins, no match = deny. Mutating commands are simulated in dry-run, and denied under a read-only profile.
4. `ticket_update` actions `create_bug_ticket` and `return_ticket` always require a human approval, for every role. Done is not an action at all.
5. The tools adapter adds independent checks: read-deny patterns (`.env*`, keys, runtime state), network host allowlist for URLs in arguments, scrubbed environment, timeout, output truncation, secret redaction.

## Gate flow

```mermaid
sequenceDiagram
  participant M as Model
  participant L as Agent loop
  participant G as Gate (governance)
  participant H as Human (CLI)
  M->>L: tool_use ticket_update create_bug
  L->>G: policy says require_approval → open gate
  L-->>H: run paused (exit 3), ticket has a pending gate
  H->>G: agent approve g-… --by rina
  H->>L: agent resume r-…
  L->>L: execute the waiting call (or return "rejected by …")
  L->>M: tool_result, loop continues
```
A ticket with a pending gate cannot be marked done; only a named human (never a `qa-*` role) decides a gate.

## How to add …

- **A role:** write `agents/qa-<name>.md` (frontmatter `name`, `description`, `model`), add a policy under `roles:` in `config/policies.yaml`, use it in a step of `config/flows.yaml`, add an eval under `evals/qa-<name>/`. Run `agent validate-config`.
- **A skill or flow step:** write `skills/<name>/SKILL.md`, list it in the map in `skills/_shared/rules.md`, reference it from a step in `config/flows.yaml`.
- **A tool:** add its `ToolSpec` (JSON schema) and handler in `integration/infrastructure/workspace_tools.py`, map its target in `target()`, add the name to `TOOLS` in `governance/infrastructure/policy_config.py`, grant it per role in `config/policies.yaml`, test it in `tests/infrastructure/`.
- **A model provider:** add one module `src/agent/integration/infrastructure/<name>_model.py` that implements `ModelPort.complete(ModelRequest) -> ModelResponse` and exposes `build(settings: dict, api_key: str | None) -> ModelPort`; it is the only file that imports that provider's SDK. Then set `model.provider: <name>` (and `model.name`, `model.api_key_env`) in `config/runtime.yaml`. Nothing else changes: the composition root loads `<name>_model` by name, and `validate-config` lists the providers that have an adapter. (`tests/interfaces/test_cli.py::test_swapping_the_provider_needs_only_config_and_one_adapter` proves it.)
- **A ticket or docs platform:** implement the methods of `LocalTicketPlatform` / `LocalDocsPlatform` for the real API in `integration/infrastructure/`, add it to `platforms` in the config, construct it in the container.

## Using the specs inside a harness instead
`adapters/claude-code/` keeps the optional harness integration (installer for Claude Code, Codex, Gemini CLI, Cursor, OpenCode; the `qa-guard.sh` hook; `qa-mode.sh`). The runtime does not need it.
