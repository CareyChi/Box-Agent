# 终端交互设计

本文件规定终端 CLI 的可观察行为。命令表以 `box_agent/cli_commands.py` 的 `COMMANDS` 为准；新增、改名或删除命令按 AGENTS.md「功能范围」先改本文件并经用户确认。界面实现规则见 [dev-ui.md](dev-ui.md) §1。

## 1. 总则

- **对齐基准**：界面布局、样式、文案、按键、菜单、选择器、流式显示、工具与权限的呈现及操作逻辑与 Claude Code 完全一致。claw-code（`reference/claw-code`，提交号见 [dev-ui.md](dev-ui.md) X10）是主要的实现参考，与 Claude Code 不一致处以 Claude Code 为准。本文件逐项记录对齐后的行为；尚未逐项核对的部分以 Claude Code 为准，差距清单由 [dev-ui.md](dev-ui.md) X11 产出并转为 U 任务。Box-Agent 原有的界面不作为依据。
- 技术栈不变：Python 与 prompt_toolkit，按现有分层实现。
- 不对齐的只有 Box-Agent 的身份部分：名称 **Box Agent**、版本号、请求结构与提示词（[interfaces.md](interfaces.md) §1），以及 Claude Code 没有而本项目保留的功能（Office 登录、Python 沙箱、ACP）。
- 终端是共享会话层之上的适配层：执行、审批、持久化都走原生运行服务，终端只负责输入、显示与命令接线。
- 启动显示 **Box Agent** 名称、版本号、工作目录与逻辑会话 ID。主 Agent 与界面风格不改变 API 身份与固定提示词（[interfaces.md](interfaces.md) §1）。
- 命令只报告实际结果：未执行的操作不显示“已完成”，没有数据时显示 `null` 或缺失，不编造模型列表、价格与缓存收益。
- 切换模型、主 Agent、权限、工作区等先校验完整的目标状态再激活；校验或保存失败时当前状态与设置文件保持原值，不切换一半。

## 2. 启动与登录

- 新建配置默认使用 `provider: openai`、`api_base: https://xiaohuanxiong.com/api/web/llm/v2`，凭据直接引用本机 Office 登录文件（[data-model.md](data-model.md) §6）。本机已登录 Office 时无需再填写或复制令牌；用户显式配置的其他服务商保持原设置。
- 登录相关命令：

| 命令 | 行为 |
| --- | --- |
| `box-agent login` | 绑定本机现有 Office 登录 |
| `box-agent login --office-auth PATH` | 显式导入另一个登录文件 |
| `box-agent login --token` | 隐藏输入手动令牌，不进入命令行历史 |
| `box-agent auth`、`auth refresh` | 本地凭据状态（不代表远端已验证）、按原生流程刷新 |
| `box-agent logout` | 解除本 CLI 的绑定，保留 Office 的登录文件 |
| `box-agent setup` | 首项为本机 Office 登录，另可配置 Anthropic 或 OpenAI 兼容服务 |

- Office 登录文件不存在或已失效且无法刷新时，提示在 Office 中登录或在 `setup` 中选择其他服务商。
- 配置文件选择见 [data-model.md](data-model.md) §2。启动、`config`、`setup`、`doctor` 使用同一个选择结果；`--config PATH config --set …` 只改该文件。
- 交互 `/setup` 完成后，用向导实际保存的配置以同一会话 ID 重开。

## 3. 输入

