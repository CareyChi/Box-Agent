# 界面开发文档

本文件规定终端界面（输入区、联想菜单、选择器、渲染、状态栏）与网页界面（追踪查看器、Skill 自带的网页资源）的任务与实现规则。交互与视觉以 [ui.md](ui.md) 为准，对齐基准为 Claude Code（ui.md §1）；命令实现与宿主服务见 [dev-core.md](dev-core.md) §3。

任务编号前缀：U 终端界面，W 网页界面，X 调研与对照（X10 起，与 dev-core.md 的 X 共用编号空间）。

## 1. 实现规则

### 1.1 结构

```
box_agent/
├── cli.py                 启动、参数、运行编排（界面部分只做接线）
├── cli_input.py           输入区：prompt_toolkit 会话、按键、补全与联想菜单、历史
├── cli_renderer.py        事件渲染：Markdown 流式、工具调用、权限、计划、状态
├── cli_theme.py           主题令牌：prompt_toolkit 样式与 ANSI 序列（U01）
├── cli_output.py          无头输出与重定向时的样式剥离
├── cli_permissions.py     终端权限提示
├── cli_commands.py        斜杠命令表与命令实现
└── trace_viewer/          追踪查看器（index.html、app.js、styles.css、server.py）
```

终端新文件以 `cli_` 开头。不新增与上表平行的第二套界面。

### 1.2 规则

- 颜色与文字样式只在 `box_agent/cli_theme.py` 定义（U01）：按 [ui.md](ui.md) §4.1 的令牌生成 prompt_toolkit 样式与 ANSI 序列，组件只引用令牌，不写字面颜色值与转义序列。
- 符号、文案、颜色与布局以 [ui.md](ui.md) §3、§4 为准，不自行设计；ui.md 未写明的细节先报告，由主会话补进 ui.md。
- 终端能力检测：`NO_COLOR` 关闭颜色但保留光标交互；stdout 非 TTY 或 `TERM=dumb` 时不输出转义序列；窄终端按宽度折行，CJK 字符按显示宽度计算（`utils/terminal_utils.py`）。
- 界面代码不做业务判断，不直接读写会话、配置与凭据文件；经终端宿主服务调用，缺接口时报告。
- 同一时刻只有一个组件读取 stdin；菜单、选择器与权限提示的切换不丢失正在编辑的草稿。
- 未实现的功能不显示入口。
- 每个界面任务按 §1.3 的状态清单逐项汇报。

### 1.3 验证

- 状态清单：空闲、输入中（单行、多行、含 CJK）、联想菜单打开、运行中（流式、工具执行、子代理）、等待权限、计划待批准、取消、错误、窄终端（≤ 60 列）、长文本与长工具输出、无颜色、非交互输出。
- 伪终端实测：POSIX 用 PTY 进程测试，Windows 用相同输入逻辑的 pipe-input 测试；模型用回环地址上的模拟 SSE 服务。
- 对照：实测屏幕逐项与 [ui.md](ui.md) §3、§4 的规定比对，差异列入汇报。子代理与测试不启动 Claude Code（[decisions.md](decisions.md) D10）；与 Claude Code 的最终对照由用户在本机进行。
- 相关测试：`tests/test_cli_*.py`、`tests/test_terminal_*.py`。

