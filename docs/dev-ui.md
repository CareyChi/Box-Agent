# 界面开发文档

本文件规定终端界面（输入区、联想菜单、选择器、渲染、状态栏）与网页界面（追踪查看器、Skill 自带的网页资源）的任务与实现规则。交互与视觉以 [ui.md](ui.md) 为准，对齐基准为 Claude Code，claw-code 为主要实现参考（ui.md §1）；命令实现与宿主服务见 [dev-core.md](dev-core.md) §3。

任务编号前缀：U 终端界面，W 网页界面，X 调研与对照（X10 起，与 dev-core.md 的 X 共用编号空间）。

## 1. 实现规则

### 1.1 结构

```
box_agent/
├── cli.py                 启动、参数、运行编排（界面部分只做接线）
├── cli_input.py           输入区：prompt_toolkit 会话、按键、补全与联想菜单、历史
├── cli_renderer.py        事件渲染：Markdown 流式、工具调用、权限、计划、状态
├── cli_output.py          无头输出与重定向时的样式剥离
├── cli_permissions.py     终端权限提示
├── cli_commands.py        斜杠命令表与命令实现
└── trace_viewer/          追踪查看器（index.html、app.js、styles.css、server.py）
```

终端新文件以 `cli_` 开头。参考 claw-code 的模块划分时按上表映射到 Python 模块，不新增与之平行的第二套界面。

### 1.2 规则

- 颜色与文字样式只在一处定义：prompt_toolkit 样式（当前在 `cli_input.py` 的 `_style`）与 ANSI 颜色（当前在 `cli_renderer.py` 的颜色类）合并为一个主题定义（U01），组件中不写字面颜色值与转义序列。主题 `auto`、`dark`、`light`、`plain`。
- 颜色、符号与布局的取值以 Claude Code 的实际显示为准，取值来源优先用 claw-code 的对应定义（`reference/claw-code` 中的源码位置写入任务单）；两者不一致时按 Claude Code，不自行设计。
- 终端能力检测：`NO_COLOR` 关闭颜色但保留光标交互；stdout 非 TTY 或 `TERM=dumb` 时不输出转义序列；窄终端按宽度折行，CJK 字符按显示宽度计算（`utils/terminal_utils.py`）。
- 界面代码不做业务判断，不直接读写会话、配置与凭据文件；经终端宿主服务调用，缺接口时报告。
- 同一时刻只有一个组件读取 stdin；菜单、选择器与权限提示的切换不丢失正在编辑的草稿。
- 未实现的功能不显示入口。
- 每个界面任务按 §1.3 的状态清单逐项汇报。

### 1.3 验证

- 状态清单：空闲、输入中（单行、多行、含 CJK）、联想菜单打开、运行中（流式、工具执行、子代理）、等待权限、计划待批准、取消、错误、窄终端（≤ 60 列）、长文本与长工具输出、无颜色、非交互输出。
- 伪终端实测：POSIX 用 PTY 进程测试，Windows 用相同输入逻辑的 pipe-input 测试；模型用回环地址上的模拟 SSE 服务。
- 对照：在 Windows x64 上用同一操作序列运行 Box-Agent 与 claw-code（claw-code 指向回环模拟服务），比较屏幕输出；与 Claude Code 对照时只用与用户账户隔离的独立实例（[decisions.md](decisions.md) D10）。差异逐项列入汇报，属于 ui.md §1 允许的身份差异的注明。
- 相关测试：`tests/test_cli_*.py`、`tests/test_terminal_*.py`。

## 2. 调研与对照（X）

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| X10 | 参考仓库登记 | 把 `CareyChi/claw-code`、`openai/codex`、MiniMax Code 放到 `reference/`（不入库），记录各自提交号与许可证，写入本列；claw-code 在 Windows x64 上构建可运行。已登记：claw-code `45e18d33`（2026-12-08，MIT，`reference/claw-code` 为本机仓库的目录联接）；终端程序为 `rust/crates/rusty-claude-cli`（可执行文件 `claw`），输入区基于 rustyline，样式基于 crossterm，斜杠命令补全为 rustyline 的列表补全而非自动弹出菜单，联想菜单（U02、U03）按 Claude Code 实现；codex `3ce49efb`（2026-12-10，Apache-2.0，Rust 为主）；minimax-code `eccd4e06`（2026-12-10，MIT，TypeScript 为主）；claw-code 已在 Windows x64 构建（产物在 `.local/claw-target/release/claw.exe`，0.1.17），尚未实测进入交互界面 | 三个仓库就位；claw-code 可启动到输入界面 | 进行中 |
| X11 | 界面与交互差距清单 | 逐项对照 Claude Code（实际运行）、claw-code 与当前 Box-Agent：启动画面、输入框、斜杠命令与 `@` 联想菜单、按键、选择器、状态栏、消息与 Markdown 渲染、思考显示、工具调用与结果折叠、diff 显示、权限对话、计划与任务列表、压缩提示、错误、退出。每项给 Claude Code 的实际表现（独立实例录制，辅以官方文档）、claw-code 源码位置、Box-Agent 源码位置与差异描述 | 清单交主会话；主会话据此修订 ui.md 并拆出 U 任务 | 进行中 |
| X12 | 功能差距清单 | 对照 Claude Code、claw-code 与 Codex：上下文压缩与自动压缩、模型切换、effort 切换、MCP、Computer Use、主 Agent 切换与自定义、无头参数、会话恢复与分叉、权限模式。每项给参考实现位置、Box-Agent 现状与差异 | 清单交主会话；主会话据此修订 ui.md、interfaces.md 并在 dev-core.md 拆出任务 | 进行中 |
| X13 | token 效率做法 | 阅读 MiniMax Code，整理其减少 token 的做法（上下文裁剪、工具输出约束、缓存前缀稳定、压缩策略等），对照 Box-Agent 现状给出可移植项及预期收益的测量方法 | 清单附源码位置；主会话定取舍后在 dev-core.md 立任务 | 进行中 |

## 3. 终端界面（U）

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| U01 | 主题定义集中 | 按 §1.2 把 prompt_toolkit 样式与 ANSI 颜色合并为一个主题定义，取值按 Claude Code（来源优先取 claw-code）；各组件改为引用 | 全仓检索界面模块无字面颜色值与转义序列；四种主题与 `NO_COLOR` 下的伪终端截图 | 未开始 |
| U02 | 斜杠命令联想菜单 | [ui.md](ui.md) §3：输入开头键入 `/` 即弹出命令菜单（命令名与说明），随输入筛选；↑/↓ 移动选中项，Tab 补全选中项，Enter 执行选中命令，Esc 关闭；菜单位置、行数、选中样式与 Claude Code 一致 | 伪终端测试：键入 `/`、`/co`、↑/↓、Tab、Enter、Esc 各步的屏幕内容；与 Claude Code 独立实例对照无差异 | 未开始 |
| U03 | `@` 文件联想菜单 | [ui.md](ui.md) §3：键入 `@` 弹出工作区文件菜单，随输入筛选，交互同 U02；含空格的路径补全后加引号 | 伪终端测试；与 Claude Code 独立实例对照 | 未开始 |

X11 完成后的界面任务从 U04 起续编。

## 4. 网页界面（W）

范围：`box_agent/trace_viewer/` 与 Skill 自带的网页资源。追踪查看器只读本机会话追踪，不对外联网。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
