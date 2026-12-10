# 里程碑

本文件规定 Box-Agent 对齐 Claude Code 的全部开发批次、顺序与完成标准。任务的内容与验收以各开发文档的任务表为准；本文件预留的任务编号在批次开始时由主会话写入对应开发文档，并先补齐 [ui.md](ui.md)、[interfaces.md](interfaces.md) 或 [data-model.md](data-model.md) 的规格。

## 1. 目标与完成标准

- 目标：除 §2 列出的范围外，Box-Agent 交互终端与无头模式的界面、文案、按键、菜单、操作逻辑与能力与 Claude Code 一致。
- 对齐基准：本机 Claude Code 2.1.341 的可观察行为与官方文档（[decisions.md](decisions.md) D10、D11）。基准版本之后 Claude Code 的新变化另立里程碑，不并入在做的批次。
- 完成标准：M1–M5 全部任务为“✔ 完成”；M5 的并排对照清单逐项为“一致”或注明属于 §2；最后一轮审查没有必须修复项；按 README 的安装命令安装后，在本机完成“新任务实测”（[dev-core.md](dev-core.md) §1.7）。

## 2. 不对齐的范围

以下差异是有意保留的，验收时不计为差距：

| 范围 | 原因 |
| --- | --- |
| 模型、内置提示词、请求结构、客户端标识与认证流程 | 保持原生身份（[interfaces.md](interfaces.md) §1）；回答风格、规划方式与工具使用习惯因此与 Claude Code 不同 |
| 欢迎框与文案中的产品名、命令名 `box-agent`、用户目录 `~/.box-agent/` 与工作区目录 `.box-agent/` | 产品身份；对应 Claude Code 的 `claude`、`~/.claude/`、`.claude/` |
| Anthropic 账户相关：claude.ai 登录、`/upgrade`、订阅额度 `/usage`、`/privacy-settings`、`/install-github-app`、`/migrate-installer`、`claude update` | 账户体系不同；登录对应 Office 小浣熊与已配置的服务商，升级用 README 的安装命令 |
| IDE 集成（`/ide`）、浏览器扩展、远程与网页会话、Slack | Box-Agent 没有这些宿主；桌面宿主经 ACP 接入 |
| Claude Code 插件与插件市场格式 | Box-Agent 保留自身的 Skill 与插件包格式（[interfaces.md](interfaces.md) §5–§6） |
| 提示词缓存 TTL 与亲和性请求头 | 会改变请求结构 |
| 模型列表与模型名 | 来自 Box-Agent 已配置的服务商 |

## 3. 执行规则

- 批次内的任务按 [workflow.md](workflow.md) 并行派发：派发前比对文件归属，同时运行 pytest 的写仓库任务不超过 2 个；同一文件的任务按本文件所列顺序串行。
- 批次开始：主会话补齐规格与任务行。依赖“调研”任务的批次，先完成调研再写规格。
- 批次结束：阶段审查（[dev-core.md](dev-core.md) §1.8），问题全部写入 `docs/review/<批次>-review.md` 后一次修复；审查与修复后各提交推送一次；集中运行一次全量测试；按 [decisions.md](decisions.md) D08 做真实冒烟测试。
- 里程碑结束：主会话按该里程碑涉及的 ui.md 条目整理对照清单，用户在本机与 Claude Code 并排对照；差异先改 ui.md，再在下一批次立修复任务。
- 新发现的差距按所属范围追加到当前或之后的里程碑，不插入已在审查的批次。
- 任务完成后在本文件对应批次的任务编号后标 ✔，与开发文档任务表的状态同步更新；批次的审查、修复、冒烟测试全部完成后在批次号后标 ✔，里程碑的并排对照通过后在里程碑标题后标 ✔。

## 4. M1 主界面与基础交互

范围：[ui.md](ui.md) §3、§4 已写明的全部内容。

| 批次 | 任务 | 说明 |
| --- | --- | --- |
| 1a | U01 ✔、L03 ✔、L04 ✔、U02 ✔ | 主题令牌、`acceptEdits` 模式、shell 执行服务、斜杠菜单 |
| 1b | U03、U05、U08、T01 | 文件菜单、消息与指示器、欢迎框与退出及主题接线、编辑确认 |
| 1c | U04、U06 | 输入框与按键、工具调用与 diff 与任务列表 |
| 1d | U07、U09 | 权限对话与计划批准与选择器、shell 模式界面 |

1d 结束后做 M1 审查（R1）、修复、冒烟测试与第一次并排对照。

## 5. M2 命令集与次级界面

范围：斜杠命令的名称、参数与输出，以及 M1 未覆盖的视图、面板与按键。

