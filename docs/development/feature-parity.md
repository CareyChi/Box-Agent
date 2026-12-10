# 功能对照与验收范围

## 基准与读取口径

本次以 Box-Agent 原生协议和运行时为基础，参考固定版本 Claw Code 的实际终端实现，再结合 Codex 的任务/会话连续性和 MiniMax Code 的上下文成本思路。该表说明具体命令做了什么，不把菜单声明、成功提示或未实现占位算作能力。

| 依据 | 固定版本及用途 |
| --- | --- |
| Box-Agent | `da029d484c86eb83d5af1f55f372170c4fb7df1c`，原生身份、固定提示、请求与会话兼容基线 |
| Claw Code | `45e18d33340ea5ee70644b9df695d6ccf2199979`，生产 Rust CLI 与命令实现 |
| Codex | `bd7e23d85fa559dd5f9d0017dd03bc2a5f639d1b`，工程工作流和压缩后上下文重建 |
| MiniMax Code | `328e8f73de9aa993a94533d7f387b953cd0d0456`，真实 checkpoint 成本、共享前缀和可复用工具结果 |

Claw 依据为 [142 项 SlashCommandSpec 与 parser](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/rust/crates/commands/src/lib.rs)、[run_repl / LiveCli::handle_repl_command / STUB_COMMANDS](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/rust/crates/rusty-claude-cli/src/main.rs)。[G011 功能边界文档](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/docs/g011-ecosystem-ops-ux-verification-map.md) 与 [终端导航说明](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/docs/navigation-file-context.md) 作为辅助；文档与源码不同处按源码记录。Python companion 和旧 PARITY.md 不作为生产 Rust 实装凭据。

该版本 spec 中有 **142 个规范名称**，别名另列、不重复计数。`STUB_COMMANDS` 列出 106 个名称，其中 104 个属于这 142 项；另外两个 `login`、`logout` 已在参考 parser 中移除。不能简单用“不在 stub 表”计算可用命令：

- `/exit` 虽在 stub 表中，REPL 主循环在解析之前实际处理 `/exit`、`/quit`；resume 命令处理仍会拒绝它。
- `/workspace` 虽被补全/帮助和 resume 的 stub 规则过滤，parser 与直接 REPL handler 实际存在；两种入口范围不同。
- `/tokens`、`/cache` 实际映射到 Stats，`/providers` 映射到 Doctor，不能视为三套独立控制器。
- `/approve`、`/deny` 有 spec 和直接 CLI 的 interactive-only 说明，但常规 `SlashCommand`/REPL dispatch 没有其独立执行分支。本表不把这段说明当作完整批准流程实现。
- `/pr`、`/issue`、`/bughunter`、`/ultraplan` 虽有 handler，实际仅格式化并输出说明，没有调用模型执行对应任务；`/commit` 只读取 Git 状态并打印预检，不创建提交。它们与真正的操作入口分开记录。

“已实现”表示该固定版本存在实际搜索、读取、状态改变或工具运行等行为，具体范围以行内说明为准。“仅说明文本”不算已执行任务；“仅预检”不算已完成写操作；“仅声明”表示对应 slash 入口没有实装。Box 列区分直接控制、实际 Agent 任务入口和未提供的界面，没有声明全 142 项一比一复刻。

## 本次要求的能力与实际交付

