# Box-Agent

通用 AI Agent 运行时：多服务商模型接入、工具调用、Jupyter 沙箱代码执行、子代理并行、MCP、Skill、记忆与上下文压缩。终端使用体验以 Claude Code 为对齐目标。

## 入口

| 入口 | 说明 |
| --- | --- |
| `box-agent` | 交互式终端；`-p` 无头运行，支持 `text`、`json`、`stream-json` 输出 |
| `box-agent-acp` | stdio 上的 ACP 服务，供桌面宿主嵌入 |
| Python SDK | `AgentService`、`RunRequest`、`AgentSession` 等 |

## 安装与运行

需要 Python 3.10–3.14 与 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync --extra dev --frozen
uv run box-agent
```

本机已登录 Office 小浣熊时直接使用其登录信息；也可用 `box-agent setup` 配置 Anthropic 或 OpenAI 兼容服务。常用命令：

```bash
box-agent login             # 绑定本机 Office 登录
box-agent doctor            # 检查环境与连接
box-agent -p "说明这个仓库的结构"
box-agent --agent codex -p "修复失败的测试" --output-format json
```

交互中键入 `/` 查看斜杠命令。

## 文档

| 文档 | 内容 |
| --- | --- |
| [architecture.md](docs/architecture.md) | 技术架构 |
| [data-model.md](docs/data-model.md) | 数据目录、配置与持久化 |
| [interfaces.md](docs/interfaces.md) | ACP、无头输出、SDK 与扩展包契约 |
| [ui.md](docs/ui.md) | 终端交互 |
| [dev-core.md](docs/dev-core.md)、[dev-ui.md](docs/dev-ui.md) | 开发规则与任务 |

## 来源与许可

本仓库源自 [Raccoon-Office/Box-Agent](https://github.com/Raccoon-Office/Box-Agent)，按 MIT 许可证独立开发，见 [LICENSE](LICENSE)。内置 Skill 的第三方声明见 `box_agent/skills/THIRD_PARTY_NOTICES.md`。
