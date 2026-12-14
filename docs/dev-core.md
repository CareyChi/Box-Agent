# 核心开发文档

本文件规定核心部分（内核、会话、终端宿主服务、ACP、模型、工具、Skill 与插件、记忆、构建与 CI、上游移植）的实现规则与任务。分层见 [architecture.md](architecture.md)，对外契约见 [interfaces.md](interfaces.md)，终端界面任务见 [dev-ui.md](dev-ui.md)。

任务编号前缀：K 内核与会话，L 终端宿主服务与 CLI 接线，A ACP，M 模型服务商，T 工具、沙箱与 MCP，P Skill 与插件，E 记忆，C 构建与 CI，Y 上游移植，X 调研与整理。

## 1. 实现规则

### 1.1 通用

- 模块归属与依赖方向按 [architecture.md](architecture.md) §3；不新增顶层包，不反向依赖。
- 外部输入（ACP 帧、模型响应、MCP 返回、配置与会话文件、插件清单、用户输入）一律当作不可信：解析失败返回明确错误，不静默忽略。
- 不吞错、不用默认值伪造成功。已规定的降级只有文档写明的几处（如 ACP 宿主不支持记忆提案时按全部跳过）。
- 全部模型与工具调用为异步；阻塞调用（文件批量读写、子进程等待、内核执行）放到执行器中并带超时。
- 取消为协作式：在步首、流式分块间、流结束后、工具前后检查；新增的长操作须可取消。
- 跨平台：路径用 `pathlib`，文本文件读写显式 `encoding="utf-8"`，子进程与信号处理按平台分支；共享 PowerShell 子进程的文本输出显式设为 UTF-8，文件命令的编码由调用方选择（D29、[interfaces.md](interfaces.md) §10.3）。终端能力检测见 [dev-ui.md](dev-ui.md) §1.2。

### 1.2 分层与扩展点

- 新行为优先用 Tool、Skill、Hook、事件消费者、运行选项或插件表达；只有这些都无法表达时才改 `core.py` 或 `kernel/`，并在任务单写明原因。
- CLI 与 ACP 都需要的行为放在共享会话层或能力层，两侧只做适配；不在 `acp/__init__.py` 或 `cli.py` 中各写一份。
- 提示词只由 `session_assembly.build_session_prompt()` 组装。工具相关的提示按会话实际注册的工具生成，不提示不存在的工具。
- 终端宿主服务（`session_control`、`cli_settings`、`agent_profiles`、`context_control`、`terminal_*`）只经共享会话层与原生服务工作，不直接操作内核。

### 1.3 契约与兼容

- 对外契约的变更按 AGENTS.md「契约变更同步」执行。
- 提示词改动须由任务单写明；重新生成快照（`BOX_AGENT_UPDATE_PROMPT_SNAPSHOTS=1`）并在汇报中贴出快照 diff 摘要。
- 持久化格式只做增量变更，旧文件可读（[data-model.md](data-model.md) §7）。
- 新增配置键同步 `config.py`、`config-example.yaml` 与 [data-model.md](data-model.md) §3。

### 1.4 性能与资源

- 会话启动的关键路径上不做可延后的发现（Skill、MCP 在后台进行，首次使用前等待）。
- 新增缓存、队列与后台任务须有上限与释放时机，并在会话或进程关闭时清理。
- 工具输出、文件读取与搜索结果有长度上限；超限内容转存后以引用返回。

### 1.5 测试

- 测试放在 `tests/`，异步测试无需标记（`asyncio_mode = "auto"`）。
- 模型服务用回环地址上的模拟服务或测试替身，不访问网络，不调用真实模型。
- 写入数据目录的测试把 `BOX_AGENT_HOME` 指向临时目录。
- 架构边界、提示词快照与 ACP 离线评测（`test_workspace/acp_eval/`）是门禁的一部分，不跳过、不放宽。
- 不写照抄实现的测试；进程级测试驱动真实入口（CLI 子进程、ACP stdio）。

### 1.6 公开仓库

示例与测试中的域名用 `example.com`，令牌用明显虚构的值；不提交真实路径、账户名、令牌、会话日志与记忆文件。

### 1.7 验证状态链

源码改动到实际可用经过以下环节，汇报写明到达的最后一环：

| 环节 | 含义 |
| --- | --- |
| 源码已改 | 改动已写入工作区 |
| 源码测试通过 | 相关 pytest 用例在源码环境通过 |
| 运行时已构建 | 按 §10.1 构建出独立运行时 |
| 已安装 | 运行时已放到宿主使用的位置 |
| 探针通过 | 对已安装运行时执行 ACP 握手与最小会话探针 |
| 宿主已重启 | 宿主进程重启并加载新运行时 |
| 新任务实测 | 在宿主中新建任务验证改动行为 |

只改终端 CLI 的任务到“源码测试通过”与伪终端实测即可；涉及 ACP 或打包的任务由任务单写明需要到达的环节。

### 1.8 审查标准

审查子代理、评审投票工具（`general_review/vote/`）与提交前检查都按本节执行。

1. **门禁顺序**：门禁（`bash general_review/ci/preflight.sh` 或 CI 对应作业）通过后才开始审查；门禁未通过时不启动审查，先修门禁。
2. **证据**：每项改动给出与其影响相称的证据：最小验证命令与输出、§1.7 的验证状态链到达的环节；涉及对外契约的按 AGENTS.md「契约变更同步」逐项列出；涉及界面的附伪终端实测结果（[dev-ui.md](dev-ui.md) §1.3）。证据不足时不能给出通过结论。
3. **严重级别**：

| 级别 | 含义 |
| --- | --- |
| P0 | 数据或会话丢失、凭据泄露、安全边界失效、ACP stdout 混入非协议内容、启动或主流程崩溃 |
| P1 | 功能错误、对外契约破坏、分层边界违规、取消或输入队列的归属错误 |
| P2 | 边界条件与出错路径上的错误、平台相关的错误、可构造场景下的回归 |
| P3 | 可维护性与风格建议 |

   P0–P2 为“必须修复”，P3 为“建议修复”。每条问题给文件、行号、触发场景与修复建议；无法构造触发场景的不定级。改动之前就存在的问题标为“既有”，单独列出。
4. **结论**：
   - 通过：门禁通过、证据充分、没有已确认的 P0–P2，且审查过程完整（没有失败的审查者、没有合并冲突）。
   - 要求修改：存在由本次改动引入或暴露的已确认 P0–P2。
   - 仅评论：其余情况，包括审查不完整、证据不足、只有“既有”的 P0–P2 或无法定位的 P0–P2。
