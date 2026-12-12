# 对外契约

本文件列出对外契约。契约只做向后兼容的增量变更；移除字段或改变语义须先改本文件并经用户确认。变更按 AGENTS.md「契约变更同步」处理。字段级目录尚未整理的部分以现行代码与测试为准，整理任务见 [dev-core.md](dev-core.md) X01。

## 1. 原生身份

- 包名 `box-agent`，版本取自 `pyproject.toml`。
- 托管网关请求携带原生客户端标识（`x-client-name: raccoon`）与会话关联头；认证沿用托管网关的登录与刷新流程（[data-model.md](data-model.md) §6）。
- 三份内置提示词模板（`box_agent/config/system_prompt.md`、`analysis_prompt.md`、`code_prompt.md`）与固定的会话能力提示是请求内容的一部分，改动须由任务单写明，并重新生成提示词快照（`tests/fixtures/session_prompts/`）。
- 终端的主 Agent（`original`、`clawcode`、`codex`、`hybrid`）只调整交互与工具偏好，不改变上述身份，不在请求中冒充其他产品。

## 2. ACP 服务

- 传输：stdio 上的 JSON-RPC（`agent-client-protocol`）。stdout 只输出协议帧；诊断、日志与第三方输出走 stderr。stdin 单帧上限 32 MiB（`acp/stdio_compat.py`）。
- 标准方法：`initialize`、`session/new`、`session/load`、`session/resume`、`session/prompt`、`session/cancel`；工具权限经反向请求 `session/request_permission`。
- 扩展方法（`ext_method`）在线上以 `_` 前缀调用（如 `_inject`），下表列去掉前缀后的名称：

| 方法 | 用途 |
| --- | --- |
| `session/ping` | 会话存活检查 |
| `session/retry_cleanup` | 重试前清理 |
| `request_wrap_up` | 请求当前运行收尾 |
| `inject`、`cancel_inject` | 向运行中的会话注入输入、撤回注入 |
| `cancel_session_replay` | 取消会话回放 |
| `history/import`、`history/import_cancel` | 导入外部历史、取消导入 |
| `history/revise` | 修订历史 |
| `list_skills` | 列出可用 Skill |
| `goal` | 目标管理 |
| `memory_proposal_list`、`memory_proposal_apply` | 记忆提案列出与应用 |
| `llm/prompt` | 直接的模型调用 |
| `mcp/credential/set`、`mcp/credential/clear` | MCP 凭据设置与清除 |
| `mcp/apps/*` | MCP 应用相关请求 |

- 反向扩展请求：`session/memory_proposal`（记忆提升提案交宿主决定，宿主不支持时按全部跳过处理）。
- `session/new` 的 `_meta` 已确认的字段：`session_mode`（`data_analysis`、`code_agent`；省略为通用模式，工作区登记为代码任务时默认 `code_agent`）、`deep_think`（布尔，深度思考开关）。
- 宿主经请求的 `_meta` 传入宿主信息与运行选项；Agent 经 `session/update` 推送消息分块、工具调用与状态，工具结果的结构化内容放在 `rawOutput`。字段目录待整理（X01），整理前以 `box_agent/acp/` 与 `tests/test_acp*.py` 为准。
- 离线评测在 `test_workspace/acp_eval/`。

## 3. 无头输出

- 触发：`box-agent -p TEXT`、`-p`（从 stdin 读取）或 `--task TEXT`。
- stdin 处理：stdin 非终端时，管道内容在前、TEXT 在后，以空行连接。给出 TEXT 时，3 秒内 stdin 没有任何数据则忽略 stdin 继续运行，收到数据后读到 EOF；省略 TEXT 时读到 EOF 为止。stdin 一律按 UTF-8 严格解码，无法解码时输出错误并以退出码 1 结束；累计超过 16 MiB 同样报错退出。
- 无头参数：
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

## 4. Python SDK

- 公开类型：`AgentService`、`RunRequest`、`AgentRunHandle`、`EventEnvelope`、`RunResult`、`AgentSession`、`AgentEvent` 及 `box_agent/__init__.py` 导出的其他名称。
- 公开名称的签名与字段只做增量变更；内部模块（`kernel/`、`composition.py`、`plugins/` 的实现部分）不属于 SDK 契约。

## 5. Skill 包

- 一个 Skill 是一个目录，含 `SKILL.md`（YAML 前言给出名称与描述）及其引用的脚本与资源。
- 内置 Skill 在 `box_agent/skills/`，由 `_manifest.json` 登记，清单由 `scripts/generate_skills_manifest.py` 生成。第三方来源的 Skill 在 `THIRD_PARTY_NOTICES.md` 中声明。
- 用户级 Skill 在 `<home>/skills/`，项目级在工作区 `.box-agent/skills/`；终端的安装、启停与卸载见 [ui.md](ui.md) §6。

## 6. 插件包

- 原生插件运行时：`PluginDescriptor` 声明 ID、版本、能力端口、依赖、Scope（Process、Session、Run）与工厂；`PluginHost` 校验、排序、激活并在生命周期结束时调用 `disposer`。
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

- 用户级配置 `<home>/config/mcp.json`，格式见 `box_agent/config/mcp-example.json`；项目级与插件带来的配置按来源合并，终端的 `/mcp` 管理只写用户级文件（[ui.md](ui.md) §6）。
- MCP 凭据经 ACP 的 `mcp/credential/*` 或终端命令设置，不写入日志与输出。
- 工具加载分首次即时加载与按需延迟加载；切换主 Agent 时按其工具限制重新计算可用 MCP 工具。
