# 阶段二 2e / L05 完整只读审查

固定审查 HEAD：`868e4529e6ee5d24a8afc7f0a4e95b43584b67d1`；tree：`502dfd4ee016603a8f02919f3508488d3aa54460`。本报告由未参与 L05 实现的主审与两名独立协审完成，覆盖所选历史改动的全部 **31 个唯一路径**、当前实现及实际消费链。结论为 **要求修改**：确认 **P1 × 5、P2 × 3**，共 8 项；其中 L05 新增 6 项、后续共享接线产生的当前整合问题 1 项、既有根因且本批新增入口再次暴露 1 项。

历史范围为 `3c66dd14840ff53823ab3fad9677ccb96f2297ef`、`5e36f5aafb1cdb4893d2b2bce6ad3deb3aa20880`、`604b4777f735f5ed6fa5ef7d36c9929dc1c39b08` 的全部改动，以及 `714f97271f67b2dbb6e3cdac586a2b5091d3ea3b` 中 `box_agent/cli_commands.py`、`tests/test_cli_experience_process.py` 两个路径。没有将 714f972 的其他批次内容并入 L05。

依据 `dev-core.md` §1.8 定级，先读当前计划、§1 开发规则、决策、接口与 UI 契约、里程碑，再按原始差异追到当前调用方。D47/H03 允许在保留 Windows 证据缺口的条件下继续本轮后端审查；同执行树的 13 个成功 CI 作业不代表 Windows 或整个工作流通过。原始复现及日志存放于仓库外，本文以 `$SCRATCH` 指代证据目录，不提交执行主机路径、账户或完整会话日志。

## 必须修复

下表只计一次每个根因。2E-GIT-01 的实现早于 L05，按 §1.8 在「既有问题」中单独展开；本批新增 legacy 消费入口暴露相同只读契约问题，仍须一并处理。

| 编号 | 级别 | 问题 | 来源 |
| --- | --- | --- | --- |
| 2E-CLI-01 | P1 | Legacy 接入共享命令，但没有配套初始化终端状态及运行桥接，导致 Agent 部分切换、上下文选项未消费、计划批准无法接续 | 3c66dd1 新增入口 |
| 2E-DIR-01 | P1 | 目录提交期间取消后，已发布权限与项目指令根不同步 | 后续 3b726f5 与 L05 的当前共享接线 |
| 2E-DIR-02 | P1 | Legacy 同 ID 重开丢失待发附件 | 3c66dd1 |
| 2E-DIR-03 | P2 | 恢复使用持锁前旧快照，覆盖另一顺序写入者已保存的新目录 | 3c66dd1 |
| 2E-UTIL-01 | P1 | 剪贴板失败或取消只杀直系进程，后代继续执行；继承管道可延长超时等待 | 3c66dd1 |
| 2E-UTIL-02 | P2 | Legacy 终端诊断把实际提交键误报为已经绑定的换行键 | 3c66dd1 |
| 2E-UTIL-03 | P2 | PowerShell UTF-8 初始化前缀破坏原命令顶层 `using` 语法 | 5e36f5a |
| 2E-GIT-01 | P1 | 只读 Git 入口接受写文件参数，并在无参数读取时执行本地配置的 external diff | 既有 fbfaf462；3c66dd1 新增 legacy 暴露，详见「既有问题」 |

### 2E-CLI-01 — P1 — Legacy 缺少共享命令所需的会话初始化和运行桥接

**位置：** `box_agent/cli.py:2602-2672`、`3098-3103`、`2155-2165`、`2182-2190`；实际错误消费点为 `box_agent/cli_commands.py:471-473`、`824-826`。

**归属：** L05 `3c66dd1` 将共享 `CommandController` 接到 `run_agent(..., cli_options=None)` 的 legacy 入口，但初始化 `context_policy`、绑定 `_terminal_settings` 及消费终端运行选项仍只发生在 `terminal_settings is not None` 的分支。新建一个 `CLISettings` 交给控制器不等于初始化它依赖的真实 `AgentSession`。本条合并同一接线缺口的三种表现，不拆成重复问题。

**触发与证据：** 仓库外离线夹具使用真实 legacy 输入循环和原生会话，得到以下结果：

| 场景 | 实际结果 |
| --- | --- |
| 执行 `/agent codex` | `apply_agent_profile` 已把真实 profile 改成 `codex`，随后读取不存在的 `session.context_policy` 报错；控制器设置仍显示 `hybrid`，形成部分切换。 |
| 执行 `/context auto off` 后发送任务 | `session.context_policy.auto_compact` 已为 `false`，但真实 `run_events` 收到的 `options.compact_engine` 仍为 `None`，没有经过 `context_run_options`。这是选项未传入运行的证据，未冒充已测得一次大上下文压缩。 |
| 真实 CLI 子进程执行 `/plan on`、任务、`/approve` | 本地 loopback SSE 提供者只收到一次请求；原生 `tool/result` 已含 `plan_snapshot.approval.required=true,state=pending`，CLI 的 `pending_plan_approval` 仍为 `None`，`/approve` 报 `There is no pending plan approval`。 |

第三个场景使用现有离线 CLI 服务夹具及真实 Session Log，原生工具回执和 CLI 接收状态分别核对。实际 `last_stop_reason` 是 `end_turn`，本报告不将它改写为另一个停止原因，也没有观察到工具权限绕过。两份仓库外用例合并执行结果为 **3 passed，exit 0**；此处的通过表示成功确认缺陷，产品未修复。证据见 `$SCRATCH/review-2e-lead/legacy_routing_repro.log`、`test_legacy_routing_repro.py`、`test_legacy_plan_repro.py`。

**影响与级别：** 新入口可见的命令实际部分生效或无法完成约定工作流，属于功能和终端契约错误 P1。对应 interfaces §10 的现代/legacy 共享分派，不要求实施 U/W 界面。

**修复建议：** 将命令后端必需的会话初始化与 UI 选择分开，legacy 也完整建立 profile/context/plan 状态；共享运行路径一致消费设置及原生待批准回执，批准后沿原有运行服务继续。补足真实 legacy `/agent`、上下文运行选项及计划批准接续回归，保留原生权限门和现有输入归属。