## 2. 调研与对照（X）

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| X10 | 参考仓库登记 | 把 `openai/codex`、MiniMax Code 放到 `reference/`（不入库），记录各自提交号与许可证，写入本列。已登记：codex `3ce49efb`（2026-12-10，Apache-2.0，Rust 为主）；minimax-code `eccd4e06`（2026-12-10，MIT，TypeScript 为主） | 两个仓库就位 | ✔ 完成 |
| X11 | 界面与交互差距清单 | 逐项对照 Claude Code（实际运行）、claw-code 与当前 Box-Agent：启动画面、输入框、斜杠命令与 `@` 联想菜单、按键、选择器、状态栏、消息与 Markdown 渲染、思考显示、工具调用与结果折叠、diff 显示、权限对话、计划与任务列表、压缩提示、错误、退出。每项给 Claude Code 的表现（官方文档）、claw-code 源码位置、Box-Agent 源码位置与差异描述 | 清单交主会话；主会话据此修订 ui.md 并拆出 U 任务 | ✔ 完成 |
| X12 | 功能差距清单 | 对照 Claude Code、claw-code 与 Codex：上下文压缩与自动压缩、模型切换、effort 切换、MCP、Computer Use、主 Agent 切换与自定义、无头参数、会话恢复与分叉、权限模式。每项给参考实现位置、Box-Agent 现状与差异 | 清单交主会话；主会话据此修订 ui.md、interfaces.md 并在 dev-core.md 拆出任务 | ✔ 完成 |
| X13 | token 效率做法 | 阅读 MiniMax Code，整理其减少 token 的做法（上下文裁剪、工具输出约束、缓存前缀稳定、压缩策略等），对照 Box-Agent 现状给出可移植项及预期收益的测量方法 | 清单附源码位置；主会话定取舍后在 dev-core.md 立任务 | ✔ 完成 |
| X14 | 斜杠命令对照 | 逐个对照 Claude Code 内置斜杠命令与 Box-Agent `cli_commands.py` 的命令：名称、别名、参数、输出与行为；列出 Claude Code 有而 Box-Agent 缺失、两边同功能不同名、Box-Agent 独有的命令 | 每条附官方文档链接与 `文件:行号`；主会话据此补写 ui.md §6 并拆出 L05 | ✔ 完成 |
| X15 | 次级按键与终端行为 | 对照 Claude Code 官方文档与 Box-Agent 现状：Ctrl+O 完整记录视图、Ctrl+R 历史搜索、Ctrl+G 外部编辑器、Ctrl+V 图片粘贴、Ctrl+B 后台运行、Ctrl+L、Ctrl+Z、Ctrl+_、Alt+T、vim 模式、首次信任对话、完成与待批准通知、终端标题 | 每项给 Claude Code 的表现（附官方文档链接）与 Box-Agent 源码位置；主会话据此补写 ui.md | ✔ 完成 |

X10 本轮核对：参考仓库已按登记提交浅检出到被忽略的 `reference/`，完整 SHA 与许可证见 [补充批次证据](review/dev-plan1-supplement-baseline.md) §3；登记与就位已完成。

