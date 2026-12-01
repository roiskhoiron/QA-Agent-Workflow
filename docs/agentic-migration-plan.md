# Agentic runtime migration plan

Goal: run the QA workflow specs with an owned runtime (`agent` CLI, Python, DDD) that reaches the model only through `ModelPort`. Specs stay the source of truth and are loaded as configuration.

Progress log (update before stopping, so work can resume):

| Phase | Status | Commit(s) |
|---|---|---|
| 0 Audit, language, plan | done; Q1 answered (QA-Agent-Workflow), Q2–Q7 proceed with the proposals in §7 | `7b930ae`, `c8933fe` |
| 1 Domain model | done | `b23108b` tooling, `96785b0` execution, `dad1fbf`+`bb92b6f` governance, `cd198e9` workflow |
| 2 Application layer | done | `911ea81`…the workflow orchestration commit (see `git log`) |
| 3 Infrastructure | not started | |
| 4 Interface, observability, evals | not started | |
| 5 Docs, release | not started | |

## 1. Repository audit

Branch base: `master` @ `1305d43`. 48 tracked files outside `skills/*/SKILL.md`, plus 31 skill files.

Classification: **SPEC** = loaded by the runtime as configuration; **SPEC\*** = spec with harness-dependent passages (the runtime loads the file and overrides those passages, listed below); **HARNESS** = harness-dependent, moves to `adapters/claude-code/`; **TOOL** = existing executable reused by the runtime; **DEV** = repo development; **MISSING** = needed by the runtime, absent today.

