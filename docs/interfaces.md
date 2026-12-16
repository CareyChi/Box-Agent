# 对外契约

本文件列出对外契约。契约只做向后兼容的增量变更；移除字段或改变语义须先改本文件并经用户确认。变更按 AGENTS.md「契约变更同步」处理。ACP 字段目录见 §8，SDK 与原生事件字段见 §9；目录中的源码位置用于核对实现，新增契约须同步对应条目。

定位基线为 `714f972`。下列类名、方法名、字段及行号经源码和 AST 静态核对；目录完整性与运行验证分别记录，静态定位不代表测试、CI 或宿主实测通过。固定参考仓库的行号仍以其标明的 SHA 为准。

## 1. 原生身份

- 包名 `box-agent`，版本取自 `pyproject.toml`。
- 托管网关请求携带原生客户端标识（`x-client-name: raccoon`）与会话关联头；认证沿用托管网关的登录与刷新流程（[data-model.md](data-model.md) §6）。客户端头入口为 `ClientInfo.headers_for_url`（`box_agent/client_info.py:89`）、`current_client_headers`（`box_agent/client_info.py:121`）。
- 三份内置提示词模板（`box_agent/config/system_prompt.md`、`analysis_prompt.md`、`code_prompt.md`）与固定的会话能力提示是请求内容的一部分，改动须由任务单写明，并重新生成提示词快照（`tests/fixtures/session_prompts/`）。
- 终端的主 Agent（`original`、`clawcode`、`codex`、`hybrid`）只调整交互与工具偏好，不改变上述身份，不在请求中冒充其他产品。

## 2. ACP 服务

- 传输：stdio 上的 JSON-RPC（`agent-client-protocol`）。stdout 只输出协议帧；诊断、日志与第三方输出走 stderr。stdin 单帧上限 32 MiB，定义为 `_READ_LIMIT`（`box_agent/acp/stdio_compat.py:35`）。
- 标准方法：`initialize`、`session/new`、`session/load`、`session/resume`、`session/close`、`session/prompt`、`session/cancel`；工具权限经反向请求 `session/request_permission`。
- 扩展方法（`ext_method`）在线上以 `_` 前缀调用（如 `_inject`），下表列去掉前缀后的名称：

| 方法 | 用途 |
| --- | --- |
| `session/ping` | 会话存活检查 |
| `session/retry_cleanup` | 重试前清理 |
| `request_wrap_up` | 请求当前运行收尾 |
| `inject`、`cancel_inject` | 向运行中的会话注入输入、撤回注入 |
| `cancel_session_replay` | 取消会话回放 |
| `history/import`、`history/import_cancel` | 导入外部历史、取消导入 |
| `list_skills` | 列出可用 Skill |
| `goal` | 目标管理 |
| `memory_proposal_list`、`memory_proposal_apply` | 记忆提案列出与应用 |
| `permissions/rules`、`hooks/commands` | 会话权限规则与命令 Hook 管理（§12–13） |
| `project/instructions/list`、`project/instructions/read`、`project/instructions/write` | 分层项目指令查看与原子编辑（§14） |
| `llm/prompt` | 直接的模型调用 |
| `workspace/list`、`workspace/get`、`workspace/set` | 工作区登记 |
| `mcp/status`、`mcp/network_state` | MCP 状态与联网状态 |
| `mcp/config`、`mcp/project` | 当前会话的配置 scope 管理与项目批准（§15） |
| `mcp/credential/set`、`mcp/credential/clear` | MCP 凭据设置与清除 |
| `mcp/reconcile`、`mcp/source/replace`、`mcp/reconnect`、`mcp/disconnect` | MCP 来源与连接管理 |
| `mcp/apps/*` | MCP 应用相关请求 |

- 反向扩展请求：`session/memory_proposal`（记忆提升提案交宿主决定，宿主不支持时按全部跳过处理）。
- `session/new` 的 `_meta` 已确认的字段：`session_mode`（`data_analysis`、`code_agent`；省略为通用模式，工作区登记为代码任务时默认 `code_agent`）、`deep_think`（布尔，深度思考开关）。
- 宿主经请求的 `_meta` 传入宿主信息与运行选项；Agent 经 `session/update` 推送消息分块、工具调用与状态，工具结果的结构化内容放在 `rawOutput`。`history/revise` 是 Session Log 事件名，实际历史编辑入口是 `session/prompt._meta.history_edit`，不是独立扩展 RPC（§8.2）。
- 离线评测在 `test_workspace/acp_eval/`。

## 3. 无头输出

- 触发：`box-agent -p TEXT`、`-p`（从 stdin 读取）或 `--task TEXT`。
- stdin 处理：stdin 非终端时，管道内容在前、TEXT 在后，以空行连接。给出 TEXT 时，3 秒内 stdin 没有任何数据则忽略 stdin 继续运行，收到数据后读到 EOF；省略 TEXT 时读到 EOF 为止。stdin 一律按 UTF-8 严格解码，无法解码时输出错误并以退出码 1 结束；累计超过 16 MiB 同样报错退出。
- 无头参数：
  - `--model NAME`：在本机 Office 共享登录的官方网关上可传聊天目录中的正式名（同 `/model`，如 `MiniMax-M4`）或原始 ID。优先精确匹配 ID，再按不区分大小写的完整名称查找；同名对应不同 ID 时不猜测，要求明确传 ID。指定 `--model-profile` 时按该档案的路由解析并校验。已在该路由档案中登记的 ID 和 `sn-` 前缀的原始 ID 可直接使用，其他名称需要在线目录解析。会话记录与实际请求仍使用原始 ID；其他服务商继续按原有模型 ID 规则处理。
  - 官方小浣熊路由默认禁用正式名称或原始 ID 任一包含 `Raccoon`（不区分大小写）的自动路由模型。无头调用不论是显式指定、档案、恢复、配置还是目录标明的网关默认模型，命中时都在模型探测和推理前报错，不自动换模型。未指定模型且目录无法确认默认模型时也停止，已知非 Raccoon 模型 ID 仍允许离线选择。可用 `box-agent settings set enable_raccoon_auto_route true` 开启；其他服务商不受影响。
  - `--effort NAME`：仅官方网关使用本机 Office 共享登录文件时，按实际目录把 `level_1` … `level_5` 依次显示并接收为 `low`、`medium`、`high`、`xhigh`、`max`，兼容原始等级名。只采用模型声明的子集，不按位置重排。无本地能力信息时按需查询网关目录。目录及能力随登录凭据、组织变化失效；目录不可用、指定模型缺失或其能力声明缺失或无效，导致无法校验显式档位时仍报错；这与模型明确声明不支持该档位不同。模型 ID 留空时按目录指定的默认聊天模型解析档位，仍由网关选模型。请求仍发送原始 `raccoon_thinking_level`，显式 `off` 与原生服务商映射不变。
  - 无头模式未指定 `--effort` 或指定 `default` 时，选当前模型按强度排序的实际思考档位中的中间档，偶数取较高的中间档。不计 `off`、关闭思考的开关和默认项；无可用档位时不指定等级；原生 Chat Completions 的 GPT-6 Sol/Luna 带函数工具时仍按接口要求显式发送 `reasoning_effort=none`。不继承设置、Agent 或恢复会话的档位，也不覆盖其偏好。显式 `--deep-think` 单独使用时保留原行为。
  - 无头模式传入未知或当前模型不支持的档位时，先在 stderr 提示请求值、当前模型的可选档位和本次实际采用的默认档位，再按上述规则执行。没有可调等级时说明由服务商决定。JSON 与 NDJSON 输出不夹带提示。
  - `--max-turns N`：助理回合数上限，到达后与步数预算耗尽同样结束，退出码 1。
  - `--allowedTools RULES`、`--disallowedTools RULES`：规则以逗号或空格分隔，可重复；规则为 `Tool` 或 `Tool(specifier)`，如 `Bash(git status:*)`（命令前缀）、`mcp__服务器__工具`。Bash 规则按子命令判定：命令先按 `&&`、`||`、`;`、`|`、`&`、换行切分，`$(…)`、反引号、`<(…)`、`>(…)` 内的命令也作为子命令；allow 须每个子命令都命中才免确认，deny 任一子命令命中即拒绝；无法可靠切分（如引号未闭合）时 allow 不命中，deny 退回对整条命令的前缀匹配。allow 命中的调用免确认执行，不绕过沙箱与 `plan` 的只读限制；deny 命中的调用被拒绝，deny 优先于 allow；整工具名的 deny 同时把该工具从提供给模型的列表中移除。
  - `--input-format text|stream-json`：`stream-json` 仅与 `-p` 和 `--output-format stream-json` 同用，stdin 每行一个 `{"type":"user","message":{"role":"user","content":<字符串或文本块数组>}}`（块仅支持 `{"type":"text","text":…}`），每行启动一轮，EOF 结束，每轮输出各有一个 `result`；非法行输出 `error`，退出码 1；stdin 为空或只有空白时依次输出 `init`、`error`、`result`，退出码 1。
  - `--append-system-prompt TEXT`：追加到主 Agent 工作指令末尾，不改三份内置提示词模板与固定能力提示。
  - `--mcp-config PATH_OR_JSON`：可重复，JSON 文件或 JSON 字符串（`mcpServers` 结构），与已配置的 MCP 合并，同名以参数为准。
  - `--add-dir PATH`：可重复，追加文件工具与命令沙箱可访问的目录；目录不存在时退出码 1。
  - `--fork-session`：与 `--resume`、`--continue` 同用，新建会话 ID 并复制历史，原会话不变；单独使用报错。
- `--output-format text`：stdout 只有最终回答。
- 无头运行的 stderr 默认只输出错误与警告；启动与工具加载提示、模式提示、MCP 连接日志与会话统计框仅在 `--verbose` 时输出（L11）。
- `--output-format json`：stdout 为一个 `result` 对象。`--json` 在运行任务时等价于 JSON 输出。
- `--output-format stream-json`：stdout 为逐行独立的 JSON（NDJSON），依次为 `{"type":"system","subtype":"init",…}`、`{"type":"event",…}`（原生 `EventEnvelope` 展开）与最终的 `{"type":"result",…}`；出错时有 `{"type":"error",…}`。初始化失败也输出可解析的 init、error 与 result。
- 已创建运行的结果保留原生字段 `run_id`、`status`、`stop_reason`、`termination_kind`、`final_content`、`usage`、`artifacts`、`execution_result`，并补充 `session_id`、`task_status`、`completed`、`exit_code`；有待批准计划时含 `pending_plan_approval`。未能创建运行的结果只有错误、退出码与可确定的会话信息。
- 退出码：

| 退出码 | 含义 |
| --- | --- |
| `0` | 任务完成 |
| `1` | 错误、部分完成、阻塞，或步数、token 预算耗尽 |
| `2` | 需要用户输入或等待计划批准 |
| `130` | 取消或中断 |

- 一轮协议的 `status: completed` 不等于任务完成；自动化同时读取退出码与 `task_status`、`completed`。
- 无头模式不弹出交互确认：需要确认的危险操作直接拒绝。

输入入口为 `main`（`box_agent/cli.py:4109`）、`_parse_stream_input`（`box_agent/cli.py:4284`）、`_read_print_stdin`（`box_agent/cli.py:4305`）；输出 DTO 和序列化入口见 §9.4。参数校验、stdin 读取与运行结果属于不同阶段，初始化失败不能伪造已创建的运行字段。

## 4. Python SDK

- 公开类型：`AgentService`、`RunRequest`、`EventEnvelope`、`RunResult`、`AgentEvent` 等从 `box_agent` 导出；`AgentRunHandle`、`AgentSession` 分别从 `box_agent.agent_run`、`box_agent.agent_session` 导入。完整导出名称与入口见 §9.1。
- 共享装配的 `SessionOptions`、`HostBindings` 从 `box_agent.session_context` 导入；它们没有加入包根 `__all__`。结构化输入从 `box_agent.api` 导入 `UserInput`，异步接纳与重放边界见 §9.1、§15.3。
- 公开名称的签名与字段只做增量变更；内部模块（`kernel/`、`composition.py`、`plugins/` 的实现部分）不属于 SDK 契约。

## 5. Skill 包

- 一个 Skill 是一个目录，含 `SKILL.md`（YAML 前言给出名称与描述）及其引用的脚本与资源。
- 内置 Skill 在 `box_agent/skills/`，由 `_manifest.json` 登记，清单由 `scripts/generate_skills_manifest.py` 生成。第三方来源的 Skill 在 `THIRD_PARTY_NOTICES.md` 中声明。
- 用户级 Skill 在 `<home>/skills/`，项目级在工作区 `.box-agent/skills/`；终端的安装、启停与卸载见 [ui.md](ui.md) §6。
- `/skills list`、`/skills show NAME` 读取原生管理目录，可展示禁用定义并准确给出 disabled / `available:false`；查看不激活Skill，不新增执行选择、Skill日志或对话。可调用范围和Agent ceiling继续约束 `/skills use`、显式 `/NAME` 及模型消费，管理查看不等于执行授权（D75、5A-UI-06）。

## 6. 插件包

- 原生插件运行时：`PluginDescriptor` 声明 ID、版本、能力端口、依赖、Scope（Process、Session、Run）与工厂；`PluginHost` 校验、排序、激活并在生命周期结束时调用 `disposer`。
- 描述符字段为 `plugin_id,version,capabilities,factory=None,dependencies=(),scope=PluginScope.RUN,disposer=None,context_factory=None`；`PluginScope` 值为 `process/session/run`，`SINGLETON` 是 `process` 的枚举别名。上下文工厂接收 `PluginFactoryContext(context, dependencies)`，依赖映射只读。定义见 `PluginDescriptor`（`box_agent/plugins/descriptors.py:44`）、`PluginFactoryContext`（`box_agent/plugins/descriptors.py:26`）；包清单读取与描述符校验见 `_manifest`（`box_agent/terminal_extensions.py:68`）、`_descriptors`（`box_agent/terminal_extensions.py:88`）。
- 终端安装的插件包目录含 `box-plugin.json`：

```json
{
  "manifestVersion": 1,
  "name": "example.echo",
  "version": "1.0.0",
  "entrypoint": "plugin.py:descriptors",
  "description": "可选"
}
```

- `name` 为原生插件 ID；`version` 为语义化版本；`entrypoint` 为包内相对 `.py` 文件与同步无参函数，返回一个或一组 `PluginDescriptor`。描述符 ID 等于 `name` 或位于 `name.` 子命名空间，版本与清单一致。
- 包以独立模块命名空间加载，不改全局 `sys.path`；只有已安装、启用且在当前工作区生效的记录参与启动加载；查看命令不导入包代码。安装时复制，源目录之后的改动经更新命令才生效。

## 7. MCP 配置

- 用户级配置 `<home>/config/mcp.json`，项目为工作区 `.mcp.json`，格式见 `box_agent/config/mcp-example.json`；来源覆盖、会话所有权、scope管理与资源输入见 §15。系统和connector来源受保护，项目来源不改全局目录。
- MCP 凭据经 ACP 的 `mcp/credential/*` 或终端命令设置，不写入日志与输出。
- 工具加载分首次即时加载与按需延迟加载；切换主 Agent 时按其工具限制重新计算可用 MCP 工具。

## 8. ACP 字段目录

本节记录当前实现的线上字段。标准 ACP 对象使用 camelCase，Python 实现中的 `field_meta` 对应线上 `_meta`；扩展方法的普通字典保留表中原名，不统一转换大小写。`?` 表示可省略，`null` 表示字段可为空；有默认值的参数也可省略。源码位置指向字段定义或组装入口，行号用于定位，后续改动须同时维护字段语义。

`sessionId` 是 ACP 句柄，持久化会话以 `_meta.session_id` 标识；当前句柄格式为 `acp-v1-` 加产品会话 ID 的无填充 base64url 编码。账单与工具结果中的 `sessionId/session_id` 可能使用产品会话 ID，`turn_usage.acpSessionId` 才明确指向 ACP 句柄。调用方须保留 `session/new` 返回的句柄，不能用账单字段替换它（`BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`）、`BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`））。

### 8.1 标准请求与返回

| 方法 | 请求字段 | 返回与运行语义 | 源码位置 |
| --- | --- | --- | --- |
| `initialize` | `protocolVersion:int`；`clientCapabilities?:object`、`clientInfo?:{name,version,title?}`；`_meta?` 见 §8.2 | `protocolVersion`、`agentCapabilities:{loadSession:true,promptCapabilities:{image:true},sessionCapabilities:{resume:{},close:{}}}`、`agentInfo:{name:"box-agent",title:"Box-Agent",version}`，及协商 `_meta`。返回服务端协议版本。 | `BoxACPAgent.initialize`（`box_agent/acp/__init__.py:2019`） |
| `session/new` | `cwd:string`；`mcpServers?:array`、`additionalDirectories?:string[]`；会话 `_meta?` | `sessionId:string`、`_meta`（能力、历史修订、可用 Skill 等）。工作区由 `cwd` 解析；空值回退配置。`mcpServers`、`additionalDirectories` 被标准请求对象接收，但当前会话构建没有据此加载服务器或扩大目录权限；实际 MCP 来源与文件权限由配置及对应 `_meta` 决定。 | `BoxACPAgent.new_session`（`box_agent/acp/__init__.py:2068`）、`BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| `session/resume` | `sessionId:string`、`cwd:string`；`mcpServers?`、`additionalDirectories?`；`_meta.replayFromTurnId?:非空字符串`，其余会话 `_meta?` | 返回恢复后的 `_meta`；不带 `replayFromTurnId` 时不回放，带时从该轮起回放并返回 `replayed:true,replayFromTurnId`。恢复校验产品 ID、工作区与日志锁。 | `BoxACPAgent._restore_session`（`box_agent/acp/__init__.py:3365`）、`BoxACPAgent.resume_session`（`box_agent/acp/__init__.py:3391`） |
| `session/load` | 同恢复参数；`_meta.replayRequestId?:正整数` | 完整回放已保存消息，返回 `_meta` 并加入 `replayed:true`；回放不重执行历史工具。取消可返回 JSON-RPC 错误 `SESSION_REPLAY_CANCELLED`。 | `BoxACPAgent.load_session`（`box_agent/acp/__init__.py:3408`） |
| `session/close` | `sessionId:string`；`_meta.force?:bool`、`_meta.turn_id?`（兼容 `turnId`） | 空闲关闭返回 `{}`。运行、绑定或回放中拒绝普通关闭。强制关闭须关联已取消的目标轮，返回 `_meta:{turn_id,cleanup_pending}`；不把尚未完成的资源清理报告为完成。 | `BoxACPAgent.close_session`（`box_agent/acp/__init__.py:2458`） |
| `session/prompt` | `sessionId:string`、`prompt:ContentBlock[]`；逐轮 `_meta?` | `stopReason` 取 `end_turn/max_tokens/max_turn_requests/refusal/cancelled`；普通完成路径的结果 `_meta` 见下表。每个会话只允许一个活动轮。当前输入块为 `text/resource_link/image`，最多 1040 块；文本必须含字符串 `text`，图片必须含字符串 `data` 与以 `image/` 开头的 `mimeType`。 | `BoxACPAgent.prompt`（`box_agent/acp/__init__.py:3640`）、`BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`）、`BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`）；`UserInput`（`box_agent/api/input.py:13`） |
| `session/cancel`（通知） | `sessionId:string`；`_meta.turn_id?`/`turnId?`、`_meta.cancelReason?` | 协作取消，不返回成功对象；`cancelReason:"user"` 的用户停止与目标轮关联，其他轮的取消不得命中新轮。清理完成或失败通过 `session_info_update` 单独通知。 | `BoxACPAgent.cancel`（`box_agent/acp/__init__.py:5085`）、`BoxACPAgent._notify_cleanup_status`（`box_agent/acp/__init__.py:2225`） |

`session/prompt` 普通运行结果的 `_meta`：

| 字段 | 类型与含义 | 源码位置 |
| --- | --- | --- |
| `ok`、`error`、`lastStopReason` | `bool`、`string/null`、原生停止原因字符串。`error`、`interrupted` 被视为失败；ACP 无通用错误停止原因，通常映射为 `stopReason:end_turn`，内容过滤映射 `refusal`。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `runStatus`、`completed`、`paused` | `runStatus` 为 `waiting_for_user/error/incomplete/completed`，`completed:bool`，`paused:false`。这些是当前运行汇总；预算停止仍须同时检查 `stopReason`、`lastStopReason`、目标与执行结果，不能单凭 `completed` 或 `end_turn` 认定任务通过验证。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `usage` | `{totalTokens:int,sessionId,session_id,taskId,task_id,turnId,turn_id}`；ID 均为字符串，大小写成对保留。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `history_revision_id`、`turn_id` | 当前历史修订字符串，未有日志时为 `initial`；外层响应补当前轮 ID。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`）、`BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`） |
| `messageDisplay` | `{version:1,finalMessageIds:string[],durationMs:number}`；只有回执内的 ID 属于最终回答。流中已有 `messageDisplay` 不表示最终性。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`）；`MessageDisplay.receipt`（`box_agent/acp/message_display.py:95`） |
| `wrapUp?`、`cloudHandoff?` | `{requested:true,goalIncomplete:bool}`；`cloudHandoff:bool` 只在请求交接时返回，表示该交接是否满足完成条件。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `goalAutopilot?` | `{enabled:bool,continuations:int,budgetExhausted:bool,noProgressExhausted:bool,noProgressTurns:int,lastStopReason:string}`。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `errorCode?`、`errorCategory?`、`errorDetails?` | 失败的机器码、类别字符串与详情对象；只有已知时附带。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `cleanup_pending?` | 取消响应中的布尔值；为真表示资源仍待清理/替换，可用 `session/retry_cleanup` 查询并请求重试。 | `BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`） |

提前取消、输入策略本地回复等短路路径不保证返回上述全部字段（`BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`）、`BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`））。当前错误按入口区分，不能将所有忙状态或幂等错误归为同一个 JSON-RPC 代码：

| 方法与触发条件 | JSON-RPC 代码与 `data` | 源码位置 |
| --- | --- | --- |
| 活动会话占用、正在创建或重新绑定 | `-32010`，`data:{code:"SESSION_BUSY",sessionId?}` | `_session_busy_error`（`box_agent/acp/__init__.py:1006`） |
| `session/load`、`session/resume` 恢复日志时，写锁已被另一运行时持有 | `-32012`，message 为 `SESSION_BUSY`，`data:{code:"SESSION_BUSY",resource:"writer_lock"}`；已知 Windows 系统码时附 `winerror` | `BoxACPAgent._restore_session`（`box_agent/acp/__init__.py:3365`） |
| 普通 `session/prompt` 重复已经接受的 `turn_id`，正文相同 | `-32603`，message 为 `Internal error`，`data:{details:"TURN_ALREADY_ACCEPTED"}`；没有历史修订字段 | `BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`）；锁定的 `agent-client-protocol==0.12.1` 将该 `ValueError` 序列化为内部错误 |
| 普通 `session/prompt` 重用 `turn_id`，正文不同 | `-32603`，message 为 `Internal error`，`data:{details:"TURN_IDEMPOTENCY_CONFLICT"}`；没有历史修订字段 | `BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`） |
| 带 `history_edit` 的 prompt 或历史修订提交发生对应冲突 | `-32011`，`data:{code,history_revision_id}`；重复轮次可为 `TURN_ALREADY_ACCEPTED`，修订幂等冲突为 `HISTORY_REVISION_IDEMPOTENCY_CONFLICT` | `BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`）、`BoxACPAgent._revise_session_history`（`box_agent/acp/__init__.py:4002`） |

恢复时的未知 ID、工作区不符、日志损坏，以及未知取消轮使用各自机器码。扩展请求也存在直接返回 `error` 的分支，不能把所有错误都当作 JSON-RPC 异常（`BoxACPAgent._restore_session`（`box_agent/acp/__init__.py:3365`）、`BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`））。

`session/prompt` 的 RequestError 在会话确已空闲且没有关闭、Apps 清理或退休任务时，可补 `data.session_writes_stopped:true`；活动期间不保留调用链旧的同名标记。它表示本会话写入已停止，不是任务成功字段（`BoxACPAgent.prompt`（`box_agent/acp/__init__.py:3640`））。

### 8.2 `_meta` 输入与协商对象

#### 初始化与会话配置

| 作用域/字段 | 类型、默认与行为 | 源码位置 |
| --- | --- | --- |
| 初始化/会话 `host_client_info` | 对象：`name,platform,version,os_version,channel,device_id`；接受 `osVersion/deviceId` 别名。用于宿主标识头，字符串按可用头值清理。 | `ClientInfo`（`box_agent/client_info.py:58`）；`BoxACPAgent.initialize`（`box_agent/acp/__init__.py:2019`）、`BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 初始化 `agent_identity` | `{role:string,disclosure:string}`，两项均非空且各不超过 4096 字符；非法可选身份整体忽略。 | `normalize_agent_identity`（`box_agent/tools/setup.py:109`） |
| 初始化 `input_policy` | `{keywords:string[],reply:{zh,en,ja}}`；关键词 1–128 个，各 1–128 字符；三种回复均非空、各不超过 4096 字符。非法可选策略整体忽略。 | `normalize_input_policy`（`box_agent/input_policy.py:45`） |
| 初始化/会话/逐轮 `llm_binding`（`llmBinding`） | `{source:"builtin"/"profile",model:string,version?,maxTokens?,contextWindow?,autoRouting?}`；`model` 非空且不超过 200 字符，token/window 为正整数。`profile` 要求版本 2 和 `profileId,profileRevision,routingMode:"auto"/"manual"`。接受这些复合名的 snake_case 别名。`manual` 忽略自动池；绑定本身不承载认证秘密。 | `_normalize_llm_binding`（`box_agent/acp/__init__.py:520`）、`BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `llm_binding.autoRouting` | `{models:[{model,tags:string[],abilityLevel:1..10,contextWindow?:正整数,maxTokens?:正整数}]}`；1–64 个、不重复模型。接受 `ability_level/context_window/max_tokens`。 | `normalize_auto_routing`（`box_agent/llm/model_routing.py:168`） |
| 会话 `session_id`、`task_id`、`title` | 产品会话 ID、任务 ID、标题字符串；任务兼容 `taskId`，标题兼容 `session_title/sessionTitle`。指定产品 ID 时新建/恢复须与句柄和持久化日志一致。 | `BoxACPAgent._new_session_with_binding`（`box_agent/acp/__init__.py:2491`）、`BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `session_mode` | `data_analysis/code_agent` 或省略；代码工作区登记可补默认 `code_agent`。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `deep_think`、`reasoning_effort`、`raccoon_thinking_level` | 深度思考布尔值与模型思考档位；后两者经对应解析器校验，`raccoon_thinking_level` 要求绑定模型支持。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `execution_profile`、`utility` | profile 为 `fast/standard/deep`；`utility:true` 创建纯文本实用会话，关闭工具、记忆与深度思考。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `user_decision_mode` | `auto_default/interactive`；桌面宿主默认交互，其他宿主默认使用可用的自动默认选项；`utility` 不启用自动决策。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `force_plan_start`、`require_plan_approval`、`follow_up_suggestions` | 布尔值；分别兼容 `forcePlanStart/requirePlanApproval/followUpSuggestions`。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `host_capabilities`（`hostCapabilities`） | 能力版本对象：`host_operation_cancellation:1`、`connector_discovery:1`、`runtime_environment:1`、`execution_result_partial:1`；`skillhub_search/skillhubSearch`、`skillhub_install/skillhubInstall` 接受 `1` 或 `{version:1}`，安装依赖搜索。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `env_context` | 宿主环境对象，字段见下表；不作为认证或权限授权来源。 | `EnvContext`（`box_agent/env_context.py:323`）；`BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `memory` | `{tenant_id?:string,user_id?:string}`，会话记忆身份覆盖。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `permission_mode` | 当前 ACP 接受 `default/unrestricted_filesystem/full_access`；非法值记录警告并按默认权限。与 CLI 的模式名称不可混用。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `filesystem_policy` | `{session_workspace_root?,allowed_directories?:string[],filesystem_scope?}`，经共享权限构建器处理；`officev3_permissions_override` 已弃用且无效。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `workspace_layout`（`workspaceLayout`） | 接收 `selected_root_dir/session_workspace_dir/artifact_root_dir` 及 camelCase 别名；旧工作区/产物根覆盖项会被忽略，不能据此改变真实工作目录或扩大访问范围。 | `_deprecated_artifact_fields`（`box_agent/acp/__init__.py:875`）、`_normalize_workspace_layout`（`box_agent/acp/__init__.py:907`）、`BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话 `expert`、`expert_team`（`expertTeam`） | 专家与专家团配置，字段见下表；专家包 Skill 目录须落在包根内。 | `ExpertProfile`（`box_agent/experts.py:70`）、`ExpertTeamProfile`（`box_agent/experts.py:456`）、`ExpertSessionContext.from_meta`（`box_agent/experts.py:703`） |
| 会话 `idle_session_resume` | 仅严格 `true` 声明宿主能按已有绑定恢复空闲会话。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| 会话/逐轮 `selected_connector_ids`（`selectedConnectorIds`） | 连接器 ID 字符串数组，用于选中范围；目录可见不等于执行授权。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`）、`BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| 会话/逐轮 `connector_statuses`（`connectorStatuses`）、`connector_status_unavailable`（`connectorStatusUnavailable`） | 状态数组 `[{id,name,status}]` 与不可用布尔标记；本轮有效状态替换旧状态，不可用时清除旧快照。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`）、`BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| 会话/逐轮 `connector_discovery` | `{schema_version:1,catalog_revision:string,state_revision:非负安全整数,available:bool,entries:array}`；最多 256 项。项必填 `id,name,description,kind:"mcp"/"cli",auth_mode,skills:string[],configured:bool,enabled:bool,status,execution_ready:bool`，可选 `keywords:string[],reason_code`。状态为 `disconnected/configuring/authorizing/connecting/connected/unauthorized/error/cancelling/disconnecting/disabled/unknown`；倒退或同修订不同内容失效。 | `_STATES`（`box_agent/tools/connector_discovery.py:28`）、`parse_snapshot`（`box_agent/tools/connector_discovery.py:45`）、`ConnectorDiscovery.update`（`box_agent/tools/connector_discovery.py:145`） |

