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

For shared Office credentials, current Office capability records take precedence over older terminal-imported snapshots in the picker and implicit matching. An explicit revision continues to select its immutable record; an independent copied login retains its own credential route and imported capabilities. If Office and Box use the same registry file, its native role wins: valid custom providers and their original credentials remain selectable. This keeps refreshable shared capabilities current without silently changing an explicit historical selection.

## D15 — Minimal rendering dependency

Declare `pygments>=2.17` directly for code highlighting instead of relying on an incidental transitive installation. Generate the lockfile with `uv`; no existing package versions change. Continue using `prompt-toolkit` and native display-width helpers rather than adding a second terminal framework.

Declare `pexpect>=4.9` in the development extra on non-Windows platforms for real PTY tests. It is not a product runtime dependency. Both declarations reuse already locked package versions; their lockfile updates were generated by `uv`.

## D16 — Cross-platform verification without artifact uploads

Add a GitHub Actions workflow for Linux, Windows and macOS, using Python 3.12 and locked development dependencies, plus Linux on the declared minimum Python 3.10. It runs terminal/service and native compatibility tests and builds a wheel once on Linux. The native job runs the complete install, compile, test and build preflight on a normal GitHub Linux runner, including the native and offline ACP suites. The existing full matrix continues to run on `main`. This workflow does not upload build artifacts or modify the upstream monitor. As specified in D21, pushes under `docs/review/**` trigger the real preflight for the report's exact Head, including documentation-only review checkpoints.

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

An ID still in the recycle collection requires explicit restore or purge before reuse. After purge, a new CLI session may reuse the ID only when both lifecycle locations contain solely the retained native writer-lock markers. Creation keeps those lock objects and acquires the normal native writer; it does not reuse archived messages or relax corruption checks for unrelated directories. This gives fixed-ID automation a fresh conversation while protecting active writers and recoverable archives.

Plugin packages use Box's native Python descriptor/factory contract. Explicit installation may copy a local package or clone a Git source; activation loads actual native tools/hooks. A repository's mere presence cannot activate arbitrary Python. This is a managed Box plugin lifecycle, not a claim of binary compatibility with Claw's Rust plugin package runtime.

## D21 — 在 GitHub 执行真实、精确 Head 的完整 preflight

本次是用户直接授权的分支开发与内部完整审查，没有创建 PR，也没有部署原仓库外置的 teamwork/WSL 审查服务。首轮报告准确保留外部 `teamwork/local-ci` missing 和实际 CI 结果，按用户指定的先开发推送、再完整审阅流程执行，不把本地测试映射成虚构的远端状态。

首轮修复后的 native job 以 `teamwork/local-ci` 名称实际运行原仓库 `general_review/ci/preflight.sh`；`docs/review/**` 报告推送也触发精确 Head 验证。原生安装、编译、测试和构建四阶段不删减，矩阵测试补齐各平台的真实依赖与 fixture。工作流存在、旧 SHA 的成功或本地聚焦结果均不能代替该次运行结果。最终主分支晋升等待最后报告 Head 的完整检查成功。保留现有审查标准、上游监控及原有主分支 CI。

## D22 — 设置持久化与实际激活保持一致

交互保存设置先验证键、作用域和完整候选值，再持久化，最后改变当前会话。项目 full 被拒绝或文件写入失败时，不改变活动权限、模型或会话事实；原生激活拒绝候选时恢复原文件字节。模型绑定使用真实 receipt 同步模型、provider revision 和实际 effort，保存失败发生在绑定之前，不能留下新旧组合。

`model: null` 表示移除该作用域覆盖并重新按项目、用户、Agent、provider 配置解析继承值，不向模型选择接口传递空对象。只有这项显式重置使用跨同 ID 重开的 pending 状态；恢复时按真实模型能力保留可用 effort 或清除不支持值，完成绑定和验证后清除标记。本次明确传入的不受支持 effort 仍报告错误，不借继承重置忽略用户输入。

第二轮复合候选进一步明确提交次序：先完整准备模型/effort、只读验证原生权限，再保存设置、执行真实权限 setter，随后提交已验证模型、策略和 controller/metadata。权限预检查与 setter 共用规则，包含 Agent 隐藏的 REPL；实际 setter 的失败阶段先于模型提交。未提交候选只清理自己新建的 transport，借用的原 client 不关闭。启动传入继承 model/revision，区分实际选择变化与初始 YAML 装配；无头独立 revision 使用其 defaultModel，明确无效选择在请求前拒绝。