5. **输出格式**：审查报告依次为“必须修复”（P0–P2）、“建议修复”（P3）、“既有问题”、“验证证据”、“结论”；每条问题按第 3 项给出位置、触发场景与修复建议。
6. 审查只读，不顺手修改。一轮审查的全部问题先写入 `docs/review/<轮次>-review.md`，整体审查结束后再统一修复。

## 2. 内核与会话（K）

范围：`kernel/`、`core.py`、`runtime.py`、`agent*.py`、`session_*.py`、`composition.py`、`events.py`、`schema/`、`loop_guards.py`、`hooks.py`、`artifacts.py`。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| K01 | 命令 Hook 与生命周期 | 按 interfaces.md §13、data-model.md §3.2 实现九事件命令 Hook、来源批准、宿主控制与 CLI/ACP 接线，保留 Python Hook。仅为现有 observer 无法表达的正常完成阻断增加 run.before_finish，为真实压缩前异步命令增加持日志锁之前的接缝，不新增执行循环；3b本轮集中修复按D55–D62的来源限定契约执行 | JSON/CJK、大输出、非零/超时/取消进程树；未批准项目不启动；真实会话生命周期、输入幂等、改写后参数与权限复核；父子 Stop 次数、batch阻断保持一次调用与异常退出不复活；压缩尝试门仅执行一次、无阈值不触发、候选cut不改变保护语义，阻断不经 fallback 绕过；旧 Hook 兼容与 ACP stdout 纯净；命令进程、批准及指令等新增跨平台测试精确接入 Windows 和 Ubuntu 的终端门禁和路径触发；本轮D58–D61验收：manage回执交付后/复核取消及后写；退出原取消except后才收束cleanup，原cause/context及清理两支诊断完整可达且不新增Task；输入准备/IO与start-handle被close收束且不丢已接纳事实；Stop等待期间新输入/本地回复继续消费且取消/预算不复活；main/batch schema返回或抛出拒绝零确认、实际失败一次、批准重试一次、取消/耐久性零推定，callback异常不重试；真实parent/并行child Notification身份、无Run/inputId边界、fallback不双通知；D53遮蔽legacy的fresh纯探测，user/legacy选择不读批准，project/local需判断批准才strict load且已绑定runtime不热读；磁盘resume及reconfigure不重复恢复；同ID失败/取消重开保留三组件快照；PreCompact耐久性透传、Hook有效旧指纹和批准复核的ACP机器码 | ✔ 完成；3b完整审查及23类集中修复、D62三方源码整合和必要回归结束，本次随源码推送；具体结果见dev-plan1 |
| K02 | 文件与会话检查点 | 按interfaces§18、data-model§4.1启用交互CLI回合捕获，复用现有file_changes及SessionLog，提供list/code/conversation/both与共享恢复接口；只捕获受管工作区文件，默认rewind语义不变 | 真实CLI；父/child/线程归属、创建与恢复删除、连续写/跨回合、空回合、未知捕获、外部编辑/符号链接/损坏摘要完整预检；取消、部分提交/补偿、历史IO失败、重开journal与recovery_required、fork/旧数据、保留配额、Windows路径锁；D68稳定header身份、重建世代隔离、普通legacy迁移中断接续及活动配额；prepare/commit原取消与全部故障链，三模式配置/输入门，conversation/both激活后有效来源与真实工具环境；D08边界分别记录 | ✔ 完成（开发、唯一完整审查及集中修复）；089并发整合及最终209P/CI接线106P见dev-plan1与4a证据，原生CI按精确源单列 |

## 3. 终端宿主服务与 CLI 接线（L）

