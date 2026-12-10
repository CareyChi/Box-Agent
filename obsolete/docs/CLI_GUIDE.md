# Box Agent 终端使用指南

## 启动与本机小浣熊登录

在本仓库工作目录使用源码安装后的入口：

```bash
uv sync --extra dev --frozen
uv run box-agent
```

新建配置默认使用 `provider: openai`、`api_base: https://xiaohuanxiong.com/api/web/llm/v2`，鉴权直接读取 `%USERPROFILE%\.office-raccoon\agent\config\auth.json`。macOS/Linux 使用 `~/.office-raccoon/agent/config/auth.json`。已经在本机 Office 小浣熊登录时，不需要再填写这三项，也不需要复制 token。已有用户显式配置的其他 provider 保持其设置。

```bash
box-agent login             # 绑定本机现有 Office 登录
box-agent auth              # 本地凭据状态，不代表远端已验证
box-agent auth refresh      # 使用原生 refresh 流程
box-agent setup             # 第一项为本机小浣熊；另有 Anthropic/OpenAI 兼容配置
box-agent logout            # 解除本 CLI 绑定，保留 Office 的源登录文件
```

Office 文件不存在或登录已失效且无法刷新时，先在 Office 小浣熊登录，或者在 `setup` 中选择其他 API 提供商。显式导入另一个文件使用 `box-agent login --office-auth PATH`；手动 token 使用 `box-agent login --token` 的隐藏输入，避免把凭据写入命令行历史。

显式 `--config PATH` 的优先级最高。未指定时，CLI 使用已有的独立终端配置（如登录流程生成的 `terminal-config.yaml`），否则使用原默认配置。设置了 `BOX_AGENT_HOME` 时，provider 配置文件仍须位于该 profile 目录内；Office 凭据是允许从外部读取的输入，不受此配置文件位置限制。

启动、`config`、`setup`、`doctor` 使用同一个配置选择结果。交互 `/doctor` 检查当前会话选中的文件；例如 `box-agent --config custom.yaml config --set model MODEL` 只更新 `custom.yaml`，不会改写旁边的默认文件或独立终端绑定。

交互 `/setup` 完成后，用向导实际保存的配置重开同一会话。普通 provider 继续使用明确选中的文件；Office 登录为了保护原 Office 配置而生成独立 `terminal-config.yaml` 时，重开使用这个返回的目标，不重新发现并选择其他相邻配置。

## 输入、显示与运行控制

启动后仍显示 **Box Agent** 名字、原版本号、工作目录和逻辑会话 ID。新的输入区、紧凑工具输出和选择器属于终端适配层，固定系统提示词和服务端身份字段沿用 Box-Agent。

| 输入或按键 | 实际行为 |
| --- | --- |
| Enter | 提交输入；Agent 运行时排入下一轮 |
| Ctrl+J、Alt+Enter | 在当前输入中插入换行 |
| 粘贴多行文本 | 保留多行，按 Enter 后整体提交 |
| Tab | 补全斜杠命令、可选参数和 `@file` 路径 |
| ↑ / ↓、Ctrl+R | 浏览和搜索持久化输入历史 |
| Esc | 运行时取消当前 run；空闲时关闭补全或清空输入；选择器中取消选择 |
| Ctrl+C | 运行时第一次取消；1.5 秒内再次按下则保存并退出；空闲时先清空有内容的输入，空输入时退出 |
| Ctrl+D | 空输入时退出 |
| Ctrl+U / Ctrl+L | 清空输入 / 清理可见屏幕 |
| Ctrl+O | 展开或折叠工具输出，展开时可查看最近一次完整结果 |
| Ctrl+T | 显示任务列表 |
| Shift+Tab | 选择权限模式 |
| Alt+M / Alt+E / Alt+A | 模型 / effort / 主会话 Agent 选择器 |

选择器支持上下键、直接输入筛选、Enter 确认和 Esc 取消。状态栏显示当前 Agent、模型、effort、权限、上下文占用、队列长度和当前活动。Markdown 按完整行流式显示；代码块使用 Pygments 高亮；工具结果默认显示前三行，详细模式显示完整内容。`NO_COLOR` 关闭颜色而保留 TTY 的光标交互。重定向输出和 `TERM=dumb` 不带颜色转义。