## D23 — 必需策略进入压缩计划，提前比例不改变硬预算

当前 Agent/execution 指令是可恢复的活动工作策略。clear、正常摘要和 deterministic fallback 都从当前实际快照恢复缺失内容，不读取磁盘同名定义替换已保存快照。正常摘要与 fallback 通过可选 `required_history_projector` 在预算拟合、plan 和 durable commit 前包含这些指令；默认 `None` 保持原生 SDK/ACP 行为，kernel 不包含终端特定策略。必要策略仍无法容纳时保留原生硬预算失败。

`compact_threshold` 只控制提前尝试的时机，`token_budget` 与模型安全预算决定最终容量。首次必需输入仍能容纳且没有可压缩回合时直接执行；无收益提前尝试暂停重复调用，直到输入降回触发点以下或上下文策略/实际预算变化。该暂停跨同会话后续 run options 保留，但不跳过真实超限检查。成本验证继续包括摘要开销，不能用比例代替容量判断或只报告变短后的上下文。

## D24 — 共目录的共享 Office 能力与原生凭据分别保留

同一个 model-profile 文件可同时包含 native 凭据记录和共享 Office 能力来源。原生非 placeholder apiKey 会使用自身鉴权，不能强行改写成共享登录。保留 raw revision/key/auth_file 及其他 provider，同时提供只读 `office-shared:<source revision>` 视图供共享 Office client 选择当前能力；显式旧 revision 与复制登录保留自身路线。选择器标记真实唯一绑定，不改写源目录来满足 UI。

能力 fixture 必须满足原生目录验证。第二轮原始 probe 的单独 level_5 声明会被既有 normalization 剥除，后续修复证明使用同一合法 level_1 + level_5 fixture 对照冻结与修复版本。原审查报告不改写，澄清与合法对照记录于 [second-review-fixes.md](../review/second-review-fixes.md)。

## D25 — 插件候选保存成功后才销毁当前运行时

完成候选与依赖验证、确认当前会话可关闭之后，先原子保存注册表，再关闭旧 session/runtime、运行 disposer 并移除旧安装目录。保存拒绝时旧插件和会话继续服务，本次临时副本被清理；不要求用户手动重开才能恢复。验证区分错误返回当刻的历史字节不变与后续任务正常追加，并核对工具/Hook 的实际输出和成功禁用时 disposer 恰执行一次。

## D26 — 交互重开消费操作结果，不重新猜配置位置

setup 返回实际保存的配置路径，Office 分支直接采用登录回执的 config_path，取消返回 None。会话重开消费该结果，保留明确 provider 选择和共享 Office 源文件。普通命令缺少必要参数在解析边界报告 usage，下一条任务仍可执行；不为维持交互吞掉任意运行异常。

## D27 — 启动先验证完整候选，再持久化本次工作策略

headless startup 先准备 model/revision/effort 候选并检查原生权限，再完成可选 API 验证；验证阶段只临时绑定候选，不提前追加新 Agent 指令或 CLI metadata。候选通过后才持久化当前策略及选择。无效本地 revision 等应在 provider 请求前拒绝；API 验证本身的请求与正式任务请求分别记录。

失败时保留原生会话生命周期事件与既有历史，不用删改 SessionLog 恢复表面字节一致，也不回滚已开始任务的状态。用户显式 `--default-agent` 保存选择的独立契约保留，不能把所有启动相关写入笼统视为应撤销的副作用。

## D28 — 配置 Hook 变更通过原生同 ID 重开完成组合

Hook 命令在空闲边界加载验证候选，配置保存成功后再重开同一 Session Log ID。保存拒绝时保留原配置和完整活动 Hook 集合；验证应继续执行原生工具并检查真实输出。原生装配器负责把配置 Hook 与已启用插件贡献重新组合，不在终端维护另一套 Hook 来源登记，也不把 YAML Hook 列表覆盖到整个资源集合。

reload/add/remove 都按相同资源装配边界处理，明确区分命令候选失败与插件生命周期正常结束。插件的实际工具、Hook 和 disposer 行为由重开后的原生 runtime 验证，不能仅凭列表或 YAML 证明生效。

