# 技术架构

## 1. 组成

| 组成 | 入口 | 说明 |
| --- | --- | --- |
| 终端 CLI | `box-agent`（`box_agent.cli:main`） | 交互式终端（[ui.md](ui.md)）；`-p`/`--print` 与 `--task` 无头运行；管理子命令 `setup`、`config`、`doctor`、`log`、`goal`、`install-cua`、`init`、`agents`、`settings`、`sessions`、`plugins`、`skills`、`login`、`logout`、`auth`（[ui.md](ui.md) §6） |
| ACP 服务 | `box-agent-acp`（`box_agent.acp.server:main`） | stdio 上的 ACP JSON-RPC，供桌面宿主嵌入（[interfaces.md](interfaces.md) §2） |
| Python SDK | `box_agent` 包：`AgentService`、`RunRequest`、`AgentRunHandle`、`AgentSession` | 程序内调用（[interfaces.md](interfaces.md) §4） |
| 独立运行时 | `scripts/build_runtime.py` 等；运行入口 `box_agent/acp/runtime_entry.py` | PyInstaller 打包的免 Python ACP 运行时 |
| 内置 MCP 服务 | `box-agent-web-extract-mcp`、`box-agent-cua-mcp` | 网页抽取与 Computer Use 驱动。后者和独立 ACP 运行时的 `--cua-mcp` 为兼容入口。 |
| 运行时构建命令 | `box-agent-build-runtime` | 供宿主在安装环境中构建运行时 |
| 追踪查看器 | `box_agent/trace_viewer/` | 本机网页查看会话追踪 |

## 2. 技术栈

| 项 | 选型 |
| --- | --- |
| 语言与版本 | Python 3.10–3.14（`requires-python = ">=3.10,<3.15"`），CI 覆盖 3.10 与 3.12 |
| 包与环境 | uv；依赖锁定在 `uv.lock`；构建后端见 `pyproject.toml` |
| 模型接入 | `anthropic`、`openai`（锁定版本）、`httpx`，自有 `llm/` 封装 |
| 协议 | `agent-client-protocol`（锁定版本）、`mcp`（锁定版本） |
| 沙箱 | `jupyter-client`、`ipykernel`：开发态为独立 venv 子进程内核，打包态为进程内内核 |
| 终端 | `prompt-toolkit` |
| 其他 | `pydantic`、`pyyaml`、`jsonschema`、`tiktoken`、`pillow`、`cryptography`、`websockets` |
| 可选依赖 | `runtime`：沙箱内的数据分析与文档处理包；`dev`：`pytest`、`pytest-asyncio` |
| 测试 | pytest（`asyncio_mode = "auto"`），JS 单测在 `tests/js/` |

依赖版本以 `pyproject.toml` 与 `uv.lock` 为准，本文件不重复版本号。

## 3. 分层与依赖方向

| 层 | 主要代码 | 职责 |
| --- | --- | --- |
| 接入适配层 | `acp/`、`cli*.py` | 协议转换、宿主元数据、终端输入与渲染、命令接线 |
| 终端宿主服务 | `agent_profiles.py`、`cli_settings.py`、`context_control.py`、`session_control.py`、`terminal_auth.py`、`terminal_models.py`、`terminal_mcp.py`、`terminal_extensions.py` | 终端的设置、主 Agent、上下文、会话、登录、模型、MCP 与扩展管理；经共享会话层工作，不另起执行循环 |
| 共享会话层 | `agent_session.py`、`agent_run.py`、`agent_service.py`、`session_context.py`、`session_assembly.py` 等 | 配置驱动的能力准备、提示词组装、运行选项绑定、事件流与资源归属 |
| 能力层 | `tools/`（除 `tools/base.py`）、`skills/`、`llm/` 中的服务商、`memory.py` | 工具、自包含 Skill、服务商、存储与领域校验 |
| 稳定公共 API | `agent.py`、`runtime.py`、`core.py`、`events.py`、`schema/` | 向后兼容的调用方式与事件、类型契约 |
| 外层装配 | `composition.py`、`plugins/` | Descriptor、校验、依赖排序、分 Scope 激活、不可变服务装配与释放 |
| 稳定内核 | `kernel/`、`session_log.py`、`loop_guards.py`、`hooks.py`、`artifacts.py`、`tools/base.py` | 对话不变量、工具调用闭合、持久化、Ports 与安全契约 |

调用路径：ACP / CLI / SDK → `AgentSession` → `Agent.run_events` → `runtime.run_agent_loop` → `core` 兼容门面 → `composition` → `kernel.loop`（唯一 step 循环）。工具经 `ToolEnginePort` 调度，事件以 `AgentEvent` 返回各入口渲染。

依赖规则（由 `tests/test_architecture_boundaries.py` 执行）：