### 2E-DIR-01 — P1 — 目录提交期间取消后，权限已发布但项目指令根仍旧

**位置：** `box_agent/agent_profiles.py:627-629`，对应 live 发布为 `590-602`；取消收束行为在 `box_agent/session_log.py:54-96`，后续输入消费在 `box_agent/agent.py:1122-1128`、`box_agent/project_instructions.py:423-430`。

**归属：** 具体引入点为后续 `3b726f5852b9a90d79927031044d4472cc1b4dbb`：它把项目指令目录更新放在 L05 持久化调用之后。该问题属于当前共享服务的整合缺陷，不能说成 `3c66dd1` 单独引入；后续批次可引用本编号避免重复计数。

**触发：** 真实会话原本只授权 workspace；另有 shared 目录及 `shared/AGENTS.md`。调用 `add_session_directories`，在 metadata 已写入、会话 writer 尚未完成的窗口取消任务。`run_session_write` 按既有语义等待 worker 收束，worker 继续发布新权限、输入目录及 SessionOptions，然后向调用者传播 `CancelledError`。因此后面的 `set_extra_allowed_directories` 不再运行。

**证据：** 受控线程事件仅安排取消窗口，metadata 写入、权限引擎、Session Log 和随后 `session.add_user_input()` 均为真实实现。取消后观测为：

| 状态 | 实际值 |
| --- | --- |
| 会话目录与已保存 metadata | 均含 shared |
| shared 文件的读取权限 | 已放行 |
| shared 文件的输入接纳 | 成功 |
| `project_instructions.allowed_roots` | 仍只有 workspace |
| shared 中的指令哨兵 | 未进入指令快照 |

证据在 `$SCRATCH/review-2e-dirs-repro-config-retry.log` 第一条结果，前次执行亦相同。该组合脚本在此场景成功输出之后，后续独立 CLI fixture 因临时路径配置失败而 **整体 exit 1**；该失败完整保留，没有把组合执行记为通过，也没有用其后续失败否定已经完成的取消场景。

**影响与级别：** 同一会话继续接纳已授权目录的文件，却遗漏该目录应加载的项目指令，符合取消和功能契约错误 P1。项目指令不是 OS 安全边界，本条不扩大为凭据泄露结论。

**修复建议：** 把指令候选准备及发布纳入同一目录变更归属，使 PermissionEngine、输入根、SessionOptions 与指令根/快照一致生效，避免必要步骤落在「已提交但可传播取消」的 await 之后。保持现有会话写入的收束语义，不把已落盘的提交当成未提交回滚；提交期间不能让新输入使用部分状态。

### 2E-DIR-02 — P1 — Legacy 同 ID 重开丢失待发附件

**位置：** `box_agent/cli.py:3154-3156`、`3098-3103`；适配器 `box_agent/cli_input.py:925-953`，共享交接接口 `box_agent/cli_commands.py:308-333`。

**归属：** L05 `3c66dd1` 新增 legacy 控制器及附件/重开命令接线时引入。当前后续同 ID 目录与项目服务交接没有补上待发输入。

**触发与证据：** 真实 legacy 入口执行 `/attach queued.txt` 后执行 `/hooks reload`。重开前附件已进入旧控制器，产生的 `SessionSwitch` 仍为同一 ID，但 `pending_input is None`。重开同 ID 后 `/files` 为空。受控脚本输出 `attached_before_reopen=true,same_id=true,switch_has_pending=false,empty_attachments_after_reopen=true`，最终退出码 0。详见 `$SCRATCH/review-2e-dirs-repro-remaining.log` 及 `review_2e_dirs_repro.py`。

**影响与级别：** 待发附件因输入所有者交接缺失而静默丢失，违反 `docs/ui.md:222` 的同会话同目录重开契约，属于 P1 输入队列归属问题。没有将尚未构造的所有草稿、重试或队列场景另行报成缺陷。

**修复建议：** 重开前从旧控制器取走完整 `pending_input`，由外层切换传给新控制器；legacy 适配器实现共享交接实际需要的草稿取得/恢复接口。保持新 ID、分叉、恢复其他会话和切换工作区的清空规则。用真实同 ID 重开验证附件只交接一次且继续可发送。

### 2E-DIR-03 — P2 — 恢复以持锁前旧快照覆盖另一写入者已保存的新目录

**位置：** `box_agent/cli.py:2313-2326`、`2538-2542`、`2584-2586`。

**归属：** 提前读取一般 metadata 的结构原已存在；把附加目录从该快照恢复并重新写入的路径由 L05 `3c66dd1` 新增，本条目录覆盖属于新增回归。

**触发：** 启动者甲提前打开同 ID 会话，读取目录 A 后关闭 writer 锁，再初始化模型。此窗口内，写入者乙合法取得同一锁，保存 `[A,B]` 后关闭。甲正式打开会话后仍使用旧 A 装配，并把 `extra_allowed_directories` 写回 `[A]`。两个写入者从未同时持锁，现有单 writer 限制不会阻止该顺序。

**证据：** 仓库外脚本在真实 `run_agent` 的 LLMClient 工厂边界安排上述顺序；两个写入均用真实 `SessionService.open()` 与 Session Log，没有 mock metadata 或绕过锁。先确认存储为 `[first,concurrent]`，启动结束后重新打开读到 `[first]`，`new_grant_retained=false`。场景与附件重开合并执行 **exit 0**，证据为 `$SCRATCH/review-2e-dirs-repro-remaining.log`。

**影响与级别：** 同 ID 已成功保存的目录授权被恢复过程静默覆盖，是可构造的持久化边界回归 P2。

**修复建议：** 以最终取得 writer 归属的 Session Log 为恢复真相，重新读取并校验全部已存目录，再合并本次显式 `--add-dir` 后装配和持久化；或从第一次读取到装配持续持有同一归属。仅在前面追加一次无锁读取不能解决旧快照覆盖。