## D29 — Skill 卸载隔离副本后提交，失败可以正常重试

Skill 移除在既有跨进程锁中，将安装目录 rename 到同一文件系统、原生 Skill 扫描根之外的 Box 自有 `terminal-skill-removals/<UUID>`。registry 保存失败就 rename 回原位置；提交成功后才清理隔离副本。清理 OSError 返回明确诊断，已提交的副本不放回扫描根以免再次自动发现。

对本轮已经复现的缺失副本旧记录，允许通过正常卸载清除登记；安装按 scope/name/workspace 保持唯一，不因目录缺失重复追加记录。该恢复只处理这次已确认的安装状态，不删除用户原 source，也不扫描和清理无关目录。

## D30 — 已提交插件操作的清理失败仍返回重开事实

插件操作继续按候选验证、registry 保存、session/runtime 关闭与 disposer、旧副本清理的顺序执行。提交后的清理失败保留新 registry，不退回“未提交”状态；服务仍返回宿主重开所需的 `restart_required`、`session_closed` 和 `effective`。

回执增加 `committed: true` 和 `cleanup_errors: [{path, error}]`，没有清理错误时为空数组。CLI 使用原有 JSON 展示和同 ID 重开路径消费这些事实，既报告未完成的清理，又继续使用已提交的新运行配置；不靠吞掉异常隐藏问题，也不因旧目录残留关闭后续任务。字段与实际测试证据见 [third-review-fixes.md](../review/third-review-fixes.md)。

## D31 — Linux CI 使用固定官方 rg 发布包

第三轮报告 Head 的 Linux 3.10 job 在 apt 安装 ripgrep 时失败，测试尚未开始。Linux CI 改用此前成功 `c4c9d0e` 的 Linux job 实际使用的 ripgrep 15.1.0（PCRE2），通过共享 CI helper 下载固定官方 Linux x86_64-musl 发布包、校验固定 digest，再安装到 RUNNER_TEMP、写入 GITHUB_PATH 并执行真实 `rg --version`。验证属于构建环境，不在产品运行时增加 hash 门禁。

