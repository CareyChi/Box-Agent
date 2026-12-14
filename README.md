# Box-Agent

通用 AI Agent 运行时：多服务商模型接入、工具调用、Jupyter 沙箱代码执行、子代理并行、MCP、Skill、记忆与上下文压缩。终端使用体验以 Claude Code 为对齐目标。

## 入口

| 入口 | 说明 |
| --- | --- |
| `box-agent` | 交互式终端；`-p` 无头运行，支持 `text`、`json`、`stream-json` 输出 |
| `box-agent-acp` | stdio 上的 ACP 服务，供桌面宿主嵌入 |
| Python SDK | `AgentService`、`RunRequest` 等 |

## 安装与运行

支持 Windows 和 Linux。需要 [uv](https://docs.astral.sh/uv/) 与本机已安装的 Python 3.10–3.14。以下命令可在 Windows 的 PowerShell 或 Linux 的 Bash 中运行。

安装（已安装时执行同一命令即升级到 `main` 最新提交）：

```bash
uv tool install "git+https://github.com/CareyChi/Box-Agent.git" --force --refresh --with "pydantic==2.12.3" --no-managed-python --no-python-downloads
```

`--with "pydantic==2.12.3"` 与 `uv.lock` 锁定的版本一致；`--no-managed-python --no-python-downloads` 使用本机 Python，不下载 uv 托管的解释器。安装指定提交或分支时在地址后加 `@<提交或分支>`。

卸载：

```bash
uv tool uninstall box-agent
```

卸载不删除用户目录 `~/.box-agent/`（Windows 为 `%USERPROFILE%\.box-agent`）中的配置、会话与记忆，需要时手动删除；Office 小浣熊的登录文件不受影响。

从源码运行（开发）：

```bash
uv sync --extra dev --frozen
uv run box-agent
```

本机已登录 Office 小浣熊时直接使用其登录信息；也可用 `box-agent setup` 配置 Anthropic 或 OpenAI 兼容服务。常用命令：

```bash
box-agent login             # 绑定本机 Office 登录
box-agent logout            # 解除绑定，不改动 Office 的登录
box-agent doctor            # 检查环境与连接
box-agent -p "说明这个仓库的结构"
box-agent --agent codex -p "修复失败的测试" --output-format json
```

交互中键入 `/` 查看斜杠命令，输入框为空时按 `?` 查看按键。常用操作：

| 操作 | 作用 |
| --- | --- |
| Shift+Tab | 切换权限模式 |
| `@路径`、`!命令` | 引用文件、直接运行 shell 命令 |
| Ctrl+O | 查看完整记录，支持搜索与按提示跳转 |
| Ctrl+B | 把运行中的前台命令转到后台，`/tasks` 查看 |
| Esc Esc | 清空输入；输入为空时打开回退菜单（恢复代码与对话，或压缩部分对话） |
| `/tui default`、`/tui fullscreen` | 在经典渲染与全屏渲染之间切换，默认全屏 |
| `/model`、`/context`、`/compact`、`/resume` | 切换模型、查看与压缩上下文、恢复会话 |
| `/permissions`、`/mcp`、`/agents`、`/hooks`、`/memory` | 管理面板 |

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
