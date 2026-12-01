# Known gaps (agentic-1.0)

What 1.0 does not do, or does only partly, and why. Ordered by risk.

## Security and safety limits

| Gap | Effect | Next step |
|---|---|---|
| **Commands are not sandboxed.** `run_command` checks the argv against the role's allowlist and runs without a shell in a scrubbed environment, but the process itself can write anywhere the OS user can (e.g. `maestro`/`playwright` write screenshots and reports). Only `write_file` is path-checked. | An allowlisted tool can change files outside the role's path scope, also in dry-run (only commands listed as `mutating_commands` are simulated). | Run commands in a container or OS sandbox with a read-only workspace mount plus writable output folders. |
| **Network allowlist is argv-only.** URLs in command arguments must name an allowed host; hosts reached via config files, environment, or redirects are not seen. The provider host is not on the list (the adapter's SDK connects directly). | A command can reach hosts not on the list by other means. | Enforce egress at the network layer (proxy/firewall). |
| **Redaction is value-based.** Values of environment variables matching `secrets.env_patterns` (6+ chars) and `secrets.value_patterns` are replaced in tool output and logs. A secret that is in neither (e.g. in a file not on `read_deny`) can reach the model and the event log. | Possible secret exposure through `read_file`. | Secret scanning on tool output; wider default `read_deny`. |
| **Human identity is self-declared.** `agent approve --by <name>` accepts any name that is not an agent role (`qa-*`). There is no authentication. | Anyone with shell access to the workspace can decide gates. | Tie approvals to an authenticated identity (OS user, SSO). |
| **Device locks are not enforced.** The harness guard's device checks (`device-lock.sh`, install/uninstall on another agent's device) were not ported; `device-pick.sh`/`device-lock.sh` are not on any command allowlist. | Mobile tests on shared devices need manual coordination. | Port the lock check into the tools adapter and add the scripts to the tester allowlist. |
| **Untrusted data is a convention plus policy.** Tool output is wrapped as untrusted, and the policy blocks forbidden actions whatever the model does; a model can still be misled into allowed-but-wrong actions (e.g. a wrong test verdict). | Wrong results, not forbidden actions. | Live-model evals with adversarial tickets (see below). |

## Correctness and robustness

| Gap | Effect | Next step |
|---|---|---|
| **Steps re-run after a crash are not idempotent.** A step is recorded only when complete; if the process dies after a tool call ran but before the step was recorded, that call runs again on resume. | With `--apply`, a ticket comment or a created bug ticket could be duplicated. | Record tool executions as their own events and skip ones already done. |
| **Gate creation is not atomic with the run log.** The gate file is written, then `GateRequested` is appended. | A crash in between leaves an orphan pending gate. | Write the gate from the event (outbox). |
| **No locking between concurrent CLI processes** on the same workspace (`.agent/` files). | Two `agent` processes on one workspace can interleave writes. | A workspace lock file. |
| **Dry-run staging is invisible to commands.** Reads through `read_file`/`list_dir` see staged writes; commands (e.g. `qa-check docs/…`) see only the real workspace. | In dry-run, a model that validates its own staged document with `qa-check` gets "file not found"; the runtime's own handoff check does see staged files. | Run commands against a merged view (overlay) in dry-run. |
| **Handoff checks are partial.** QA documents with a `qa-check.py` rule set (`qa-validasi.md`, `qa.md`, `bug-N.md`, signoff) are validated; other handoffs (`tiket.md`, `gerbang.md`, `test-cases.md`, `review.md`, …) only need to exist and be non-empty. | A thin intermediate handoff passes. | Rule sets for the intermediate documents. |
| **Context trimming is approximate.** Size is estimated at 4 characters per token; trimmed history makes the provider drop stale reasoning blocks (`drop_block`), which can reduce quality and prompt-cache hits for that run. | Earlier reasoning may be lost on long runs. | Provider-side context editing or compaction; token counting. |
| **Spec passages written for a harness stay in the prompt.** Skills mention teammates, `qa-mode.sh`, MCP connectors, `$ARGUMENTS`; the runtime adds notes telling the model to ignore them. | Possible confusion for the model. | Harness-neutral wording in the specs (a spec change, out of scope for 1.0). |
| **`pause_turn` is not handled.** No server-side tools are used, so the provider should not pause; if it did, the turn would be treated as a final answer. | Unlikely premature completion. | Handle `pause_turn` if server tools are added. |
| **Provider betas are verified offline only.** Request shapes for refusal fallbacks (`server-side-fallback-2026-07-01`) and stale-reasoning drop (`thinking-binding-controls-2026-08-01`) are tested against the SDK's types and a fake client, not against the live API. | A live 400 is possible if the account lacks a beta. | One live smoke test per beta; set `model.refusal_fallbacks: none` to opt out. |

## Not in 1.0 by design (next steps)

| Item | Why not now | Next step |
|---|---|---|
| **Evals against a live model** | Non-goal for 1.0. Evals use `ScriptedModel`: they prove the harness (gates, policy, budgets, handoffs, resume), not the model's judgment. | Live evals per role with graded transcripts and a cost budget. |
| **Model routing** | Non-goal. Role files declare `opus`/`sonnet`/`haiku`/`claude-fable-5-2`; 1.0 runs every role on `model.name` (`validate-config` prints this). | Map role aliases to model ids in config. |
| **Vector retrieval** | Non-goal. Roles read files with `read_file`/`search_text`. | Retrieval over specs and project docs. |
| **Parallel agents (`--tim`)** | Non-goal. Steps run one role at a time; the specs' teammate mode runs as the solo fallback the specs already define for harnesses without teammates. | Parallel role runs with merged handoffs. |
| **Real ticket and docs platforms** | No platform is configured in the specs (it is chosen per project at run time). 1.0 ships the ports and local file adapters only: tickets in `.agent/tickets/*.json`, documents stay in the workspace. `DocsPlatformPort` is implemented but no tool publishes through it (documents are written with `write_file`, as the specs' default `docs/` platform does). | Jira / GitHub Projects / GitLab adapters behind `TicketPlatformPort`. |
| **`agent clean`** | Staged dry-run files in `.agent/staged/` accumulate. | A clean command. |

## Process notes
- The `Epic` concept is not in the QA specs; 1.0 maps it to "tickets tested together" (one batch or one release ticket). See open question Q2 in `docs/agentic-migration-plan.md`.
- Two commits fail one test each when checked out alone, because a test landed one commit before the file it reads: `aa22303` (fixed by `5dad784`) and `1de1b1b` (fixed by `259360f`). History was not rewritten.
- The Python runtime needs 3.11+ (tested on 3.11 and 3.13). The bash spec/adapter tests need `jq`.
