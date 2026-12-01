# Context map

```mermaid
flowchart LR
  subgraph core[workflow - core domain]
    W[Epic, Ticket, Role, SkillFlow, Skill, Handoff]
  end
  subgraph sup1[execution - supporting]
    E[Run, Step, ToolCall, TokenBudget, StopReason]
  end
  subgraph sup2[governance - supporting]
    G[PermissionPolicy, Gate, Approval]
  end
  subgraph gen[integration - generic]
    I[Model provider, ticket platform, docs platform, git, tools, spec loader]
  end
  CLI[interfaces/cli] --> W & E & G
  W -- "customer/supplier: dispatches role steps (application call)" --> E
  E -- "conformist: asks before every tool call (application call)" --> G
  E -- "events: GateRequested" --> G
  G -- "events: GateApproved / GateRejected" --> E
  E -- "events: HandoffProduced, RunCompleted, RunFailed" --> W
  I -. "ACL adapters implement ports of" .-> W & E & G
```

| Relationship | Upstream | Downstream | Pattern | Through |
|---|---|---|---|---|
| Flow orchestration starts runs | workflow | execution | customer/supplier | `execution.application.StartRun` use case, called by `workflow.application` with a `RoleBrief` (role, skill instructions, allowed inputs) |
| Every tool call is checked | governance | execution | conformist (execution accepts governance's decision model) | `governance.application.CheckPermission` |
| Run pauses for a human | execution | governance | published language (domain events) | `GateRequested` → `Gate` created; `GateApproved`/`GateRejected` → `ResumeRun` |
| Run results feed the flow | execution | workflow | published language | `HandoffProduced`, `RunCompleted`, `RunFailed` |
| Specs become configuration | integration (spec loader) | workflow, governance | anti-corruption layer | Markdown/YAML parsed into `Role`, `Skill`, `SkillFlow`, `PermissionPolicy` |
| Model provider | integration | execution | ACL | `ModelPort`; provider SDK types stay in `integration/infrastructure` |
| Ticket / docs platform | integration | workflow | ACL | `TicketPlatformPort`, `DocsPlatformPort`; 1.0 adapter = local files |

Rules (enforced by import-linter):
- No context imports another context's `domain`. Cross-context calls go through the other context's `application` layer or through events in `shared`.
- `shared` holds only the event base type, identifiers used by several contexts (`TicketId`, `RunId`), and `Clock`. Nothing else.
- `integration` is the only place that imports provider SDKs (`anthropic`) or touches the network.

Harness boundary: Claude Code, Codex, Gemini CLI, Cursor, and OpenCode are **not** part of this map. Their integration files (`install.sh`, `hooks/qa-guard.sh`, `templates/opencode-guard.js`, `templates/agent-instructions.md`) move to `adapters/claude-code/` as an optional way to run the same specs inside a harness.