| 输入或按键 | 行为 |
| --- | --- |
| Enter | 提交；运行中排入下一轮 |
| Ctrl+J、Alt+Enter | 插入换行 |
| 粘贴多行 | 保留多行，Enter 整体提交 |
| `/` | 在输入开头键入 `/` 即在输入框下方弹出命令联想菜单（命令名与说明），随输入实时筛选 |
| `@` | 弹出工作区文件联想菜单，随输入实时筛选 |
| ↑ / ↓（菜单打开时） | 在联想菜单中移动选中项 |
| Tab | 把选中项补全到输入中；无菜单时补全参数与路径 |
| Enter（菜单打开时） | 执行选中的命令 |
| ↑ / ↓（无菜单时）、Ctrl+R | 浏览、搜索持久化的输入历史 |
| Esc | 运行中取消本次运行；空闲时关闭补全或清空输入；选择器中取消 |
| Ctrl+C | 运行中首次取消，1.5 秒内再按保存并退出；空闲时先清空输入，输入为空则退出 |
| Ctrl+D | 输入为空时退出 |
| Ctrl+U / Ctrl+L | 清空输入 / 清屏 |
| Ctrl+O | 展开或折叠工具输出 |
| Ctrl+T | 显示任务列表 |
| Shift+Tab | 选择权限模式 |
| Alt+M / Alt+E / Alt+A | 模型 / effort / 主 Agent 选择器 |

- 选择器支持上下键、输入筛选、Enter 确认、Esc 取消。
- 运行中的普通输入按序排队，不当作权限回答，也不插入当前运行。改变运行中的任务用 `/steer 指令`（原生注入入口）；`/queue` 查看，`/queue remove N` 删除，`/queue clear` 清空；`/stop` 与 Esc 同一取消入口。
- 权限选择器打开时暂停队列输入并保留正在编辑的草稿；同一时刻只有一个组件读取 stdin。
- 文件与图片：`@path`（含空格用引号）引用工作区文件；`/attach`、`/image` 为下一条消息添加附件，`/files` 查看，`/detach` 清空。引用以原生 `resource_link` 传递，不把原文提前放入提示词；附件必须是工作区内的实际文件，图片能否发送取决于模型声明的图像能力。`/retry` 重用上一条请求及附件路径并重新校验。

## 4. 显示

- 状态栏显示当前主 Agent、模型、effort、权限、上下文占用、队列长度与当前活动。
- Markdown 按完整行流式显示，代码块语法高亮；工具结果默认显示前三行，`/tool-details`、`/output-style` 或 Ctrl+O 切换完整输出。
- 主题 `auto`、`dark`、`light`、`plain`（`/theme`、`--theme`）。`NO_COLOR` 关闭颜色但保留光标交互；输出重定向或 `TERM=dumb` 时不输出颜色转义。
- 计划显示真实步骤与验证项；只有一段普通回复不算计划执行完成。

## 5. 会话与运行控制

### 5.1 主 Agent

- 内置 `original`（原版工作指令）、`clawcode`（别名 `claudecode`）、`codex`、`hybrid`；无显式选择、默认值或会话设置时用 `hybrid`。
- 自定义定义放在 `<home>/agents/` 或工作区 `.box-agent/agents/`（JSON、YAML 或带 YAML 前言的 Markdown），支持 `instructions`、`model`、`effort`、`permission_mode`、`tools`、`mcp_servers`、`skills`、`execution_profile`、`auto_compact`、`compact_threshold`、`extends`。项目级同名优先；内置名与别名不可覆盖，用 `extends` 派生。
- 工具、MCP 与 Skill 限制进入实际执行路径，包括显式 Skill 调用。恢复会话使用会话保存的定义快照。
- `--agent` 只作用于本次会话；`--default-agent` 保存用户默认，单独使用时离线保存后退出，与 `-p`、`--task` 联用时先保存再执行。

### 5.2 设置

- 优先级：本次命令行 → 恢复的会话 → 项目设置 → 用户设置 → 主 Agent 默认值 → 内置默认值。存放位置见 [data-model.md](data-model.md) §1。
- `settings show|get|set KEY VALUE [--project]`（交互 `/settings`，别名 `/config`）。项目范围不能保存 `full` 权限。`set model null` 清除该范围的模型覆盖后按优先级重新解析，并以同一会话 ID 重开；`null` 与空字符串含义不同。
- `config` 子命令管理服务商 YAML；`settings` 管理终端偏好。`settings`、`agents`、`sessions`、`skills`、`plugins`、`init` 无需凭据即可使用。

### 5.3 模型、effort、权限、计划与执行策略