运行中的普通输入按顺序排队，不会变成错误的权限回答，也不会静默插入当前任务。需要改变正在执行的任务时，输入 `/steer 新指令`，由原生 run handle 的消息注入入口处理。`/queue` 查看队列，`/queue remove 1` 删除一条，`/queue clear` 清空。`/stop` 与 Esc 使用同一取消入口。权限选择器暂停队列输入，并保留正在编辑的草稿；同一时刻只有一个组件读取 stdin。

Hook、Skill、插件或配置操作在同一会话 ID、同一工作目录重开时，保留已接受的后续队列、待发附件、未提交草稿和 `/retry` 的上一条请求及附件路径；切换配置文件也遵循这一规则。队列按原顺序消费一次。重开先结束旧输入区的读取，边界上已提交的输入继续分派，尚未提交的文字保留为草稿。尚未开始的任务不写入会话历史；这些待发状态只在当前进程内交接，退出后不会恢复。

显式 `/session new`、`/branch`、恢复另一个会话或切换工作目录时，清空原会话的队列、待发附件、草稿和重试缓存，并显示清空的队列、附件数量。旧工作目录的资源不会自动带入新目标；需要的文件须在目标会话重新选择。

## 文件与图片

```text
解释 @src/main.py
对比 @"path with spaces/a.py" @src/b.py
/attach docs/design.md
/image screenshots/error.png
/files
/detach
```

引用使用 Box-Agent 原生 `UserInput` 的 `resource_link`，没有把大文件原文提前塞入提示词。会话层继续负责路径权限、内容版本和图像能力验证。附件必须是当前工作目录内的实际文件；图片是否可送给模型取决于所选模型声明的图像能力。`/attach` 和 `/image` 为下一条消息添加附件，`/retry` 会重用上一条请求的附件路径并重新经过原生校验。

## 主会话 Agent 与默认设置

没有显式选择、已保存默认值或会话设置时，新终端默认使用 `hybrid`。四个内置 profile：

| 名称 | 工作方式 |
| --- | --- |
| `original` | 原版 Box-Agent 工作指令，不追加新的 profile 策略 |
| `clawcode`（别名 `claudecode`） | 先读取项目指导、维护可执行计划、准确编辑和验证 |
| `codex` | 自主推进、定向检索、独立读取批处理、聚焦变更和验证证据 |
| `hybrid` | 综合上述策略，强调有界工具输出、上下文复用和明确的并行任务边界 |

这些是运行于 Box-Agent 原生能力之上的工作策略，不是替换 API 身份的其他官方客户端。`/agent` 切换当前主会话；子智能体仍由原生工具管理。

Agent 同时指定模型、effort、权限和执行策略时，先验证完整模型候选与原生权限条件，再保存、激活。权限环境拒绝切换时，当前模型、effort、Agent、权限、会话记录和设置文件保持原值；例如需要 REPL 沙箱而本机不可用时，不会先切换一半配置。

启动或恢复会话同样先完成模型/revision、effort、权限及启用时的 API 验证，再保存本次 Agent 和执行策略。启动被拒绝且任务尚未开始时，原会话继续保留此前的 Agent 快照、工作指令和选择；原生日志的恢复生命周期事件仍正常记录。任务实际开始后的失败保留该任务的记录和已选策略。显式 `--default-agent` 仍按下述规则先保存用户默认值。

```bash
box-agent --agent original
box-agent --agent codex -p "修复测试并验证"
box-agent --default-agent hybrid
box-agent agents list
box-agent agents create my-agent instructions.md
box-agent agents import agent.yaml
box-agent agents export my-agent exported-agent.json
box-agent agents default my-agent
```

单独执行 `--default-agent NAME` 会离线保存后退出，既不要求终端交互，也不要求 API 凭据。与 `-p` 或 `--task` 联用时，先保存默认值再执行任务；`--agent NAME` 只选择本次会话，不更改用户默认。