| Path | Class | Notes / harness dependency → runtime replacement |
|---|---|---|
| `skills/_shared/rules.md` | SPEC\* | Roles table, flow → skill-set map, gates ("Selalu berhenti dan tanya"), status rules, severity scale. Harness passages: teammates via Claude Code "tool Agent"/`SendMessage`, `qa-mode.sh` with `AGENT_LOCK_PID=$PPID`, "tool Skill", memory project (`MEMORY.md`). → runtime: sequential role dispatch (parallel agents not in 1.0), policy profiles in `Run`, `.agent/` project config instead of harness memory |
| `skills/_shared/report-format.md` | SPEC | Handoff document formats; mentions Claude Docs as an optional docs platform → `DocsPlatformPort` |
| `skills/_shared/tools.md` | SPEC | Test tools per role (Maestro, Playwright, Schemathesis), device locks → `run_command` allowlist |
| `skills/_shared/credentials.md` | SPEC | Secrets come from local files → runtime: environment variables only, redacted in logs |
| `skills/validate-tiket/SKILL.md` | SPEC\* | Flow. Harness: `$ARGUMENTS`, `/`-commands, teammates, "tool Skill" → argument binding by the CLI, sequential dispatch |
| `skills/develop-tiket/SKILL.md` | SPEC\* | Flow with an explicit step table (step, role, skills, handoff) — the richest machine-readable source. Harness: teammates, `qa-mode.sh` |
| `skills/rilis-tiket/SKILL.md`, `skills/branch-manager/SKILL.md`, `skills/audit-issue/SKILL.md` | SPEC\* | Flows; same harness passages |
| 26 × `skills/<internal>/SKILL.md` | SPEC | Internal skills: frontmatter (`name`, `description`, `argument-hint`) + instructions + "Hasil" (handoff output). `setup-board`, `setup-docs`, `write-report` mention MCP connectors as options → ports |
| 11 × `agents/qa-*.md` | SPEC | Role definitions. Frontmatter `model:` uses Claude Code aliases (`opus`, `sonnet`, `haiku`, `claude-fable-5-2`) and `tools:` (Claude Code tool names, only `qa-tester`) → runtime maps through config; tools come from policy |
| `templates/qa-validasi.md`, `qa.md`, `bug.md`, `signoff.md`, `regresi.md`, `audit.md` | SPEC | Handoff templates |
| `templates/qa.local.properties` | SPEC | Credential template → env var names |
| `bin/qa-check.py` | TOOL | Handoff validator (stdlib). Runtime calls it through a `HandoffValidator` adapter; rules stay in one place |
| `bin/device-lock.sh`, `bin/device-pick.sh`, `bin/annotate.py` | TOOL | Device locks and screenshot annotation; callable through `run_command` allowlist. `device-lock.sh` uses BSD `stat -f` (macOS only) |
| `bin/qa-mode.sh` | HARNESS | Marks a harness session by parent pid for the hook → replaced by the policy profile (`qa`/`blind`/`audit`) carried by each `Run` step |
| `hooks/qa-guard.sh` | HARNESS | PreToolUse hook (Claude Code/Codex/Gemini/Cursor JSON) → replaced by `governance.PermissionPolicy` + tool adapters; its path patterns and command rules become `config/policies.yaml` |
| `install.sh` | HARNESS | Installs skills/hooks into 5 harnesses → `adapters/claude-code/install.sh` (optional); runtime installs with `pip install -e .` |
| `templates/opencode-guard.js`, `templates/agent-instructions.md` | HARNESS | Harness glue → `adapters/claude-code/templates/` |
| `tests/install_test.sh`, `tests/guard_test.sh`, `tests/qa_mode_test.sh` | HARNESS (tests) | Move with the adapter; still run by `tests/run.sh` |
| `tests/qa_check_test.sh`, `tests/consistency_test.sh`, `tests/readme_test.sh`, `tests/lib.sh`, `tests/run.sh` | DEV | Stay; `consistency_test.sh` paths updated when files move |
| `README.md`, `docs/*.md`, `CLAUDE.md` | DEV | Docs; `CLAUDE.md` is a harness instruction file for repo maintainers (kept, harness-neutral content) |
| `.gitignore` | DEV | Add `.agent/`, `.env*`, `*.log`, caches |
| `pyproject.toml`, `src/agent/**`, `tests/unit`, `evals/`, `.importlinter`/config, `.github/workflows/ci.yml` | MISSING | Runtime code, packaging, CI |
| `config/runtime.yaml` | MISSING | Provider, model, timeouts, budgets, max_steps, workspace root, network allowlist, ticket/docs platform = `local`, price table for cost estimates |
| `config/policies.yaml` | MISSING | Per-role allowed tools, path scope, command allowlist, write-requires-approval, profiles `qa`/`blind`/`audit`. Derived from `rules.md` + `qa-guard.sh`; `validate-config` cross-checks it against the specs |
| `config/flows.yaml` | MISSING | Machine-readable index of each flow: ordered steps (skill, role, required inputs, handoff output, next role). Points at spec files, holds no instructions. `validate-config` fails if it drifts from the `rules.md` map or names a missing skill/role |
| Local ticket/docs store format | MISSING | `.agent/tickets/<TicketId>.json` (+ comments, status history), `.agent/docs/` |
| Epic concept | MISSING | Not in the specs (see Q2) |

## 2. Extracted from the specs

**Roles (11):** SPV, Validator, Planner, QA (`qa-tester`), Reviewer, Release, PdM, Contract Runner, PjM, Auditor, Analis. Each has `name`, `model`, `description`, instructions, and a "Tidak boleh" (must not) list.

**Skill flows and internal skills** (`rules.md` → Skill flow dan skill set):

| Flow | Ordered skills | Roles |
|---|---|---|
| `validate-tiket` | setup-board, setup-docs, read-ticket, check-testable, check-build, find-related, write-report, post-decision | Validator (+ PdM, Contract Runner, PjM in `--tim`) |
| `develop-tiket` | setup-board, setup-docs, read-ticket, gate-validation, (check-testable, check-build), design-tests, prepare-data, run-flow, check-contract, run-automation, draft-bug, explore-edge, review-code, write-report, post-verdict | SPV → Planner → QA → Reviewer → Release |
| `rilis-tiket` | setup-board, setup-docs, read-ticket, read-feedback, check-build, prepare-data, retest-fix, explore-edge, draft-bug, review-code, write-report, post-verdict | SPV (solo) |
| `branch-manager --rilis` | setup-board, setup-docs, read-ticket, check-build, run-regression, smoke-live, write-signoff, write-report | SPV + Release (+ QA) |
| `audit-issue` | split-questions, reproduce-issue, compare-attachments, write-report | SPV audit, Auditor, Analis |