| 能力 | 实际接入 | 开发验证入口 |
| --- | --- | --- |
| 默认本机 Office 登录 | 新配置直接使用用户指定 endpoint/openai/Office auth.json；模型与 effort 读取原生实际目录；共享 logout 仅解除 CLI 绑定 | `test_terminal_auth.py`、`test_terminal_models.py` |
| Box-Agent 身份与 wire | 固定提示和 client metadata 保持，模型/effort 使用原生 serializer | `test_terminal_compatibility.py` |
| 输入与交互 | 多行、历史、补全、选择器、Markdown/代码、工具详情、忙时队列、取消、权限输入互斥 | `test_cli_input.py`、`test_cli_experience_process.py` |
| 主 Agent 与默认值 | original/clawcode/codex/hybrid、自定义定义/继承/导入/导出、无头选择、离线保存默认、会话快照恢复 | `test_agent_profiles_cli.py`、`test_cli_settings.py`、真实子进程测试 |
| 权限、计划与任务 | 实际权限切换与持久 full 默认，PlanStore/Todo，待批准计划和显式恢复 | `test_cli_commands.py`、`test_cli_experience_process.py` |
| 模型与 effort | 当前稳定 LLM 引用切换、真实请求参数、预算随窗口变化、同名 provider revision 恢复 | `test_terminal_models.py` |
| 上下文 | 手动/自动压缩、阈值/预算、关闭自动压缩、工作策略及 Goal/Plan/Todo 连续性、真实 usage 展示 | `test_context_control.py`、`test_runtime_integration.py` |
| 会话 | 列表/检索、继续、命名、Fork、非破坏 rewind、导出、回收/恢复/永久清理、跨工作区恢复及唯一 writer | `test_session_control.py`、`test_runtime_integration.py` |
| MCP / Computer Use | 真正的连接、目录更新、启停、重连和原生 CUA readiness/driver 控制 | `test_terminal_mcp.py` |
| Skills / hooks / plugins | user/project Skill 安装、卸载与调用，Python hook 加载，原生 Python 插件包安装/更新/启停/卸载及实际 disposer | `test_cli_commands.py`、`test_cli_runtime.py`、`test_terminal_extensions.py`；包格式与生命周期见 [extensions.md](extensions.md) |
| 无头与安装 | text/json/NDJSON、可解析错误、真实任务退出码、无凭据本地管理、保留原入口 | `test_cli_output.py`、`test_cli_experience_process.py`，另有发行包安装验收 |

产品开发提交 `1f45c11` 的终端聚焦验证为 187 项通过，包含本地 HTTP/SSE 子进程和两条真实 POSIX PTY；双 Ctrl+C、plain 输入样式和命令状态同步增补后，输入/命令 16 项再次通过。以上是实现与验证入口，不代替最终全量结果。集成测试、审查及发布状态见 [progress.md](progress.md)，原始环境基线见 [baseline-validation.md](baseline-validation.md)。真实 Office 账号刷新和物理桌面依赖对应运行环境；本地 HTTP、stdio 与 driver fixture 只证明其各自控制路径。

首次开发推送前的范围增补通过 17 项真实 CLI 进程用例，其中 7 项使用 POSIX PTY：跨工作区新建及恢复、PR/issue 实际写草稿、插件安装后启停和 disposer、Skill 安装后显式调用及卸载恢复、选择器与输入排队、权限请求后草稿保留。纯本地回收/恢复/永久清理、已有 ID/前缀恢复以及无凭据扩展目录查询也由进程测试验证。`test_cli_commands.py` 的 17 项和 `test_cli_input.py` 的 10 项验证有界搜索、历史工具配对、权限确认、Windows 路径及输入提交与 prompt 结束同时发生的边界。

## 142 项参考命令逐项对照

参考状态中的“仅声明”均指指定版本，不推断其他分支或未来版本。规范名后括号列出参考 spec 的别名；Box 支持的别名以 Box 列和 [使用指南](../CLI_GUIDE.md) 为准。

### 基础信息与配置