范围：`cli.py` 的启动、参数与运行编排，`cli_commands.py` 的命令实现，终端宿主服务模块。界面呈现（输入区、渲染、选择器）归 [dev-ui.md](dev-ui.md)。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| L01 | 交互模式启动附件 | 修复 [bugs.md](bugs.md) B01：交互模式下 `--attach` 的文件作为首条消息的待发附件进入终端会话，与 `/attach` 行为一致 | 进程测试：`box-agent --attach FILE` 启动后首条消息携带该附件；`/files` 显示该附件 | ✔ 完成 |
| L02 | 运行中引导文件缺失 | 修复 [bugs.md](bugs.md) B02：运行中引导文件缺失时不抛出到外层；运行状态、`/stop` 与后续输入的归属保持正确 | 单测：构造运行中引导文件缺失，界面不提前回到空闲，`/stop` 能取消该运行，下一条输入按队列送达 | ✔ 完成 |
| L03 | 权限模式 `acceptEdits` 与运行中切换 | `acceptEdits` 由 `default` 的别名改为独立模式，`--permission-mode`、`/permissions`、用户默认设置与 Agent 定义的 `permission_mode` 均接受该值；终端宿主服务提供“当前可循环的模式列表”（`default`、`acceptEdits`、`plan`，会话允许 `full` 时追加 `full`）与“切换当前会话模式”两个接口，切换与 `/permissions` 走同一生效路径；交互终端在 `default` 与 `plan` 下为运行设置 `confirm_workspace_edits`，`acceptEdits`、`full`、无头与 ACP 不设置 | 单测：四种模式的解析与别名、可循环列表在有无 `full` 时的取值、切换后工具权限与 `confirm_workspace_edits` 随之更新；`--permission-mode acceptEdits` 进程测试 | ✔ 完成 |
| L04 | shell 模式执行 | 终端宿主服务提供“执行 shell 命令”接口：在工作区用会话的 shell 环境执行（2 分钟超时，可取消），返回退出码与合并输出；输出超过 30000 字符时保留首尾各 15000 字符；命令与输出按 `$ <命令>` + 输出 + `(exit code N)` 写成一条用户消息追加到会话历史并持久化，不启动模型运行；运行中拒绝执行并提示等待 | 单测：成功、非零退出、超时、取消、超长截断、写入历史后下一轮请求包含该消息、运行中拒绝 | ✔ 完成 |
| L05 | 命令集与宿主服务补齐 | 按 [ui.md](ui.md) §6.3、[interfaces.md](interfaces.md) §10 补 `/add-dir`、`/copy`、`/terminal-setup`、`/todos`；统一规范名称与别名数据供分派、帮助及补全消费，保留已有显式调用；复用已有 init/export/rename/review/doctor/Todo 服务。附加目录会话级激活、持久化及同ID重开复用，不能经模型执行这些本地命令；现代与legacy交互路径保持一致。只接后端数据与命令，不实现U17/U22面板或按键界面 | 最小测试覆盖命令与别名一致性；目录存在/去重/越界边界/运行中拒绝/同ID重开/失败不部分生效；复制仅取最新助手正文、CJK和多行、无回复/无提供者/非零/超时/取消；终端诊断准确报告未修改；既有命令回归与真实CLI/伪终端接线 | ✔ 完成（开发、审查与修复）；验证缺口见 dev-plan1 |
| L06 | 设置文件分层 | 按 data-model.md §3.1 与 interfaces.md §11 增加新用户文件和项目本机层，复用原终端键、模型继承及保存后激活语义；抽出不依赖 CLI/ACP 的设置文件层，提供有来源的原始层读取与原子更新；同步离线 settings、交互 /settings、启动及权限循环。旧文件只读兼容，首次新用户写入保留旧键与未知字段；项目及本机设置不能直接或间接启用 full | 覆盖全层优先级、旧文件读取与首次新写入、未知字段保留/显式未知键拒绝、null与空模型及revision配对、非法已知值、原子写失败/激活失败回滚、project/local权限上限、真实CLI离线与交互接线；共享层无反向依赖，不新增ACP权限模式或服务商YAML键。`test_settings_*.py` 纳入普通 `ci` 的 Windows 和 Ubuntu 终端测试及路径触发，覆盖设置锁/CAS和无凭据离线入口，不依赖旧提交的Windows基线 审查修复须覆盖3A-R01的首次迁移与用户Hook后备（未声明/显式空/非法活动值、project/local及显式重复顺序），3A-R02的取消+CAS冲突保留后写且原取消与诊断同存，3A-E01的原生权限提交后取消仍保持文件/metadata/实际/视图一致，3A-E02的继承模型/revision完整预准备与真实同ID重开失败收束（零无效pending、草稿/附件及原会话保全），3A-E03的离线agent容器输入在Registry lookup前完成既有字段校验并以exit2无traceback退出。 涉及原生文件锁/CAS与CLI取消的新增回归，仅按作者确认的本批必要节点或现有settings模块追加既有Windows console-and-pipes focused作业；保留原95项全部选择、15分钟时限及完整终端测试范围，不新增job/依赖、不放宽断言或追加大型整套，新增数量与通过状态只按实际CI输出记录。 | ✔ 完成（开发、审查与修复）；验证缺口见 dev-plan1 |
| L07 | 会话与提示类无头参数 | 新增 `--max-turns`、`--append-system-prompt`、`--fork-session`，语义见 [interfaces.md](interfaces.md) §3。`--max-turns` 接入现有步数预算；`--append-system-prompt` 追加到主 Agent 工作指令末尾（走主 Agent 配置档的指令通道，不改三份内置提示词模板与固定能力提示），按“契约变更同步”更新提示词快照；`--fork-session` 复制被恢复会话的历史到新会话。涉及 `cli.py`、`agent_profiles.py`、`session_control.py`。排在 L08 之后串行 | 进程测试：达到 `--max-turns` 时退出码 1；追加文本出现在请求的指令中且模板部分不变；`--resume X --fork-session` 产生新会话 ID、原会话文件不变；`--fork-session` 单独使用报错 | ✔ 完成 |
| L08 | 无头 stdin 合并与挂起 | 修复 [bugs.md](bugs.md) B03，规则见 [interfaces.md](interfaces.md) §3：stdin 非终端时管道内容在前、TEXT 在后合并；给出 TEXT 时 3 秒内 stdin 没有任何数据则忽略 stdin 继续运行（`--verbose` 时在 stderr 提示一行），一旦收到数据则读到 EOF；省略 TEXT 的 `-p` 读到 EOF 为止。读取不阻塞事件循环。涉及 `cli.py`。排在 L11 之后串行 | 进程测试：stdin 保持打开且无数据时 3 秒后照常完成；`/dev/null`；管道有数据时内容在前合并；省略 TEXT 从 stdin 读取；先慢后快的管道（首个数据在 3 秒内到达）读完整 | ✔ 完成 |
| L12 | 工具规则参数 | 新增 `--allowedTools`、`--disallowedTools`，语义见 [interfaces.md](interfaces.md) §3：规则解析为 `Tool` 或 `Tool(specifier)`（`Bash(git status:*)` 为命令前缀匹配，MCP 工具为 `mcp__服务器__工具`），实现为可被后续 T02 权限规则复用的共享解析与匹配，allow 命中免确认执行（不绕过沙箱与 `plan` 的只读限制），deny 优先于 allow，整工具名的 deny 同时从提供给模型的工具列表移除。涉及 `cli.py` 与工具权限层的新模块。排在 L07 之后串行 | 单测：规则解析与匹配（含空格、逗号分隔、括号内含空格）；deny 优先；整工具 deny 后工具列表不含该工具。进程测试：`--allowedTools "Bash(echo:*)"` 下 `echo` 无询问执行、其他命令在无头下仍被拒绝 | ✔ 完成 |
| L13 | 配置与目录类无头参数 | 新增 `--mcp-config`、`--add-dir`，语义见 [interfaces.md](interfaces.md) §3：`--mcp-config` 载入一个或多个 JSON 文件或 JSON 字符串（`mcpServers` 结构），与已配置的 MCP 合并，同名以参数为准；`--add-dir` 追加可访问目录（文件工具与命令沙箱），目录不存在时退出码 1。涉及 `cli.py`、`tools/mcp_loader.py`、`session_assembly.py`。排在 L12 之后串行 | 进程测试：`--mcp-config` 指向本机回环模拟 MCP 服务，工具出现在列表；同名覆盖；`--add-dir` 的目录内文件可读写、未添加的目录外路径仍被拒绝；不存在的目录退出码 1 | ✔ 完成 |
| L14 | 流式输入 | 新增 `--input-format stream-json`，语义见 [interfaces.md](interfaces.md) §3：仅与 `-p` 和 `--output-format stream-json` 同用，stdin 每行一个用户消息，逐行启动一轮，EOF 结束；输出沿用 stream-json，每轮各有 `result`。涉及 `cli.py`、`cli_output.py`。排在 L13 之后串行 | 进程测试：两行输入产生两轮、第二轮能引用第一轮内容；非法行输出 `error` 与退出码 1；与不兼容的输出格式同用报错 | ✔ 完成 |
| L15 | 文件编辑结果附带 diff 数据 | `edit_file`、`append_file`、`write_file` 的结构化结果（`rawOutput`）新增可选字段 `start_line`（首个改动块在新文件中的起始行号）与 `diff`（统一 diff，单次最多 400 行并标注截断），供 [ui.md](ui.md) §4.7 的 diff 显示使用（U06 依赖行号）；字段为向后兼容的增量，同步 `ToolResult` 到事件与 ACP `rawOutput` 的传递并更新受影响的测试。涉及 `tools/file_tools.py`、`tools/workspace_edit_diff.py`（复用 T01 的 diff 生成）及其测试 | 单测：三个工具的结果含 `start_line` 与 `diff`；`diff` 与实际写入一致；截断标注；不含该字段的旧消费方不受影响 | ✔ 完成 |
| L09 | 空 `BOX_AGENT_HOME` 的默认配置 | 修复 [bugs.md](bugs.md) B06：设置了 `BOX_AGENT_HOME` 且 `<home>/config/` 为空时，首次运行生成的默认 `config.yaml` 可直接加载。`config-example.yaml` 与 `examples/sdk/sdk-config.yaml` 的 `memory_dir` 不再写死 `~/.box-agent` 前缀，默认值解析到 `<home>/memory`；不放宽 `state_path` 对越界路径的拒绝；[data-model.md](data-model.md) §2 中“缺少 `config.yaml` 时报错”改为与现状一致（由样例生成）。涉及 `config.py`、`config-example.yaml`、`examples/sdk/sdk-config.yaml`、`user_paths.py` | 单测：空 `BOX_AGENT_HOME` 下加载生成的配置，`memory_dir` 位于 `<home>/memory`；越界的 `memory_dir` 仍被拒绝；未设置 `BOX_AGENT_HOME` 时默认值解析不变 | ✔ 完成 |
| L10 | 运行日志 ACL（Windows） | 修复 [bugs.md](bugs.md) B07：Windows 上 `agent_run_*.log` 创建时即设为仅所有者、SYSTEM、Administrators 可访问且不继承父目录的 ACE，使父目录继承了其他主体 allow ACE（如 Temp 下的目录）时日志仍可写入；ACL 判定规则不放宽，其他主体的 allow ACE 仍判为非私有；仍无法创建日志时只输出一行原因，不输出堆栈。涉及 `logger.py`、`log_files.py`、`desktop_memory/windows_files.py` | Windows 单测：父目录带额外 allow ACE 时日志创建成功且有内容；其他主体的 allow ACE 仍被判非私有。进程测试：在 Temp 下的 `BOX_AGENT_HOME` 运行 `-p`，stderr 无 `PermissionError`，日志文件非 0 字节 | ✔ 完成 |
| L16 | 权限应答附带说明 | `PermissionDecision` 增加可选的用户说明文本：批准时说明随本次工具结果交给模型，拒绝时写入拒绝结果；无说明时行为不变；ACP 与无头不传 | 单测：批准与拒绝带说明时模型可见内容、无说明时与现状一致、取消与超时不带说明 | ✔ 完成 |
| L17 | 部分压缩 | `compact_session` 支持从指定回合起摘要与摘要到指定回合为止，回合编号与 `/rewind` 一致；另一侧消息原样保留，工具调用配对与固定系统内容不拆散 | 单测：两个方向、首尾边界、工具配对、失败时历史不变、不带回合参数时与现状一致 | ✔ 完成 |
| L18 | 权限规则与 Agent 定义增删 | 终端宿主服务提供按范围新增与删除权限规则、删除用户与项目级 Agent 定义的接口；项目范围的新规则按现有指纹批准流程生效；内置定义不可删 | 单测：三种范围、重复与非法规则、并发改动冲突、删除当前使用的 Agent 被拒 | ✔ 完成 |
| L19 | 重试回调信息 | 模型请求重试回调提供本次等待秒数与最大次数，供终端显示倒计时 | 单测：各服务商客户端回调参数与实际等待一致 | ✔ 完成 |
| L20 | 会话统计汇总 | 只读汇总当前工作目录会话日志：会话数、消息数、按模型 token、活跃天数、最近 7 天每日 token | 单测：空目录、损坏日志跳过并计数、跨天归属 | ✔ 完成 |
| L11 | 无头 stderr 默认静默 | 无头（`-p`、`--task`）运行下，stderr 默认只输出错误与警告；启动与工具加载提示（`✅` 行、技能与工具加载）、模型校验行、`Safety mode` 与 `Non-interactive mode` 等模式提示、MCP 连接日志、会话统计框、第三方 INFO 日志与依赖库的警告默认不输出，`--verbose` 时恢复现有输出；stdout 内容、退出码与会话追踪不变；同步 [interfaces.md](interfaces.md) §3。涉及 `cli.py`、`tools/setup.py`、`tools/mcp_loader.py`、`tools/skill_tool.py`、`session_assembly.py` 及日志初始化 | 进程测试：json、stream-json、text 三种格式在无 `--verbose` 时 stderr 不含上述各类输出，加 `--verbose` 时含有；构造一个工具加载失败与一个 MCP 连接失败，错误仍出现在 stderr；stdout 与退出码与改动前一致 | ✔ 完成 |

