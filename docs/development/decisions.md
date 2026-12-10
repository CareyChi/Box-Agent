# Development decisions

The owner delegated implementation decisions on 2026-12-10. This record captures consequential choices, their reasons and verification requirements. User requirements take precedence over reference-project conventions.

## D01 — Preserve Box-Agent's protocol and identity

Retain native client metadata, authentication wire behavior, fixed prompt templates and startup context. Extend client-side behavior through existing session/host interfaces. Dynamic task messages, user-selected models and explicit profile guidance can change. Compatibility is tested against the pinned original revision; absolute indistinguishability to a remote service is not a testable guarantee.

## D02 — Keep the Python runtime

Use Box-Agent's Python foundation and `prompt-toolkit` terminal support. Claw Code's production implementation is Rust; its Python port is not treated as the production reference. Preserve protocol and identity invariants while improving native functionality against the reference projects. An existing implementation is not automatically accepted or exempt from improvement.

## D03 — Agent names select methods, not external identities

Ship `original`, `clawcode`, `codex` and `hybrid`. Their policies may select tools, model defaults, effort, context and execution strategies. They do not claim the client is Claude Code or Codex. After the owner's clarification that the reference applications must set the default experience, the terminal uses `hybrid` when no explicit saved/session/invocation selection exists. This supersedes the initial `original` default decision. `original` remains available as the native behavior baseline. Existing explicit selections and SDK/ACP defaults are preserved. Custom profiles can be imported, exported, inherited and selected without editing a packaged prompt.

## D04 — Shared settings precedence

Use explicit CLI overrides, restored/current session selections, project settings, user settings and built-in defaults in that order. Do not let profile defaults replace an explicit model or effort. A full-access default is available through an explicit user configuration change; project-level data cannot silently upgrade user permissions.

Local Agent/settings/session management does not require a model account. `box-agent --default-agent NAME` without a task saves the selection and exits successfully without opening a provider session; combined with `-p` or `--task`, it saves and then executes the requested task.

## D05 — Preserve durable session state

Use `SessionLog` for history, compaction and restoration. Session metadata stores selections and names alongside the native log. Fork and rewind must preserve message/tool relationships and leave the source history recoverable. A terminal operation cannot claim success merely by changing the in-memory list.

## D06 — Real capability checks

Model/effort selection uses the actual provider profile. Raccoon gateway thinking levels are mapped with native reasoning helpers, not arbitrary OpenAI fields. Unsupported reasoning settings are reported concretely. Computer use exposes native platform/backend readiness and performs real supported operations; installed configuration alone is not proof of a usable desktop.

## D07 — Reuse native Office authentication

The first login option uses the locally signed-in Office account directly. New configuration defaults to `api_base: https://xiaohuanxiong.com/api/web/llm/v2`, `provider: openai`, and the Office `auth.json` path requested by the owner. A valid existing credential requires no manual provider setup or API key entry. Use native refresh and organization binding. Shared-file logout detaches this terminal without deleting Office credentials. An explicit import operation may create an independent credential copy, but copying is not the default login path. Credential entry is hidden and status output redacts secrets. No undocumented OAuth or fabricated login endpoint is added. Live account verification remains distinct from mocked authentication tests.

## D08 — Optimize measurable work

Reuse native deferred tool loading, resource deduplication, stable prefixes, compaction and stored tool results before introducing new mechanisms. Attribute MiniMax ideas only when verified in public source. Report fixed-fixture token/context measurements independently from live provider token/cache/billing data. Do not claim a percentage saving without a reproducible measured comparison.

## D09 — Enforce file ownership during concurrent work

Use three independent development worktrees and exclusive file ownership. The coordinator owns integration, planning and publishing. Shared interface changes require coordination before a second lane consumes them. Product coding remains delegated to the lanes.

## D10 — Publish complete milestones

Push the completed implementation to `feature/claw-experience` before formal review. Each complete review is pushed as documentation before repairs begin. Each complete repair batch is pushed separately. Final acceptance promotes the reviewed history to `main` without force-pushing. This retains a recoverable original `main` throughout development and preserves the upstream monitor.

The local shell can clone public repositories but has no GitHub write credentials. Publishing therefore uses the connected GitHub account's Git-data API, with a checked expected branch head and an exact tree comparison. This is the same authorized repository write; it does not require embedding tokens in the workspace.

## D11 — Track source reality in the parity inventory

Claw Code's command registry contains declarations that its interactive dispatcher still marks unimplemented. Inventory every declared command, identify working reference features and implement the owner-requested additions. Record meaningful omissions explicitly; a source declaration does not establish capability parity.

## D12 — Freeze reviews

Each formal review reads a fixed implementation commit. Reviewers do not repair findings as they discover them. Consolidate all findings with severity, location, evidence, impact and remediation in `docs/review/first-review.md`, then publish it. Repairs start only after that complete report checkpoint. Repeat this sequence for subsequent review rounds.

## D13 — Validate delivered behavior

