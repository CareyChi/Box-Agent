# M1 并排对照清单

范围：M1 任务 U01–U09、L03–L15、T01 涉及的 ui.md 条目。用户在本机分别运行 Box-Agent 与 Claude Code，逐行对照并填写最后一列；差异先改 ui.md，再在下一批次立修复任务（milestones.md）。“Box-Agent 本机已验证”只依据 2026-12-13 的冒烟测试（Windows x64、100×30 与 80×24 终端、ConPTY 驱动）与 first-review.md，没有记录的写“未实测”。权限与审批的判定语义不要求与 Claude Code 对齐。

## 1. 启动与退出

| 编号 | 操作步骤 | ui.md 期望（原文 · 行号） | Box-Agent 本机已验证 | Claude Code 实际表现（待填） |
| --- | --- | --- | --- | --- |
| U08-1 | 在终端运行 `box-agent`（TSV 为 100×30），看首屏 | 欢迎框“圆角边框，`claude` 色，宽度为 `min(终端宽度, 60)`”，首行 `✻ Welcome to Box Agent!`，框内含 `cwd:`（ui.md:111–124） | I1a PASS：屏幕出现 `Welcome to Box Agent`（I1_screen_startup.txt）；未断言边框、宽度、颜色与 cwd 行 |  |
| U08-2 | 输入框为空时输入 `/exit` 回车 | “输出一行 `Resume this session with: box-agent --resume <会话 ID>`（`inactive` 色），不输出统计与告别语”（ui.md:186） | I1d PASS：退出码 0；退出行文本未断言 |  |

## 2. 输入框与按键