| 序号 | Claw 规范命令（别名） | 参考实际状态 | Box-Agent 对应与边界 |
| ---: | --- | --- | --- |
| 1 | `/help` | 已实现 | `/help`：实际命令和快捷键。 |
| 2 | `/status` | 已实现 | `/status`：当前会话、设置、模型、工具及上下文状态。 |
| 3 | `/sandbox` | 已实现 | `/sandbox`、`/sandbox_status`：原生 Python sandbox 状态。 |
| 4 | `/config` | 已实现 | `/config` 是终端 `/settings` 的别名；provider YAML 仍使用 `box-agent config`。 |
| 5 | `/version` | 已实现 | `/version`：保留 Box Agent 原版本身份。 |
| 6 | `/info` | 已实现 | `/info`：当前会话状态，不伪造另一产品的构建信息。 |
| 7 | `/doctor` | 已实现 | `/doctor` 及 `box-agent doctor`：原生环境与连接诊断。 |
| 8 | `/setup` | 已实现 | `setup`、`/setup`：本机 Office 登录优先的真实配置向导。 |
| 9 | `/providers` | 已实现，Doctor 别名 | `/providers` 映射 `/model` 选择实际 provider/model profile；诊断使用 `/doctor`。 |
| 10 | `/workspace`（`/cwd`） | 已实现 REPL；帮助/resume 过滤 | `/workspace` 显示当前目录；`/workspace PATH` 关闭旧会话并在目标项目新建会话、重解析设置和权限；旧 ID 可恢复。 |
| 11 | `/project` | 仅声明，入口未实现 | `/workspace` 查看目录，`/init` 检测项目检查命令；无同名项目面板。 |
| 12 | `/env` | 仅声明，入口未实现 | 未新增环境变量展示命令。 |
| 13 | `/api-key` | 仅声明，入口未实现 | `setup` 与隐藏输入的 `login --token` 提供配置；不显示明文 key。 |
| 14 | `/reset` | 仅声明，入口未实现 | 未设一键配置清空命令。 |
| 15 | `/privacy-settings` | 仅声明，入口未实现 | 未设独立隐私设置面板。 |
| 16 | `/telemetry` | 仅声明，入口未实现 | 未新增遥测控制命令或遥测服务。 |
| 17 | `/notifications` | 仅声明，入口未实现 | 未新增通知设置命令。 |
| 18 | `/language` | 仅声明，入口未实现 | 未新增界面语言切换命令。 |
| 19 | `/terminal-setup` | 仅声明，入口未实现 | 使用 `setup` 配置 provider、`settings` 配置终端偏好；无同名命令。 |
| 20 | `/upgrade` | 仅声明，入口未实现 | 未设自更新命令；按本仓库安装方式更新。 |
| 21 | `/changelog` | 仅声明，入口未实现 | 未设独立变更日志命令。 |
| 22 | `/release-notes` | 仅声明，入口未实现 | 未设同名命令；文档任务可通过 `/docs` 发起。 |

### Agent、模型、权限与计划

| 序号 | Claw 规范命令（别名） | 参考实际状态 | Box-Agent 对应与边界 |
| ---: | --- | --- | --- |
| 23 | `/model` | 已实现 | `/model [ID [REVISION]]`：选择器或直接切换真实绑定。 |
| 24 | `/permissions` | 已实现 | `/permissions [default / plan / full]`；支持保存用户默认。 |
| 25 | `/tools` | 已实现 | `/tools`：当前会话可用工具及说明，含按需发现能力。 |
| 26 | `/agents` | 已实现 | `/agents` 和本地 `agents`：列出、查看、创建、导入、导出、保存默认主 Agent。 |
| 27 | `/agent` | 仅声明，入口未实现 | `/agent` 选择当前主 Agent；与参考声明的子 Agent 控制语义不同。 |
| 28 | `/profile` | 仅声明，入口未实现 | `/profile` 为主 Agent 的 `/agent` 别名；不是另一套登录账户 profile。 |
| 29 | `/effort` | 仅声明，入口未实现 | `/effort [值]`：依据模型实际目录/原生 provider 参数切换。 |
| 30 | `/reasoning` | 仅声明，入口未实现 | `/reasoning` 为 `/effort` 别名。 |
| 31 | `/fast` | 仅声明，入口未实现 | `/fast` 在 fast 与 standard 执行策略间切换；不冒充 provider effort。 |
| 32 | `/allowed-tools` | 仅声明，入口未实现 | 通过自定义 Agent 的 tools/MCP/skills 范围控制；无同名命令。 |
| 33 | `/max-tokens` | 仅声明，入口未实现 | 不提供同名命令；输出上限沿用原生模型/配置，输入预算由 `/context budget` 控制。 |
| 34 | `/temperature` | 仅声明，入口未实现 | 未设同名采样参数命令。 |
| 35 | `/system-prompt` | 仅声明，入口未实现 | 固定原生提示词不替换；自定义工作指令通过主 Agent 附加。 |
| 36 | `/plan` | 仅声明，入口未实现 | `/plan` 读持久计划；on/off 控制批准；TASK 发布计划并执行真实审批流程。 |
| 37 | `/approve`（`/yes`、`/y`） | 声明与 interactive-only 提示 | `/approve [附加要求]` 批准待处理计划并续跑；工具路径权限使用独立选择器。 |
| 38 | `/deny`（`/no`、`/n`） | 声明与 interactive-only 提示 | `/deny` 拒绝待处理计划；工具路径权限使用独立选择器。 |
| 39 | `/ultraplan` | 仅说明文本，未执行规划任务 | `/plan TASK` 和 `deep` 执行策略提供规划与验证；没有同名专用模式。 |
| 40 | `/advisor` | 仅声明，入口未实现 | 未设同名角色；可通过自定义主 Agent 定义工作职责。 |
| 41 | `/brief` | 仅声明，入口未实现 | 未设同名模式；工具显示可用 `/output-style compact`。 |