L05审查修复验收（D48）：真实legacy Agent切换后状态一致，context选项进入实际运行，原生计划批准可按ID接续；同ID重开附件/草稿/重试只移交一次，跨ID仍清空；最终writer归属下恢复最新目录，持久化取消后权限、输入与项目指令一致。Git只读入口拒绝输出文件/外部执行组合，原有外部文件保持且配置哨兵不执行，正常查询保留。复制失败/取消/超时清理自有后代及背压，成功daemon保留；能力诊断符合实际输入层。PowerShell顶层using与原有UTF-8、退出码、取消和文件编码场景在共享启动器保持。八项对应review/dev-plan1-2e-review.md，不追加审查轮次；最小回归与CI验证修复。

L06审查修复的持续CI触发：新增focused回归后，后续仅修改对应实现或测试中的任意一条路径，也必须命中现有`windows_acp`选择。仅在`general_review/ci/changed_scopes.py`既有patterns中补尚未覆盖的本批精确路径，已有覆盖不重复，不扩成全仓glob；在现有`tests/test_preflight.py`补逐路径单独变更的触发守卫。源码路径为`box_agent/command_hooks.py`、`box_agent/cli_settings.py`、`box_agent/cli_commands.py`、`box_agent/cli.py`、`box_agent/agent_profiles.py`、`box_agent/permission_rules.py`、`box_agent/project_approvals.py`；测试路径为`tests/test_command_hooks.py`、`tests/test_project_services.py`、`tests/test_cli_settings.py`、`tests/test_cli_commands.py`、`tests/test_settings_cli_process.py`、`tests/test_cli_experience_process.py`、`tests/test_permission_rules_runtime.py`。工作流文件改变对本次推送的触发不能代替上述长期接线；既有Windows console-and-pipes的原95项选择、15分钟时限及完整终端测试范围保持，不新增job或依赖，不放宽断言；新增选择及实际结果按CI输出记录。