交互中可以使用 `/agents list|show NAME|create NAME FILE|import FILE|export NAME FILE|default NAME`。自定义定义支持 `instructions`、`model`、`effort`、`permission_mode`、`tools`、`mcp_servers`、`skills`、`execution_profile`、`auto_compact`、`compact_threshold` 和 `extends`。完整结构见 [运行时说明](development/runtime.md)。工具、MCP 和 Skill 限制会进入实际执行路径，包括显式 Skill 调用。

例如保存 `project-engineer.yaml` 后执行 `box-agent agents import project-engineer.yaml`：

```yaml
name: project-engineer
extends: hybrid
description: 当前项目的开发与验证策略
instructions: |
  先读取当前项目的指导和相关代码。
  完成修改后运行项目已有的相关验证，并报告实际结果。
execution_profile: deep
auto_compact: true
compact_threshold: 0.85
```

也可直接将 JSON、YAML 或带 YAML frontmatter 的 Markdown 放入用户状态目录的 `agents/` 或项目的 `.box-agent/agents/`。项目级同名自定义定义优先；内置四个名字和 `claudecode` 别名不可覆盖，使用 `extends` 派生新名字。

优先级为：本次命令行 > 恢复会话 > 项目设置 > 用户设置 > 所选 profile 默认值 > 内置默认值。用户设置在 `config/cli-settings.json`，项目设置在 `.box-agent/settings.json`。恢复时使用会话保存的完整 Agent 定义快照，避免同名定义后来修改或删除而静默改变历史会话行为。

```bash
box-agent settings show
box-agent settings set agent hybrid
box-agent settings set auto_compact true
box-agent settings set compact_threshold 0.8
box-agent settings set token_budget 60000
box-agent settings set theme dark --project
```

交互对应 `/settings`（`/config` 为别名）、`/settings get KEY`、`/settings set KEY VALUE [--project]`。这些持久化命令以及 `agents`、`sessions`、`skills`、`plugins`、`init` 都可在没有 API key 时使用。`config` 命令行子命令仍管理原 provider YAML；`settings` 管理新增终端偏好。

设置先校验合法键、值和保存范围，再完成持久化并激活。项目范围不能保存 full 权限；该请求被拒绝或磁盘保存失败时，当前权限和会话记录保持原值。模型及 provider revision 的持久化使用原生切换结果，同时保存实际 model、revision 和可用 effort；不支持的旧 effort 会清除。

`/settings set model null` 清除用户范围的显式模型覆盖；加 `--project` 则清除项目范围的覆盖。命令释放当前会话的模型选择并按上述优先级重新解析其余项目、用户和 Agent 默认值，再以同一会话 ID 重开，保留历史。没有其他模型默认时使用选中 provider YAML 的模型。继承模型支持当前 effort 时保留，不支持时使用该提供商默认；明确传入的不支持 `--effort` 仍报错。`null` 与空字符串不同：空字符串只用于支持网关默认模型的提供商。

## 模型、effort、权限与计划

`/model`（`/providers` 为别名）显示真实配置与原生 model profile 目录中的模型。`/model MODEL [PROFILE_REVISION]` 或启动参数 `--model MODEL --model-profile REVISION` 选择相应 provider。选择器即使遇到两个提供商使用同一个模型名，也保留所选 profile revision；恢复会话会使用同一路由。没有目录声明时，不编造远端可用模型列表。

单独使用 `--model-profile REVISION` 会采用该 revision 声明的默认模型和路由。若同时提供 `--model MODEL`，模型须在该 profile 的声明中；revision 不存在或模型不匹配时，在 API 验证和任务请求之前报错。

`/effort` 显示该模型真正可控的选项。小浣熊使用目录声明的 `off`、`level_1` 至 `level_5` 子集；其他 provider 使用原生支持的 effort。选择 `default` 恢复 provider 默认。切换到不支持原 effort 的模型时，清除旧值并显示实际结果。

无头恢复时明确修改 `--model` 或 `--model-profile` 也遵循同一规则：支持继承 effort 则保留，不支持则清除并保存实际状态，之后恢复沿用该结果。本次明确提供的不支持 `--effort` 仍拒绝；没有实际改变模型或路由时，也不会掩盖已有配置中的非法 effort。