### 上下文、用量与持久会话

| 序号 | Claw 规范命令（别名） | 参考实际状态 | Box-Agent 对应与边界 |
| ---: | --- | --- | --- |
| 42 | `/compact` | 已实现 | `/compact [保留重点]`：原生摘要、持久化提交及策略恢复。 |
| 43 | `/clear` | 已实现 | `/clear` 保留固定 system；另有 `/clear_all` 关闭 Python sandbox。 |
| 44 | `/cost` | 已实现 | `/cost`：实际 usage；无价格目录时费用为 null。 |
| 45 | `/resume` | 已实现 | `/resume [ID]`：选择器、工作区最近会话及完整策略恢复。 |
| 46 | `/memory` | 已实现 | `/memory review`：原生本地记忆候选审阅；不等同于参考项目的说明文件浏览器。 |
| 47 | `/export` | 已实现 | `/export FILE [markdown / json]`：从有效日志导出。 |
| 48 | `/session` | 已实现；delete 永久删除会话文件 | `/session` 支持 list/new/use/rename/fork/rewind/export/exists/delete/trash（别名 deleted）/restore/purge；delete 移入回收区，purge 才永久清理。 |
| 49 | `/stats` | 已实现 | `/stats`：原生会话统计；详细上下文使用 `/context`。 |
| 50 | `/usage` | 仅声明，入口未实现 | `/usage`：真实 provider usage，不生成未知价格或缓存命中数据。 |
| 51 | `/rename` | 仅声明，入口未实现 | `/rename TITLE`：持久保存当前会话标题。 |
| 52 | `/context` | 仅声明，入口未实现 | `/context`：使用量、安全预算、自动开关、阈值与 token 预算。 |
| 53 | `/branch` | 仅声明，入口未实现 | `/branch [ID]` 是会话 Fork；不是 Git 分支创建命令。 |
| 54 | `/rewind` | 仅声明，入口未实现 | `/rewind [TURNS]`：追加历史修订并恢复会话状态，不回滚磁盘文件。 |
| 55 | `/undo` | 仅声明，入口未实现 | 不提供文件级撤销命令；`/rewind` 只回退对话。 |
| 56 | `/summary` | 仅声明，入口未实现 | `/summary` 为 `/compact` 别名。 |
| 57 | `/exit` | REPL 前置处理；resume 拒绝 | `/exit`、`/quit` 关闭并保存会话；Ctrl+C 支持取消和再次退出。 |
| 58 | `/tag` | 仅声明，入口未实现 | 未设会话标签命令。 |
| 59 | `/insights` | 仅声明，入口未实现 | 未设独立洞察命令。 |
| 60 | `/thinkback` | 仅声明，入口未实现 | 未实现上一轮内部思考回放命令。 |
| 61 | `/pin` | 仅声明，入口未实现 | 未设消息置顶命令；当前工作策略/状态的压缩恢复由运行时管理。 |
| 62 | `/unpin` | 仅声明，入口未实现 | 未设对应消息取消置顶命令。 |
| 63 | `/bookmarks` | 仅声明，入口未实现 | 未设会话书签命令。 |
| 64 | `/history` | 已实现 | `/history` 显示当前有效消息，输入历史另由 Ctrl+R 检索。 |
| 65 | `/tokens` | 已实现，Stats 别名 | `/tokens` 显示上下文估算及已报告 API token。 |
| 66 | `/cache` | 已实现，Stats 别名 | `/cache` 显示 provider 报告的缓存用量，无数据时不推断。 |
| 67 | `/budget` | 仅声明，入口未实现 | `/budget TOKENS` 设置当前输入预算；不是 API 费用/速率限制。 |
| 68 | `/rate-limit` | 仅声明，入口未实现 | 未设 API 速率限制配置命令。 |
| 69 | `/metrics` | 仅声明，入口未实现 | 使用 `/status`、`/usage` 和 `/context` 的实际数据；无独立指标面板。 |
| 70 | `/share` | 仅声明，入口未实现 | 未实现会话分享/上传服务。 |