- 只有 `runtime.py` 直接导入 `box_agent.core`；其他模块经 `Agent`、`runtime` 与策略模块调用。
- `core.py` 与中立运行模块（测试中 `NEUTRAL_RUNTIME_MODULES` 所列）不导入 ACP 与 CLI。
- `kernel/` 不导入接入适配层、`core`、`composition` 与 `plugins`；插件依赖 `kernel.ports`，内核只接收已解析的服务，不查询 Registry。
- 内核与通用工具中不出现具体的演示文稿等领域工作流；这类流程归 Skill。

## 4. 运行流程

1. **会话创建**（每个 Session 一次）：入口把 Config、会话选项与宿主绑定交给 `AgentSession.open`；插件运行时激活 Process 与 Session Scope；按配置依次准备模型、记忆、工具、Skill、MCP、提示词与 Hook；Skill 发现在 ACP 中移出启动关键路径，`newSession` 前等待完成。
2. **每次运行**：`run_events` 合并默认值、会话状态与显式覆盖得到运行选项，激活 Run Scope，生成新的不可变 KernelServices。
3. **内核循环**：每步调用模型 → 执行工具（可并行的工具并发）→ 提交工具消息；上下文超出预算时压缩；工具结果超限时转存；取消在步首、流式分块间、流结束后、工具前后检查。
4. **结束**：最终回复不含工具调用即结束本回合；空回复重试、截断续写与能力完成检查为确定性检查。事件写入 Session Log 与追踪，入口渲染输出。
5. **终端切换**：模型、主 Agent、权限、工作区等切换只在回合边界进行；取消须先完成，再替换运行中的会话。

## 5. 代码布局

```
box_agent/
├── cli.py, cli_*.py            终端入口、输入、命令、输出与渲染
├── terminal_*.py               终端的登录、模型、MCP、扩展管理
├── agent_profiles.py           主 Agent 定义、继承与生效选择
├── context_control.py          上下文用量与压缩策略
├── session_control.py          会话列表、恢复、分叉、回退、导出与归属
├── acp/                        ACP 服务（__init__.py 为主体，server.py 为入口）
├── agent*.py, session_*.py     共享会话层
├── runtime.py, core.py         运行桥与兼容门面
├── composition.py, plugins/    外层装配与插件运行时
├── kernel/                     循环、上下文、压缩、工具引擎端口、流控
├── llm/                        服务商客户端、能力目录、用量计量
├── tools/                      内置工具、沙箱、安全层、工具引擎
├── mcp_servers/, mcp_runtime.py
├── skills/                     内置 Skill 与 _manifest.json
├── memory*.py, desktop_memory/ 记忆
├── config/                     配置样例与提示词模板
├── trace_viewer/               追踪查看器
└── _vendor/                    随包分发的第三方代码
scripts/                        运行时打包、Skill 清单与同步
tests/                          单元、集成、进程级与 JS 测试；fixtures/session_prompts/ 为提示词快照
test_workspace/acp_eval/        ACP 离线评测
general_review/ci/              CI 门禁脚本
```

新增模块放在所属层；终端相关新文件以 `cli_` 或 `terminal_` 开头。不新增顶层包。

## 6. 数据目录

用户数据目录为 `BOX_AGENT_HOME`（必须是绝对路径的专用目录），未设置时为 `~/.box-agent/`。目录结构、文件格式与兼容规则见 [data-model.md](data-model.md)。开发态配置的查找顺序见 [data-model.md](data-model.md) §2。

## 7. 安全模型

- **工作区范围**：文件工具默认限制在会话工作区内；越界访问经权限协商（CLI 终端提示，ACP 反向请求 `session/request_permission`），授权按回合或会话范围记录。
- **危险命令**：需要确认；无头模式直接拒绝。
- **文件备份**：修改文件前备份到数据目录的 `trash/`。
- **权限模式**：终端的 `default`、`plan`、`full`；`full` 只能来自用户的显式选择或用户级默认，仓库内配置不能提升权限（[ui.md](ui.md) §5）。
- **沙箱**：Python 代码在 Jupyter 内核中执行；运行时安装包受允许列表约束。
- **ACP 输出隔离**：ACP 模式把 `sys.stdout` 指向 stderr，只在建立 stdio 传输时使用真实 stdout；stdin 读取使用 `acp/stdio_compat.py` 的大缓冲读取器。
- **凭据**：见 [data-model.md](data-model.md) §6。

## 8. 支持平台

- 仅支持 Windows 和 Linux。功能实现同时考虑两种系统的路径、换行、编码、进程与信号、终端能力。
- 实机验证只在 Windows x64 上进行。CI 在 Windows 和 Ubuntu 上分别运行终端及平台专项测试，通用测试在 Ubuntu 上运行（[dev-core.md](dev-core.md) §10.2）。
- 独立运行时按平台分别构建：Windows 使用 `scripts/build_win_runtime.py`，Linux 使用 `scripts/build_linux_runtime_docker.sh`，公共逻辑在 `scripts/build_runtime.py`。
- 系统依赖不自动安装：ripgrep（代码搜索工具，宿主可用 `BOX_AGENT_RG` 指定）、LibreOffice（文档重算）、Node.js（部分 MCP 与 Skill）、ffmpeg（视频读取）。缺失时相关能力不可用并给出原错误。
