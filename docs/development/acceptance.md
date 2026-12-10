# 开发完成验收记录

日期：2026-12-10。本文记录首次正式审查之前的开发验收，不代替后续审查报告。

## 验收对象

| 对象 | 固定值 |
| --- | --- |
| 原版基线 | `da029d484c86eb83d5af1f55f372170c4fb7df1c` |
| 完整开发源码提交 | `0b63e2de7315b3d8af2ce13f9db768ff3a204ca0` |
| 完整源码 tree | `9d38b3a5edb7efa9d506180e95fac8388f0a5817` |
| 产品目录 `box_agent` tree | `15d30670d32ae75008eb4182b9ba84f21ea526ad` |
| 保留的原版包版本 | `1.0.7` |
| 完整测试及安装环境 | Linux、Python 3.12.16、锁定依赖 |
| 最低版本兼容环境 | Python 3.10、锁定开发依赖 |

接受本文的文档提交不改变上述产品目录。通过 GitHub Git-data API 发布时，远端提交与本地开发历史的提交 SHA 可以不同；发布步骤必须逐个核对 blob SHA，并确认完整 tree 与本地提交完全相同。

## 验证结果

| 检查 | 结果 | 说明 |
| --- | --- | --- |
| 原版完整测试 | 15,653 passed / 460 skipped / 27 failed | 原版基线，490.68 秒 |
| 开发完成后的完整测试 | 15,814 passed / 460 skipped / 27 failed | 450.98 秒，失败 ID 与原版集合完全相同 |
| Python 3.10 聚焦兼容测试 | 873 passed | 108.61 秒 |
| Python 3.10 包编译 | 通过 | `python -m compileall -q box_agent` |
| 独立离线 ACP harness | 243 passed | 12.83 秒 |
| 独立 wheel/sdist 构建 | 通过 | 从固定 Git archive 构建 |
| 全新非 editable 安装及依赖检查 | 通过 | 78 个包兼容 |
| 仓库外真实进程探针 | 6 项通过 | 导入、帮助、Agent、设置、会话、HTTP/SSE |

27 项完整测试失败的名称及原始原因见 [baseline-validation.md](baseline-validation.md)。本环境对 Jupyter 子进程的网络接口查询，以及演示文稿工作进程的部分系统操作返回 `Operation not permitted`。没有修改这些原生实现或跳过断言来制造全绿结果。新增 CI 在正常 GitHub runner 上执行原生完整测试及 ACP harness。

前一开发快照曾出现 3 项可选 compaction port 合约失败，以及 6 项演示文稿 stderr/JSON 解析失败。前 3 项已通过开发阶段的合约修正和回归验证；后 6 项在针对性运行和最终独立完整运行中均未复现。最终运行增加了只在 JSON 解码异常时记录输入尾部的 scratch pytest 诊断插件，没有修改产品和测试判断。

### 完整测试命令

在安装全部锁定 extras 的 Python 3.12 环境运行：

```bash
PYTHONPATH=. python -m pytest tests/ -q --tb=short \
  -n auto --maxprocesses=4 --dist=loadfile --durations=15 \
  --deselect tests/test_mcp.py::test_connection_timeout_on_unreachable_server
```

原版与开发版采用同一条测试命令；该不可达服务器用例的排除属于两次运行共同的网络环境条件。最终运行另通过 `-p box_acceptance_diagnostics` 加载上述独立诊断插件。

### 最低 Python 版本命令

```bash
PYTHONPATH=. python -m pytest -q --tb=short \
  tests/test_cli*.py tests/test_terminal_*.py tests/test_agent_profiles_cli.py \
  tests/test_context_control.py tests/test_session_control.py \
  tests/test_runtime_integration.py tests/test_auth*.py \
  tests/test_reasoning_effort.py tests/test_model_profiles.py \
  tests/test_session_log.py tests/test_agent_session.py \
  tests/test_agent_run_options.py tests/test_kernel_compatibility.py \
  tests/test_user_paths.py tests/test_system_prompt_contract.py \
  tests/test_stable_request_prefix.py
```

### ACP 命令

```bash
PYTHONPATH=.:test_workspace/acp_eval/src python -m pytest \
  test_workspace/acp_eval/tests -q --tb=short \
  -n auto --maxprocesses=2 --dist=load
```