| 编号 | 操作步骤 | ui.md 期望（原文 · 行号） | Box-Agent 本机已验证 | Claude Code 实际表现（待填） |
| --- | --- | --- | --- | --- |
| U04-1 | 启动后观察输入框及其下方 | 输入框为“占满终端宽度的圆角边框（`promptBorder` 色），提示符 `> `……无占位文字”（ui.md:125）；下方左侧 `? for shortcuts`（ui.md:130） | 未实测 |  |
| U04-2 | 输入文字按 Enter；运行中再输入一条按 Enter；分别用 `\` 后 Enter、Ctrl+J、Alt+Enter 换行 | Enter 提交，运行中“排入下一轮”（ui.md:40）；`\` 后 Enter、Shift+Enter、Ctrl+J、Alt+Enter 插入换行（ui.md:41） | 未实测 |  |
| U04-3 | 粘贴 6 行文本到输入框 | “超过 800 字符或多于 3 行时输入框内折叠显示为 `[Pasted text #N +M lines]`，提交时送出全文”（ui.md:42） | I2a PASS：显示 `[Pasted text #1 +5 lines]`（I2_screen_paste.txt）；800 字符阈值未测 |  |
| U04-4 | 输入一段文字，按 Esc 两次，再按 ↑ | “输入非空时清空输入并存入历史（↑ 可找回）”（ui.md:51） | I2b PASS：Esc Esc 后 ↑ 取回全文，非占位符（I2_screen_history_up.txt） |  |
| U04-5 | 输入为空，按 Esc 两次 | “输入为空时打开回退选择器（`/rewind`）”（ui.md:51） | 未实测 |  |
| U04-6 | 空闲且输入为空，按 Ctrl+C 一次；另测 Ctrl+D 一次 | Ctrl+C 显示 `Press Ctrl-C again to exit`，再按退出（ui.md:52, 135）；Ctrl+D 显示 `Press Ctrl-D again to exit`，800 毫秒内再按退出（ui.md:53, 135） | 未实测 |  |
| U04-7 | 输入为空时按 `?`，再按一次 | 显示三列快捷键面板，含 `! for bash mode` 至 `alt + p to switch model` 共 11 项，`inactive` 色（ui.md:136）；`?` 仅在输入为空时生效（ui.md:46） | 未实测 |  |
| U04-8 | 空闲时依次试 ↑/↓、Ctrl+R、Ctrl+U、Ctrl+L | ↑/↓ 先在多行间移动，到首末行后浏览历史（ui.md:47）；Ctrl+R 反向搜索历史（ui.md:49）；Ctrl+U 删除到行首（ui.md:54）；Ctrl+L 重绘屏幕、保留输入与对话（ui.md:55） | 未实测 |  |
| U04-9 | 运行中按 Esc；运行结束后按 Ctrl+O、Ctrl+T | Esc 中断本次运行，已完成工具结果保留（ui.md:50）；Ctrl+O 展开或折叠工具输出与思考内容（ui.md:56）；Ctrl+T 显示或隐藏任务列表（ui.md:57） | 未实测 |  |
| U04-10 | 输入框为空时按 Alt+P | “打开模型选择器”（ui.md:59）；选择器为“输入框位置的带边框列表”（ui.md:61） | 未实测 |  |
| U04-11 | 长会话中观察输入框下方右侧 | 上下文剩余不足 20% 时显示 `Context left until auto-compact: N%`，`warning` 色（ui.md:134） | 未实测（TSV 未构造该条件） |  |

## 3. 斜杠命令、文件菜单与主题

| 编号 | 操作步骤 | ui.md 期望（原文 · 行号） | Box-Agent 本机已验证 | Claude Code 实际表现（待填） |
| --- | --- | --- | --- | --- |
| U02-1 | 输入 `/co`，按 ↓↓、Tab，再 Enter；另测一次 Esc | 输入 `/` 开头弹出两列菜单，最多 10 行，初始选中第一项；Tab 补全为 `/命令名 `；Enter 执行；Esc 关闭并保留输入（ui.md:65–69） | 未实测（I1b 仅 `/help` 输出命令列表，不是联想菜单） |  |
| U02-2 | 输入 `/zzz` 回车 | “未知命令显示 `Unknown command: /名称`”（ui.md:69）；无匹配时不显示菜单（ui.md:68） | 未实测 |  |
| U03-1 | 输入 `@` 后输入 `sr`；选目录后按 Tab 下钻；选含空格的路径 | 目录以 `/` 结尾且排在文件前（ui.md:73）；Tab/Enter 补全，文件后加空格，目录保留 `/`；含空格补全为 `@"路径"`（ui.md:75） | 未实测 |  |
| U01 / §4.1 | 输入 `/theme`，选择一种主题并确认 | `/theme` 切换 `auto`、`dark`、`light`、`plain`（ui.md:87）；`plain`、`NO_COLOR` 不输出颜色与文字样式（ui.md:87） | I4 PASS：断言为整段输出含 ANSI 颜色序列。TSV 注：`/theme` 无参数只打印用法行，无选择器，切换步骤未执行；启动画面即含颜色，断言不能证明切换后仍有颜色 |  |

## 4. Shell 模式（`!`）

| 编号 | 操作步骤 | ui.md 期望（原文 · 行号） | Box-Agent 本机已验证 | Claude Code 实际表现（待填） |
| --- | --- | --- | --- | --- |
| U09-1 | 输入框为空时输入 `!` | 进入 shell 模式：边框与提示符改 `bashBorder` 色，提示符为 `!`（ui.md:45） | 未实测（颜色与提示符未断言） |  |
| U09-2 | 输入 `!echo smoke-ok` 回车 | 对话中显示 `! <命令>`（`bashBorder` 色）与按 §4.6 折叠的输出（ui.md:45）；结果行前缀 `  ⎿  `（ui.md:159） | I1c PASS：屏幕显示 `  ⎿  smoke-ok`（I1_screen_shell.txt）。TSV 注：harness 判定谓词过严（I1_result.json 对应字段为 false），按屏幕证据判 PASS；`! <命令>` 回显行未断言 |  |
| U09-3 | 在 shell 模式下空输入时分别按 Esc、Backspace、Ctrl+U（各测一次） | “输入为空时 Esc、Backspace 或 Ctrl+U 退出该模式”（ui.md:45） | 未实测 |  |
| U09-4 | 执行一条 `!` 命令，观察下一轮模型是否自动回应；另测运行中按 Esc | “2 分钟超时，Esc 中断”；“命令与输出作为一条用户消息写入会话上下文……模型不自动回应”（ui.md:45） | 未实测。参见 B22（取消的输出不入上下文） |  |

## 5. 消息与运行中指示器

| 编号 | 操作步骤 | ui.md 期望（原文 · 行号） | Box-Agent 本机已验证 | Claude Code 实际表现（待填） |
| --- | --- | --- | --- | --- |
| U05-1 | 提交一条普通消息，等模型回复 | 用户消息回显为 `> ` 加原文（`inactive` 色）（ui.md:141）；助手正文首行前缀 `● `（`text` 色），续行缩进两格；Markdown 规则见 ui.md:142 | 未实测（TSV 无交互模型回复断言） |  |
| U05-2 | 让模型思考，默认状态下观察，再按 Ctrl+O | 默认折叠为一行 `✻ Thinking…`；Ctrl+O 展开全文（`inactive` 斜体）（ui.md:143） | 未实测 |  |
| U05-3 | 运行中按 Esc；另触发一次 API 错误 | 中断时输出 `  ⎿  Interrupted by user`（`error` 色）（ui.md:144）；错误时输出 `● ` 加信息（`error` 色）（ui.md:145） | 未实测 |  |
| U05-4 | 提交后观察输入框上方一行，结束后再看 | `<符号> <动词>… (<秒数>s · ↓ <token> tokens · esc to interrupt)`，符号每 120 毫秒一帧；动词为 Thinking / Responding / Running / Compacting conversation；结束后该行消失且不输出完成提示（ui.md:149–153） | 未实测 |  |

## 6. 工具调用、diff、任务列表与压缩

| 编号 | 操作步骤 | ui.md 期望（原文 · 行号） | Box-Agent 本机已验证 | Claude Code 实际表现（待填） |
| --- | --- | --- | --- | --- |
| U06-1 | 让模型执行一条 Bash 命令，再读取一个文件；观察折叠与 Ctrl+O | 调用行 `● <显示名>(<主参数>)`（ui.md:157）；`bash` 显示为 `Bash`、`read_file` 显示为 `Read`（ui.md:158）；读取结果为 `Read N lines`，不显示内容（ui.md:160）；命令结果默认 3 行，其余为 `… +N lines (ctrl+o to expand)`（ui.md:159） | 未实测 |  |
| U06-2 | 让模型用 write_file 新建文件，再用 edit_file 修改已有文件 | `Wrote N lines to <路径>` 下显示前 10 行（ui.md:161）；`Updated <路径> with N additions and M removals` 下显示 diff：行号右对齐，增删行整行背景，每个改动块前后 3 行上下文，块间 `...`（ui.md:162, 170） | 未实测。审查记录：first-review FE-2-2、FE-2-4 已登记处置 R1-G1（审查记录，未附实测） |  |
| U06-3 | 让模型调用一个会失败的工具 | 失败结果为 `Error: <信息>`（`error` 色）（ui.md:165） | 未实测 |  |
| U06-4 | 让模型更新待办列表，按 Ctrl+T | 调用行 `● Update Todos`；待办 `☐`，进行中粗体，完成 `☒` 且删除线（ui.md:171）；Ctrl+T 面板最多 5 项，超出时末行 `… +N more`（ui.md:171） | 未实测 |  |
| U06-5 | 运行 `/compact` | 指示器显示 `Compacting conversation`；完成后 `● Compacted conversation`，下一行 `  ⎿  <压缩前> → <压缩后> tokens (ctrl+o to see full summary)`（ui.md:185） | 未实测 |  |

## 7. 权限对话、计划与模式

| 编号 | 操作步骤 | ui.md 期望（原文 · 行号） | Box-Agent 本机已验证 | Claude Code 实际表现（待填） |
| --- | --- | --- | --- | --- |
| U07-1 | 启动不带权限参数（默认 `default`），让模型执行一条需要审批的命令，如 `rm out.txt`（先建好该文件） | 输入框位置的圆角边框（`permission` 色），标题 `Bash command`；问题行 `Do you want to proceed?`；选项 `❯ 1. Yes`、`2. Yes, and don't ask again this session`（支持时）、`3. No, and tell Box Agent what to do differently (esc)`（ui.md:176–180） | 未实测。冒烟 I3 用的是 `echo hi > out.txt`：shell 写工作区文件按设计不触发审批（B25，ui.md:207），模型用 PowerShell 直接写入，不属于缺陷 |  |
| U07-2 | 在 80×24 终端重复 U07-1，按 Esc | Esc 等同选项 3，拒绝本次调用后回到输入框（ui.md:181）。窄终端选项可见性 ui.md 无条款（见 dev-ui U07；first-review FE-2-5） | 未实测（I3 的前提不成立，无法判定对话行数与 Esc 行为） |  |
| T01 / U07-3 | 切到 `default`，让模型用 write_file 新建文件，再用 edit_file 修改它 | 编辑确认对话：标题 `Create file` / `Edit file`，附 diff；选项 `2. Yes, allow all edits during this session (shift+tab)`，选后切到 `acceptEdits`（ui.md:176, 179）；拒绝则不写入（dev-core T01 验收） | 未实测（I3 未覆盖文件工具路径） |  |
| U07-4 | Shift+Tab 切到 `plan`，让模型给出计划 | 计划框为 `planMode` 色，`Would you like to proceed?`；选项 `1. Yes, and auto-accept edits`（批准并切到 acceptEdits）、`2. Yes, manually approve edits`、`3. No, keep planning`（ui.md:172） | 未实测（H7 为无头 plan 列目录，见第 8 组） |  |
| U07-5 | 在 `default` 下连按 Shift+Tab，观察输入框下方标签 | 循环 `default → acceptEdits → plan`，会话允许 `full` 时加入（ui.md:58）；标签 `⏵⏵ accept edits on (shift+tab to cycle)`、`⏸ plan mode on (shift+tab to cycle)`（ui.md:131–132） | 未实测 |  |
| U07-6 | 打开一个选择器（如 Alt+P 的模型选择器），按数字键直选、↑/↓、Esc | 选择器标题一行，选项前缀 `❯ `，选中项为 `suggestion` 色；支持 ↑/↓、数字键直选、输入筛选、Enter、Esc 取消（ui.md:61） | 未实测（TSV 无选择器交互用例） |  |

## 8. 无头与契约项（非界面；ui.md §7 只列参数名，契约见 interfaces.md §3）

| 编号 | 操作步骤 | ui.md 期望（原文 · 行号） | Box-Agent 本机已验证 | Claude Code 实际表现（待填） |
| --- | --- | --- | --- | --- |
| N-1 | `box-agent -p "只回复 OK"`；`--output-format json`；`--output-format stream-json` | ui.md 未规定输出格式，契约在 interfaces.md §3；L14 验收为首行 `system` / `init`，末行 `result` | H1 PASS（退出码 0，stdout 含 OK，stderr 无 traceback）；H2 PASS（stream-json 每行为合法 JSON，首行 init，末行 result）；H8a PASS（取得 session id） |  |
| N-2 | 空输入 `--input-format stream-json`；管道输入 `请只回复：收到`；管道写入字节 `0xff 0xfe 0xfa` | ui.md 无条目（L08、L14 验收） | H3 PASS（stdout 依次 init、error、result，退出码 1）；H4 PASS（退出码 0，stdout 含“收到”）；H5 PASS（退出码 1，stderr 一行错误，无 traceback） |  |
| N-3 | `--allowedTools "Bash(echo:*)"` 下运行 `echo hi && rm keep.txt` | ui.md:248 未列该参数；语义见 interfaces.md §3（L12） | H6 PASS：Bash 调用参数为完整复合命令，结果为 `Approval required: rm`，exit -1，keep.txt 保留 |  |
| N-4 | `--resume <id> -p "只回复 OK2"`；`--resume --fork-session` 分别指向 BOX_AGENT_HOME 外的配置与损坏的 YAML | ui.md:214 与 ui.md:248 列出 `--resume`；`--fork-session` 不在 ui.md（L07） | H8b PASS；H8c PASS（退出码 1，会话条目数不增；失败原因为路径在 BOX_AGENT_HOME 之外）；H8d PASS（损坏 YAML，退出码 1，无 traceback，会话数不增） |  |
| N-5 | `--permission-mode plan` 无头列目录 | ui.md:207“`plan` 先发布结构化计划，停在批准点”；ui.md:208 无头计划分两次调用 | H7 PASS：150 秒内退出，退出码 0，约 24 秒。未核对计划批准点与 `pending_plan_approval` |  |
| N-6 | 其余无头项：`-p` 默认 stderr 静默（L11）、`--mcp-config` / `--add-dir`（L13）、`--max-turns` / `--append-system-prompt`（L07）、无头 `--permission-mode acceptEdits`（L03）、空 `BOX_AGENT_HOME` 默认配置（L09）、Windows 运行日志 ACL（L10）、编辑结果的 `start_line` / `diff`（L15） | ui.md:207 写明无头 `acceptEdits` 与 `default` 相同；ui.md:248 未列 `--mcp-config`、`--add-dir`、`--max-turns`、`--append-system-prompt`；其余 ui.md 无条目 | 未实测。H1 只断言 stderr 无 traceback，不等于 L11 的默认静默 |  |

## 9. 已知偏差（界面与交互相关，未解决）

| 编号 | 一句话 | 影响 | 来源 |
| --- | --- | --- | --- |
| B22 | 取消的 `!` 命令输出不写入会话上下文（现有测试要求取消不记录）；与 Claude Code 取消行为未核对 | 取消的命令输出不进上下文 | bugs.md |
| B23 | “1. Yes”写入目录级授权，与 ui.md:179 语义有歧义；Markdown 链接多输出一份 `(url)`；助手文本控制字符未清洗；恢复的完全权限会话不在 Shift+Tab 循环中 | 授权范围与展示可能与对齐目标有出入 | bugs.md；first-review FE-1-12、FE-2-7、FE-2-8、FE-2-9 为同一问题 |
| B25 | 默认模式下 shell 写工作区文件不触发审批（`echo hi > out.txt` 直接执行），按设计保留；冒烟 I3 发现 | 无（设计内行为）；与 I3 的期望不一致 | bugs.md |
| B24 | `tool_policy_error` 以 nonlocal 在调用间改写计划门禁状态，并行调度下是否安全未验证 | 并行批内切换权限模式的边缘情形 | bugs.md；first-review BE-2-5 |
| B20 | 助手文本中正斜杠写法的 Windows 绝对路径不生成文件引用卡片 | 此类文件无引用卡片 | bugs.md |
| B19 | Windows 上 `$HOME/…` 与 POSIX 绝对可执行路径被判为动态构造的 shell 可执行文件 | 多出审批提示，不放宽安全判定 | bugs.md |
| FE-1-11 | U02 验收提到的 `/adddir` 不存在 | 联想菜单中无此命令；U02 验收条款无法按字面满足 | first-review 未处理（留给 X14 与 L05 统一对齐） |
| FE-1-13 | `@` 菜单每次按键同步列目录并 `resolve()` | 性能观察项，暂无实测影响 | first-review 未处理 |
| 无编号 | 冒烟 I4 记录：`/theme` 无参数只打印用法行 `Usage: /theme auto\|dark\|light\|plain`，没有选择器；ui.md §4.1 本就这样规定，是否与 Claude Code 的主题选择器一致由对照确定 | 待对照 | smoke_results.tsv I4 注 |

未纳入（非界面）：B26（无头 stderr 空行）、B27（doctor 浏览器探针超时）、FE-3-8（stream-json 不支持图片块）；B17、B18、B21（编码、测试跳过、技能文件）。

## 10. 找不到或需注意的项

- 未找到的任务：无。milestones.md 1a–1d 列出的 21 个编号（U01–U09、L03、L04、L07–L15、T01）在 dev-ui.md 与 dev-core.md 中均有任务行。
- 文档缺口一：ui.md §3.4（`/steer`、`/queue`、`@path` 与附件命令）不在任何 M1 任务的 ui.md 范围内（U04 只写 §3.1、§4.2、§4.3），本草稿未列入。
- 文档缺口二：ui.md §7 未列 `--allowedTools`、`--input-format`、`--output-format`、`--fork-session`、`--max-turns`、`--append-system-prompt`、`--mcp-config`、`--add-dir`，这些参数的语义只在 interfaces.md §3 与 dev-core.md 中。
- 文档缺口三：ui.md 对 `/help` 的输出没有条目；smoke I1b 的 `/help` 命令列表无对应期望。
- 文档缺口四：窄终端（80×24、40 列）的权限对话与欢迎框行为，ui.md 只写宽度 `min(终端宽度, 60)`，高度与选项可见性条款在 dev-ui U07 与 first-review FE-2-5 中。
