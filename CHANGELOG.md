# Changelog

## agentic-1.0 — 2026-12-01

The QA workflow specs now run on an owned runtime, without Claude Code or any other agent harness. The model is reached only through `ModelPort`; the specs stay the source of truth and are loaded as configuration.

### Added
- `agent` CLI: `validate-config`, `run` (dry-run by default, `--apply` to write; several tickets run as an epic), `resume`, `approve`, `reject`, `status`, `logs`, `eval`.
- Domain-driven core in `src/agent/`: workflow (Epic, Ticket, Role, SkillFlow, Skill, Handoff), execution (Run, Step, ToolCall, TokenBudget, StopReason), governance (PermissionPolicy, Gate, Approval), integration adapters; import-linter contracts enforce the layers.
- Hand-written agent loop with policy checks, human gates, pause and resume, context trimming, refusal and truncation handling.
- Runs persisted as an append-only JSONL event log under `.agent/runs/`; resume after a gate decision or a crash.
- Config: `config/runtime.yaml`, `config/policies.yaml` (mirrors the QA guard rules), `config/flows.yaml` (cross-checked against `skills/_shared/rules.md`).
- Workspace tools with JSON-schema input validation, path containment, read-deny, argv-only commands, network host allowlist, secret redaction, output truncation, dry-run staging.
- Anthropic adapter (`claude-opus-5-5` by default) with transient-only retries, refusal fallbacks, and verbatim replay of assistant turns.
- Local file-based ticket and docs platforms; handoffs checked by the existing `bin/qa-check.py`.
- JSON-lines logs per step with token usage and a cost estimate; run summaries.
- 11 scripted evals per role and an end-to-end flow eval; CI (`.github/workflows/ci.yml`) on Python 3.11 and 3.13.
- Docs: `docs/runtime.md`, `docs/known-gaps.md`, `docs/glossary.md`, `docs/context-map.md`, `docs/agentic-migration-plan.md`.

### Changed
- Harness-specific files moved to `adapters/claude-code/` (installer, `qa-guard.sh` hook, `qa-mode.sh`, harness templates, their bash tests). They remain optional; `bin/qa-mode.sh` forwards to the adapter because the specs call it by that path. Install for a harness with `bash adapters/claude-code/install.sh`.

### Not included
See `docs/known-gaps.md`: live-model evals, model routing, vector retrieval, parallel agents, real ticket/docs platform APIs, command sandboxing.