环境与专家对象的子字段：

| 对象 | 已接收字段 | 源码位置 |
| --- | --- | --- |
| `env_context` | `cli:dict[string,string/null]`、`platform:string`、`memory_configured:bool`；`browser_tools:{installed,enabled,available}`、`browser_connector:{enabled,connected,paused,available}`；`hyperframes:{installed,available,version,browser,template,ffmpeg,ffprobe,setup_supported}`、`image_service:{available}`；`runtimes:{名称:{path,shell_path,sandbox_path,npm,npx,node_modules,ready,provider}}`；`obsidian:{enabled,vault_path,vault_name,cli_path,app_path,cli_available,app_running}`。未知字段保存在 extras，不自动变成模型提示。 | `BrowserToolsState`（`box_agent/env_context.py:236`）、`EnvContext`（`box_agent/env_context.py:323`）、`EnvContext.from_meta`（`box_agent/env_context.py:346`） |
| `expert` | `id,name,role,description,starter_prompt,instructions,visible_rules,internal_rules,default_skills,required_skills,optional_skills,output_format,constraints,revision`；对应输入解析接受常用 camelCase 名（如 `starterPrompt/requiredSkills/outputFormat`）。 | `ExpertProfile`（`box_agent/experts.py:70`）、`ExpertProfile.from_meta`（`box_agent/experts.py:89`） |
| `expert_team` | `id,name,description,team_persona,starter_prompt,execution_mode,leader,members,workflow,orchestration,visible_rules,internal_rules,quality_gates,blocked_conditions,review_rules,output_format,revision`；leader 与 members 的项同为 `{id,name,role,source_expert_id,instructions,default_skills}`；`orchestration:{trigger,stages,workstreams,review_checklist}`，阶段 `{id,title,owner,goal,deliverable}`，工作流项 `{member_id,title,brief,deliverable,required}`。 | `ExpertTeamWorkflowStage`（`box_agent/experts.py:211`）、`ExpertTeamWorkstream`（`box_agent/experts.py:261`）、`ExpertTeamOrchestration`（`box_agent/experts.py:314`）、`ExpertTeamMember`（`box_agent/experts.py:402`）、`ExpertTeamProfile`（`box_agent/experts.py:456`） |
| 专家输入 `packageSnapshot`、`skillBindings` | 专家、团或成员的包快照含 `directory`、`skills:[{directory,key?,slug?}]`；可另有 `skillBindings:[{source:"BUNDLED",key,slug}]` 与声明技能名匹配。只绑定验证通过的包内路径；旧宿主无 skillBindings 时按声明名称绑定。返回的 `expert_context` 只含身份、修订和摘要元数据，不回传完整提示词。 | `ExpertSessionContext.from_meta`（`box_agent/experts.py:703`）、`ExpertSessionContext.to_metadata`（`box_agent/experts.py:773`） |

#### 逐轮输入

| 字段 | 类型与行为 | 源码位置 |
| --- | --- | --- |
| `turn_id/turnId`、`task_id/taskId`、`title/session_title/sessionTitle`、`ui_language/uiLanguage` | 轮、任务、标题字符串；语言为 `en/ja/zh` 时附宿主显示语言指导。轮 ID 参与输入幂等校验。 | `BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`）、`BoxACPAgent._revise_session_history`（`box_agent/acp/__init__.py:4002`）、`BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `history_edit` | 必须恰含 `{target_turn_id:string,expected_revision_id:string}`，并提供新 `turn_id`；先按修订与幂等状态校验，再修订活动历史。重复请求不会再次执行已接受轮。`history/revise` 是持久化事件名，不是 RPC。 | `BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`）、`BoxACPAgent._revise_session_history`（`box_agent/acp/__init__.py:4002`）；`test_invalid_edits_do_not_append_input_or_revise_history`（`tests/test_acp_history_edit.py:164`）、`test_duplicate_edit_cannot_rewind_or_execute_twice`（`tests/test_acp_history_edit.py:187`） |
| `session_continuation`（`sessionContinuation`） | `{schema_version:"officev3-session-continuation/v1",product_session_id,reason?,messages:[{role:"user"/"assistant",content,image_refs?}],truncated?,source_task_id?,target_task_id?,source_session_id?}`；限 12 消息、每条 12000 字符、总计 48000 字符，仅首次续接。`image_refs` 含 `imageId` 和可选 `contentRef,sha256,media_type,messageSeq`，不得嵌入 `data`，有图片时必须提供源会话。v2 不在该入口接受。 | `MAX_MESSAGES`（`box_agent/session_continuation.py:19`）、`_parse_image_refs`（`box_agent/session_continuation.py:52`）、`parse_session_continuation`（`box_agent/session_continuation.py:94`）；`BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`）、`BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `input_context` | `{schemaVersion:1,userRequest:string,appshot?:{text},referencedConversations?:{text,sources?:[{sessionId,title}]},teamTask?:{text}}`；引用来源最多 3 项，appshot/引用文本最多 200000 字符，teamTask 不设该单摘录上限。 | `_InputContext`（`box_agent/input_context.py:40`） |
| `selection_context` | `{schemaVersion:1,kind:"document_selection",scope:"selection",source:{fileName,relativePath},preview:{strategy:"regenerate_cached"/"direct_pdf"},selection:{format:"pdf",pageStart,pageEnd,text}}`；路径须为工作区相对路径，页码为正整数且有序，非空选择文本最多 4000 字符。 | `_DocumentSource`（`box_agent/input_context.py:48`）、`_DocumentSelection`（`box_agent/input_context.py:79`） |
| `database_context` | `{schemaVersion:1,connections:[{connection,allowedTables:string[]}],truncated:bool}`；最多 8 个连接、各 16 张表；上述三个输入上下文对象拒绝未声明字段。 | `_Facts`（`box_agent/input_context.py:17`）、`_DatabaseConnection`（`box_agent/input_context.py:88`）、`normalize_input_context`（`box_agent/input_context.py:106`） |
| 会话/逐轮 `goal`、`goal_objective/goalObjective` | 目标字符串或含 `objective`、动作、状态、进度/证据的对象；字符串变为 set 操作，含 objective 且未给 action 的对象也默认 set；目标输出结构见 §8.3。 | `_goal_request_from_meta`（`box_agent/acp/__init__.py:934`）、`BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`） |
| `planApproval/plan_approval` | 审批对象；兼容 `planApprovalDecision/plan_approval_decision` 和 `planApprovalRequestId/plan_approval_request_id`，归一为 `decision/request_id`。 | `_plan_approval_from_meta`（`box_agent/acp/__init__.py:600`） |
| `auto_approve_plan/autoApprovePlan/skip_plan_approval/skipPlanApproval`、`force_plan_start/forcePlanStart` | 自动计划批准/跳过批准、强制计划的布尔选项；由会话审批状态共同决定本轮动作。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `userDecision/user_decision` | 对象：`request_id,decision_kind,selected_option_id?,selected_option_label?,custom_text?,trigger?`（复合名兼容 camelCase）；须有请求 ID、决策种类及选项或自定义文字。ID/种类/选项最多 128 字符，标签 500，自定义文字 2000；`trigger:user/timeout`，非法值回退 `user`。 | `_user_decision_response_from_meta`（`box_agent/acp/__init__.py:616`） |
| `image_attachment_paths/imageAttachmentPaths`、`selected_skill_names/selectedSkillNames` | 图片路径数组交共享附件准备器；显式 Skill 名最多 8 个、去空白去重，不从文本猜造选择。 | `BoxACPAgent._run_image_attachment_tool`（`box_agent/acp/__init__.py:3596`）、`BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `connector_continuation`、`component_continuation` | 前者 `{request_id,skip_connector_id}`；后者 `{request_id,skip_component_id:"video-generation"}`；本轮跳过指定连接器/组件安装路径，仍使用最新宿主连接器快照。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |
| `change_checkpoint` | `{version:1,checkpoint_dir:绝对路径,max_file_bytes?:正整数}`；目录须已存在、非符号链接、与工作区互不包含；文件大小上限默认且最多 50 MiB。非法可选元数据被忽略并记录原因，不构成成功检查点。 | `ChangeCheckpointTarget`（`box_agent/tools/file_change_receipts.py:88`）、`parse_change_checkpoint_target_with_reason`（`box_agent/tools/file_change_receipts.py:120`）；`BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`） |
| `memory_preload_receipt`、`browser_host_binding`、`cloudHandoff` | 分别是桌面记忆预载回执、宿主浏览器绑定字符串、严格为 `true` 的交接请求；回执交记忆后端校验，浏览器绑定只在当前运行上下文生效。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`） |

初始化返回的 `_meta` 固定声明 `raccoon_thinking:{protocol_version:1}`、`user_decision_defaults:{versions:[1]}`、`connector_discovery:{versions:[1]}`、`session_replay/history_import/history_import_control:{protocol_version:1}`、`session_cancel_recovery:{protocol_version:1,ping:1,retry_cleanup:1,cleanup_status:1}`。桌面记忆后端另有 `desktop_memory:{protocol_version:2,backend:"desktop",enabled:bool,attempt_log_v1:true}`；有 Skill 时附 `skills`（`BoxACPAgent.initialize`（`box_agent/acp/__init__.py:2019`））。

新建/恢复返回 `_meta.capabilities` 中的 `session_continuation_versions/history_revision_versions/managed_mcp_config_versions/change_checkpoint_versions/execution_result_partial_versions` 均为 `[1]`；已协商启用时追加 `skillhub_search_versions/skillhub_install_versions/runtime_environment_versions/host_operation_cancellation_versions/connector_discovery_versions:[1]`。同层有 `history_revision_id`，可选 `user_decision_mode,skills,expert_context,goal`。`skills[]` 每项为 `{name,description,source,ownerId,disabled,user_visible,allow_override,path,allowed_tools,required_skills,related_skills,capabilities,broken,broken_reason}`；数组字段空值归一为 `[]`，路径可为 `null`（`BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`）；`Skill.to_metadata_dict`（`box_agent/tools/skill_loader.py:275`））。

### 8.3 全部扩展方法

下表方法名均省略线上 `_` 前缀。未列出的 `mcp/apps/*` 子方法不受支持；其他未知方法返回 `{error:"unknown_method: 方法名"}`（`BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`））。

| 方法 | 请求字段 | 返回字段与错误 | 源码位置 |
| --- | --- | --- | --- |
| `session/ping` | `nonce:string`，1–128 字符 | `{nonce,accepting:bool}`；非法 nonce 为 `-32602`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `session/retry_cleanup` | `sessionId:string`，1–4096 字符；`turn_id:string`，1–512 字符 | `{status:"complete"/"running",sessionId,turn_id}`；不认识或不属当前记忆身份的取消轮为 `-32012/UNKNOWN_CANCELLED_TURN`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `history/import` | `token:UUID字符串`、`attemptId?:UUID字符串` | 成功 `{sessionId}`；同 attempt 复用导入结果；失败机器码经 JSON-RPC 返回。导入对象通过令牌对应的暂存输入读取，不接受任意源文件路径。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`HistoryImportJobs.run`（`box_agent/session_import_jobs.py:111`）；`_import_staged_history`（`box_agent/session_import.py:237`） |
| `history/import_cancel` | `token`、`attemptId`，均为 UUID 字符串 | `{state:"stopped"/"not_found"/"pending_confirmation"}`；最后一种表示工作进程退出尚未确认。 | `HistoryImportJobs.cancel`（`box_agent/session_import_jobs.py:243`） |
| `cancel_session_replay` | `sessionId:string`、`requestId:正整数` | `{settled:true}`；只取消同一 requestId 的回放，无匹配也可返回 settled；非法参数为 `-32602`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `request_wrap_up` | `sessionId`、`remainingSeconds:1..10800整数`、`turnId?` | `{ok:true,deduplicated?:true}`；否则 `{error:"session_not_found"/"no_active_turn"/"turn_mismatch"/"invalid_remaining_seconds"}`；向当前轮注入收尾预算，不新开一轮。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `inject` | `sessionId`；`text:string` 与 `prompt:ContentBlock[]` 二选一；旧 text 格式可有 `resources:array`；结构化 prompt 必须有 `injectionId` 且禁止 resources；`_meta?` 为输入上下文 | `{ok:true,injectionId,status:"pending"}`，重复则附 `deduplicated:true` 和当前收据状态；无会话/非法输入返回 `error` 字符串。收据状态为 `pending/taken/injected/cancelled/discarded`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`InjectionStatus`（`box_agent/injections.py:125`） |
| `cancel_inject` | `sessionId`、`injectionId` | `{ok:bool}`；无会话/空 ID 返回 `error`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `list_skills` | 无必填参数 | `{skills:SkillMetadata[]}`，结构见 §8.2，无加载器时为空数组。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `goal` | `sessionId`；`action` 默认 `get`（`status` 别名），其他为 `set/create/pause/resume/complete/progress/block/clear`；按操作传 `objective,evidence,progress,blocked_reason/blockedReason,completed_by/completedBy,status?` | `{ok:true,goal:Goal/null}`；`Goal={objective,status,createdAt,updatedAt,evidence:string[],progress:string[],blockedReason:string/null,completedBy:string/null}`。set 状态为 `active/paused/complete/blocked`；缺目标、空原因、非法动作等返回 `error`。 | `BoxACPAgent._apply_goal_action`（`box_agent/acp/__init__.py:5118`）、`BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`goal_payload`（`box_agent/agent.py:172`） |
| `memory_proposal_list` | `sessionId?`、`includeCooldown?:bool`、`includePlan?:bool` | `{candidates:[{id,content,hits,confidence,created,last_used,last_proposed}],plan?}`；无可用本地记忆为空列表。`plan={currentCore,newCore,consumedEntryIds:string[],rationale,candidateRevisions:{条目ID:SHA256}}`。 | `BoxACPAgent._memory_proposal_list`（`box_agent/acp/__init__.py:5996`） |
| `memory_proposal_apply` | `sessionId?`；旧格式 `decisions:{条目ID:"pin"/"skip"/"reject"}`；整合格式 `plan` 与 `decision:"apply"/"reject"/"skip"` | 旧格式 `{pinned,rejected,skipped,core}`；整合格式按分支返回 `{applied,consumed,core}`、`{rejected,core}` 或 `{skipped:1,core}`。非法决策/计划/会话/记忆状态返回 `error`。 | `BoxACPAgent._memory_proposal_apply`（`box_agent/acp/__init__.py:6111`） |
| `permissions/rules` | `sessionId,action:list/reload/approve/revoke,entryId?,expectedFingerprint?` | `{generation,entries,diagnostics}`；条目与结构化错误见 §12 | `PermissionRulesRuntime`（`box_agent/permission_rules.py:57`）、`manage_session_rules`（`box_agent/session_control.py:53`）、`BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `hooks/commands` | `sessionId,action:list/reload/approve/revoke,entryId?,expectedFingerprint?` | `{generation,entries,diagnostics}`；条目含准确command供宿主审批，见 §13 | `CommandHookRuntime`（`box_agent/command_hooks.py:126`）、`manage_session_rules`（`box_agent/session_control.py:53`）、`BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `project/instructions/list`、`project/instructions/read`、`project/instructions/write` | `sessionId`；read 加 `id`；write 加 `id,content,expectedRevision` | list为`{revision,sources,diagnostics}`；read为来源字段加content及本来源diagnostics，write为来源字段加content和新revision；见 §14 | `ProjectInstructionRuntime`（`box_agent/project_instructions.py:374`）、`manage_project_instructions`（`box_agent/session_control.py:78`）、`BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `llm/prompt` | `prompt:非空字符串`、`systemPrompt?:string`、`timeoutMs?:number`（默认 30000）、`purpose?`、`workspaceLabel?`；`_meta` 可含 `host_client_info,llm_binding,session_id,turn_id/turnId,title/session_title/sessionTitle,purpose` | 成功 `result` 为 `{text,finishReason,usage:{inputTokens,outputTokens},durationMs}`；业务错误为 `result.error` 中的 `{code,message}`，准备或路由失败可返回顶层 JSON-RPC `error`，见下文错误分层。独立单次、无工具、无记忆、无历史；不创建会话。 | `BoxACPAgent._run_llm_prompt`（`box_agent/acp/__init__.py:5814`） |
| `workspace/list` | 无必填参数 | `{workspaces:[{path,task_type,updated_at}],configPath}`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`WorkspaceProfile`（`box_agent/workspace_registry.py:28`） |
| `workspace/get` | `path:string` | `{workspace:WorkspaceProfile/null,configPath}`，无路径/读取失败返回 `error`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `workspace/set` | `path:string`、`taskType`（或 `task_type`）：`general/code` | `{workspace:WorkspaceProfile,configPath}`；路径会被规范化，错误返回 `error`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`normalize_workspace_path`（`box_agent/workspace_registry.py:41`） |
| `mcp/network_state` | `online:bool`、`initial?:bool` | `{reconnected:int}`；非布尔 online 为 `-32602`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `mcp/config` | `sessionId,action,scope?,name?,config?`，按action校验 | scope管理与脱敏保存事实，完整字段见§15.4。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `mcp/project` | `sessionId,action,name?,expectedFingerprint?` | 项目来源状态、reload、批准/撤销，完整字段及错误见§15.4。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `mcp/status` | 无必填参数 | `{servers:ServerStatus[],loading:bool,configPath:string/null,configPaths:{来源:路径},browser?:object}`，服务器字段见下文。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `mcp/credential/set` | `credentialRef:string`、`headers:dict[string,string]`、`target?:{owner:"user",name}` | `{success:true,affectedServers:string[],target?:{owner:"user",name}}`，失败 `{success:false,error}`。秘密只写入运行时凭据存储，不作为返回值。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`set_mcp_runtime_credential`（`box_agent/tools/mcp_loader.py:2987`） |
| `mcp/credential/clear` | `credentialRef:非空字符串`、`target?` | `{success:true,affectedServers:string[]}` 或 `{success:false,error}`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`） |
| `mcp/reconcile` | `source?:string` | `{success:bool,source,results:array,configPaths}`；结果项有 `name,action,success` 与该连接操作的结果/错误。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`reconcile_mcp_sources`（`box_agent/tools/mcp_loader.py:3768`）、`_reconcile_mcp_sources_locked`（`box_agent/tools/mcp_loader.py:3861`） |
| `mcp/source/replace` | `source:"connector"`、`config:{mcpServers:{名称:配置}}`、`connectorIds?:非空字符串数组` | 同 reconcile；只有 connector 来源可运行时替换，传 connectorIds 时只替换对应连接器范围。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`replace_mcp_source`（`box_agent/tools/mcp_loader.py:3777`） |
| `mcp/reconnect` | `name:非空字符串` | 成功 `{success:true,toolCount,tools:string[],configPath}`；失败 `{success:false,error?,configPath?,superseded?,waitingForCredential?,retryable?}`。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`_reconnect_mcp_server_locked`（`box_agent/tools/mcp_loader.py:3941`） |
| `mcp/disconnect` | `name:非空字符串` | `{success:bool,removedTools:string[],error?,superseded?}`，撤回工具后继续持有未结束的传输清理。 | `BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`）；`disconnect_mcp_server`（`box_agent/tools/mcp_loader.py:2794`） |
| `mcp/apps/snapshot` | `sessionId,toolCallId`；`connectorContext?`、`retryConnection?:bool`、`retryConnectionUsed?:bool` | `{version,resourceUri,tool,arguments,result,retryConnectionUsed?:true}`；从原工具调用的持久化快照读，不重复原工具副作用。 | `McpAppsACP.dispatch`（`box_agent/acp/mcp_apps.py:440`） |
| `mcp/apps/resource` | `sessionId,toolCallId,uri`；`connectorContext?` | MCP 资源读取结果（含 `contents`）；初始 UI 资源附 `resolvedResourceUri`，原 URI 不存在才尝试工具当前 URI，仍不重跑原调用。 | `McpAppsACP.dispatch`（`box_agent/acp/mcp_apps.py:440`） |
| `mcp/apps/call` | `sessionId,toolCallId,interactionId,name,arguments:object`；`connectorContext?` | MCP 工具结果（`content,structuredContent?,isError?` 等），同交互 ID/同签名复用收据，冲突为 `MCP_APP_INTERACTION_CONFLICT`。参数 JSON 最多 256 KiB；中断后的不明副作用为 `MCP_APP_OUTCOME_UNKNOWN`，不声明已回滚。 | `MAX_ARGUMENT_BYTES`（`box_agent/acp/mcp_apps.py:35`）、`McpAppsACP._call`（`box_agent/acp/mcp_apps.py:579`）、`McpAppsACP._execute`（`box_agent/acp/mcp_apps.py:698`） |
| `mcp/apps/cancel` | `sessionId,interactionId` | `{cancelled:bool}`，只取消目标交互。 | `McpAppsACP.dispatch`（`box_agent/acp/mcp_apps.py:440`） |
| `mcp/apps/view` | `sessionId,toolCallId,viewId:string`（最多 128 字符）、`open:bool` | `{}`；登记卡片视图打开/关闭，关闭已休眠会话视图不会唤醒会话。 | `McpAppsACP.dispatch`（`box_agent/acp/mcp_apps.py:440`）；`BoxACPAgent.ext_method`（`box_agent/acp/__init__.py:5205`） |

E02批准一致性契约：整体提升计划增加 `candidateRevisions:{条目ID:SHA256}`，原生 `MemoryPromotionPlan` 对应 `candidate_revisions:tuple[tuple[string,string],...]=()`。生成计划时一并冻结当前核心与所选候选的内容/身份修订；CLI、反向协商和延迟 `memory_proposal_apply` 使用同一复核入口。整体 apply/reject 缺少或不匹配候选修订时抛出原生 `MemoryPromotionConflictError(ValueError)`，不修改任何记忆；核心快照变化时 apply 同样拒绝，reject不要求核心保持不变。延迟RPC明确返回 `error:"promotion_plan_stale"`（无法解析的计划仍为 `invalid_plan`）。CLI显示“记忆提升方案已过期；记忆未修改，请重新取得提议。”；ACP反向协商经当前会话/轮归属的 `session/update` 发送相同 `agent_message_chunk`，附 `_meta.memoryProposal:{status:"stale",code:"promotion_plan_stale"}`。两侧不报告成功或自动批准重新生成的内容。skip不写入；旧逐条决定入口保持独立语义。

候选摘要采用按键排序、无空白分隔的 UTF-8 JSON（`sort_keys=True,separators=(",",":"),ensure_ascii=False`）的 SHA-256。字段为 `id,content,created,source,confidence,topic,session_id,turn_id,trigger,core_status,entry_type,status,error_fingerprint,subject_kind,subject_name,subject_version,lesson,symptom,verification`；排除 `hits,last_used,last_proposed`，因此纯访问或提议时间更新不使已展示的内容修订失效。整体 apply/reject 的校验与写入在同一记忆事务内完成；同目录实例/线程及正常协作进程的锁边界见 [data-model.md](data-model.md) §5.7。

外层事务等待进程锁最多 10 秒；超时抛出 `MemoryTransactionBusyError(TimeoutError)`，延迟RPC返回 `error:"memory_transaction_busy"`。CLI显示“记忆正在更新，本次提升未应用；请稍后重新取得提议。”；ACP反向协商发送同文 `agent_message_chunk`，附 `_meta.memoryProposal:{status:"busy",code:"memory_transaction_busy"}`。CLI与ACP的计划 apply/reject 写入线程经 `run_session_io` 收束后才传播取消，不把取消回执描述为已回滚已启动的写入。

实现与消费定位：`_promotion_candidate_revision`（`box_agent/memory.py:610`）、`MemoryManager._validate_promotion_plan`（`box_agent/memory.py:2175`）、`MemoryPromotionConflictError`（`box_agent/memory.py:572`）、`MemoryTransactionBusyError`（`box_agent/memory.py:580`）、`CLIMemoryProposalNegotiator._negotiate_plan`（`box_agent/cli_memory_proposal.py:116`）、`BoxACPAgent._memory_proposal_apply`（`box_agent/acp/__init__.py:6111`）、`_MemoryProposalNegotiator.negotiate`（`box_agent/acp/__init__.py:7709`）。实际等待窗口、延迟错误和繁忙通知用例分别为 `test_host_approval_wait_preserves_successful_memory_write`（`tests/test_memory_promotion_consistency.py:134`）、`test_delayed_acp_apply_reports_revision_error`（`tests/test_memory_promotion_consistency.py:220`）、`test_busy_commit_notifies_host_without_claiming_application`（`tests/test_memory_promotion_consistency.py:385`）。

`ServerStatus` 包含 `name,owner,configId,connectorId,connectorName,sourcePath,state,transport,toolCount,tools,error,authStatus`，浏览器服务器可附 `browser`。浏览器信息无管理池时为 `{mode:"shared_context"}`，有池时返回池快照，可带进程 `pid,url`。状态响应不含 MCP headers 或认证 token（`get_mcp_status`（`box_agent/tools/mcp_loader.py:2919`））。

MCP Apps 的 `connectorContext` 是本次请求的 `{selected_connector_ids,connector_statuses,connector_status_unavailable}`（兼容 §8.2 的别名），不改会话状态。显式提供时必须有选中列表，最多 100 项；调用/资源读还要求对应连接器处于 connected 且状态可用。Apps 错误统一为 JSON-RPC `-32000`，`data.code` 带机器码；能力/来源绑定变化可返回 `APP_BINDING_EXPIRED` 等，不能拿另一会话或已失效的卡片作为授权（`_error`（`box_agent/acp/mcp_apps.py:40`）、`McpAppsACP._allowed_connectors`（`box_agent/acp/mcp_apps.py:383`）、`McpAppsACP._resolve`（`box_agent/acp/mcp_apps.py:416`））。

#### `llm/prompt` 的错误分层

客户端先检查响应顶层的 JSON-RPC `error`；没有顶层错误时，再检查 `result.error`；两者均无时读取 `result.text` 等成功字段。线上方法名为 `_llm/prompt`。

- **业务错误**：由业务返回对象携带 `{error:{code,message}}`，经 JSON-RPC 包装后位于 `result.error`。例如空 `prompt` 返回 `invalid_args`，不调用模型。
- **准备或路由错误**：尚未转换成业务返回的异常由 ACP 连接层序列化为顶层 `error`。模型绑定归一化发生在轻量调用的业务异常捕获之前；非法 `_meta.llm_binding.source`、`maxTokens:0` 均可在此失败且不调用模型。当前锁定的 `agent-client-protocol==0.12.1` 将这两个例子的 `ValueError` 序列化为 `-32603`、`Internal error` 与 `data.details`；其他协议错误按各自分支处理。

实际生产入口为 `BoxACPAgent._run_llm_prompt`（`box_agent/acp/__init__.py:5814`），绑定准备经 `BoxACPAgent._utility_llm_for_meta`（`box_agent/acp/__init__.py:1767`）调用 `_normalize_llm_binding`（`box_agent/acp/__init__.py:520`）。ACP SDK 的扩展路由将请求交给 `ext_method`，连接层 `Connection._execute_request` 负责包装 `result` 或顶层 `error`。

业务错误的完整请求：

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "_llm/prompt",
  "params": {
    "prompt": ""
  }
}
```

对应响应：

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "result": {
    "error": {
      "code": "invalid_args",
      "message": "prompt must be a non-empty string"
    }
  }
}
```

绑定准备错误的完整请求：

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "method": "_llm/prompt",
  "params": {
    "prompt": "synthetic input",
    "_meta": {
      "llm_binding": {
        "source": "invalid",
        "model": "synthetic-model"
      }
    }
  }
}
```

对应响应：

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "error": {
    "code": -32603,
    "message": "Internal error",
    "data": {
      "details": "unsupported llm_binding source: invalid"
    }
  }
}
```

### 8.4 推送、反向请求与 `rawOutput`

`session/update` 外层为 `{sessionId,update}`，`update.sessionUpdate` 决定载荷类型：

| `sessionUpdate` | 字段/来源 | 源码位置 |
| --- | --- | --- |
| `agent_message_chunk` | `content:ContentBlock`，助理正文分块；可附消息显示 `_meta`。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `agent_thought_chunk` | `content:ContentBlock`，思考分块。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `user_message_chunk` | `content:ContentBlock`，用户消息回放；注入消息实时通过 `agent_message_chunk` 中的注入标记显示，其收据另走 inputStatus。 | `BoxACPAgent._replay_session_history`（`box_agent/acp/__init__.py:3443`）、`BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `tool_call` | `toolCallId,title,kind,rawInput`；`kind` 常为 `execute/other`；工具名与任务/轮 ID 可放 `_meta:{tool_name,task_id,turn_id}`。合成的计划、进度、统计也使用工具通知。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `tool_call_update` | `toolCallId,status:"completed"/"failed",content:[工具内容块],rawOutput?`；结构化输出表见下方。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `session_info_update` | `_meta:{turn_id,cleanup_complete:true}`，或 `{turn_id,cleanup_failed:true,cleanup_retryable:true,cleanup_error_code:"RESOURCE_CLEANUP_UNCONFIRMED"}`；与逻辑轮取消回执分离。 | `BoxACPAgent._notify_cleanup_status`（`box_agent/acp/__init__.py:2225`） |