### 2E-UTIL-01 — P1 — 剪贴板失败和取消没有回收本操作的后代

**位置：** `box_agent/terminal_utilities.py:88-94`、`106-110`、`114-127`。

**归属：** 3c66dd1 新增复制服务。启动时没有建立本操作的进程树归属，超时或取消仅对直系 PID `kill()` 后等待；非零退出直接报错，没有回收其后代。现有清理用例仅观察直系 `returncode`。

**触发与证据：** Linux 隔离提供者使用现有 Python 解释器，正文只经 stdin，读取后启动一个延迟写 marker 的后代。分别让直系提供者等待超时、等待取消、退出 7，结果如下。所有文件均为受控临时数据，未操作系统剪贴板。

| 路径 | 调用结果 | 直系进程 | 后代实际行为 |
| --- | --- | --- | --- |
| 0.4 秒超时 | 报 timed out | -9 | 返回时仍存活，随后写出完整正文 |
| 取消 | 传播 `CancelledError` | -9 | 返回时仍存活，随后写出完整正文 |
| 非零退出 | 报 status 7 | 7 | 返回时仍存活，随后写出完整正文 |

另一构造发送 2,000,000 字符，提供者不读 stdin，后代继承该管道并等待 1.5 秒。超时设为 0.1 秒后，0.4 秒检查直系已是 -9、复制任务仍未完成；直到后代退出才返回，耗时 **1.659 秒**。管道背压和迟到写入同属进程归属缺失，合为一条。复现脚本 `review-2e-util-repro.py`、`review-2e-util-backpressure.py` 均 exit 0，测试 harness 已回收自己创建的后代。

**影响与级别：** 取消后操作仍有后续外部效果，且失败清理可继续等待继承管道，违反取消归属及 interfaces §10.2 的超时/回收契约，定 P1。