## 可观察行为

- 原生固定 system/analysis/code prompt、`session_prompts.py`、`client_info.py` 五个文件与基线逐字节相同；原有五个 entrypoint 名称和映射保持不变。鉴权及模型兼容测试另检查原生 provider 请求结构和请求头。
- 全新终端默认 `hybrid`，包含 `original`、`clawcode`、`codex`、`hybrid`；自定义 Agent、保存默认值、无头指定、会话快照恢复均有直接测试。
- 默认从本机 Office 的 `auth.json` 共享现有登录，默认 endpoint 为 `https://xiaohuanxiong.com/api/web/llm/v2`、provider 为 `openai`；既有明确的其他 provider 配置仍生效。测试使用临时目录和合成凭据，没有读取真实用户令牌。
- 模型和 effort 切换使用真实目录能力及原生字段；managed-session 测试确认切换、自动/手动压缩、关闭恢复后，历史和工具调用配对保持有效。
- 七个真实 POSIX PTY 场景覆盖：输入队列和 Esc、权限选择与草稿保留、工作区切换后恢复、PR 草稿、issue 草稿、插件安装启停卸载、项目 Skill 安装使用卸载和恢复。
- 独立子进程验证 JSON/NDJSON、原生错误后的退出状态、计划批准后恢复，以及无凭据的本地命令。插件诊断 stdout 被隔离到 stderr。
- MCP 使用真实 stdio fixture 完成配置、连接、工具调用、重连和删除；computer-use 验证原生驱动及就绪合约。会话删除回收、恢复和永久清理使用实际 SessionLog 与资源目录。

上述功能的命令与明确范围见 [CLI_GUIDE.md](../CLI_GUIDE.md)、[feature-parity.md](feature-parity.md)、[runtime.md](runtime.md)、[compatibility.md](compatibility.md) 和 [extensions.md](extensions.md)。

## 构建与安装产物

构建不使用 editable 工作树：先导出冻结提交的 Git archive，再构建两个归档，并把 wheel 安装到全新虚拟环境。

| 产物 | 字节数 | SHA-256 | 归档成员 |
| --- | ---: | --- | ---: |
| `box_agent-1.0.7-py3-none-any.whl` | 125,138,504 | `2fcd1c57dae96dc2da934f86d6c90a382f1caa8f32b30367ba7456dbc0bfc67f` | 1,348 |
| `box_agent-1.0.7.tar.gz` | 126,288,432 | `b977f1b63220b8fd81ce0a7ed1f17fcded48bad8f5cdf1585756a2b30bdb3b55` | 2,163 |

两个归档的全部 1,009 个原生 Skill 文件、11 个新增 Python 模块逐字节匹配冻结源码；安装后的新增模块也匹配。归档中没有虚拟环境、Git 目录、Python 缓存或 `.pyc`。

六项安装探针均从仓库外空工作区启动，清除 `PYTHONPATH`；隔离导入确认使用新环境的 `site-packages`。命令包括 `--help`、`agents list`、`settings show`、无凭据的 `sessions list`，以及真实 localhost HTTP/SSE 的 `-p` JSON 请求。

HTTP 探针使用原生显式配置的 private-hosted 路由和合成鉴权，由 `BOX_AGENT_LOCAL_GATEWAY_ORIGIN` 指向本地服务器。验证路径 `/api/web/llm/v2/chat/completions`，字段 `max_tokens`、`messages`、`model`、`stream`、`stream_options`、`tools`，以及原生 `x-client-name: raccoon`、Bearer、组织、platform、session 和 turn header。返回 JSON 为 `completed`、`exit_code: 0`，stdout 无 ANSI 字节。

## 实际达到的验证边界

已达到：冻结源码、源码测试、wheel/sdist 构建、全新环境安装、仓库外导入、新启动 CLI 的真实 HTTP/SSE 与 POSIX PTY 验证。

尚未通过本地验收证明：真实 Office 账号刷新及付费模型请求、Windows/macOS 原生终端、实体桌面 computer-use、已安装 Office 宿主重启、原生可执行运行时打包。Windows/macOS 测试由新增 CI 执行；其他实际设备和账号边界保留在交付说明中，不把 fixture 或源码测试称为真实账号/实体桌面验证。
