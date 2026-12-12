# M1 阶段审查（第一次）

审查基线：`e97e651d`（M1 规格文档提交之前的最后一个提交）。审查范围：`e97e651d..HEAD` 的全部改动（205 个文件，前端 36 个、后端 161 个、文档 8 个）。

分片与审查者：

| 分片 | 范围 | 审查者 |
| --- | --- | --- |
| BE-1 | 权限、安全、命令守卫 | codex gpt-6.1-terra high |
| BE-2 | ACP、会话、内核 | codex gpt-6.1-terra high |
| BE-3 | 工具与工具引擎 | codex gpt-6.1-terra high |
| BE-4 | 测试基础设施与离线评测 | codex gpt-6.1-terra high |
| FE-1 | 输入、斜杠命令、shell 模式 | codebuddy deepseek-v4.1-flash max |
| FE-2 | 渲染、主题、权限对话 | codebuddy deepseek-v4.1-flash max |
| FE-3 | 启动、设置、无头 CLI | codebuddy deepseek-v4.1-flash max |

各分片结论均为“修复后可合并”。以下每条都由审查者给出触发场景；处理状态在“处置”列。

## 必须修复

| 编号 | 位置 | 问题 | 处置 |
| --- | --- | --- | --- |
| BE-1-1 / FE-3-1 | `tools/tool_rules.py`、`tools/engine/execution.py` | Bash 规则只匹配整条命令的开头：`Bash(echo:*)` 的允许规则放行 `echo ok; rm x`，`Bash(rm:*)` 的拒绝规则拦不住 `echo x && rm x` | R1-A 修复：按子命令切分，允许需全部命中，拒绝任一命中 |
| BE-2-1 | `kernel/loop.py` | 动态计划审批分支不检查 `plan_write` 是否可用，`--permission-mode plan --disallowedTools plan_write` 下所有工具被拒 | R1-B 修复 |
| BE-2-2 | `kernel/loop.py` | 计划门禁每批工具只算一次，批内切到 plan 模式后第二个工具仍用旧门禁写工作区 | R1-B 修复：每次调用前读取当前门禁 |
| BE-2-3 | `events.py`、`run_control.py` | 权限事件的 `operation`、`diff` 在 `PermissionBroker` 投影中丢失 | R1-B 修复 |
| BE-3-1 | `tools/file_tools.py` | 开启工作区编辑确认时，`write_file` 在确认前创建父目录并写入 `.part`；拒绝后残留目录与暂存文本，同一回合改内容重写同一路径报 `WRITE_FILE_CHUNK_CONFLICT` | R1-C1 |
| BE-3-2 | `tools/todo_tool.py` | 旧版 GBK 编码的待办文件含中文时读取抛 `ValueError` | R1-C2 |
| BE-3-3 | `tools/mcp_loader.py` | `--mcp-config` 带入的 `runtime_sources` 未保留，重连与重组时以空默认重新解析，连接丢失或指向同名的另一端点 | R1-C2 |
| BE-3-4 | `tools/validate_table_tool.py` | 文件 URI 被 `unquote` 与 `url2pathname` 解码两次 | R1-C2 |
| BE-3-5 | `tools/mcp_loader.py` | 无头非详细模式把全部 stdio MCP 的 stderr 丢弃，失败原因丢失 | R1-C2 |
| BE-4-1 | `tests/conftest.py` | 隔离夹具在收集之后才生效，导入期冻结的路径（如 `jupyter_tool.py` 的沙箱与运行时包目录）仍指向真实用户目录 | R1-D1 |
| FE-1-1 | `cli_input.py` | 长粘贴占位符：从历史取回或草稿交接后提交，模型收到占位符而非全文 | R1-E1b 修复 |
| FE-1-2 | `cli_input.py` | shell 模式与聊天共用历史，↑ 取回聊天消息后回车被当作命令执行 | R1-E1b 修复 |
| FE-1-3 | `cli_input.py` | `.gitignore` 含非法字符类（如 `[z-a]`）时每次输入 `@` 抛异常 | R1-E1b 修复 |
| FE-2-1 | `cli_renderer.py` | 计划批准界面没有计划正文（待批准负载在 `plan_write` 工具结果里，渲染器无对应分支） | R1-G1 修复；R1-G2 同步测试 |
| FE-2-2 | `cli_renderer.py` | diff 解析把以 `--- `、`+++ ` 开头的正文行当作文件头丢弃 | R1-G1 修复 |
| FE-2-3 | `cli_theme.py` | `_stream_isatty` 对 prompt_toolkit 的 `Output` 返回假，`/theme` 之后输入区失去颜色 | R1-G1 修复 |
| FE-3-2 | `cli.py` | `--input-format stream-json` 空输入只输出 init 帧，无错误帧与结果帧，违反 interfaces.md §3 | R1-F |

## 建议修复

