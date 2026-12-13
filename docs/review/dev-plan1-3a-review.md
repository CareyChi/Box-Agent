# 阶段二 3a（L06）完整审查报告

## 审查绑定

审查日期：2026-12-13。结论为**要求修改**：本轮确认本批新增或整合暴露的 P1 两项，另有既有 P1 一项、P2 两项；五项均纳入本批集中修复，历史归属分别保留。没有确认 P0 或独立 P3 项。

- 当前冻结 HEAD：`b8d7b22ce7866a7d18234fdb9dfa280c403a264a`；tree：`705926329846da689e50c3d99601c93a7e70ebc0`。
- 历史批次：`bf82a82aa0342763f0b53f763cf0ff9bd63bb90e`（L06 全部 21 路径，889 增／138 删），父提交：`604b4777f735f5ed6fa5ef7d36c9929dc1c39b08`。
- 三个未参与本批实现的只读分工分别覆盖 13、2、6 个 primary；全部在明确收到正式开审及最新冻结提交后开始源码审查。没有遗漏或重复分配 primary，没有在问题未收齐前修复。
- 规范采用冻结提交的 dev-core §1.8/L06、interfaces §11–13、data-model §3.1–3.2、ui 设置／权限条款、D28/D30/D33/D47/D52 及 milestones。先读当前 dev-plan1；其他规范 blob 与开审前规划相同。
- 下文未另行标注的行号均为上述冻结提交。历史位置明确以父提交标记。发现根据固定源码、完整历史 diff 与确定性交错形成；没有把静态证明写成已执行复现。
- 本报告结束本批唯一一轮完整只读审查。后续先集中修复并验证、提交推送，不追加第二轮复审。U/W、5b、版本、标签、发版及上游操作不在本报告的工作范围。

## 必须修复

### 3A-R01 — P1：首次用户设置迁移使旧用户命令 Hook 在后续会话重复执行