### 终端输入、显示与媒体

| 序号 | Claw 规范命令（别名） | 参考实际状态 | Box-Agent 对应与边界 |
| ---: | --- | --- | --- |
| 71 | `/theme` | 仅声明，入口未实现 | `/theme auto / dark / light / plain`：当前终端主题；可经 settings 保存。 |
| 72 | `/vim` | 仅声明，入口未实现 | 未设独立命令；采用当前输入器默认编辑与历史按键。 |
| 73 | `/voice` | 仅声明，入口未实现 | 未实现语音输入模式。 |
| 74 | `/copy` | 仅声明，入口未实现 | 未接入系统剪贴板命令；终端选取复制由终端承担。 |
| 75 | `/feedback` | 仅声明，入口未实现 | 未实现反馈上传服务。 |
| 76 | `/files` | 仅声明，入口未实现 | `/files` 显示下一条输入的待发送附件；不是全部历史文件索引。 |
| 77 | `/color` | 仅声明，入口未实现 | `/color` 为 `/theme` 别名；NO_COLOR 去色。 |
| 78 | `/keybindings` | 仅声明，入口未实现 | `/keybindings` 显示当前已实现按键；不提供任意键位编辑器。 |
| 79 | `/output-style` | 仅声明，入口未实现 | `/output-style compact / verbose` 控制工具结果显示；不是任意输出格式转换。 |
| 80 | `/tool-details` | 仅声明，入口未实现 | `/tool-details`、Ctrl+O 展示真实完整工具输出。 |
| 81 | `/paste` | 仅声明，入口未实现 | 终端粘贴多行可用；无主动读取系统剪贴板的命令。 |
| 82 | `/screenshot` | 仅声明，入口未实现 | 没有同名截图命令；可用原生 Computer Use 工具或 `/image` 加入已有图像。 |
| 83 | `/image` | 仅声明，入口未实现 | `/image PATH`：实际文件图片附件，沿用原生模型能力和路径校验。 |
| 84 | `/desktop` | 仅声明，入口未实现 | 没有桌面应用启动器；Computer Use 使用独立 `/computer-use` 控制。 |
| 85 | `/ide` | 仅声明，入口未实现 | 未新增 IDE 启动器；原有 ACP 接口继续保留。 |
| 86 | `/listen` | 仅声明，入口未实现 | 未实现语音监听模式。 |
| 87 | `/speak` | 仅声明，入口未实现 | 未实现朗读回复命令。 |
| 88 | `/format` | 仅声明，入口未实现 | 无通用转换命令；无头支持 text/json/stream-json。 |
| 89 | `/stickers` | 仅声明，入口未实现 | 未实现贴纸功能。 |

### MCP、扩展与任务调度

| 序号 | Claw 规范命令（别名） | 参考实际状态 | Box-Agent 对应与边界 |
| ---: | --- | --- | --- |
| 90 | `/mcp` | 已实现，配置检查入口 | `/mcp`：状态、增删、启停、重连并更新当前工具目录。 |
| 91 | `/plugin`（`/plugins`、`/marketplace`） | 已实现本地/Git 包管理；非市场浏览 | `/plugin`、`/plugins` 管理 `box-plugin.json` 原生 Python 包：local/Git 安装、show/list、启停、更新、卸载和同 ID 重开激活；保留 cua/repl 配置。 |
| 92 | `/skills`（`/skill`） | 已实现本地安装、项目作用域及卸载 | `/skills` 支持 list/show/reload/install/uninstall/use；`--scope user` 或 `--scope project` 指定安装范围，只卸载本终端安装的受管副本并原生重载。 |
| 93 | `/hooks` | 仅声明，入口未实现 | `/hooks list / add MODULE.CLASS / remove MODULE.CLASS / reload`：实际加载并持久化 Python lifecycle hooks。 |
| 94 | `/tasks` | 仅声明，入口未实现 | `/tasks`：持久 Todo 列表、add/done/set；不是参考声明中的独立后台任务调度器。 |
| 95 | `/add-dir` | 仅声明，入口未实现 | 未设扩展目录命令；工作区和原生路径权限继续决定范围。 |
| 96 | `/cron` | 仅声明，入口未实现 | 未新增定时任务调度器。 |
| 97 | `/team` | 仅声明，入口未实现 | 未设团队管理面板；原生子 Agent 工具继续可用。 |
| 98 | `/parallel` | 仅声明，入口未实现 | 保留原生子 Agent 并发能力和主 Agent 分工策略；无同名调度面板。 |
| 99 | `/subagent` | 仅声明，入口未实现 | 未新增独立子 Agent 控制面板；原生子 Agent 工具继续可用。 |
| 100 | `/multi` | 仅声明，入口未实现 | 未设命令宏/串联语法。 |
| 101 | `/macro` | 仅声明，入口未实现 | 未设录制或回放命令宏。 |
| 102 | `/alias` | 仅声明，入口未实现 | 未设用户自定义命令别名管理器；内置兼容别名明确固定。 |
| 103 | `/stop` | 仅声明，入口未实现 | `/stop`、Esc、运行中 Ctrl+C：取消当前 run。 |
| 104 | `/retry` | 仅声明，入口未实现 | `/retry` 重用上一条任务与附件路径，再经原生输入校验。 |
| 105 | `/templates` | 仅声明，入口未实现 | 通过自定义 Agent 的继承/导入保存工作策略；无同名模板市场。 |