## 4. ACP（A）

范围：`acp/`，契约见 [interfaces.md](interfaces.md) §2。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |

## 5. 模型服务商（M）

范围：`llm/`、`auth.py`、`terminal_auth.py` 的认证部分。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |

## 6. 工具、沙箱与 MCP（T）

范围：`tools/`、`mcp_servers/`、`mcp_runtime.py`、`terminal_mcp.py`。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| T04 | 资源卸载与空读效率 | 按interfaces§19及X13取舍表接入资源占位、原全文存储、一次PreCompact门和BashOutput无进展状态；需改kernel实际预算/持久变换接缝，因为普通工具或完成observer无法在请求前安全发布历史变换，不新增循环 | 固定大文件同口径tokens_saved>0，原文可取、占位<=300字符，system/user/pin/配对保留、重读恢复、持久失败/live不变；自动卸载足够零摘要、手动仍摘要、阻断不绕过、gate一次；20次真实空轮询完整提示最多一次/短回执<=160，输出/结束/filter/owner/turn/取消均不丢数据，原公开输入不扩项；D69按最终surface实际替换集合重算，prefix-only无完成卸载诊断，日志/无日志混合suffix及一次PreCompact/原保护切点保持 | ✔ 完成（开发、唯一完整审查及集中修复）；089并发整合及最终209P/CI接线106P见dev-plan1与4a证据，原生CI按精确源单列 |
| T03 | 会话MCP配置与普通资源 | 按 interfaces.md §15、data-model.md §3.4/§4 实现项目/显式来源所有权、指纹批准、离线与交互/ACP scope管理、环境展开及普通资源冻结输入；保留系统/connector、全局旧入口与Apps边界 | 两会话同名隔离、无凭据串用/共享generation修改、pending不启动、同ID快照、指纹撤销、用户MCP直接写入/原生mcp_config宿主控制与full兼容、resource-only；真实离线CLI与本地MCP/ACP进程、UTF-8/Windows路径、变量缺失与脱敏、资源限额/取消/失败原子性/重放、owned附件不可伪造和精确只读、child继承与旧管理回归 | ✔ 完成（开发、审查与修复）；验证见 dev-plan1 |
| T05 | 前台命令转后台 | 运行中的前台 `bash` 调用可按请求转为后台 shell，工具立即返回与 `run_in_background` 相同格式的结果，输出不丢失；停止的后台 shell 保留记录与输出 | Windows 与 POSIX：转换时输出连续、取消与超时归属、无前台命令时请求无效果、停止后仍可查询 | ✔ 完成 |
| T02 | 共享权限规则与持久批准 | 按 interfaces.md §12、ui.md §4.8/§5.3 实现带来源的 deny/ask/allow、共享执行与宿主快照发布；approve_rule 写本机规则及指纹批准，保持旧会话许可含义；项目 allow 待批准，直接控制路径写入按D33约束；3b本轮集中修复按D55–D62的来源限定契约执行 | 全层合并、Bash 子命令、CLI/ACP/SDK/child、无头 ask 拒绝、单调用不重复 ask；保存失败/CAS冲突/取消；同ID重开不热读、配置变更指纹失效、host-only管理与控制路径别名/祖先检查；事件与契约同步；本轮D57/D58/D59验收：普通Yes/approve与approve_rule不生成prompt父目录/workspace_edit通配，同调用多次精确批准可重试但新/嵌套/并行child不继承，approve_session/acceptEdits及ask上限保持；完整混合引号shell词读写角色、URL/代码排除；Windows不存在控制文件尾段大小写别名与显示原路径；无PermissionEngine附件写在mkdir前拒绝；manage全部取消窗口及冲突因果链；批准live回执的独立内存owner、same-bytes新inode/同store再次发布空集合和重复回滚保护；显式reload严格新批准候选原子发布且成功才换owner，旧receipt原锁内先核归属再磁盘CAS，失归属零回滚；settings/批准/CAS在FIFO/设备、后写identity及stat/open替换下有界结束并保留后写；普通settings无新增统一大小限，合法symlink与full既有边界保持；ACP失败/取消同ID重开快照不热读 | ✔ 完成；3b完整审查及23类集中修复、D62三方源码整合和必要回归结束，本次随源码推送；具体结果见dev-plan1 |
| T01 | 工作区编辑确认 | 运行设置 `confirm_workspace_edits` 时，`write_file`、`append_file`、`edit_file` 与 `staged_file_write` 的提交在写入工作区前返回权限请求，携带操作类型（创建或编辑）、路径与统一 diff（新建文件为全部新增行）；批准后按原路径写入，拒绝时不写入并返回拒绝结果；未设置时行为不变。实现：四个工具新增布尔属性 `confirm_workspace_edits`（默认 False），由 `set_permission_mode`（`agent_profiles.py`）与现有权限属性一起改写；为真时在写盘前返回 `permission_request`（`requested_scope: workspace_edit`，新增可选字段 `operation`、`diff`，同步 `PermissionRequestEvent` 与 `tools/engine/execution.py` 的转换），批准经工具的 `approve_permission_request` 放行本次提交，参照 `bash_tool.py` 的现有写法；统一 diff 由新模块生成。CLI 侧的“本会话允许全部编辑”选项与编辑确认界面归 U07 | 单测：设置与未设置两种情况下四个工具的行为、diff 内容、拒绝不写文件、选择会话允许后后续编辑不再请求 | ✔ 完成 |

T03关联CI修复验收（D42）：第四Windows全量定位到既有MCP App跟进节点长期等待；对同started_at的观察按稳定到达次序处理，保留严格旧请求、同内容去重、路径重选、独立请求聚合、停止/取消与原ACP回执。既有shape-flow及路径用例增加相同时间变体和有界驱动；原断言不减少，并接入 Windows 和 Ubuntu 的终端和路径选择门禁。此为已取得CI证据后的定位修复，不追加阶段审查轮次。

## 7. Skill 与插件（P）

范围：`skills/`、`skill_runtime.py`、`plugins/`、`terminal_extensions.py`，格式见 [interfaces.md](interfaces.md) §5–§6。