Run native compatibility tests, new service tests, terminal PTY probes, noninteractive output checks and package installation checks. Distinguish source validation, build, installation, runtime probe and live-account/physical-desktop verification. Do not relabel missing live evidence as a passing test.

## D14 — Use Office model capabilities with authentication

The Office authentication file does not contain the thinking-level catalog. Discover matching Raccoon-endpoint entries from the adjacent model-profile catalog and preserve unrelated profiles. Select the existing Office model when it matches the endpoint, followed by a valid catalog default; do not invent a model identifier. This supersedes the earlier default-copy design after the owner's explicit shared-file requirement. Any local capability metadata copy remains separate from Office's source catalog. Credential-path resolution must allow the explicitly selected external authentication file without relaxing unrelated owned-state path rules.

## D15 — Minimal rendering dependency

Declare `pygments>=2.17` directly for code highlighting instead of relying on an incidental transitive installation. Generate the lockfile with `uv`; no existing package versions change. Continue using `prompt-toolkit` and native display-width helpers rather than adding a second terminal framework.

Declare `pexpect>=4.9` in the development extra on non-Windows platforms for real PTY tests. It is not a product runtime dependency. Both declarations reuse already locked package versions; their lockfile updates were generated by `uv`.

## D16 — Cross-platform verification without artifact uploads

Add a GitHub Actions workflow for Linux, Windows and macOS, using Python 3.12 and locked development dependencies, plus Linux on the declared minimum Python 3.10. It runs terminal/service and native compatibility tests and builds a wheel once on Linux. On the integration branch it also runs the complete native and offline ACP suites on a normal GitHub Linux runner, resolving the kernel/process checks blocked by the local environment before promotion to `main`. The existing full matrix continues to run on `main`. This workflow does not upload build artifacts or modify the upstream monitor. Documentation-only review pushes do not trigger it.

## D17 — Reference quality governs existing features too

The owner explicitly clarified that native Box-Agent functionality is only a starting point. Compare the actual session, context, tool, permission and interaction behavior with Claw Code, Codex and MiniMax Code, and implement the needed improvements. Protected identities/protocols are not a reason to freeze poor internal algorithms or interaction. The parity inventory records observable behavior and verification, rather than treating a native module's existence as completion.

## D18 — Headless completion has an explicit process contract

New headless terminal invocations distinguish a completed task from a blocked or partial run. Exit `0` means completed; `1` means error, partial/blocked work or an exhausted budget; `2` means user input is required; `130` means cancellation/interruption. Structured output retains the native run-status fields and adds `task_status` and `completed`, so automation can interpret a paused run without parsing terminal prose. This changes the terminal process contract, not the provider request protocol. The existing direct Python `run_agent` compatibility path retains its original exit helper semantics.

## D19 — Interactive and redirected output have separate presentation rules

Use an inline terminal interface with searchable selectors, multiline input, command/file completion and normal terminal scrollback. `NO_COLOR` removes color while retaining the cursor controls required for an interactive TTY; redirected/plain output contains no terminal decoration. Machine output uses JSON or newline-delimited JSON with diagnostics on stderr. Input, selectors and permission prompts share one input owner, including while a model is streaming.

## D20 — Complete actionable reference workflows before the first push

The full reference inventory identified additional local operations during development acceptance. Complete direct code/path search, inspection of the last tool call, scoped Skill installation/removal and native plugin package lifecycle. Claw's PR/issue handlers only format instructions; Box's entries instead invoke real draft-generation tasks, without implicitly publishing remote resources. Existing aliases can map to the same effective controls.

Workspace switching closes the old managed session and starts a session bound to the selected directory, reloading its project settings. It does not change the process-wide directory while leaving tools attached to the old workspace. The previous conversation remains resumable.

Session deletion first moves an inactive owned session and its resources to a recoverable collection. Restoration preserves its original ID and log; permanent purge is a separate explicit action. Active writers, workspace files and external referenced resources are outside this operation. This retains the requested conversation information while providing the reference's management workflow.

Plugin packages use Box's native Python descriptor/factory contract. Explicit installation may copy a local package or clone a Git source; activation loads actual native tools/hooks. A repository's mere presence cannot activate arbitrary Python. This is a managed Box plugin lifecycle, not a claim of binary compatibility with Claw's Rust plugin package runtime.

## D21 — 在 GitHub 执行真实、精确 Head 的完整 preflight

本次是用户直接授权的分支开发与内部完整审查，没有创建 PR，也没有部署原仓库外置的 teamwork/WSL 审查服务。首轮报告准确保留外部 `teamwork/local-ci` missing 和实际 CI 结果，按用户指定的先开发推送、再完整审阅流程执行，不把本地测试映射成虚构的远端状态。

后续由新增 GitHub job 实际运行原仓库 `general_review/ci/preflight.sh`，使用 `teamwork/local-ci` 名称报告真实检查；`docs/review/**` 报告推送也触发精确 Head 验证。原生安装、编译、测试和构建步骤不删减，矩阵测试补齐各平台的真实依赖与 fixture。最终主分支晋升等待最后报告 Head 的完整检查成功。保留现有审查标准、上游监控及原有主分支 CI。