### 项目开发与 Git 工作流

| 序号 | Claw 规范命令（别名） | 参考实际状态 | Box-Agent 对应与边界 |
| ---: | --- | --- | --- |
| 106 | `/init` | 已实现 | `/init`、`box-agent init`：检测已声明检查命令，创建项目指导并保留现有文件。 |
| 107 | `/diff` | 已实现 | `/diff [git diff 参数]`：实际工作区差异。 |
| 108 | `/bughunter` | 仅说明文本，未执行调查任务 | 无同名命令；`/review` 提供代码问题调查工作流，范围由用户补充。 |
| 109 | `/commit` | 仅 Git 状态预检，不创建提交 | `/commit [要求]`：由 Agent 检查、验证并创建本地提交；不会仅因输入命令就声明完成。 |
| 110 | `/pr` | 仅说明文本，无模型/GitHub 调用 | `/pr [要求]` 进入真实 Agent 草稿任务，依据实际变更、模板和验证证据准备标题与 Markdown；默认不远端发布，没有固定草稿路径。 |
| 111 | `/issue` | 仅说明文本，无模型/GitHub 调用 | `/issue [问题]` 进入真实调查及 Markdown 草稿任务，包含复现、预期/实际行为和证据；默认不远端发布，没有固定草稿路径。 |
| 112 | `/review` | 仅声明，入口未实现 | `/review [范围]`：进入真实 Agent 审阅任务，不提前打印完成。 |
| 113 | `/security-review` | 仅声明，入口未实现 | `/security-review [范围]`：真实安全审阅工作流。 |
| 114 | `/test` | 仅声明，入口未实现 | `/test [要求]`：Agent 选择并执行项目相关测试，报告实际输出。 |
| 115 | `/lint` | 仅声明，入口未实现 | `/lint [要求]`：Agent 使用项目已配置 linter。 |
| 116 | `/build` | 仅声明，入口未实现 | `/build [要求]`：Agent 执行项目构建并报告产物/失败。 |
| 117 | `/run` | 仅声明，入口未实现 | 无直接同名命令；保留原生 shell/代码执行工具和权限流程。 |
| 118 | `/git` | 仅声明，入口未实现 | `/git status / diff / log / branch / show`：限定只读操作；写操作经实际 Agent 任务。 |
| 119 | `/stash` | 仅声明，入口未实现 | 未设同名命令；不自动改动 Git 暂存工作。 |
| 120 | `/blame` | 仅声明，入口未实现 | 未设同名命令。 |
| 121 | `/log` | 仅声明，入口未实现 | `/log` 是 Box-Agent 诊断日志；Git 历史使用 `/git log`。 |
| 122 | `/benchmark` | 仅声明，入口未实现 | 未设用户命令；离线 token fixture 的复现步骤见 benchmarks.md。 |
| 123 | `/migrate` | 仅声明，入口未实现 | 未新增数据迁移命令；原会话格式继续可读。 |
| 124 | `/explain` | 仅声明，入口未实现 | `/explain [范围]`：真实代码解释任务。 |
| 125 | `/refactor` | 仅声明，入口未实现 | `/refactor [目标]`：真实重构与验证任务。 |
| 126 | `/docs` | 仅声明，入口未实现 | `/docs [目标]`：真实文档编写任务。 |
| 127 | `/fix` | 仅声明，入口未实现 | `/fix [问题]`：真实调查、修改与验证任务。 |
| 128 | `/perf` | 仅声明，入口未实现 | 未设同名性能分析命令。 |
| 129 | `/chat` | 仅声明，入口未实现 | 普通输入即对话/任务；无独立模式切换命令。 |