```text
/permissions
/permissions full
/permissions default full
/permissions default default
/plan 检查现有实现并给出改造计划
/approve
/deny
```

`default` 沿用工作目录权限和审批；`full` 启用原生 `full_access` 文件与命令权限策略；`plan` 要求先发布结构化计划并停在批准点。`/permissions default full` 同时切换当前会话并保存用户级默认，等价于 `box-agent settings set permission_mode full` 后启动。项目设置不能自动打开 full。切换权限同步原生文件工具、输入校验和 GUI worker；已有 worker 必要时关闭后重建。

`/plan` 读取当前计划，`/plan on`、`/plan off` 控制计划批准。`/approve` 带原生 request/plan ID 继续执行；`/deny` 拒绝当前计划。计划显示真实步骤和验证项，不把只生成一段普通回复当作执行完成。`--force-plan-start` 保留原来仅要求先发布计划的含义。

无头计划批准分成两次调用，第二次明确使用第一次结果里的 `session_id`：

```bash
box-agent --permission-mode plan -p "为当前修改制定执行计划" --output-format json
box-agent --resume SESSION_ID --approve-plan -p "执行已批准的计划" --output-format json
```

第一步出现待批准计划时返回退出码 `2`，`task_status` 为 `waiting_for_user`，并给出 `pending_plan_approval`。原生 `status` 仍描述这一轮运行的协议状态，不能用它单独判断整个任务是否完成。`--approve-plan` 会带回已保存的原生 request/plan ID；没有待批准计划时不会伪造批准。

持久完全权限也可不启动会话直接设置：

```bash
box-agent settings set permission_mode full
box-agent settings set permission_mode default
```


`--execution-profile fast|standard|deep` 与模型 effort 分开。`fast` 使用原生可选研究 Skill 限制；`standard` 恢复原集合；`deep` 增加深入调查与验证的工作策略，不声称改变 provider 推理等级。`/fast` 在 fast 与 standard 间切换。

## 上下文、usage 与会话

```text
/context
/context auto off
/context auto on
/context threshold 0.8
/context budget 60000
/compact 保留目标、已修改文件、失败尝试和待验证事项
/tokens
/usage
/cache
```

自动压缩通过原生 compaction engine 生效；关闭后超出安全预算会明确阻止请求，不会偷偷截断继续发送。手动压缩使用原生摘要和 SessionLog 提交，保留固定 system、工具调用配对、Goal/Plan/Todo、最新用户消息及当前 Agent 策略。阈值按有效输入预算的比例计算；token budget 不会扩大模型已声明的上下文窗口。

`/usage`、`/cache` 和 `/cost` 显示 provider 实际报告的 token 数据。没有价格目录时费用为 `null`，没有真实缓存命中数据时不编造缓存收益。可复现的成本对比和限制见 [benchmarks.md](development/benchmarks.md)。

```bash
box-agent --continue
box-agent --resume SESSION_ID
box-agent --resume SESSION_ID -p "继续刚才的任务"
box-agent sessions list
box-agent sessions export SESSION_ID transcript.md
```

交互中 `/resume` 打开选择器；`/session new` 新建；`/rename 标题` 重命名；`/branch [NEW_ID]` Fork；`/rewind [TURNS]` 回退会话；`/export FILE [markdown|json]` 导出。切换先关闭旧会话，再打开新会话，不保留两个 writer。Rewind 只回退会话记录与相关 Agent 状态，不回滚已经写入的工作目录文件。`/clear` 清空对话，`/clear_all` 还关闭 Python sandbox；两者保留固定 system 内容，并恢复当前 Agent 完整快照及 execution 策略的工作指令，使下一轮和同 ID 恢复继续采用当前选择。