[官方 15.1.0 发布元数据](https://api.github.com/repos/BurntSushi/ripgrep/releases/tags/15.1.0) 中对应 asset 为 `307306614`，SHA-256 为 `1c9297be4a084eea7ecaedf93eb03d058d6faae29bbc57ecdaf5063921491599`。终端 Linux 矩阵、native preflight job 和现有 main 的 Python 版本矩阵三处复用相同安装入口；macOS Homebrew、Windows Chocolatey、runner、原 preflight/test 脚本及测试范围保持。

不重跑旧 job 覆盖原失败记录。CI3-01 的失败、新安装路径的隔离验证和后续准确 Head 的完整检查分别留证。已完成的下载校验、真实搜索和 preflight 契约结果见 [third-review-fixes.md](../review/third-review-fixes.md)；它们不替代新 Head 的整轮 CI。

## D32 — 同一逻辑会话重开交接尚未消费的输入

重开前后 SessionLog ID 和解析后的 workspace 相同，就通过进程内 `PendingTerminalState` 移交 FIFO 队列、原始附件路径、草稿和 `last_prompt/last_attachments`；仅更换配置来源不改变这一身份。先收口正在等待的 stdin task，已提交文本进入队列一次，未提交内容保留为草稿。新 controller 正式采用输入时仍执行 `prepare_input` 和原生验证；已完成历史继续由 SessionLog 恢复，暂存状态不写入日志。

明确新建、换 ID 或跨 workspace 时不携带旧目标的暂存输入，向用户显示清理数量或提示。暂存状态不伪造为已完成回合，不复制会话 writer；保存、原生关闭和重新装配的生命周期保持。真实 Hook FIFO/草稿、附件与 retry 校验、setup 更换配置及跨目标证据见 [fourth-review-fixes.md](../review/fourth-review-fixes.md)。

## D33 — 初次 MCP 完成后同步完整目录

三个生产 CLI 入口共用 `_complete_cli_mcp_loading` 初始同步边界：等待真实加载任务后，eager 模式从当前 loader 取得完整 MCP 集合，交给既有 `sync_profile_mcp_tools` 更新基表并应用当前 profile。无 profile 的旧路径继续使用该公开能力的原生 fallback；deferred discovery 和 profile 限制保持原语义。

`mcp_task=None` 表示没有新的初始任务，调用无操作。它不能转换成向完整快照接口传空集合，因为同步接口的空集合表示撤销工具。后续 Agent 切换保留当前有效工具，也不把被禁用/删除的旧工具重新加入。真实 CLI/HTTP/stdio 已覆盖 eager v1/v2 首轮、切换后和后续回合，以及 deferred/受限对照；无 profile 的入口另由真实 Session/stdio 验证。

## D34 — 普通 native 清理错误保留已提交事实并完成交接

插件候选验证和 registry 保存仍先于关闭。提交之后，只对由普通 `Exception` 组成的 `PluginCleanupError` 处理原生剩余关闭 bookkeeping；嵌套聚合也递归核对。按 session/runtime 阶段记录错误，再调用该阶段既有 native close 一次补齐状态，然后完成另一阶段；重试本身的错误继续传播。取消、包含取消的嵌套聚合、其他 `BaseException` 和未聚合异常不被吞掉，也不回滚已提交 registry。

原生 Host 负责已执行 disposer 的一次性语义，SessionLog writer 仍由 CLI host 释放；回执 `session_closed` 读取实际 session 状态，不能提前再开第二 writer。保留原 `committed/restart_required/session_closed/effective/cleanup_errors` 顶层结构；原生清理诊断在数组中增加 `{stage: "session_close" | "runtime_close", error}`，原目录错误仍为 `{path, error}`，两类可同时存在。完整原始聚合错误保留在诊断内；实际服务、writer、真实 PTY 后续任务及正常重启证据见 [fourth-review-fixes.md](../review/fourth-review-fixes.md)。

## D35 — Skill 恢复说明按实际宿主装配区分

`SkillRuntime.allow_partial_restore=False` 表示严格恢复，`True` 表示允许部分恢复。直接构造器省略参数以及普通 Python host 的原生装配使用 `False`；原生 ACP assembler 从原版起就选择 `True`；增强终端扩展会话显式选择 `True`。历史修订沿用当前 runtime 的实际值，不能把构造默认推广到所有宿主，也不通过改动 ACP 实现来迎合此前错误描述。

修正当前 [runtime.md](runtime.md) 中的宽泛说明，保留旧审查和修复报告的历史原文，并在 [fourth-review-fixes.md](../review/fourth-review-fixes.md) 解释校正。第四轮真实 `AgentSession.open` 探针已得到普通 Python/ACP 为 False/True、两者零 provider 请求；本项文档修复直接核对同一源码和已有证据，不重复运行测试。

## D36 — 配置隔离测试局部禁用无关 npm 网络访问

第四批 Windows CI 在配置隔离测试的真实 `doctor --json` 外层 25 秒预算失败。定向诊断证明原生可选 browser 检查中的真实 npx 可单独等待 30 秒，且包解析依赖 registry；该测试没有 browser 安装断言，因此只在其子进程 env 副本中设置标准 `NPM_CONFIG_OFFLINE=true`。保留原 25 秒、真实 doctor/npx、本地 API、全部配置隔离断言及共享 fixture，不修改生产行为、CI 全局环境或 browser 超时，也不通过跳过测试掩盖失败。

真实离线候选在空 cache 和未改 PATH 下让两个原参数完成全部断言，延迟回环 registry GET 为零，本地 LLM 各收到一次正确模型请求；缺缓存按既有 warning 语义返回。这证明局部隔离有必要且可行，但 Windows 原日志没有内部调用栈，不能把 Linux 同形复现说成已确定当次 Windows 卡在 npm。原失败、诊断与修正后的实际验证分别记录在 [fourth-repair-ci.md](../review/fourth-repair-ci.md)。该事件是完整 CI 的验收补正，不是第五轮审查；后续新准确 Head 全门禁成功后才开始第五轮。

实际修正后，父环境清除大小写两种 offline 设置，当前测试仍在两个 Python 版本通过；慢 registry 探针也不从外层设置 offline，共享 fixture env 前后保持原值。产品 tree 和构建输入没有改变，因此复用同产品的既有安装证明；新的测试改动由其直接验证与后续新 Head CI 负责，不为相同产品重复构建，也不把旧包描述成新测试快照。