- 新增或更新内置 Skill 后运行 `scripts/generate_skills_manifest.py` 重新生成 `_manifest.json`，并确认许可证与第三方声明。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| P01 | 自定义任务命令 | 按 interfaces.md §16 实现五字段命令目录与冻结CommandInvocation，保留原始参数，CLI/ACP/SDK共享解析、工具实际上限与模型局部选择；提供ACP标准可用命令数据，不做U/W界面 | 来源覆盖/坏项目不回退/保留名/Skill冲突、严格YAML与边界、字面参数、真实入口与目录推送、重放不重新展开、活动注入选项拒绝、手动模型锁、空能力/动态call_tool/Skill/child及最终参数上限、取消无父污染 | ✔ 完成（开发、审查与修复）；验证见 dev-plan1 |
| P02 | 自定义子代理类型 | 按 interfaces.md §17 复用Registry与两策略，加入agent_type、声明字段快照、能力交集、局部模型/effort/profile、普通child独立压缩及handoff冻结；只改委派上下文，不改固定模板。必要纯策略移中立层，不新增循环 | 继承/覆盖/省略与空集合/越权、两策略参数实际生效与父/兄弟隔离、SessionBoundLLM关联、general压缩独立、batch压缩和显式permission拒绝、Skill完整输入、一次handoff及specifier/模型当前上限重验；架构、提示快照与跨平台 | ✔ 完成（开发、审查与修复）；验证见 dev-plan1 |

## 8. 记忆（E）

范围：`memory*.py`、`desktop_memory/`，格式见 [data-model.md](data-model.md) §5。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| E02 | 记忆提升批准一致性 | 修复补充批次审查 SUP-X02-E01：提升计划携带核心快照与候选修订，提交边界原子复核；过期计划明确拒绝，不覆盖等待期间的新核心或消费已变更候选。CLI、ACP反向协商与延迟应用共享同一行为，旧计划缺少候选修订时要求重新生成 | 真实批准等待期间的核心追加、同ID候选修改/删除均无写入；无关新增与访问元数据保留；正常批准、拒绝/跳过、取消、旧DTO及ACP载荷兼容失败路径；两个管理实例/线程和真实第二进程的提交边界、busy通知、原有记忆回归 | ✔ 完成 |
| E01 | 分层项目指令与编辑服务 | 按 interfaces.md §14、data-model.md §3.3 管理用户/祖先/项目/按访问子目录的 AGENTS/CLAUDE 和有限 @ 导入，提供共享宿主 list/read/write 与 /memory 接线；仅动态项目块变更，原生记忆和固定模板不变；3b本轮集中修复按D55–D62的来源限定契约执行 | 来源顺序、导入环/深度/大小/越界/符号链接、按摘要刷新不重复、首次写前发现规则及重试、CAS冲突、初始错误保留修复入口、输入接受事实与父子视图；CLI/ACP/SDK接线、指令pin、提示词快照重生成与差异摘要；本轮D58/D61验收：同步SDK文件输入接纳前拒绝及纯文本/已接纳ID幂等；真实ContextEngine跨多system、历史/预算/压缩二次投影唯一项目块且位置/非项目/canonical不变；JSONL/邮件/表格/明确目录grep/glob/附件及staged读源/提交授权后激活，重叠接线不重复激活，首写新规则零目录/文件写入；重叠及冗余根不漏合法祖先、不越外部根；import构造/expanduser/resolve失败保留父来源修订行号目标和宿主修复；write回执交付/复核取消后写保护；Write/Append/Edit前像/backup/最终读写及CLI64KiB+1输入的FIFO/设备/替换竞态拒绝；canonical目录去重1024可接纳、下一新目录结构化拒绝且live/旧快照不变，重开保留、owner关闭释放，独立验证64文件/512KiB原上限 | ✔ 完成；3b完整审查及23类集中修复、D62三方源码整合和必要回归结束，本次随源码推送；具体结果见dev-plan1 |

## 9. 调研与整理（X）

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| X01 | 对外契约字段目录 | 读取 `acp/`、`events.py`、`api/`、`cli_output.py` 与相应测试，整理 ACP 各方法的参数与返回、`_meta` 字段、`session/update` 种类与 `rawOutput` 结构、事件类型、SDK 公开名称，写入 [interfaces.md](interfaces.md) | 每个字段附源码位置；主会话抽查 10 项与源码一致 | ✔ 完成 |
| X02 | 记忆格式 | 整理记忆目录各文件的格式、元数据字段、维护与提升流程及相关配置键，写入 [data-model.md](data-model.md) §5 | 每项附源码位置；主会话抽查 | ✔ 完成 |
| X03 | 测试基线 | 在 Windows x64 上以当前 `main` 运行 `bash general_review/ci/test.sh`，记录通过、失败与跳过的用例及耗时；失败项逐条登记到 [bugs.md](bugs.md) 或确认为环境原因。当前先记录可用 Linux 基线，Windows 本机环节独立保留；证据见 [补充批次基线](review/dev-plan1-supplement-baseline.md) | 汇报附命令输出摘要、平台与基线提交号；不得以其他平台测试替代 Windows 全量基线；D46步骤计时保持原run、内部预算及非Windows有效限 | ✔ 完成（Windows 见 [X03 基线](review/X03-windows-baseline.md)） |

## 10. 构建与 CI

### 10.1 构建

- 开发环境：`uv sync --extra dev --frozen`；包构建：`uv build`。发行只提供源码安装（[decisions.md](decisions.md) D06）。
- 独立运行时：`uv run python scripts/build_runtime.py`，产物在 `dist/runtime/`；平台脚本见 [architecture.md](architecture.md) §8。运行时内 stdout 只输出 ACP 协议帧。
- 内置 Skill 清单由 `scripts/generate_skills_manifest.py` 生成，构建前保持最新。

### 10.2 CI