`/workspace PATH` 验证目标目录和项目设置后，关闭当前会话与插件 runtime，在目标目录建立新的会话 ID，并重新解析该项目的 Agent、权限和上下文设置。旧会话保留，不把旧消息复制进新工作区。`/resume ID` 可从其他工作区恢复原会话及其原目录。启动 `--resume ID_OR_PREFIX` 只恢复已有会话，未知或不唯一的前缀明确报错；`--session-id ID` 保留显式新建 ID 的用法。恢复时显式传入不匹配的 `--workspace` 会报错，避免把原会话的工具绑定到另一个目录。

会话回收与恢复使用真实日志目录，并保留附件与 Skill 资源：

```text
/session exists SESSION_ID
/session delete SESSION_ID
/session trash
/session restore SESSION_ID
/session purge SESSION_ID
```

`delete` 将已关闭会话移入会话根目录内的回收目录；当前会话或被其他进程持有 writer 的会话不能删除。`restore` 保留原 ID 和原始日志内容，冲突时不覆盖。`purge` 永久清除回收会话，交互中显示具体标题、ID、轮数并等待选择；离线命令必须显式提供 `box-agent sessions purge SESSION_ID --yes`。其他离线操作使用相同的 `sessions exists|delete|trash|restore` 语法，不需要 API 凭据。

回收副本仍存在时，相同 ID 必须先恢复；永久清理后可用 `--session-id ID` 建立独立的新历史。重建保留原生 writer 锁槽位及互斥，不删除锁 inode，也不会把其他无日志或含未知文件的目录当作可复用会话。

## MCP、computer use、Skills、Hooks 与插件

```text
/mcp status
/mcp add local-service {"command":"python","args":["server.py"]}
/mcp reconnect local-service
/mcp disable local-service
/mcp enable local-service
/mcp remove local-service
/computer-use status
/computer-use enable
/computer-use probe
```

MCP 操作保存配置并使用原生连接、工具发现和重连流程更新当前会话。Computer use 的 `enable/start/probe` 进行真实准备或探测，`status` 区分 disabled、not_probed、ready 和 unavailable。需要独立安装的可信 CuaDriver、所需系统权限和可访问的桌面；原生 app interface 需要 macOS，driver interface 按平台与驱动支持情况工作。开发测试使用真实本地 stdio MCP 服务和驱动协议 fixture 验证连接及控制路径；真实 Office 账号刷新和物理 macOS/Windows 桌面操作需要对应运行环境，测试 fixture 不代表已经完成这些外部联调。

预配置的 MCP 在首个任务前完成后台发现；eager 模式将当前完整工具集合纳入 Agent 的工具范围。随后切换 Agent 时，仍连接的 MCP 工具按新 Agent 的限制保留或隐藏，后续任务不会因没有新的加载结果而清空工具。deferred 模式继续通过发现目录按需使用工具。

| 命令 | 实际操作 |
| --- | --- |
| `/skills list`、`show NAME [--scope user\|project]` | 读取原生 Skill 目录及完整说明 |
| `/skills reload` | 重新加载实际目录 |
| `/skills install DIRECTORY [--scope user\|project]`、`uninstall NAME [--scope user\|project]` | 校验并安装本地 Skill，或卸载对应范围的安装副本；遵守内置名称保留规则 |
| `/skills use NAME [TASK]` 或 `/NAME TASK` | 通过显式 Skill 选择进入真实 run |
| `/hooks list`、`add MODULE.CLASS`、`remove MODULE.CLASS`、`reload` | 查看实际 Hook；变更验证并保存 YAML 后，同 ID 重开并通过原生装配加载配置及插件 Hook；reload 重新导入配置模块 |
| `/plugins list`、`show NAME [--scope user\|project]` | 显示原生插件与已安装包、启用状态、来源和实际 revision |
| `/plugins install SOURCE [--scope user\|project] [--ref REF]` | 安装明确选择的本地目录或 Git 包，默认启用 |
| `/plugins enable NAME`、`disable NAME`、`update NAME`、`uninstall NAME` | 对安装记录执行实际生命周期操作；支持 `--scope`，Git 更新可指定 `--ref` |
| `/plugins configure cua JSON`、`configure repl JSON` | 校验并保存对应插件配置，关闭后恢复同一会话以实际激活 |