- `/model`（别名 `/providers`）列出配置与模型档案中的模型；`/model ID [REVISION]` 或 `--model`、`--model-profile` 选择路由。同名模型保留所选档案；没有目录声明时不编造可用列表。`--model-profile` 不存在或与 `--model` 不匹配时，在 API 校验与任务请求前报错。
- `/effort`（别名 `/reasoning`）只列当前模型实际可控的选项；切换到不支持原 effort 的模型时清除旧值并显示实际结果；明确传入不支持的 `--effort` 报错。
- 权限模式：`default` 沿用工作区权限与审批；`full` 启用完全文件与命令权限；`plan` 先发布结构化计划，停在批准点。`/permissions default full` 同时切换当前会话并保存用户默认。切换权限同步文件工具、输入校验与 GUI 工作进程。
- `/plan` 读取计划，`/plan on|off` 控制计划批准，`/approve` 以原生请求与计划 ID 继续，`/deny` 拒绝。无头计划批准分两次调用：首次返回退出码 2 与 `pending_plan_approval`，第二次 `--resume SESSION_ID --approve-plan`；没有待批准计划时不伪造批准。
- `--execution-profile fast|standard|deep` 与 effort 无关：`fast` 限制可选研究 Skill，`standard` 恢复，`deep` 增加深入调查与验证的工作策略；`/fast` 在 `fast` 与 `standard` 间切换。

### 5.4 上下文与会话

- `/context`（`auto on|off`、`threshold`、`budget`）、`/compact [重点说明]`（别名 `/summary`）、`/budget`、`/tokens`、`/usage`、`/cost`、`/cache`。关闭自动压缩后超出安全预算时明确阻止请求，不静默截断。手动压缩保留固定系统内容、工具调用配对、Goal、Plan、Todo、最新用户消息与当前 Agent 策略。token 预算不扩大模型声明的上下文窗口。用量只显示服务商实际报告的数据。
- 恢复：`--continue`、`--resume [ID 或唯一前缀]`、`/resume`、`/continue`；未知或不唯一的前缀报错；恢复时传入不匹配的工作区报错。`--session-id ID` 显式新建。
- `/session new|use|rename|fork|rewind|export`、`/rename`、`/branch [NEW_ID]`、`/rewind [TURNS]`、`/export FILE [markdown|json]`。切换先关闭旧会话再打开新会话；回退只回退会话记录与 Agent 状态，不回滚工作区文件。
- `/clear` 清空对话，`/clear_all` 同时关闭 Python 沙箱；两者保留固定系统内容并恢复当前 Agent 快照。
- `/workspace PATH` 在目标目录建立新会话并重新解析该项目的设置，旧会话保留。
- 回收：`/session exists|delete|trash|restore|purge ID`，离线为 `box-agent sessions …`。当前会话或被其他进程写入中的会话不能删除；恢复冲突时不覆盖；`purge` 交互中显示标题、ID、轮数并等待确认，离线须加 `--yes`。回收副本存在时同 ID 须先恢复。
- 同会话同目录的重开（Hook、Skill、插件、配置变更引起）保留已接受的队列、待发附件、未提交草稿与重试缓存，队列按原顺序消费一次；这些待发状态只在当前进程内交接。显式新建、分叉、恢复其他会话或切换工作区时清空，并显示清空的数量。

## 6. 斜杠命令与管理子命令

- 斜杠命令全集见 `cli_commands.py` 的 `COMMANDS`，按用途分为：会话状态（`/help`、`/status`、`/info`、`/version`、`/stats`、`/history`、`/log`、`/doctor`、`/keybindings`）；模型与 Agent（§5.1–5.3）；上下文与会话（§5.4）；扩展（下表）；项目工作流（§6.2）；运行控制（`/stop`、`/steer`、`/queue`、`/retry`、`/exit`、`/quit`）；沙箱（`/sandbox`、`/sandbox_status`）；记忆与目标（`/memory review`、`/goal`）。
- 管理子命令：`setup`、`config`、`doctor`、`log`、`goal`、`install-cua`、`init`、`agents`、`settings`、`sessions`、`plugins`、`skills`、`login`、`logout`、`auth`。离线子命令与对应斜杠命令语法一致。

### 6.1 扩展

