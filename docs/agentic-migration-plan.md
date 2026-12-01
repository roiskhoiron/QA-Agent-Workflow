# Agentic runtime migration plan

Goal: run the QA workflow specs with an owned runtime (`agent` CLI, Python, DDD) that reaches the model only through `ModelPort`. Specs stay the source of truth and are loaded as configuration.

Progress log (update before stopping, so work can resume):

| Phase | Status | Commit(s) |
|---|---|---|
| 0 Audit, language, plan | done; Q1 answered (QA-Agent-Workflow); Q2–Q7 taken as proposed in §7 | `7b930ae`, `c8933fe` |
| 1 Domain model | done | `b23108b`, `96785b0`, `dad1fbf`, `bb92b6f`, `cd198e9` |
| 2 Application layer | done | `911ea81` … `475037d` |
| 3 Infrastructure | done | `c6bfa8c` … `c21585b` |
| 4 Interface, observability, evals, CI | done | `3164143` … `39b1772` |
| 5 Docs, adapters, release | done (see `git log`), acceptance check in the final report | — |

Notes recorded during the build (details in `docs/known-gaps.md`):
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
