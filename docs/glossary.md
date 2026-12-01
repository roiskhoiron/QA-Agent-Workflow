# Glossary (ubiquitous language)

The specs (`skills/`, `agents/`, `skills/_shared/*.md`) are written in Indonesian. Rows whose code name is "— (Name)" are spec terms that 1.0 does not model as classes: they live in the QA documents and are checked by `bin/qa-check.py`. `tests/unit/test_glossary.py` checks that every other code name exists in `src/agent`, and that every domain class is listed here. Code identifiers are English. This table is the single mapping between the two. A code name that is not in this table is not part of the domain language and must not appear in `domain/` packages.

Status of each term: **spec** = defined in the specs today; **runtime** = introduced by the runtime, with the reason.

## workflow (core domain)

| Code name | Spec term | Meaning | Status |
|---|---|---|---|
| `Ticket` | tiket | A unit of work on the ticket platform, identified by a `TicketId` (`PROJ-123`, `GH-42`, `GL-42`, free code). QA works on tickets in Ready To Review / In Testing | spec |
| `TicketId` | KODE / kode tiket | Value object; format depends on the ticket platform | spec |
| `TicketStatus` | status tiket | `ready_to_review`, `in_testing`, `in_progress`, `done`. Agents may only move to `in_testing` and (after approval) `in_progress`; `done` only by a human | spec (`rules.md` → Platform tiket) |
| — (AcceptanceCriterion) | acceptance criteria / AC | Numbered criterion (`AC1`…) with `measurable` and `expected_result` | spec |
| — (TestCase) | test case / TC | `TC1`…, linked to ACs, kind, steps, expected, result, evidence | spec |
| — (TestCaseKind) | jenis TC | `normal`, `batas` (boundary), `gagal` (failure path), `regresi` (regression) | spec |
| — (TestResult) | hasil TC | `Lulus` (passed), `Gagal` (failed), `Tertahan` (blocked, with a reason) | spec |
| `Recommendation` | rekomendasi | Per-ticket QA outcome: `Lolos` (pass), `Gagal` (fail), `Tertahan` (blocked). Never a decision | spec |
| — (ReadinessDecision) | keputusan kelayakan uji | `Siap diuji`, `Siap dengan catatan`, `Belum siap` | spec (`validate-tiket`) |
| — (ReleaseRecommendation) | rekomendasi rilis | `Layak rilis`, `Layak dengan risiko`, `Tidak layak rilis` | spec (`write-signoff`) |
| — (Severity) | tingkat keparahan | `S1`…`S4` | spec (`rules.md`) |
| — (BugDraft) | draft bug | Bug report that becomes a ticket only after approval | spec |
| `Role` | peran / agen | One of the 11 roles in `agents/qa-*.md`: SPV, Validator, Planner, QA (tester), Reviewer, Release, PdM, Contract Runner, PjM, Auditor, Analis | spec |
| `SkillFlow` | skill flow / perintah | One of the 5 commands: `validate-tiket`, `develop-tiket`, `rilis-tiket`, `branch-manager`, `audit-issue` | spec |
| `Skill` | skill internal / skill set | One of the 26 internal skills; a flow runs them in order | spec |
| `FlowStep` | langkah | One position in a flow: skill + role + expected handoff | spec (`develop-tiket` step table) |
| `Handoff` | berkas serah terima (e.g. `tiket.md`, `gerbang.md`, `test-cases.md`, `qa.md`, `bug-N.md`) | The artifact a step produces for the next role; has inputs, outputs, status, next role | spec (files named in each skill's "Hasil") |
| `Epic` | — (closest: batch of tickets on one build, or tickets under one release ticket `rilis vX.Y.Z`) | Aggregate root that owns tickets for a `RunEpic` | **runtime**: required by the mission; see open question Q2 in `agentic-migration-plan.md` |
| `Epic.close()` / `Ticket.mark_done(approved_by)` / `Ticket.return_to_progress(approved_by)` / `Ticket.start_testing()` / `Ticket.recommend()` | tutup / Done oleh QA manusia / kembalikan ke In Progress (setelah izin) / In Testing / rekomendasi | Ticket commands; human-only ones refuse agent names (`qa-*`) | spec |
| `FlowProgress` | posisi tiket dalam flow | Current step, attempts, run ids, paused/stopped state of a ticket's flow; owned by `Ticket` | runtime |
| `HandoffStatus` | — | `expected`, `produced`, `valid`, `invalid` (valid = passed `qa-check.py` where a rule set exists) | runtime |
| — (gate-validation result) | gerbang uji (`gate-validation`: lolos / cek singkat / cek build ulang / berhenti) | Automated entry check of `develop-tiket`. **Not** a governance `Gate` (no human) | spec |
| — (independence rules) | tiga aturan independensi | Test cases without diff/plan; separate worker; delivery test results are not evidence | spec |
| `Profile` `blind` | mode buta | Policy profile that denies diff-revealing commands | spec |
| `Profile` `audit` | mode audit | Read-only policy profile for `audit-issue` | spec |
| `Workspace` | worktree QA / folder kerja | The only paths a role may write: QA worktree test paths + work folder | spec |

## execution (supporting)

| Code name | Spec term | Meaning | Status |
|---|---|---|---|
| `Run` | — | One execution of a `SkillFlow` (or one role step) for one ticket/epic. Aggregate root, persisted as an append-only event log | runtime |
| `RunId` | — | Value object | runtime |
| `Step` | langkah agen | One model turn plus its tool calls, owned by `Run` | runtime |
| `ToolCall` / `ToolResult` | perintah / hasil alat | Value objects; a tool result is untrusted data | runtime |
| `TokenBudget` | — | Max input/output tokens for a run | runtime |
| `RunStatus` | — | `running`, `paused` (waiting for a gate), `completed`, `failed` | runtime |
| `TokenUsage` | — | Input/output tokens used so far | runtime |
| `StopReason` | — | `completed`, `max_steps`, `token_budget`, `gate_pending`, `policy_denied`, `fatal_error` | runtime |

## governance (supporting)

| Code name | Spec term | Meaning | Status |
|---|---|---|---|
| `PermissionPolicy` | pagar keamanan / "Selalu diblokir" | Deny by default; per role: allowed tools, `PathScope`, command allowlist, write-requires-approval | spec (`rules.md`, `qa-guard.sh`) |
| `PathScope` | pola path otomasi uji + dokumen QA | Value object: glob list a role may write | spec (`qa-guard.sh` `DEFAULT_TEST_PATHS`) |
| `Gate` | "Selalu berhenti dan tanya" | A human decision point that pauses a run (`gate_pending`) | spec |
| `Profile` | mode QA / mode buta / mode audit | Extra command rules or read-only switch layered on a role policy; can only restrict | spec |
| `CommandRule` / `Effect` | daftar perintah yang boleh / dilarang | Ordered argv patterns, first match wins, no match = deny | spec (`qa-guard.sh`) |
| `ToolRequest` | — | What a tool call touches (tool, path, argv, action), as the policy sees it | runtime |
| `Decision` / `Verdict` | — | Policy answer: `allow`, `deny`, `require_approval` + reason | runtime |
| `GateKind` | — | `create_bug_ticket`, `return_ticket`, `build_mismatch`, `missing_credentials`, `unclear_ac`, `resource_busy`, `readiness_stop`, `write_approval`, `retry_exhausted` | spec (6 items in `rules.md`) + runtime (`write_approval`, `retry_exhausted`) |
| `Approval` | izin / "ya" dari user | Human answer to a gate: approved or rejected, with who and when | spec |

## integration (generic)

| Code name | Spec term | Meaning |
|---|---|---|
| `ModelPort` | — | Sends messages + tool definitions, returns text/tool_use + usage |
| `TicketPlatformPort` | adapter platform tiket | read ticket, comment, change status, create ticket |
| `DocsPlatformPort` | platform dokumentasi | publish a document, return its link |
| `ToolPort` | alat | read_file, list_dir, search_text, write_file, run_command, ticket_read, ticket_update |
| `Clock` | — | Time source (testability) |

## Domain events

`RunStarted`, `StepCompleted`, `GateRequested`, `GateApproved`, `GateRejected`, `HandoffProduced`, `RunCompleted`, `RunFailed` (runtime terms; names fixed by the mission). Execution-internal: `RunResumed` (a pending gate was decided; carries the result of the tool call that waited).