| 工作流 | 触发 | 内容 |
| --- | --- | --- |
| `ci.yml` | 推送 `main`、拉取请求或手动触发；只改 `docs/**`、`obsolete/**` 或 Markdown 文件时不自动触发；同一分支、同一运行模式的旧运行被取消 | 每次推送至多产生一条 CI 运行。`changes` 根据 `general_review/ci/changed_scopes.py` 选择专项作业；手动触发时启用全部专项。仅修改 `ci.yml` 或 `general_review/ci/` 时，除 `ppt-design-windows` 外的专项均启用 |
| `test-310-1`、`test-310-2`、`test-312-1`、`test-312-2` | 每次运行，包括按需 Windows 全量模式 | Ubuntu 上的 Python 3.10 和 3.12 各分两片。`bash general_review/ci/test.sh --skip-pty <分片号>` 按文件路径的稳定哈希拆分主测试集，排除指定的伪终端模块。每个版本的第 2 片在本片主集通过后运行 ACP 离线评测 |
| `terminal-ubuntu-1`、`terminal-ubuntu-2`、`terminal-windows-1`、`terminal-windows-2` | 改动 `box_agent/**` 等终端相关路径 | Ubuntu 和 Windows 各用 Python 3.12、ripgrep 运行两片。第 1 片运行 `tests/test_cli_experience_process.py`，第 2 片运行其余终端测试。POSIX 伪终端用例在 Ubuntu 上执行 |
| `native-suite`（显示名 `teamwork/local-ci`） | 与终端作业相同 | Ubuntu 执行 `bash general_review/ci/preflight.sh --skip-tests`，安装锁定依赖、编译检查并构建源码包和 wheel，不重复运行测试集 |
| `code-search-ubuntu`、`code-search-windows`、`ppt-render-ubuntu`、`ppt-render-windows` | 改动对应路径 | 分别在 Ubuntu 和 Windows 验证代码搜索、演示文稿渲染 |
| `ppt-design-windows`、`windows-acp` | 改动对应路径 | Windows 上的演示文稿设计与 ACP 控制台中断 |
| `windows-baseline` | 手动输入 `windows_baseline=true`，或 `main` 推送的提交消息含 `[windows-baseline]` | Windows x64、Python 3.12；锁定依赖与 ripgrep；原样执行 `general_review/ci/test.sh` 的完整主集及 ACP 离线段。`baseline_ref` 仅为可选手动输入，缺省检出触发提交并在日志记录 SHA。作为附加作业与常规作业并行，常规作业始终测试触发提交（D43） |
| `upstream-monitor.yml` | 定时（每小时）与手动 | 比对上游提交，有更新时开 “Upstream update” issue（§11） |

- 各平台、版本和分片均为顶层独立作业，直接在 Actions 展开显示。通用分片可与 `changes` 同时启动，专项作业只等 `changes` 确认范围，不在分片间串联。实际开始时间取决于可用的运行器。
- `general_review/ci/pytest_shard.py` 按文件分配用例。每组测试的两个分片合起来覆盖该平台和版本的原测试选择，不重复执行同一用例。任一分片失败即为本轮失败。无参数运行 `bash general_review/ci/test.sh` 不分片。
- 推送触发的工作流只有 `ci.yml`；新增检查作为 `ci.yml` 的作业加入，不另建推送触发的工作流。
- 全量测试与门禁由 CI 覆盖；本机按 AGENTS.md「验证与沟通」做最小验证。
- 不在 CI 中调用真实模型或付费服务。

D49原生Windows验证：既有`windows-acp`（console-and-pipes）保留原七个选择节点及15分钟上限，追加`tests/test_terminal_shell_encoding.py`与`tests/test_terminal_utilities.py`完整模块；精确路径触发包含两个测试文件及terminal_utilities源码，bash_tool路径沿用。预检守卫确认实际选择与路径触发，原完整terminal与主集范围保持。只记录该作业真实结果，不能用它解除H03的Windows完整基线缺口。

3b的T02/K01/E01合并回归仍接现有Windows `console-and-pipes`，保持Python3.12、15分钟及原 Linux 主集/ACP 和完整 Windows、Ubuntu 终端测试，不新增job或放宽断言。483f原69选择参数/246收集项作为历史保留。本次合入两CI候选，并接入4dcb指定的3个reload-owner节点及测试路径：最终72选择参数实际收集267项，30个被选测试文件均命中Windows触发规则；preflight测试84通过。收集不是Windows执行，最终推送后的实际平台结果另记。

X03 按需基线的验收：工作流显示实际检出 SHA；日志保留通过、失败、跳过与耗时；脚本失败使作业失败，不使用 `continue-on-error` 或缩减用例。主集失败导致原脚本尚未进入 ACP 离线段时，在 `always()` 条件的独立步骤补跑同一 ACP 命令并分别记录；若脚本已运行 ACP 则不重复。基线模式与普通模式并发组隔离，之后普通推送不能取消基线。Windows Actions 的结果只补齐 X03，不替代 D08 的本机 Office 冒烟（D27）。

D43验收：普通推送、标记推送、普通手动、全量手动均保留`changes`和两版 Python 主测试集的全部分片；只有显式请求启用全量附加作业。历史ref检出、外置诊断来源与原全量/ACP命令保持，工作流守卫同时覆盖触发条件和互不取消的并发组。

Windows 终端分片作业与X03基线复用已有windows_baseline_diagnostics插件和120秒dump-only；该观测不改变任何用例、worker数量、退出码和原30分钟时限。Linux 不启用。3c旧Windows作业超过配置时限且尚无结束日志时，保留其待收状态，接续推送已验证的修复并从新运行取得节点/线程证据，不把原运行记为通过（D27）。

补充批次审查修复：历史 `baseline_ref` 继续受支持。按需基线从触发 workflow 的固定提交提供独立诊断模块，将其放在被测树之外加载，并分别记录被测 SHA 与诊断 SHA；不向历史树补文件，不改变其原脚本、依赖、测试选择或退出码。Windows worker 在 capture 前保存真实 stderr 流的有效描述符，不能假定 fd 2 仍指向日志。验收覆盖插件引入前的真实 SHA、ACP fallback、Windows execnet 的 NUL 拓扑、阻塞 call/teardown 及原失败退出码（D41）。

D44失败证据验收：controller收到setup、call或teardown失败时，立即输出有界node/phase/worker及错误摘要；node沿用300字符上限，worker限64字符，summary归一单行并限1000字符，优先保留pytest的失败消息。在进程仍阻塞于后续测试、尚无pytest最终汇总时，父进程能读到已发生失败的标识及摘要。只由controller发布以避免双侧重复，不另建去重缓存；普通通过/跳过不新增报告。原失败exit1、取消/清理、输出边界、worker实际阶段及有限时钟回归保持。该日志只描述已收到的报告，不把最后报告阶段误称为实时挂点。