推送 `_meta` 的已用字段：

| 字段 | 结构/作用 | 源码位置 |
| --- | --- | --- |
| `turn_id` | 当前推送所有者的轮 ID；旧运行失去所有权后不向新轮发送输出。 | `BoxACPAgent._send`（`box_agent/acp/__init__.py:7400`） |
| `messageDisplay` | `{version:1,messageId,outputId}`；最终消息集合由 prompt 回执确认。 | `MessageDisplay.observe`（`box_agent/acp/message_display.py:41`） |
| `replay,eventId,turnId,turnStatus` | 回放时分别为 `true`、持久化序号与分块索引组成的 ID、原轮 ID、已保存/恢复的轮状态；可附 `replayRequestId`、`toolOutcomeUnknown:true`、`inputKind:"user_supplement"`、`inputId`。 | `BoxACPAgent._replay_session_history`（`box_agent/acp/__init__.py:3443`） |
| `inputStatus` | `{injectionId,status}`，通知注入收据变化；非 injected 状态也会发出，不能仅按用户正文猜测输入是否已采用。 | `BoxACPAgent._prompt_for_session`（`box_agent/acp/__init__.py:4081`）、`BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `mcpApp` | `{version,resourceUri,title?}`，有有效快照的工具调用才附带；title 最多 256 字符。 | `McpAppsACP.marker`（`box_agent/acp/mcp_apps.py:363`） |
| `mcpAppFollowup` | 成功的 `mcp_app_followup` 结果附 `{type:"mcp_app_followup",toolCallId,active:bool}`，恰为这三键；`stopped/cancelled/expired/unavailable/turn_ended` 状态为 false。可与 `mcpApp` 共存。 | `McpAppFollowupTool._invoke_validated`（`box_agent/tools/mcp_app_followup.py:589`）→ `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`）；消费断言：`test_progress_streams_and_stop_and_report_share_one_model_response`（`tests/test_acp_mcp_app_followup.py:147`） |
| `memoryProposal` | 提升计划过期为 `{status:"stale",code:"promotion_plan_stale"}`，事务锁超时为 `{status:"busy",code:"memory_transaction_busy"}`；随相应 `agent_message_chunk` 说明本次未应用、需要重新取得提议，继承当前会话/轮的输出归属。 | `_MemoryProposalNegotiator.negotiate`（`box_agent/acp/__init__.py:7709`）；消费断言：`test_host_approval_wait_preserves_successful_memory_write`（`tests/test_memory_promotion_consistency.py:134`）、`test_busy_commit_notifies_host_without_claiming_application`（`tests/test_memory_promotion_consistency.py:385`） |

MCP App跟进的内部排序（D42）：请求开始时间 `started_at` 为主序；时间相同时使用观察首次到达时分配的稳定序号。配置重选、确认与消费不能重新分配序号；严格更旧请求仍不得覆盖较新状态。同请求同内容保持去重，同时间的有效变化必须可交付；路径重选、多个请求的聚合及停止/取消沿原语义。序号只服务内部比较，不写入工具回执或ACP载荷。验证使用显式相同时间戳与有界驱动，不能靠增加sleep或改生产时钟掩盖丢失。

排序键与消费定位：`Observation.order_key`（`box_agent/tools/mcp_app_followup.py:98`）、`McpAppObservations.observe`（`box_agent/tools/mcp_app_followup.py:212`）、`McpAppObservations.configure`（`box_agent/tools/mcp_app_followup.py:242`）、`McpAppObservations.acknowledge`（`box_agent/tools/mcp_app_followup.py:258`）、`McpAppObservations.consume_update`（`box_agent/tools/mcp_app_followup.py:286`）。相同时间的形状变化及重选用例：`test_new_result_shape_is_delivered_without_overwriting_state_and_can_be_selected`（`tests/test_mcp_app_followup.py:455`）、`test_refined_paths_merge_delivered_categories_without_replaying_them`（`tests/test_mcp_app_followup.py:733`）。

`rawOutput` 并非一律为对象。工具本来返回字典时保留它的字段及 `type`，加可用的 `task_id/taskId,turn_id/turnId`；artifact 或 `file_changes_version:1/2` 结果另补 `session_id/sessionId`。有策略决定则加 `policy_decision`。非字典工具结果在无策略时为文本字符串，有策略时为 `{type:"tool_result",text,policy_decision}`。中间目录中的 artifact 转为 `intermediate_asset`，不作为正式交付物（`_tool_result_raw_output`（`box_agent/acp/__init__.py:954`））。

| `rawOutput.type` | 已组装的字段 | 源码位置 |
| --- | --- | --- |
| `artifact` | `kind,placement,filename,rel_path,abs_path,uri,mime,size,sha256,produced_at,tool_call_id`；可选 `description,layout_id,edit_mode` 与会话/任务/轮双命名 ID。注册修订时另有 `artifact_id/artifactId,artifact_revision_id/artifactRevisionId,manifest_path`，`sha256` 为登记的完整摘要。 | `_artifact_envelope`（`box_agent/acp/__init__.py:303`） |
| `plan_snapshot` | `version:1,plan:object/null,summary:{steps,verification,risks,assumptions},action?`；plan 保留计划工具对象。 | `_plan_snapshot`（`box_agent/tools/plan_tool.py:80`）；`BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `context_compaction` | `version:1,status:"completed"`；仅实际resource_shedding非空时增`mode,summary_calls,resource_shedding`，字段见§19.1；无卸载时原payload不变。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `agent_progress` | `step:int,content:string`。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `expert_team_progress` | `event:"team_start"`、`team:{id,name,revision,execution_mode}`、`leader:object/null,members:object[],workflow:string[],visible_rules:string[]`；可选 `orchestration`。只发送公开进度字段，内部规则不进入该载荷。 | `ExpertTeamProfile.progress_payload`（`box_agent/experts.py:651`）→ `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`）；消费断言：`test_acp_prompt_emits_expert_team_progress_without_internal_rules`（`tests/test_experts.py:397`） |
| `llm_output` | `messageDisplay,step,content,thinking,tool_calls,finish_reason,usage,provider_request_id`，可空项沿事件保留。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `agent_activity_v1` | 原活动 payload 加 `type,step`，用于模型流的活动状态；不当作最终正文。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `web_search` | WebSearchEvent 的 payload 原字段加 `type`，同时用于主与子代理搜索通知。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `skills_usage` | `skills:string[],current:string`；显式预载路径可附 `activationSource:"explicit"`。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `turn_usage` | `version:3,sessionId/session_id,acpSessionId,taskId/task_id,turnId/turn_id,skills,skillInvocations,tools:[{name,count}],mcp:[{server,tool,name,count}],tokenUsage:{promptTokens,completionTokens,totalTokens,calls,cachedTokens?},current?`；cachedTokens 仅有真实提供方统计时输出。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `turn_usage.skillInvocations[]` | `invocationId,skillName,activationSource,status:"succeeded",usageRole`；依赖项有 `dependencyOf`，已知时有 `skillSource,skillVersion,instructionDigest`；专家/团上下文可附 `contextExpertId/contextTeamId`。同一轮同 Skill 去重。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `follow_up_suggestions` | `suggestions:string[]`。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `sub_agent_progress` | 公共 `parent_tool_call_id,sub_agent_id,task_preview,title,event`。`step_start` 加 `step,max_steps`；`tool_start` 加 `tool_name`；`tool_result` 加 `tool_name,success` 及可用文件变更回执；`artifact` 加产物字段；`error` 加 `message`；`agent_progress` 加 `step,content`；`llm_output` 加对应模型输出字段。未知嵌套事件只保留事件类名。 | `BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |
| `structured_image_attachment_result` | 无原始结构化结果时的附件回执 `{success:bool,imageCount:int,content:string}`。 | `BoxACPAgent._run_image_attachment_tool`（`box_agent/acp/__init__.py:3596`） |

文件工具的 `start_line,diff,file_changes_version,file_changes` 等领域字段沿 `ToolCallResult.raw_output` 传递，ACP 不重算差异。工具自身定义的其他 `type` 同样保留；上表列的是 ACP 组装/转发的公共种类，不限制第三方 MCP 或插件结果的扩展字段。

| Agent → 宿主的方法 | 请求/通知与返回 | 源码位置 |
| --- | --- | --- |
| `session/request_permission` | 标准反向请求：`sessionId,toolCall:{toolCallId,rawInput:permission_request},options:[{optionId,name,kind}]`。临时许可用 `optionId:"approve",kind:"allow_once"`，会话许可用 `approve_session/allow_always`，拒绝用 `reject/reject_once`；根据 temporary/persistent_supported 提供旧选项；T02 的独立 `approve_rule/allow_always` 仅在 persist_rule_supported 为真且 suggested_rule 可用时提供，不改 approve_session 含义（§12）。宿主返回 allowed outcome 的 optionId；取消、未知选项、120 秒超时按拒绝处理。permission_request 字段见 §9.3。 | `_PermissionNegotiator._negotiate_once`（`box_agent/acp/__init__.py:7553`） |
| `session/request_permission`（计费确认） | 同一标准 RPC，独立 `rawInput:{scope:"billing",requested_scope,turn_id,invocation_id}`，恰为这四键；`invocation_id` 等于本次 `toolCallId`。选项为 `approve/allow_once`、`approve_session/allow_always`、`reject/reject_once`；120 秒超时、取消、运行失活或非批准结果均不放行。该载荷不是普通 `PermissionRequestEvent` 的字段集合。 | `BillingConfirmation._request_approval`（`box_agent/acp/billing.py:39`）；消费断言：`test_acp_image_permission_waits_and_finishes_in_same_turn_with_full_access`（`tests/test_billing_confirmation.py:122`） |
| `_session/memory_proposal` | `{sessionId,proposals:[{id,content,hits,confidence}],plan?:{currentCore,newCore,consumedEntryIds,rationale,candidateRevisions}}`；返回旧格式 decisions 或 plan decision，枚举见 §8.3。宿主不支持、失败或 120 秒超时，全部跳过；旧计划被批准后过期的处理与通知见 §8.3。 | `_MemoryProposalNegotiator.negotiate`（`box_agent/acp/__init__.py:7709`） |
| `_session/skillhub_search` | `{sessionId,query,gapType,limit}`（limit 默认 3）；成功消费 `{status:"found",items:[{id,slug,name,description?,publisherDisplayName?,currentVersion?,platforms?,riskLabels?,downloadCount?}]}`，候选归一化后最多 3 项；不可用为 `{status:"unavailable"}`。 | `BoxACPAgent._request_skillhub_search`（`box_agent/acp/__init__.py:7468`）；`_normalize_candidate`（`box_agent/tools/skillhub_search_tool.py:104`）、`SkillHubSearchTool.execute.search_queries`（`box_agent/tools/skillhub_search_tool.py:334`） |
| `_session/skillhub_install` | `{sessionId,skillId,slug,displayName,publisherDisplayName,version}`；响应消费 `status:"installed"/"already_installed"`、`skill?:{name?,slug?}`；其他状态按失败/不可用处理，可带 `error`。安装后刷新本地目录，宿主声明 installed 不代替 Skill 可见性验证。 | `BoxACPAgent._request_skillhub_install`（`box_agent/acp/__init__.py:7494`）；`SkillHubInstallTool.execute`（`box_agent/tools/skillhub_install_tool.py:92`） |
| `_session/runtime_environment` | `{sessionId,capability:"python"/"node"/"git"/"browser"/"chromium",action:"status"/"ensure"}`；工具的 load 先发 status 再本地探测。宿主返回对象含 `status` 及可选 `env,error`、运行时进度/诊断字段；env 按白名单用于运行环境，不进入模型结果。status 读取超时 30 秒，ensure 600 秒。 | `BoxACPAgent._new_session`（`box_agent/acp/__init__.py:2543`）；`RuntimeEnvironmentTool`（`box_agent/tools/runtime_environment_tool.py:73`）、`RuntimeEnvironmentTool.execute`（`box_agent/tools/runtime_environment_tool.py:192`） |
| `_session/host_operation_cancel`（通知） | 可取消的上述反向操作先带 `operationId`，取消时通知 `{sessionId,operationId}`；只取消该操作，不取消共享宿主服务。 | `BoxACPAgent._request_host_tool`（`box_agent/acp/__init__.py:7446`） |
| `session/update` 的 `available_commands_update` | 自定义任务命令发布；`availableCommands[]` 与诊断字段见§16.3。初始化和prompt前更新，目录未变不重复发送。 | `BoxACPAgent._publish_custom_commands`（`box_agent/acp/__init__.py:3660`） |
| `_mcp/status_changed`（通知） | `{}`，宿主随后调用 `_mcp/status` 取得完整状态。 | `BoxACPAgent._notify_mcp_status_changed`（`box_agent/acp/__init__.py:1897`） |
| `_history/import_progress`（通知） | `{token,attemptId,stage,completed}`；进程退出通知为 `{token,attemptId,exited:true}`，不把进度推送当作导入成功响应。 | `HistoryImportJobs._progress`（`box_agent/session_import_jobs.py:140`）、`HistoryImportJobs._execute`（`box_agent/session_import_jobs.py:156`） |

### 8.5 契约的现有验证入口

字段校验和幂等/消费路径可沿现有用例定位：`test_edit_keeps_session_and_jsonl_and_survives_restart`（`tests/test_acp_history_edit.py:57`）（修订恢复）、`test_invalid_edits_do_not_append_input_or_revise_history`（`tests/test_acp_history_edit.py:164`）（非法编辑不改历史）、`test_duplicate_edit_cannot_rewind_or_execute_twice`（`tests/test_acp_history_edit.py:187`）（重复请求）、`test_real_stdio_app_roundtrip_keeps_complete_data_out_of_model_and_refreshes_once`（`tests/test_acp_mcp_apps.py:279`）（stdio 往返）、`test_history_recovers_snapshot_and_resources_without_running_tools`（`tests/test_acp_mcp_apps.py:635`）（快照不重跑）、`test_cancel_only_the_named_app_interaction_without_cancelling_conversation`（`tests/test_acp_mcp_apps.py:871`）（定向取消）、`test_app_context_persistence_endpoints_are_removed_and_old_ignorable_events_stay_inert`（`tests/test_acp_mcp_apps.py:1213`）（移除的 context 入口不接受）、`test_saved_result_survives_restart_and_reauthorization_without_reexecuting`（`tests/test_acp_mcp_apps.py:1289`）（重启后去重）、`test_request_connector_context_preserves_session_and_existing_card`（`tests/test_acp_mcp_apps.py:2009`）（请求级连接器上下文）；这些是源码定位，不替代本轮测试结果。

## 9. SDK、事件与机器输出字段

### 9.1 公开名称与入口签名

包根 `box_agent.__all__` 导出 `Agent,AgentClient,AgentEvent,AgentRunOptions,AgentService,ControlCommand,ControlCommandKind,EventEnvelope,BaseHook,FunctionCall,HookManager,LLMClient,LLMProvider,LLMResponse,Message,RunRequest,RunResult,RunControl,PermissionBroker,RunStatus,StopReason,ToolCall,load_hooks`。`box_agent.api` 另公开 `UserInput,RunDeliveryOptions,TerminationKind`。`AgentSession`、`AgentRunHandle` 分别取自独立模块，不从包根导出（`__all__`（`box_agent/__init__.py:40`）；`__all__`（`box_agent/api/__init__.py:16`））。

下表中的 `async` 表示须等待，事件入口是异步迭代器；省略的配置细项在 §9.2 列出，不把内部 kernel/plugin 实现当作稳定 SDK。

| 入口 | 关键签名与所有权 | 源码位置 |
| --- | --- | --- |
| `AgentService` | `AgentService(*,agent_factory=Agent)`；`create_agent(**kwargs)->Agent`；`async start(request:RunRequest,*,session,options=None,delivery_options=None,control=None)->AgentRunHandle`，拒绝活动、已关闭或清理未确认的会话。 | `AgentService.__init__`（`box_agent/agent_service.py:24`）、`AgentService.start`（`box_agent/agent_service.py:45`） |
| `AgentClient` | `AgentClient(session,*,service=None)`；`async start(request,*,options=None,delivery_options=None)->AgentRunHandle`；`async run(...) -> RunResult` 消费本轮结果，不取得调用方 session 的关闭所有权。 | `AgentClient.__init__`（`box_agent/sdk.py:25`） |
| `AgentSession.create` | 同步 `create(*,config,llm_client,system_prompt,tools,workspace_dir=None,token_limit=None,hooks=None,plugins=(),session_log=None,session_projection=None,session_id=None,skill_runtime=未指定,utility=False,allowed_connector_ids_provider=None,connector_discovery=None,agent_factory=Agent,**state)`。 | `AgentSession.create`（`box_agent/agent_session.py:191`） |
| `AgentSession.open` | `async open(*,config,options:SessionOptions=None,host:HostBindings=None,runtime=None,agent_factory=Agent,session_projection=None,**state)`；共享会话装配入口。 | `AgentSession.open`（`box_agent/agent_session.py:275`） |
| `AgentSession` 运行/释放 | `build_run_options(**overrides)->AgentRunOptions`；`run_events(*,options=None)->AsyncIterator[AgentEvent]`；`request_cancel()`；`async aclose()`。 | `AgentSession.build_run_options`（`box_agent/agent_session.py:380`）、`AgentSession.request_cancel`（`box_agent/agent_session.py:397`）、`AgentSession.run_events`（`box_agent/agent_session.py:406`）、`AgentSession.aclose`（`box_agent/agent_session.py:533`） |
| `AgentRunHandle` | `events()->AsyncIterator[EventEnvelope]` 只允许一个事件消费者；`async send(command:ControlCommand)`、`async cancel()`；`async result(*,consume_events=True)->RunResult` 可自动消费结果；取消等待 result 的任务不等于取消 Agent 运行；`async aclose()` 与异步上下文管理器负责结束运行资源。属性 `run_id,is_active,control_state`。 | `AgentRunHandle.run_id`（`box_agent/agent_run.py:81`）、`AgentRunHandle.control_state`（`box_agent/agent_run.py:139`）、`AgentRunHandle.events`（`box_agent/agent_run.py:257`）、`AgentRunHandle.send`（`box_agent/agent_run.py:284`）、`AgentRunHandle.cancel`（`box_agent/agent_run.py:366`）、`AgentRunHandle.result`（`box_agent/agent_run.py:371`）、`AgentRunHandle.aclose`（`box_agent/agent_run.py:394`） |
| `Agent` 构造 | 必填 `llm_client,system_prompt,tools`；可选工作区、上下文/步数/工具并行预算、hooks、思考、记忆提升、截断重试、工具限制、MCP 延迟加载、session_log/session_projection/session_id、plugins/skill_runtime/image_context/tool_interface_version/connector_discovery/require_browser_repl。 | `Agent.__init__`（`box_agent/agent.py:471`） |
| `Agent.run_events` | `run_events(cancel_event=None,*,options=None,force_plan_start=None,require_plan_approval=None,plan_approval=None,pause_after_plan_write=None,artifact_detection_enabled=None)->AsyncIterator[AgentEvent]`；新宿主使用完整 `AgentRunOptions` 注入能力。 | `Agent.run_events`（`box_agent/agent.py:1556`） |
| `Agent.run`、`get_history` | 兼容终端入口 `async run(cancel_event=None,*,force_plan_start=False,require_plan_approval=False,plan_approval=None,pause_after_plan_write=False,artifact_detection_enabled=True,current_turn_text=None)->str`；`get_history()->list[Message]`。 | `Agent.run`（`box_agent/agent.py:1961`）、`Agent.get_history`（`box_agent/agent.py:2018`） |
| `RunControl` | 无参构造；`request_pause/request_resume/request_cancel()`；`async checkpoint()->bool`；属性 `state,cancelled,has_pending_cleanup,cleanup_failed,cleanup_confirmed,needs_runtime_replacement`；`async wait_cleanup(timeout:float)->bool`。暂停是协作状态，不保证打断已在执行的外部操作。 | `RunControl`（`box_agent/run_control.py:22`）、`RunControl.state`（`box_agent/run_control.py:50`）、`RunControl.has_pending_cleanup`（`box_agent/run_control.py:109`）、`RunControl.wait_cleanup`（`box_agent/run_control.py:159`）、`RunControl.checkpoint`（`box_agent/run_control.py:199`） |
| `PermissionBroker` | `PermissionBroker(*,run_id,on_request,grant_store=None)`；`async negotiate(permission_request:Mapping)->bool`；`async respond(command:ControlCommand)->bool`；`cancel()`、`async aclose()`；结果消费模式通过 `use_result_only()` 走宿主回调。 | `PermissionBroker`（`box_agent/run_control.py:226`）、`PermissionBroker.use_result_only`（`box_agent/run_control.py:247`）、`PermissionBroker.aclose`（`box_agent/run_control.py:271`）、`PermissionBroker.negotiate`（`box_agent/run_control.py:322`）、`PermissionBroker.respond`（`box_agent/run_control.py:377`） |
| `LLMClient` | 构造 `LLMClient(api_key,provider=ANTHROPIC,api_base="https://api.anthropic.com",model="claude-sonnet-4-20250514",retry_config=None,max_output_tokens=64000,auth_token="",auth_file="",timeout=600,reasoning_effort_when_disabled=None,max_request_body_bytes=None,image_input=None,context_window=None)`；`async generate(messages,tools=None,*,thinking_enabled=False,max_output_tokens=None,session_id="",turn_id="",title="Box-Agent",call_kind="")->LLMResponse`；同参数 `generate_stream()->AsyncIterator[StreamEvent]`；`async aclose()`。 | `LLMClient.__init__`（`box_agent/llm/llm_wrapper.py:164`）、`LLMClient.aclose`（`box_agent/llm/llm_wrapper.py:259`）、`LLMClient.generate`（`box_agent/llm/llm_wrapper.py:353`）、`LLMClient.generate_stream`（`box_agent/llm/llm_wrapper.py:454`） |
| `BaseHook` | 异步关键字回调 `on_agent_start(messages,tools,max_steps)`、`on_step_start(step,max_steps)`、`on_llm_response(response)`、`on_tool_start(tool_call_id,tool_name,arguments)->dict/None`、`on_tool_result(tool_call_id,tool_name,success,content,error)->(content,error)/None`、`on_step_end(step,elapsed_seconds,total_elapsed_seconds)`、`on_done(stop_reason,final_content)`、`on_error(message,is_fatal,exception)`。 | `BaseHook`（`box_agent/hooks.py:44`） |
| `HookManager`、`load_hooks` | `HookManager(hooks=None)`、`add(hook)`、`hooks` 属性及对应 `fire_*` 异步派发；`load_hooks(class_paths:list[str])->list` 加载 Python Hook。 | `HookManager`（`box_agent/hooks.py:122`）、`load_hooks`（`box_agent/hooks.py:289`） |

原公开对象的其余直接入口按用途列在下表；字段以当前声明为准，带下划线的准备参数和 kernel/plugin 内部实现不因此成为新 SDK 承诺。

| 对象/用途 | 方法与边界 | 源码位置 |
| --- | --- | --- |
| `AgentSession` 输入 | `async add_user_input(value, **kwargs)`；接纳字符串或 `UserInput`，准备期由会话持有，命令/MCP 资源沿共享异步服务处理 | `AgentSession.add_user_input`（`box_agent/agent_session.py:161`） |
| `AgentSession` 运行句柄 | 只读属性 `run_handle:AgentRunHandle`；引用当前会话已有运行控制对象，不创建新的运行或所有权 | `AgentSession.run_handle`（`box_agent/agent_session.py:153`） |
| `Agent` 输入 | `async aadd_user_input(value, **kwargs)`、`async aadd_user_message(content, *, image_content=None, image_source="user_upload", image_context_eligible=True, host_connector_status=None, input_facts=None, ...)`；同步 `add_user_input/add_user_message` 保留兼容，但需要异步项目服务、命令或资源准备时明确拒绝；`accepted_input(value)` 返回已接受事实或 None，同 ID 不同指纹报冲突 | `Agent.aadd_user_input`（`box_agent/agent.py:998`）、`Agent.aadd_user_message`（`box_agent/agent.py:1137`）、`Agent.add_user_message`（`box_agent/agent.py:1221`）、`Agent.accepted_input`（`box_agent/agent.py:1079`） |
| `Agent` 注入与释放 | `inject(content)`、`async ainject(content)`、`async prepare_injected_input(message, injection)`、`async aclose()`；关闭前须收束活动运行 | `Agent.inject`（`box_agent/agent.py:1487`）、`Agent.ainject`（`box_agent/agent.py:1496`）、`Agent.prepare_injected_input`（`box_agent/agent.py:1207`）、`Agent.aclose`（`box_agent/agent.py:1090`） |
| `Agent` 历史/指令 | `restore_session_projection(projection)`、`seed_continuation_messages(messages, *, model_round=0)`、`clear_history()`；`set_system_prompt(system_prompt, *, preserve_child_prompt=False)`、`set_child_system_prompt(system_prompt)` | `Agent.restore_session_projection`（`box_agent/agent.py:747`）、`Agent.seed_continuation_messages`（`box_agent/agent.py:1301`）、`Agent.clear_history`（`box_agent/agent.py:1512`）、`Agent.set_system_prompt`（`box_agent/agent.py:871`）、`Agent.set_child_system_prompt`（`box_agent/agent.py:866`） |
| `Agent` Skill | `update_skill_catalog(selector,user_input,*,refresh=False)`、`activate_skill_instructions(skill_name,skill_prompt)`、`deactivate_skill_instructions(skill_name)`、`clear_active_skill_instructions()`、`restore_active_skill_instructions(skills)`、`active_skill_diagnostics()` | `Agent.update_skill_catalog`（`box_agent/agent.py:880`）、`Agent.activate_skill_instructions`（`box_agent/agent.py:920`）、`Agent.deactivate_skill_instructions`（`box_agent/agent.py:933`）、`Agent.clear_active_skill_instructions`（`box_agent/agent.py:942`）、`Agent.restore_active_skill_instructions`（`box_agent/agent.py:963`）、`Agent.active_skill_diagnostics`（`box_agent/agent.py:972`） |
| `Agent` 目标 | `set_goal(objective,*,evidence=None,progress=None,blocked_reason=None,completed_by=None)`、`pause_goal()`、`resume_goal()`、`complete_goal(*,evidence=None,progress=None,completed_by=None)`、`update_goal_progress(progress,*,evidence=None)`、`block_goal(blocked_reason,*,evidence=None)`、`clear_goal()`、`restore_goal(payload)` | `Agent.set_goal`（`box_agent/agent.py:1352`）、`Agent.pause_goal`（`box_agent/agent.py:1379`）、`Agent.resume_goal`（`box_agent/agent.py:1388`）、`Agent.complete_goal`（`box_agent/agent.py:1398`）、`Agent.update_goal_progress`（`box_agent/agent.py:1419`）、`Agent.block_goal`（`box_agent/agent.py:1434`）、`Agent.clear_goal`（`box_agent/agent.py:1455`）、`Agent.restore_goal`（`box_agent/agent.py:1462`） |
| `Agent` 运行装配 | `default_run_options()`；`thinking_enabled` 可读写、`default_thinking_enabled` 只读；`set_permission_negotiator/set_memory_extractor/set_memory_proposal_negotiator` 注入现有宿主服务 | `Agent.default_run_options`（`box_agent/agent.py:1533`）、`Agent.thinking_enabled`（`box_agent/agent.py:801`）、`Agent.default_thinking_enabled`（`box_agent/agent.py:1075`）、`Agent.set_permission_negotiator`（`box_agent/agent.py:1500`）、`Agent.set_memory_extractor`（`box_agent/agent.py:1504`）、`Agent.set_memory_proposal_negotiator`（`box_agent/agent.py:1508`） |
| `AgentRunHandle` 驱动 | `for_run(*,state,run_id,events_factory,command_sink=None,control=None,permission_broker=None,delivery_options=None)`；同步 `request_cancel()`、`async publish(payload)`；兼容属性/转接 `state,agent,config,cancelled,inject_queue,turn_active,current_turn_id,goal,explicitly_allowed_skill_names,skill_selector,skill_runtime_context,preloaded_skill_names,preloaded_skill_hashes,preloaded_skill_attributions,build_run_options(**overrides)` 仍引用原状态，不创建第二个 Session | `AgentRunHandle.for_run`（`box_agent/agent_run.py:56`）、`AgentRunHandle.state`（`box_agent/agent_run.py:95`）、`AgentRunHandle.request_cancel`（`box_agent/agent_run.py:345`）、`AgentRunHandle.publish`（`box_agent/agent_run.py:353`） |
| `RunControl` 资源归属 | `cancel_task(task,message=None)`、`async read_kernel_event(events)`、`own_invocations(stop)`、`retain_timed_out_tool(task)`、`mark_cleanup_failed(owner=None)`、`clear_cleanup_failure(owner)`、`retain_cleanup_task(task,*,owner=None)`、`async finish_cancelled_turn()`、`async wait_cancelled()`、`async run_until_cancelled(operation,*,cancelled_result)` | `RunControl.cancel_task`（`box_agent/run_control.py:39`）、`RunControl.read_kernel_event`（`box_agent/run_control.py:83`）、`RunControl.own_invocations`（`box_agent/run_control.py:95`）、`RunControl.retain_cleanup_task`（`box_agent/run_control.py:138`）、`RunControl.finish_cancelled_turn`（`box_agent/run_control.py:172`）、`RunControl.run_until_cancelled`（`box_agent/run_control.py:180`） |
| `PermissionBroker` 绑定 | `bind_run(*,run_id,grant_store,control=None)`、`set_event_sink(sink)`；原 negotiate/respond/cancel/close 见上表 | `PermissionBroker.bind_run`（`box_agent/run_control.py:276`）、`PermissionBroker.set_event_sink`（`box_agent/run_control.py:316`） |
| `LLMClient` 局部策略/计量 | `for_reasoning_effort(effort)`、`for_raccoon_thinking_level(level)`、`with_reasoning_policy(*,reasoning_effort=None,raccoon_thinking_level=None)`、`for_model(model,*,max_output_tokens=None)`；`estimate_text_tokens(text)`、`preflight_image_request(messages,tools=None,*,thinking_enabled=False,stream=True)`；只读 `token_count_identity` 与可读写 `retry_callback`。调用局部模型授权仍由 §16–17 的绑定服务检查 | `LLMClient.with_reasoning_policy`（`box_agent/llm/llm_wrapper.py:283`）、`LLMClient.for_model`（`box_agent/llm/llm_wrapper.py:304`）、`LLMClient.estimate_text_tokens`（`box_agent/llm/llm_wrapper.py:271`）、`LLMClient.preflight_image_request`（`box_agent/llm/llm_wrapper.py:343`） |

`HookManager.fire_agent_start/fire_step_start/fire_llm_response/fire_step_end/fire_done/fire_error/fire_tool_start/fire_tool_result` 对应上表八个 BaseHook 回调；命令 Hook 不新增 BaseHook 方法，其独立门见 §13（`HookManager.fire_agent_start`（`box_agent/hooks.py:143`）、`HookManager.fire_tool_result`（`box_agent/hooks.py:242`））。

#### 3b集中修复规格：输入与生命周期（D59/D61）

输入准备任务和其拥有的IO属于会话。close先进入拒绝新工作的状态，再取消或等待尚未接纳的准备及全部owned IO收束，之后才派发SessionEnd、释放资源并返回；已经持久接纳的输入事实必须保留，不能用清空历史补救关闭竞态。`AgentService.start`的预留、输入接纳与运行句柄发布受同一会话生命周期约束，close返回后不得再接纳输入或发布handle（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-E03）。

同步SDK入口只在不需要异步准备时接纳；普通文件输入若需要局部项目指令准备，须在接纳前明确拒绝并提示使用现有异步入口，不能先记录已接纳事实。纯文本兼容及已接纳ID的幂等返回保持；异步准备失败或取消不能留下半接纳输入。fresh同步Hook探测复用§13的D53活动来源选择，只判断是否需要异步服务，不执行Hook（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R09/R14）。

ACP交出旧state前，须保留本session ID与workspace拥有的权限、命令Hook和active instruction内存快照。候选重开失败或取消后，同ID重试仍继承这些快照；只有候选成功发布或宿主明确关闭时才按归属释放，不跨ID/workspace串用，不借重开隐式reload磁盘。事件reason与是否恢复Skill/Session Log分开控制，不能为修正reason重复恢复历史（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R05/R10）。

### 9.2 运行 DTO 与配置字段

| 类型 | 字段与约束 | 源码位置 |
| --- | --- | --- |
| `RunRequest` | `run_id:非空字符串,session_id:非空字符串,user_message?:非空字符串,metadata:Mapping={}`,`user_input?:UserInput,command_invocation?:dict/null=None`；message 与 input 互斥，两者都不提供允许继续已有历史。metadata 复制为只读映射；命令快照按§16验证并与原输入匹配；`to_dict()` 省略为空的 input 与 command_invocation，保持旧形状；`user_text` 返回原文本投影。宿主内部 `metadata.explicit_skill_invocation=true` 仅用于显式Skill入口。 | `RunRequest`（`box_agent/api/run.py:85`）、`RunRequest.__post_init__`（`box_agent/api/run.py:95`）、`RunRequest.to_dict`（`box_agent/api/run.py:116`） |
| `UserInput` | `blocks:tuple[dict,...],context:dict={},input_id:string/null=None`；块类型与上下文见 §8.1/§8.2。`text(text,*,input_id=None)` 构造文本输入；`fingerprint()` 对 blocks/context 求指纹，不含 input_id；`to_dict()` 输出三字段。 | `UserInput`（`box_agent/api/input.py:13`） |
| `ControlCommand` | `kind:ControlCommandKind,request_id:string/null=None,payload:Mapping={}`；kind 为 `cancel/pause/resume/inject_message/permission_response`。工厂 `cancel/pause/resume()`；`permission_response(request_id,*,approved=None,option_id=None,feedback=None)` 至少提供 approved/option_id 之一；`option_id="approve_rule"` 是保存精确规则的新增选择，payload 为 `{option_id}`，请求 ID 及支持位须匹配（§12）；可选 `feedback` 非空时附在本次最终模型工具结果，空白不写入 payload，不保存为规则或授权；`inject_message(content:str/UserInput,*,injection_id=None)` 生成 `{content}` 或 `{input}` payload。 | `ControlCommandKind`（`box_agent/api/run.py:12`）、`ControlCommand`（`box_agent/api/run.py:131`） |
| `EventEnvelope` | `run_id,event_id` 为非空字符串，`sequence:正整数,payload:Any`；`to_dict()` 加 `event_type`（实际事件类名）。 | `EventEnvelope`（`box_agent/api/run.py:210`） |
| `RunResult` | `run_id,status,stop_reason,final_content,usage:Mapping[str,int]={},artifacts:tuple[Mapping,...]=(),error:Mapping/null=None,execution_result:Mapping/null=None,termination_kind`；后者由 stop_reason 派生，不由调用方传入；execution_result 为最后一次任务结果工具的原始结果。 | `RunResult`（`box_agent/api/run.py:233`） |
| `RunStatus`、`TerminationKind` | status 为 `completed/cancelled/failed/waiting_for_user`；termination 为 `normal/budget_exhausted/interrupted/cancelled/waiting_for_user/failed/unknown`。`end_turn`→normal，`max_steps/max_tokens`→budget_exhausted，其余原生停止原因对应同名/failed，未知→unknown。 | `RunStatus`（`box_agent/api/run.py:22`）、`TerminationKind`（`box_agent/api/run.py:31`）、`classify_termination`（`box_agent/api/run.py:43`） |
| `RunDeliveryOptions` | `max_events=1024,max_bytes=4194304,congestion_timeout_seconds=30.0`；须为正且有限，布尔值不作为数字接收。 | `RunDeliveryOptions`（`box_agent/api/delivery.py:7`） |
| `AgentRunOptions` 模型/宿主 | 必填 `llm`；可选 `summary_llm,is_cancelled,logger,permission_negotiator,hooks,memory_manager,memory_extractor`（默认 None）；`memory_turn_id,session_id,turn_id,title` 默认空字符串；`inject_queue` 默认 None。 | `AgentRunOptions`（`box_agent/agent.py:93`） |
| `AgentRunOptions` 执行 | `force_plan_start=False,require_plan_approval=False,plan_approval=None,plan_start_text=None,pause_after_plan_write=False,max_tool_calls=None,max_delegated_tool_calls=None,web_search_total_limit=None,no_progress_limit=None,artifact_detection_enabled=True,artifact_root_dir=None`；最后一项弃用且忽略。 | `AgentRunOptions`（`box_agent/agent.py:93`） |
| `AgentRunOptions` 集成 | `cache_fingerprint_context=None,cache_fingerprint_sink=None,current_turn_text=None,kernel_services=None,run_control=None,plugins=(),initial_context_transition=None,completion_checks_enabled=True,user_stop_requested=None,compact_engine=None`。 | `AgentRunOptions`（`box_agent/agent.py:93`） |
| `SessionOptions` 普通字段 | `workspace_dir=None,token_limit=None,utility=False,profile="python",sandbox_mode=False,non_interactive=True,session_mode=None,allow_full_access=None,permission_mode=None,effective_policy=None,workspace_layout=None,process_owner_id=None,shell_python_path=None,follow_up_suggestions_enabled=False,state={}`；state 为每实例独立字典。 | `SessionOptions`（`box_agent/session_context.py:23`） |
| `SessionOptions` keyword-only | `resume_session_log=False,project_service_start_reason=None,code_checkpoints=False,memory_tenant_id=None,memory_user_id=None,auto_resolve_decisions=False,extra_allowed_directories=(),extra_mcp_sources=(),mcp_config=None,allowed_tool_rules=(),disallowed_tool_rules=()`；这十一项只能用关键字传入。mcp_config 是完整 MCP 对象或 null；code_checkpoints 的日志要求与默认关闭见 §18。 | `SessionOptions`（`box_agent/session_context.py:23`） |
| `SessionOptions` 项目服务reason（D59） | 可选内存字段 `project_service_start_reason`，类型为`Literal["startup", "resume", "reconfigure"]`或None，默认None，仅关键字传入，None沿原推导；非法显式值由构造器拒绝。磁盘恢复用resume、新开用startup、实际重配置用reconfigure；不改变`resume_session_log`的Skill/日志恢复职责，不新增RPC、设置键或持久字段。 | `SessionOptions.project_service_start_reason`（`box_agent/session_context.py:30`）、`SessionOptions.__post_init__`（`box_agent/session_context.py:60`） |
| `HostBindings` | `llm_client,summary_llm,tools,base_tools,system_prompt,skill_loader,memory_manager,hooks,session_log,mcp_task,skill_task,mcp_start_gate,output,base_tools_factory,workspace_tools_factory,capability_state_provider,skill_access_filter,skill_catalog_filter,prompt_suffix,diagnostics,agent_identity` 默认 None；`extra_tools=[]`。宿主借入能力与会话创建资源分开持有。 | `HostBindings`（`box_agent/session_context.py:66`） |
| `FunctionCall`、`ToolCall`、`LLMProvider` | `FunctionCall:{name:string,arguments:dict}`；`ToolCall:{id:string,type:string,function:FunctionCall}`；provider 枚举 `anthropic/openai`。 | `LLMProvider`（`box_agent/schema/schema.py:10`）、`FunctionCall`（`box_agent/schema/schema.py:56`）、`ToolCall`（`box_agent/schema/schema.py:63`） |
| `Message` | 必填 `role,content`；可选 `runtime_kind,thinking,tool_calls,tool_call_id,name,usage,tool_result_budget_exempt,image_followup,user_browser_tab,host_connector_status,input_facts,removed_image_ids,earlier_user_messages,compaction_node,summary_body,summary_references,summary_visible_from,summary_latest_full,fallback_user_count,omitted_ranges,skill_compaction_ranges`；`request_only_input_tokens=0`。`source="user"`、`trace_redact_content=False` 为内存属性但从普通 JSON 序列化排除；其余重建字段不等于全部会送往模型。 | `Message`（`box_agent/schema/schema.py:131`） |
| `LLMResponse`、`TokenUsage` | response 必填 `content,finish_reason`；其余 `thinking,tool_calls,usage,provider_response_id,truncated_tool_calls,raw_finish_reason,oversized_tool_calls` 默认 None，`stream_dropped_mid_tool=False`。usage 普通 JSON 字段为 `prompt_tokens,completion_tokens,total_tokens`（默认 0）；缓存和推理 token 的内部计量字段不自动进入该 JSON。 | `TokenUsage`（`box_agent/schema/schema.py:83`）、`LLMResponse`（`box_agent/schema/schema.py:255`） |
| `StreamEvent` | `LLMClient.generate_stream` 的底层返回类型，取自 `box_agent.schema`；必填 `type:string`，`delta=""`、`stream_dropped_mid_tool=False`，其余 `finish_reason,usage,tool_calls,provider_response_id,provider_request_id,truncated_tool_calls,raw_finish_reason,oversized_tool_calls,activity` 默认 None。它不属于 AgentEvent 联合，不能直接当作 ACP 或 CLI event 帧。 | `StreamEvent`（`box_agent/schema/schema.py:17`） |

`to_dict()` 将枚举转换为字符串、映射与序列递归转为 JSON 值；dataclass 只序列化 `repr=True` 的字段，Pydantic 对象遵循其 `model_dump(mode="json")`。因此 Future、异常对象、内部图片上下文不会出现在事件 JSON 中；不能把 Python 内存事件直接 `asdict()` 作为对外协议（`_json_value`（`box_agent/api/run.py:61`））。

原始 `UserInput`、SDK `RunRequest.command_invocation` 与持久化 `Message.input_facts` 分属提交、准备与接纳三个边界。输入事实中的 `commandInvocation`（camelCase）和 `mcpResources` 由共享准备服务生成；完整增量字段目录见 [data-model.md](data-model.md) §4.3。`UserInput.context` 只接受 §8.2 的三个已声明语义对象，不可自行构造资源 grant 或批准标记（`aprepare_user_input`（`box_agent/input_preparation.py:66`）、`normalize_input_context`（`box_agent/input_context.py:106`））。

### 9.3 全部原生事件

下面列出 `AgentEvent` 联合中的全部事件。字段未写默认值时为必填，`?` 表示默认 None；每类定义都位于 `box_agent/events.py`。`StopReason` 的值为 `end_turn,max_steps,max_tokens,cancelled,interrupted,waiting_for_user,error`（`StopReason`（`box_agent/events.py:15`））；这里的原生值与 ACP `stopReason` 映射不同。

| 事件 | 字段 | 定义位置 |
| --- | --- | --- |
| `StepStart` | `step:int,max_steps:int` | `StepStart`（`box_agent/events.py:31`） |
| `StepEnd` | `step:int,elapsed_seconds:float,total_elapsed_seconds:float` | `StepEnd`（`box_agent/events.py:39`） |
| `ThinkingEvent` | `content:string,_streaming:bool=False,_header:bool=False` | `ThinkingEvent`（`box_agent/events.py:51`） |
| `ContentEvent` | 同 ThinkingEvent 的三字段，表示正文 | `ContentEvent`（`box_agent/events.py:60`） |
| `ProgressEvent` | `step:int,content:string` | `ProgressEvent`（`box_agent/events.py:69`） |
| `PlanSnapshotEvent` | `payload:dict`，快照形状见 §8.4 | `PlanSnapshotEvent`（`box_agent/events.py:77`） |
| `TokenUsageEvent` | `total_tokens:int` | `TokenUsageEvent`（`box_agent/events.py:89`） |
| `LLMOutputEvent` | `step:int,content:string,thinking?:string,tool_calls?:list,finish_reason:string="stop",usage?:dict,provider_request_id?:string` | `LLMOutputEvent`（`box_agent/events.py:96`） |
| `LLMActivityEvent` | `step:int,payload:dict` | `LLMActivityEvent`（`box_agent/events.py:109`） |
| `ToolCallStart` | `tool_call_id,tool_name,arguments:dict,user_visible:bool=True,tool_id?:string,server_name?:string` | `ToolCallStart`（`box_agent/events.py:120`） |
| `ToolCallResult` | `tool_call_id,tool_name,success:bool,content:string,error?:string,raw_output?:dict,user_visible:bool=True,policy_decision?:dict,tool_id?:string,server_name?:string`；内存附 `image_content,image_source,image_context_eligible`，均不进入事件序列化 | `ToolCallResult`（`box_agent/events.py:132`） |
| `WebSearchEvent` | `tool_call_id:string,payload:dict` | `WebSearchEvent`（`box_agent/events.py:153`） |
| `ConfirmationRequired` | `tool_call_id,tool_name,message,respond:Future`；respond 不序列化。此事件已弃用，新权限请求使用 PermissionRequestEvent | `ConfirmationRequired`（`box_agent/events.py:164`） |
| `ArtifactEvent` | 必填 `tool_call_id,kind,filename,rel_path,abs_path,uri`；`mime="application/octet-stream",size=-1,sha256="",produced_at="",layout_id="",edit_mode="",description="",placement="supporting"` | `ArtifactEvent`（`box_agent/events.py:186`） |
| `SummarizationEvent` | `estimated_tokens:int,api_tokens:int,token_limit:int,estimated_after=0,mode="summary",summary_calls=0,micro_compacted=0,error?:string,error_type?:string,trigger_source="none",summary_retries=0,head_truncated=False,summary_path?:string,degradation?:CompactionDegradation,resource_shedding?:{tokens_before,tokens_after,tokens_saved,transformed}`；卸载指标与mode见§19.1。 | `SummarizationEvent`（`box_agent/events.py:246`） |
| `ErrorEvent` | `message:string,is_fatal=False,error_code?:int/string,error_category?:string,error_details?:dict`；内存 exception 不序列化 | `ErrorEvent`（`box_agent/events.py:270`） |
| `LogFileEvent` | `path:string` | `LogFileEvent`（`box_agent/events.py:282`） |
| `DoneEvent` | `stop_reason:StopReason,final_content:string` | `DoneEvent`（`box_agent/events.py:289`） |
| `MemoryEvent` | `action:string,session_id="",detail=""`；当前动作含 recall/update_manual/auto_extract | `MemoryEvent`（`box_agent/events.py:300`） |
| `SubAgentEvent` | `parent_tool_call_id,task_preview,event:AgentEvent,sub_agent_id="",title=""` | `SubAgentEvent`（`box_agent/events.py:312`） |
| `PermissionRequestEvent` | `tool_call_id,scope,requested_scope,reason`；`path="",temporary_supported=True,persistent_supported=True,persistent_label="",command="",risk="",request_id="",operation?:string,diff?:string,rule_source:{scope,path}/null,matched_rule:string/null,persist_rule_supported:bool=False,suggested_rule:string/null` | `PermissionRequestEvent`（`box_agent/events.py:330`） |
| `InjectedMessageEvent` | `content:string,injection_id?:string,user_visible=True,kind?:string,status="injected"`；内存 local_reply 不序列化 | `InjectedMessageEvent`（`box_agent/events.py:371`） |
| `MemoryProposalEvent` | `candidates:tuple[MemoryPromotionCandidate,...],plan?:MemoryPromotionPlan` | `MemoryProposalEvent`（`box_agent/events.py:422`） |

嵌套 DTO：`CompactionDegradation` 含 `droppedRounds:int,droppedSkillBodies:int,droppedEarlierUsers:int,droppedRuntimeState:string[]`；`MemoryPromotionCandidate` 含 `entry_id:string,content:string,hits:int,confidence:float`；`MemoryPromotionPlan` 含 `current_core:string,new_core:string,consumed_entry_ids:tuple[string,...],rationale:string,candidate_revisions:tuple[tuple[string,string],...]=()`，最后一项为候选 ID 与摘要的不可变条目对。旧构造可省略该字段，但整体 apply/reject 会明确拒绝缺修订的计划，见 §8.3。这些是事件载荷类型，不是独立 AgentEvent（`CompactionDegradation`（`box_agent/events.py:236`）、`MemoryPromotionCandidate`（`box_agent/events.py:388`）、`MemoryPromotionPlan`（`box_agent/events.py:403`）、`AgentEvent`（`box_agent/events.py:443`））。

### 9.4 CLI JSON/NDJSON 对应关系

| 输出类型 | 字段 | 源码位置 |
| --- | --- | --- |
| 初始化 | `{type:"system",subtype:"init",session_id,workspace,agent,model}`；初始化失败且尚未 start 时为 `{type:"system",subtype:"init",session_id,status:"initialization_failed"}` | `MachineOutput.start`（`box_agent/cli_output.py:71`）、`MachineOutput.error`（`box_agent/cli_output.py:85`） |
| 事件 | `{type:"event",session_id,run_id,event_id,sequence,payload,event_type}`；后五项来自 EventEnvelope 的正式序列化 | `MachineOutput.event`（`box_agent/cli_output.py:78`） |
| 错误 | `{type:"error",session_id,error:string}` | `MachineOutput.error`（`box_agent/cli_output.py:85`） |
| 结果 | `{type:"result",session_id,...RunResult,exit_code,...任务汇总}`；未创建运行时基础结果为 `{status:"error"/"completed",final_content:""}`。任务汇总字段与退出码含义见 §3，stream-json 多轮输入每轮各自输出一次 result | `MachineOutput.finish`（`box_agent/cli_output.py:93`）、`MachineOutput.finish_turn`（`box_agent/cli_output.py:103`） |

SDK 与 CLI 已有验证入口为 `test_sdk_client_starts_and_completes_a_run`（`tests/test_sdk.py:71`）（启动/结果）、`test_sdk_result_only_run_uses_permission_callback`（`tests/test_sdk.py:104`）（仅结果消费时权限）、`test_sdk_client_exposes_handle_for_streaming_and_control`（`tests/test_sdk.py:137`）（流/控制）、`test_sdk_handle_pauses_and_resumes_before_the_next_kernel_action`（`tests/test_sdk.py:152`）（暂停恢复）、`test_sdk_permission_response_controls_real_file_access`（`tests/test_sdk.py:173`）（真实文件权限），以及 `test_json_has_one_result_and_no_event_or_terminal_prefix`（`tests/test_cli_output.py:12`）（单 JSON）、`test_ndjson_is_the_public_event_protocol`（`tests/test_cli_output.py:27`）（NDJSON 公共事件）。ACP、SDK 与 CLI 分享内核运行结果，但协议字段命名、停止原因和表现层通知不是同一套对象，消费方须按各自表格读取。

### 9.5 最终请求投影与持久记录（D75）

主请求仍先追加并flush `request/header` 与 `request/context`。这份header保存准备阶段的投影；返回原生seq的新内核context带 `headerSeq` 指向本请求的原准备头。最后资格复核只在记忆被撤销、system实际改变时追加另一条 `request/header`，其 `data.replacesHeaderSeq` 指向被替代的准备头seq，turn、step、config和tools保持，system取移除记忆后的完整内容。修订复用原请求context，不新增模型轮次、工具调用或资源计量；正常未变更请求不增加header或异步等待。事件只追加，旧JSONL字节仍为原样前缀，canonical history不回写。

`replacesHeaderSeq` 与 `headerSeq` 都属于同一个SessionLog的seq域，修订只覆盖同turn/step的准备头。SessionStorePort的append类型标注为dict，但既有最小Store允许返回None；保留这一真实调用约定。无seq返回时context省略headerSeq，修订只带 `replacesPreviousHeader:true`，表示同一Store有序记录中紧邻的上一条同turn/step请求头，不制造seq或全局ID。读取优先使用明确整数replacesHeaderSeq；只有该字段缺省时才采用replacesPreviousHeader，且不跨越另一turn/step的请求头。审计读取先按这一关系排除被替代头，再排除被同turn的 `turn/end.undispatchedHeaderSeq` 标记的最终头；修订后的取消标记指向新头，原头仍经替代关系识别为未发送的准备事实。原始 `events` / `events_of_type` 继续返回全部物理记录。没有修订字段的旧日志保持原读取语义；旧版本可忽略这些普通字段读取物理事件，但不据此宣称旧读取器已经理解修订关系；未结束或崩溃中断且没有发送回执的日志仍属发送状态未知，不能仅凭准备头宣称provider已读取，记忆恢复继续按原保守规则冻结空快照。child持有独立日志，不借父seq；现有fork复制完整事件前缀、export复制原始字节，原seq关系保持。

内部可选 `PreparedContext.prepare_dispatch() -> bool` 只同步复核记忆资格并在失效时移除本请求的记忆，不pin快照、不写日志；true表示已发生这种单调移除。内核仅在true分支持久化修订头，然后复核取消。之后原 `on_dispatch` 再同步执行最终claim；从该检查到provider首次读取没有await。新增等待只发生在投影已经不含记忆的分支，后来的撤销不能使已去除的记忆再次失效；等待期间取消或写入失败不执行claim、不冻结可选preload，也不调用provider。

审计消费回归 `box_agent/skills/document-skills/pptx/tests/test_native_delegation_status.py::test_revised_header_is_one_current_request_in_its_own_session` 纳入 `general_review/ci/test.sh` 的现有主集，随 Python 3.10 和 3.12 的分片作业验证有序号与无序号修订的归属；原 `tests/` 范围、排除规则和作业时限保持。

provider前原主header/context或新增修订头的append/flush失败均保持零provider调用；取消保留本请求 `undispatched_header_seq` 归属，不因失败重试模型。可选memory `stage_ignorable` 及兼容persist回调仍按原异步路径工作，不替代任何主日志耐久门；既有IO取消、异常链与shield收束保持。内核必须直接在最终派发接缝补这条门，普通Hook或事件消费者不能改写已准备的请求记录。

实际读取者同步：`SessionMemoryHistory._read_snapshot` 先排除被修订头，再应用未发送标记；原生委派状态脚本按同请求唯一未被替代头读取工具schema，不把修订当第二次provider调用。回归在provider入口冻结不可变system并读取真实磁盘，证明有效最终头在首次读取前已耐久；同时覆盖修订门取消/失败、最后撤销、父/子热更新、重开、旧字节前缀与canonical历史。不新增公开RPC、配置、版本或执行循环。

## 10. 终端命令服务

L05 的斜杠语法见 [ui.md](ui.md) §6.3。以下是终端宿主层提供的数据与行为，不新增 ACP RPC，也不改变模型请求格式。

- `compact_session(session, *, instructions="", turns=None, direction="up_to")`：省略回合数走原有整段压缩；部分压缩从最近的用户回合倒数（历史中没有 `turn/start` 时按用户消息数倒数），`up_to` 压缩边界前，`from` 压缩边界及之后，另一侧与工具调用配对保持不变；非法回合及空摘要侧不改历史。 整段及部分压缩的 `before_tokens/after_tokens` 与手动压缩日志的 `estimatedBefore/estimatedAfter` 使用同一口径：估算压缩前后的完整请求上下文（含保留侧和工具定义），不等于摘要模型本次输入长度。手动整段压缩优先保留当前请求与最近的完整工具组；若生成的摘要仍未节省空间，可将已摘要的完整助手轮次纳入替换范围，不为节省空间额外移除上下文策略和运行时状态。若仍不能缩短请求则返回模式 `unchanged`，前后估算值相同，不替换历史。只有原始记录可从会话日志恢复时才允许本地回退或提交输入被截短的摘要；后者的结果另带 `head_truncated: true` 标记。
- `collect_session_stats(workspace, *, home=None)` 返回 `sessions`、`messages`、按模型分组的 `input_tokens/output_tokens`、`active_days`、本地日期最近七天的 `daily_tokens` 与损坏日志数 `skipped`，不写 Session Log。仅统计当前工作目录有效历史，压缩保留副本不重复计数，模型名以请求路由为准。终端只在打开 Stats 页时收集统计。
- LLM 客户端可选 `retry_scheduled_callback(exception, attempt, max_attempts, delay_seconds)` 在每次真正等待前调用；次数从 1 算，最大次数含首次请求，秒数与实际 sleep 同值；旧 `retry_callback(exception, attempt)` 不变。
- 网络超时归为 `timeout`；无 HTTP 响应的连接拒绝、DNS 和 TLS 故障归为 `connection`；真实 5xx 与过载仍为 `server_error`。可识别的服务端业务错误优先维持既有分类。终端友好提示仅用于交互呈现，不替换无头、ACP、工具结果中的原始错误信息；既有脱敏规则保持。

| 能力 | 输入与结果 | 一致性与错误 |
| --- | --- | --- |
| 附加目录 | 输入路径列表；结果含规范化、去重后的 `directories`。空列表只读取，非空列表追加到当前会话已有目录 | 全部校验后激活并写入会话元数据；失败保持原目录集合。相同ID重开/恢复再次校验，其他会话不继承。更新沿原生权限与工具绑定路径，不另造权限集合 |
| 复制助手正文 | 无模型调用；成功结果含 `copied:true` 与实际 `characters`，不在结果中重复整段正文 | 系统程序通过参数数组和stdin接收文字，5秒超时并支持取消；失败返回明确错误，不写“成功”记录 |
| 终端设置诊断 | 返回 `terminal`、`supported`、`changed:false`、`bindings` 与 `reason`；缺失环境信息明确为未知 | 不写外部终端配置；`supported` 只表示识别到可说明的终端能力，不表示宿主配置已更改 |
| 会话状态 | `/status` 在上下文状态之外返回 `session_id,workspace,settings,model,tools,version`；version 为当前 `box_agent.__version__` 字符串 | 读取当前安装包版本，不改变版本号，也不新增持久字段；`/version` 与 `--version` 原有行为保持 |
| 命令目录 | 规范命令及别名可查询；兼容现有 `COMMANDS` 消费接口 | 现代/legacy分派及补全使用同一映射，未知命令仍明确报错；本地命令不得落入模型任务 |

### 10.1 原生调用与持久化

- `terminal_commands.CommandSpec(name, description, aliases=())` 与 `COMMAND_SPECS` 是规范命令目录；`COMMAND_ALIASES` 映射别名到规范名。`canonical_command(name)` 不改变参数，`split_command(text)` 返回规范名和参数文本；`command_entries(commands=COMMANDS)` 产生仅含规范项的帮助/补全数据，别名只由结构化目录指定，不从说明文字推断。`cli_commands.COMMANDS` 保留原导入路径。
- `terminal_directories.normalize_directories(paths, workspace)` 返回绝对路径元组，要求输入为字符串列表/元组、每项为存在的目录；相对路径以 workspace 为基准，按平台路径规则去重。`session_directories(session)` 返回当前目录元组。`async add_session_directories(session, paths)` 返回 `{"directories": string[]}`，使用会话权限切换锁，非空变更在活动轮或输入准备期间拒绝，空列表仍可读取。
- 附加目录写入 Session Log 的 `cli/metadata.extra_allowed_directories: string[]`，沿既有 metadata 增量合并规则恢复；旧会话缺失该字段时为空。同 ID 重开先重新校验全部存储目录，再合并本次显式 `--add-dir`；已删除或不可用的目录使启动失败，不能静默丢弃。新会话、工作区切换不继承前一会话的目录，分叉的新 ID 追加空目录字段。用户/项目设置不写入此字段。
- 权限策略构建、文件工具与 shell 绑定、输入准备和注入、最终资源版本复核使用同一会话目录集合。`prepare_user_input`、`normalize_file_inputs`、`verify_input_versions` 的可选关键字 `extra_allowed_directories=()` 仅由宿主会话提供；`file:` URI 和普通用户文本不能授予目录访问。ACP 默认空集合保持工作区输入边界，无新增 ACP 方法或字段。
- 目录变更沿既有 `set_permission_mode` 的持久化后发布协议；校验、策略构建或持久化失败不发布新策略，写入后若活动轮抢先开始则追加旧值恢复 metadata。真实磁盘 I/O 失败沿 Session Log 原有行为将日志标为不可继续使用，不承诺损坏存储的回滚。

同 ID 恢复以最终持有 writer 归属的日志为目录真相，重新读取、校验后再合并本次显式目录；启动准备期间提前读取的快照不得覆盖后续合法写入者已经保存的值。目录变更须在提交前准备完整指令候选，使权限引擎、工具/输入根、SessionOptions、项目指令根及快照属于同一发布边界。若取消发生在已经开始的持久化中，沿既有写入收束语义完成提交或明确失败，再传播取消；已提交目录的指令发布不能落在可先传播取消的 await 之后。提交与发布期间不接纳使用部分状态的新输入。

### 10.2 复制与终端诊断

`async terminal_utilities.copy_last_response(session)` 优先使用有效 Session Log 原始历史，无日志时使用内存消息；跳过 runtime、压缩节点、思考和工具内容，移除终端控制序列，保留正文的 Unicode 与换行。成功仅返回 `{"copied":true,"characters":int}`。Windows 使用已有 `clip.exe` 与带 BOM 的 UTF-16LE stdin；Linux 的 Wayland 会话使用 `wl-copy`，X11 会话使用 `xclip`/`xsel`；WSL 可使用 `clip.exe`。不安装工具，不输出被复制的正文；无正文、提供者缺失、进程失败或五秒超时抛出 `ValueError`/`RuntimeError`，取消终止并回收进程后传播 `CancelledError`。

正文写入与进程等待共用五秒预算。复制操作在启动时建立自己的进程归属，超时、取消和非零退出时清理其仍归属的后代及管道，清理有界且不能因重复取消丢失归属；不按进程名或扫描无关进程终止。正常成功时允许 wl-copy/xclip 等提供者交接给仍需服务 selection 的后台进程，不能在成功返回时一并杀死它们。失败后不能发生本次提供者后代的迟到写入。

Windows复用现有暂停创建、加入Job再恢复的归属机制；正常成功使用显式release，确认清除kill-on-close后才关闭句柄并交还后台服务。既有Job默认close/terminate行为及Bash、CI监督器的失败清理不改变；release失败不报告复制成功。

`terminal_utilities.terminal_setup_report(*, environment=None, platform=None, input_mode="modern")` 为同步诊断，结果 `bindings` 是 `{keys,action,availability}` 列表；`availability` 明确区分已由输入层支持的按键与取决于宿主的映射。识别到终端不代表 Shift+Enter 已配置，结果始终 `changed:false`，不写第三方终端配置。U17 命令面板消费上述数据。

`input_mode`接受`modern`或`legacy`，默认保留已有现代诊断语义，非法值明确报错；CLI按当前真实输入实现传入。诊断由当前输入适配器提供实际应用绑定；现代输入层的反斜杠+Enter、Ctrl+J、Alt+Enter换行不能直接套用到legacy。legacy只将实际已绑定的Ctrl+J标作应用内换行，其他映射保持未配置/取决于宿主的真实状态。该数据接线不新增或改变按键行为。

### 10.3 共享 Shell 子进程输出

`BashTool` 的前台、后台与 `run_foreground_command` 使用同一 Shell 启动器，输出按 UTF-8 解码。Windows PowerShell 子进程在执行用户命令之前将自身文本 stdout/stderr 配置为无 BOM 的 UTF-8；不修改宿主终端配置或系统代码页，原命令的退出码、取消、超时及进程树归属保持原语义。

此设置不改变 `Get-Content`、`Set-Content` 等文件命令的默认编码。读取已知 UTF-8 文件时应显式指定 `-Encoding UTF8`，其他文件按其实际编码选择参数。任意第三方程序直接输出的字节仍由该程序的编码选项决定，不保证自动识别或转换（D29）。

UTF-8初始化不得破坏原命令的解析位置：顶层`using namespace/module/assembly`等原本合法的语句仍在其独立脚本解析边界内执行，不能在同一解析单元中直接插入普通赋值前缀。共享前台、后台和宿主shell都保留原命令的返回码、异常、取消、路径与文件编码语义。

工作目录以宿主传入启动器的绝对`cwd`为准，按字面路径设置，方括号、引号及Unicode不能被通配解析或被PowerShell启动时的PSHOME回退覆盖。独立执行上下文保留原`PROFILE`字符串与其既有路径扩展属性，只传递对象信息，不读取或写入profile文件。输入保持原`stdin=DEVNULL`的空外部输入语义，命名块的`process`次数与原生直接执行一致；原进程环境和Job归属保持（D51）。

本节源码入口：规范目录 `terminal_commands.CommandSpec/canonical_command/split_command/command_entries`（`CommandSpec`（`box_agent/terminal_commands.py:10`）、`canonical_command`（`box_agent/terminal_commands.py:106`）、`split_command`（`box_agent/terminal_commands.py:111`）、`command_entries`（`box_agent/terminal_commands.py:116`））；目录管理 `normalize_directories/session_directories/add_session_directories`（`normalize_directories`（`box_agent/terminal_directories.py:11`）、`session_directories`（`box_agent/terminal_directories.py:32`）、`add_session_directories`（`box_agent/terminal_directories.py:45`））；复制与诊断 `copy_last_response/terminal_setup_report`（`copy_last_response`（`box_agent/terminal_utilities.py:156`）、`terminal_setup_report`（`box_agent/terminal_utilities.py:189`））。这些函数由现代和 legacy 入口消费，不另增 ACP 方法。

主会话宿主可调用 `AgentRunHandle.request_background() -> bool`，由当前活动运行转接到 `RunControl.request_background() -> bool`，将持有的前台 Bash 进程原地交给 runtime 后台控制。无活动运行、无控制器、无可转换进程或已取消时返回 false，不排队。交接不重启进程，也不继承前台超时，返回既有后台结果与 ID，前后输出均可读取。手动停止后输出与记录仍可查询，未读输出不会被历史上限提前淘汰；子代理不支持前台转后台。

### 10.4 共享命令的宿主状态与只读Git

现代与legacy输入实现共享同一命令后端前置条件：会话初始化完整的Agent选择、上下文策略、终端设置及原生计划批准状态，再执行控制命令。后续运行统一消费这些选项和计划回执；失败不能出现真实Agent已切换而宿主仍显示旧选择的半生效状态。`/plan on`产生的原生待批准计划须进入当前会话的批准状态，`/approve`按原计划ID接续；无真实待批准计划时仍拒绝。无头与ACP保持原有适配契约，不新增循环。

同ID、同工作区重开时，旧控制器取出完整待发状态并移交新控制器一次，包括附件、草稿、重试缓存及既有接纳队列；不从已经清空的旧适配器重复读取。显式新建、分叉、其他ID恢复及工作区切换沿既有清空规则，不增加磁盘持久字段。

`/git`继续支持`status/diff/log/show/branch`的只读查询，`/diff`复用同一解析和执行入口。参数按明确支持的只读组合解析，保留受支持的revision及`--`之后的文件路径语义；不支持的选项返回明确错误。输出文件选项及其缩写/等号形式、外部diff/textconv执行选项和分支写操作均不接受。执行明确关闭pager、external diff和textconv，用户参数顺序不能重新打开这些扩展；普通读取也不得执行本地配置的external diff。验收覆盖外部既有文件不变、配置哨兵不执行和常规查询仍返回真实Git输出，不将其扩大为针对任意本地程序的OS隔离承诺。

源码入口：`readonly_git_arguments`（`box_agent/terminal_git.py:80`）、`read_git`（`box_agent/terminal_git.py:150`）。

## 11. 分层设置服务

终端 `summary_model` 取 `session | local`。默认 `session` 以当前轮的模型绑定及实际 `thinking_enabled` 发起 `context_summary`，不单独选择另一客户端，也不将摘要指令追加到用户日志。`local` 使用已过滤的持久化历史生成交接，成功的 `compaction/end` 记录 `mode="summary", summaryPath="deterministic", summaryCalls=0`。显式宿主引擎、模型过渡协议以及非终端会话保持独立。详见[上下文交接策略](compaction-strategies.md)。

终端设置 `compact_mode` 取 `normal | hybrid | claude | codex`，与主 Agent、模型、自动压缩开关相互独立。终端在启动和切换时将生效值传给 `configure_context`，供手动及自动压缩从 `session.context_policy["compact_mode"]` 读取。未指定策略的 Agent 切换保留当前值；不向非终端会话强加新字段。

终端布尔设置 `conservative_compaction_reserve` 默认关闭。标准 CLI 客户端默认以有效窗口的 90% 触发自动压缩；`request/context` 里的 `tokenLimit` 与 `relativeBudget.hardInputLimit` 记录实际可发输入上限，`relativeBudget.softInputLimit` 记录不高于硬上限的软线。开启保守预留或沿用自定义 `compact_threshold` 时按原输入预算执行，不生成 `relativeBudget`。`/context` 和页脚使用同一条有效触发线。

文件、键及顺序见 [data-model.md](data-model.md) §3.1，命令语法见 [ui.md](ui.md) §5.2。L06 保留 `cli_settings.CLISettings`、`load_settings`、`settings_path`、`prepare_settings`、`save_settings`、`saved_settings` 的已有调用方式，范围参数新增 `local`。新用户路径为 `<home>/settings.json`，旧用户文件继续只读参与合并。 四个原始层API继续原样返回，不在文件服务中筛掉legacy_user；Hook用户命名空间按§13选择兼容后备，permissions的既有追加去重语义保持（D53）。

当用户和项目的设置目录重合时，四层视图保留项目层及其路径，但该层的 values 为空。项目范围的预览与写入不得指向用户设置文件。

共享文件服务提供带 `scope/path/values` 的原始层视图，以及针对一个范围的原子读取、合并和写入；不把 CLISettings 或终端权限枚举传入 ACP。终端适配器筛选并校验已声明键，未知持久字段原样保留。显式写入非法范围、未知终端键、非法已知值或项目/本机 full 权限时，在修改文件前报错。

共享入口位于 `box_agent.settings_store`：

| API | 契约 |
| --- | --- |
| `SettingsLayer(scope, path, values)` | 单层原始 JSON 对象；`scope` 依次为 `legacy_user`、`user`、`project`、`local`，不含 CLI 默认值或权限解释。 |
| `read_settings_layers(workspace, *, home=None) -> tuple[SettingsLayer, ...]` | 按上述顺序读取全部四层；缺失文件给空对象且不创建目录；保留未知字段，非 JSON 对象或编码/文件读取错误向调用方传播。 |
| `settings_path(workspace, *, scope="user", home=None) -> Path` | 定位 `user`、`project` 或 `local` 可写文件；其余范围报错。`legacy_settings_path(*, home=None)` 只定位兼容读来源。 |
| `read_settings_file(path) -> dict` | 读取一个原始 JSON 对象，缺失时为空；文件层不验证终端、权限规则或 hooks 的字段模型。 |
| `update_settings(update, *, workspace, scope="user", home=None) -> SettingsWrite` | `update(current) -> dict` 在目标文件锁内接收当前字段并返回完整新对象；目标用户文件尚不存在时，`current` 为旧用户文件字段。回调应保留未修改字段，不在回调内激活会话或递归更新同一文件。写入 flush/fsync 后原子替换，回执记录本次临时文件身份及已知写出字节；`path` 规范化父目录，但不跟随末级文件符号链接改变替换对象。 |
| `SettingsWrite.rollback() -> None` | 只在磁盘仍是本次写入的文件版本时恢复原字节或删除本次新建文件；后写内容即使相同也不回滚，抛 `SettingsConflictError` 并保留它。 |

锁文件为目标文件旁的 `<文件名>.lock`，复用 Session Log 的跨平台锁；读、回调和替换处于同一临界段，释放锁后才激活会话。锁占用超过10秒同样抛 `SettingsConflictError`。`cli_settings.write_json` 继续兼容已有完整 JSON 文件写入调用；共享设置的字段更新使用 `update_settings`，不通过该兼容函数绕过读取与合并。

异步终端调用使用 `cli_settings.asaved_settings(values, *, workspace, scope="user", home=None, activation=None)`（异步上下文管理器）或 `await cli_settings.asave_settings(...) -> Path`。它们复用同一更新服务，通过 `run_session_io` 将锁等待、原子写入与回滚移出事件循环。设置事务以实际激活提交为边界，内部完成回执可记录该边界，不新增设置键、ACP枚举/RPC或公开持久字段（D54）。

取消发生在尚未激活时，先等待本次拥有的IO收束并取得写入回执，再CAS回滚未激活写入。后续写入已接管时保留后写内容，原取消仍作为取消传播；取消回滚发生CAS冲突时，服务协程仍重新抛出原`CancelledError`，本次`SettingsConflictError`仍作为原对象的明确`__cause__`，全部清理冲突沿`__cause__`/`__context__`完整保留。Python解释器跨Task交付时可产生`CancelledError`外层包装；调用方须能沿`__cause__`/`__context__`完整追溯到原取消及全部诊断，不能要求最外层对象identity或直接cause跨版本相同。取消类型、`task.cancelled()`状态、原冲突完整性和后写保护不变；不能替换取消而被一般`RuntimeError`处理吞掉。原生激活已经提交后才收到取消，则先完成该提交的实际状态、恢复metadata与控制器视图发布，不回滚已生效设置；仍按版本归属保护并发后写，完成收束后把取消归还原拥有者。

`cli_settings.prepare_settings` 仍提供不写文件的预验证与合并预览；`save_settings`、`saved_settings` 在真正写入时重新在锁内合并，预览不会成为过期覆盖。`cli_commands.parse_settings_assignment(arguments)` 为离线与交互入口共同解析 `KEY VALUE [--project|--local]`，返回 `(key, value, scope)`。`cli_settings.validate_agent_settings_scope(profile, *, scope)` 在显式保存项目/本机 Agent 选择前拒绝默认 full 的候选；读取现有选择时按最终有效权限裁定，安全权限覆盖不被拒绝。

保存及当前会话激活保持先保存后激活，事务覆盖实际激活完成。写入失败不激活；未提交的激活失败只回滚本次文件与metadata版本，后续并发写入存在时报告冲突并保留后续内容。未存在的目标在成功回滚时删除，既有文件恢复原字节；激活已提交的取消按上述收束规则处理，不能把已提交状态当作未激活写入恢复。

`model null`在写文件前完整准备最终继承的模型和`model_profile_revision`。准备失败不得写入；真正的同ID重开须与设置回执、metadata及草稿/附件等输入归属处于同一收尾范围，不能只在设置`model_reset_pending`后结束事务。真实重开失败时按本次版本归属恢复设置与metadata，不遗留无效pending或丢失已接受输入，保留可用或可恢复的原会话，不静默换ID（D54）。

终端与离线入口使用同一解析及保存接口；离线settings管理仍无需凭据或模型调用，交互激活沿既有启动流程完成下面的真实成功点，不新增ACP RPC。后续任务通过共享原始层接入自己的权限规则与hooks格式，不复制设置文件查找逻辑。

定位：共享层 `SettingsLayer/read_settings_layers/settings_path/legacy_settings_path/read_settings_file/update_settings/SettingsWrite.rollback`（`SettingsLayer`（`box_agent/settings_store.py:23`）、`read_settings_layers`（`box_agent/settings_store.py:78`）、`settings_path`（`box_agent/settings_store.py:53`）、`legacy_settings_path`（`box_agent/settings_store.py:62`）、`read_settings_file`（`box_agent/settings_store.py:66`）、`update_settings`（`box_agent/settings_store.py:194`）、`SettingsWrite.rollback`（`box_agent/settings_store.py:183`））；终端校验与异步写入（`CLISettings`（`box_agent/cli_settings.py:27`）、`load_settings`（`box_agent/cli_settings.py:118`）、`validate_agent_settings_scope`（`box_agent/cli_settings.py:148`）、`prepare_settings`（`box_agent/cli_settings.py:162`）、`save_settings`（`box_agent/cli_settings.py:172`）、`saved_settings`（`box_agent/cli_settings.py:188`）、`asaved_settings`（`box_agent/cli_settings.py:232`）、`asave_settings`（`box_agent/cli_settings.py:250`））；参数解析（`parse_settings_assignment`（`box_agent/cli_commands.py:199`））。

L06验证接线：新增focused回归对应的实现或测试在后续单路径变更时，也必须命中现有`windows_acp`选择；只向既有patterns补尚未覆盖的本批精确路径，并由现有预检逐路径守卫。路径清单见[dev-core.md](dev-core.md) L06；原95项选择、15分钟时限及完整终端测试范围保持，不新增job或依赖，实际执行结果另行记录。

### 11.1 内部CLI激活与重开回执（D54）

以下均为内部CLI协调接口；既有Path返回、设置键、ACP枚举/RPC和公开持久字段保持。提交回调的完整内部参数声明为`_on_committed: Callable[[dict], None] | None = None`。

| 内部接口 | 完成回执与归属契约 |
| --- | --- |
| `cli_settings.SettingsActivation` | 一次操作的内存写入/激活回执，保存`written`和`committed`；`commit()`仅标记本次成功提交边界。`asaved_settings`新增可选`activation`，省略时兼容原调用，仍yield `Path`。 |
| `agent_profiles.set_permission_mode`、内部`_set_permission_mode` | 新增上述可选内部关键字`_on_committed`。原生metadata与session/config/tools全部发布后，在`run_on_session_loop`所属循环执行提交回调。回调先标记`SettingsActivation.commit()`事实，再在同一循环同步`controller.settings`和视图；不得由worker操作UI，也不凭读取当前mode猜测提交归属。 |
| `cli_settings.switch_permission_mode` | 该顶层async包装函数位于`box_agent/cli_settings.py`，由`cli_commands`导入使用；新增同名内部`_on_committed`关键字并转交原生入口，保留`interactive_terminal=True`。`CommandController.apply_setting`是其调用方，不把包装函数误记为该控制器方法。 |
| `cli_commands.SettingsReopen` | 仅内存的同ID重开回执，承载`SettingsActivation`、session ID/workspace、原`model`/`model_profile_revision`/`effort`/`model_reset_pending`四个既有metadata键、本次metadata事件归属和`PendingTerminalState`。初次pending与重开`resolved_metadata`按seq及事件内容登记本次写入；后写保留，不只按当前值相等推断归属。 |
| `cli_settings.load_settings(..., _layer_updates=...)` | 内部可选预览参数，为目标scope的`model:null`计算候选有效层；只构造预览，不写文件或修改活跃会话。 |
| `run_agent`内部的`agent_session._terminal_base_client` | 会话上的内存引用指向最初YAML基线client，不是`run_agent`入参；该client在`owned_clients`生命周期内保持活着。模型/revision/effort必须在隔离候选中完整prepare，不修改活跃session/agent、不关闭借用的原client，只关闭候选实际拥有的transport等资源。 |

重开回执沿`CommandOutcome.settings_reopen` → `SessionSwitch.settings_reopen` → `_run_configured_terminal`/`run_agent` → `_run_interactive_terminal`传递。`run_agent`及`_run_interactive_terminal`通过内部`settings_reopen`参数接收回执。提交成功点必须同时满足：真实同ID启动的路由/API probe、权限、Agent/context和`resolved_metadata`均完成，现代或legacy Controller已经创建并接收`PendingTerminalState`，输入配置完成且尚未进入读入循环；不能在只返回重开请求或写pending标记时提前提交。

前置准备或真实启动失败时，按文件CAS及metadata事件归属执行abort，保留后写。普通失败携原`pending_input`最多同ID恢复一次，并立即消费、清空该重开回执；二次失败走既有错误出口，不继续自动重试。保留可用或可恢复的原会话，不静默换ID；取消先完成所属清理再保持取消传播。`SettingsActivation`、`SettingsReopen`、`_layer_updates`预览及最初YAML基线引用仅存在于内存，不写会话日志、机器输出或公开持久schema。

当前内部实现定位：激活与重开回执为`SettingsActivation`（`box_agent/cli_settings.py:200`）、`SettingsReopen`（`box_agent/cli_commands.py:77`）；权限完成通知经`switch_permission_mode`（`box_agent/cli_settings.py:110`）、`set_permission_mode`（`box_agent/agent_profiles.py:507`）、`_set_permission_mode`（`box_agent/agent_profiles.py:520`），由`CommandController.apply_setting`（`box_agent/cli_commands.py:623`）消费；同ID重开由`SessionSwitch`（`box_agent/cli_commands.py:168`）经`_run_configured_terminal`（`box_agent/cli.py:4345`）、`run_agent`（`box_agent/cli.py:2228`）抵达`_run_interactive_terminal`（`box_agent/cli.py:3711`）。

### 11.2 3b管理取消与普通文件边界（D58）

权限manage、命令Hook manage和项目指令write在写入回执已交付、候选复核或发布前窗口收到取消时，仍须收束本次全部IO及尚未提交的回滚。后写接管时保留后写；原`CancelledError`始终是主控制流，全部清理冲突沿`__cause__`/`__context__`完整可达，继承D54关于解释器Task外层包装的释义。普通非取消错误继续保持各入口现有错误类型，不能为了保留取消吞掉普通写入错误（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R03）。

内部纯帮助函数`settings_store._link_cleanup_diagnostics(error: BaseException, cleanup_error: BaseException, previous_links: tuple[BaseException | None, BaseException | None]) -> None`（`box_agent/settings_store.py:33`）仅连接异常图，不承担IO、CAS或重试。管理入口及对应save_rule/批准leaf在cleanup await前保存原cause/context，收束后将全部原诊断与本次清理诊断接回原取消；修改links前完成采集，按异常identity去重，保留全部cause；不能因await重设context或用新cause覆盖旧诊断。三个R03入口复用同一连接规则，普通非取消错误仍沿既有类型。 取消分支先保存原取消对象及links，并离开捕获该取消的except块，再await既有cleanup；否则解释器可在helper读取前将cleanup自身的context改成正在处理的原取消。收束后连接完整诊断并重抛保存的取消；不新建Task，不改变既有IO、CAS、owner或非取消错误路径。

共享settings、批准文件、CAS快照及实际读取只能消费已打开descriptor确认为regular的源；POSIX不得先用可能阻塞的方式打开FIFO再检查类型。CAS先识别已由后写者占有的文件identity或被换入的特殊目标，按`SettingsConflictError`报告并保留，不覆盖后写，不把它解释为missing或空配置。stat/open之间替换也不能让前像、backup或实际读取阻塞。缺失文件的既有语义和已授权正常symlink语义保留；各消费者沿用原长度上限，普通regular settings不新增统一字节上限（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-E02/E04）。

模型Write/Append/Edit统一拒绝已有非普通文件目标；full是权限模式，不使文件编辑器支持设备或FIFO。前像、backup、最终append/edit及读取都必须核对实际打开对象，不能因检查与打开间替换而阻塞、误报创建或悄悄替换特殊文件。`/memory instructions set ID FILE`只接受普通文本，保留64KiB+1的有界读取校验。共享薄入口`open_regular_file(path, mode="rb") -> BinaryIO`支持`rb`、`ab`与`r+b`，以`NonRegularFileError`拒绝实际descriptor上的非普通对象；settings与tools共同依赖该叶模块，共享settings层不反向依赖tools，不建立泛用文件框架（`box_agent/regular_files.py:19`、`box_agent/regular_files.py:12`；[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-E04）。

## 12. 权限规则与项目批准

共享设置的 `permissions` 接受 `allow`、`ask`、`deny` 三个字符串数组，使用既有 `Tool`/`Tool(specifier)` 匹配。各文件层按低到高追加、去重并保留来源；显式 CLI 规则也进入同一判定。优先级固定为 deny → ask → allow；Bash 的 ask/deny 任一子命令命中即成立，allow 仍须全部子命令命中。allow 不绕过目录、plan、子代理与工具能力上限。规则在 CLI、ACP、SDK 与子代理的共同执行路径生效，不能只在终端适配器拦截。

会话持有不可变规则快照和 generation。模型/主 Agent/模式切换、同 ID 的内部重开继承快照；磁盘编辑不自动扩大该会话权限。只有宿主明确 reload、approve、revoke、终端 add/delete 或当前权限请求的 approve_rule 成功后发布下一代。独立新会话重新解析文件。用户层与显式 CLI allow 生效；项目和本机层的 allow 需要匹配当前指纹的宿主批准，未批准为 pending；deny 与 ask 直接收紧。

`PermissionRequestEvent`、工具 permission_request、CLI NDJSON 与 ACP 反向请求新增可选 `rule_source:{scope,path}`、`matched_rule:string`、`persist_rule_supported:boolean`、`suggested_rule:string`。SDK/CLI EventEnvelope 序列化保留新字段的 null/false 默认值；原生工具请求和ACP rawInput仍可省略未提供的可选字段，ACP不另造字段值。旧字段及批准选项不改义。新的 `approve_rule` 是独立选项，按准确建议规则写入本机设置并保存宿主批准；普通 approve/CLI Yes只批准当前请求所属调用实际请求的路径与操作，approve_session保持旧会话授权语义；approve_rule只保存准确建议规则并允许本次调用继续，不额外生成粗prompt授权（D57）。显式 ask 命中时不提供 approve_rule，禁止借持久保存绕过 ask；无法安全表示精确调用时也不提供该选项。同一调用一次 ask 批准不在后续原生权限门重复询问。无交互应答能力时 ask 返回明确拒绝。

宿主接口 `permissions/rules`（ACP 线上 `_permissions/rules`）接受 `sessionId`、`action:list|reload|approve|revoke`；approve/revoke 使用 `entryId` 与 `expectedFingerprint`，拒绝过期配置。列表返回 `generation`、`entries`（含 id、rule、decision、scope、sourcePath、fingerprint、approved、active）及 diagnostics。对应 CLI 为 `/permissions rules list|reload|approve ID|revoke ID`，宿主从当前列表取得指纹。变更须空闲，当前匹配中的 approve_rule 应答除外。共享服务实现读写与发布，两入口不各自合并文件；不注册为模型工具。

终端后端另支持 `manage_session_rules(..., action="add", rule_action=..., rule_text=..., scope=...)` 与 `action="delete", entry_id=..., expected_fingerprint=...`。新增返回最新的规则快照，项目/本机 allow 仍须通过指纹批准，删掉再重建不沿用审批；该扩展不新增 ACP 动作。终端的 `AgentRegistry.delete(name, *, active_name=None)` 禁止删除内置、当前和不存在的定义。

终端权限应答可返回 `PermissionDecision(allowed=..., feedback=...)`；按批准或拒绝处理说明，在工具输出适配与折叠后以用户补充指示附入该工具消息，不写入权限或授权配置。不带说明时生成的结果不变；取消、超时、ACP 和无头应答不产生说明。

§12–14 的 ACP 管理入口保持结构化错误：运行中变更为 JSON-RPC `-32000`、`data.code="SESSION_BUSY"`；配置指纹冲突为 `-32000`、`data.code="CONFIGURATION_CONFLICT"`；项目指令修订冲突为 `-32000`、`data.code="PROJECT_INSTRUCTION_CONFLICT"`，存储写入失败为 `-32000`、`data.code="PROJECT_INSTRUCTION_WRITE_FAILED"`。非法参数、指令解析/范围及只读目标错误为 `-32602`；保留服务的 `data.code` 与可用 diagnostics。人读说明保留在 message 中，不能丢弃已有共享服务机器码，让宿主只能猜测错误原因。

批准记录位于 `<home>/host-control/project-approvals.json`，只记录规范工作区、kind、source、entryId 与 SHA-256 配置指纹，不复制凭据。仓库中的 trusted 字段不构成授权，配置改变使原批准失效。保存规则、保存批准及发布快照的顺序固定；失败不先发布，可 CAS 回滚或明确保留 pending，不能显示持久批准成功。刷新某组件不顺便加载其他组件的新权限。 显式 reload 重新读取当前批准文件，和本组件配置共同准备候选；只有候选有效且会话仍空闲才一起提交。文件缺失表示没有批准，损坏或读取/准备取消不发布候选；其他组件的运行快照保持，普通 list、执行和同 ID 重开不读取新批准（D55）。

内部批准读取接口：`ProjectApprovalStore.load(workspace, *, home=None)` 同步严格读取文件，`open` 经 `run_session_io` 复用该读取；未初始化的同步输入只用它判断有效 Hook。`async with store.refreshed() as approvals` 在原 store 锁内提供候选视图，调用方准备并同步发布本组件后才更新原记录；异常退出保留原记录，不让临时视图成为其他组件的新运行快照（D55）。

`PermissionRulesRuntime.save_rule`及其`ProjectApprovalStore.set_approved`叶调用在取消时须收束审批回执与设置回执的清理；原取消保持主异常，审批与设置两层清理失败均以明确的`__cause__`/`__context__`保留，不得覆盖已有原因而丢失诊断；两层CAS均保护后写，不回滚后写内容；普通非取消错误语义不变（D54，3A-R02同根因共享调用点）。权限/Hook 的 approve/revoke 管理消费者及项目指令 write_source 遵守相同取消归属，不能在收束时用 CAS 或 IO 清理失败替换取消；后写保护与全部诊断同时保留（D55）。

默认、acceptEdits、plan 下，模型文件写入和现有可识别直接 shell/Jupyter 文件操作不能修改新用户 settings、旧 cli-settings 或 host-control 目录；目标规范化、符号链接别名及删除/移动祖先均参与检查，宿主设置服务仍可写入。此约束先于产品数据目录的宽放行。批准文件表示宿主曾批准该配置，不承诺对任意同 UID 原生程序的 OS 隔离；既有 shell/Jupyter 边界不扩大。full 是显式广泛执行授权，切回其他模式仍沿用内存快照而不隐式重读。

### 12.1 3b批准和直接文件边界（D57/D58）

普通approve与CLI Yes不得写入prompt级父目录grant或`workspace_edit`通配grant。同一调用若有多次原生批准，可在该调用独占的continuation上下文累计精确路径/操作批准以完成重试，离开该调用即释放；新的模型调用、嵌套调用或并行child不得继承。approve_rule只持久保存准确建议规则并接续本次调用；approve_session与acceptEdits仍具有既有明确会话范围。同一调用的ask已获批准后不重复原生询问，但能力、plan、目录及其他契约上限仍有效。B23的后端选择含义以本节及ui§4.8为准，不依赖启动参考程序（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R04）。

ACP并发的不同逻辑调用不得共享allow_once的in-flight布尔批准结果。保留权限提示的串行互斥，排队调用在取得提示锁后可重新匹配已经明确授予的session授权；普通单次批准只能唤醒并继续所属调用，不能因此放行另一请求（D57，[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R04）。

Shell直接文件实参按完整解析词与读写角色判定，不能因旧正则仅看到引号片段而将完整词排除；代码字符串、URL等既有排除保持。Jupyter控制路径比较按平台规范化，包括目标尚不存在时的尾段大小写别名；保护检查不将显示用原路径小写化。附件提取等受限原生文件写即使没有可选PermissionEngine仍须执行host-control保护，创建目录或文件前即拒绝；full的既有权限例外保持，§11.2对文件类型的限制不因此取消（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-E01/R01/R02）。 Python程序参数位置复用既有`python_shell_inspection._python_sources`判定；纯接缝`python_source_argument_index(invocation, inspection) -> int | None`（`box_agent/tools/python_shell_inspection.py:381`）返回完整shell words中的Python -c正文索引，由原masker及permissions共同消费，排除完整程序正文，不另建parser，也不删除其中真实inline文件路径的既有fallback。

权限manage及批准回执的取消收束按§11.2和D54执行；不能遗漏回执交付后或候选复核时的取消窗口。共享设置/批准的regular源判定与CAS后写保护同样适用于这些调用，不新增批准文件字段（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R03/E02）。

`ApprovalChange.rollback`（`box_agent/project_approvals.py:46`）在finally收束其仍拥有的live批准记录，不因磁盘CAS冲突而遗留本次未发布批准。每次合法live发布更新仅内存owner token，回执捕获previous/published owner；仅当前owner仍属本回执才恢复previous records/owner，后续合法发布与磁盘后写均保留。不能用空tuple的对象identity代替发布归属；普通错误与原取消的全部cause/context保持，公开调用签名、设置键、RPC和批准文件schema不变（D58，[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R03）。

显式reload遵守D55的严格新批准视图与本组件候选原子发布；`ProjectApprovalStore.refreshed()`只有成功提交才更新原store的仅内存owner，失败/取消零发布、不取得owner。`ApprovalChange.rollback`须在既有store锁内先核验published_owner：已经失去归属即抛`SettingsConflictError`，不调用磁盘rollback，保留新live记录及文件；仍由自身拥有时才执行既有磁盘CAS，并在finally恢复本次owner。核验至收束与同store合法发布序列化，调用方不得持同一把锁重入，不新增锁或全局事务框架。只在finally检查live owner不足以保护磁盘：reload可能保持文件identity不变，旧回执原CAS仍会通过并撤回被新reload收养的文件。普通执行、list与同ID重开保持既有冻结状态，不顺带发布其他组件；`load(workspace, *, home=None)`签名、ApprovalChange四参数构造和四dataclass字段保持，无新公开字段、设置、RPC或持久状态。回归须覆盖同identity、空tuple、失败/取消reload及完整四支取消诊断（D62）。

定位：列表条目与不可变快照 `PermissionRuleEntry/PermissionRulesSnapshot`，宿主变更与当前请求保存 `PermissionRulesRuntime.manage/save_rule`（`PermissionRuleEntry`（`box_agent/permission_rules.py:18`）、`PermissionRulesSnapshot`（`box_agent/permission_rules.py:38`）、`PermissionRulesRuntime.manage`（`box_agent/permission_rules.py:134`）、`PermissionRulesRuntime.save_rule`（`box_agent/permission_rules.py:172`））；批准来源与原子记录（`ApprovalTarget.record`（`box_agent/project_approvals.py:30`）、`ProjectApprovalStore.set_approved`（`box_agent/project_approvals.py:97`））；共享空闲门及两入口派发（`session_configuration_change`（`box_agent/session_control.py:40`）、`manage_session_rules`（`box_agent/session_control.py:53`））。批准文件的实际 snake_case 字段见 [data-model.md](data-model.md) §3.2，不能把管理响应的 sourcePath/entryId 名直接写入该文件。

调用内精确批准由`InvocationPermissionGrant`、`permission_request_grant`及`bind_invocation_permission_grants`协调（`box_agent/tools/permissions.py:68`、`box_agent/tools/permissions.py:80`、`box_agent/tools/permissions.py:96`），continuation在`_PermissionContinuation`中按调用身份拥有（`box_agent/tools/engine/execution.py:65`）；它们均为内存对象，不写prompt级授权或公开持久schema。

### 12.2 目录授权的本机持久化

终端权限对话的 `always allow access to <目录> from this project` 除按会话目录授权立即生效外，把目录的绝对路径追加到工作区 `.box-agent/settings.local.json` 的 `permissions.additionalDirectories`（字符串数组，去重），并保存宿主批准（[data-model.md](data-model.md) §3.2）。写入或保存批准失败时的处理与 `approve_rule` 相同，不显示持久授权成功。

终端 CLI（交互与无头）建立会话时，把本机层中批准匹配的目录按会话目录授权载入；未经批准的项（手工编辑、从别处复制）不生效，可在 `/permissions` 的 `Workspace` 页批准或删除。用户层与项目层的同名键不读取。授权范围与会话目录授权相同，不放开 §12 的硬拒绝路径，也不越过 deny、ask 与能力上限。ACP、SDK 与 ACP 的 `approve_session` 语义不变；`--add-dir` 与 `/add-dir` 仍只属于当前会话。

## 13. 命令 Hook

保留现有 `config.yaml` 的 Python Hook 和 `/hooks list|add MODULE.CLASS|remove MODULE.CLASS|reload`。新增共享设置 `hooks` 中的命令 Hook：事件名映射为 group 数组，每个 group 含 `matcher`（缺省 `*`）与 `hooks` 数组；命令项为 `{type:"command",command:string,timeout?:number}`。timeout 缺省 5 秒，必须大于 0 且不大于 5；一个事件的命令链总预算为 10 秒。工具事件的 matcher 使用共享工具规则，其他事件首版只接受 `*`。先按用户兼容后备规则选取一个用户Hook来源，再按用户、项目、本机来源顺序追加；用户来源可执行，项目和本机来源须批准当前指纹。

`legacy_user`仅作为新`user`的`hooks`命名空间兼容后备：新用户原始对象没有`hooks`键时才采用旧用户hooks；一旦明确声明该键（包括`{}`），用户层Hook完全由新用户字段提供，不按事件回退或重复追加旧用户Hook。活动命名空间非法时仍报错，不能回退旧值或当空配置。project/local及同一来源中显式多条Hook保留原顺序和次数，不按命令文本去重。同步 SDK 的异步需求判断也使用该有效来源与批准规则，不能因共享服务尚未初始化而再次启用被屏蔽的旧 Hook（D56）。首次迁移继续保留未知raw字段，不删改旧文件，不新增迁移持久标记；四原始层API与permissions的追加去重语义均保持（D53）。

fresh同步SDK的Hook探测先按同一活动来源选择，再校验所选hooks命名空间。新user明确`hooks:{}`时，已被遮蔽的legacy非法hooks值不阻断同步入口；活动值非法仍明确报错。探测本身不执行Hook，也不改四原始层读取及未知字段保留（D61，[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R09）。 活动命名空间的纯解析入口为`parse_command_hook_entries(layers)`（`box_agent/command_hooks.py:77`），活动user/legacy命名空间选择本身不读取批准文件。只有fresh入口需要判断project/local命令的有效批准时才使用严格`ProjectApprovalStore.load`；已经绑定的runtime使用其冻结批准状态，不因探测热读磁盘。纯parser不执行Hook，也不承担批准IO（D62）。

事件为 PreToolUse、PostToolUse、UserPromptSubmit、Stop、SubagentStop、SessionStart、SessionEnd、PreCompact、Notification。输入为UTF-8 JSON stdin，至少含event、workspace、sessionId、runId及相应payload；runId仅在真实存在且拥有该事件的Run时填写。无Run的SessionStart/End、初始输入接纳与宿主空闲手动压缩允许空，不伪造Run；已有inputId的UserPromptSubmit保留该关联。子代理的parentToolCallId、subAgentId来自实际call上下文，父调用与并行child互不借用全局mutable当前child状态；活跃Run中的权限Notification必须带真实Run/child身份。事件数据不拼入shell命令。stdout/stderr分别最多保留32KiB，超限继续排空并标记截断；输出不能直接进入ACP stdout或作为权限批准（D60，[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R08）。

exit 0 表示成功；exit 2 在前置事件阻止对应动作。前置启动失败、其他非零退出或超时返回 HOOK_EXECUTION_FAILED，不静默执行；后置错误只报告已经发生的动作。普通执行循环的 Stop/SubagentStop 遇到 exit 2 可把反馈加入当前运行并继续，最多 2 次，超过后为 HOOK_STOP_LIMIT。固定一次模型调用的 batch_files 子代理在正常结果候选也执行 SubagentStop，exit 2 返回 HOOK_STOP_BLOCKED 及反馈，不返回成功、不转入普通循环或伪称预算耗尽。取消、错误、等待输入或预算结束不可恢复运行。每个 child 有独立状态与计数，复用原执行循环。只有正常完成候选进入新增 run.before_finish 接缝，on_done 仍是通知。前置完成门等待期间收到的补充输入，在门返回后通过原注入路径继续处理，不能按旧候选宣布完成；取消和异常仍不恢复运行（D56）。

Stop await成功后，须再次消费本Run在等待期间已经接收的补充输入和本地回复，再重新评估正常结束。取消、错误、等待输入或预算结束不得被该复核复活，Stop/SubagentStop最多两次续跑的既有上限保持；已持久接纳事实不得通过清空队列或历史丢弃（D59，[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R06）。

PreToolUse 通过现有 HookBus 前置接口执行，改写后参数重新校验，再进行最终权限匹配。PreCompact 在实际启动压缩尝试、完成初选 cut 后，并且在摘要请求/日志提交/降级前运行，不能在 Session Log 锁中等待子进程。未达到阈值或仅估算时不触发；T04有真实资源卸载但不删除前缀的候选cutIndex可为0，仍先过同一前置门（§19）；payload 的 cutIndex 是候选切点，最终算法仍可能因受保护回合或实际摘要大小而不替换前缀，Hook 成功不代表压缩成功。保留原压缩算法与受保护回合语义，同次尝试只调用一次前置门。阻止时为 hook_blocked：手动压缩保留原上下文；自动或 reactive 压缩不能发出原超预算请求或经 fallback 绕过阻断。PromptSubmit 在输入持久接受前执行，已接受输入重放与内部续跑不重复调用。SessionStart/End 对应真实 open/close，reason 区分 startup/resume/reconfigure/close，不等于每轮开始/结束；End 失败仍完成清理。关闭会话前须取消并收束本次准备中的输入操作，完成回执只覆盖该操作，不等待调用方整个 Task；已接受的事实按原持久化边界保留，SessionEnd 和资源释放完成后不得再接受输入（D56）。

SessionStart的磁盘恢复为resume、新建为startup、实际重配置为reconfigure；`SessionOptions.project_service_start_reason`的显式reason只决定项目服务事件，不触发第二次Skill/Session Log恢复，None沿原推导。关闭先按§9.1收束会话拥有的输入准备及IO，再派发End并释放。ACP失败/取消重开后的内存快照按§9.1保留至成功发布或明确关闭（D59，[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R05/R10/E03）。

普通Hook错误仍沿现有失败映射；`SessionLogDurabilityError`是原控制信号，必须透传，不能摘要、fallback或改成普通hook_blocked。真实存在的Hook指纹已经过期或批准期间复核冲突，使用共享`SettingsConflictError`，ACP映射为-32000且`data.code="CONFIGURATION_CONFLICT"`；参数形状错误仍为-32602（D60，[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R11/R12）。

宿主接口 `hooks/commands`（ACP `_hooks/commands`）与 `/hooks commands list|reload|approve ID|revoke ID` 使用相同服务；请求为 sessionId/action/entryId/expectedFingerprint，列表包含 generation、事件与来源、指纹、批准/启用状态和 diagnostics。条目为 `{id,event,matcher,command,timeout,scope,sourcePath,fingerprint,approved,active}`；宿主需要看到待批准的准确命令，`command` 仅用于显式管理响应，不作为权限或模型运行事件的额外载荷。变更只在空闲时执行；终端 `/hooks` 图形面板还可按所选条目的 ID 与指纹删除用户、项目或本机来源的命令 Hook；兼容旧用户来源时仅向新用户层写入删除后的 `hooks` 命名空间覆盖，不改旧文件。项目或本机同事件条目因删除而移位时，撤销受影响的旧 ID 批准，不能沿用到其他条目。不扩展 ACP 或文本命令的动作，存量 Python Hook 命令含义不变。取消、超时与关闭须回收并等待本次拥有的进程树，Windows 使用既有 Job 所有权，POSIX 使用进程组。

Windows 命令 Hook 由系统 COMSPEC shell 解释整条已批准命令，使用 shell 启动路径处理带空格或 Unicode 的可执行文件/脚本路径，避免把 cmd 命令误按普通 CRT argv 转义。沿用先挂起创建、加入本次 Job 再恢复的进程树归属；其他既有 exec 调用默认启动方式不变，事件 JSON 仍仅经 stdin 传入。

`runtime.invoke_tool_with_permissions`的可选`on_invoke: Callable[[], None] | None = None`按D60定义为实际执行结果的确认回执：在取得可判定已实际执行的结果或普通执行失败后触发一次，不承诺tool.invoke之前的开始时刻。原生schema、权限、能力、规则、Hook前置拒绝均零确认；schema拒绝无论返回或抛出都相同，包括`ToolSchemaValidationError`、`ToolInvocationRejected`等明确拒绝。普通实际执行异常计一次，批准重试只有最终真实执行计一次；`CancelledError`与`SessionLogDurabilityError`作为未形成执行结果的控制信号，不推定或伪造确认。callback不是执行否决门；普通tool.invoke异常确认后原异常保持主异常，callback自身异常不得覆盖它，也不重复调用或确认工具。main与batch使用同一可信的实际执行分类派发PostToolUse，不把result.success等同executed，不让拒绝调用产生Post。既有调用方是bool确认消费者；省略回调保持原调用方式。内部可选只读预算端口不改变ToolEnginePort必选成员，预算收尾不得被停止钩子续跑（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R07/R11）。

实际执行结果确认与delegated硬额度预留分别按归属收尾（D67）：已预留且已进入真实`tool.invoke`后，即使`CancelledError`或`SessionLogDurabilityError`尚未形成可确认结果，仍保持零on_invoke/Post确认并传播原控制异常，但不得退还已用硬额度。调用前取消及明确typed前置拒绝才释放尚未执行的预留；不能由“未收到结果回执”推导“未执行”或自动退款。沿现有内部预留生命周期处理，不新增公开字段、设置或RPC。

实际事件接线如下；Notification 只消费权限请求类型；终端的回合结束与待批准通知见 ui.md §5.7，不经 Hook 事件。

| 事件 | 触发与来源 |
| --- | --- |
| PreToolUse / PostToolUse | `tools/engine/engine.py` 的真实工具前后门；批处理预读经 `tools/sub_agent_tool.py` 走同一HookBus和实际调用回执 |
| UserPromptSubmit | `Agent._prepare_project_input`，由异步新增输入与 `prepare_injected_input` 在接受前调用；内部续跑显式不触发 |
| Stop / SubagentStop | `kernel/loop.py` 正常完成门；child独立provider，batch固定调用结果由其明确阻断分支处理 |
| SessionStart / SessionEnd | `session_assembly.prepare_project_services` 的真实open（startup/resume/reconfigure）；同步构造Session在首次使用补startup；`AgentSession.aclose`派发End后仍完成清理 |
| PreCompact | `kernel/context_engine.py` 候选尝试门，经循环或 `context_control.compact_session` 桥接，不在SessionLog写锁中等命令 |
| Notification | main/batch以真实call HookContext经既有`HookDispatchPort.observe`派发内部`permission.requested` observer事件，`CommandHookProvider`映射为权限请求Notification并保留provider原有parent/child字段；Hook错误不递归制造通知（D60） |

服务实现为 `command_hooks.CommandHookRuntime` 与 `command_hook_process.run_command_hook`；运行门类型见 `HookRunGatePort`（`box_agent/kernel/ports.py:235`）。新增真实入口验收为 `tests/test_project_services_process.py`，覆盖生产ACP stdio、两工作区、批准/修订冲突、Hook阻断及stdout隔离。

D60的通知接缝为`stream_tool_permission_chain`及公开`runtime.invoke_tool_with_permissions`的可选`notify_permission: Callable[[dict[str, Any]], Awaitable[Any]] | None = None`，`SubAgentTool`的内部retry透传；不改变`ToolInvocationContext`字段。返回值不参与批准，每次只选显式callback或既有`rules.notify_permission` fallback之一，禁止双通知；事件链总预算、来源顺序、取消与错误语义保持。main/batch均传真实call HookContext，不通过全局“当前child”推断归属。不新增模型参数、RPC或设置键。实际入口为`stream_tool_permission_chain`（`box_agent/tools/engine/execution.py:515`）、`invoke_tool_with_permissions`（`box_agent/runtime.py:52`）、`SubAgentTool._invoke_with_permission_retry`（`box_agent/tools/sub_agent_tool.py:516`）；共享结果分类`tool_result_was_executed`（`box_agent/tools/engine/execution.py:176`）消费既有私有拒绝标记及schema/permission结果，不改变公开ToolResult序列化（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R07/R08）。 批处理的`SubAgentTool._invoke_validated`（`box_agent/tools/sub_agent_tool.py:211`）将真实事件context转交既有`execute_with_event_context`（`box_agent/tools/sub_agent_tool.py:668`）；`event_queue`接受Queue或None，无队列时也传递真实事件context，不因此丢失parentToolCallId/subAgentId，不修改base工具公开字段。

定位：`CommandHookRuntime.load/list/manage/provider/dispatch/require/before_compact/close` 与 `CommandHookProvider.get_hooks`（`CommandHookRuntime`（`box_agent/command_hooks.py:126`）、`CommandHookProvider.get_hooks`（`box_agent/command_hooks.py:321`））；子进程结果为 `CommandProcessResult(returncode,stdout,stderr,stdout_truncated,stderr_truncated,error=None)`（`CommandProcessResult`（`box_agent/command_hook_process.py:19`）、`run_command_hook`（`box_agent/command_hook_process.py:54`））。这些是共享服务接缝，命令结果不直接作为模型或 ACP 输出。

## 14. 分层项目指令

并发整合保留双方既有的输入准备/关闭、Stop后重取输入、指令位置投影及授权后消费者接线。共享层只承担一次实际激活，不因两条接线重叠重复激活或在权限/指令门前创建目录、写文件；分段写读取源与最终提交前的指令门保留重试事务，已接纳输入与后写归属保持（D62）。

同一 ProjectInstructionRuntime 为所有入口管理来源、导入图、已激活目录和内容摘要。顺序为用户 `<home>/AGENTS.md`、`CLAUDE.md` → 工作区祖先由远到近 → 工作区 → 实际访问子目录由浅到深；同目录 AGENTS 在 CLAUDE 前，正文带作用域。只扩展原有项目指令块，不修改三份内置模板、固定能力提示、认证或请求标识。

没有有效指令正文时不向模型追加说明、目录清单或空的动态块；宿主仍可列出可管理的缺失来源。原先有正文而之后被移除时，投影删除该受管块并保留其他系统内容，避免为空项目增加固定请求开销。

每轮用户输入按内容摘要刷新已激活来源，已获授权的文件/目录访问增量激活局部来源。按访问发现只限工作区与显式附加目录；full 或单次批准对其他外部路径的访问不额外扫描其目录指令，原文件访问权限不变。首次写入前发现新指令须先交付该指令并要求重试，不能写完再加载。动态块替换已有块，不重复追加；多条 system 消息的请求、预算与压缩投影共同只保留一个受管块，要求等长的同步历史投影保持消息数量和位置。父/子代理在模型请求边界取得一致快照。输入附件从已验证 context.files 取路径；文件工具只使用自身已解析并授权的实际目标。Glob/Grep 激活明确指定且已授权的根或文件；staged_file_write 提交前复核写入指令门，需重试时保留事务，append_file 在读取源之前激活指令。同步 SDK 的普通资源附件也需要异步项目准备，必须在接受前明确要求异步入口，不能静默少发局部指令；已接受输入重放仍幂等（D56）。

D61要求真实ContextEngine的历史、预算、压缩投影与最终请求共用同一受管项目块策略：在整组system消息中最多一个受管块，保留消息位置映射、所有非项目内容与canonical history，不因二次投影重复追加。同步SDK需要文件局部指令准备时按§9.1在接纳前拒绝；纯文本与已接纳ID幂等保持（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R13/R14）。

需要索引对齐的内部同步历史/压缩投影保留消息槽位，canonical history保持；最终`PreparedRequest.context_messages`与`messages`同步移除仅由已撤销受管项目指令块形成的空system，保留原seq映射及user消息身份，不删除原本为空的非受管system或其他非项目内容。实际token预算与最终请求一致，内部历史/压缩索引仍按各自既有契约对齐；不能因内部保位投影先清除标记而把遗留空槽当作普通system转交，不能重复投影追加受管块，快照和激活仍各执行一次。双方原有请求、预算、压缩、`_surface_seq`、canonical及非项目断言继续保留（D62）。

JSONL、邮件、表格读取，带明确目录的grep/glob及附件输出等实际消费者，在完成自身真实授权后统一接入局部指令激活。附件第一次写入发现新规则时必须先交付规则并要求重试，目录与文件均零写入；host-control保护仍先于任何创建。重叠授权根按合法祖先链合并，增加冗余根不能减少已应加载指令，也不能越过任何合法外部根进入未授权祖先（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R15/R16，附件保护另见D57）。

独立的 `@path` 或 `@"含空格路径"` 行导入文件，围栏代码不导入，不改变用户消息附件语法。相对路径基于声明文件目录；用户来源导入只能位于用户指令根，项目来源每一跳只能位于工作区与明确附加目录。固定祖先文件发现不额外授权其目录。同一个祖先目录下已按约定发现的 `AGENTS.md` 和 `CLAUDE.md` 可以互引；大小写差异仅在目标与已发现的固定文件为同一物理文件时等同处理，仍适用单次装载、循环检测及只读规则；规范化真实目标和符号链接不能扩大范围。限制为导入深度 8、64 个文件、单文件 64 KiB、总计 512 KiB；循环、缺失、越界、错误编码或超限给出诊断并阻断相关提交，不静默截断。初始错误保留宿主查看/修复入口，但不得向模型提交不完整指令。导入目标无法展开或解析时，诊断归属父来源并带行号、原目标；父来源正文与修订仍可读取及修复（D56）。

import目标的构造、expanduser或resolve失败均转成带父来源sourceId、父revision、声明行号和原目标的诊断；初始错误仍允许宿主list/read/write修复，不向模型提交部分指令。已有diagnostics字段及错误类型复用，不伪造缺失来源或成功解析（D61，[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R17）。

`active_directories`按canonical唯一目录计数，显式上限1024，与64个指令文件及512KiB总正文上限分别计算。新激活超限以`PROJECT_INSTRUCTION_DIRECTORY_LIMIT`结构化诊断拒绝，live字段、旧快照和已生效目录保持不变；不静默淘汰、不把目录计为文件。内部重开保持同一已接纳集合，派生目录记录只随所属runtime保留，在实际owner释放时清理。该P3处理遵守dev-core§1.4的有界状态要求，不声称1024是实测性能阈值（D61，[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-S01）。

宿主接口 `project/instructions/list`、`read`、`write`（ACP 对应 `_project/instructions/*`）与 `/memory instructions list|show ID|set ID FILE` 共用服务。list 接受 sessionId，返回 revision、sources（id、scope、path、revision、editable、active）及 diagnostics；read 加 id，返回正文与修订；write 加 id、content、expectedRevision，缺失文件的期望修订为 null，已有文件必须精确匹配。只允许管理目标，祖先默认只读；用户/工作区固定文件及已激活授权子目录可编辑。写入原子完成并在下一请求刷新。空闲才可修改，错误与冲突不能伪造成功。

项目指令write在回执已交付或候选复核窗口取消时，按D58收束全部owned IO及未提交回滚，原取消与全部冲突保留，后写不覆盖；普通错误沿现有类型。`/memory instructions set ID FILE`的外部FILE与前像/实际文件读写遵守§11.2普通文件descriptor校验，保留64KiB+1有界校验，拒绝特殊源而不先阻塞（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R03/E04）。

单文件超过 64 KiB 时保留稳定来源 ID 与 `PROJECT_INSTRUCTION_SIZE_LIMIT` 诊断，`editable=false`，未取得完整摘要则 `revision=null`。这不代表文件缺失，不能用 null 修订绕过只读状态。read 明确报告大小和上限，不返回伪造的完整正文；可编辑其导入父文件解除阻断，超大根文件由外部文件编辑手段缩减。其他可有界完整读取的错误来源仍保留摘要与宿主修复能力，不为计算超大源摘要或回滚无限读取原文。

`/memory review` 与原生 MEMORY.md 后端语义保留；项目指令编辑不绕过 MemoryManager、远端或桌面记忆接口。全部有效指令来源进入资源 pin 集合，后续 T04 不卸载它们。

目录变更使用内部异步上下文管理器`ProjectInstructionRuntime.prepare_extra_allowed_directories(paths)`（`box_agent/project_instructions.py:423`）：在既有指令锁内离线程准备新授权根、仍合法的已激活目录及完整候选快照，准备期间不临时修改live字段；yield `(snapshot, publish)`。锁保持到上下文退出，既有刷新、激活、写入和目录设置不能在候选准备与发布间覆盖状态。`publish()`无await，仅在该上下文内调用一次，统一替换根、已激活目录、快照和dirty状态；不得将闭包保存到上下文之外。准备失败或取消且未发布时保留旧状态。既有`set_extra_allowed_directories`（`box_agent/project_instructions.py:445`）复用该接口并保持原返回快照/diagnostics语义；L05目录提交在写metadata前要求候选有效，将publish纳入原同步发布回调，并由既有`session_configuration_change`覆盖准备与持久化收束期间的输入/运行门。该内部接缝不新增ACP字段或持久DTO。

| 共享接缝 | 实际签名或字段 | 源码位置 |
| --- | --- | --- |
| 不可变来源/快照 | `InstructionSource(id,scope,path,revision,editable,active,content,canonical_path=None)`；宿主序列化不暴露内部canonical_path。`InstructionSnapshot` 另持 `imports,active_directories,pinned_paths,prompt`；list只返回revision/sources/diagnostics | `InstructionSource`（`box_agent/project_instructions.py:106`）、`InstructionSnapshot`（`box_agent/project_instructions.py:135`） |
| 来源诊断 | `{code,message,sourceId,path,revision,line?,target?}`；revision可以null，不等于可编辑缺失文件 | `InstructionDiagnostic.to_dict`（`box_agent/project_instructions.py:85`） |
| 刷新与请求 | `async refresh()`、`async snapshot_for_request()`、`rebind()`；请求边界要求有效快照，内部重开保留已激活目录 | `ProjectInstructionRuntime.refresh`（`box_agent/project_instructions.py:412`）、`ProjectInstructionRuntime.snapshot_for_request`（`box_agent/project_instructions.py:416`）、`ProjectInstructionRuntime.rebind`（`box_agent/project_instructions.py:396`） |
| 授权访问 | `async activate_authorized_path(path,*,is_directory=False,for_write=False)`；结果 `InstructionActivation(snapshot,changed,retry_required)` | `ProjectInstructionRuntime.activate_authorized_path`（`box_agent/project_instructions.py:450`）、`InstructionActivation`（`box_agent/project_instructions.py:156`） |
| 宿主读写 | `async list_sources()`、`async read_source(source_id)`、`async write_source(source_id,content,*,expected_revision)`；read含本来源diagnostics，write返回来源字段、content及新revision | `ProjectInstructionRuntime.list_sources`（`box_agent/project_instructions.py:480`）、`ProjectInstructionRuntime.read_source`（`box_agent/project_instructions.py:489`）、`ProjectInstructionRuntime.write_source`（`box_agent/project_instructions.py:497`） |
| 上下文与投影 | 内部纯函数 `project_instruction_messages(messages,prompt,*,preserve_positions=False)` 负责整组system的单块投影；内部同步历史/索引投影传 `preserve_positions=True` 保留槽位；最终请求及其预算按D62去除仅由已撤销指令块形成的空system，压缩消费保持一致。`bind_project_instructions(runtime)`、`current_project_instructions()`、`async activate_project_instructions(...)`、`async project_request_messages(messages,*,runtime=None)`；投影返回副本，位置映射、非项目内容及canonical history不重写（D56/D61） | `bind_project_instructions`（`box_agent/project_instructions.py:579`）、`current_project_instructions`（`box_agent/project_instructions.py:587`）、`activate_project_instructions`（`box_agent/project_instructions.py:591`）、`project_request_messages`（`box_agent/project_instructions.py:599`） |
| CLI/ACP 服务门 | `manage_project_instructions(session,action,*,source_id=None,content=None,expected_revision=None)`；修改使用同一空闲门 | `manage_project_instructions`（`box_agent/session_control.py:78`） |

## 15. 会话 MCP、配置管理与资源输入

### 15.1 来源、批准与连接所有权

用户 MCP 仍为 `<home>/config/mcp.json`，项目为工作区根 `.mcp.json`，均使用 `{mcpServers:{名称:配置}}`。普通用户来源低于本会话项目来源，显式 `SessionOptions.mcp_config` / `--mcp-config` 最高；系统与 connector 的名称受保护，项目和显式来源不能冒名覆盖。旧全局管理入口保留其用户/宿主管理语义，不把项目服务器加入全局来源。实际公开的服务器名和工具名保持不变。

共享 `ProjectMCPRuntime` 持有项目及显式会话来源，向当前会话和子代理提供只读复合目录。工具调用、延迟发现、重连、网络恢复、资源读取与关闭都按连接所有者查找。已有MCP Apps绑定与服务器身份消费方也必须匹配所属实例，不得经同名global来源替代；普通资源协议仍与Apps分开。不得通过替换全局同名定义或修改共享 Tool 的 generation 实现覆盖；关闭会话仅关闭它拥有的连接。项目同名配置不能借用用户层凭据、credentialRef 或已连接实例。

初次装配时，若项目或显式来源无法解析/验证且没有既有有效快照，本Session的MCP目录与绑定进入 `MCP_CONFIGURATION_INVALID` 状态。不能把错误来源当空配置后回退同名全局服务器；实际工具调用、普通资源及Apps消费均应拒绝此Session的MCP使用，宿主诊断/修复入口及非MCP功能保留，其他Session不受影响。显式reload成功后恢复；已有有效快照的reload失败则保留原快照与归属，并报告错误，不发布部分更新。缺少可选项目文件仍是合法空来源。type/transport的非法容器或非字符串值按共享配置验证报错，不让TypeError逃逸为整个会话启动失败。

用户/宿主管理MCP配置属于宿主控制输入，其已解析路径加入 §12 的直接控制路径保护。默认、acceptEdits、plan 下，模型文件写入或原生 `mcp_config` 的 add/update/remove/enable/disable 等持久变更返回 `HOST_CONTROL_PROTECTED`，引导宿主使用 `/mcp`、离线命令或ACP管理入口；list、inspect_browser及已有会话set_browser_mode行为保持。原生工具绑定当前会话自己的权限/模式，不改共享基实例；无明确full授权不启用持久写入。显式full保留原有广泛写能力；项目approve仍只能由宿主调用。此检查沿D33已声明的直接操作边界，不宣称任意同UID程序的OS隔离。

项目 discovery 只解析并报告 pending，不启动命令或连接远端。宿主 approve/enable 用 §12 的私有批准服务批准当前配置指纹，配置变化必须重新批准；显式 CLI 来源代表本次宿主选择，不写回磁盘。已有会话持有来源快照，同 ID 内部重开继承，不因普通模型轮次或另一组件的 reload 扩大来源。撤销/关闭不允许新调用继续使用已隐藏的来源；在途调用按原所有者完成或取消，不能移交到同名的新实例。

`${VAR}` 只在建立运行副本时展开，支持配置字符串中的替换；磁盘和管理结果保留占位，缺失变量仅报告变量名。连接错误与诊断不得带出展开后的环境、headers 或凭据。连接参数、原生认证与已有 timeout 语义保留；普通资源专用服务器按 `resources` capability 接入，不强制调用它没有声明的 `list_tools`。普通资源错误按实际发起该请求的connection诊断配置脱敏，借用global与connector连接同样适用；不使用随后同名替换连接的配置。会话自有App调用按实际session/lease发送证据保留未发送、明确拒绝和结果未知的区别，丢失回复不伪装成已完成业务错误，也不自动重放。

### 15.2 宿主管理

离线命令为 `box-agent mcp add NAME JSON [--scope user|project]`、`list`、`get NAME`、`remove NAME`。JSON 为单个服务器对象文本；`@FILE` 为显式 UTF-8 JSON 文件输入，禁止将普通字符串路径悄悄当 JSON。scope 默认 user，project 使用当前明确工作区。离线管理不需要模型凭据，不启动模型或 MCP 服务器。写入使用同一路径的锁与原子替换，保留其他服务器及无关顶层扩展字段；服务器已知字段仍按原生验证规则检查。

交互 `/mcp` 保留 status/add/remove/enable/disable/reconnect，增加 list/get 与 `--scope user|project`。用户 scope 保留原行为；项目 enable 批准当前指纹并接入当前会话，disable 撤销当前批准，reconnect 只操作所属连接。只读操作可在运行时进行，变更需会话空闲；用户和项目scope均使用共享配置变更门，输入准备期间也为忙，等待锁后复核。保存、批准、连接分别报告，不把配置落盘当作连接成功。交互命令先验证完整action参数和末尾可选scope，非法/缺值/重复旗标与多余参数在写入前拒绝，不回退到user。JSON原文中的引号、反斜杠和scope字样保持数据含义；含空格的显式@FILE使用引号。

新增 ACP 扩展（线上方法名前置 `_`）：

| 方法 | 参数 | 返回 |
| --- | --- | --- |
| `mcp/config` | `sessionId`、`action:list\|get\|add\|remove`、`scope:user\|project`（默认 user）；get/add/remove 加 `name`，add 加 `config` 对象 | `success`、`scope`、服务器列表或单个脱敏 `config`；修改返回配置保存事实，必要时附连接状态 |
| `mcp/project` | `sessionId`、`action:status\|reload\|approve\|revoke`；approve/revoke 加 `name`、`expectedFingerprint` | `generation`、`servers`（name、sourcePath、fingerprint、approved、state、toolCount）、`diagnostics` |

CLI 与 ACP 共用配置/会话服务，不注册为模型工具。list/get/status 不读取并导出凭据存储，保留 `${VAR}` 占位并遮盖字面敏感值。过期指纹为 `-32000/CONFIGURATION_CONFLICT`，忙会话为 `-32000/SESSION_BUSY`，参数非法为 `-32602`；连接、IO、取消按原 MCP/ACP 运行错误处理，保留可用机器码及脱敏诊断。既有无 sessionId 的全局扩展不改义。

MCP批准取消沿D58/D66收束本次回执：先保存原取消及其cause/context，离开原except后等待既有rollback，再用`settings_store._link_cleanup_diagnostics`连接全部清理诊断；原取消仍为主异常，后写、live owner、磁盘CAS和普通错误语义保持。不新增Task、公开字段或RPC；对应`ProjectMCPRuntime.manage`（`box_agent/project_mcp.py:433`）。

### 15.3 `@server:resource` 输入

普通用户文本支持边界处的 `@server:resource`；含空格时使用 `@"server:resource uri"`。服务器名精确对应当前会话可见来源。Windows `@C:/...`、`@C:\...` 继续作为文件路径；邮箱或词中间的 `@` 不触发。现代/legacy/无头/stream-json CLI、ACP、SDK 使用同一异步输入准备服务。

读取使用普通 MCP resources API，不调用 Apps 资源专用入口绕过绑定验证。拒绝 `ui://` 以及协议元数据标明的 App-only 资源。没有资源 capability、未知服务器、未批准来源、缺失资源及非法返回均明确报错，不发起替代网络读取。连接器来源继续受宿主当前选择范围限制，普通资源引用不能绕过该选择；来源存在但当前不允许读取时返回 `MCP_RESOURCE_NOT_ALLOWED`。

一次输入最多 16 个资源引用（按出现次数）；同一 server/URI 去重读取。每项文本 UTF-8 最多 1 MiB，整次最终投影中的资源文本按出现次数累计最多 4 MiB，不能因读取去重而重复展开突破上限。每项解码 blob 最多 8 MiB，整次去重读取的各资源返回内容（UTF-8文本与解码后二进制合计）累计最多 16 MiB；不同URI返回同一哈希也计入载荷总量，磁盘哈希去重不抵扣读取限额。重复引用同URI不重复计读取字节；图像的实际投影次数仍计入既有图片数量及请求预算。先检查编码长度再解码。每次资源请求最多 30 秒，整次资源准备最多 60 秒；取消停止本次读取并清理未接纳的临时资源，不关闭别的会话连接。一个引用的多条内容也纳入上述总量。超限报错，不截断正文或悄悄丢弃内容。

文本冻结为实际返回正文；合法图像复用已有图片格式、尺寸及总数量验证。其他 blob 保存为会话拥有、按内容摘要命名的不可变附件，返回可恢复的附件引用及 MIME/大小/摘要，URI 或返回名称不能决定本机路径。文件只读能力只覆盖本输入实际保存的哈希文件，不能为附件开放整个会话目录；用户提供的 `UserInput.context` 不能自行构造宿主已批准的资源事实。这里限制的是本次资源输入新增的授权；既有工作区、明确附加目录和显式full路径权限继续按原策略生效。不能因为另一个Session拥有某附件，就撤销调用方原本已具备的文件读取权限，也不新增跨Session的全局资源根deny表。不同owner的资源store、冻结事实与新grant互不串用，不将这些逻辑归属宣称为独立文件系统沙箱。持久 Session 使用会话 sidecar，恢复时检查内容摘要；现有会话fork须复制实际引用的owned附件并绑定新会话归属，保留原输入指纹和内容，不依赖旧会话目录持续存在，也不继承其额外目录授权；没有原生 SessionLog 的直接 SDK Agent 使用本 Agent 拥有的临时资源目录，关闭时释放，不宣称可跨进程恢复；通用 SessionStorePort 不要求磁盘 path，不能把实现该端口的其他存储误当成原生日志目录。

共享顺序为：检查原始请求身份和已接受重放 → 新请求解析/冻结命令 → 解析有效输入中的资源 → UserPromptSubmit → 接纳与持久化。已经接受的重放在前两步之间结束，不能先重读变化的定义或网络。同步低层输入 API 遇到需要这些异步准备的输入应明确要求使用异步入口，不能悄悄跳过。

全部资源成功且拥有者仍有效后才接纳输入。输入事实分别保留原请求指纹、引用来源与冻结内容/附件摘要；已接纳同 ID 的同指纹重放不再次访问服务器，也不因远端变动重写历史。同 ID 不同指纹仍报冲突。接纳前失败可重试，但不能拼接两次读取的部分结果。MCP图片与已有直接图片、本地文件图片的索引在成功冻结时统一保持实际对应，失败不部分修改。直接Agent与Session关闭均先收束已有输入准备，关闭后不得再接受输入事实或授予资源能力。资源投影和普通附件授权相互独立；内容仍是用户引入的外部数据，不成为系统指令或权限批准。


### 15.4 字段与实现定位

| 入口或数据 | 字段与消费规则 | 源码位置 |
| --- | --- | --- |
| 显式Session配置 | `SessionOptions.mcp_config` 为可空完整 `{"mcpServers":{...}}` 对象，关键字参数；原extra_mcp_sources保持兼容 | `SessionOptions.extra_mcp_sources`（`box_agent/session_context.py:49`）、`prepare_project_services`（`box_agent/session_assembly.py:519`） |
| 配置list/get | list返回`success,scope,path,servers[{name,config}]`；get为`success,scope,path,name,config`；config已脱敏 | `manage_mcp_configuration`（`box_agent/mcp_configuration.py:48`） |
| 配置add/remove | `success,scope,path,action,name,saved:true,connected:false`；保存不等于连接 | `manage_mcp_configuration`（`box_agent/mcp_configuration.py:48`）、`amanage_mcp_configuration`（`box_agent/mcp_configuration.py:88`） |
| 项目状态 | `generation,servers[{name,sourcePath,fingerprint,approved,state,toolCount}],diagnostics`；state为`closed/disabled/pending/failed/connected/configured` | `ProjectMCPRuntime.list`（`box_agent/project_mcp.py:239`） |
| 资源输入事实 | `mcpResources:[{server,uri,contents}]`；原输入fingerprint保持。text内容为`type,text,mimeType,size,sha256`；image为`type,mimeType,sha256,imageIndex`；blob为`type,contentRef,sha256,size,mimeType` | `freeze_mcp_resources`（`box_agent/mcp_input_resources.py:261`） |
| blob内容引用 | `contentRef="resources/<sha256>"`；投影文件URI绑定当前owner，fork复制正文并重新绑定URI；无日志SDK仅临时store | `SessionResourceStore`（`box_agent/mcp_input_resources.py:78`）、`rebind_resource_links`（`box_agent/mcp_input_resources.py:218`）、`copy_session_resources`（`box_agent/mcp_input_resources.py:226`）；`SessionService.fork`（`box_agent/session_control.py:388`） |
| 来源及真实调用门 | 初始配置错误、失效来源和owner在目录与实际执行前检查；逐iterator pull绑定，不改借入工具 | `ProjectMCPEvents`（`box_agent/project_mcp.py:40`）、`ProjectMCPRuntime.require_tool_binding`（`box_agent/project_mcp.py:263`）、`ProjectMCPRuntime.get_connection`（`box_agent/project_mcp.py:273`）；`invoke_tool_once`（`box_agent/tools/engine/execution.py:147`） |
| 资源与Apps | 普通资源沿当前可见连接；Apps保留原completed_call的EOF后验绑定 | `ProjectMCPRuntime.read_resource`（`box_agent/project_mcp.py:532`）、`current_mcp_app_binding`（`box_agent/tools/mcp_loader.py:4119`） |
| CLI及共享管理 | 离线JSON/显式@FILE、交互scope与会话管理共用服务 | `parse_mcp_server_json`（`box_agent/mcp_configuration.py:41`）、`_local_terminal_command`（`box_agent/cli.py:4000`）、`manage_mcp`（`box_agent/terminal_mcp.py:163`）、`manage_session_mcp_project`（`box_agent/session_control.py:91`） |

ACP管理错误保持`data.code`：`CONFIGURATION_CONFLICT`、`SESSION_BUSY`、`MCP_CONFIGURATION_IO_FAILED`及其他ProjectMCPError为`-32000`，参数和类型错误为`-32602`（`BoxACPAgent._dispatch_ext_method`（`box_agent/acp/__init__.py:5242`））。资源/命令输入准备中，带code的ValueError为`-32602`，带code的RuntimeError为`-32000`（`BoxACPAgent._freeze_prompt_input`（`box_agent/acp/__init__.py:3676`））。

MCP机器码包括`MCP_CONFIGURATION_INVALID`、`MCP_CONFIGURATION_IO_FAILED`、`MCP_OWNER_CLOSED`、`MCP_APPROVAL_REQUIRED`、`MCP_SERVER_UNAVAILABLE`、`MCP_BINDING_EXPIRED`、`MCP_SOURCE_CHANGED`、`MCP_SESSION_REINITIALIZED`、`MCP_CONNECTION_FAILED`、`MCP_RESOURCES_UNSUPPORTED`、`MCP_RESOURCE_NOT_ALLOWED`、`MCP_RESOURCE_INVALID`、`MCP_RESOURCE_LIMIT`、`MCP_RESOURCE_READ_FAILED`、`MCP_RESOURCE_UNAVAILABLE`。诊断只描述当前事实，不导出展开后的凭据。

## 16. 自定义任务命令

### 16.1 定义与发现

读取 `<home>/commands/*.md` 与工作区 `.box-agent/commands/*.md` 顶层 UTF-8 文件，每来源最多 256 文件，每文件最多 64 KiB。名称沿 Skill 语法 `[a-zA-Z0-9][a-zA-Z0-9._-]*`，目录键使用 casefold；项目同名覆盖用户，同来源规范化重名报错。所有内置命令规范名和别名始终优先，冲突自定义定义只列诊断，不能劫持或阻断内置入口。与当前可显式调用 Skill 同名时，该自定义定义不可用，含糊的 `/NAME` 返回 `COMMAND_NAME_CONFLICT`；显式 `/skills use NAME` 保留原Skill语义，用户也可重命名自定义定义。不能静默运行另一种同名任务。发现只读文件，不执行其中代码。只有输入开头完整的 `/name` token 触发，正文中普通斜杠不触发。无效项目同名定义阻断该名称并报告诊断，不静默回退用户定义；其余有效命令仍可用。

YAML 前言仅支持：

| 字段 | 规则 |
| --- | --- |
| `name` | 可省略；提供时为字符串，规范化后必须等于文件名 |
| `description` | 字符串；省略为空 |
| `argument-hint` | 字符串；省略为空，仅供宿主提示 |
| `allowed-tools` | 字符串数组或单字符串；复用 Tool(specifier) 规则及括号外逗号/空白分隔。省略继承，显式 `[]` 或空字符串表示无工具；数组中的空项、null、非字符串非法 |
| `model` | 非空字符串，按当前/宿主授权自动路由候选验证；省略继承 |

重复 YAML 键、未知字段、错误类型、非法/空名称、过大文件与名称冲突均提供明确诊断。单文件YAML解析深度失败记COMMAND_FRONTMATTER_INVALID，保留该坏定义遮蔽语义而不阻断其他合法定义和普通输入。列表提供 name、description、argumentHint、source、revision、diagnostics；ACP 标准 `available_commands_update` 只发布可实际调用的自定义任务命令，不把 `/copy` 等本地管理入口宣称为 ACP 能力。本轮仅提供这些数据，不新增 U/W 面板。

### 16.2 展开与执行

结构化 UserInput 只在首个 block 为 text 时识别其开头（可有前导空白）的 `/name`；参数尾部仅来自该 block。只替换这一 text block，其余 text/image/resource_link 按原顺序与内容保留，不把多段文字合并后挪动附件。整份原 UserInput 的指纹保持不变。

命令解析保留原始参数尾部的引号、空格、Unicode 与换行。 命令名后的第一个空白字符是语法分隔符并被消费，其余尾部逐字保留；CRLF作为一个换行分隔符整体消费。例如 `/demo  A  ` 的参数为 ` A  `，`/demo\nA\n` 的参数为 `A\n`，CRLF输入同样保留后续原始行尾。正文中的每个字面 `$ARGUMENTS` 一次替换为该尾部，不递归、不执行 Shell/反引号/环境替换；没有占位且尾部非空时，以 `\n\nArguments:\n` 附加原文。不要使用会 strip 尾部的通用命令分词结果作为参数事实。 单个展开后的命令正文最多1 MiB UTF-8，须在替换分配前按占位次数和参数字节数校验；超限返回 `COMMAND_EXPANSION_TOO_LARGE`，不截断或构造巨型中间字符串。

共享解析产出结构化 `CommandInvocation`（原输入、展开正文、定义修订、局部模型选择、工具上限），沿原 RunRequest 与唯一执行循环传递，不用隐藏文本标记防止重复展开。 `RunRequest` 增可选 `command_invocation:dict|null`，内容为经验证的CommandInvocation.snapshot纯JSON值；缺省为空时保持旧序列化形状。CLI的CommandOutcome持有相同结构，不再次读取命令文件。显式 `/skills use` 由宿主设置 `RunRequest.metadata.explicit_skill_invocation=true` 来绕开含糊自定义命令解析，仍走原Skill范围和调用上限；不从UserInput.context或未声明ACP元数据照搬此内部选项。原输入身份与已接受重放规则不变，已接受执行意图随输入事实冻结。CLI 两条交互路径、无头/流式输入、ACP 与 SDK 共用。命令识别和冻结在输入接受、历史编辑与模型提交之前完成；指纹仍代表用户原请求，保存的展开事实用于已接受重放，不因定义文件后来变化重新展开。

`allowed-tools` 是调用局部能力上限，与实际父能力取交集，不生成 allow 规则或权限应答。可见 schema（含已缓存 PreparedTools）、真实 invoke、动态 call_tool、Skill 间接使用及子代理均受同一上限；specifier 在真实参数上复核，不能仅隐藏名称。deny/ask、目录授权、plan 和其他更窄上限继续有效。显式无工具不得因空值被当作“未指定”而恢复工具。 V2运行时自有的tool_search/call_tool属于访问入口：父会话原本提供这些入口且交集仍有可用目标时，可保留它们以访问合法目标；搜索结果及call_tool解析后的真实目标、最终参数仍逐项受同一上限。显式无工具或交集为空时不提供这些入口；原deny/ask规则继续有效。这不是对任意同名插件工具的豁免，也不增加目标权限。 `sub_agent_checkpoint`不享受访问入口豁免；使用work_items的子代理若受调用上限限制，须允许该实际工具，否则在启动子模型前返回明确能力不兼容，不能运行一个缺少必需checkpoint工具的流程。没有调用上限的既有委派行为保持。

model 只允许当前绑定或宿主已授权自动路由池；手动锁定时不能借命令换到别的模型。创建调用局部 client/options，保留会话关联信息，不改父默认模型、设置或配置文件。拒绝不支持选择，不能解析字段后静默不用。准备失败、取消及并行子任务不得污染父会话的模型和能力状态。UserPromptSubmit 接收展开后的有效用户文本，并附命令 name/revision 与原始请求身份；不再次展开已冻结结果。

当前运行中的 supplement/steer 注入不创建新的 Run；含显式 model 或 allowed-tools 的命令须返回 `COMMAND_REQUIRES_NEW_TURN`，不能忽略字段或修改活动运行。宿主可在下一独立回合提交；只展开正文且无局部选项的命令仍可作为普通补充输入。


### 16.3 冻结事实与ACP发布字段

`CommandInvocation.snapshot()`（`CommandInvocation.snapshot`（`box_agent/custom_commands.py:110`））保存以下纯JSON字段：`schemaVersion:1,name,source:{scope,path},revision,originalFingerprint,originalInput,expandedInput,model,allowedTools`。冻结内容不覆盖本次宿主input_id；快照先于宿主分配ID而为null时可绑定本次身份，两份非空身份冲突明确拒绝。接受身份从有效历史取得，正常压缩不丢失幂等记录，reset和历史修订仍按原时间线撤销事实。只实现最小写入Port而不提供原历史读取的Store、以及无日志Agent，在当前实例内保留接受事实，不宣称能从压缩表面跨实例恢复被省略的身份。两份Input均为`{blocks,context,input_id}`；model为字符串或null，allowedTools为字符串数组或null，空数组与null的能力语义按§16.1。反序列化校验字段集合、版本和原输入指纹，不能把新的快照当作已经接受的输入记录。

CLI `CommandOutcome.command_invocation`与宿主`explicit_skill_invocation`位于`CommandOutcome`（`box_agent/cli_commands.py:53`）、`CommandOutcome.command_invocation`（`box_agent/cli_commands.py:60`）；显式Skill入口在`CommandController._skills`（`box_agent/cli_commands.py:1181`）。共享原身份判断为`AgentService.start`（`box_agent/agent_service.py:45`），可调用目录与准备服务为`invocable_command_catalog`（`box_agent/input_preparation.py:42`）、`aprepare_user_input`（`box_agent/input_preparation.py:66`），异步补充输入为`asubmit_user_input`（`box_agent/injections.py:181`）。

标准`session/update`的update对象含`sessionUpdate:"available_commands_update",availableCommands:[{name,description,input?:{hint},_meta:{source,revision}}],_meta:{diagnostics}`（`BoxACPAgent._publish_custom_commands`（`box_agent/acp/__init__.py:3660`））。列表先应用名称冲突和当前模型授权，不发布无法实际调用的定义；初始化及prompt前更新，同一目录不重复通知。

## 17. 自定义子代理类型

`sub_agent` 增加可选 `agent_type`，复用现有 AgentRegistry 的用户/项目 agents 定义、JSON/YAML/Markdown、extends、同名覆盖和内置名保留。不得创建另一条执行循环或调用修改父 Session 的 apply_agent_profile。类型 instructions 进入已有显式委派用户上下文，只扩展定义来源，不改三份内置模板和固定能力提示。

类型快照保留 extends 链合并后的 declared_fields，区分省略、显式 null 与实际设置，不把 AgentProfile 的默认值误当类型声明。原 AgentProfile 允许的 null 继续表示不覆盖父值，不构成有效压缩或权限模式设置；非法类型仍按 Registry 报错。tools/skills 在调用省略时使用类型明确声明的集合，否则沿用原默认；之后能力取“有效请求 ∩ 类型声明 ∩ 父当前可继承实际能力 ∩ 原 CapabilityResolver”。tools/skills 显式空集合保持为空；明确越权请求使用原结构化能力错误，不能静默扩大。mcp_servers 只收窄已授权可见来源，不触发加载未授权服务器。继承原 write_scope、禁止递归、工具与模型预算、取消、资源及并行限制，并继承 §16 的调用上限。 类型skills列表声明可显式选择的根Skill，沿原CapabilityResolver展开其required_skills闭包；依赖仍必须处于父Skill范围、blocked及调用上限内。显式请求其他根名称报错，空列表不加载依赖。descriptor记录实际完整闭包，handoff同时保留根选择与实际上限，恢复不能因依赖声明变化扩大冻结能力。

| 类型字段 | 子代理行为 |
| --- | --- |
| `model` | 当前绑定或宿主授权自动池；保持父手动锁，使用局部 client，两个策略均生效 |
| `effort` | 按实际模型能力验证，局部克隆保留 SessionBoundLLM 的 session/turn/client-info；省略继承，显式 default 清互斥字段并恢复真正 provider 默认 thinking |
| `execution_profile` | 两策略均应用于独立消息与 Skill 副本；fast 减少可选/自动正文预载并限制可选研究 Skill，standard/deep 不能解除父限制 |
| `auto_compact`、`compact_threshold` | 仅 general_loop，省略/null读取父会话当前context_policy，显式值仅覆盖本child；使用每 child 独立的压缩引擎与阈值状态；关闭压缩后预算不足明确停止。batch_files 明确提供非 null 压缩设置时报不兼容，保持一次 generate 与完整原文件预算，不暗中摘要 |
| `permission_mode` | 明确提供非 null 值时本期报不支持独立子模式；省略或原格式允许的 null 继承父真实权限。child 不是独立 AgentSession，不能仅改字符串声称已获得完整 default/plan/full 生命周期 |

fast 仅在最终reader能力能实际读取所选Skill及其依赖时可使用 Skill 引用；reader名称存在但路径specifier、Skill访问范围或文件权限不允许时使用完整正文，不扩大reader权限。batch 或没有 reader 时，明确选定的 Skill 仍提供完整正文并按原模型预算检查，不额外编造正文上限、截断内容或仅因 fast 拒绝整条策略。可选 Skill 选择复用原显式选择规则，但任何父能力上限始终有效。类型的工具声明不会自动改变 write_scope、目录授权或写操作审批。

模型/effort/执行策略的纯逻辑放中立层，或由外层注入工厂，不让 tools 反向依赖终端控制层。既有 general_loop 与 batch_files 两条策略均使用实际局部模型预算；兄弟 child 与父状态互不覆盖。

`resume_from` 保留同一 SubAgentTool 实例的一次性 handoff，最多 32 项、跨进程重启不可用。descriptor/handoff 保存解析后的完整类型与修订、实际能力、含 specifier 的调用上限和模型纯值快照，不保存活 client 或父 Session。恢复不重新解释已变化的同名定义，但须重新核对父当前能力及模型权限；不能同时提供新的 agent_type，不能通过旧快照恢复已撤销能力。

### 17.1 类型与局部策略定位

| 行为 | 源码位置 |
| --- | --- |
| Registry解析与声明字段快照 | `AgentRegistry.resolve_type`（`box_agent/agent_profiles.py:179`）、`AgentTypeDefinition`（`box_agent/agent_types.py:10`）、`ChildParentPolicy`（`box_agent/agent_types.py:44`） |
| 类型/父策略provider与agent_type工具schema | `SubAgentTool.set_agent_type_provider`（`box_agent/tools/sub_agent_tool.py:288`）、`SubAgentTool.set_parent_policy_provider`（`box_agent/tools/sub_agent_tool.py:291`）、`SubAgentTool.parameters`（`box_agent/tools/sub_agent_tool.py:555`） |
| 执行参数与冻结类型恢复 | `SubAgentTool.execute`（`box_agent/tools/sub_agent_tool.py:1705`）、`SubAgentTool._execute_delegation`（`box_agent/tools/sub_agent_tool.py:1748`） |
| 局部模型绑定及纯值快照 | `InvocationModelBinding`（`box_agent/llm/invocation_policy.py:70`）、`bind_invocation_model`（`box_agent/llm/invocation_policy.py:120`） |
| 调用能力交集、真实参数与快照 | `InvocationCapabilities`（`box_agent/invocation_capabilities.py:22`）、`InvocationCapabilities.check_invocation`（`box_agent/invocation_capabilities.py:48`）、`InvocationCapabilities.snapshot`（`box_agent/invocation_capabilities.py:61`） |

模型纯值快照为`model,provider,context_window,max_output_tokens,effort,thinking_enabled,default_thinking_enabled`，不保存live client。work_items所需checkpoint属于child-owned工具，显式合法声明不要求父工具表拥有该实例；类型tools、显式required_tools与当前调用上限都须允许它，空集合没有豁免。实际工具与descriptor/handoff快照均包含通过验证的checkpoint。能力不兼容时为`CAPABILITY_CONSTRAINT_CONFLICT`，在子模型启动前拒绝；该前置拒绝按§13/D60保持零执行确认，真实执行后失败仍保留一次确认。原无调用上限的委派行为保持。

## 18. 文件与对话检查点

### 18.1 命令、覆盖和归属

- 保留 `/rewind [TURNS]` 只回退会话的兼容语义；新增 `/rewind list`、`/rewind code|conversation|both [TURNS]`。TURNS为正整数、缺省1，与现有有效用户回合边界一致；交互终端中无参数的 `/rewind` 打开回退菜单（ui.md §5.7）；非交互与带参数的写法按本节语义。
- 通过关键字会话选项 `SessionOptions.code_checkpoints:bool=False` 显式启用，交互CLI传true；SDK/无头默认关闭，ACP不自动启用，既有change_checkpoint参数、目录归属与回执形状不改。启用本地持久检查点需要SessionLog，缺少时明确报错；不增加全局配置键。回合开始/结束由共享会话服务协调，实际写入取自已有ChangeCheckpointTarget、before快照及file_changes_version=2摘要回执；可选recorder缺省None。显式外部checkpoint owner继续优先，本地回合不得覆盖其目标；若同时请求本地捕获而无法共享归属，列为unavailable并给出external-checkpoint原因。
- recorder进入公共文件捕获/提交点，传播到子代理及线程中的实际写入；不能只扫描父日志推断child写入。不同会话/回合/并发工具具有准确owner，取消后不把旧写入计到新回合。
- 只覆盖Box文件工具的已知写入，限当前工作区；不为K02新增文件删除工具；恢复新建文件时可删除该受管文件，外部或shell删除仍属于冲突/未覆盖，不能凭空声称拥有删除回执。沿用原检查点排除规则：任意路径段的.box-agent/.box-agent-scratch，以及仅工作区根的.box-agent-staging；列表明确展示；shell、外部程序、未支持的工具或工作区外写入不能声称可恢复。list明确展示覆盖、完整性及不可用原因。
- 受管写入若before读取失败/未知、快照或摘要保存失败、完成回执无法确认，应将本回合标为unavailable并保留原因；不能因原file_change_result未给回执而把它当作零修改ready。文件工具原有写入能力和失败结果保持，不为检查点失败伪造写入失败或成功。
- 每会话最多保留100个未过期回合、512MiB的检查点正文，before/after单文件均最多50MiB；超限明确unavailable或expired，不静默保存不完整检查点。共享快照按实际引用保留，释放不删除仍被其他有效检查点使用的正文。 每回合捕获元数据最多2048条不同路径，每类原因/未覆盖提示最多32条；超限为unavailable/capture-limit，文件工具继续原有行为。重开遇到未完成的open捕获为unavailable/interrupted-capture，不能当作零修改ready。

### 18.2 持久化与恢复

- manifest为增量新格式，记录version、session/turn/workspace、历史revision、文件相对路径、before完整快照引用/摘要及末次after摘要、写入连续性和失败原因。状态为open/ready/unavailable/restoring/restored/expired/conflicted/recovery_required；journal记录一次恢复操作ID、准备的历史目标、文件计划、每步提交与补偿结果。
- 恢复前先验证整个范围：当前活动历史分支与工作区、受管路径及无越界symlink/特殊文件、当前内容等于记录的after、before快照完整、同文件多次/跨回合写入连续。任一冲突拒绝整个恢复计划，不覆盖外部编辑，也不先改部分文件再报告验证失败。
- 为本程序协作的目标按稳定顺序取得既有destination锁；不宣称可对不合作的外部编辑器实现全局原子性。实际替换前复核当前版本；补偿前也复核，不能覆盖此后新写入。
- prepare可取消；进入实际提交后先确定文件提交/补偿所有权，再传播取消。`both`先准备history投影，再执行文件恢复，再append+flush对应history/revise，最后激活内存视图；失败由journal记录并按实际结果补偿，不能先显示历史恢复成功。
- 恢复进程中断留下的journal可按文件与SessionLog实际事实重建状态；已持久成功的history revision不能被当作未提交回滚。无法安全补偿的路径保持明确conflict/recovery_required并保留快照，不能隐藏部分效果或毁掉外部修改。此状态可通过list诊断，后续操作不得伪称恢复完成。
- code-only保留既有对话回合，但须持久记录真实的恢复操作事实，随后模型请求可见简短runtime提示（已恢复的路径/重读要求，不伪造用户输入或旧工具结果）；失效对应文件读缓存与资源ledger。该事实与journal使用同一operation ID，恢复重试不能重复添加。conversation-only继续原语义，不恢复文件。
- 已完成code-only的整个恢复操作组可以作为后续both计划中已满足的文件步骤；先复核恢复后的摘要/身份及活动历史分支，再补回退对话。相同范围的code重试复用原operation ID和事实，不再次写盘或追加提示。both补做使用独立journal操作ID并关联原code操作，不能把已有code恢复事实误认成新history/revise已提交。若只选择先前多回合操作的一部分，明确不可用；组合已恢复组与后来写入时须按实际逆序文件计划验证连续性，不能把已恢复文件向前推进或覆盖外部变化。
- 同ID重开读取检查点；fork不借用父会话代码检查点，继承历史的code/both回退明确不可用。旧会话没有manifest时会话回退仍可用，代码回退返回无可用检查点。已建立且没有受管文件修改的有效回合是零文件ready检查点，both仍可回退对话；不能把未捕获的shell影响声称已恢复。

D68补齐恢复归属：session-backed conversation/code/both恢复在原配置变更门内完成准备、提交与激活，期间不得成功接纳随后被裁掉的新输入。conversation/both激活后从有效用户事实重建Session.source_text并同步工具环境；已持久激活后再传播取消也须完成该同步，code-only保留来源。manifest与journal先核验稳定日志身份再按seq关联或执行恢复；未重建旧日志可迁移无身份格式，重建/身份不符旧存储隔离保留，新世代仍可捕获新回合。prepare/commit收束中原取消优先，后到I/O错误保留因果诊断，未取消的普通错误语义不变。

### 18.3 API与验证

- 共享服务提供checkpoint list/prepare_restore/restore；返回checkpoint ID、目标turn/revision、mode、实际state、文件回执/冲突与warnings。CLI只适配，不新建事务数据库或第二执行循环。
- 验证单/多文件、同文件连续写/跨回合、创建/删除/空文件、child与并发ownership、失败不伪成功、完整预检、外部编辑/symlink/越界/损坏快照、取消各窗口、部分提交与补偿/重开journal、历史写入失败、fork/旧数据、容量与Windows路径/锁。实际CLI进程验证默认conversation与显式code/both。

### 18.4 实际服务接口与结果

共享文件服务取自 `box_agent.file_checkpoints`：`FileCheckpointStore(session_log, workspace_dir)`，异步 `load(*, agent=None)`、`begin_turn(turn)`、`end_turn(capture)`、`list()`、`prepare_restore(*, mode="code", turns=1, agent=None)`、`restore(plan, *, agent=None)`。`FileCheckpointEvents(events, capture)` 为逐次 `anext/aclose` 绑定捕获归属。宿主使用 `SessionService.checkpoints(log_or_session, action="list", *, mode="code", turns=1)`；action为list或restore，mode为code/conversation/both，restore在共享服务内完成准备和提交。

共享历史准备对象可携带仅进程内的激活回调；session-backed conversation/both在持久提交和live投影完成后，以该回调同步有效用户来源，再交付后续取消；提交前失败/取消不激活，code-only不裁剪来源。回调同步执行且每次成功激活只调用一次，普通错误不吞；没有回调的既有消费者行为不变，不增加RPC或持久字段。

D70整合：同一次恢复只尝试一次来源回调；durable revision已更换且日志未failed、激活未到来源回调时，仍在原配置门内按已提交有效事实同步，保留原失败或recovery_required。有效来源包含同回合真实user补充、命令原始输入与冻结前MCP userRequest，排除runtime/local_reply；不以turn/binding后的首条位置替代用户归属，也不猜测旧日志未保存的原文。

D71补齐来源发布的归属与故障交付：原始用户事实提取仅由共享AgentSession持有，不能反向依赖终端宿主服务。恢复主路径已经抛出异常时，先保存原异常和已有链接、退出异常处理块，再进行一次必要补绑；普通补绑故障连接到完整诊断图，最终仍交付原取消或原错误。正常返回`recovery_required`时，普通补绑失败以`USER_SOURCE_RESTORE_FAILED: ...`追加到既有warnings，保留原state、files、conflicts与其他warnings；若没有原控制异常，补绑产生的新取消、KeyboardInterrupt或SystemExit须继续传播，不转成warning。已有控制异常保持原拥有者交付优先；若此前只有普通故障而补绑产生新的控制异常，以新控制异常交付，同时连接原普通故障和它的全部诊断。无原失败时普通来源回调错误原样抛出；无论失败发生在哪一步均不重复来源回调，不新增公开或持久字段。

已进入journal的操作结果含 `session_id,operation_id,mode,state,checkpoint_ids,target_turn,revision_id,files,conflicts,warnings,coverage`。files逐项返回`path,before_sha256,after_sha256,applied,compensated`，before/after以这次恢复操作为视角；list返回`session_id,mode:"list",state,coverage,checkpoints,warnings,operations`，checkpoint带活动历史分支标记active，operations不含files计划正文。合法零文件回合仍可有ready记录，未捕获的外部写入始终在coverage中明确排除。

准备阶段尚未进入journal的CheckpointError由SessionService转换为`state,code,checkpoint_ids:[],target_turn:null,revision_id,files:[],conflicts,warnings`及session_id/mode，没有operation_id；conflicts逐项为path/code。conversation沿旧rewind返回实际revision和空文件列表，不创建代码恢复journal。不合法的action或mode抛ValueError。

CheckpointError代码按真实失败区分：`AFTER_UNCONFIRMED,BEFORE_UNAVAILABLE,CAPTURE_INCOMPLETE,CHECKPOINT_BUSY,CHECKPOINT_OWNER_CONFLICT,CHECKPOINT_UNAVAILABLE,COMMIT_OWNERSHIP_UNKNOWN,EXTERNAL_MODIFICATION,FILE_CHANGED,FILE_LIMIT,HISTORY_CONFLICT,RECOVERY_REQUIRED,RESTORE_GROUP_INCOMPLETE,SNAPSHOT_INVALID,SNAPSHOT_UNAVAILABLE,STORAGE_LIMIT,STORE_UNAVAILABLE,UNSAFE_PATH,UNSAFE_STORE,WRITE_CONTINUITY_CONFLICT`。捕获错误会使检查点不可用，不改写原文件工具的成功或失败结果；恢复错误不会以空计划伪造成功。

| 接缝 | 源码位置 |
| --- | --- |
| 会话选项与日志前置条件 | `SessionOptions.code_checkpoints`（`box_agent/session_context.py:33`）；`AgentSession.open`（`box_agent/agent_session.py:275`） |
| 恢复后绑定共享store | `AgentSession.open`（`box_agent/agent_session.py:275`） |
| 实际turn开始与收束 | `Agent.run_events`（`box_agent/agent.py:1556`） |
| 捕获、逐次事件绑定、store | `CheckpointCapture`（`box_agent/file_checkpoints.py:169`）、`FileCheckpointEvents`（`box_agent/file_checkpoints.py:298`）、`FileCheckpointStore`（`box_agent/file_checkpoints.py:315`） |
| 回合开始/结束、list/load | `FileCheckpointStore.begin_turn`（`box_agent/file_checkpoints.py:415`）、`FileCheckpointStore.end_turn`（`box_agent/file_checkpoints.py:450`）、`FileCheckpointStore.list`（`box_agent/file_checkpoints.py:512`）、`FileCheckpointStore.load`（`box_agent/file_checkpoints.py:574`） |
| 全量准备、中断恢复、实际提交 | `FileCheckpointStore.prepare_restore`（`box_agent/file_checkpoints.py:645`）、`FileCheckpointStore._recover`（`box_agent/file_checkpoints.py:875`）、`FileCheckpointStore.restore`（`box_agent/file_checkpoints.py:899`） |
| 共享宿主入口与配置门 | `SessionService.checkpoints`（`box_agent/session_control.py:491`）、`SessionService.rewind`（`box_agent/session_control.py:438`） |
| 历史准备、durable提交、live发布 | `prepare_agent_history_revision`（`box_agent/session_history.py:110`）、`commit_history_revision`（`box_agent/session_history.py:138`）、`activate_agent_history_revision`（`box_agent/session_history.py:149`） |
| 激活后的有效用户来源与工具环境 | `AgentSession._restore_user_source_text`（`box_agent/agent_session.py:156`）；从未压缩的有效用户事实重建，保留旧日志正文与原始命令输入，排除runtime、工具、摘要副本及local_reply |
| 已flush恢复事实的严格识别 | `is_code_restore_fact`（`box_agent/session_history.py:55`）；`SessionLog.has_committed_code_restore`（`box_agent/session_log.py:526`） |
| recorder、完成回执与稳定锁键 | `ChangeCheckpointTarget.recorder`（`box_agent/tools/file_change_receipts.py:97`）、`file_change_result`（`box_agent/tools/file_change_receipts.py:449`）、`_destination_lock_keys`（`box_agent/tools/file_change_receipts.py:459`） |
| CLI交互启用与文字入口 | `run_agent`（`box_agent/cli.py:2228`）；`CommandController._session`（`box_agent/cli_commands.py:1107`） |

## 19. 自动资源卸载与后台输出

### 19.1 资源卸载

- 复用已有完整工具输出外置及context_resources资源分类，接入未使用的build_resource_shedding_placeholder；不再建设第二个全文存储器。
- 压力达到现有自动压缩边界后，先对完整read_file且RECONSTRUCTABLE的资源生成有出处的短占位；每个占位沿既有300字符限制。固定system、用户输入、INSTRUCTION_PINNED（含E01全部有效来源）、不可重建正文和工具调用/结果配对必须保留。不能把已经改变的源文件误称为可还原的旧版本。
- 候选变更先持久化SessionLog的非破坏历史surface，再发布live。原始全文仍可从现有日志/外置输出取回；持久失败不先修改live。清理相应资源ledger/epoch，之后合法重读必须返回正文，不能因旧“已读”标记继续只回重复摘要。
- 卸载后满足原请求预算时不调用摘要模型，否则继续原压缩流程；手动/compact保留用户要求摘要的意图。新PreCompact gate应在实际持久卸载之前执行，同一次压缩尝试最多执行一次，阻断不得经卸载/摘要fallback绕过。当前回合可能没有可删的历史前缀但仍有可卸载的完整资源正文；此时实际卸载尝试的候选cutIndex为0（不删前缀），仍先执行PreCompact。随后若继续摘要，复用这一尝试的已执行前置门，不再调用第二次；原摘要保护边界不放宽。只判定但无实际变更不发虚假压缩成功。
- 不改变模型、预算边界、请求头、缓存TTL或身份。报告固定同一估算器的tokens_before/tokens_after/tokens_saved/transformed，不能用不同口径夸大节约。

可观察字段沿原`SummarizationEvent`增可选`resource_shedding`，缺省为空；非空为`{tokens_before,tokens_after,tokens_saved,transformed}`，四项均来自同一固定本地估算/校准口径，saved为before-after，transformed为实际替换数量。仅卸载即满足预算时`mode="resource_shedding"`、`summary_calls=0`，`micro_compacted=transformed`；继续摘要时仍保留本次卸载诊断。`compaction/end`日志保存同一诊断，不能把未持久成功的候选节约当作完成事实。 CLI既有压缩事件显示在resource_shedding模式下说明已卸载正文和0次摘要，不提供不存在的“完整摘要”链接。ACP的既有context_compaction rawOutput仅在resource_shedding非空时追加mode、summary_calls及同一指标对象，无卸载时保持原type/version/status形状；这是事实消费接线，不扩展U/W界面。

内部`CompactionInput`可增`resource_ledger,resource_store,require_summary`，手动摘要传require_summary=true；自动、early、reactive路径为false。该字段区分手动摘要意图与原force重试语义，不新增执行循环或全文存储，原自动压缩关闭和预算上限继续有效。后台空读需要的缺省turn标识仅属于工具运行上下文，不能因此改变provider请求字段、请求头或模型身份。 合法SDK模型对象缺少model/max_output_tokens时，原current_model_tool_context仍可为None；会话/回合归属由同一中立模块内独立的短作用域身份提供，按每次iterator pull/close绑定并在返回、错误及取消时释放，不能依赖模型元信息是否存在。该身份只含session_id/turn_id，显式宿主标识保持，子执行继承，不生成额外provider字段。


D69限定完成统计：继续摘要后仅计算最终发布surface中实际保留的资源占位替换，对同一实际集合使用同一原上下文、工具和校准重算before/after。被摘要cut移除的prefix候选不计为已完成资源卸载；没有实际替换时不写成功卸载诊断。持久日志以plan.rewrites核实，无日志但原文已外置时仍计返回suffix的实际替换，不能因seq为空漏计。候选用于摘要请求的临时优化、一次PreCompact与原摘要保护保持。

### 19.2 BashOutput 空读

- 空读状态按owner/turn/bash_id归属，使用实际输出字节游标与进程状态判断进展；不能把过滤后空文本当无进展。
- 每次先探测真实新输出与状态。第三次无进展返回一次完整使用指引；同状态之后给固定短回执（正文不超过160字符），避免重复长文本；出现输出、完成/失败状态、切换shell/owner或新回合即恢复正常结果。
- 不永久锁住读取、不终止任务、不吞掉最后输出，不声称现有内存monitor会自动向宿主发送完成通知。公开输入仍只有现有bash_id和filter_str，不新增offset/tail参数。过滤表达式变化须保持原消费语义，进展由内部真实游标判断，不能把过滤后空文本当无进展，或误压制用户明确请求的内容。
- 测试固定大文件和20次空轮询：节约必须>0、单占位<=300字符、完整指引最多1次、短回执上界明确、原始输出可取回；新输出/结束/filter变化/内部游标/不同owner/turn与cancel均正确。保留现有BashOutput公开字段，仅增量可选诊断。

### 19.3 X13 取舍与测量

参考固定为 MiniMax Code 提交 `eccd4e06eef3dac11878fecdc33c034ef215b9f3`，以下文件路径相对参考根；只借鉴行为，不复制实现。

| 做法与参考位置 | Box-Agent 现状及本批决定 | 测量与边界 |
| --- | --- | --- |
| 大MCP结果在History前外置：packages/harness/src/agent-host/execution/mcp-tool-result-history-externalizer.ts:39–108 | 复用 `ToolResultStorage`（`box_agent/tool_result_storage.py:270`）、`ToolResultStorage.prepare_delivery`（`box_agent/tool_result_storage.py:327`）、`ToolResultStorage._externalize_raw_output`（`box_agent/tool_result_storage.py:392`）及 `ToolResultStorage.enforce_fresh_budget`（`box_agent/tool_result_storage.py:511`） | 保留原始完整输出可取回；不能把已有外置收益算作本批新增 |
| 自动压缩阈值及输入字节触发：packages/harness/src/compaction/automatic-context-compactor.ts:196–227 | 已有kernel请求预算、压缩与provider约束；保持原阈值，只在真实自动压缩路径前尝试可重建资源卸载 | 同一输入、同一估算器前后比较，预算足够则摘要模型调用为0，不改变provider请求结构 |
| 保护用户闭包：packages/harness/src/compaction/algorithm/history-reduction.ts:208、:284–290 | 复用Box现有工具配对和真实用户回合保护；本批卸载仅完整read_file工具正文，system/user/E01pin不可卸载 | 工具调用与结果仍成对，原始记录不破坏 |
| 后台重复空读：packages/agent-tools/src/desktop/local-task-control.ts:29、:107–147、:204–240 | 按Box实际字节游标与进程状态实现第三次完整提示、后续短回执，每次仍探测真实进展 | 20次轮询中完整提示最多1次，后续正文<=160字符；不照搬参考的自动通知承诺或PTC拒绝能力 |
| 成对估算口径：packages/harness/src/compaction/automatic-context-compactor.ts:401–410 | 保持Box估算器，对卸载前后使用同一口径输出tokens_before/after/saved | 不能将API usage的before与另一套估算的after直接相减；saved必须为正才报告节约 |
| 缓存前缀/请求投影/模型身份 | 按本轮范围不改变headers、cache TTL、身份、provider wire结构；原有机制保持 | 本批收益仅资源正文与无进展提示减少，不宣称命中率或价格收益 |

本批沿固定参考借鉴行为，不复制实现。若实现过程中需要实质移植源码，须先核对该文件许可证，在THIRD_PARTY_NOTICES记录固定SHA/文件及对应完整许可，不把父项目许可推定给所有third_party文件。

### 19.4 实现与消费定位

下列内部压缩 DTO 不作为独立 SDK：`CompactionInput` 的可选 resource_ledger/resource_store/require_summary 传入原压缩入口，`CompactionOutcome.resource_transform/resource_edits` 携带候选变换；提交时重新核对 live 历史。候选与 live 不一致沿用 SessionLogReplayError，日志写入失败沿原异常路径返回，不产生成功节约事件；不增加公共错误码。BashOutput 的公开输入与结果字段不变。

| 行为 | 源码位置 |
| --- | --- |
| 资源候选、短占位与恢复来源 | `resource_shedding_candidates`（`box_agent/context_resources.py:334`）、`build_resource_shedding_placeholder`（`box_agent/context_resources.py:354`） |
| 同口径指标与恢复后的资源失效 | `HistoryTransformResult`（`box_agent/context_resources.py:96`）、`ContextResourceLedger.invalidate_paths`（`box_agent/context_resources.py:196`） |
| 压缩输入、结果与原始正文保存 | `CompactionInput.resource_ledger`（`box_agent/kernel/context_types.py:113`）、`CompactionOutcome.resource_transform`（`box_agent/kernel/context_types.py:158`）；`_resource_shedding_edits`（`box_agent/kernel/context_engine.py:1395`） |
| 一次前置门、卸载与零摘要 | `_maybe_summarize`（`box_agent/kernel/context_engine.py:1466`） |
| 持久化后发布及成功事件 | `_run_agent_loop_impl.commit_compaction`（`box_agent/kernel/loop.py:1411`）；`SummarizationEvent.resource_shedding`（`box_agent/events.py:263`） |
| 手动摘要意图与日志指标 | `_compact_session`（`box_agent/context_control.py:131`） |
| 独立工具回合身份与按次绑定 | `ToolTurnContext`（`box_agent/tools/model_tool_context.py:21`）、`current_tool_turn_context`（`box_agent/tools/model_tool_context.py:45`）、`_ScopedModelToolIterator`（`box_agent/tools/model_tool_context.py:85`）；`run_agent_loop`（`box_agent/runtime.py:31`） |
| 实际字节游标与有界空轮询 | `_BackgroundOutputBuffer.__init__`（`box_agent/tools/bash_tool.py:580`）、`_BackgroundPollState`（`box_agent/tools/bash_tool.py:2433`）、`BashOutputTool._record_poll`（`box_agent/tools/bash_tool.py:2450`）、`BashOutputTool.execute`（`box_agent/tools/bash_tool.py:2512`） |
| CLI 与 ACP 的实际卸载事实 | `CliRenderer.render`（`box_agent/cli_renderer.py:96`）、`TerminalRenderer.render`（`box_agent/cli_renderer.py:1735`）；`BoxACPAgent._run_turn`（`box_agent/acp/__init__.py:6245`） |

固定大文件的本轮实际测量及测试结果记录于 [dev-plan1.md](dev-plan1.md) 的4a验收记录；该数值来自本地估算器，不代表服务商计费。

## 20. 状态行命令

交互终端按用户设置 `statusLine`（[data-model.md](data-model.md) §3.1）运行外部命令。命令经 shell 执行（Windows 上有内置 Git Bash 或 `BOX_AGENT_BUNDLED_BASH` 指定的 Git Bash 时使用它，否则用 PowerShell，与 Bash 工具一致），工作目录为会话工作区，环境变量附加 `COLUMNS`、`LINES`。stdin 为一个 UTF-8 JSON 对象，字段名取 Claude Code 状态行约定的子集：

| 字段 | 内容 |
| --- | --- |
| `session_id`、`cwd`、`version` | 会话 ID、工作区绝对路径、Box-Agent 版本 |
| `model.id`、`model.display_name` | 当前模型 |
| `workspace.current_dir`、`workspace.project_dir`、`workspace.added_dirs` | 工作区、项目根与附加目录 |
| `effort.level` | 当前 effort；模型默认时省略 `effort` |
| `context_window.context_window_size`、`used_percentage`、`remaining_percentage` | 上下文窗口与占比；尚无估算时两个占比为 null |

stdout 按 UTF-8 解码后原样显示。后续只增加字段。

## 21. 浏览器验收与请求前缀

- 在已获准的本地 Chromium 调试连接上，`execute_code` 的预置函数 `box_capture(send, *, detail=False, region=None)` 接收同步的 `send(method, params) -> result`。返回浏览器直接编码的字节，不自行打开连接、写文件或注入图片。由调用方在当前工作目录保存，再按需用 `inspect_images` 查看一次。
- 默认不移动页面、不改变 CSS 视口和设备像素比，全景直接截为 JPEG 75，长边最多 1080 像素，`detail=True` 时最多 1280 像素，不放大。局部 `region=(x, y)` 为相对可见区域的 CSS 起点，按原像素截取 480×360 PNG（`detail=True` 为 640×360）；也可传入 `(x, y, width, height)` 指定 CSS 矩形。局部不超出可见区域，不缩放。不要为对比不同格式而让动画继续播放。
- 托管浏览器 REPL 按后端实际声明的截图格式和质量能力选择参数，不替换用户显式指定的格式，不改变原有坐标与权限通道。
- 纠错记录仍然是请求级、用户角色的参考资料，放在当前真实用户输入之后，不拆开工具调用和结果，不写入历史。每次请求都按当时可用的工具、技能版本、记忆和预算重新筛选，撤销立即生效。图片请求保留已有硬限制和更小的网关预算，不用预警阈值提前淘汰图片。

## 22. 终端自动压缩与已发送前缀

- 终端自动压缩不在已投递的工具结果内部卸载正文。首次提供本文仍使用工具原有的分页、回执和聚合预算；原始输出与有效读取证据可按原权限恢复。自动压缩只有在候选通过完整请求预算与授权投影时才提交历史交接，不在同一步重复发布两个交接；可正常发送的原请求不会因可选的提前压缩失败而被拒绝。当前未投递的有效上传图不因压缩或请求体上限被静默移除，仅当前输入已经无法容纳时直接报错，不另发摘要。手动压缩、显式模型过渡和非终端宿主继续使用各自的既有协议。
- 终端自动摘要默认随当前执行模型，不继承启动恢复或普通切换暂留的旧模型；明确绑定的摘要客户端与尚未提交的模型过渡不受影响。摘要仍按原规则剥离可撤销记忆、技能与临时附件等内容；同模型不保证服务端命中。
- 当前真实用户输入被交接摘要替换时，纠错参考可固定在经主机生成的摘要边界之后。仍按每次请求实时选择，权限与版本变化不延后。重新附带工具说明只省略同一已授权引用、同一调用合同的重复项。
- 本地网页截图搜索可以指向已在本轮直接提供的 `execute_code` 及其 `box_capture`。同一批相邻的两条浏览器搜索短语可分别表明本地页面和截图意图；桌面、活动标签页、外站或限定连接器的查询不合并。已用同步 CDP sender 的调用继续用 `box_capture(session.send)`；若已获准打开本机页面的专用 Chromium WebSocket，则可在 `execute_code` 内直接调用 `box_capture_cdp(connection)`，传入现有的 `websocket-client` 或 `websockets.sync` 连接，而不是 URL。助手不会启动浏览器、枚举标签页或创建连接，不改任意脚本的参数，也不把桌面权限当作网页截图的前置条件。