| 命令 | 行为 |
| --- | --- |
| `/mcp status|add NAME JSON|remove|enable|disable|reconnect NAME` | 保存用户级 MCP 配置，并经原生连接、发现与重连流程更新当前会话 |
| `/computer-use status|enable|disable|start|probe`（别名 `/cua`） | `status` 区分 disabled、not_probed、ready、unavailable；其余做真实准备或探测 |
| `/skills list|show|reload|install DIR|uninstall NAME|use NAME [TASK]`，`--scope user|project` | 读取原生 Skill 目录；安装校验后复制，遵守内置名保留；`/NAME TASK` 等同 `use` |
| `/hooks list|add MODULE.CLASS|remove MODULE.CLASS|reload` | 变更在当前运行结束后处理：保存失败时保留原会话；成功后关闭旧会话并同 ID 重开装配 |
| `/plugins list|show|install SOURCE [--ref]|enable|disable|update|uninstall NAME`，`configure cua|repl JSON` | 插件包生命周期（[interfaces.md](interfaces.md) §6）；本地目录为快照，Git 来源可更新；修改后先执行旧插件的 disposer 再同 ID 重开 |

- 只支持 Box-Agent 原生插件与 Hook 格式，不加载其他产品的插件或市场包。
- 首个任务前完成预配置 MCP 的后台发现；切换主 Agent 时已连接的 MCP 工具按新限制保留或隐藏。

### 6.2 项目工作流

- `/init`（`box-agent init`）创建 `.box-agent/settings.json` 与 `AGENTS.md`，从项目已声明的脚本中列出检查命令，保留已有文件。
- `/tasks`（`add TEXT`、`done ID`、`set JSON`）使用 Todo 工具与持久日志；`/diff` 与只读 `/git` 显示实际仓库输出。
- `/review`、`/security-review`、`/commit`、`/test`、`/lint`、`/build`、`/explain`、`/fix`、`/refactor`、`/docs`、`/pr`、`/issue` 以固定目标文本（`cli_commands.py` 的 `WORKFLOWS`）创建用户任务，经原生运行服务执行。`/pr`、`/issue` 只在工作区写 Markdown 草稿，不创建远端对象；`/commit` 不推送。
- 不调用模型的本地命令：`/teleport QUERY [--path] [--include] [--limit 1–200]`（ripgrep 搜索工作区，路径与内容结果各默认 20 条，截断明确显示）；`/debug-tool-call`（显示最近一次有效工具调用及按 ID 匹配的结果，缺结果显示 `missing`，缺状态回执显示 `recorded`，不重放工具）。

## 7. 无头模式

输出格式、结果字段与退出码见 [interfaces.md](interfaces.md) §3。常用运行参数与交互设置使用同一生效路径：`--agent`、`--model`、`--model-profile`、`--effort`、`--permission-mode`、`--execution-profile`、`--auto-compact`/`--no-auto-compact`、`--compact-threshold`、`--token-budget`、`--attach`（可重复）、`--resume`、`--continue`、`--approve-plan`。

## 8. 输出文字规则

- 界面只显示状态、结果、错误与必要的操作选项；不写说明文字、教程、开发过程描述与营销用语。
- 错误给出原因与可执行的下一步（命令或设置项），不堆栈、不显示凭据。
- 文案、符号、颜色、动效与提示语与 Claude Code 一致；用户内容按原样显示。不添加 Claude Code 没有的装饰与提示。
- 颜色只用 [dev-ui.md](dev-ui.md) §1.2 规定的样式定义。

## 9. 验收方式

- 交互行为用伪终端实测（[dev-ui.md](dev-ui.md) §1.3）：POSIX 上用 PTY 进程测试，Windows 上用相同输入逻辑的 pipe-input 测试。
- 进程级测试用回环地址上的模拟 SSE 服务驱动真实 CLI；MCP 用本地 HTTP 与真实 stdio 服务。
- 相关测试：`tests/test_cli_*.py`、`tests/test_terminal_*.py`。
- 真实 Office 账户刷新、物理桌面的 Computer Use 需要对应环境，测试替身不代表已完成外部联调（[pending.md](pending.md)）。