**修复建议：** 为复制操作建立自身进程树归属，在失败、超时和取消时收束整棵自有树及 stdin，回收有界，重复取消不能丢弃清理归属。成功交接应保留剪贴板提供者需要的后台服务：上游 [wl-copy 的选择回调](https://github.com/bugaevc/wl-clipboard/blob/master/src/wl-copy.c) 与 [xclip 的输入模式](https://github.com/astrand/xclip/blob/master/xclip.c) 均有父进程成功退出、后代继续服务 selection 的实现，不能照搬「正常成功也杀整树」的 Bash 前台清理策略。验证失败后无迟到写入、背压清理有界，以及成功后台提供者继续服务。

### 2E-UTIL-02 — P2 — Legacy 终端诊断把提交键误报为换行键

**位置：** `box_agent/terminal_utilities.py:165-168`，消费点 `box_agent/cli_commands.py:593-597`；legacy 实际输入构造 `box_agent/cli.py:3070-3097`、`3133-3137`，适配器 `box_agent/cli_input.py:928-929`。

**归属：** 新增诊断由 3c66dd1 引入。Legacy 本来就与现代输入层有不同绑定，本条只要求诊断准确反映当前输入层，不要求实现 U22 新按键界面。

**触发与证据：** 诊断无条件把反斜杠加 Enter、Ctrl+J、Alt+Enter 都报告为 `newline/bound_in_application`。从固定源码 AST 抽取原 legacy KeyBindings、原绑定函数及原 PromptSession 构造，用 prompt_toolkit 的 PipeInput/DummyOutput 实际驱动，得到：

| 输入 | Legacy 实际结果 |
| --- | --- |
| `first`、单个反斜杠、Enter | 直接提交末尾含反斜杠的 `first` |
| `first`、Alt+Enter | 直接提交 `first` |
| `first`、Ctrl+J、`second`、Enter | 提交含真实换行的两行文本 |

现代 `TerminalInput` 的三个绑定见 `box_agent/cli_input.py:1448-1479`，legacy 只添加 Ctrl+J。仓库外 `review-2e-util-keybindings.py` 实际 exit 0；这是输入状态机与管道证据，不称为物理终端 UI 实测。

**影响与级别：** 用户按当前诊断输入多行时会提前提交任务，属于能力报告边界错误 P2，违反 interfaces §10.2 与 ui §6.3。`changed:false` 本身正确。

**修复建议：** 从当前输入适配器取得真实应用绑定，或明确限定结果适用的适配层；legacy 未提供的键不能标为 `bound_in_application`。继续保留宿主 Shift+Enter 未知状态与只读诊断行为。

### 2E-UTIL-03 — P2 — PowerShell 编码前缀破坏顶层 using 语法

**位置：** `box_agent/tools/bash_tool.py:1157-1162`。

**归属：** 5e36f5a 把原来直接作为 `-Command` 参数的原命令改为「赋值语句、换行、原命令」；604b477 修复测试准备，未修此语法问题。

**触发与静态证据：** Windows 没有 bundled Bash、选择 Windows PowerShell 的路径，原本合法的命令为：

```powershell
using namespace System.Text
[StringBuilder]::new('目录')
```

生产启动器实际提交给 `powershell.exe -NoProfile -Command` 的文本必为：

```powershell
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false);
using namespace System.Text
[StringBuilder]::new('目录')
```

[Windows PowerShell 5.1 的 about_Using](https://learn.microsoft.com/en-us/powershell/module/Microsoft.PowerShell.Core/about/about_using?view=powershell-5.1) 规定 `using` 必须先于脚本其他语句，前面不能有非注释语句。该精确字符串构造与目标版本语法足以确定解析回归；共享启动器的前台、后台及宿主直接 shell 都可触达，ACP/SDK 装配的同一 BashTool 亦消费此路径。

**影响与级别：** 合法的顶层 `using namespace/module/assembly` 命令因新增前缀失效，属于平台回归 P2。当前编码测试只含普通输出、退出码、异常和文件编码场景。

**修复建议：** 保持 UTF-8 输出传输，同时让原命令处于不被前置语句破坏的合法脚本解析边界；保留原退出码、取消、进程归属及文件命令默认编码。增加顶层 `using` 的共享启动器回归，最终取得原生 Windows 执行证据。

**证据边界：** 本机没有 PowerShell/Windows 运行时，没有跑出原生 Windows 解析错误或验证修复。本条是生产构造与目标语法约束形成的确定静态证据，不能计作 Windows 测试通过，H03 仍未解除。

## 建议修复

没有独立 P3 条目。每条具体缺陷的必要回归随修复建议列出；未把泛化的缺测或风格偏好另报为问题。

## 既有问题

### 2E-GIT-01 — P1 — 只读 Git 入口仍能写外部文件和运行 external diff

**位置：** `box_agent/cli_commands.py:873-900`，尤其 `895-899`；本批新增 legacy 调用点为 `box_agent/cli.py:3098-3103`、`3150-3156`。只读约定见 `docs/ui.md:248`。

**归属：** `git blame` 与 `3c66dd1^` 的原文均确认，检查首个 verb 后传递其余参数的实现来自 **fbfaf462**，在 L05 之前已存在。L05 新增 legacy 控制器接线，使该入口在 legacy 同样可达。因此标为既有根因、本批新增消费入口暴露；它不计入 L05 新增 6 项，但计入本轮必须处理的 8 项。

**调用层：** `CommandController.dispatch` 仅允许 `status/diff/log/branch/show` 的首个 verb，只有 branch 对后续参数再限制，随后直接执行 `subprocess.run(["git","--no-pager",*git_args], cwd=self.workspace, capture_output=True, text=True)`。`--no-pager` 不能保证其余 Git 参数和配置只产生终端输出。

**场景一：显式参数覆盖工作区外既有文件。** 仅在仓库外创建合成 Git repo，设置一个已跟踪文件的差异，并在该合成 workspace 外预先写入 `outside-existing.txt`。四个真实分派均返回 `handled=true,prompt=None`，该既有文件被 Git 输出覆盖：

```text
/diff --output=<临时目录>/outside-existing.txt
/git diff --output=<临时目录>/outside-existing.txt
/git log -p --output=<临时目录>/outside-existing.txt
/git show --output=<临时目录>/outside-existing.txt
```

原内容为受控的 `user-owned fixture` 一行；调用后变为 diff 或 commit 输出，摘要实际变化。没有把「输出文件尚不存在」当成既有文件覆盖证据。这里的路径由用户显式参数提供，报告不将其推断为模型自主获得任意文件写权限。

**场景二：无参数读取触发本地配置的外部进程。** 只在合成 repo 的 `.git/config` 设置 `diff.external`，值为受控 Python 程序，它执行时在合成 workspace 外写 marker。系统 Git 配置被禁用，全局配置指向隔离空文件，未读取或修改用户配置。结果：

| 命令 | 外部程序实际执行 |
| --- | --- |
| `/diff --ext-diff` | 是 |
| `/git diff --ext-diff` | 是 |
| `/diff` | 是 |

最后一行证明即使用户只请求默认差异显示，现有本地 Git 配置仍可令进程执行；其与显式 `--ext-diff` 是不同触发条件。配置来源是本地 `.git/config`，没有声称远端仓库正常提交能携带该配置，也没有声称这是 shell 字符串注入。

**证据：** `$SCRATCH/review-2e-lead/git_readonly_repro.py` 与 `git_readonly_repro.json`，Git 2.56.1，脚本实际 exit 0。所有 Git 初始化、提交、配置和文件覆盖仅发生在合成 repo 与受控临时文件，不涉及本工作仓库 Git 状态。

**影响与级别：** 终端声称的只读 Git 命令可以执行明确的文件写入或本地 external diff，属于 P1 对外契约错误。上述两个场景分别要求用户提供写参数、或本地存在 external diff 配置；现有证据不支持将它扩大为无前提的远程执行、凭据泄露或模型权限边界失效。

**修复建议：** 在共享分派层定义可支持的只读参数组合，拒绝写文件及外部执行选项，显式关闭 external diff/textconv 一类读取时执行扩展，并确保用户参数顺序不能重新开启它们。保留真实 Git 的路径与 revision 语义，对不支持的组合返回明确错误。回归同时覆盖现代/legacy、既有外部输出文件保持原样、无参数读取不执行合成 external diff，以及正常 status/diff/log/show/branch 输出。

已由 604b477 修正的 Windows 测试返回字段和 ANSI 期望值准备问题没有重报。H02 规则文件不可获得、H03 Windows 证据缺口、H04/H05 人工环境限制仍沿原计划保留，不作为本轮新增代码缺陷。

## 验证证据

### 审查覆盖与历史归属

仓库外 manifest、review map、assignment plan 和 next-batch briefs 的 31 个路径已逐一对齐；16 个生产路径、8 个测试路径、7 个文档路径没有遗漏。三位审查者按 13/14/4 分配，各自读取选定原始 diff 与当前完整相关实现，而非只审测试或新增片段。下表的「通过」只出现在具体执行证据中，静态覆盖不等同于功能通过。

| # | 路径 | 主责 | 已完成的当前实现/契约与原始差异覆盖 |
| --- | --- | --- | --- |
| 1 | `box_agent/agent.py` | 目录/输入 | 项目服务、原生输入与附件准备、注入接纳、DefaultContextEngine；最终授权根消费及后续冻结输入接线。 |
| 2 | `box_agent/agent_profiles.py` | 目录/输入 | 权限工具全集、模式切换锁、候选 engine、metadata 提交、live 发布/回滚、目录与项目指令接线；2E-DIR-01。 |
| 3 | `box_agent/agent_service.py` | 目录/输入 | 当前 `start` 全流程，经 `session.add_user_input` 接纳的归属、真实 SDK 调用。 |
| 4 | `box_agent/agent_session.py` | 目录/输入 | 默认空根、输入准备标记/finally、完整 open/SessionOptions 绑定、运行选项。 |
| 5 | `box_agent/cli.py` | 主审 | CLI 配置和恢复、目录装配、headless/stream-json、legacy/现代分派、运行桥接、外层 SessionSwitch；3c66dd1 所有选定变化及当前消费者。 |
| 6 | `box_agent/cli_commands.py` | 主审 | 当前控制器完整命令分派、别名/帮助、状态版本、目录/复制/诊断/附件/本地工作流与 Git；714f972 选定状态修复。 |
| 7 | `box_agent/cli_input.py` | 目录/输入 | 文件引用与 prepare_input、结构化菜单/补全/别名、LegacyCommandInput、真实输入绑定与所有权。 |
| 8 | `box_agent/context_input.py` | 目录/输入 | 构造和 restore adoption/settlement、完整请求准备、candidate/commit 两次版本与授权复核。 |
| 9 | `box_agent/injections.py` | 目录/输入 | 同步/异步输入提交、幂等、队列消费与 native agent 的目录参数。 |
| 10 | `box_agent/input_preparation.py` | 目录/输入 | 当前完整文件；自定义命令/MCP 冻结、local_reply、resource images 与实际根传递。 |
| 11 | `box_agent/input_resources.py` | 目录/输入 | 当前完整文件；URI/编码/绝对路径、canonical containment、link/stat/hash、最终版本复核。 |
| 12 | `box_agent/session_control.py` | 目录/输入 | metadata 合并、writer/lifecycle 归属、完整 fork 清空和同 ID open、项目服务管理。 |
| 13 | `box_agent/terminal_commands.py` | 主审 | 完整规范目录及别名映射、兼容 COMMANDS、split/canonical/entries 和真实补全/帮助消费者。 |
| 14 | `box_agent/terminal_directories.py` | 目录/输入 | 完整规范化、路径验证/去重、会话读取、活动/输入准备门、权限锁与发布调用。 |
| 15 | `box_agent/terminal_utilities.py` | 工具/平台 | 完整正文提取、有效历史与控制内容过滤、提供者选择/编码、失败取消归属、只读诊断。 |
| 16 | `box_agent/tools/bash_tool.py` | 工具/平台 | 5e36f5a 前缀改动及当前完整相关前台/后台/共享 launcher、UTF-8 读取、退出/取消/进程归属和权限消费者。 |
| 17 | `docs/data-model.md` | 主审 | L05 metadata 字段、会话增量恢复/分叉与授权根数据；当前 §4/4.4 及关联输入事实。 |
| 18 | `docs/decisions.md` | 主审 | L05 原始决策与当前决策链，重点 D10/D26/D29/D47；Windows/只读审查和后端范围限制。 |
| 19 | `docs/dev-core.md` | 主审 | §1 全部规则、§1.8 分级、L05 与平台编码要求、验证状态链和现有 CI 门禁。 |
| 20 | `docs/dev-plan1.md` | 主审 | 批次归属、当前 HEAD/执行树/门禁证据、H02/H03/H04/H05 与 U/W 排除；root 并行进度修改单独识别。 |
| 21 | `docs/interfaces.md` | 主审 | §10 全部目录/复制/诊断/命令/Shell 契约，关联会话、ACP/SDK、项目指令与冻结输入。 |
| 22 | `docs/milestones.md` | 主审 | L05 所属阶段、各批开发/审查顺序与后端、U/W 的实施边界。 |
| 23 | `docs/ui.md` | 主审 | §5 会话/状态/输入契约与 §6 命令，含同 ID 待发交接、只读 Git、目录、复制和诊断。 |
| 24 | `tests/test_cli_commands.py` | 主审 | 原始新增差异及当前全文件；原有用例本机执行。 |
| 25 | `tests/test_cli_experience_process.py` | 主审 | 所有 L05/714f972 选定差异、当前相应进程/PTY 测试及共用夹具；状态、目录恢复、复制诊断 Todo 三项本机执行。 |
| 26 | `tests/test_cli_permission_dialogs.py` | 目录/输入 | 5e36f5a 测试双目录字段与真实交互调用上下文；当前全文件本机执行。 |
| 27 | `tests/test_cli_session_trace.py` | 目录/输入 | 原始 legacy 本地分派/别名与当前 trace fixture/实际运行调用；当前全文件本机执行。 |
| 28 | `tests/test_cli_slash_menu.py` | 主审 | 原始结构化目录/别名补全差异及当前全文件；本机执行。 |
| 29 | `tests/test_terminal_directories.py` | 目录/输入 | 全部目录新增用例、Windows UTF-8 读取修正、后续设置路径；当前全文件本机执行。 |
| 30 | `tests/test_terminal_shell_encoding.py` | 工具/平台 | 5e36f5a 的 6 个 Windows 编码场景及 604b477 两项测试修正；当前全文件读取和本机收集，6 项按 Windows 条件跳过。 |
| 31 | `tests/test_terminal_utilities.py` | 工具/平台 | 当前全文件及原始复制/诊断用例，正文过滤、平台选择与直系失败/取消清理；本机执行。 |

### 必要的跨模块实际消费者

| 消费链 | 交叉阅读与结论边界 |
| --- | --- |
| 现代、legacy 与无头 CLI | `cli.py` 的真实入口、`_run_session_turn`、`_run_interactive_terminal`、外层重开；`terminal_models.py`、`context_control.py`、`cli_settings.py` 与当前控制器设置消费。已确认的 legacy 差异集中于相应条目；未把现代或 headless 用例通过替代 legacy 验证。 |
| 原生目录/权限装配 | `session_assembly.py:288-311,1088-1105`、`agent_runtime.build_permission_engine`、`tools/permissions.py:238-262,580-590`、`tools/safety.py:1240-1262`；授权路径沿同一根集合，普通文本/URI/UserInput.context 不生成新目录授权。 |
| 输入接纳、重放与 fork | `AgentSession.add_user_input → aprepare_user_input → agent native acceptance → ContextEngine`；未接纳的文件在 candidate/commit 复核，同 ID 已接受事实维持幂等；`SessionService.fork` 对新 ID 追加空目录 metadata，既有历史不等于新能力。 |
| 子代理 | `tools/sub_agent_tool.py:386-395,1744,1909-1932`、`sub_agent_capabilities.py` 使用父会话 live tools 后再收窄能力；没有启动外部代理或把静态阅读当作子模型实测。 |
| ACP | `acp/__init__.py:3085-3100` 的默认 SessionOptions 仍为空附加目录；会话 owner/rebind/turn cleanup 与共享 Bash 装配已读。L05 不新增 ACP RPC，协议 additionalDirectories 不被当成隐式输入授权。 |
| SDK | `sdk.py:31-49 → AgentService.start → AgentSession.add_user_input`；借用已建会话的真实授权，不另读 CLI metadata 授权。共享 Bash 的平台语法问题可沿此链消费。 |
| 历史与复制正文 | `SessionLog.run_session_write/history_messages/_active_events`、`session_history.effective_events`、`llm.think_tag_splitter.split_inline_think`、`input_policy.record_input_reply`；核对有效分支、runtime/local_reply、思考/工具/压缩节点和控制字符排除。 |
| Shell 与进程归属 | `terminal_shell.run_shell_command → run_foreground_command → _ShellProcessRunner`，`BackgroundShellManager`、`bash_windows_job.create_owned_windows_subprocess/WindowsCommandJob`、`process_cleanup`、`tools.setup.add_workspace_tools`；前后台输出、退出码、取消及已有 owner 机制保持独立核对。 |
| 命令冲突和输入冻结 | `custom_commands.catalog.resolve`、当前输入准备与 `CommandInvocation`；内置规范名/别名优先及 reserved passthrough 已读，没有把后续自定义命令的预期冻结行为误判成 L05 回归。 |

### 原有定向测试

本机为 Linux/Python 3.12，使用现有 `.venv`，不更新依赖。所有本机执行均按最多两个测试作者的槽位协调；结束时槽位全部释放。测试设置 `PYTHONDONTWRITEBYTECODE=1`、隔离 `BOX_AGENT_HOME` 和仓库外 `--basetemp`，关闭 pytest cacheprovider；项目原有每用例 HOME/USERPROFILE 隔离保持。下面 `$SCRATCH` 为同一仓库外证据根。

| 测试组 | 实际选择 | 结果 |
| --- | --- | --- |
| 主审 | `tests/test_cli_commands.py`、`tests/test_cli_slash_menu.py`，以及 experience_process 中 `test_real_status_reports_package_version_and_preserves_context`、`test_real_directory_resume_revalidates_grants_and_scopes_input`、`test_real_pty_directory_copy_diagnostics_and_todo_aliases` | **78 passed，2 warnings，23.94s，exit 0** |
| 目录/输入 | `tests/test_terminal_directories.py`、`tests/test_cli_session_trace.py`、`tests/test_cli_permission_dialogs.py` | **63 passed，1 warning，11.98s，exit 0** |
| 工具/平台 | `tests/test_terminal_utilities.py`、`tests/test_terminal_shell_encoding.py` | **37 passed，6 skipped，1 warning，1.71s，exit 0** |

原有定向合计 **178 passed、6 Windows-only skipped**。跳过不计 Windows 通过。警告分别为关闭 cacheprovider 后既有 `cache_dir` 配置不被识别，以及 POSIX `forkpty()` 的多线程弃用提示；未修改配置或断言以消除警告。

实际命令形式如下，三组独立执行，没有重复跑完整产品主集：

```bash
PYTHONDONTWRITEBYTECODE=1 BOX_AGENT_HOME=$SCRATCH/review-2e-lead/original-tests-state .venv/bin/python -B -m pytest -q -p no:cacheprovider --basetemp=$SCRATCH/review-2e-lead/pytest-original tests/test_cli_commands.py tests/test_cli_slash_menu.py tests/test_cli_experience_process.py::test_real_status_reports_package_version_and_preserves_context tests/test_cli_experience_process.py::test_real_directory_resume_revalidates_grants_and_scopes_input tests/test_cli_experience_process.py::test_real_pty_directory_copy_diagnostics_and_todo_aliases
PYTHONDONTWRITEBYTECODE=1 BOX_AGENT_HOME=$SCRATCH/review-2e-dirs-home .venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=$SCRATCH/review-2e-dirs-pytest tests/test_terminal_directories.py tests/test_cli_session_trace.py tests/test_cli_permission_dialogs.py
PYTHONDONTWRITEBYTECODE=1 BOX_AGENT_HOME=$SCRATCH/review-2e-util-state .venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=$SCRATCH/review-2e-util-pytest tests/test_terminal_utilities.py tests/test_terminal_shell_encoding.py
```

主审与目录组原始日志分别为 `$SCRATCH/review-2e-lead/original-tests.log`、`$SCRATCH/review-2e-dirs-tests.log`；工具组完整执行结果保留在本轮工具回执及协审记录。

### 隔离复现与失败尝试

| 证据 | 执行状态与用途 |
| --- | --- |
| `review-2e-lead/git_readonly_repro.py` / `.json` | exit 0；4 种既有文件覆盖、3 种 external diff 调用，全部限于合成 repo。 |
| `review-2e-lead/test_legacy_routing_repro.py`、`test_legacy_plan_repro.py` | 合并 3 passed，6.30s，exit 0；真实 legacy 设置和批准接续缺陷。 |
| `review_2e_dirs_repro.py --remaining` | exit 0；真实同 ID 附件交接、两个顺序持锁者的恢复覆盖。 |
| `review-2e-dirs-repro-config-retry.log` 第一条结果 | 取消场景已完成并确认权限/指令不一致；同次组合的后续 fixture 失败，整体 exit 1 保留。 |
| `review-2e-util-repro.py`、`review-2e-util-backpressure.py` | 均 exit 0；受控提供者的超时、取消、非零后代和管道背压，所有自建后代已回收。 |
| `review-2e-util-keybindings.py` | exit 0；原 legacy 绑定 AST 与真实 PipeInput/DummyOutput，未宣称物理宿主键盘实测。 |
| PowerShell 顶层 using | 当前生产命令构造及 Windows PowerShell 5.1 官方语法，原生 Windows 未执行。 |

复现准备阶段遇到过 BOX 根/工作区/prompt 路径不相容、Obsidian import-time 默认路径和临时父目录未建等夹具错误，仅调整了仓库外夹具。主审早期的直接 fake provider 还产生过未提供工具的无效调用，以及错误预期停止原因的断言；这些假设已被真实工具回执排除，未纳入缺陷或通过计数。实际权限门拒绝了未批准执行，没有报告不存在的权限绕过。原始失败输出均保留在 scratch，成功的最终复现单独列出。未重写仓库测试、fixture、源码或历史日志以得到期望结果。

### 同执行树的 CI 与三平台边界

基线依据 `docs/dev-plan1.md`、`docs/review/dev-plan1-supplement-baseline.md` 的已封存真实证据：868e4529 相对 447b1e5 只改四份文档，docs/ 外 2417 个条目的路径、mode、类型和 blob 相同。执行树序列 SHA-256 为 `5d9d7737f24f8286087ff9e0a20c2442ad9035ca3a0dc2ace76bbbada89e58ed`。本轮核对 HEAD 未变，未把纯文档提交未触发的新 CI 计作通过。

| 来源 | 已有证据 | 保留的限制 |
| --- | --- | --- |
| 447b1e5 普通 CI 49056493168 | 13 个应执行作业成功且日志可读。Linux 3.12 主集 17028/497、ACP 247/1；Linux 3.10 主集 17025/500、ACP 247/1；Ubuntu terminal 2134/6、macOS terminal 2131/9；数字为 passed/skipped。其余应执行辅助作业成功。 | 这些是对应成功作业，不是整个 workflow 成功。 |
| 同 run 的 Windows terminal | job 150897793494 超过 30 分钟 job 上限后 cancelled；三次终态日志 404，artifact 为空。 | 没有该轮完整计数、失败节点、内部 124 或 25 分钟步骤超时证据；Windows 未通过。 |
| 第七 Windows full | 9d496823 的 run 49053065700 / job 150886444283 超过 1 小时取消；三次终态日志 404，artifact 为空。 | 来源比本轮执行树旧，不能借它推断当前失败节点，也不能计通过。按 D47/H03 封存缺口后继续已授权工作。 |
| 本轮本机 | Linux 定向原有测试与受控 CLI/PTY/管道/进程复现。 | 未执行原生 Windows PowerShell、真实桌面剪贴板、物理终端、真实 Office 或宿主安装重启。H04/H05 保留。 |

本轮到达的是固定源码的定向验证及隔离行为确认，没有进行运行时安装、宿主重启或真实 Office 新任务实测。U17/U22 与其他 U/W 界面未实施，也未以命令数据或管道输入替代其界面验收。

### 只读过程

审查开始时固定 HEAD 且工作树为空；过程中仅观察到 root 对 `docs/dev-plan1.md` 的进度更新。三位审查者没有修改源码、测试、fixture、依赖或 Git 状态；合成 repo 的受控 Git 操作与当前工作仓库分离。主审在两份完整协审结果齐备后一次写入本文件。未启动 Claude Code、外部 CLI 代理、真实模型/MCP/Office 服务或凭据读取，没有边审边修、提交、标签、发布或上游操作。

## 结论

**要求修改。** 全部 31 个路径与必要跨模块消费链的一轮只读审查完成，8 项确认问题按根因去重：**P1 × 5、P2 × 3**；其中 6 项由 L05 开发/CI 修复引入，1 项由后续 3b 项目指令接线产生，1 项为既有 Git 根因在本批新增 legacy 入口暴露。没有确认 P0 或独立 P3，不把未能构造的猜测定级。

原有定向测试通过与缺陷复现成功不代表产品缺陷已经修复。下一步应依据完整报告先明确修复契约，再统一实施并进行有目标的回归与对应平台 CI；本报告不宣布修复完成，也不启动第二轮阶段审查。Windows/H03 继续保持未通过及证据不足状态。

## 修复处理记录

以下为本轮完整报告结束后的集中修复事实，不是第二轮审查。修复依据D48/D49先行契约，当前源码已完成，提交和实际CI结果见[dev-plan1.md](../dev-plan1.md)。原报告的行号仍指固定审查HEAD868e4529，不用修复后位置覆盖历史证据。

| 编号 | 处理 | 修复验证 |
| --- | --- | --- |
| 2E-CLI-01 | legacy后台初始化与UI选择分离，沿共享运行桥消费Agent/context和原生计划回执，保留首开original默认 | 真实AgentSession状态与context、CLI回环服务按原request_id/plan_id批准续跑；纳入98项修复组，51项兼容组均exit0 |
| 2E-DIR-01 | 指令候选在既有锁内准备，与权限/输入/options在原同步回调一起发布；配置busy门覆盖提交 | 24项定向exit0，含候选失败、提交前/已落盘取消、真实JSONL/输入/请求指令和既有目录增删兼容 |
| 2E-DIR-02 | 同ID重开只取走一次待发状态，按序消费已接纳队列，legacy支持实际草稿取消交接 | 附件/重试/队列/草稿、真实PipeInput与既有PTY重开/跨ID清空；纳入上述CLI两组 |
| 2E-DIR-03 | 最终取得writer后重新读取和校验目录，再合并显式值 | 两个真实顺序writer保留新目录；目录失效时拒绝恢复并保留metadata；纳入上述CLI组 |
| 2E-UTIL-01 | 自有进程归属、失败/取消/非零/通信错误有界清理，成功保留服务后代；Windows显式release | 最终工具与归属组56通过/32 Windows跳过/exit0，Linux真实迟到写入、2MB背压、重复取消与成功daemon已验证；Windows待CI |
| 2E-UTIL-02 | 服务接受实际input_mode，两CLI适配器传递真实类型，legacy仅Ctrl+J标作应用换行 | 工具组及CLI消费验证通过，不新增按键 |
| 2E-UTIL-03 | UTF-8初始化与原PowerShell正文独立解析，正文令牌保持 | 原生模块24例覆盖using、param/CRLF/字面量、三消费者退出/取消；本机均平台跳过，实际Windows待CI |
| 2E-GIT-01 | 共享terminal_git服务限定只读组合，关闭读取扩展及输出文件/分支写入口 | 42个合成Git场景验证文件字节不变、配置哨兵不执行及正常查询；纳入98项。最后30秒超时到RuntimeError转换已语法检查，该分支未单测 |

CLI的98项与51项组有重复节点，不能合计为149个唯一用例。工具组最终56通过/32跳过包含52/1的utilities、0/24的PowerShell和4/7的既有process ownership。源码作者已停止扩测；后续只做必要跨模块集成和实际CI。初轮新增回归发现的关闭stdin后重复abort已修复，失败日志保留；夹具准备错误和Windows跳过没有被计作产品通过。D49在既有console-and-pipes保留原节点并追加两个完整模块，用于取得具体Windows修复证据；H03完整Windows缺口继续独立记录。

集中修复后的最小集成验证：16个既有节点展开为17 passed（9.77秒、exit0），覆盖实际架构、profile/权限、项目指令/ACP及上下文快照消费者，与作者分组不重复。新Git服务通过既有AST依赖检查。最终Windows快速作业从真实workflow参数收集90项（原13、编码24、utilities53；2.03秒、exit0），尚非原生执行证据。19个执行/测试文件验证前后与冻结SHA一致。没有新的集成失败，之后由一次普通推送的CI验证，未启动复审。

### 首次原生CI后的定向修复

集中修复提交11086d2c的CI49062516713实际执行Windows快速90项，结果17失败/73通过（32.30秒、exit1）。其中六例确认ScriptBlock边界丢失末尾失败状态，是2E-UTIL-03修复实现的缺陷；另外十一例涉及编码传输断言、未正常执行的using夹具/审批和重复消费后台ID。按D50改用同进程独立Runspace顶层pipeline，完整原文直接执行；using先与原生直接命令对照，再按已有一次性审批运行，退出、真实Job回收、无迟到写入、日志脱敏断言保持。

Ubuntu/macOS terminal各有同一显式Skill节点失败，Linux3.12主集同时出现该节点与上述日志断言。实际复现确认旧Skill夹具没有磁盘来源，完整宿主初始化重扫后为空；补真实Skill后又暴露fake模型签名不符。仅对齐测试的真实发现和原生调用签名，生产CLI及原断言保持。原节点1失败、第一次夹具修正1失败均保留；最终五个目标节点通过（2.45秒、exit0）。

工具组目标验证54通过/30平台跳过（5.48秒、exit0）；其中两个日志mock通过，utilities52通过/1跳过，完整PowerShell29项均按本机平台跳过。新增五项覆盖完整脚本控制流、Host/环境/目录/线程一致性和运行期间对象流式输出，仍使用既有CI完整模块选择。这里记录已完成的实现和本机验证；原生对照及新Windows结果待后续推送，不能将跳过计为通过。所有工作均为本轮报告后的集中修复与CI验证，不增加审查轮次。

### f835425b原生边界的后续处理

f835的真实Windows快速作业95项得到93通过/2失败，失败均在新增边界用例。完整命名块先在原生直接执行的输出预期处失败；PROFILE路径扩展属性传递丢失属于实现缺陷，实际cwd对照又暴露方括号路径退回PSHOME。D51先明确宿主cwd、完整PROFILE及DEVNULL空外部输入语义，集中修复并保留原生退出码、process次数、目录及既有清理断言。

执行环境离线后按D52改由固定远端源码制作和逐字验证候选，再通过原有CI验收；本机未执行新增测试，不以此前54项或93项通过代替新候选结果。修复完成与新CI状态继续见dev-plan1，不追加审查轮次，也不覆盖H03/H04/H05或本机同步缺口H11。

### ac37295b同源实际验收与Windows未验证边界

本轮八项问题的集中修复为`11086d2c`，后续实际CI失败的修复为`f835425b`、`ac37295b`。当前证据绑定`ac37295b4f95815158d517c82fd142bab2039cfc`、tree`1f537a42179cf1b416930f67ae2a0dbcb305fb07`及[CI49066034794](https://github.com/CareyChi/Box-Agent/actions/runs/49066034794)。以下均为该执行源码的实际成功作业结果：

| 作业 | 实际结果 |
| --- | --- |
| Windows console-and-pipes，150929879668 | 04:26:14 UTC success；95通过/1警告（43.05秒），包括完整29项PowerShell原生回归 |
| Ubuntu terminal，150929879682 | 04:35:16 UTC success；2202通过/30跳过/44警告（594.98秒） |
| Linux Python3.12，150929822457 | 04:37:11 UTC success；主集17098通过/521跳过/4警告（711.23秒），独立ACP247通过/1跳过（10.09秒） |
| macOS terminal，150929879662 | 04:39:07 UTC success；2199通过/33跳过/44警告（802.24秒） |
| Linux Python3.10，150929822531 | 04:41:48 UTC success；主集17095通过/524跳过/2警告（981.65秒），独立ACP247通过/1跳过（12.88秒） |

另五个辅助作业success，合计10个成功作业均已取得完整日志；baseline/render/export共3个条件作业skipped，不计通过。没有已取得的可定位失败。所有本轮完整日志仅保存在工具会话store，环境offline尚未落盘；ac候选的本机pytest、编译、原生执行及目录同步未执行，H11保留。

05:02:29.419 UTC复核run49066034794及Windows terminal完整作业150929879629均为completed/cancelled，作业于05:00:01 UTC结束。三次终态日志请求05:00:26.0545179、05:01:27.6353737、05:02:29.2979703 UTC均返回404 BlobNotFound，最终artifact=[]。没有取得FAILED/ERROR节点、最终suite计数、退出码或可确认取消原因，不能将配置时间点解释为取消原因；focused95不能替代完整Windows验证。

整次run为10 success、1 cancelled、3个条件作业skipped，现已封存，不再查询或重跑。按既有D47/H03保留Windows未验证边界，继续下一批独立审查；3a在本检查点仍待开启，后续真实CI取得具体失败仍须修复。该追加只记录同轮修复后的实际验收，不改变原审查发现、级别、计数、行号锚点或一般§1.8标准，不宣称总体CI或Windows完整作业通过。