| 编号 | 位置 | 问题 | 处置 |
| --- | --- | --- | --- |
| BE-3-6 | `tools/mcp_loader.py` | 托管 HTTP MCP 的 stderr 忽略无头静默 | R1-C2 |
| BE-3-7 | `skills/document-skills/pdf/scripts/*.py` | 两个脚本仍用默认编码打开文件 | R1-C2 |
| BE-3-8 | `tests/test_publish_artifact_tool.py` | 符号链接跳过范围过宽 | R1-D2 |
| BE-4-2 | `tests/test_repl_runtime.py` | 仅 macOS 可行的跳过连带跳过了 Linux | R1-D2 |
| BE-4-3 | `tests/test_input_resources.py`、`tests/test_video_tool.py` | 整条用例因符号链接权限跳过，应只跳过符号链接分支 | R1-D2 |
| BE-4-4 | `tests/test_repl_runtime.py` | 哈希断言把 CRLF 归一为 LF，换行被改的文件也能通过 | 不采纳：清单记录的是 LF 内容的哈希，`autocrlf=true` 的合法检出为 CRLF，按字节比较会在合法检出上失败 |
| BE-2-4 | `tests/test_context_cache_eval.py`、`tests/test_acp_chat_reference_responsiveness.py` | Windows 上整条跳过，只应拆分 POSIX 权限位断言 | R1-D2 |
| FE-1-4 | `cli_input.py`、`cli.py` | Shift+Tab 切换失败时打印 traceback | R1-E1b 修复 |
| FE-1-5 | `terminal_shell.py` | shell 模式未使用会话的 shell 环境（L04） | R1-E2 |
| FE-1-6 | `cli_commands.py` | 运行中输入 `!` 开头的行被当作普通消息排队，L04 的拒绝提示不可达 | R1-E1b 修复 |
| FE-1-7 | `terminal_shell.py` | 被取消的 shell 命令没有写入上下文 | R1-E2 |
| FE-1-8 | `cli_input.py` | 子目录的 `.gitignore` 不参与判定 | R1-E1b 修复 |
| FE-1-9 | `cli_input.py` | `_last_interrupt` 跨运行不重置，新运行 1.5 秒内再按 Ctrl+C 即退出 | R1-E1b 修复 |
| FE-2-4 | `cli_renderer.py`、`cli_theme.py` | 旧渲染路径默认强制着色；`nearest_256` 取值不准；工具结果中的 diff 行不限宽；多列表格超宽 | R1-G1 修复 |
| FE-2-5 | `cli_permissions.py` | 80×24 终端上对话高度不受限，选项落在屏幕外；约 30 列时选项的 `(esc)` 被截断 | R1-G2 |
| FE-2-6 | `cli_permissions.py`、`cli_renderer.py` | 模型生成的命令、路径、diff 中的控制字符与转义序列未清洗 | R1-G2（权限对话）；助手文本的清洗见“未处理” |
| FE-3-3 | `cli.py` | 会话内切换（`SessionSwitch`）会再次重放历史 | R1-F |
| FE-3-4 | `cli.py` | 管道 stdin 按区域编码解码，而 stdout 强制 UTF-8；读取线程在超时后无上限累积；`StringIO` 作 stdin 时 `-p` 抛异常 | R1-F |
| FE-3-5 | `cli.py` | `--fork-session` 在登录与配置校验之前落盘 | R1-F |
| FE-3-6 | `cli.py` | doctor 的 npx 探针超时被报成浏览器不可用 | R1-F |
| FE-3-7 | `docs/interfaces.md` | 无头 UTF-8 约定与 stream-json 输入仅支持文本块未写入文档 | 主会话同步文档 |

## 未处理（记录在 bugs.md 或留待后续）

| 编号 | 问题 | 原因 |
| --- | --- | --- |
| BE-1-2 | `safety.py` 对 `$HOME`、字面绝对路径的可执行文件按宿主系统判断（B19）；PowerShell 回退的覆盖只到审批入口 | 已登记 B19；待后续专项 |
| FE-1-10 | 死代码（`footer()`、`format_task_list`、`_style`、`_has_custom_status`、`todo_panel_lines`） | 不影响行为；随后续重构清理 |
| FE-1-11 | U02 验收提到的 `/adddir` 不存在 | 命令集由 X14 与 L05 统一对齐 |
| FE-1-12 | 恢复的完全权限会话不在 Shift+Tab 循环中 | 与 Claude Code 的行为核对后再定 |
| FE-1-13 | `@` 菜单每次按键同步列目录并 `resolve()` | 性能观察项，暂无实测影响 |
| FE-2-7 | “1. Yes”写入目录级授权，与 ui.md 的语义有歧义 | 需先在 ui.md 明确 |
| FE-2-8 | Markdown 链接渲染多输出一份 `(url)` | 先核对 Claude Code 与 claw-code 的实际渲染 |
| FE-2-9 | 助手文本中的控制字符未清洗 | 与终端渲染的整体策略一并决定 |
| FE-3-8 | stream-json 输入不支持图片块 | 文档改为仅文本块 |
| BE-2-5 | `tool_policy_error` 依赖串行调用顺序，并行调度器下是否安全未验证 | R1-B 实现者与复核都未能验证 |
| BE-4-5 | `test_case_runner.py` 的作业对象测试缺少线程恢复失败与取消的覆盖 | 低风险 |

## 结论

必须修复项全部分派；建议修复项除“未处理”外全部分派。修复完成后集中运行受影响测试与整体取证，再提交推送。