**Gates (human decisions)** from "Selalu berhenti dan tanya" and the flows: create bug ticket (per bug), return ticket to In Progress (per ticket), build does not match PR/MR, credentials/test account missing or environment points to production, AC unclear, device/account busy, and readiness gate result "berhenti". Runtime adds `write_approval` (writes outside dry-run) and `retry_exhausted`.

**Handoff artifacts:** `tiket.md` (read-ticket), `validasi/ac.md`, `validasi/build.md`, `validasi/related.md`, `qa-validasi.md`, `gerbang.md`, `test-cases.md`, `data.md`, `contract.md`, `eksplorasi.md`, `bug-<n>.md`, `qa.md`, `review.md`, `regresi.md`, `vX.Y.Z-qa.md`, `pertanyaan.md`, audit findings. Validated by `bin/qa-check.py` where a rule set exists (`qa-validasi.md`, `qa.md`, `bug-<n>.md`, signoff).

**Platforms:** ticket platform is chosen per project (Jira / GitHub Projects / GitLab / none) and stored in harness memory; **no platform is configured in the repo**. Docs platform default is `docs/` in the repo. → 1.0 uses local file adapters only (per the non-goals).

## 3. Target structure

```
pyproject.toml                       # package "qa-agent-runtime", console script `agent`
config/runtime.yaml  config/policies.yaml  config/flows.yaml
src/agent/
  shared/                            # DomainEvent base, RunId, TicketId, Clock protocol
  workflow/{domain,application,infrastructure}/
  execution/{domain,application,infrastructure}/
  governance/{domain,application,infrastructure}/
  integration/{application,infrastructure}/   # ports' generic adapters: anthropic, local ticket/docs, tools, spec loader
  interfaces/cli/
tests/unit/<context>/                # pytest; domain tests: no I/O, no mocks
tests/application/                   # in-memory adapters + scripted FakeModel
tests/infrastructure/                # tmp_path file tests
evals/<role>/                        # scenario files run by `agent eval`
adapters/claude-code/                # install.sh, hooks/qa-guard.sh, templates, their bash tests
.github/workflows/ci.yml
```

Ports live in the `application` layer of the context that uses them (`ModelPort`, `ToolPort`, `RunRepository`, `Clock` in execution; `TicketPlatformPort`, `DocsPlatformPort`, `EpicRepository` in workflow). Adapters live in `integration/infrastructure` (generic) or the owning context's `infrastructure` (repositories).

## 4. Implementation order (each bullet ≈ one commit; tests green before each)

Phase 1 — `chore:` pyproject, tooling, `.gitignore`; `feat(shared)`; `feat(execution)` Run/Step/budget/stop reasons; `feat(governance)` policy/gate/approval; `feat(workflow)` epic/ticket/role/flow/handoff; `chore:` import-linter contracts.
Phase 2 — ports; agent loop + context trimming; gate pause/resume use cases; flow orchestration + retry→gate; `ValidateConfig` use case; fake model + in-memory adapters.
Phase 3 — spec loader + `config/*.yaml` + validation; file event-log repositories; tools with schema validation and truncation; local ticket/docs adapters; Anthropic adapter; secret redaction + network allowlist.
Phase 4 — CLI; JSON-lines observability + summary; evals; CI.
Phase 5 — move harness files to `adapters/claude-code/`; `docs/runtime.md`, `docs/known-gaps.md`, README, CHANGELOG; acceptance check; release.

Notes recorded during Phase 2:
- Commit `aa22303` (governance services) includes a test that imports helpers added in the next commit `5dad784`; the suite passes from `5dad784` on. History is not rewritten.
- Design changes found while building the loop: profiles narrow the write scope (`911ea81`); limits are checked before each model call and the brief lives in `RunStarted` (`08178cf`); `ticket_update` actions `create_bug_ticket`/`return_ticket` always need a human (`aa22303`).

