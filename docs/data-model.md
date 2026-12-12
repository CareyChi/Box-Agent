# 数据与持久化

本文件规定用户目录、配置文件、会话与记忆的存放位置与兼容规则。路径解析以 `box_agent/user_paths.py` 为准，下文以 `<home>` 表示数据目录。

## 1. 数据目录

- `<home>` 为环境变量 `BOX_AGENT_HOME`，未设置时为 `~/.box-agent/`。`BOX_AGENT_HOME` 须为绝对路径的专用目录，不能是系统根或用户主目录的上级。
- 设置了 `BOX_AGENT_HOME` 时，状态路径必须位于其内（`state_path` 拒绝越界）；凭据输入路径例外，见 §6。
- 测试与联调写入时把 `BOX_AGENT_HOME` 指向临时目录，不写用户真实目录。

| 路径 | 内容 |
| --- | --- |
| `config/config.yaml` | 模型服务与运行配置（样例 `box_agent/config/config-example.yaml`） |
| `config/terminal-config.yaml` | 终端专用配置；`<home>` 就是 Office 的 Agent 目录时，终端写这里而不改写 Office 的 `config.yaml` |
| `config/mcp.json` | 用户级 MCP 服务配置（样例 `mcp-example.json`） |
| `config/auth.json`、`config/terminal-auth.json` | 登录凭据；共享 Office 登录时终端只写自己的绑定（§6） |
| `config/model-profiles.json`、`config/terminal-model-profiles.json` | 模型档案；终端导入的档案单独存放 |
| `config/cli-settings.json` | 终端用户级设置 |
| `config/terminal-extensions.json` | 终端安装的插件包登记 |
| `config/workspaces.json`、`config/obsidian.json` | 工作区登记、Obsidian 集成配置 |
| `config/*.md` | 用户覆盖的提示词模板（§2） |
| `sessions/` | 会话（§4）；`sessions/.trash/` 为回收的会话 |
| `recovered-sessions/`、`history-import-jobs/` | 恢复出的会话、历史导入任务 |
| `log/box-agent.log`、`log/sessions/` | 程序日志、会话日志 |
| `memory/` | 记忆（§5） |
| `skills/` | 用户级 Skill；`plugins/skills/`、`connectors/skills/` 为插件与连接器带来的 Skill |
| `plugins/terminal-packages/` | 终端安装的插件包 |
| `skill-tools/`、`runtimes/node/` | Skill 依赖的工具与运行时 |
| `browsers/` | Playwright 浏览器缓存（`PLAYWRIGHT_BROWSERS_PATH` 可覆盖） |
| `workspace/` | 未指定工作区时的默认工作区 |
| `trash/` | 文件修改前的备份 |

项目级数据在工作区的 `.box-agent/` 下：`settings.json`（项目设置）、`agents/`（项目主 Agent 定义）、`skills/`（项目 Skill）。

## 2. 配置查找

- 设置了 `BOX_AGENT_HOME`：只查 `<home>/config/`；只有三份内置提示词模板（`system_prompt.md`、`analysis_prompt.md`、`code_prompt.md`）可回落到包内资源，配置、凭据与 MCP 不回落。终端入口在 `<home>/config/` 下缺少 `config.yaml` 时从样例生成到该目录（样例中的 `memory_dir` 不设值，解析到 `<home>/memory`）；直接调用 `Config.load()` 的入口缺少 `config.yaml` 时报错。
- 未设置：依次查当前目录的 `box_agent/config/`（开发态）、`~/.box-agent/config/`、包内资源；都没有 `config.yaml` 时从样例生成。
- 终端的配置优先级：显式 `--config` → 同目录的 `terminal-config.yaml` → 上述查找。
- 终端设置的优先级：本次调用的显式参数 → 恢复的会话选择 → 项目设置 → 用户设置 → 内置默认值。主 Agent 的默认值只作为缺省，不覆盖显式选择。
- 用户覆盖的提示词模板与包内模板的占位符不一致时仍然使用，并在 stderr 与 `doctor` 中报告一次。

## 3. 配置键

- 配置模型定义在 `box_agent/config.py`（Pydantic），样例在 `box_agent/config/config-example.yaml`。新增、改名或删除配置键按 AGENTS.md「契约变更同步」处理，并同步样例文件。
- 读取未知键不报错；已有用户配置中的键不得因升级而失效。
- 模型服务字段 `provider` 取 `anthropic` 或 `openai`，决定使用的客户端；`api_base` 原样使用，不自动补路径。

## 4. 会话

- 会话存放在 `sessions/<会话 ID 的 SHA-256>/session.jsonl`：首行为 `type: "session"` 的头记录，其后为按顺序追加的事件。Session Log（`box_agent/session_log.py`）是会话持久状态的唯一来源；终端的会话元数据随它保存，不另建消息数据库。
- 同一会话同一时刻只有一个写入者；关闭或交接时先停止写入者再释放归属。
- 回收、恢复、永久清理、分叉、非破坏回退与导出由 `session_control.py` 实现（[ui.md](ui.md) §5.4）。回退不删除已写入的事件。
- 上下文压缩先把工具结果的编辑写入 Session Log，再更新内存中的历史；被裁掉的用户原文归档保留，用户显式引用的资源在压缩后仍可取回。
- 超限的工具结果转存在会话目录，消息中保留引用。

## 5. 记忆

- 记忆目录 `memory/`：`MEMORY.md` 为核心记忆（自动注入），`memory_summary.md` 为用于决定是否检索的摘要，`v2/experiences/` 为按主题分片、按需检索的内容。
- 记忆的提取、维护（衰减、归档、去重）与提升流程由 `memory.py`、`memory_maintainer.py` 实现；格式细节待整理（[dev-core.md](dev-core.md) X02）。
- 测试不读写用户真实记忆目录。

## 6. 凭据

- 凭据文件只存放令牌、刷新令牌与身份字段；内容不得出现在日志、追踪、错误信息、状态回执与命令输出中，状态只报告是否存在、过期时间与能否刷新。
- 默认登录使用本机 Office 的登录文件：Windows 为 `%USERPROFILE%\.office-raccoon\agent\config\auth.json`，其他平台为主目录下的对应路径。终端直接引用该文件，不复制令牌、不要求 API 密钥。
- 刷新沿用原生的刷新请求与原子写入。退出共享的 Office 登录只解除终端绑定、写入终端自己的空绑定，保留 Office 的登录文件；显式导入（`login --office-auth`）把支持的字段复制到终端自己的凭据文件，不改动来源。
- 凭据输入路径在认证边界解析：显式指定的外部凭据文件在 `BOX_AGENT_HOME` 之外也可读取与刷新；其他状态路径仍受 §1 约束。
- 终端导入的模型档案把内嵌的 API 密钥替换为托管占位符，只绑定凭据文件路径，不复制其他服务商的凭据。

## 7. 兼容与迁移

- 新代码必须能读取旧版本写下的配置、会话与记忆文件；格式变更采用增量字段，读取时忽略未知字段。
- 需要改写旧格式时在首次写入时就地升级（如记忆文件的旧行格式），不做批量迁移，不提供降级。
- 格式变更按 AGENTS.md「契约变更同步」处理，并补充读取旧格式的测试。