### 导航、文件上下文与语言服务

| 序号 | Claw 规范命令（别名） | 参考实际状态 | Box-Agent 对应与边界 |
| ---: | --- | --- | --- |
| 130 | `/teleport` | 已实现只读 rg 路径/文本搜索，非编辑器跳转 | `/teleport PATTERN [--path DIR] [--include GLOB] [--limit N]` 使用原生有界 Glob/Grep；默认 20 条，范围 1–200，返回截断及继续查询提示；不请求模型或网络。 |
| 131 | `/debug-tool-call` | 已实现历史检查，不重放工具 | `/debug-tool-call` 从当前有效消息及日志查找最后调用、按 ID 配对结果；展示原参数、输出、成功/错误或缺失状态，不再次执行工具。 |
| 132 | `/search` | 仅声明，入口未实现 | 没有同名搜索面板；保留原生搜索工具，由实际 Agent 任务调用。 |
| 133 | `/focus` | 仅声明，入口未实现 | 用 `@path` 和附件指定上下文；无额外 focus 状态机。 |
| 134 | `/unfocus` | 仅声明，入口未实现 | `/detach` 清空待发送附件；不冒充历史上下文移除。 |
| 135 | `/web` | 仅声明，入口未实现 | 保留原生 web/MCP 能力；无同名命令。 |
| 136 | `/map` | 仅声明，入口未实现 | 未新增代码地图视图。 |
| 137 | `/symbols` | 仅声明，入口未实现 | 未新增符号浏览面板。 |
| 138 | `/references` | 仅声明，入口未实现 | 未新增符号引用面板。 |
| 139 | `/definition` | 仅声明，入口未实现 | 未新增符号跳转面板。 |
| 140 | `/hover` | 仅声明，入口未实现 | 未新增 LSP hover UI。 |
| 141 | `/diagnostics` | 仅声明，入口未实现 | 原生 `doctor` 用于运行环境诊断；未新增 LSP diagnostics 面板。 |
| 142 | `/autofix` | 仅声明，入口未实现 | 未新增自动 LSP 修复面板。 |

## Box-Agent 新增或保留的其他入口

以下入口不在上述 Claw 142 项规范名中，不能为了计数而漏掉或假称继承自参考版本：

| 入口 | 行为 |
| --- | --- |
| `/login`、`/logout`、`/auth`；本地 login/logout/auth | Office 默认共享登录、显式导入、隐藏 token 输入、原生刷新及解除绑定 |
| `/settings`；本地 settings | 实际终端偏好；`/config` 是交互别名，原 provider config 子命令继续独立 |
| `/continue`、`--continue` | 继续当前工作区最近会话 |
| `/attach`、`/detach` | 管理下一条输入的文件/图片引用 |
| `/computer-use`、`/cua` | 原生 Computer Use 状态、enable/disable/start/probe |
| `/queue`、`/steer` | 待执行输入队列和对当前 run 的显式消息注入 |
| `/clear_all` | 清理对话并关闭 Python sandbox |
| `/goal` | 保留原生持久 Goal 生命周期管理 |
| 本地 skills/plugins | 无 API 凭据的 Skill 与原生 Python 插件包管理 |
| `/sandbox_status` | 原生 Python sandbox 状态 |
| `-p`、`--output-format`、`--agent`、`--default-agent`、`--approve-plan` | 明确的无头输入、输出、Agent 默认与审批续跑 |

## 补齐后的实际范围与语义差异

这些行为沿用 Box-Agent 的会话、工具与插件协议，未复制参考项目的无执行说明。调用语法与 [CLI 使用指南](../CLI_GUIDE.md) 一致；具体服务接口分别见 [runtime.md](runtime.md) 和 [extensions.md](extensions.md)。