## 3. 终端界面（U）

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| U01 | 主题令牌 | 新建 `box_agent/cli_theme.py`：按 [ui.md](ui.md) §4.1 定义 dark、light 令牌与 `auto`、`plain`、`NO_COLOR`、非 TTY 的处理，提供 prompt_toolkit 样式与 ANSI 序列两种输出；`cli_input.py` 的 `_style` 与 `cli_renderer.py` 的颜色类改为引用令牌，现有用法按语义映射到最接近的令牌，显示随之改为令牌取值；ANSI 输出在 `COLORTERM` 为 `truecolor`/`24bit` 或 Windows Terminal（`WT_SESSION`）下用 24 位色，否则用最接近的 256 色 | `cli_input.py`、`cli_renderer.py` 中无字面颜色值与转义序列；单测覆盖四种主题、`NO_COLOR` 与非 TTY 的输出 | ✔ 完成 |
| U02 | 斜杠命令联想菜单 | [ui.md](ui.md) §3.2 | pipe-input 测试逐步断言：`/`、`/co`、↓↓、Tab、Enter、Esc、`/adddir`（别名与忽略分隔符）、无匹配；窄终端（60 列）截断 | ✔ 完成 |
| U03 | 文件联想菜单 | [ui.md](ui.md) §3.3 | pipe-input 测试：`@`、`@sr`、目录下钻、含空格路径、`.gitignore` 排除 | ✔ 完成 |
| U04 | 输入框与按键 | [ui.md](ui.md) §3.1（`!` 除外）、§4.2 的输入框与其上方区域（排队消息、任务列表、运行中指示器的位置）、§4.3；Shift+Tab 由终端宿主服务处理模式循环与首次进入 full 的授权 | pipe-input 测试覆盖 §3.1 各按键、长粘贴折叠、Esc Esc、Ctrl+C/Ctrl+D 双按、`?` 面板、模式标签与上下文提示 | ✔ 完成 |
| U05 | 消息与运行中指示器 | [ui.md](ui.md) §4.4、§4.5：用户回显、助手正文与 Markdown、思考折叠、中断与错误、指示器内容（符号、动词、秒数、token）；渲染器全部按 `cli_theme` 的主题输出，移除旧渲染路径的强制着色 | 渲染单测逐项断言输出文本与令牌；流式 Markdown 与 CJK 折行 | ✔ 完成 |
| U06 | 工具调用、diff 与任务列表 | [ui.md](ui.md) §4.6、§4.7（diff、任务列表）、§4.9 压缩提示；显示名映射按 `tools/` 注册名逐项列出 | 渲染单测：各类工具的调用行与结果摘要、折叠与展开、diff 行号与背景、MCP 连续调用折叠、任务列表三种状态 | ✔ 完成 |
| U07 | 权限对话、计划批准与选择器 | [ui.md](ui.md) §4.8、§4.7 计划批准、§3.1 选择器；编辑确认对话渲染 T01 的 `workspace_edit` 请求（操作类型、路径、diff），含“本会话允许全部编辑”选项，选择后经 L03 接口切换到 `acceptEdits`；涉及 `cli_input.py`、`cli_permissions.py`、`cli_commands.py` 与 `cli_renderer.py` 的计划批准提示 | pipe-input 测试：编辑确认两种操作的显示、选择会话允许后切到 `acceptEdits` 且后续编辑不再询问；数字键直选、↑/↓、Esc 等同拒绝、会话授权项的显隐、计划批准三选项的结果、选择器筛选 | ✔ 完成 |
| U08 | 欢迎框与退出提示 | [ui.md](ui.md) §4.2 欢迎框、§4.9 退出提示；`cli.py` 把当前主题（`--theme`、用户设置、`/theme` 切换）传给渲染器与输入层，`/theme` 切换即时生效 | 进程测试断言欢迎框各行与退出行；窄终端下欢迎框宽度 | ✔ 完成 |
| U09 | shell 模式 | [ui.md](ui.md) §3.1 的 `!`：输入框模式切换与显示；执行与写入上下文经终端宿主服务（[dev-core.md](dev-core.md) L04） | pipe-input 测试：进入与退出（空输入时 Esc、Backspace、Ctrl+U）、`! <命令>` 回显与输出折叠、不启动模型运行 | ✔ 完成 |
| U10 | 通用列表选择器与标签面板 | [ui.md](ui.md) §3.1 选择器与标签面板：`cli_input.py` 的 `choose` 增加分组与按键提示，新增标签面板组件；不改各斜杠命令与模型选择器（U11–U13） | pipe-input 测试：分组显示与筛选后隐藏组名、跨组编号直选、按键提示的显隐、标签切换与选中项保留、只读页滚动与 Esc、60 列折行 | ✔ 完成 |
| U11 | `/model` 与 effort 选择器 | [ui.md](ui.md) §5.5 | pipe-input 测试：当前项标记、提示行、effort 档位移动、保存默认与仅本会话、取消 | ✔ 完成 |
| U12 | `/resume` 会话选择器 | [ui.md](ui.md) §5.5；消息数与预览由 `session_control` 提供 | 列表字段、目录切换、正文搜索、预览、重命名、恢复与取消 | ✔ 完成 |
| U13 | 设置面板与 `/theme` | [ui.md](ui.md) §5.5；新建 `cli_panels.py` | 各标签内容、配置项修改落盘、主题选择与取消、非交互输出不变 | ✔ 完成 |
| U15 | Ctrl+R 历史搜索 | [ui.md](ui.md) §5.5 | pipe-input 测试：逐级回溯、各接受与取消键、草稿恢复、无匹配 | ✔ 完成 |
| U16 | `/context` 与用量 | [ui.md](ui.md) §5.5 | 分类占用与总数一致、网格与图例、资源展开、`/autocompact` 分模型窗口滑轨、窄终端、累计用量 | ✔ 完成 |
| U14 | 完整记录视图 | [ui.md](ui.md) §4.10：新建 `cli_transcript.py`（记录与全屏查看器），渲染器记录事件并复用展开渲染，`cli.py` 把 Ctrl+O 接到视图，权限对话出现时关闭视图 | 单测与 pipe-input 测试：记录内容与顺序、全部展开、时间与模型行、滚动与跟随、各关闭键、权限请求时关闭 | ✔ 完成 |
| U17 | `/help`、`/todos`、`/tasks` 面板 | [ui.md](ui.md) §5.5；用 U10 的标签面板；`/tasks` 带子命令的行为不变 | 各标签内容、无 Skill 时不显示 `custom-commands`、任务项全部列出与空态、Esc 关闭、非交互输出不变 | ✔ 完成 |
| U18 | `/mcp`、`/agents`、`/permissions`、`/hooks`、`/memory` 面板 | [ui.md](ui.md) §5.6；只用现有宿主服务，每个面板单独成模块，`cli_commands.py` 只接线 | 各面板的列表、分组、空态、详情动作与失败提示，Esc 逐层返回，非交互与带子命令输出不变 | ✔ 完成 |
| U19 | 自定义状态行 | [ui.md](ui.md) §5.6、[interfaces.md](interfaces.md) 状态行契约；新建 `cli_statusline.py` | 回环单测：stdin 字段、合并与取消、超时与非 0 清空、只读用户层、padding、非交互不运行 | ✔ 完成 |
| U20 | Esc Esc 回退菜单 | [ui.md](ui.md) §5.7；新建 `cli_rewind.py`，只用现有 rewind 与 checkpoints 接口 | 提示列表与回合对应、含代码项的出现条件、输入框回填、冲突显示、空态、非交互不变 | ✔ 完成 |
| U21 | 后台任务面板 | [ui.md](ui.md) §5.7；新建 `cli_tasks_panel.py`，只读现有后台 shell 管理器并可停止 | 各状态、详情输出、停止、空态、只列本会话、`/todos` 与带子命令的 `/tasks` 不变 | ✔ 完成 |
| U22 | 外部编辑器、vim 模式、图片粘贴与其余按键 | [ui.md](ui.md) §3.1、§5.7；新建 `cli_editor.py`、`cli_clipboard.py`，`/memory` 面板复用编辑器模块 | 编辑器非 0 退出、vim 切换与模式提示、占位与图片对应、删除占位移除图片、剪贴板无图、Windows 与 Linux 的读取分支 | ✔ 完成 |
| U23 | 通知、终端标题与首次信任对话 | [ui.md](ui.md) §5.7、[data-model.md](data-model.md) §3.6；新建 `cli_notify.py`、`cli_trust.py` | 各通道序列、6 秒判定、标题与清空、信任记录读写与继承、拒绝即退出、无头不显示 | ✔ 完成 |
| U25 | 按对照结果修正 M3 面板文案 | [ui.md](ui.md) §5.6；对照 Claude Code 2.1.346 的 `/hooks`、`/memory`、`/permissions` 首屏，只改文案与版式 | 与抓取原文逐行核对，非交互输出不变 | ✔ 完成 |
| U26 | 输入区、底栏与信任对话对齐 | [ui.md](ui.md) §3.1、§4.2 输入框与上方区域、§4.3、§5.7 信任对话；`cli_input.py`、`cli_commands.py`、`cli_trust.py` | pipe-input 测试：横线版式、各模式与运行中底栏、临时提示、快捷键面板、暂存、再次粘贴展开、排队显示与立即注入、信任对话版式 | ✔ 完成 |
| U27 | 欢迎区与正文颜色 | [ui.md](ui.md) §4.1 `text`、§4.2 欢迎区；`cli.py`、`cli_theme.py` | 欢迎区各行与窄终端截断 | ✔ 完成 |
| U28 | 全屏会话区组件 | [ui.md](ui.md) §4.11；新建 `cli_screen.py` | 单测：缓冲与折行、滚动与跟随、滚动条拖动、置顶用户消息的截断与悬停跳转、跳到底部提示、可更新与可折叠块、拖选复制、备用屏进出 | ✔ 完成 |
| U29 | 全屏渲染接入与 `/tui` | [ui.md](ui.md) §4.11、[data-model.md](data-model.md) §3.1；`cli.py`、`cli_input.py`、`cli_commands.py`、`cli_permissions.py`、`cli_resume.py`、`cli_transcript.py`、`cli_settings.py` | pipe-input 与进程测试：两种渲染器、弹窗位置、编辑器往返、退出输出 | ✔ 完成 |
| U30 | 消息、指示行与工具呈现对齐 | [ui.md](ui.md) §4.4–§4.6、§4.9；`cli_renderer.py`、`cli_screen.py`、`cli.py`、`cli_theme.py` | 用户消息底色、回合结束行与正文间距、重试行、token 估算、读搜命令折叠、工具结果单行预览和逐条双击收展、压缩行、错误只打印一次 | ✔ 完成 |
| U31 | 权限对话版式与补充说明 | [ui.md](ui.md) §4.8；`cli_permissions.py`、`cli_input.py` | 版式各行、Tab 输入说明并随应答提交 | ✔ 完成 |
| U32 | 面板与命令输出对齐 | [ui.md](ui.md) §3.1 面板版式、§5.4 `/export`、§5.5 Stats、§5.6 `/permissions` 与 `/agents`、§6.3 `/copy`；`cli_commands.py`、`cli_rules_panel.py`、`cli_input.py` | 各面板页签与动作、增删规则、删除 Agent、导出菜单 | ✔ 完成 |
| U33 | 记录视图按键补齐 | [ui.md](ui.md) §4.10；`cli_transcript.py` | 搜索、按提示跳转、写回滚区、编辑器打开 | ✔ 完成 |
| U34 | 转后台与部分摘要的界面 | [ui.md](ui.md) §5.7；`cli_input.py`、`cli_rewind.py` | Ctrl+B 与回退菜单两项 | ✔ 完成 |
| U24 | 模型列表取自网关目录 | [ui.md](ui.md) §5.3 `/model`：`terminal_models.py` 异步请求网关 `model_catalog` 并据此列表、切换与给出 effort 档位，`cli_commands.py` 接线 | 回环模拟服务单测：列表顺序与去重、当前模型不在目录、目录独有模型的切换与 effort、请求失败的提示、非网关服务商行为不变 | ✔ 完成 |
| U35 | 目录授权本机持久化 | [ui.md](ui.md) §4.8、§5.6；[interfaces.md](interfaces.md) §12.2；`cli_permissions.py`、`cli_input.py`、`cli_rules_panel.py`、`permission_rules.py`、`project_approvals.py` | 选择后重启终端不再询问；未批准项不生效；面板删除后重新询问；ACP 行为不变 | ✔ 完成 |

- 依赖：U01 先完成；之后按文件分三条线并行：`cli_input.py` 线 U02 → U03 → U04 → U07 → U09，`cli_renderer.py` 线 U05 → U06，`cli.py` 线 U08。U04 的 Shift+Tab 循环依赖 [dev-core.md](dev-core.md) L03，U07 的编辑确认依赖 T01，U09 依赖 L04。U10 依赖 X14、X15。

5a 的 U14 记录补充：同会话已有旧摘要后仅卸载资源，默认输出与后端事件正确，但 Ctrl+O 的 CLI helper 仍读取旧摘要、缺少本次卸载指标（5A-UI-02，X16-4.9-006）。清单已按实际测试边界修正；该详情界面实现仍待 U14 处理，本次后端批次未实施。

## 4. 网页界面（W）

范围：`box_agent/trace_viewer/` 与 Skill 自带的网页资源。追踪查看器只读本机会话追踪，不对外联网。

| 编号 | 任务 | 内容 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
