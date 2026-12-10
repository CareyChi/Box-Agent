# 第二轮修复记录

日期：2026-12-10。

本文对应 [第二轮完整审查](second-review.md) 的 10 项 P2，记录整批实现、直接回归和验收边界。原审查报告保留修复前事实；本文不代替第三轮完整审查，也不将修复者的回归结果标为独立复审关闭。

整批源码已经冻结，Python 3.10 集成、独立 ACP、构建安装和仓库外进程验收通过。本记录随完整修复批次提交推送；该次推送产生的新 Head 仍须取得实际 preflight 成功，第三轮完整审查尚未开始。

## 发布顺序与源码边界

| 检查点 | 对应值 |
| --- | --- |
| 原版基线 | `da029d484c86eb83d5af1f55f372170c4fb7df1c` |
| 第二轮审查的冻结 Head | [`3f121958a6feef09597637920cdc01a54f894700`](https://github.com/CareyChi/Box-Agent/commit/3f121958a6feef09597637920cdc01a54f894700) |
| 第二轮完整报告推送 | [`8e4992c99332a43e2d6a8f1c8758e345745598dd`](https://github.com/CareyChi/Box-Agent/commit/8e4992c99332a43e2d6a8f1c8758e345745598dd) |
| 报告的本地对应提交 | `47329b6b0262669437fdbbce71253402868083ca` |
| 报告的完整 tree | `26a5a091a112fd624ee39edbe8c9633acbb4b156` |
| 报告 Head 的实际检查 | [运行 48500569700](https://github.com/CareyChi/Box-Agent/actions/runs/48500569700) 的完整 preflight 和四个终端矩阵 job 均成功 |
| 本批修复源码冻结 | `2f78449b1136b3289c9ffebbfcc63e0ba40173eb` |
| 修复源码完整 tree | `70cfec4ded78a71addf5762263bc26d6f138b236` |
| 修复产品目录 `box_agent` tree | `ab1731d777bffbb0ef76cbb9eb9fcc05aadd890f` |
| 本批统一验收 | Python 3.10 编译及 997 项集成、243 项独立 ACP、冻结安装的 16 项仓库外探针均通过 |

完整第二轮报告先推送，之后才分派本批修复。三个修复工作树独占产品文件；共享策略恢复、权限预检查和模型候选接口先提交交接，终端再集成消费，没有在不同工作树复制修改同一接口。报告 Head 的五个成功 job 属于修复前产品，不能当作本批新修复已通过远端门禁。

| 修复归属 | 本地源码提交 |
| --- | --- |
| 共享策略恢复与权限预检查 | `19cca6027b26836d18b14628351607559d6b0505` |
| RR1/RR2 与原生可选端口 | `519f0a64d599b8243fae6bddc8351536897c85bc` |
| C2-01 与模型完整候选接口 | `f6875a6abefe009fc5ae8fb78d46e00edd060c3b` |
| C2-02 插件持久化顺序 | `89ceedfc978fd450977456b702dd698a5d475c34` |
| TR2-01–TR2-06 终端接入 | `dbb762992da239296632935b6964889a27714753`，整合集成为 `2f78449` |

## 修复与证据索引

| ID | 实际改动 | 直接证明 |
| --- | --- | --- |
| TR2-01 | clear 后恢复当前真实 Agent/execution 策略并持久化 | `/clear`、`/clear_all` 的真实 PTY/HTTP 当前请求和同 ID 恢复请求均保留 custom/deep；原 system 相同 |
| TR2-02 | setup 返回实际保存路径，重开消费同一结果 | 显式配置、默认配置、Office sidecar 和再切本地 provider 的真实进程验证 |
| TR2-03 | 单独 revision 选择其 defaultModel，未知 revision 在请求前拒绝 | 真实 headless 请求的模型/provider 路由与无效 revision 的零请求断言 |
| TR2-04 | 模型实际变更时清理不支持的继承 effort | 恢复后覆盖模型的真实请求；显式不支持 effort 继续拒绝 |
| TR2-05 | 完整候选准备、原生权限检查与实际权限激活先于模型提交 | 真实 REPL sandbox 不可用的两种命令入口保持旧状态；成功复合切换及恢复的实际 HTTP 对照 |
| TR2-06 | tasks set 缺 JSON 返回该命令的 usage 错误 | 真实 PTY 错误后仍能接受并完成后续任务 |
| RR1 | 正常摘要和 fallback 均先将必要策略纳入预算、plan 与 durable commit | 手动/自动 fallback 当轮继续与物理关闭重开；plan 回放和活动 Surface 一致 |
| RR2 | 提前压缩比例只作软触发，不缩小硬预算 | 32,042/69,017 输入在 80,000 预算下各一次主请求、零摘要；硬预算阻塞与连续 20 回合另测 |
| C2-01 | 共目录下提供独立只读 shared Office 能力视图，保留 native 凭据 | 同一合法 catalog 对照的窗口、预算、effort、picker 与真实原生请求；源文件不变 |
| C2-02 | 注册表保存成功后才关闭旧 session/runtime | 五种插件变更的保存拒绝回归；真实 PTY 后续 Tool/Hook 可执行，成功禁用仅一次 disposer |

## 终端入口：TR2-01–TR2-06

### 清空后恢复当前策略

`/clear` 和 `/clear_all` 清除对话后调用共享 `restore_current_policy(session)`。恢复依据当前已生效的完整 Agent 快照与 execution 选择，不重新读取磁盘上可能已改变的同名定义。已有策略消息不重复追加；缺失消息先按原生方式持久化，再成为后续实际请求的一部分。该操作不重新绑定模型、权限或工具。

`tests/test_agent_profiles_cli.py` 覆盖幂等、旧日志、撤销说明和当前 execution 优先级。终端真实 PTY/HTTP 回归分别执行两个 clear 命令、继续任务、关闭并恢复同一会话；清空前旧用户回合已从活动请求消失，custom/deep 指令继续生效，原固定 system 内容相同。清空行为不以替换原固定提示词实现。

### setup 使用实际保存位置

`run_setup_wizard` 返回真正保存的 `Path`；用户取消则返回 `None`。普通 provider 保留本次显式选定配置，Office 登录使用 `login_office_default` 回执的 `config_path`。调用方重开该路径，不再次推导相邻 `terminal-config.yaml`。

配置与命令聚焦批次 104 项通过，四个真实 PTY 场景覆盖显式/default setup、Office sidecar 后切换本地 provider，以及 tasks 缺参后继续执行。Office 源 auth/config 保持原字节，后续模型请求只到新选择的本地 fixture provider。

### 无头 revision 与继承 effort

CLI 启动使用同一个 `prepare_model_selection` 候选接口。只传 `--model-profile` 时使用该 revision 声明的 `defaultModel`；同时指定模型时校验它属于该 revision。未知 revision 在候选 transport 和模型请求创建前失败，不能沿用原 provider 假装成功。

恢复启动将继承设置中的 model/revision 作为 `previous_selection`，区分用户的实际旧选择和尚未完成绑定的 YAML client。只有确实更换模型或路由时，才清理新选择不支持的继承 effort；本次显式无效 effort、未发生选择变更的无效 effort 仍报错。合法 model-null/pending 恢复契约继续保留。

真实进程覆盖独立 revision、无效 revision、同名模型不同 endpoint/key、恢复时 gpt-5/high 切 gpt-4o，以及显式 effort 的拒绝分支。另以真正不同的原生 provider 验证 Anthropic `/alternate-anthropic/v1/messages` 与 `x-api-key`，避免只改变 OpenAI URL 就声称跨 provider 通过。实际完整 CLI 聚焦批次及其 49 个进程用例记录于验收节。

### 复合 Agent 激活顺序

复合候选先准备并验证模型与 effort，再执行原生权限只读检查，然后保存候选、执行真实权限 setter、提交已验证模型、应用策略，最后同步 controller 与 metadata。候选对象在 `finally` 中释放；未提交的新 transport 被关闭，借用的旧 transport 保持，成功提交后的资源由原生 session 接管。

`/agent` 和 `/settings set agent` 的回归使用真实 native REPL 的 sandbox 不可用条件，验证被拒绝时设置文件、活动模型/effort、权限、controller、Agent 和 SessionLog 均保持原状态。该复现不注入权限激活异常。成功复合变更另执行真实本地 HTTP 任务并关闭恢复，核对实际路由、鉴权与选择一致。

### tasks set 参数错误

`/tasks set` 在 JSON 参数边界报告具体 usage/ValueError，再进入原 JSON/Todo 处理。没有通过捕获任意运行异常来维持进程。真实 PTY 在该错误后继续完成普通任务，证明会话未退出。

## 运行时：RR1–RR2

### RR1 — 必需策略参与全部压缩结果的最终拟合

原生 `CompactionInput` 增加可选 `required_history_projector=None`；默认缺省时不向下额外传参，SDK/ACP 维持原行为。终端的 context adapter 提供当前策略投影，kernel 只消费通用端口，不包含终端 Agent 名称或专用策略。

正常摘要和 deterministic fallback 都先投影必需消息，再进行预算拟合、生成 compaction plan 和持久化。策略本身超出硬预算时不能提交错误的压缩结果；不会在 commit 后只修补内存而让重开日志再次丢失策略。相同策略快照恢复时也验证实际消息存在，复用 TR2-01 的共享恢复行为。

真实 AgentSession、运行循环和 SessionLog 回归令摘要持续返回无效格式，使手动与自动路径进入 fallback；随后执行任务、物理关闭并重开日志、再执行任务，实际请求均包含自定义 Agent/deep 指令。原审查探针保持不变，另建副本将原来的缺失断言改为应保留断言，两条路径均通过。工具配对、system 内容、plan 回放和严格预算回归同时保留。

### RR2 — 软触发和硬容量分别处理

`compact_threshold` 只决定何时尝试提前压缩。原生安全输入预算和用户 `token_budget` 继续决定最终容量；最新必需输入虽高于触发点、但仍在硬预算内时可以执行。尚无可压缩模型回合的首次输入不进行无收益摘要。

提前尝试没有缩短上下文，或压缩后仍高于触发点但在硬预算内时，保留合法请求并暂停同类提前尝试，直到输入回到触发点以下或策略/预算变化。这一状态跨同会话后续 run options 共享，真实硬预算检查继续执行。

原 `.25`、`.85` 两个探针分别以 32,042 和 69,017 的输入估算运行于 80,000 硬预算，均完成一次主任务请求、零次摘要请求。另有明确 token_budget/真实总预算超限、无收益重复尝试和连续 20 回合回归；没有用取消硬预算保护来修正提前触发。

固定合成成本基准重测不变：四次后续任务的原生总估算 102,730，对照方案包括摘要成本后为 65,524。首次继续仍更贵，第二次开始摊平；`provider_cache_hits=null`。完整口径见 [benchmarks.md](../development/benchmarks.md)，不把离线字符估算当真实账单或缓存命中率。

## 兼容与扩展：C2-01–C2-02

### C2-01 — 同目录共享能力与原生凭据分别选择

共目录原生 profile 保留原 revision、非 placeholder apiKey、auth_file 和其他 provider。共享登录增加只读 `office-shared:<source revision>` 能力视图，以 native placeholder 和 Office auth 文件组成共享凭据路由。原生非 placeholder key 会跳过 auth_file bearer 注入，因而两种凭据身份不能直接合并。

隐式共享选择、picker 返回的 shared revision，以及后续单独 revision 选择均使用当前 Office 能力。显式 raw native revision 仍使用原 key；独立复制登录仍使用自身凭据与导入记录。选择器只标记一个实际生效项，源 config/auth/catalog 不被重写。

#### 原审查 fixture 的澄清与合法对照

第二轮报告的原始新目录 fixture 仅声明 `level_5`。原生 `box_agent/llm/reasoning.py::normalize_raccoon_thinking` 要求首项为 `level_1`，多项时末项为 `level_5`；单独 `level_5` 会被原生规范化剥除。因此不能把该 fixture 当作已被原生接纳的高 effort 声明，也没有修改原生规则来满足它。已发布审查报告保持不动，窗口陈旧与凭据匹配缺陷单独成立。

修复验证使用同一个新的合法 `level_1 + level_5` 目录探针，分别在冻结 `3f121958a6feef09597637920cdc01a54f894700` 与修复树运行。实际原生 HTTP 捕获结果如下；本探针显式保存 40,000 用户预算，与原审查原始 fixture 的 96,000 结果不是同一口径。

| 项目 | 冻结版本 | 修复后 |
| --- | ---: | ---: |
| 当前绑定 context window | 128,000 | 32,000 |
| 用户保存 token budget | 40,000 | 40,000 |
| 实际有效输入预算 | 40,000 | 19,200 |
| 实际 HTTP effort | `level_1` | `level_5` |
| picker 选中项数 | 3 | 1 |
| shared bearer | 正确 | 正确 |
| 源 config/auth/catalog、native key、其他 provider | 保留 | 保留 |

该对照使用合成凭据和原生 HTTP transport；不代表真实 Office 账号或远端模型接受了这些请求。探针与日志保留在独立验收目录，不将日志或本地鉴权材料加入仓库。

### C2-02 — 保存拒绝不关闭可用会话

插件变更的顺序为：准备候选和校验依赖、确认 session 可以关闭、原子保存注册表、关闭 session/runtime 并完成 disposer、移除旧安装副本。注册表保存失败时保留旧会话、原 Tool/Hook 和 runtime，清理本次临时准备目录，不执行旧插件 disposer。

服务层覆盖 install/update/enable/disable/uninstall 五种变更。原审查 `failed_plugin_commit` 只读抽取后重新执行，实际结果为注册表未变、插件仍 enabled、session/runtime 均未关闭、后续任务 completed。

真实 PTY 的历史断言有明确时间点：第一轮 `turn/end` 完整落盘后截取快照；失败的 disable 返回、尚未发送新任务时，注册表与历史字节完全相同。随后两个成功任务正常追加日志，保留旧内容，并在 provider 消息中出现精确 Tool/Hook 结果 `1.0.0:pty-after-failure|hook-1.0.0`，实际请求增加至少两次。没有声称新任务执行后整个历史仍保持相同字节。

保存失败及后续任务期间没有 disposer 文件。解除故障后成功禁用，CLI 以同一个捕获的 Session ID 重开，disposer 仅执行一次；注册表为 disabled，后续请求不再提供 `extension_echo`，最终退出也未追加第二次 dispose。

## 验证结果

| 分区 | 已完成结果 | 范围 |
| --- | --- | --- |
| CLI 九模块 | **280 passed，239.47 秒** | 49 个真实 HTTP/PTY 进程用例；无失败、无 skip |
| 运行时针对性组合 | **128 passed** | 当前策略、fallback、预算与共享端口相关回归 |
| 运行时连续回合追加 | **1 passed** | 连续 20 回合合法执行 |
| 原生 compaction/plan/replay/SDK/ACP/prefix/behavior 组合 | **276 passed** | 新可选端口及原生契约 |
| 模型、鉴权与固定身份 | **164 passed** | prepared selection、共享 Office、原生 reasoning/profile、固定 identity |
| 扩展与原生插件相关组合 | **141 passed** | 注册表失败、真实进程、PluginRuntime/Host/context、Skill composition |
| 冻结 wheel/sdist 与独立安装 | **通过** | 78 个兼容包，16 项仓库外进程全部 exit 0；全部 1,342 个产品文件一致 |
| 冻结源码 Python 3.10 集成 | **997 passed / 0 failed / 0 skipped，306.27 秒** | 完整终端/服务/原生兼容选择集合，编译通过 |
| 冻结源码独立 ACP | **243 passed / 0 failed / 0 skipped，12.53 秒** | 同一冻结源码的独立 offline harness |

以上集合可能重叠，不能相加作为一次完整原生测试数。CLI 的 23 条既有 forkpty DeprecationWarning 未造成失败；Windows 不执行 POSIX PTY 分支，跨平台结果以本批推送后的真实 job 为准。分区源码提交、统一冻结值、构建产物与集成命令在 [acceptance.md](../development/acceptance.md) 分别记录。

独立安装从 `2f78449` 的 Git archive 构建，在全新非 editable Python 3.12.16 环境运行。Git blob、archive、wheel、sdist、安装目录的全部 1,342 个产品文件（含 1,009 个 Skill 文件）及路径集合逐字节一致；只排除安装自动生成的 bytecode。16 项真实进程含显式配置隔离、默认 hybrid/四 Agent、Office 模板和 purge 后同 ID 新历史，两次任务实际产生两次本地 HTTP/SSE 请求，管理操作零请求。包版本、五个固定 identity/prompt 文件、五个 entrypoint 保留。

## 后续顺序与边界

整批集成、冻结与安装验收已完成。下一步单独提交推送本批修复，再等待新 Head 的实际完整 preflight。第三轮审查读取原版基线至新 Head 的全部相关差异，独立复验本表十项，并完整报告其他确认问题；报告先推送，若需要再统一修复。最终 main 晋升仍等待最后报告 Head 的成功检查。

本批使用隔离 HOME/USERPROFILE、离线模型、合成凭据、本地 HTTP/SSE、PTY 和原生持久化路径。没有真实 Office 登录/刷新、付费模型、实体桌面或已安装 Office 宿主重启验证；安装验收也不等于这些外部联调完成。