| 操作 | Box-Agent 实际行为与范围 |
| --- | --- |
| `/teleport PATTERN` | 在当前工作区使用原生有界 Glob/Grep；`--path`、`--include` 和 `--limit` 控制查询范围，结果保留继续查询提示。不是编辑器跳转。 |
| `/debug-tool-call` | 检查有效历史中最后一个调用与其同 ID 结果。没有调用或缺少结果会明确表示；不重放任何副作用。 |
| `/pr [要求]`、`/issue [问题]` | 创建真实 Agent 任务，要求依项目模板和命名习惯生成可审阅 Markdown 草稿并报告文件位置。命令本身不固定文件名，也不在 Agent 完成前声称已写出；默认不创建远端 PR/issue。 |
| `/workspace PATH`、`/resume ID` | 切到新工作区会关闭旧会话并建立新 ID，依据目标项目重新计算设置。恢复 ID 或唯一前缀时使用原会话的工作区；旧会话及日志保持可恢复。 |
| `/session exists ID`、`delete ID`、`trash`/`deleted`、`restore ID`、`purge ID` | exists 区分正常存在与已回收记录；delete 将非活动会话移入回收区，restore 恢复。交互 purge 先显示选择器，默认保留；本地 `box-agent sessions purge ID --yes` 才明确执行永久清理。`SessionService.info` 是内部服务接口，没有 `/session info` 命令。 |
| Skill 安装与卸载 | `/skills install SOURCE --scope user` 或 `--scope project` 安装本地目录/SKILL.md；卸载使用 `uninstall NAME` 与同一 scope。只删除明确登记的安装副本，保留原源、builtin 及手工目录，并使用原生 loader 刷新。 |
| Python 插件包生命周期 | `/plugins install SOURCE --scope user` 或 `--scope project`；Git 来源可加 `--ref REV`。show/list、enable/disable、update/uninstall 使用同一 scope。变更在原生 disposer 完成后关闭并以同一 Session ID 重开，实际更新描述符和能力。 |

插件 manifest 为 `box-plugin.json`，入口返回原生 `PluginDescriptor`。SOURCE 可以是本地快照目录、带 `git+` 前缀的本地 Git 路径或支持的 Git URL；只有显式 install/update 读取更新来源。不会自动执行 pip 或安装依赖。Claw 的插件包格式不能直接作为该 Python 包加载；Git 来源安装也不等于远程 marketplace 搜索或浏览。

参考代码的实际边界可直接从固定提交核对：[报告型命令与 Git 预检入口](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/rust/crates/rusty-claude-cli/src/main.rs#L9431)、[teleport 与最后调用检查](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/rust/crates/rusty-claude-cli/src/main.rs#L11672)、[会话永久删除](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/rust/crates/rusty-claude-cli/src/main.rs#L9628)、[插件源 materialization](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/rust/crates/plugins/src/lib.rs#L2216)。

## 身份、成本和界面取舍

固定 system prompt、原生版本/名称、客户端 headers 和已加载会话基础内容继续由 Box-Agent 实现负责。Claw/Codex/hybrid 名称选择的是本次编写的工作策略，附加到原生会话中，不替换客户端身份。用户选择模型、effort、工具范围及任务内容会自然改变请求内容，兼容性不等于对任意服务端检测方法的不可区分承诺。

终端采用实际可验证的 inline REPL、可搜索选择器和终端 scrollback。未把参考文档中尚属展望的全屏界面、系统剪贴板、语音、贴纸或远程 marketplace 写成已交付功能。Python PluginDescriptor 与 hook 格式仍为 Box-Agent 的原生协议。包管理操作执行真实安装、激活、disposer 和卸载；Claw 等项目的插件包格式不能直接作为 Box 原生 Python 包加载。

MiniMax 参考以真实 checkpoint 实现为准，保留共享前缀、按需工具发现和有界输出，并增加可控压缩及确定性的策略恢复。成本对比包含摘要请求和后续请求；[benchmarks.md](benchmarks.md) 中的合成 fixture 结果不代表普遍或实际账单节省比例。Codex/Claw 的工作方式参考不引入另一产品的固定身份提示词。