**位置：** [`box_agent/settings_store.py:143–150`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/settings_store.py#L143)；消费者 [`box_agent/command_hooks.py:79–112`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/command_hooks.py#L79)、[`238–247`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/command_hooks.py#L238)；共享会话装配 [`box_agent/agent_session.py:315–317`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/agent_session.py#L315)、[`box_agent/session_assembly.py:549–551、604`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/session_assembly.py#L549)。

**可构造触发：**

1. 旧用户文件 `<home>/config/cli-settings.json` 中有一个合法的 `hooks.SessionStart` 命令，新用户 `settings.json` 尚不存在。例如命令向测试标记文件追加一行，然后正常退出；项目与 local 层为空。
2. 新建会话时，共享读取只从 legacy_user 得到该 Hook，`CommandHookRuntime` 将其视为用户来源并执行一次。
3. 用户通过离线 `settings set theme dark` 或其他无关终端设置，进行第一次 user 范围保存。update_settings 的初始对象是旧文件的完整原始对象，因而把该 Hook 一并写进新用户文件；旧文件按契约保持原样。
4. 下一次独立新会话重新读取四层。`_entries` 对 legacy_user 和 user 分别生成条目；106 行的 entry_id 包含 scope 和 source，110 行又直接批准这两个用户来源，所以得到两个不同 ID 的活动条目。
5. `AgentSession.open → prepare_project_services → command_hooks.require("SessionStart") → dispatch` 对两个条目各调用一次 `_execute`；205–206 行实际启动各自的命令进程。原来一次启动的一行标记变成两行。相同命令并非只停留在重复 JSON 中，而是进入真实执行链。

同 ID 内部重开继承已持有的 Hook 快照，因此本条明确使用“后续独立新会话”或显式 reload 的触发条件，不声称任何现存会话都会立即重读磁盘。

**根因与影响：** L06 首次迁移必须保留未知原始字段，而后续命令 Hook 服务把两个用户来源都作为可追加的执行来源。迁移没有提供来源去重或兼容回退语义，使一次与 Hook 无关的设置保存自动制造了第二个已批准命令来源。允许用户有意配置多个 Hook，不代表迁移可以无提示地增加一次执行；有副作用的命令会重复发生。按 §1.8 属功能及共享契约错误，列 P1。

**历史归属：** `bf82a82` 新增完整原始对象迁移；后续 `3b726f5852b9a90d79927031044d4472cc1b4dbb` 新增 command_hooks 按来源追加的消费。当前 settings_store 与 bf 的 blob 相同。本项是“3a 迁移与后续 3b 消费者整合暴露”，不伪称命令 Hook 在 bf 时已经存在，也不改写两批历史路径归属。

**修复建议与需统一的语义边界：**

- 方案一：原始文件层继续返回全部四层，在 Hook 的有效用户命名空间中把 legacy_user 作为新用户 Hook 的 fallback；新用户有该命名空间时只消费新用户版本。需同步明确这两个用户层的命名空间优先级，项目／local 的正常来源顺序保持。
- 方案二：保留 legacy_user 与 user 的追加语义，但记录或保留足够的迁移来源信息，识别自动迁移产生的那份副本，使它不会被当作用户新配置的一次执行。必须区分自动复制和用户后来明确增加的独立条目。
- 由主会话在集中修复前选择上述产品语义并同步契约。不能删除旧文件，不能丢弃未知字段，也不能简单按命令文本去重；同一命令可能被用户有意配置多次，matcher、事件、顺序和 timeout 也属于条目语义。

**最小验证建议（本次未执行）：** 使用真实共享会话装配与只向临时标记文件追加的本地 Hook，先验证旧文件独存时一次 SessionStart 只执行一次，再真实保存无关终端设置并开启独立会话，仍只能执行一次；同时断言旧文件字节未变、未知原始字段保留、后续 scope 更新未丢字段。根据所选语义增加明确的旧／新用户命名空间覆盖或迁移来源用例，并保留用户有意配置多 Hook 的次数及顺序测试。该场景需要验证实际命令调用次数，不能只比较 JSON 内容。

### 3A-R02 — P1：CAS 回滚冲突替换取消异常，宿主将取消当普通错误继续执行

**位置**

- 主要位置：[`box_agent/cli_settings.py:193–208`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/cli_settings.py#L193-L208)，尤其 205–207。
- 冲突产生：[`box_agent/settings_store.py:124–128`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/settings_store.py#L124-L128)；`SettingsConflictError` 在 26 行继承 `RuntimeError`。
- 取消等待：[`box_agent/session_log.py:54–87`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/session_log.py#L54-L87)。
- 实际宿主后果：现代终端 [`box_agent/cli.py:3797、3971–3972`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/cli.py#L3971-L3972)；legacy [`box_agent/cli.py:3164、3439–3441`](https://github.com/CareyChi/Box-Agent/blob/b8d7b22ce7866a7d18234fdb9dfa280c403a264a/box_agent/cli.py#L3439-L3441)。

**可构造触发**

1. A 通过 `asaved_settings` 保存任一合法设置；真实 `update_settings` 完成原子写入并释放目标锁，但 worker 的回执还未回到所属协程。
2. 宿主取消 A。按当前 `run_session_io` 设计，A 继续等待 worker 完成，不进入激活体。
3. B 对相同规范路径完成另一次 `update_settings`。B 可以写不同内容，也可以写与 A 完全相同的字节；新文件身份均应阻止 A 回滚。
4. A 收到自己的回执，`run_session_io` 在 85–86 行重新抛出取消。随后 `asaved_settings` 捕获取消并调用 `written.rollback()`。
5. 回滚正确识别 B 已接管并抛出 `SettingsConflictError`，但该异常从 207 行离开，208 行的裸 `raise` 不再执行。A 的对外结果成为 `RuntimeError`，`CancelledError` 仅留在异常链上下文中。
6. 现代和 legacy 终端的普通错误处理分别捕获该 `RuntimeError`／`Exception`、输出错误并继续输入循环。原取消请求没有按取消语义向所属宿主传播。

该交错不要求激活已经执行。确定性回归可在真实 `_persist_settings` 已取得回执、返回赋值前用事件暂停，固定实际存在的“释放锁至回执回传”调度窗口；随后取消 A、让 B 完成、再放行 A。另一条真实入口是权限激活等待 `agent_profiles.py:543` 的 engine 准备时发生 B 写入和 A 取消，异常替换及两终端捕获路径相同。

**根因与契约**

`asaved_settings` 把全部 `BaseException` 交给同一个回滚分支，没有在回滚出错时保留取消作为主异常。文件 CAS 本身做对了：B 没有被覆盖。问题是清理失败改变了取消的归属和对外控制流。

interfaces §11:529 要求磁盘操作 settle 后传播取消，并要求后写接管时保留后写；§11:533 要求冲突明确可见。当前实现满足文件保留，却让取消变为可恢复的普通错误。按 dev-core §1.8，“取消归属错误”为 P1。

**修复建议**

为取消建立明确的异常合成策略：等待磁盘操作和回滚结束，保留较新文件；回滚冲突仍作为可观察诊断或异常原因保留，同时让取消继续作为取消离开异步保存接口。不能仅吞掉冲突，也不能让普通 `RuntimeError` 处理路径消耗取消。非取消的激活失败仍保留现有“报告 CAS 冲突并保留较新内容”的行为。同批集中修复时应同时核对共享 SettingsWrite 的异步清理调用所采用的取消优先级；这属于本项修复的共享调用影响核对，不另立问题或提前展开 3b 整轮审查。

**最小验证建议（本次未执行）**

- 参数化 B 写不同字节／同字节两个场景。
- 在 A 的真实写入完成、回执返回前固定上述窗口；取消 A，再完成 B，再放行 A。
- 断言激活体没有执行；B 的字节和文件身份不变；等待者仍收到取消，任务保持取消状态；冲突信息仍可检查或明确呈现。
- 经现代／legacy 宿主对应错误处理再验证一次，取消不能落入普通错误后继续输入的分支。
- 保留现有“普通激活异常 + B 后写”用例，继续要求 `SettingsConflictError` 和 B 保留。

**历史归属**

由 bf82a82 引入的异步 `asaved_settings` 与 CAS 回滚组合引入。cli_settings.py 和 tests/test_cli_settings.py 的当前对象均与该历史提交一致。parent 的 `saved_settings` 尚无该异步/CAS分支。此项与 3A-E01 的“权限发布已提交后取消导致文件、实际权限、显示状态分裂”不同：本项在激活体尚未进入时也可发生，根因是回滚冲突替换取消。

**证据性质**

固定源码的确定性交错与异常类型推导；本机未执行复现，没有宣称该最小测试已运行。主审已独立交叉核对取消、CAS 和两个宿主普通错误处理路径。


## 建议修复

无独立 P3 项。测试缺口并入相应根因的验证设计，不重复计数。

## 既有问题

以下三项已由父提交原文证明早于 bf82a82，保留“既有”归属。主会话已明确要求三项同样在本批集中修复，不推迟到阶段三；它们与上方新增／整合项分别计数。

### 3A-E01 — P1 — 原生权限提交期间取消后，默认文件被回滚，但实际权限与会话 metadata 已经提交

**位置：** `box_agent/cli_commands.py:501-504`、`730-744`、`751-765`；直接消费 `box_agent/cli_settings.py:202-208`、`box_agent/agent_profiles.py:574-609`、`613-642`、`box_agent/session_log.py:54-96`。

**可构造触发：**

1. 真实持有 SessionLog 的空闲 CLI 会话，当前权限与控制器均为 default，用户设置已有 `permission_mode:default`。
2. 执行 `/permissions default full`（同根因也可由 `/settings set permission_mode full` 触达）。asaved_settings 已把用户文件写为 full，随后进入原生权限服务。
3. 在 `SessionService.record_metadata(log, {"permission_mode":"full"})` 已完成、worker 尚未调用 publish 的窗口取消分派任务，再允许 worker 完成。可沿现有 `tests/test_terminal_directories.py:240-261` 使用的“真实记录后 Event 暂停”办法精确安排这个窗口。
4. 原生 `run_session_io` 先等 worker 完成；worker 继续在所属事件循环发布 full，随后 IO 包装器于 85–86 行向调用者抛出 CancelledError。
5. `apply_setting` 在 await 后的控制器赋值（503 行）没有执行。外层 asaved_settings 视该异常为未成功激活，调用 SettingsWrite.rollback。没有第二写入者时，默认文件恢复 default，但原生 session.permission_mode、config.tools.allow_full_access 以及 SessionLog metadata 都为 full，controller.settings 仍为 default。

这条链不依赖 CAS 冲突，也不要求后写覆盖。若是 CLI 进程取消退出，下一次无显式权限覆盖的同 ID 恢复仍按会话 metadata 读取 full（`cli.py:2313-2343`），用户默认文件已回到 default。若调用者保留对象，控制器显示和实际工具权限也不同。

**根因：** 设置事务把“调用抛取消”等同于“原生活跃状态未提交”。原生会话 IO 明确有“已开始的 writer 完成后才传播取消”的归属语义；该语义没有被设置事务消费，控制器又只在 await 正常返回后发布设置视图。取消发生在设置磁盘写入阶段时回滚是正确的，原生权限已提交后沿用同一分支则造成分裂。

**历史归属：** 在 bf 父提交中已经存在：`cli_commands.py:473-475`、`713-714` 使用 saved_settings 包住同一异步权限调用；旧 `cli_settings.py:185-201` 在异常退出时回滚；旧 `agent_profiles.py:593-612` 和 `session_log.py:54-96` 已有“记录、发布、取消后传播”的行为。L06 改为异步/CAS 保存并新增 local，但没有创造该根因。它不同于已修复的 2E-DIR-01：当前目录的权限、输入根和项目指令已一起发布，本条针对设置文件及控制器视图与原生权限提交的关系。

**级别：** P1 取消与宿主状态归属错误。这里的 full 来自用户刚刚明确发起的命令，不把它额外定为未经授权的 P0 权限绕过。

**建议：** 宿主在保存与激活之间明确区分未提交、已提交两种状态。原生活跃状态已持久提交时，应一致完成控制器视图的发布，并按既有语义传播取消；不能只恢复设置文件并留下另一份已提交真相。仍未激活的保存继续使用现有 CAS 回滚。针对真实 SessionLog 的提交前取消、提交期间取消、已完成提交及并发后写分别验证，不以直接替换 apply_setting 并立刻抛取消的测试代替此窗口。

**当前测试证据：** `tests/test_cli_commands.py:349-365` 的取消替身在任何原生激活前直接抛异常；398–431 行验证的是 settings 文件锁等待取消；451–490 行验证范围拒绝和写入失败。它们不覆盖本条原生提交已发生的窗口。目录测试 223–287 行则明确要求已提交工作在取消后继续发布，不能为了设置适配把原生 IO 既有语义反转。

### 3A-E02 — P2 — model null 的保存事务在真正重开前结束，继承路由激活失败无法回滚

**位置：** `box_agent/cli_commands.py:730-743`；实际重开 `box_agent/cli.py:3797-3800`、`3435-3449`、`4431-4471`；候选路由拒绝 `box_agent/terminal_models.py:325-337`，重开消费 `box_agent/cli.py:2635-2668`。

**可构造触发：**

- 用户层包含 `{"model":"fallback-model","model_profile_revision":"missing-revision"}`，该 revision 不在模型档案中。该 JSON 终端字段类型合法，离线 settings set 也允许先保存。
- 本机层包含 `{"model":"working-model"}`，按配对规则清除下层 revision；因此当前会话可以成功使用 working-model。
- 当前会话执行 `/settings set model null --local`。命令先写本机文件，再删除当前 session 模型/revision 的覆盖，得到 fallback-model / missing-revision，并写入 metadata 与 `model_reset_pending:true`。
- 743 行返回 CommandOutcome，asaved_settings 正常退出，其回滚回执不再存在于宿主重开链。外层关闭原生会话后才真正启动相同 ID。
- 新一轮 prepare_model_selection 在 `terminal_models.py:333-334` 确定拒绝 missing-revision。主循环只有 SessionSwitch 的接续处理，没有设置回执或原 metadata 的恢复逻辑。结果是本机设置仍为 null，metadata 已变成无效继承选择且 reset_pending 保留；原会话已经关闭。下一次普通 resume 会继续选中同一无效 metadata，需要显式修正选择。

同样的事务范围问题也覆盖重开时的 API 探针失败，但本条采用缺失 revision，触发不依赖网络偶发性。会话历史没有被删除，本报告不把它描述为会话数据丢失。

**根因：** 对非 null 模型的准备、保存、绑定位于同一调用区间；null 分支只完成设置解析和 metadata 写入便把“稍后重开”当作成功激活。interfaces §11 的保存后激活失败回滚承诺没有延伸到实际重开边界。

**历史归属：** bf 父提交 `cli_commands.py:684-697` 已是相同控制流，L06 将 saved_settings 替换为 asaved_settings 并增加 local 入口，保留原问题。列为既有 P2，不能记作 bf 独立新增。

**建议：** 在丢弃原会话前至少完整准备、校验最终继承的模型/revision/effort，并将保存回执及相应 metadata 提交归属覆盖到真实重开成功；若实际激活失败，按 CAS 保留后写、恢复本次设置与会话选择，确保同 ID 历史及待发输入仍有明确所有者。单纯在命令内再次 load_settings 不能校验模型档案存在性，也不能覆盖启动探针和重开失败。

**当前测试证据：** `tests/test_cli_experience_process.py:1104-1188` 覆盖各层成功的 null 重开、历史与 effort 继承；1191–1227 行直接预置 pending-reset metadata，验证以后一次明确无效启动不清除该标记。后者没有经实际 `/settings set model null` 保存事务，不证明该命令激活失败时能回滚。当前 process fixture 默认带 `--no-verify-api`（158–159 行），因此一般 null 成功用例也不覆盖真实探针失败。

### 3A-E03 — P2 — 离线 agent 赋值在类型校验前进入 Registry，JSON 容器值产生未处理 TypeError

**位置：** `box_agent/cli.py:4040-4045`、`4212-4224`；`box_agent/cli_commands.py:96-113`；`box_agent/agent_profiles.py:162-177`。

**可构造触发：** 在可读、无额外损坏配置的空工作区执行 `box-agent settings set agent '[]'` 或 `box-agent settings set agent '{}'`，无需凭据。共享解析器按 JSON 产生 list/dict；离线入口立即调用 registry.get(value)，进入 `AGENT_ALIASES.get(name,name)`，Python 确定抛出 unhashable list/dict 的 TypeError。main 对离线命令只捕获 ValueError、KeyError、OSError、RuntimeError，因而异常和 traceback 逸出，错误退出不走既有 exit 2 用户输入错误路径。文件尚未写入。

交互入口 711 行先 validate_settings，明确报 agent 必须为非空字符串；离线入口的类型校验顺序不同。

**历史归属：** bf 父提交 `cli.py:4005-4008` 已先 parse_setting，再 registry.get，最后 save_settings；因此是既有输入边界问题，不是新的 local 解析器独立引入。

**建议：** 离线入口在读取 AgentRegistry 前复用与交互相同的终端字段类型校验，使非法已知值按现有 ValueError/exit 2 路径返回；无需扩大为捕获所有异常。补充真实无凭据子进程的容器值拒绝、无 traceback、文件未修改断言。`tests/test_settings_cli_process.py:41-51` 当前只测范围、full、未知键等拒绝，未包含 agent 的容器类型。

## 验证证据

### 固定源码与历史完整性

所有 primary 均通过冻结提交读取全文；审查覆盖其完整历史 diff、当前同功能实现和必要调用方。对 cli.py 等大型文件，这不等于提前开展无关功能的整体后端审查。bf 提交的 21 条 patch 均已逐条核对新增／删除行数与 API numstat 一致，没有截断或漏项；总计 889 增／138 删。主审完成 13 个 primary，两个独立协审完成 2 和 6 个 primary，发现已合并去重。

当前 settings_store.py、test_settings_store.py、cli_settings.py 与 test_cli_settings.py 均保持 bf 的原始 blob。三个既有问题另外读取 bf 父提交相应原文核实，不能把持续暴露的旧根因计为 L06 独立新增。正常路径的测试覆盖不能替代本报告列出的错误窗口。

| Primary 路径 | 唯一分工 | bf 增/删 | 冻结当前 blob | 本批覆盖 |
| --- | --- | --- | --- | --- |
| `.github/workflows/ci.yml` | 文件服务／契约 | 1/1 | `ca5ce7b6ee24843ad952412834b1430ec8d20b81` | 三平台 terminal 选择与现有 CI 范围 |
| `box_agent/cli.py` | 宿主消费 | 11/10 | `1122892a0fdc87056b5009aa3c061bd335c61fac` | 离线、启动、现代／legacy／无头及同 ID 重开 |
| `box_agent/cli_commands.py` | 宿主消费 | 44/29 | `ef2ed60d2090c924c6162a93b825d243de9dcefe` | 赋值解析、保存／激活、模型、权限、Agent 及取消 |
| `box_agent/cli_settings.py` | 设置适配 | 82/69 | `ce114d6951eda916c7614f2483a665efc0a8e5fb` | 四层终端适配、模型配对、权限上限及异步事务 |
| `box_agent/settings_store.py` | 文件服务／契约 | 151/0 | `ab4bb0e90faaabd75944a6dae9c424548d44ea48` | 原始层、首次迁移、锁、原子替换及文件身份 CAS |
| `docs/data-model.md` | 文件服务／契约 | 27/3 | `04408e443dcbafb5095c82598ab73572e614cb12` | §3.1／3.2 路径、键、优先级与命名空间 |
| `docs/decisions.md` | 文件服务／契约 | 1/0 | `56f32e5945898d179e2463843222057af28fbaf9` | D28／D30／D33／D47／D52 |
| `docs/dev-core.md` | 文件服务／契约 | 1/0 | `4fe06ac1451586911d67fb96422dcd1284f6a2d7` | §1.8 审查标准及 L06 验收 |
| `docs/dev-plan1.md` | 文件服务／契约 | 7/4 | `b57e43cc18dbb72117316897a9adcfe00eb9008d` | 最新进度、历史归属及门禁边界 |
| `docs/interfaces.md` | 文件服务／契约 | 25/0 | `f5e01b9dda95351e6b8bdba385189ed4ca55fdeb` | §11 分层服务及 §12／13 共享消费 |
| `docs/milestones.md` | 文件服务／契约 | 1/1 | `e30e3cd700dc78bff722c3195bc9ed82f067ff72` | 3a 范围、完成状态与批次顺序 |
| `docs/ui.md` | 文件服务／契约 | 2/2 | `619acc17149a6baec1ec317e17ea9a7633f9bdf4` | 设置、权限、null 模型与范围语法 |
| `general_review/ci/changed_scopes.py` | 文件服务／契约 | 1/1 | `3dd5e25accbba3862bdaa0fcc8ba5835587e28fb` | settings 测试路径触发 |
| `tests/test_architecture_boundaries.py` | 文件服务／契约 | 9/0 | `640c5e99de2703358e9c346ad72843e650208d79` | 共享设置层无 CLI／ACP 反向依赖 |
| `tests/test_cli_commands.py` | 宿主消费 | 119/6 | `5c403e886b1181f6f427bfea506149814e1ff624` | 保存失败、取消、CAS、scope、模型与权限 |
| `tests/test_cli_experience_process.py` | 宿主消费 | 9/8 | `45e39e55c3e292f22992e741fec84c40f0066ea9` | 真实入口、无头、PTY、null／revision 重开 |
| `tests/test_cli_settings.py` | 设置适配 | 113/3 | `aeac6d441ff83122191debc4fd285f06fab79b3c` | 完整适配测试与历史新增分支 |
| `tests/test_preflight.py` | 文件服务／契约 | 19/0 | `e435e8e5e5bc3dcbf4747b1f85a9848bdc4625cb` | 三平台选择、触发与不缩减既有断言 |
| `tests/test_settings_cli_process.py` | 宿主消费 | 75/0 | `1f760437527616694818c7b29e3b337b88551171` | 无凭据入口、迁移、本机范围与权限拒绝 |
| `tests/test_settings_store.py` | 文件服务／契约 | 190/0 | `eecc764c4d22af679bb33e2c5bca7e90e0b8e344` | 原始层、并发、CAS、替换失败、symlink 与锁 |
| `tests/test_terminal_directories.py` | 宿主消费 | 1/1 | `92e6779ad6008dbbbc921cacff993899ea8dc328` | 设置路径变化及已修复目录取消／输入归属 |

### 实际消费与交叉读取

| 交叉读取范围 | 核对内容 |
| --- | --- |
| `session_log.py`、`windows_session_lock.py`、`user_paths.py` | 规范路径、POSIX flock／Windows LockFileEx、10 秒锁等待、执行器 settle 与取消所有权；不把保存回执的取消语义和已提交会话写入混为一谈。 |
| `agent_profiles.py`、`terminal_models.py`、`session_control.py`、`cli_input.py` | Agent 定义来源与 extends、项目定义 full 限制、模型候选／revision／effort、实际权限提交、共享配置忙碌门、同 ID 输入与快照交接。 |
| `permission_rules.py`、`command_hooks.py`、`project_approvals.py` | 共享 raw 层读取、独立命名空间、来源批准、会话快照、显式 reload、原子保存和 CAS 清理，以及 R01 的实际命令次数。 |
| `project_instructions.py`、`mcp_configuration.py` | 共享锁／原子写／SettingsWrite 的真实使用；没有提前展开后续批次无关功能的整轮审查。 |
| `agent_session.py`、`session_assembly.py`、`agent.py`、`sdk.py`、`agent_service.py`、`acp/__init__.py` | CLI 和 ACP 经 AgentSession.open 进入 prepare_project_services；SDK 接收同一共享 Session，懒装配和真实 SessionStart 也消费这些层。终端 CLISettings 未传给 ACP，未扩大 ACP 权限枚举；同 ID 内部重开复用权限／Hook 快照。 |
| `tools/control_paths.py`、`tests/test_control_paths.py` | 新用户 settings、旧 cli-settings 与 host-control 的宿主保护路径、规范路径和符号链接别名；full 显式授权和宿主服务写入仍有区分。 |
| `tests/test_command_hooks.py`、`tests/test_project_services.py`、`tests/test_permission_rules_runtime.py`、`docs/architecture.md` | 正常 Hook／权限消费、真实 Session 生命周期及分层约束；已把迁移与这些消费者组合追到执行。 |
| `docs/review/dev-plan1-2e-review.md` 的相关处理记录 | 已修复的 legacy 状态缺失、同 ID 附件转交、目录快照和目录取消发布不重复计数。E01 是设置事务与已提交权限的另一条边界。 |

核对后的正常分支包括：全部文件层与 session／显式 CLI 优先级；未知 raw 字段保留与显式未知终端键拒绝；null、空模型及 revision 配对；严格布尔／数值校验；锁内重新读取合并；普通失败及同字节后写 CAS；project/local 直接 full 与经 Agent 默认 full 的拒绝；安全权限覆盖；两个终端、离线无凭据和无头启动的公共接线。没有为这些已覆盖分支另造无触发的等级问题。普通路径成立仍不能覆盖 R01、R02 和 E01–E03 的组合场景。

### 已有实际 CI 与门禁边界

最新审查 HEAD b8 是 2e 纯文档检查点，其 parent 为 `ac37295b4f95815158d517c82fd142bab2039cfc`。发布验收已核对仅 plan／执行历史／2e 报告三份文档改变，docs 外 18 个根条目及子树的 mode／SHA 与 ac 相同。2026-12-13 05:10:01.759 UTC，专用提交工作流查询返回 b8 的 `workflow_runs=[]`；不能写成 b8 运行过新 CI。

使用已封存的精确执行源码 ac37295b、tree `1f537a42179cf1b416930f67ae2a0dbcb305fb07` 的 [run 49066034794](https://github.com/CareyChi/Box-Agent/actions/runs/49066034794) 对应证据：

| 作业 | 已确认实际结果 |
| --- | --- |
| Linux Python 3.12 主集与 ACP | success；主集 17098 通过／521 跳过，独立 ACP 247 通过／1 跳过。 |
| Linux Python 3.10 主集与 ACP | success；主集 17095 通过／524 跳过，独立 ACP 247 通过／1 跳过。 |
| Ubuntu terminal | success；2202 通过／30 跳过。 |
| macOS terminal | success；2199 通过／33 跳过。 |
| Windows console-and-pipes focused | success；95 通过，包含既有原生平台回归；不能替代完整 Windows terminal。 |
| Windows terminal | completed/cancelled，05:00:01 UTC 结束；三次终态日志均 404 BlobNotFound、artifact 为空，最终用例计数、退出码及具体取消原因未知。 |
| 其他 | changes、三平台 ripgrep 与 teamwork 成功；baseline／render／export 按条件跳过，不计通过。 |

总状态为 **10 success、1 cancelled、3 条件 skip**。按现行 D47/H03，以同执行树的对应成功证据继续本轮审查，完整 Windows 保留未通过；不称整体 CI 通过，不把未知取消解释为已知环境根因。本审查没有查询或重跑封存 run，没有缩减工作流、范围或断言。原始 CI 日志未进入本报告，只使用已确认的脱敏摘要。

### 本次执行限制与后续最小验证

- H11：本机环境 offline；本轮没有本地 exec、文件系统、编译、pytest、真实产品进程或 PTY 执行，没有核对或覆盖不可访问的本地 WIP。
- H04：真实 Office／D08 冒烟未执行，不由模拟服务、源码审查或 CI 替代。
- H02：远端缺少本机专用 AGENTS.md／AGENTS.local.md／directives 的既有事实保持，未臆造缺失规则。
- R01、R02、E01–E03 的最小验证均为集中修复阶段的设计，**本审查未运行**。R01 必须测真实 Hook 次数；R02 必须测取消加后写冲突并保留后写；E01 必须用真实 SessionLog 固定已提交窗口；E02 必须由实际 null 命令走到失败重开；E03 必须走真实无凭据离线子进程。
- 既有文件服务及 CLI 回归继续保留。修复后的真实推送按原有 CI 范围验收；若取得可定位失败先按证据处理，H03 不能豁免明确失败。

## 结论

**要求修改。** 唯一一轮完整只读审查已结束，21 个 primary 的历史和当前消费链已覆盖，三组报告已收齐去重。必须修复新增／整合暴露的 **3A-R01、3A-R02（P1×2）**；本次已明确把 **3A-E01（既有 P1）、3A-E02、3A-E03（既有 P2×2）** 一并纳入本批集中修复，不能因其既有归属推迟到阶段三。合计五项，P1 三项、P2 两项；建议修复 P3 为零。

本报告没有实施源码、测试或契约修复，也没有创建提交、更新 ref、发起复审或对外发消息。下一步由主会话按本报告统一裁定迁移命名空间语义，再派集中修复与验证；修复后不新增审查轮次。CI 的平台证据、H03 完整 Windows 缺口、H04 真实冒烟缺口及 H11 本机验证／同步缺口继续独立保留。

## 集中修复候选处理记录

本节为原审查结束后的实施处理记录，不是新增审查。前文五项发现、P1三项/P2两项评级、固定b8源码锚点及“要求修改”结论全文保留。D53/D54与L06验收先于对应实现候选更新；以下五项状态均为候选完成，尚待整批提交与真实CI验收，不表示运行通过。

| 原问题 | 候选处理与现行实现归属 | 最小回归计划 |
| --- | --- | --- |
| 3A-R01 | D53在`command_hooks.py`选择用户Hook命名空间：新用户未声明hooks才使用legacy后备，显式空或非法活动值不回退；保留四raw层、未知键、项目/本机顺序及显式重复，不删旧文件、不增迁移标记。 | `tests/test_command_hooks.py`覆盖后备、空对象、非法活动值及显式顺序；`tests/test_project_services.py`走真实SessionStart，首次无关设置迁移前后核对实际Hook执行次数。 |
| 3A-R02 | `cli_settings.asaved_settings`的取消清理保留原取消及CAS冲突原因；同根因覆盖`PermissionRulesRuntime.save_rule`与`ProjectApprovalStore.set_approved`。审批与设置清理都收束，叶调用已有清理原因与外层新增冲突均保留，两个文件的后写均不能被回滚；普通非取消错误语义不变。未新增helper上移、CLI反向依赖或公开API。 | `test_cancelled_save_keeps_later_writer_and_cancellation`、`test_async_activation_error_keeps_conflict_as_primary`覆盖取消及普通错误；真实双宿主取消回归补消费路径；`test_cancelled_rule_save_keeps_newer_settings_and_approval_writes`分别构造审批、设置及两者同字节后写窗口，核对取消、两层诊断与后写保全。 |
| 3A-E01 | 内存`SettingsActivation`区分写入与实际激活提交；原生`agent_profiles`在本次metadata及session/config/tools发布完成后，于所属会话循环通知提交，再同步控制器视图。提交前取消回滚本次写入，提交后取消先完成发布并归还原取消，不猜测当前mode的归属。 | `test_cancelled_committed_permission_keeps_file_metadata_and_controller`、`test_cancelled_permission_before_native_commit_restores_saved_default`、`test_saved_permission_commit_publishes_consistent_native_state`与真实双宿主取消路径覆盖提交前后、原生metadata及控制器一致性。 |
| 3A-E02 | `SettingsReopen`把model null的完整继承预准备、设置回执、四既有metadata键的seq/事件归属、草稿附件及真实同ID重开统一收尾；借用YAML基线不关闭，只清理候选拥有资源。真实启动和输入宿主接管前不提前提交，失败按所属版本补偿，普通失败最多同ID恢复一次，取消保持取消；回执不持久化。 | `test_model_reset_rollback_preserves_later_file_and_metadata_owners`核对后写；`test_real_model_reset_rejects_inherited_revision_before_any_write`从真实命令核对预准备零写入；`test_real_model_reset_reopen_failure_restores_same_id_and_pending_input`核对重开失败、同ID及输入保全。 |
| 3A-E03 | 离线agent赋值先执行既有终端字段验证，再查询Registry；合法用户输入错误沿既有exit2出口，不用泛化异常捕获掩盖类型错误。 | `tests/test_settings_cli_process.py::test_offline_agent_container_is_a_usage_error_without_writing`经真实无凭据子进程覆盖`[]`与`{}`，要求exit2、无traceback和零设置写入。 |

R02共享叶属于原发现所要求的SettingsWrite异步清理调用点处理，不新增发现编号或审查轮次。清理实现保持原层次与就地调用，未为该修复改动`session_log`或引入CLI反向依赖。前文b8定位仍用于复核原始发现；现行接口与数据契约按已冻结候选的声明位置更新，两类锚点不混写。

### 候选来源与核验边界

- R01冻结对象：`box_agent/command_hooks.py`为`7b3688eea6475ed1c1c1efcbf75be0b5febd8949`，`tests/test_command_hooks.py`为`821d63a9a221a968249a728dd41783395c0586c0`，`tests/test_project_services.py`为`a912a96519d32306c6d736271688220adc393230`。作者记录3文件150增/9删，其中生产实现5增/1删；已做候选全文回读与逆向原文核验。
- R02/E01/E02/E03最终11文件交接对象为`a82683111a5ebdbf5bf1d0c5485037c382aeb87b`，基线固定b8d7b22，6源码/5测试，共1052增/81删；保留此前8文件交接`545dc626eb3ef9359e707a388b17bddd4879b711`。新增共享候选为`permission_rules.py`的`4a0ad85b08370e84441072b01a751246f7a71e3c`、`project_approvals.py`的`29303e7604e1ffd12f408ec912a546e1451fc1f1`及`test_permission_rules_runtime.py`的`bd1c1f178ff44365748e717cc602b1be16ecd199`；原8份对象保持。
- Host交接所列11个新增测试函数与29个参数实例仅由源码推导，不是pytest collect或运行结果。`test_real_setting_cancellation_preserves_owner_in_both_hosts`同时覆盖R02/E01消费路径；共享测试不构成额外发现。
- 本机仍offline。上述核验仅证明精确文本变换可逆恢复固定原文及GitHub候选全文回读一致；本轮未执行编译、pytest、真实产品或原生平台进程，也未同步不可访问的本地WIP。原ac源码的CI结果不能替代本轮候选验证，H11保持。

### 本批CI接线与待验收

CI三份候选已完成：工作流`9932f0de1ee41034b4ed85d4d03a587eed8544e4`追加15个精确函数节点（Hook4、Host11）；`changed_scopes`候选`8e9ff89f4f55fcfbe2e740799cda45d34e139eb1`只补7条尚未覆盖的精确路径；`test_preflight`候选`d4f2e12b42ddefa3d617b149d7faaffcee66d21b`增加17个源码定义的正/负守卫场景。三文件分别15增/0删、7增/0删、29增/0删；作者已核对可逆恢复b8原文与候选全文回读。

既有Windows console-and-pipes的原9个选择参数、95项实测基线、15分钟时限及完整terminal矩阵保持；不新增job/依赖，不放宽断言或附加大型整套。源码7条及测试7条对应路径后续分别作为唯一变更时，也必须命中现有`windows_acp`选择，已有覆盖不重复，精确路径及守卫约束见dev-core的L06持续CI触发条款。工作流文件改变对本次推送的触发不能代替长期路径接线。

| 模块 | 新追加函数选择节点 |
| --- | --- |
| `tests/test_command_hooks.py` | `test_user_hook_fallback_and_empty_override_keep_session_snapshot`、`test_invalid_active_user_hook_namespace_is_rejected`、`test_user_project_and_local_hooks_keep_explicit_order_and_duplicates` |
| `tests/test_project_services.py` | `test_first_user_save_keeps_one_legacy_session_start` |
| `tests/test_cli_settings.py` | `test_cancelled_save_keeps_later_writer_and_cancellation`、`test_async_activation_error_keeps_conflict_as_primary` |
| `tests/test_cli_commands.py` | `test_cancelled_committed_permission_keeps_file_metadata_and_controller`、`test_cancelled_permission_before_native_commit_restores_saved_default`、`test_saved_permission_commit_publishes_consistent_native_state`、`test_model_reset_rollback_preserves_later_file_and_metadata_owners` |
| `tests/test_settings_cli_process.py` | `test_offline_agent_container_is_a_usage_error_without_writing` |
| `tests/test_cli_experience_process.py` | `test_real_setting_cancellation_preserves_owner_in_both_hosts`、`test_real_model_reset_rejects_inherited_revision_before_any_write`、`test_real_model_reset_reopen_failure_restores_same_id_and_pending_input` |
| `tests/test_permission_rules_runtime.py` | `test_cancelled_rule_save_keeps_newer_settings_and_approval_writes` |

Host11、Hook3及CI3共17个源码/测试/CI候选路径无重叠，六份规范/进度/报告文档冻结后整批统一提交。上述15个选择节点、29个Host参数实例及17个守卫场景均是源码或文本清单，未执行本机collect、测试或原生进程，不能记为通过；最终实例数及各平台结果按实际CI输出记录。文本核验、原生focused与完整Windows验证各自记录；H03完整Windows、H04真实D08及H11本机缺口继续保留。修复后只用测试与CI验收，不开展第二轮审查。

### 实际修复提交与CI观察

上述五项修复、R02两个共享叶处理及CI接线已在单一普通提交[5b1a0ab445eebcd9883849fab37c001e084b95dc](https://github.com/CareyChi/Box-Agent/commit/5b1a0ab445eebcd9883849fab37c001e084b95dc)推送main；parent为`b8d7b22ce7866a7d18234fdb9dfa280c403a264a`，tree为`bfbb21b2638e0a8b72418ffcf154dfb13a18c39d`。GitHub实际统计23路径、1602增/111删（22修改、1新增、0删除），远端23个blob及mode与冻结清单一致，其余路径与子树保持；CAS使用预期parent及force:false成功。

当前状态为修复已提交、精确新源CI观察中，尚未确认验证通过。本机环境仍offline，未执行本轮编译、pytest、原生进程或本地同步；Windows与其他平台的运行标识和结果按新源实际证据追加，既有ac源的95项focused或主集成功不能移用于本提交。取得具体失败由原实现作者修复，修复后不复审，当前不推进3b正式审查。前文固定b8的原发现、评级、定位及原审查结论保持。

### 5b1a0ab新源CI阶段性记录

精确修复源`5b1a0ab445eebcd9883849fab37c001e084b95dc`的[CI49073869201](https://github.com/CareyChi/Box-Agent/actions/runs/49073869201)已由observer交接阶段性结果：Windows console-and-pipes作业150953414661于05:56:01 UTC完成success，实际131通过/1警告（98.93秒）；Windows render作业150953414675完成success，实际57通过（29.59秒）。累计已取得9份成功作业日志；Linux与完整terminal矩阵尚未取得最终验收结果，不能把两个Windows专项作业外推为完整矩阵或整次run通过。

这两项属于本次5b源码的实际运行证据，区别于候选文本核验和旧ac源码结果；其余结果继续由observer收取，精确终态收据到齐后再形成最终验收草稿。本机仍offline，本轮未执行本机编译、pytest、原生进程或同步；不复审，当前不推进3b正式审查。原始日志的曾取得事实与当前可恢复性分开记录，不据旧会话store宣称历史raw日志仍可恢复；公开记录只保留脱敏摘要。

### 5b1a0ab实际CI失败与同轮测试修复

旧5b/run49073869201最终脱敏元数据已保存并全文回读为`49df3320803ae9c38c9dcd011c1df6fe6ffb2acd`（15397字节），于06:31:18.469 UTC封存。run为completed/cancelled，9 success、4 failure、2 skipped、1 cancelled；原`5a2aa165f3ddeafcf6bfd9f5247d5f74bfe410e1`保留为在途历史快照。13份成功/失败日志曾取得，以下四个失败作业的原计数和8个不同FAILED节点保持；该元数据不保证raw日志长期恢复，原始日志不公开，旧run不再查询。

| 作业 | 原5b源码实际结果 |
| --- | --- |
| Linux3.12，150953341210 | failure；3失败/17138通过/521跳过/3警告，732.64秒，exit1；未取得独立ACP汇总 |
| Linux3.10，150953341468 | failure；8失败/17130通过/524跳过/2警告，813.91秒，exit1；未取得独立ACP汇总 |
| Ubuntu terminal，150953414688 | failure；3失败/2235通过/30跳过/44警告，759.71秒，exit1 |
| macOS terminal，150953414742 | failure；3失败/2232通过/33跳过/44警告，836.59秒，exit1 |
| Windows完整terminal，150953414652 | completed/cancelled，06:28:15 UTC结束；三次终态日志404，artifact=[]，无已取得的节点、最终计数、退出码或Annotations；取消原因未知 |

此前131项Windows focused与57项Windows render成功保留为对应作业事实，不能抵消四个失败作业或外推完整Windows。Windows三次404的server UTC为06:28:51.5521563、06:29:44.5015523、06:31:02.8820175；没有由此确认取消原因。四份失败日志合计17个失败实例、去重8个FAILED节点；它们是原五项审查修复后的真实CI反馈，不是新增8项审查发现，不增加编号、级别或审查轮次：

- `tests/test_cli_permission_dialogs.py::test_interactive_turn_end_wires_plan_approval_chooser_and_applies_choice`
- `tests/test_cli_runtime_permission_switch.py::test_permission_dialog_accept_all_edits_switches_mode_and_updates_footer`
- `tests/test_cli_runtime_permission_switch.py::test_permission_dialog_mode_switch_failure_keeps_mode_and_shows_error`
- `tests/test_cli_settings.py::test_cancelled_save_keeps_later_writer_and_cancellation[different-bytes]`
- `tests/test_cli_settings.py::test_cancelled_save_keeps_later_writer_and_cancellation[same-bytes]`
- `tests/test_permission_rules_runtime.py::test_cancelled_rule_save_keeps_newer_settings_and_approval_writes[leaf]`
- `tests/test_permission_rules_runtime.py::test_cancelled_rule_save_keeps_newer_settings_and_approval_writes[settings]`
- `tests/test_permission_rules_runtime.py::test_cancelled_rule_save_keeps_newer_settings_and_approval_writes[both]`

其中三条共同失败来自旧权限切换test double拒绝`_on_committed`关键字，发生在`test_cli_permission_dialogs.py`和`test_cli_runtime_permission_switch.py`；原生产品提交回调不改，测试替身候选适配该既定内部契约，原业务断言与pytest标记保持。

另外五个参数节点仅在真实Python3.10.22作业失败，观察到最外层CancelledError直接cause为None；相应3.12作业实际为Python3.12.16。官方解释器实现表明3.10 Task可构造取消外层并通过context链接服务原取消，3.12相应实现可直接交付原对象。D54与interfaces§11先行澄清服务原取消和解释器交付边界：服务仍重新抛出原对象并保留明确直接cause；调用方沿cause/context必须完整可达原取消与全部清理冲突，不强求最外层identity或直接cause跨版本相同。取消类型、task.cancelled、冲突完整性、后写保护及普通错误语义不降。

先行规范对象为interfaces`6fd30c4fa51604e98e57ba05442ec6319adf8a40`、decisions`dd5c52efa65125445cc91c02e436e98ca097ed00`，均已全文回读；D54引用实际3.10.22与3.12.16官方实现。data-model没有最外层身份假设，保持不动。对应三测试候选捕获服务边界原取消，对其直接cause严格断言，再验证首次Task交付的完整原因/上下文图可达；原后写、版本、快照、receipt、input及次数断言保持。

最终五测试文件交接为`a2b47a435fa97785912c22c78786ecfe2705dcf7`（12358 ASCII字节），固定base5b；原两回调交接`5c455c87f67dc6cc7a8276e1a6bbca7e3c49cdf5`保留。全部候选已完成唯一替换逆向恢复与全文回读；生产源码和CI均未改，没有skip或版本分支。7个既有节点与16个源码定义参数实例只作文本清单，未运行collect或测试：

| 修复文件 | 最终候选blob |
| --- | --- |
| `tests/test_cli_permission_dialogs.py` | `302f61023efc99f1ca859ad1b6ba0b48f5a34bec` |
| `tests/test_cli_runtime_permission_switch.py` | `6d60277bd8bf4b150a39bcd12c7b67359ff61c16` |
| `tests/test_cli_settings.py` | `5a26f680094d825bf97c549d950b5149496c4ad7` |
| `tests/test_permission_rules_runtime.py` | `3848f4665ebd0a964b4e412cafa7eba7f36995d3` |
| `tests/test_cli_experience_process.py` | `315805872af7d5d0233f0af0fcd070ffe6b88a12` |

提交前的五测试候选及四文档冻结记录保留，实际推送与当前CI见下一节；当时未执行本机编译、pytest、真实进程或同步。原五项审查发现、b8锚点及评级保持，同轮验证修复不增加审查轮次。

### 同轮CI测试修复已提交05864da

针对上一节8个不同CI失败节点，五测试文件及四文档已在单一普通提交[05864da00d69a5a8dd30e0908d099ac55aeb4efe](https://github.com/CareyChi/Box-Agent/commit/05864da00d69a5a8dd30e0908d099ac55aeb4efe)推送main；parent为`5b1a0ab445eebcd9883849fab37c001e084b95dc`，tree为`a91698480b47629e60398e3dbafdde21ccb1fd39`。GitHub实际190增/39删，9修改/0新增/0删除；远端9个blob及100644 mode与冻结清单逐项一致，其他条目保持。box_agent、.github、general_review及pyproject.toml对象与5b相同，产品源码、CI工作流和版本没有改变；CAS以预期parent、force:false成功。

当前验收源为`05864da00d69a5a8dd30e0908d099ac55aeb4efe`，tree`a91698480b47629e60398e3dbafdde21ccb1fd39`；[CI49076366062](https://github.com/CareyChi/Box-Agent/actions/runs/49076366062)已核实精确源。最终脱敏收据`67b7460e75dcefafca2d50ed2524bd1b11df1e36`（10097字符）于07:06:20.734 UTC封存并全文回读：run为completed/cancelled，7 success、4 conditional skipped、1 cancelled，artifact=[]。

| 当前05864da作业/测试段 | 已取得的实际结果 | 作业完成时间（UTC） |
| --- | --- | --- |
| Windows focused，150962610446 | success；131通过/1警告，112.35秒 | 06:30:50 |
| Linux Python3.10主集，150962550375 | success；17138通过/524跳过/2警告，981.06秒 | 06:45:21 |
| 同一Python3.10作业的独立ACP段 | 247通过/1跳过，12.78秒 | 同上 |
| Linux Python3.12主集，150962550403 | success；17141通过/521跳过/4警告，924.62秒 | 06:44:25 |
| 同一Python3.12作业的独立ACP段 | 247通过/1跳过，13.46秒 | 同上 |
| Ubuntu terminal，150962610424 | success；2238通过/30跳过/44警告，597.06秒 | 06:38:47 |
| macOS terminal，150962610418 | success；2235通过/33跳过/44警告，802.85秒 | 06:42:29 |
| changes，150962550142 | success | 06:28:29 |
| teamwork/local-ci，150962610476 | success | 06:29:17 |
| Windows完整terminal，150962610426 | completed/cancelled；06:28:32 UTC开始；三次终态日志404 BlobNotFound，节点、最终计数、退出码、Annotations及取消原因未取得 | 07:03:32 |
| render、ripgrep、export、windows-baseline | 条件skipped，共4作业，不计通过 | 已跳过 |

两Linux主集与各自独立ACP分别记录，ACP段不另计作业；七个成功作业的完整日志均已取得并核实精确source05864da。旧5b的三个回调fixture错误及Python3.10五个取消cause链失败已在本次同范围实际运行中消除；不将旧源成功结果算作新源证据。Python3.12的四个warning为两项RequestsDependencyWarning依赖支持范围提示、两项tar解包弃用提示；日志未见ResourceWarning、unclosed、never awaited或未处理Task等已检查标记，不因此追加测试。

Windows完整作业已取消，完整验证与整次CI未通过；该作业的FAILED/ERROR节点、最终计数、退出码、Annotations和具体取消原因均未取得，不能按时间或推送时序推断。三次终态日志均404、artifact为空，取证明细见[执行历史](dev-plan1-execution-record.md#05864da终态封存与3a验收处置d47h03)；run现已封存，不再查询或重跑。root按既有D47/H03完成3a本轮修复验收处置：五项正式问题已修，8个CI失败节点已在新源相同范围实际通过，Windows完整门禁继续单列未验证；不改变一般标准、CI范围或断言，不追加盲目诊断。后续取得具体失败仍须修复，不复审。原始日志只曾作为临时会话数据取得，脱敏元数据不承诺raw日志长期恢复；H04真实Office冒烟与H11本机验证/同步缺口保持。

原五项审查发现、P1/P2计数及b8锚点保持；8个CI节点属于同轮验证修复，不增加发现编号或审查轮次。按D47/H03完成3a本轮修复验收处置后，3b已启动独立一轮完整只读审查，固定执行源码05864da；阶段三仍未开始。后续取得具体失败继续交原实现作者修复，不复审。