插件安装支持 Box-Agent 原生 Python `PluginDescriptor` 包。最小目录包含 `box-plugin.json` 和其 entrypoint 文件，例如：

```json
{"manifestVersion":1,"name":"example.echo","version":"1.0.0","entrypoint":"plugin.py:descriptors"}
```

`descriptors()` 返回原生描述符元组；ID 使用包名或包名下的命名空间。安装副本和批准记录由 Box-Agent 状态目录管理；项目范围通过工作目录绑定安装记录，不因在项目中出现一个 Python manifest 就自动执行。普通目录作为本地快照，`git+PATH` 或服务支持的 Git URL 作为可更新 Git 来源。相对来源路径以当前工作区为起点。`plugins` 离线子命令与斜杠命令语法相同；Skill 的离线入口为 `box-agent skills`。完整 Tool/Hook 包示例和生命周期见 [扩展开发说明](development/extensions.md)。

原生插件目录在启动时固定。交互修改插件后，先执行旧插件 disposer 并关闭旧会话/runtime，再恢复同一会话 ID 激活新目录；卸载时不会先删除 disposer 仍需使用的安装文件。Skill 的用户与项目安装、卸载、reload 也通过同 ID 重开刷新，其历史会话内容保留。禁用的 Skill 功能不会因安装命令被自动打开。

Python hooks 和插件协议保留原生格式。Claw 的 JavaScript 插件或 marketplace 包不能直接当作 Python 描述符加载；本版本提供的是实际的 Box-Agent 原生包生命周期，不宣称跨项目包格式兼容或远程市场检索服务。

Hook 变更在当前任务结束后处理。配置保存失败时，活动会话及其 Hook 集合继续保留；保存成功后先关闭旧会话及其插件资源，再以同一 ID 读取原历史并装配新的 Hook。配置 Hook 的 add/remove/reload 不移除仍启用的原生插件贡献，每个旧插件实例由原生 runtime 清理一次。

## 项目工作流

`/init`（或 `box-agent init`）创建 `.box-agent/settings.json` 和 `AGENTS.md`，从项目已声明的脚本中列出检查命令，并保留现有文件。`/tasks` 使用实际 Todo 工具和持久化日志；支持 `add TEXT`、`done ID` 和 `set JSON`。`set` 必须提供 JSON，缺参时显示用法并继续当前会话。`/memory review` 进入本地记忆候选审阅；`/diff` 和只读 `/git` 命令显示实际仓库输出。

`/review`、`/security-review`、`/commit`、`/pr`、`/issue`、`/test`、`/lint`、`/build`、`/explain`、`/fix`、`/refactor`、`/docs` 是明确的 Agent 工作流入口：它们创建带相应目标的用户任务，经同一个原生运行服务执行、审批和保存结果。命令本身不会在模型实际执行前打印“已完成”。`/pr [要求]` 根据实际 Git 变更、项目模板和验证记录生成标题、正文及证据，并将草稿写为工作区 Markdown；`/issue [问题]` 调查并生成包含环境、复现步骤、预期/实际行为和证据的 Markdown 草稿。默认准备可审阅草稿；远端创建或发布需要用户另外明确要求。

本地导航和工具历史检查不调用模型、不访问网络：

```text
/teleport parser --path src --include "*.py" --limit 20
/debug-tool-call
```

`/teleport` 使用原生 ripgrep 搜索：路径匹配查询文本，文件内容使用正则表达式，`--include` 限制内容搜索的文件类型。路径结果和内容结果各自默认最多 20 条，`--limit` 可设为 1–200；截断和错误均明确显示。可缩小 `--path`、`--include` 或查询表达式继续检索，搜索范围限定当前工作区并遵守 ignore 文件。

`/debug-tool-call` 检查当前有效消息中的最后一次工具调用，并按调用 ID 找到对应结果，输出原参数、输出及日志确认的成功/失败状态；缺少结果显示 `missing`，缺少状态回执显示 `recorded`。它不会重放工具，也不会把其他调用或更早同 ID 的结果冒充为当前结果。

## 无头输出协议