## 5. Assumptions

- A1. The target repo is **QA-Agent-Workflow** (the repo whose `CLAUDE.md` is loaded in this session).
- A2. Code identifiers are English and mapped to Indonesian spec terms in `docs/glossary.md`; new runtime docs are English.
- A3. One configured model for all roles in 1.0 (model routing is a non-goal). Role `model:` frontmatter is parsed, recorded on each `Run`, and reported by `validate-config` as "declared, not routed".
- A4. `--tim` runs as sequential solo, which the specs already define for harnesses without teammates.
- A5. Runtime dependencies: `anthropic` (provider SDK, only in the adapter), `PyYAML` (config files), `jsonschema` (tool input validation against JSON schema). Dev: `pytest`, `ruff`, `mypy`, `import-linter`. Python ≥ 3.11.
- A6. `dry-run` (default) means: tools that write (`write_file`, `ticket_update`, mutating `run_command`) return a simulated result and record the intended change; read tools run for real inside the workspace.
- A7. The session's branch rule (`ccr-*`) is superseded by your explicit instruction to work on `develop`.

## 6. Risks

| Risk | Mitigation |
|---|---|
| Specs are prose; parsing Indonesian Markdown tables is brittle | Parse only stable structures (frontmatter, the `rules.md` map table, the `develop-tiket` step table); everything else is passed to the model as instructions. `flows.yaml` + cross-check catches drift |
| Fake-model evals prove the harness, not model behavior | Stated in `known-gaps.md`; live evals are a next step |
| Real test tools (Maestro, adb, Playwright, devices) are unavailable in CI | `run_command` allowlist is config; CI evals use scripted model output and do not run device tools |
| Prompt injection through ticket text, files, tool output | All such content is wrapped as data in tool results; system prompt says so; eval covers it; policy is enforced in code regardless of model output |
| Moving `install.sh`/`hooks/` breaks existing harness users' paths | Document the new path; keep bash tests passing from the new location |
| Cost estimates need prices | Price table in `config/runtime.yaml`, editable; estimate labeled as such |
| `qa-check.py` lives outside the package | Called by path through an adapter; a later version may move its rules into the domain |

## 7. Open questions (need your answer before Phase 1)

1. **Q1 — Repository.** I am applying this to `QA-Agent-Workflow`. The mission's `Epic → Ticket` language matches `sdd-agent-workflow` (epics, EGM gates, approvals) more closely. Confirm QA, or name the repo.
2. **Q2 — Epic (spec conflict).** The QA specs have no epic. Proposal: `Epic` = a set of tickets tested together, created from a release ticket (`branch-manager --rilis`) or a `--batch` invocation; `RunEpic` runs `develop-tiket` per ticket, then `branch-manager`. Accept, or drop `Epic`/`RunEpic` for this repo?
3. **Q3 — New config files.** OK to add `config/runtime.yaml`, `config/policies.yaml`, `config/flows.yaml`? They hold no instructions; `validate-config` checks them against the specs. The alternative (parse all flows from prose) is fragile.
4. **Q4 — Done invariant.** Mission: "a Ticket cannot be done while a Gate is pending". Specs: agents never set Done at all. Proposal: `Ticket.mark_done()` requires a human `Approval` and no pending gate; no role's policy grants it.
5. **Q5 — Dependencies** in A5 acceptable (`anthropic`, `PyYAML`, `jsonschema`)?
6. **Q6 — Moving harness files** (`install.sh`, `hooks/`, harness templates, their tests) into `adapters/claude-code/` changes the documented install command to `bash adapters/claude-code/install.sh`. OK?
7. **Q7 — Model id.** Default provider `anthropic`, default model `claude-opus-5-5` in `config/runtime.yaml`, API key from `ANTHROPIC_API_KEY`. OK?