D45执行与验收：Windows全量/terminal的原测试命令分别在55/25分钟预算内由独立监督器执行，原job上限仍为60/30分钟。输出经常规文件增量转发，避免依赖后代关闭继承管道才能结束采集；日志不写入仓库，不新增环境或凭据转储。正常退出并排空输出后保留原状态，超时明确记录命令与预算、清理仅其拥有的进程树并退出124；可处理取消同样收束子进程。转发大输出时仍检查截止时间，CJK、空格路径和原字节内容不丢失；子命令结束后的console背压仍受原预算约束，超时标明phase=forwarding，capture中的最后exit为监督器最终状态。历史ref继续只测试其原树，监督器从触发SHA外置提供且仅依赖标准库；ACP补跑与是否已执行的原判据保留。最小验证覆盖成功/失败退出码、超时/取消与真实子孙进程清理、实时输出/非ASCII/大输出、父侧不读PIPE时进程有界退出及完整capture、历史入口、工作流与 Windows、Linux 的用例收集；不把受控超时当作完整测试通过，不为取证缩减用例。

Windows测试步骤失败或取消时，使用always条件尝试上传该步骤已落盘的日志作为取证后备，保留原状态；全量日志上传在ACP补跑之前。捕获文件或同一产物中的状态文件应保留监督器实际结束原因与退出码，使只取得artifact时仍能区分正常失败、监督超时与取消；子命令原输出保持。通过或未开始的测试步骤不上传日志，成功门禁不依赖日志存储；日志中不附加环境或凭据内容，产物只用于CI，不提交仓库。监督器复用既有标准库Windows Job进程归属实现，历史ref所需helper也从触发SHA外置提供；工作流的自重执行标识只作为当前bash脚本参数，不作为环境标识传播到内层测试。

Windows命令暂停创建、加入专有Job后才恢复，未归属失败时不运行命令；kill-on-close负责外部强制终止后的子树清理，不能声称该不可处理路径已执行Python尾部或留下最终标记。监督器及helper与插件一样取触发SHA，helper原字节不修改，不依赖历史树中的包导入。最终平台验证由 Windows、Linux 的 CI 和按需全量提供。

D46外层计时：Windows full的现有baseline步骤设置timeout-minutes=55；两种平台共享的 `terminal_tests` 设置`${{ runner.os == 'Windows' && 25 || 360 }}`，非Windows仍先受原30分钟job限制。只新增这两个属性，原run正文、内部3300/1500秒、完整选择、worker、断言、ACP与上传条件不变。runner在步骤执行前设置取消计时，覆盖外层启动和同步收尾；步骤超时而job尚未取消时是failure，现有always上传有执行机会。验收使用现有工作流门禁与精确YAML变更核对，不重复产品组；真实托管执行另记。

runner计时早于Python内部deadline，可能在内部timeout/exit124之前开始取消；已有capture仍有取证价值，不能要求不存在的最后事件。原job预算还包含准备、取消和上传，名义五分钟差额并非固定可用窗口，平台强制终止或上传故障仍可能没有产物。依据：[步骤超时语法](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idstepstimeout-minutes)、[官方取消流程](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-cancellation)、[runner步骤执行主源](https://github.com/actions/runner/blob/main/src/Runner.Worker/StepsRunner.cs)；主源未与本次托管runner确切版本绑定，不能用它定位当前阻塞。

### 10.3 任务

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| C01 | CI 触发条件 | `terminal-experience.yml` 的推送分支去掉已删除的 `feature/claw-experience`，路径过滤中的 `docs/review/**` 改为现行文档或删除 | actionlint 无错误；推送后 `main` 上该工作流按预期触发 | ✔ 完成 |
| C02 | 指向归档文档的链接 | `.github/ISSUE_TEMPLATE/config.yml` 与源码注释、测试中指向已归档文档的路径改为现行文档或删除 | 全仓检索不再有指向不存在文档的路径；相关测试通过 | ✔ 完成 |
| C03 | 平台工作流推送触发 | `code-search-platform.yml`、`ppt-platform.yml`、`ppt-design-windows.yml`、`windows-acp.yml` 增加推送 `main` 的触发，路径过滤与拉取请求一致（[decisions.md](decisions.md) D07） | actionlint 无错误；推送涉及路径的提交后对应工作流在 `main` 上运行 | ✔ 完成 |
| C04 | 删除代码图谱 | 删除 `.understand-anything/` 及其他文件中对它的引用（[decisions.md](decisions.md) D09） | 全仓检索无残留引用 | ✔ 完成 |
| C05 | 其余过时引用 | `config-example.yaml` 注释、`general_review/` 的说明与评审提示词、PR 模板、`.dockerignore` 中指向已归档文档或代码图谱的引用改为现行文档或删除 | 全仓检索（排除 `obsolete/`）无残留；`lenses.json` 仍为合法 JSON | ✔ 完成 |
| C06 | 配置脚本的安装提示 | `scripts/setup-config.sh` 与 `scripts/setup-config.ps1` 输出的安装步骤由 `pipx install git+https://github.com/Raccoon-Office/Box-Agent.git` 改为 README「安装与运行」中的 `uv tool install` 命令（原样）；配置模板下载地址由上游仓库改为本仓库 `main` | 两个脚本中不再出现 `pipx` 与 `Raccoon-Office`；`bash -n scripts/setup-config.sh` 通过 | ✔ 完成 |
| C07 | 合并推送工作流 | 把 C01、C03 涉及的六个推送触发工作流合并为 `ci.yml`（作业与触发见 §10.2）；`test.sh` 增加 `--skip-pty`，`preflight.sh` 增加 `--skip-tests`；新增 `general_review/ci/changed_scopes.py`（[decisions.md](decisions.md) D24） | 推送一次只出现一条 `ci` 运行；只改文档的提交不触发；`main` 上 `ci` 运行全部通过 | ✔ 完成 |
| C08 | 独立运行时与安装收尾 | 在 Windows x64 上构建独立运行时；按 README 命令全新安装与升级（装到隔离目录）；对构建产物与已安装入口做 ACP 握手与最小会话探针；新任务实测；核对并定稿 README 与 [ui.md](ui.md) | §1.7 各环节到达“新任务实测”，未到达的环节写明原因 | ✔ 完成 |

## 11. 上游移植（Y）

- 上游 `Raccoon-Office/Box-Agent` 的新提交由 `upstream-monitor.yml` 开 issue（标题 “Upstream update: <提交>”）；不自动合并。
- 评估：派读取子代理阅读上游提交的 diff，逐项判断：与本仓库已改动部分是否冲突、是否改变对外契约、是否引入依赖或联网行为、是否属于本仓库功能范围。结论交主会话。
- 需要移植的项逐项立为 Y 任务，写明上游提交与涉及文件，按本仓库分层重新实现或挑拣应用；冲突处以本仓库现行文档为准。不需要的项在 issue 中说明原因后关闭。
- 移植保留上游许可证与版权声明；提交信息注明上游提交号。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