| 批次 | 任务 | 说明 |
| --- | --- | --- |
| 2a | X14 ✔、X15 ✔ | 调研。X14：逐个对照 Claude Code 内置斜杠命令与 Box-Agent 现有命令的名称、别名、参数、输出与行为，列出缺失、改名与 Box-Agent 独有的命令。X15：Ctrl+O 完整记录视图、Ctrl+R 历史搜索、Ctrl+G 外部编辑器、Ctrl+V 图片粘贴、Ctrl+B 后台运行、Ctrl+L、Ctrl+Z、Ctrl+_、Alt+T、vim 模式、首次信任对话、完成与待批准通知、终端标题在两边的现状。主会话据此补写 ui.md §3、§4、§6 |
| 2b | U10 | 通用列表选择器与标签面板组件（搜索、分组、标签切换、底部按键提示），供 2c 之后的选择器与面板使用 |
| 2c | U11、U12、U13 | `/model` 与 effort 选择器；`/resume` 会话选择器（标题、时间、消息数、搜索、预览）；`/config`、`/status`、`/theme` 面板 |
| 2d | U14、U15、U16 | Ctrl+O 完整记录视图；Ctrl+R 历史搜索；`/context` 占用视图与 `/cost` |
| 2e | L05、U17 | 按 X14 对齐命令集：补齐缺失命令（如 `/add-dir`、`/export`、`/copy`、`/init`、`/review`、`/rename`、`/doctor`、`/terminal-setup`），统一名称与别名，Box-Agent 独有命令按 X14 的结论保留或从菜单隐藏；`/help`、`/todos`、`/tasks` 面板 |

2e 结束后做 M2 审查（R2）、修复、冒烟测试与并排对照。

## 6. M3 配置、权限与扩展

范围：设置文件、权限规则、命令钩子、项目指令、MCP、自定义命令与子代理，以及它们的管理面板。

| 批次 | 任务 | 说明 |
| --- | --- | --- |
| 3a | L06 | 设置文件分层：用户 `~/.box-agent/settings.json`、项目 `.box-agent/settings.json`、本机 `.box-agent/settings.local.json` 的合并顺序与键（先改 data-model.md 与 interfaces.md） |
| 3b | T02、K01、E01 | 权限规则 `allow`/`ask`/`deny` 与 `Tool(specifier)` 匹配，“不再询问”写入本机设置；设置中的命令钩子（工具执行前后、提交输入、停止、子代理停止、会话开始与结束、压缩前、通知；退出码 2 阻断）；项目指令分层读取（用户级、工作区及上级目录的 `AGENTS.md` 与 `CLAUDE.md`，子目录按访问加载，`@path` 导入），`/memory` 编辑 |
| 3c | T03、P01、P02 | 工作区 `.mcp.json`、`box-agent mcp add/list/get/remove`、`${VAR}` 展开与 `@服务器:资源` 引用；自定义斜杠命令（用户与项目 `commands/*.md`、前言、`$ARGUMENTS`）；自定义子代理类型（用户与项目 `agents/*.md`，按类型名委派） |
| 3d | U18、U19 | `/mcp`、`/agents`、`/permissions`、`/hooks`、`/memory` 管理面板；`/output-style` 与自定义状态行（`statusLine` 命令） |

3b 的项目指令与 3c 的子代理类型会改变发给模型的内容，批次开始时主会话先在 decisions.md 记录与原生身份规则的边界（只扩展来源与工具参数，不改三份提示词模板与固定能力提示），并按“契约变更同步”更新提示词快照。3d 结束后做 M3 审查（R3）、修复、冒烟测试与并排对照。

## 7. M4 会话、运行与输入增强

| 批次 | 任务 | 说明 |
| --- | --- | --- |
| 4a | K02、L07、T04 | `/rewind` 文件检查点：交互终端开启回合级快照，可分别或同时恢复代码与对话；`--fork-session` 与无头参数 `--max-turns`、`--allowedTools`、`--disallowedTools`、`--input-format stream-json`、`--append-system-prompt`、`--mcp-config`、`--add-dir`（先改 interfaces.md §3）；token 效率：接入资源卸载占位、后台输出重复空读限制及 X13 中其余不改变请求结构的做法 |
| 4b | U20、U21 | Esc Esc 回退菜单与恢复选项；Ctrl+B 后台运行与 `/tasks` 联动 |
| 4c | U22、U23 | 图片粘贴、外部编辑器、vim 模式与 X15 中其余按键；完成与待批准通知、终端标题、首次信任对话 |

4c 结束后做 M4 审查（R4）、修复、冒烟测试与并排对照。

## 8. M5 收尾

| 批次 | 任务 | 说明 |
| --- | --- | --- |
| 5a | X16 | 按 ui.md 全文整理完整对照清单（每项：操作步骤、Claude Code 期望表现、Box-Agent 实测），交用户并排对照 |
| 5b | 按对照结果编号 | 修复 5a 的全部差异 |
| 5c | C07 | 构建独立运行时；按 README 命令全新安装与升级；探针与新任务实测；README 与 ui.md 终稿 |

5c 结束后做最终审查（R5）与修复，满足 §1 完成标准即里程碑全部完成。
