# Terminal experience development

## Scope

Build the requested Claw Code style terminal experience on Box-Agent's Python foundation. Preserve the native client identity, provider serialization, authentication protocol, fixed prompts, startup context, ACP and SDK contracts. Evaluate and improve existing functionality against the referenced implementations; the existence of an original feature is not acceptance evidence. Extend or improve runtime behavior through the session/host interfaces and focused internal changes.

The acceptance inventory lives in [feature-parity.md](feature-parity.md). It distinguishes capabilities found in reference source from command declarations without implementations. A printed success message or a command name is not proof of a working capability.

## Baselines

| Source | Pinned revision | Purpose |
| --- | --- | --- |
| [CareyChi/Box-Agent](https://github.com/CareyChi/Box-Agent/tree/da029d484c86eb83d5af1f55f372170c4fb7df1c) | `da029d484c86eb83d5af1f55f372170c4fb7df1c` | Runtime and wire compatibility |
| [CareyChi/claw-code](https://github.com/CareyChi/claw-code/tree/45e18d33340ea5ee70644b9df695d6ccf2199979) | `45e18d33340ea5ee70644b9df695d6ccf2199979` | Terminal interaction and feature reference |
| [openai/codex](https://github.com/openai/codex/tree/bd7e23d85fa559dd5f9d0017dd03bc2a5f639d1b) | `bd7e23d85fa559dd5f9d0017dd03bc2a5f639d1b` | Engineering workflow reference |
| [MiniMax-AI/minimax-code](https://github.com/MiniMax-AI/minimax-code/tree/328e8f73de9aa993a94533d7f387b953cd0d0456) | `328e8f73de9aa993a94533d7f387b953cd0d0456` | Context and token efficiency reference |

The committed architecture graph describes `1298dc2` (2026-11-16), so current source and tests govern implementation decisions.

## Development sequence

1. Pin reference revisions, establish native behavior tests and assign exclusive file ownership.
2. Implement services and terminal adapters in independent worktrees. Run focused implementation tests.
3. Integrate all functionality, complete feature inventory, run terminal and noninteractive acceptance checks, build the distributable and record measurement boundaries.
4. Commit and push the completed implementation to `feature/claw-experience` before starting formal review.
5. Freeze that revision for a complete first review. Reviewers record findings without modifying product code.
6. Consolidate the entire first review in `docs/review/first-review.md` and push the review document before fixing any of its findings.
7. Address the complete review batch, validate the fixes and push a separate repair checkpoint.
8. Repeat complete review/report push/repair push for subsequent rounds as needed. Preserve previous findings and their resolution evidence.
9. After acceptance, fast-forward `main` to the reviewed branch and report the exact tested revision, runtime boundary and remaining external verification.

Focused implementation tests and integration checks precede formal review; they are not an early partial review. Later review batches operate on a frozen source revision.

## Ownership

| Lane | Exclusive product files | Documentation |
| --- | --- | --- |
| Experience | `cli.py`, `cli_renderer.py`, new `cli_commands.py`, `cli_input.py`, `cli_output.py` and dedicated CLI tests | Feature inventory and CLI guide |
| Runtime | `agent_profiles.py`, `cli_settings.py`, `context_control.py`, `session_control.py`; optional compaction-engine argument through `agent.py` and `core.py`; dedicated tests | Runtime behavior and benchmarks |
| Compatibility | `terminal_auth.py`, `terminal_models.py`, `terminal_mcp.py`, `terminal_extensions.py`; dedicated tests | Compatibility and extension evidence |
| Coordinator | Integration, dependency declarations/lockfile generation, shared planning documents, acceptance and publishing | Plan, architecture, decisions, progress, consolidated reviews |

Each lane may create additional files only after ownership coordination. Shared configuration schemas and public service interfaces are agreed before callers integrate them. Only the coordinator updates remote branches. Review passes use separate readers and one report writer.

The compatibility lane also owns native `config.py`, `box_agent/config/config-example.yaml` and the necessary credential-path handling in `auth.py` to implement the owner's explicit default Office authentication requirement. Native authentication endpoints and wire payloads remain protected.

## Proof requirements

- Native request shape, identity, prompt snapshots and session restoration remain compatible.
- Model and effort selections change effective runtime settings and respect provider capability catalogs.
- Agent selection works in interactive and headless modes, persists when requested and restores with a session.
- Manual and automatic compaction preserve durable history, tool-call pairs and task continuation.
- JSON/NDJSON output contains machine-readable events without terminal decoration or incidental logs on stdout.
- MCP management updates real configuration/runtime state; computer-use status distinguishes configuration from actual platform readiness.
- Credential import, refresh and logout use native authentication and do not expose credentials in output.
- Token comparisons record fixtures, model/configuration and measurement scope. Offline measurements never become claims of live provider billing savings.
- Terminal interaction is exercised through a PTY, including cancellation and output rendering. Windows/macOS runtime claims require platform evidence.

The baseline focused suite passed **633 tests** before product edits. The exact command and subsequent results are tracked in [progress.md](progress.md).