```bash
box-agent -p "检查测试失败原因"
box-agent -p "检查测试失败原因" --output-format json
box-agent -p "检查测试失败原因" --output-format stream-json
git diff | box-agent -p "评审这些改动" --agent hybrid
box-agent --task "继续任务" --resume SESSION_ID --output-format json
```

常用运行参数与交互设置使用同一生效路径：

| 参数 | 生效范围 |
| --- | --- |
| `--agent NAME` | 本次主 Agent |
| `--default-agent NAME` | 持久默认；无任务时离线保存退出 |
| `--model ID --model-profile REVISION` | 明确模型及 provider profile |
| `--model-profile REVISION` | 使用该 provider profile 的默认模型 |
| `--effort VALUE` | 当前模型支持的 effort/小浣熊等级 |
| `--permission-mode default/plan/full` | 本次权限模式，命令中三者选一 |
| `--execution-profile fast/standard/deep` | 本次执行策略，命令中三者选一 |
| `--auto-compact`、`--no-auto-compact` | 本次自动压缩开关 |
| `--compact-threshold 0.8`、`--token-budget 60000` | 本次上下文阈值及输入预算 |
| `--attach PATH` | 可重复添加工作区文件/图片 |
| `--resume ID`、`--continue` | 恢复指定/最近会话 |
| `--approve-plan` | 恢复会话时明确批准已有待批准计划 |

`-p` 可以直接提供文本，也可只给 `-p` 从 stdin 读取。管道内容和 `-p` 文本同时存在时按顺序合并。text 的 stdout 仅包含最终回答；启动信息与诊断在 stderr。json 的 stdout 是一个 result 对象；stream-json 是逐行独立 JSON，包括 init、原生 EventEnvelope 事件和最终 result。初始化失败也产生可解析的错误结果，NDJSON 明确输出 init/error/result。

已创建 run 的结果保留原生 `run_id`、`status`、`stop_reason`、`termination_kind`、`final_content`、`usage`、`artifacts` 和 `execution_result`，并补充 `session_id` 和终端任务判定 `task_status`、`completed`、`exit_code`；有待批准计划时还包含 `pending_plan_approval`。`--json` 在运行任务时等价于 JSON 输出。未能创建 run 的初始化失败结果只有错误、退出码和可确定的会话信息，不承诺已经产生 usage 或任务结果字段。

| 退出码 | 任务判定 |
| --- | --- |
| `0` | 已完成 |
| `1` | 错误、部分完成、阻塞，或步骤/token 预算耗尽 |
| `2` | 需要用户输入或等待计划批准 |
| `130` | 取消或中断 |

自动化应同时读取进程退出码和 `task_status`/`completed`。例如一轮原生协议 `status: completed` 可以表示模型已成功提交计划，但整个任务仍在 `waiting_for_user`；HTTP 成功也不等于工作完成。

## 验证入口

```bash
uv run pytest -q tests/test_cli_input.py tests/test_cli_output.py tests/test_cli_commands.py tests/test_cli_experience_process.py tests/test_cli_reopen_state.py tests/test_terminal_startup_mcp.py
```

进程测试用本地 HTTP SSE 服务，验证真实 CLI 的无头协议和默认/显式 Agent；POSIX PTY 测试实际操作模型选择器、流式显示、排队和中断、权限请求后草稿恢复、跨工作区新建及恢复、PR/issue 文件草稿、插件启停与 disposer、Skill 安装后显式使用及卸载。同 ID 重开测试覆盖 Hook reload/add/remove 后的队列顺序、草稿续写、附件与 retry 校验，显式新会话及跨工作区清空，以及 setup 换配置文件时的待发附件。MCP 测试结合本地 HTTP 和真实 stdio 服务检查 v1/v2 的首次 eager 加载、Agent 切换、连续任务及 deferred、受限 Agent 对照。pipe-input 测试验证选择器筛选与确认，以及输入提交和 prompt 清理同时发生的边界。Windows 使用相同输入逻辑的 pipe-input 测试，PTY 部分只在 POSIX 执行。完整命令对照及明确的参考项目边界见 [feature-parity.md](development/feature-parity.md)。
