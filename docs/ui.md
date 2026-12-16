# 终端交互设计

本文件规定终端 CLI 的可观察行为。命令表以 `box_agent/cli_commands.py` 的 `COMMANDS` 为准；新增、改名或删除命令按 AGENTS.md「功能范围」先改本文件并经用户确认。界面实现规则见 [dev-ui.md](dev-ui.md) §1。

## 1. 总则

- **对齐基准**：界面布局、样式、文案、按键、菜单、选择器、流式显示、工具与权限的呈现及操作逻辑与 Claude Code 完全一致。本文件逐项记录对齐后的行为；尚未逐项核对的部分以 Claude Code 为准，Box-Agent 原有的界面不作为依据。
- 技术栈不变：Python 与 prompt_toolkit，按现有分层实现。
- 不对齐的只有 Box-Agent 的身份部分：名称 **Box Agent**、版本号、请求结构与提示词（[interfaces.md](interfaces.md) §1），以及 Claude Code 没有而本项目保留的功能（Office 登录、Python 沙箱、ACP）。
- 终端是共享会话层之上的适配层：执行、审批、持久化都走原生运行服务，终端只负责输入、显示与命令接线。
- 启动显示 **Box Agent** 名称与工作目录，版本查询入口见 §4.2；逻辑会话 ID 在 `/status` 与退出提示中显示。主 Agent 与界面风格不改变 API 身份与固定提示词（[interfaces.md](interfaces.md) §1）。
- 取值来源：本文件 §3、§4 写明的符号、文案、颜色与布局即验收依据，按 Claude Code 的可观察表现确定（[decisions.md](decisions.md) D11）。用户在本机与 Claude Code 对照发现差异时，先改本文件再改代码。
- 命令只报告实际结果：未执行的操作不显示“已完成”，没有数据时显示 `null` 或缺失，不编造模型列表、价格与缓存收益。
- 切换模型、主 Agent、权限、工作区等先校验完整的目标状态再激活；校验或保存失败时当前状态与设置文件保持原值，不切换一半。

## 2. 启动与登录

- 新建配置默认使用 `provider: openai`、`api_base: https://xiaohuanxiong.com/api/web/llm/v2`，凭据直接引用本机 Office 登录文件（[data-model.md](data-model.md) §6）。本机已登录 Office 时无需再填写或复制令牌；用户显式配置的其他服务商保持原设置。
- 登录相关命令：

| 命令 | 行为 |
| --- | --- |
| `box-agent login` | 绑定本机现有 Office 登录 |
| `box-agent login --office-auth PATH` | 显式导入另一个登录文件 |
| `box-agent login --token` | 隐藏输入手动令牌，不进入命令行历史 |
| `box-agent auth`、`auth refresh` | 本地凭据状态（不代表远端已验证）、按原生流程刷新 |
| `box-agent logout` | 解除本 CLI 的绑定，保留 Office 的登录文件 |
| `box-agent setup` | 首项为本机 Office 登录，另可配置 Anthropic 或 OpenAI 兼容服务 |

- Office 登录文件不存在或已失效且无法刷新时，提示在 Office 中登录或在 `setup` 中选择其他服务商。
- 配置文件选择见 [data-model.md](data-model.md) §2。启动、`config`、`setup`、`doctor` 使用同一个选择结果；`--config PATH config --set …` 只改该文件。
- 交互 `/setup` 完成后，用向导实际保存的配置以同一会话 ID 重开。

## 3. 输入

### 3.1 按键

| 输入或按键 | 行为 |
| --- | --- |
| Enter | 提交；运行中排入下一轮 |
| `\` 后 Enter、Shift+Enter（终端支持时）、Ctrl+J、Alt+Enter | 插入换行 |
| 粘贴 | 超过 800 字符或多于 3 行时输入框内折叠显示为 `[Pasted text #N +M lines]`，提交时送出全文；较短的粘贴原样插入。折叠后输入框下方显示 `paste again to expand`（§4.3），紧接着再次粘贴同一内容则占位展开为全文。展开后超过输入区高度时在输入区内滚动，上边框显示 `─── ↑ N more ───`，其上方右对齐显示 `ctrl+g to edit in <编辑器名>` |
| Ctrl+S | 输入非空时暂存当前输入并清空，在输入框上方右对齐显示 `draft stashed`（`inactive` 色），下一次提交后自动放回；输入为空且有暂存时立即放回 |
| Ctrl+X Ctrl+S | 运行中把排队消息立即注入当前运行（等同 `/steer`）：排队条目离开输入框上方，在会话区显示为 `❯ <文本>`，输入框清空 |
| `/`（输入开头） | 弹出命令联想菜单（§3.2） |
| `@` | 弹出工作区文件联想菜单（§3.3） |
| `!`（输入开头） | 进入 shell 模式：输入框边框与提示符改用 `bashBorder` 色，提示符为 `!`；提交后在工作区直接执行该命令（不经模型、不走审批，2 分钟超时，Esc 中断），对话中显示 `! <命令>`（`bashBorder` 色）与按 §4.6 折叠的输出；命令与输出作为一条用户消息写入会话上下文，供下一轮使用，模型不自动回应；输入为空时 Esc、Backspace 或 Ctrl+U 退出该模式 |
| `?`（输入为空） | 在输入框下方显示或隐藏快捷键面板；输入非空时为普通字符 |
| ↑ / ↓ | 菜单打开时移动选中项；多行输入时先在行间移动光标。首行 ↑ 按时间从新到旧浏览历史，不按草稿前缀过滤；末行 ↓ 往回浏览，越过最新一条时恢复进入历史前的草稿和光标（包括空草稿）。回看历史不自动弹出联想菜单；有排队消息且输入为空时 ↑ 优先取回最后一条排队消息编辑 |
| Tab | 菜单打开时把选中项补全到输入中；无菜单时补全参数与路径 |
| Ctrl+R | 反向搜索输入历史；普通输入不显示历史续写建议 |
| Esc | 运行中中断本次运行（已完成的工具结果保留，尚未发送的排队消息回到输入框）；菜单或选择器打开时关闭；权限对话中等同拒绝 |
| Esc Esc | 输入非空时清空输入并存入历史（↑ 可找回）；输入为空时打开回退选择器（`/rewind`） |
| Ctrl+C | 运行中中断本次运行；空闲时输入非空则清空；输入为空时显示 `ctrl+c again to exit`，再按一次退出 |
| Ctrl+D | 输入为空时显示 `ctrl+d again to exit`，800 毫秒内再按退出；输入非空时删除光标后的字符 |
| Ctrl+U | 删除光标到行首 |
| Ctrl+L | 重绘屏幕，保留输入与对话 |
| Ctrl+O | 打开完整记录视图（§4.10）；视图内再按关闭 |
| Ctrl+T | 在输入框上方显示或隐藏任务列表 |
| Shift+Tab | 空闲时按 `default → acceptEdits → plan → full → default` 循环，切换后更新输入框下方的模式标签（§4.3）。当前会话没有明确授权 `full` 时，从 `plan` 再按一次会先询问是否绕过审批，默认选回到 `default`，Esc 保留 `plan`。选择绕过审批只授权当前会话，不改写用户默认。运行中不进入或退出 `full`。 |
| Alt+P | 打开模型选择器 |
| Ctrl+G、Ctrl+X Ctrl+E | 用外部编辑器编辑当前输入（§5.7） |
| Alt+V、Ctrl+V | 粘贴剪贴板图片（§5.7） |
| Ctrl+_ | 撤销上一次编辑 |
| Ctrl+Z | Linux 上挂起进程，`fg` 恢复 |

- 选择器（模型、effort、主 Agent、会话等）与面板不画四周边框，替换输入框与其下方一行、贴屏幕底部显示，顶部一条占满宽度的 `▔` 线（`suggestion` 色）；标题一行，选项前缀 `❯ ` 表示选中，选中项为 `suggestion` 色；支持 ↑/↓、数字键直选、输入筛选、Enter 确认、Esc 取消。模型选择器中 ←/→ 调节 effort，Enter 保存为用户默认，`s` 只用于本会话。
- 选择器的选项可分组：组名单独占一行（次要文字样式），不可选中、不参与编号，编号跨组连续；组内选项全部被筛掉时组名不显示。
- 选择器列表下方一行按键提示（次要文字样式）：`↑/↓ to select · Enter to confirm · Esc to cancel`。权限对话与计划批准不显示该行。
- 标签面板：与选择器同一版式，标题下方一行标签名，当前标签为 `suggestion` 底色、黑色文字；←/→、Tab、Shift+Tab 循环切换标签。标签页内容为选项列表（操作同选择器，各标签分别保留选中项，切换标签时清空筛选词）或只读文本行（↑/↓ 滚动）。列表页按键提示为 `←/→ or Tab to switch · ↑/↓ to select · Enter to confirm · Esc to cancel`，只读页为 `←/→ or Tab to switch · Esc to close`。只有一个标签时不显示标签名行，按键提示省去切换项。窄终端下标签名与按键提示按显示宽度折行。

### 3.2 斜杠命令联想菜单

- 输入以 `/` 开头且光标位于命令名内时，在输入框上方显示菜单；删除 `/` 或输入空格后关闭（空格后转为参数补全）。
- 单独输入 `/` 只列常用操作；运行中只列队列、追加指令和停止。输入名称后可检索其他已实现命令，`/help` 保留完整目录。按当前状态隐藏不可用项（如空闲时的停止、无待批计划时的批准与拒绝、未启用的沙箱）；这只影响建议，不移除显式命令、别名或自定义命令的处理。
- 每行为两列：`/命令名`（按当前列表中最长的命令名加两个空格对齐）与命令说明。最多显示 5 行，选中项超出范围时滚动；不显示滚动条与边框。
- 选中行两列都用 `suggestion` 色；其他行两列都用 `inactive` 色。初始选中第一项。
- 筛选：先按命令名与别名前缀匹配，再按包含匹配；匹配时忽略 `-`、`_`、`:`；别名命中时显示其目标命令。没有匹配项时不显示菜单。
- ↑/↓ 移动选中项（首尾循环），Tab 把选中命令补全为 `/命令名 `，Enter 执行选中命令（选中命令需要参数时等同 Tab），Esc 关闭菜单并保留输入。菜单关闭后 Enter 按输入原文提交；未知命令显示 `Unknown command: /名称`。

### 3.3 文件联想菜单

- 输入 `@` 后在输入框上方显示工作区文件与目录，随后续字符按路径片段模糊筛选；目录以 `/` 结尾且排在文件前；跳过 `.git`、`node_modules`、`.venv` 与 `.gitignore` 中的路径。
- 每行一个相对路径，样式与选中规则同 §3.2；最多 10 行。
- Tab 或 Enter 把选中项补全为 `@路径`：文件补全后加一个空格；目录补全后保留末尾 `/` 并继续显示该目录下的条目；路径含空格时补全为 `@"路径"`。Esc 关闭菜单。

### 3.4 其他

- 运行中的普通输入按序排队，不当作权限回答，也不插入当前运行。改变运行中的任务用 `/steer 指令`（原生注入入口）；`/queue` 查看，`/queue remove N` 删除，`/queue clear` 清空；`/stop` 与 Esc 同一取消入口。
- 权限选择器打开时暂停队列输入并保留正在编辑的草稿；同一时刻只有一个组件读取 stdin。
- 文件与图片：`@path`（含空格用引号）引用工作区文件；`/attach`、`/image` 为下一条消息添加附件，`/files` 查看，`/detach` 清空。引用以原生 `resource_link` 传递，不把原文提前放入提示词；附件必须是工作区内的实际文件，图片能否发送取决于模型声明的图像能力。`/retry` 重用上一条请求及附件路径并重新校验。

## 4. 显示

### 4.1 主题与颜色令牌

主题 `auto`、`dark`、`light`、`plain`（`/theme`、`--theme`）；`auto` 按终端背景选 `dark` 或 `light`。`plain`、`NO_COLOR` 不输出颜色与文字样式（粗体、斜体等），光标交互保留；输出重定向或 `TERM=dumb` 时不输出任何转义序列。界面只引用下列令牌（RGB）：

| 令牌 | 用途 | dark | light |
| --- | --- | --- | --- |
| `claude` | 品牌色：旋转指示器、欢迎区徽标 | 215,119,87 | 215,119,87 |
| `text` | 正文 | 终端默认前景色 | 终端默认前景色 |
| `inactive` | 次要文字、菜单说明、用户消息提示符 | 153,153,153 | 102,102,102 |
| `userMessageBackground` | 会话区用户消息底色 | 55,55,55 | 240,240,240 |
| `userMessageHoverBackground` | 鼠标悬停在置顶用户消息上的底色 | 70,70,70 | 255,255,255 |
| `subtle` | 提示行、分隔 | 80,80,80 | 175,175,175 |
| `suggestion` | 菜单与选择器的选中项 | 177,185,249 | 87,105,247 |
| `permission` | 权限对话边框与标题 | 177,185,249 | 87,105,247 |
| `promptBorder` | 输入框边框 | 136,136,136 | 153,153,153 |
| `bashBorder` | shell 模式边框与提示符 | 253,93,177 | 255,0,135 |
| `autoAccept` | `acceptEdits` 模式标签 | 175,135,255 | 135,0,255 |
| `planMode` | `plan` 模式标签与计划框 | 72,150,140 | 0,102,102 |
| `success` | 完成的工具调用圆点 | 78,186,101 | 44,122,57 |
| `error` | 错误、失败的工具调用、`full` 模式标签 | 255,107,128 | 171,43,63 |
| `warning` | 警告 | 255,193,7 | 150,108,30 |
| `diffAdded` / `diffRemoved` | diff 增删行背景 | 34,92,43 / 122,41,54 | 105,219,124 / 255,168,180 |
| `diffAddedWord` / `diffRemovedWord` | diff 行内改动片段背景 | 56,166,96 / 179,89,107 | 47,157,68 / 209,69,75 |
| `effort-off` | 选择器选中 off 的文字，冷白灰 | 217,222,229 | 107,114,125 |
| `effort-low` / `effort-medium` | 橙黄、薄荷绿 | 226,176,108 / 122,207,179 | 157,99,28 / 33,125,99 |
| `effort-high` / `effort-xhigh` | 蓝、紫 | 120,168,232 / 182,149,229 | 48,99,174 / 119,75,170 |
| `effort-max` / `effort-glint` | 五色中的红、紫色档位扫光（浅色主题用紫底） | 222,134,137 / 219,184,255 | 174,76,83 / 229,208,255 |
| `model-rate` / `model-sale` | 积分消耗倍率（浅橙黄）、限时实际倍率（浅绿） | 223,212,191 / 192,220,199 | 90,78,58 / 57,85,65 |
| `context-mcp` / `context-instructions` | MCP 工具及服务指令 | 8,145,178 / 22,163,74 | 8,112,139 / 20,120,56 |
| `context-messages` | 消息占用 | 130,125,189 | 93,84,160 |

代码块语法高亮：dark 用 `monokai`，light 用 `default`（pygments）。

### 4.2 欢迎区与输入框

- 现代输入的交互终端在未开启 verbose 时，不输出工具加载、技能数量、安全模式、会话 ID 等启动状态行；警告与错误照常输出。无头、管道与兼容输入不变。
- 启动时输出一次欢迎区，无边框，三行，工作目录行与下方内容之间留一空行，左侧为徽标（`claude` 色）：

```
 ▛▀▀▀▜   Box Agent v<版本>
 ▌:/ ▐   <模型名称> <当前 effort> · <套餐或服务商名>
 ▙▄▄▄▟   <工作目录>
```

  `Box Agent` 粗体、默认前景色，版本号与后两行用 `inactive` 色，effort 沿用选择器的静态配色。模型名称与当前生效的 effort 之间留一个空格，未显式设置时显示 `default`。全屏下切换模型或档位后原位刷新，不重复输出欢迎区。超出终端宽度的行按显示宽度以 `…` 截断。恢复会话时在欢迎区后按 §4.4 重放会话记录。
- 仅使用本机 Office 登录及官方小浣熊网关时，交互启动、登录态变化或切回该路由时向同一官方站点只读查询 `/api/web/auth/v1/user_info` 和 `/api/web/llm/v2/model_catalog`（复用同一身份有效的目录）。不跟随重定向，不保存账户资料；身份和路由未变时不重复查询套餐。按当前身份显示 `Enterprise Standard`、`Education`、`Personal Pro` 或 `Personal Free`，不带 `Version`，不显示组织、学校或账号名。套餐不可用或其他服务商沿用原服务商名。正式模型名按目录中 ID 精确匹配，优先 `display_name`、其次 `description`，找不到时显示 ID。未指定模型时只认聊天目录明确标注且存在的默认模型，否则显示 `Gateway default`；显示名不改写请求和会话记录。
- 输入框上下各一条占满终端宽度的 `─` 横线（`promptBorder` 色），无左右边框，提示符 `❯ `（shell 模式为 `! `），续行缩进两格。仅两种占位文字：有排队消息时 `Press up to edit queued messages`（默认前景色）；上一回合因请求错误结束时 `Resend your message to try again`（`inactive` 色）。
- 输入框上方依次为：排队消息、任务列表（Ctrl+T 打开时）、运行中的旋转指示器（§4.5）；全屏渲染的顺序见 §4.11。排队消息每条显示为 `❯ <首行>`，最后一条下方一行 `  ⎿  Queued · ctrl+x ctrl+s to send now`，均为 `inactive` 色；排队时不另外打印提示行。

### 4.3 输入框下方

- 左侧一行（缩进两格）常驻当前权限模式标签：
  - `default`：`⏸ manual mode · ? for shortcuts`，`inactive` 色
  - `acceptEdits`：`⏵⏵ accept edits(shift+tab)`，`autoAccept` 色
  - `plan`：`⏸ plan mode(shift+tab)`，`planMode` 色
  - `full`：`⏵⏵ bypass permissions(shift+tab)`，`error` 色
  - 括号紧贴模式名称，括号部分为 `inactive` 色。运行中 `default` 显示 `⏸ manual mode · esc to interrupt`，其他模式在标签后追加 ` · esc to interrupt`。
  - 底栏始终只占一行。宽度不足时先收起末尾的 ` · esc to interrupt` 或 ` · ? for shortcuts`，保留完整模式名称和已有的 `(shift+tab)`；若仍放不下，先省略上下文不足的长提示，再将左侧缩为原色模式短标（`⏸ manual`、`⏵⏵ accept`、`⏸ plan`、`⏵⏵ bypass`），只隐藏短标与会话统计之间的内容。右侧会话积分、缓存命中率、上下文计量和账户余额保持原列，运行中与空闲时规则相同。极窄时按整项取舍，优先保留会话积分和缓存命中率。临时提示仍可替换左侧短标；宽度足够时自动恢复完整一行。
- 右侧常驻上下文占用进度条，距缓存百分比栏两格，最长 14 格，条内为当前占比，条右空一格后左对齐显示 `6.7K / 300K`，用量文字占 15 列，余白补在右侧；两端都占六列且显示余额时去掉斜杠旁的空格，保留与余额图标的间隔。底栏分母显示当前请求实际采用的自动压缩输入阈值，进度和用量都取同口径的请求估算（不是累计消耗）。空闲时按当前模型的安全输入预算及配置估算，开启了提前压缩时，运行中的阈值可能随本次附加内容变化。禁用自动压缩时显示安全输入上限；模型的选定窗口和档位仍在 /context、/autocompact 中查看。只在本地 Office 登录时在最右侧显示 `✦` 和可用积分（数字占七列，超长时缩写）；启动、回合结束、手动压缩后和每 30 秒异步向官方余额接口刷新，未取得有效余额时显示 `—`。
- 进度条左侧为定宽会话统计：橙色硬币 `($)` 后是本地 Office 登录的**本会话累计已结算积分**，橙色叠层勾选 `▤✓` 后是**本会话缓存命中率**（按有可用统计的输入 token 加权，最多一位小数）。纯文本终端使用等宽字形替代位图。无数据用 `—`，不把未结算的零当作实际零；会话积分直接读取官方会话接口，不用账户余额差值。打开或切换会话时立即查询会话积分，此后每 30 秒刷新；每轮结束时立即查询，并在约 4 秒、12 秒后补查。未结算或请求失败时保留本会话同一登录下最近的已结算值，切换账户或会话则清空。会话积分增加时，数字在约 0.36 秒内先加速、后减速滚到新值；启用减少动态效果时直接显示新值。会话积分数字占五列，右留一列再显示缓存图标；长数字缩写，不挤动相邻栏位。
- 剩余预算不足 20% 时另显示 `Context left until auto-compact: N%`（关闭自动压缩时为 `Context low (N% remaining) · Run /compact to compact & continue`），`warning` 色。
- 临时替换左侧一行的提示：按 Ctrl+C、Ctrl+D 首次后 `ctrl+c again to exit` / `ctrl+d again to exit`；shell 模式 `! for shell mode`（`bashBorder` 色）；长粘贴折叠后 `paste again to expand`。
- `?` 快捷键面板（`inactive` 色）三列：
  - 第一列：`! for shell mode`、`/ for commands`、`@ for file paths`
  - 第二列：`esc twice to clear input`、`shift+tab to cycle modes`、`ctrl+o to see full transcript`、`ctrl+t to toggle tasks`、`backslash (\) then enter to add a line`（列内折行）
  - 第三列：`ctrl+shift+_ to undo`、`alt+v to paste images`、`alt+p to switch model`、`ctrl+s to stash prompt`、`ctrl+g to edit in $EDITOR`
- 当前主 Agent、模型与 effort 不常驻显示，由 `/status` 与对应选择器查看。

### 4.4 消息

- 用户消息：提交后在对话中回显为 `❯ ` 加原文，提示符 `inactive` 色、文字默认前景色，整行铺 `userMessageBackground` 底色；多行时续行缩进两格。整条消息与上下文各隔一行无底色的空行，已有空行不叠加，相邻输入共用一行留白；不在换行或折行处插入间距。
- 斜杠命令执行时按用户消息样式回显一次，不展开命令模板或敏感凭据；`/context` 的用量面板紧跟在命令下。
- 助手正文：首行前缀 `● `（`text` 色），续行缩进两格。Markdown 按完整行流式显示：标题粗体、`**粗体**` 粗体、`*斜体*` 斜体、行内代码 `permission` 色、链接下划线、列表符号 `-`/数字按层级缩进两格、引用前缀 `▎ `（`inactive` 色）、表格用 `│` 与 `─` 绘制；代码块不画边框，按 §4.1 语法高亮，前后各空一行。
- 思考内容：默认折叠为一行 `✻ Thinking…`（`inactive` 色，斜体）；Ctrl+O 展开时以 `inactive` 斜体显示全文。
- 中断：本次运行被中断时输出 `  ⎿  Interrupted by user`（`error` 色）。
- 错误：API 与运行错误输出 `● ` 加错误信息（`error` 色），信息给出原因与可执行的下一步；上下文已满时为 `Context limit reached · /compact or /clear to continue`。

### 4.5 运行中指示器

- 运行中在输入框上方显示一行：`<符号> <动词>… (<时长> · <箭头> <token 数> tokens · 53 tok/s · cache 97.1%)`；中断提示只在输入框下方（§4.3）。
  - 运行时长按整秒显示；不足一分钟用 `59s`，满一分钟用 `1m 05s`，满一小时用 `1h 02m 03s`。
  - 符号按 `·`、`✢`、`✲`、`✶`、`✻`、`✽` 依次循环再反向，每 120 毫秒一帧，`claude` 色，不使用终端标题图标 `✳`；`prefers_reduced_motion` 或无颜色时固定为 `✻`。
  - 动词：每回合从固定词表随机取一个（`Thinking`、`Working`、`Pondering`、`Crafting`、`Computing`、`Brewing`、`Cultivating`、`Deliberating`、`Mulling`、`Tinkering`），压缩时为 `Compacting conversation`；动词与省略号为 `claude` 色。
  - 括号内 `inactive` 色；`↑` 表示发送中（输入 token），`↓` 表示接收中（输出 token），token 数超过 1000 时显示为 `1.2k`；接收中按已收到的内容估算并持续更新；尚无数据时省略该段。
  - 速度取本轮主模型各次输出 token 合计除以对应的流生成秒数合计；从首个流活动到本次响应完成，工具执行和审批等待不计时。流式输出中按已收到的内容估算，响应完成后按上报用量结算。并发子代理不叠加进主模型速度。
  - 本轮和本会话缓存命中率均用有效调用的缓存读取 token 合计除以对应输入 token 合计，包含子代理。未上报的调用不参与分子或分母，明确上报零命中才按零计。首个流开始后未取得的数据用 `—`；窄屏优先保留速度和百分比。
- 模型请求重试期间该行换为 `✻ <失败原因> · retrying in <N>s · attempt <第几次>/<上限>`，秒数倒数；不在会话区另打印重试行。
- 回合正常结束后指示行消失，会话区输出 `✻ <动词过去式> for <时长> · done <时:分> · 53 tok/s · Cache 97.1%`（`inactive` 色，时长形如 `36s`、`2m 5s`）；与助手正文之间留一空行，正文末尾已有空行时不叠加。中断、出错不输出完成行。Ctrl+O 与恢复会话时复用原完成行；没有历史测量记录时不从文本、时间戳或当前余额猜测数据。

### 4.6 工具调用

- 调用行：`● <显示名>(<主参数>)`。圆点运行中为 `inactive` 色并闪烁，成功为 `success` 色，失败为 `error` 色；显示名粗体。主参数取命令、路径、查询或 URL 之一，换行替换为空格，超出终端宽度时以 `…` 截断。
- 显示名（只影响界面，不改工具名与请求）：`bash` → `Bash`，`read_file` → `Read`，`write_file` → `Write`，编辑类 → `Update`，搜索类 → `Search`，`web_search` → `Web Search`，`web_fetch` → `Fetch`，`sub_agent` → `Task`，待办写入 → `Update Todos`，MCP 工具 → `<服务器> - <工具> (MCP)`；未列出的工具显示原名。实际工具名到显示名的映射在实现任务单中按 `tools/` 的注册名逐项列出。
- 结果行：首行前缀 `  ⎿  `，续行缩进 5 格。全屏会话区默认保留调用行，工具结果只预览一行，按当前可用列宽截断，超宽或还有下文时以 `…` 收尾。双击预览仅展开该条，在详情任意行再次双击收起。Ctrl+O 独立查看完整记录，不改变局部展开状态。经典渲染器及 `!` 手动命令默认最多显示 3 行，其余折叠为 `     … +N lines (ctrl+o to expand)`（`inactive` 色）。按工具摘要：
  - 读取：`Read N lines`（不显示内容）
  - 写入：`Wrote N lines to <路径>`，下方显示前 10 行内容
  - 编辑：`Updated <路径> with N additions and M removals`，下方显示 diff（§4.7）
  - 搜索：`Found N files` 或 `Found N lines`
  - 命令：输出原文；无输出时 `Done`
  - 失败：`Error: <信息>`（`error` 色）
- 连续的读取、搜索、列目录与命令调用折叠为一行摘要（缩进两格，`inactive` 色，数字粗体），例如 `  Thought for 1s, read 2 files, searched for 1 pattern, listed 1 directory, ran 1 shell command`；只有思考时为 `  Thought for 1s (ctrl+o to expand)`。Ctrl+O 展开为上述逐条形式。全屏下该行随调用增加原地更新；经典渲染器在该组结束时输出。写入、编辑、任务、MCP 与失败的调用按上述各条单独显示。
- 同一服务器连续多次 MCP 调用折叠为一行 `Called <服务器> N times`，Ctrl+O 展开。

### 4.7 diff、任务列表与计划

- diff：每行为 `<行号> <+|-|空格> <内容>`，行号右对齐；增删行整行用 `diffAdded` / `diffRemoved` 背景，行内改动片段用 `diffAddedWord` / `diffRemovedWord` 背景；每个改动块前后各保留 3 行上下文，块之间以 `...` 分隔。被拒绝的编辑同样显示 diff，颜色降为 `inactive`。
- 任务列表（待办工具调用后与 Ctrl+T）：调用行 `● Update Todos`，结果每项一行：待办 `☐ 内容`，进行中 `☐ 内容`（粗体），完成 `☒ 内容`（`inactive` 色、删除线）。Ctrl+T 面板最多显示 5 项，超出时末行 `… +N more`。
- 计划待批准：`planMode` 色圆角边框框住计划正文（Markdown），框下 `Would you like to proceed?` 与选项 `❯ 1. Yes, and auto-accept edits`、`2. Yes, manually approve edits`、`3. No, keep planning`；选择 1 批准并切换到 `acceptEdits`，2 批准并保持 `default`，3 拒绝（等同 `/deny`）后回到输入框。计划显示真实步骤与验证项；只有一段普通回复不算计划执行完成。

### 4.8 权限对话

- 替换输入框与其下方一行，不画四周边框。自上而下：占满宽度的 `─` 线（`permission` 色）；标题按工具为 `Bash command`、`Edit file`、`Create file`、`Read`、`Fetch`、`<服务器> - <工具> (MCP)` 或工具显示名（缩进一格，粗体，`permission` 色）；说明一行（`inactive` 色）；空行；命令（缩进一格）或文件路径与 diff（§4.7），上下各一条 `╌` 线（`subtle` 色）。
- 空行后问题行 ` Do you want to proceed?`，选项缩进一格，选中项 `❯ ` 与文字为 `suggestion` 色，序号为 `inactive` 色：
  - `1. Yes`
  - `2. Yes, and don't ask again this session`（只在支持会话授权时显示；目录授权为 `2. Yes, and always allow access to <目录> from this project`，选择后除本会话立即生效外还写入本机项目设置，以后在该项目启动终端时不再询问，见 [interfaces.md](interfaces.md) §12.2；编辑类工具为 `2. Yes, allow all edits during this session (shift+tab)`，选择后切换到 `acceptEdits`）
  - `3. No`
- 末尾空行后 ` tab to amend · esc to cancel`（`inactive` 色）。
- Tab 进入补充说明：选中 `Yes` 时变为可输入项 `Yes, and tell Box what to do next`，选中 `No` 时为 `No, and tell Box what to do differently`，页脚变为 `esc to cancel`；Enter 连同说明文字提交，说明随本次应答交给模型。
- 实际可见选项按显示顺序连续编号；条件项隐藏或增加持久规则项后，数字随列表变化。数字键直选，↑/↓ 与 Enter 选择，Esc 始终等同拒绝选项；拒绝本次调用后回到输入框等待用户输入。

- `Yes`/普通approve只授权当前请求所属这一次调用实际请求的路径与操作，不附送prompt级父目录或workspace_edit通配授权；同一调用为完成原生重试可累计精确批准，离开调用即释放，新的、嵌套或并行child调用不继承。ask已批准本调用不重复原生询问，能力、plan和目录上限仍有效。

- T02 的持久规则批准是独立的 `approve_rule` 选项，只在后端提供可安全保存的 suggested_rule 且 persist_rule_supported 为真时可用，文案说明将规则保存到本机项目设置。approve_rule只保存准确建议规则并让本次调用继续，不额外附送目录或粗prompt授权。原会话授权与切换 acceptEdits 的选项含义不变；显式 ask 不提供持久放行。

### 4.9 压缩、退出

- 压缩进行中由 §4.5 的指示器显示；摘要完成后输出一行 `  ⎿  Compacted (ctrl+o to see full summary)`（`inactive` 色），不输出 token 数。仅资源卸载时按 §5.4 显示实际卸载与零次摘要，不显示摘要链接。压缩失败按 §4.4 的错误格式。自动压缩回退到本地方案时提示没有生成新摘要，不显示旧摘要链接。手动整段 `/compact` 在现代交互终端显示压缩前后的上下文估算值与一行摘要预览，仅在本次确有摘要正文时显示 Ctrl+O 全文入口。若摘要不节省空间则提示未改变上下文、保留原文；使用日志回退时明确告知未生成新摘要，摘要请求截短时提示部分原文未被覆盖，原文仍在会话日志中。无头与兼容输入保持结构化输出。
- 退出时输出一行 `Resume this session with: box-agent --resume <会话 ID>`（`inactive` 色），不输出统计与告别语。

### 4.10 完整记录视图

- Ctrl+O 进入备用屏幕的全屏视图，空闲与运行中都可打开；关闭后回到原屏幕，已输出内容与输入草稿不变。
- 内容为本进程内本会话已显示过的记录（含恢复会话时重放的消息），按发生顺序排列并全部展开：用户消息、助手正文、思考全文、工具调用行与完整结果（含 diff、各次 MCP 调用）、`!` 命令输出、压缩摘要全文。每条助手消息上方一行 `HH:MM:SS · <模型名>`（`inactive` 色）。恢复会话时重放的消息没有原始时间，该行只显示模型名。子代理内部过程不展开。样式沿用 §4.4–§4.7。
- 打开时停在底部；运行中新内容追加到视图，位于底部时自动跟随。运行输出不写到视图上，关闭后按原顺序出现在主屏。
- 底部固定一行（`inactive` 色）：`Showing detailed transcript · Ctrl+O to toggle`。
- 按键：↑/↓、k/j 逐行；PageUp/PageDown、Ctrl+B/Ctrl+F、b/Space 整页；Ctrl+U/Ctrl+D 半页；g/G、Home/End 顶部与底部；Ctrl+O、q、Esc、Ctrl+C 关闭（关闭视图不中断运行）。
- 视图打开时出现权限请求或计划批准，先关闭视图再显示对话。
- `/tool-details` 与详细输出设置的行为不变。
- 视图内 `/` 搜索，`n` / `N` 跳到下一处与上一处；`{` / `}` 跳到上一条与下一条用户消息；`[` 把展开后的完整会话写入终端原生回滚区；`v` 写入临时文件并用 `$VISUAL` / `$EDITOR` 打开。

### 4.11 全屏渲染

- 现代输入的交互终端默认使用备用屏全屏渲染。`tui` 设置（`fullscreen`、`default`）与 `/tui [fullscreen|default]` 切换渲染器，`/tui` 无参数时显示当前值；环境变量 `BOX_AGENT_DISABLE_ALTERNATE_SCREEN=1` 优先于设置，强制 `default`。非 TTY、`TERM=dumb`、兼容输入、无头与 ACP 不使用全屏。`default` 为经典渲染器（写入终端原生回滚区）；切到 `default` 时先把会话区已有内容写到主屏，再继续追加。本文其余各节两种渲染器共用。
- 布局：会话区从屏幕顶部起向下排布，内容不足时下方留空。底部自上而下为运行指示行、排队消息、任务列表、输入框、输入框下方一行，始终贴底；指示行与会话区之间空一行。菜单与快捷键面板按 §3；选择器、权限对话与面板替换输入框与下方一行。
- 提交输入（含空回车、连续回车和斜杠命令）时，保留上一帧完整画面直到下一次绘制，输入框不跳到会话区顶部。
- 滚动：滚轮每次 3 行，PageUp / PageDown 半屏，Ctrl+Home 到开头，Ctrl+End 到底部并恢复跟随。位于底部时新内容自动跟随；离开底部时会话区最后一行居中显示 `Jump to bottom (ctrl+end)`，期间有新消息时为 `<N> new messages (ctrl+end)`，点击该行回到底部。
- 会话内容超出视口时，最右侧显示竖向滚动条；滑块 `┃` 与欢迎区图标共用 `claude` 色，轨道 `│` 使用 `subtle` 色。滑块随折行与滚动位置更新，可拖动，拖至末端恢复跟随。
- 当顶部输出所属轮次的用户消息已完全滚出视口时，首行按 §4.4 的原消息样式显示该轮输入。换行合并为空格，超出一行按显示宽度以 `...` 结尾；悬停时整行底色变亮，单击跳到该轮用户消息原文首行并使其居顶。原文可见时不重复显示。置顶行不写入记录或复制内容；高度不足时优先保留正文和回到底部提示。
- 尺寸变化时会话区按新宽度重新排布，保持跟随状态。
- 鼠标：默认捕获。在会话区拖选，松开后复制到剪贴板并在输入框上方右对齐短暂显示 `Copied <N> characters`；双击折叠结果展开或收起，单击和拖选不切换；点击输入框定位光标，在输入框中左键拖选后单击右键复制选中文字，保留草稿、光标和选区；点击菜单与选项即选中。按住 Shift 使用终端原生选区。`BOX_AGENT_DISABLE_MOUSE=1` 关闭鼠标捕获。
- Ctrl+L 整屏重绘。启动外部编辑器、挂起进程或执行需要独占终端的操作时离开备用屏，返回后重绘。
- 退出时离开备用屏，主屏只输出 §4.9 的恢复命令行。

## 5. 会话与运行控制

### 5.1 主 Agent

- 内置 `original`（原版工作指令）、`clawcode`（别名 `claudecode`）、`codex`、`hybrid`；无显式选择、默认值或会话设置时用 `hybrid`。
- 自定义定义放在 `<home>/agents/` 或工作区 `.box-agent/agents/`（JSON、YAML 或带 YAML 前言的 Markdown），支持 `instructions`、`model`、`effort`、`permission_mode`、`tools`、`mcp_servers`、`skills`、`execution_profile`、`auto_compact`、`compact_threshold`、`extends`。项目级同名优先；内置名与别名不可覆盖，用 `extends` 派生。
- 工具、MCP 与 Skill 限制进入实际执行路径，包括显式 Skill 调用。恢复会话使用会话保存的定义快照。
- `--agent` 只作用于本次会话；`--default-agent` 保存用户默认，单独使用时离线保存后退出，与 `-p`、`--task` 联用时先保存再执行。

### 5.2 设置

- 优先级：本次命令行 → 恢复的会话 → 项目本机设置 → 项目设置 → 新用户设置 → 旧用户设置 → 主 Agent 默认值 → 内置默认值。存放位置与键见 [data-model.md](data-model.md) §3.1。
- `settings show|get|set KEY VALUE [--project|--local]`（交互 `/settings`，别名 `/config`）。无范围参数时写用户设置；`--project` 与 `--local` 互斥，只用于 set。show/get 保持展示当前有效终端值。项目和本机范围均不能保存 `full` 权限，也不能通过 Agent 默认权限间接启用。`set model null` 清除该范围的模型覆盖后按优先级重新解析，并以同一会话 ID 重开；`null` 与空字符串含义不同。
- `config` 子命令管理服务商 YAML；`settings` 管理终端偏好。`settings`、`agents`、`sessions`、`skills`、`plugins`、`init` 无需凭据即可使用。

### 5.3 模型、effort、权限、计划与执行策略

- `/model`（别名 `/providers`）：当前路由是托管小浣熊网关（Office 登录）时，每次打开都请求 `GET <api_base>/model_catalog`，列出 `chat` 类别中允许选择的模型，每个一行（`<正式名称> (倍率) - <模型 ID>`，分隔符和内部 ID 用 `inactive` 色；没有独立名称时只显示模型 ID 与可获取的倍率；无倍率时省略括号及其内容），不混入本机档案里的历史模型；未被禁用的当前模型不在目录时单独排在最前。目录中的模型即使本机档案没有也能切换，effort 档位取目录给出的值。请求失败时显示错误原因，不退回本机列表；`/model ID` 仍可直接使用。参数补全用本次会话最近一次取到的目录，未取过时不补全模型 ID。其他服务商仍列出配置与模型档案中的模型。选择器按正式名称（无名称时按 ID）归拢同系列模型，系列和系列内的版本均按首次出现顺序排列，同版本基础款在前、不同变体保留原顺序。不改变参数补全顺序。`/model ID [REVISION]` 或 `--model`、`--model-profile` 选择路由。同名模型保留所选档案；没有目录声明时不编造可用列表。`--model-profile` 不存在或与 `--model` 不匹配时，在 API 校验与任务请求前报错。
- `/effort`（别名 `/reasoning`）只列当前模型实际可控的选项；仅在官方网关使用本机共享 Office 登录时，`/model`、`/effort` 与 `--effort` 用 `low`、`medium`、`high`、`xhigh`、`max` 分别对应 `level_1` 到 `level_5`，按目录实际支持的等级展示，不按下标补齐；兼容原始等级名，其他路由映射不变。切换到不支持原 effort 的模型时清除旧值并显示实际结果；交互启动时明确传入不支持的 `--effort` 报错，无头模式的提示与回落见 interfaces.md §3。
- 权限模式：`default` 沿用工作区权限与审批，交互终端中文件工具（`write_file`、`append_file`、`edit_file`、`staged_file_write`）对工作区内文件的创建与编辑也先经权限对话确认（§4.8，附 diff）；shell 命令的写入不属于编辑确认，按命令权限判定（危险命令与工作区外路径需审批）；`acceptEdits` 自动批准工作区内的文件创建与编辑，命令、网络与工作区外的写入仍按 `default` 审批；无头模式与 ACP 中 `acceptEdits` 与 `default` 相同，工作区内编辑不需确认；`full` 启用完全文件与命令权限；`plan` 先发布结构化计划，停在批准点。会话内用 Shift+Tab 循环切换（§3.1）。`/permissions default full` 同时切换当前会话并保存用户默认。切换权限同步文件工具、输入校验与 GUI 工作进程。
- `/permissions rules list|reload|approve ID|revoke ID` 管理共享规则快照；项目放行必须批准当前配置指纹。磁盘编辑不自动改变当前授权，错误与待批准项可查看。变更只在空闲执行，当前权限对话的 approve_rule 应答除外。
- `/plan` 读取计划，`/plan on|off` 控制计划批准，`/approve` 以原生请求与计划 ID 继续，`/deny` 拒绝。无头计划批准分两次调用：首次返回退出码 2 与 `pending_plan_approval`，第二次 `--resume SESSION_ID --approve-plan`；没有待批准计划时不伪造批准。
- `--execution-profile fast|standard|deep` 与 effort 无关：`fast` 限制可选研究 Skill，`standard` 恢复，`deep` 增加深入调查与验证的工作策略；`/fast` 在 `fast` 与 `standard` 间切换。

### 5.4 上下文与会话

- `/context`（`all`、`auto on|off`、`threshold`、`budget`）、`/autocompact`、`/compact [重点说明]`（别名 `/summary`）、`/budget`、`/tokens`、`/usage`、`/cost`、`/cache`。关闭自动压缩后超出安全预算时明确阻止请求，不静默截断。手动压缩保留固定系统内容、工具调用配对、Goal、Plan、Todo、最新用户消息与当前 Agent 策略。token 预算不扩大模型声明的上下文窗口。用量只显示服务商实际报告的数据。终端自动压缩不先改写已经提交的工具结果；手动压缩仍按所选来源生成摘要。资源卸载与后台空读限制保留原始可取回内容，细则见interfaces§19。 仅卸载正文的压缩事件显示实际卸载及0次摘要，不显示不存在的完整摘要链接。
- 恢复：`--continue`、`--resume [ID 或唯一前缀]`、`/resume`、`/continue`；交互式恢复其他会话（含 `/session use`）时仅重放一次目标会话历史和已记录的完成行，同一会话内重开配置不重复重放。未知或不唯一的前缀报错；恢复时传入不匹配的工作区报错。`--session-id ID` 显式新建。
- `/session new|use|rename|fork|rewind|export`、`/rename`、`/branch [NEW_ID]`、`/rewind [TURNS]`、`/export FILE [markdown|json]`。切换先关闭旧会话再打开新会话，沿用当前权限模式（切换工作区相同）；`/rewind [TURNS]`默认只回退会话记录与Agent状态。新增`/rewind list`与`/rewind code|conversation|both [TURNS]`，交互终端自动捕获本程序文件工具的工作区写入，返回覆盖范围、冲突与恢复状态；shell/外部程序写入不声称可恢复，外部修改冲突不得覆盖。交互终端中无参数的 `/rewind` 打开回退菜单（§5.7）；命令与接口见interfaces§18。交互终端中无参数的 `/export` 打开选择器 `Export conversation`：`Copy to clipboard  Copy the conversation to your system clipboard`（输出 `  ⎿  Conversation copied to clipboard`）与 `Save to file  Save the conversation to a file in the current directory`。
- `/clear(new)` 显示为单条命令，输入 `/clear` 或 `/new` 均新建独立会话，旧会话仍可用 `/resume` 恢复。新会话沿用工作区、Agent 快照、模型、effort 和 Python 沙箱，不继承历史、会话积分、缓存统计或临时授权；账户余额仍按当前账号显示。现代终端清掉可滚动记录和 Ctrl+O 详情，保留欢迎区并只回显本次命令。`/clear_all` 仍在原会话内清空对话并关闭 Python 沙箱，保留固定系统内容并恢复当前 Agent 快照。
- `/workspace PATH` 在目标目录建立新会话并重新解析该项目的设置，旧会话保留。
- 回收：`/session exists|delete|trash|restore|purge ID`，离线为 `box-agent sessions …`。当前会话或被其他进程写入中的会话不能删除；恢复冲突时不覆盖；`purge` 交互中显示标题、ID、轮数并等待确认，离线须加 `--yes`。回收副本存在时同 ID 须先恢复。
- 同会话同目录的重开（Hook、Skill、插件、配置变更引起）保留已接受的队列、待发附件、未提交草稿与重试缓存，队列按原顺序消费一次；这些待发状态只在当前进程内交接。显式新建、分叉、恢复其他会话或切换工作区时清空，并显示清空的数量。

### 5.5 面板与选择器命令

以下面板与选择器只在交互终端出现；重定向与非交互环境保持文本输出，带子命令参数的写法（`/config get|set|show`、`/theme <名称>`、`/session …`、`/effort <值>`、`/resume ID`）行为不变。版式用 §3.1 的选择器与标签面板。

- 设置面板：标题 `Settings`，标签 `Status`、`Config`、`Usage`、`Stats`。`/status` 打开 Status，`/config`（`/settings`）打开 Config，`/usage`、`/cost` 打开 Usage，`/stats` 打开 Stats。
  - Stats（只读）：当前工作目录会话日志的汇总——会话数、消息数、按模型的输入与输出 token、活跃天数与最近 7 天每日 token；没有数据时显示 `No stats yet`。
  - Status（只读）：版本、会话 ID、工作目录、主 Agent、模型、effort、权限模式、工具数、MCP 服务器及连接状态、生效的设置文件。
  - Config：每项一行；可直接调整的离散值显示 `◂ 当前值 ▸`，←/→ 循环修改，Tab/Shift+Tab 切换标签。Enter 或 Space 快捷切换布尔开关、打开枚举选择器或原有编辑器；模型沿用专用选择器。返回列表保留原选中项和视口。焦点移动到当前可视列表的 3/4（向上从底部计）后，继续移动时同步滚动。Esc 取消当前编辑，不撤销已保存的改动。一般设置按用户层保存并立即生效，以下例外会单独提示。
  - **本次权限模式**只切换当前会话；**默认权限模式**保存用户级 `permission_mode`，下次启动时使用，不切换当前会话；同一进程内的 /new 和 /clear 仍保留现有受限模式。选择“恢复继承”并确认可移除用户覆盖，旧用户层仍按原规则参与加载。选择绕过审批的 `full` 必须再次确认，默认取消。显示“继承”表示用户层没有覆盖；项目设置、恢复的会话、命令行显式值仍按原优先级处理。
  - **自动压缩阈值**输入大于 0 且不超过 1 的小数；**上下文 Token 预算**输入正整数。两者均可留空恢复默认。**终端显示模式**切换 `fullscreen` / `default`。**模型配置版本**与当前模型一起校验并保存，不修改其他层的模型。
  - **自定义状态行**可添加、替换命令、调整缩进或删除。命令输入不回显，也不会写入会话历史；仅保存可信命令，确认后从新会话开始生效。
  - **高级设置**按工具、MCP、工具预算、任务与并发、模型服务、轻量模型、图像生成、记忆、外部记忆及扩展分组。可输入中文名称或配置键搜索；例如输入 `max_parallel_tools` 调整工具并发。选中后编辑，二次确认保存到当前启动使用的 YAML，重启生效。启动参数 `--config` 指定的文件优先，不会另写默认文件。更改服务地址要重新指定凭据，不会把旧密钥或请求模板带到新地址；首次配置轻量模型请先设接口地址。JSON 字段按整体替换，命令及密钥类内容隐藏输入。
  - 高级设置不修改桌面宿主注入参数、ACP/SDK 专用权限或弃用字段。旧 YAML 的 Todo 限制不能从面板解除。按模型的窗口、项目规则和 MCP 服务器仍分别在 `/autocompact`、`/permissions`、`/hooks`、`/mcp` 管理。
  - `/config` → `启用增强日志`（默认开启）：在原会话日志中额外记录每次模型响应的用量，可用 `/config set enable_enhanced_logging false` 关闭。下轮生效；不改变原有消息、轮末统计或系统提示词。
  - `/config` → `减少测试任务`（默认关闭）：也可用 `/config set reduce_test_tasks true` 开启。有效值改变后在当前会话重载内置提示词。开启时要求开发后优先检查整体结构和关键流程，避免重复验证细节，仍须遵守用户与项目明确要求的测试。关闭时不追加指引。不禁用任何工具或测试命令。
  - `/config` → `启用Todo工具`（默认关闭）：打开后允许模型读取和更新待办。也可用 `/config set enable_todo true` 或 `box-agent settings set enable_todo true`。面板关闭时在原会话重载工具；不清空历史待办，不影响计划和后台任务。原配置 `tools.enable_todo: false` 仍限制启用。
  - `/config` → `启用Raccoon自动路由模型(低性价比)`（默认关闭）：小浣熊官方网关的模型正式名或内部 ID 包含 `Raccoon`（忽略大小写）时，只有开启才在模型选择器和补全中出现，直接选择和无头调用遵循同一规则。可用 `/config set enable_raccoon_auto_route true` 开启。关闭不覆盖已选模型；当前模型被禁用时仍可进入交互界面，须先换模型或重新开启才能继续请求。无可信目录默认项时不使用空模型发起请求。手动压缩与自动压缩遵循同一限制；切换后不再用已禁用的旧模型生成摘要。
  - `/config` → `启用默认effort`（默认关闭）：开启后，`/model` 的档位轨道、`/effort` 和设置中的档位列表才显示 `Provider default`。也可用 `/config set enable_default_effort true` 开启。关闭不改变已保存或生效的档位，仍可输入 `/effort default` 恢复默认。`Provider default` 按当前模型实际可用的思考等级取中间档（偶数取较高一档，不含关闭项），切换模型或档案后重新计算，不把解析出的等级保存为固定偏好。没有可用等级时交给服务商决定。Config 中的 effort 复用 `/effort` 选择器，Enter 保存，s 仅本会话，Esc 取消。没有匹配的已选档位时，预选对应模型的实际中间档（仅可关闭时选 `off`），直接确认即提交所示档位；手动选择可见的 `Provider default` 仍使用动态默认。
  - `/config` → `摘要模型`：`跟随主会话`（默认）复用当前模型和实际思考档位，`本地摘要` 不调用摘要模型。也可用 `/config set summary_model session` 或 `/config set summary_model local`，保存后下次压缩生效。选择本地摘要不关闭正常模型对话或独立记忆设置。
  - `/config` → `Compact mode` 选择 `normal`（原策略）、`hybrid`（混合）、`claude` 或 `codex`（默认）。后两者为兼容策略，不启动外部 CLI。也可用 `/config set compact_mode normal` 恢复原策略、`/config get compact_mode` 查看；离线使用 `box-agent settings set compact_mode normal`。切换策略不改变自动压缩开关、阈值或 `/autocompact` 按模型保存的窗口。
  - 「启用保守压缩预留」默认关闭。普通终端及无头模式按当前有效窗口的 90% 自动压缩，200K、400K、600K 分别为 180K、360K、540K。打开后沿用旧的保守预算，例如 400K 窗口且最大输出至少 20K 时为 304K。可在设置面板切换，或使用 `/config set conservative_compaction_reserve true` 开启。
  - 当前回复和本批工具执行完后，在下一次实际请求前检查完整投影，包括同一轮的工具续跑。不在输出中途截断，不为空闲会话单独请求摘要。默认软线到达后，若候选裁头、失败兜底、没有收益或未通过验证且原请求仍可发送，则保留原历史并暂停重复尝试；真正超限仍走受控压缩或明确报错。
  - 显式 `compact_threshold` 保留原有自定义阈值语义；要使用默认 90% 请将该项恢复默认。没有有效窗口、输出上限或客户端不支持逐次限制输出时仍采用原预算，`/status` 说明原因。关闭自动压缩不会触发自动摘要。
  - 不设额外百分比硬线。发请求时使用模型/服务商实际窗口、组包余量以及已配置输入预算等真实限制，确需调整单次输出上限时明确提示；低占用保留完整输出。手动压缩、摘要模型独立窗口、附件字节上限、SDK 与 ACP 不变。
  - Usage（只读）：本会话累计与最近一次响应的输入、输出、缓存读取 token，只用服务商实际报告的数据；不估算金额。
- `/theme`：选择器列出 `auto`、`dark`、`light`、`plain`，当前项标 `✔`；Enter 应用并保存，Esc 保持原主题。
- `/context`：在会话中回显命令及 `⎿  Context usage`。左侧 10×10 色块网格（已用 `⛁`、空闲 `⛶`、末尾自动压缩预留 `⛝`），右侧依次为模型显示名、原始 ID、`已用/窗口 tokens (占比)`、空行、`Estimated tokens by category` 和同色图例。系统提示、系统工具、MCP 工具、MCP 服务指令、自定义 Agent、记忆文件、Skill、消息按实际请求投影估算，拆分不重复计算；预留和空闲不为负。下方列出当前压缩窗口、可用 MCP 工具/Agent/记忆文件/Skill 的数量；`/context all` 展开名称。窄终端图例排在网格下方。
- `/autocompact`：输入区替换为 `Auto-compact window` 选择器。模型名和当前值、说明、`Window:` 选中值、带 ▲ 的水平轨道、标签与按键提示依次排列。←/→ 移动，Enter 仅保存本模型的窗口，Esc 取消。`auto` 恢复自动取值（400k 与模型容量取小者；例如 `Window: auto (400k)`）；其余每 100k 一档，以实际模型容量封顶，不足一档仍可选。紧凑终端优先保留当前值、轨道、操作提示。
- Ctrl+R 历史搜索：输入框下方显示 `reverse-i-search: <查询>`，当前匹配显示在输入框中；再按 Ctrl+R 找更早的匹配；Tab 或 Esc 接受并继续编辑，Enter 接受并提交，Ctrl+C 或查询为空时按 Backspace 取消并恢复原草稿；无匹配时该行显示 `no matching history: <查询>`，Enter 不提交；查询为空时 Enter 提交输入框现有内容。只匹配历史记录，不匹配当前草稿。
- `/model` 的积分倍率：从同一次目录响应读取 `billing_multiplier`（原倍率）和 `billing_effective_multiplier`（实际倍率），模型名右侧加一个空格和括号，如 `模型名 (0.15x) - 模型 ID`。仅在 `billing_discounts` 有已激活且在有效期内的限时优惠时，显示 `模型名 (1x → 0.6x) - 模型 ID`，原倍率同 ID 的 `inactive` 色并加删除线，实际倍率用 `model-sale`；限免为 `0x`。终端原生删除线随数字前景色显示；彩色界面整行放得下时，用模型名同色的粗短线补强删除线两端（`╺1x╸ → 0.6x`）。无色或兼容输入保留箭头；窄屏优先保留名称、实际倍率和当前标记。无可用倍率时省略括号，不从活动折扣系数推算，也不影响筛选、切换和模型请求。
- `/model` 选择器：打开时选中当前模型，当前项标 `✔`；←/→ 使用高亮行所属模型与档案的实际档位名称和范围，与 `/effort` 一致，提交时传档位 ID；切换行时不继承其他模型的档位，同一会话在选择器中切回原模型恢复其仍有效的档位，Enter 仍只保存最后确认的模型与档位，无可调档位时隐藏调节行。超出可见高度时，在列表右侧绘制随筛选结果、窗口高度和滚动位置变化的竖向滚动条。底部提示 `↑/↓ to select · ←/→ effort · Enter to save as default · s for this session only · Esc to cancel`。
- 现代输入的交互终端中，`/model`、`/effort`（选择器或带参数）切换后只输出一行，不输出结构化结果：`Set model to <模型 ID>`、`Set effort level to <档位>`；经选择器保存为默认时追加 ` and saved as your default for new sessions`，仅本会话时追加 ` for this session only`。无头与兼容输入不变。
- `/model` 与 `/effort` 共用水平分段轨道，两端是方向箭头，节点下方为实际档位名称。档位名称与下方的模型列表或按键提示之间空一行。已过节点 `●`、当前焦点 `◉`、后续节点 `○`，窄屏优先保留焦点及相邻档位。高亮 `low`、`medium`、`high`、`xhigh` 分别为橙黄、薄荷绿、蓝、紫。`xhigh` 每 0.1 秒从左到右逐个字母提亮为亮紫色，扫过后暂停 0.5 秒再循环；`max` 依次取上述四色加红色，每 0.15 秒向左轮换一色，从前三色起。只在选中相应档位时播放，无色模式不播放。
- `/effort`（无参数）：←/→ 移动，当前值标 `✔`；`Enter` 保存为默认，`s` 只用于本会话，Esc 取消。保存的默认档位不被启动时的模型支持时，回落为模型默认并提示一行，不改写已保存的默认；命令行显式传入不支持的 `--effort` 照旧报错。
- `/resume`（无参数）：选择器每项两行：标题（用户命名，否则首条提示摘要）；`<相对时间> · <消息数> messages`（`inactive` 色）。默认只列当前工作目录的会话，Ctrl+A 在当前目录与全部项目间切换；输入任意可打印字符（Space 除外）进入搜索，匹配标题与用户消息正文；Space 打开只读预览（该会话最近的用户与助手消息），Esc 返回列表；Ctrl+R 重命名选中会话；Enter 恢复，Esc 关闭。底部提示 `↑/↓ to select · Enter to resume · Space to preview · Ctrl+R to rename · Ctrl+A all projects · type to search · Esc to cancel`。列出与搜索覆盖范围内的全部会话，不设条数上限。标题 `Resume session`；有搜索词时显示 `Filter: <查询>`，重命名时显示 `Rename: <文本>`；无结果显示 `No matching options`；预览按行显示，每条以 `user:` 或 `assistant:` 开头。
- `/help`：标签面板，标题 `Box Agent <版本>`，各页只读。
  - `general`：`Box Agent understands your codebase, makes edits with your permission, and executes commands — right from your terminal.`，下接 `Shortcuts`，内容与 §4.3 的 `?` 面板一致。
  - `commands`：`COMMANDS` 中的每个命令一项，列名称与说明。
  - `custom-commands`：可用 `/<名称>` 调用的 Skill，列名称与说明；没有时不显示该标签。
- `/todos`：只读面板 `Todos`，按 §4.7 的状态符号列出全部任务项，不截断；没有任务项时显示 `No todos currently tracked`。`/tasks` 无参数时打开后台任务面板（§5.7）。

### 5.6 管理面板与状态行

下列面板沿用 §5.5 的规则：只在交互终端出现，非交互与兼容输入环境保持文本输出，带子命令参数的写法行为不变；版式用 §3.1 的选择器与标签面板。面板中的动作经宿主服务执行，与对应子命令同一路径；失败时显示一行错误原因并停留在面板。Enter 进入详情或执行动作，Esc 返回上一层，在第一层关闭面板。

- `/mcp`（无参数）：标题 `MCP servers`，按 `User`、`Project` 分组，每项 `<名称> · <状态>`，状态为 `✔ connected`、`✘ failed`、`○ disabled`，其余取服务给出的状态词。详情列状态、传输方式、工具数与错误；动作 `View tools`（仅已连接）、`Reconnect`、`Enable` 或 `Disable`（项目项的 `Enable` 即批准当前指纹）。没有服务器时显示 `No MCP servers configured`。
- `/agents`（无参数）：标题 `Agents`，按 `Project`、`User`、`Built-in` 分组，每项 `<名称> · <模型或 inherit>`，当前项标 `✔`。详情列说明、模型、effort、权限模式、工具与来源；动作 `Use in this session`（同 `/agent <名称>`）、`Set as default`（同 `/agents default <名称>`），`Project` 与 `User` 组另有 `Delete`（确认后删除定义文件）。
- `/permissions`（无参数）：标题 `Permissions`，标签 `Recently blocked`、`Allow`、`Ask`、`Deny`、`Workspace`，打开时停在 `Allow`。权限模式用 Shift+Tab 或 `/permissions <模式>` 切换，面板内不列。`Recently blocked` 列本进程内被拒绝的调用（含子代理与不显示的调用；`<工具>(<主参数>)`，最近的在前），没有时显示 `No recent denials`。`Allow`、`Ask`、`Deny` 页首行说明分别为 `Box Agent won't ask before using allowed tools.`、`Box Agent will ask before using these tools.`、`Box Agent will always reject requests to use these tools.`；第一项 `Add a new rule…`（输入规则文本后选择保存范围：本机项目、项目、用户），其后每项 `<规则> · <范围>`，待批准项附 `pending approval`；详情列来源路径、范围与批准状态，动作 `Delete`，项目与本机来源的 `allow` 规则另有 `Approve` 或 `Revoke`（`ask`、`deny` 规则直接生效，无需批准）。`Workspace` 页列工作区与附加目录，第一项 `Add directory…`（同 `/add-dir`）；本机项目设置保存的目录项附 `local settings`，动作 `Delete`（同时撤销本会话授权），未经批准的项另附 `pending approval` 并有 `Approve`。按键提示 `↑/↓ to navigate · enter to select · / to search · ←/→ to switch · esc to cancel`；配置诊断逐行列在页首。
- `/hooks`（无参数）：标题 `Hooks`。命令 Hook 按事件名分组，每项 `<matcher 或 *> · <命令>`，过长截断，待批准项附 `pending approval`；详情列事件、matcher、完整命令、超时、范围与来源，动作 `Delete`，项目与本机来源另有 `Approve` 或 `Revoke`。已配置的 Python Hook 列在 `Python hooks` 组，只读。都没有时显示 `no hooks yet`。列表按键提示 `enter to view · esc to close`。
- `/memory`（无参数）：标题 `Memory`，列出分层项目指令来源，用户级项为 `User instructions · Saved in <路径>`，项目级项为 `Project instructions · Checked in at <路径>`，其余为 `<范围> · <路径>`；不可编辑项附 `read-only`。列表按键提示 `↑/↓ to navigate · enter to select · esc to close`。详情动作 `View`（只读查看正文）与 `Edit`（仅可编辑项）：以 `VISUAL`、`EDITOR` 指定的编辑器打开正文副本（两者都未设置时 Windows 用记事本，其他系统用 `vi`），编辑器退出后按打开时的修订写回；修订冲突时报错且不覆盖。没有来源时显示 `No memory files`。
- 状态行：用户设置 `statusLine`（[data-model.md](data-model.md) §3.1）指定的命令，其标准输出显示在输入框下方、底部提示行之上的独立行，支持多行与 ANSI 颜色，`padding` 为左侧缩进列数。会话开始、每条助手消息、压缩完成、权限模式切换后刷新，300ms 内的多次触发合并；新触发到来时取消仍在运行的命令。命令以非 0 退出、无输出或超过 10 秒时状态行清空，不提示错误。配置了状态行时不显示 `? for shortcuts` 提示。只在现代输入的交互终端运行。stdin 字段见 [interfaces.md](interfaces.md)。

### 5.7 回退、后台任务与输入扩展

下列界面只在现代输入的交互终端出现；非交互与兼容输入环境行为不变。

- 回退菜单（Esc Esc 或无参数 `/rewind`）：第一屏标题 `Rewind`，下一行 `Restore the code and/or conversation to the point before…`，按时间顺序列出本会话的用户提示（首行，按宽度截断），该提示之后有已记录的文件改动时第二行列出改动摘要；末项 `(current)` 且初始选中，选它即关闭。按键提示 `↑/↓ to navigate · enter to continue · esc to cancel`。
  - 第二屏：`Restore to the point before you sent this message:`，下接 `│ <提示首行>`、`The conversation goes back to before this message.` 与代码改动说明；编号选项 `Restore code and conversation`、`Restore conversation`、`Restore code`、`Summarize from here`、`Summarize up to here`、`Never mind`，含代码恢复的两项只在有文件改动时出现；有代码项时下方显示 `⚠ Shell and external changes are not undone.`；按键提示 `enter to confirm · esc to go back`。
  - `Summarize from here` 把所选提示及之后的对话压缩为摘要，保留此前内容，该提示原文放回输入框；`Summarize up to here` 把所选提示之前的对话压缩为摘要，保留所选提示及之后内容。两项都不改工作区文件；所选提示已不在当前上下文（已被压缩）时不显示这两项。
  - 选择恢复类选项执行后回到该提示发出之前；恢复了会话时该提示原文放回输入框。代码恢复有冲突或失败时显示状态与文件，不覆盖。没有可回退的提示时显示 `Nothing to rewind to yet.`。
- `/tasks`（无参数）：标题 `Background`，下接 `<N> shell`（复数 `shells`），列出本会话模型启动的后台 shell，每项 `● <命令首行>   <状态>`，状态为 `running`、`completed`、`failed`、`terminated`、`error`；按键提示 `↑/↓ to navigate · x to stop · enter to view · esc to close`。详情页以命令为标题，列 `Status:`、`Runtime:`、`Command:`，`Output` 下为最近 20 行输出，无输出时 `No output yet`；按键提示 `← to go back · x to stop · enter/space to close · esc to close`。`x` 只停止运行中的项，停止后该项从列表移除。没有项时显示 `No tasks currently running`。`/todos` 打开 Todos 面板；`/tasks add|done|set|list|show` 行为不变。
- 前台命令转后台：运行中有前台 `bash` 命令时按 Ctrl+B 将它转为后台 shell，运行不中断、工具立即返回，之后在 `/tasks` 中查看；子代理的命令不可转换，没有可转换的命令时无效果。空闲时 Ctrl+B 仍是光标左移；记录视图中的 Ctrl+B 是翻页（§4.10）。
- 外部编辑器（Ctrl+G 或 Ctrl+X Ctrl+E）：编辑当前输入，编辑器选择同 §5.6 `/memory` 的 `Edit`；编辑器以 0 退出后输入框替换为文件内容（去掉末尾换行），不自动提交；非 0 退出时保留原输入并提示一行。临时文件用后删除。
- vim 模式：用户设置 `editorMode`（默认 `normal`，可为 `vim`），在设置面板 `Config` 标签的 `Editor mode` 项切换，立即生效。`vim` 下输入框使用 vi 键位（NORMAL、INSERT、VISUAL），初始为 INSERT，INSERT 时底部提示行左侧显示 `-- INSERT --`。INSERT 中 Esc 只回到 NORMAL，NORMAL 中的 Esc、Esc Esc 按 §3.1 处理；Enter 在两种模式都提交。
- 图片粘贴（Alt+V；终端把 Ctrl+V 交给程序时同样生效。vim 模式下 Ctrl+V 只在 INSERT 且补全菜单未打开时粘贴，其他状态保留 vi 原生行为）：读取系统剪贴板图片，在光标处插入 `[Image #N]`，提交时图片随该消息发送；删除占位文本即移除该图片；每条消息最多 20 张。内置斜杠命令（`/steer` 除外）后面只跟图片占位时按不带参数执行；命令没有用到图片时，占位与图片放回输入框。剪贴板没有图片时显示 `No image found in clipboard`。用现有依赖 Pillow 读取（Linux 需系统有 `wl-paste` 或 `xclip`，缺少时提示）。
- 通知：用户设置 `preferredNotifChannel`（默认 `auto`，可为 `terminal_bell`、`iterm2`、`kitty`、`ghostty`、`notifications_disabled`），在 `Config` 标签的 `Local notifications` 项选择。回合结束或出现权限对话时，距最后一次按键超过 6 秒则通知一次。`auto` 根据连接到宿主的终端选择通知方式：iTerm2、Kitty、Ghostty 使用各自的桌面通知序列，Apple Terminal 使用响铃，其他终端不通知。这里判断的是终端客户端，不是 Box-Agent 的运行平台。
- 终端标题：空闲时为 `✳ <名称>`，回合开始即切为 `◐ <名称>`，每 0.5 秒交替显示 `◑` 和 `◐`；减少动效或无颜色时运行中固定为 `◐`。回合完成、取消或出错后恢复 `✳`。非交互终端与 `TERM=dumb` 不写标题。名称取会话名称，未命名时取首条提示首行（最多 40 列），还没有提示时为 `Box Agent`；不为生成标题请求模型；退出时清空。
- 首次信任对话：交互启动时工作区未被信任则先显示对话。版式为一条占满终端宽度的 `─` 横线，其下内容缩进一格、无外框、段落之间空一行，依次为 `Accessing workspace:`、工作区路径、`Quick safety check: Is this a project you created or one you trust? (Like your own code, a well-known open source project, or work from your team). If not, take a moment to review what's in this folder first.`、`Box Agent'll be able to read, edit, and execute files here.`，选项依次为 `No, exit`（初始选中，Esc 等同）、`Yes, I trust this folder`（选项不编号，选中前缀 `❯ `），按键提示 `enter to confirm · esc to cancel`。信任按 [data-model.md](data-model.md) §3.6 记录，子目录继承；在用户主目录启动时只对本次会话有效。对话只决定是否进入会话，不改变项目 Hook、权限规则与项目 MCP 的逐项批准。会话内经 `/workspace`、`/resume` 切换到未信任的工作区时，在读取目标目录的项目设置与项目代理之前显示同一对话，拒绝则保持原工作区。无头模式、管道输入与非交互终端不显示。

## 6. 斜杠命令与管理子命令

- 斜杠命令全集见 `cli_commands.py` 的 `COMMANDS`，按用途分为：会话状态（`/help`、`/todos`、`/status`、`/info`、`/version`、`/stats`、`/history`、`/log`、`/doctor`、`/keybindings`）；模型与 Agent（§5.1–5.3）；上下文与会话（§5.4）；扩展（下表）；项目工作流（§6.2）；运行控制（`/stop`、`/steer`、`/queue`、`/retry`、`/exit`、`/quit`）；沙箱（`/sandbox`、`/sandbox_status`）；记忆与目标（`/memory review`、`/goal`）。
- 管理子命令：`setup`、`config`、`doctor`、`log`、`goal`、`install-cua`、`init`、`agents`、`settings`、`sessions`、`plugins`、`skills`、`mcp`、`login`、`logout`、`auth`。离线与斜杠入口复用对应管理能力，参数按各入口解析：离线 `config` 管理 provider YAML，斜杠 `/config` 是 `/settings` 的别名；离线 `sessions` 对指定 ID 操作、`purge` 要求 `--yes`，交互入口可使用当前会话或选择器。

### 6.1 扩展

| 命令 | 行为 |
| --- | --- |
| `/mcp status\|list\|get NAME\|add NAME JSON\|remove NAME\|enable NAME\|disable NAME\|reconnect NAME`，`--scope user\|project` | scope默认user；项目配置为.mcp.json，enable批准当前指纹，disable撤销；连接仅作用于所属会话。离线mcp add/list/get/remove只保存/读取配置，不启动模型或服务器。JSON支持对象文本或@FILE |
| `/computer-use status\|enable\|disable\|start\|probe`（别名 `/cua`） | `plugins.cua.tool_interface` 仅支持 `driver`；`status` 区分 disabled、not_probed、ready、unavailable；其余做真实准备或探测 |
| `/skills list\|show\|reload\|install DIR\|uninstall NAME\|use NAME [TASK]`，`--scope user\|project` | 读取原生 Skill 目录；安装校验后复制，遵守内置名保留；`/NAME TASK` 等同 `use` |
| `/hooks list\|add MODULE.CLASS\|remove MODULE.CLASS\|reload` | 保留 Python Hook 管理：变更在当前运行结束后处理，保存失败时保留原会话；成功后关闭旧会话并同 ID 重开装配 |
| `/hooks commands list\|reload\|approve ID\|revoke ID` | 管理共享设置中的命令 Hook；项目及本机来源须批准当前指纹，变更只在空闲执行；不改变旧 Python Hook 命令 |
| `/plugins list\|show\|install SOURCE [--ref]\|enable\|disable\|update\|uninstall NAME`，`configure cua\|repl JSON` | 插件包生命周期（[interfaces.md](interfaces.md) §6）；本地目录为快照，Git 来源可更新；修改后先执行旧插件的 disposer 再同 ID 重开 |

- 保留 Box-Agent 原生插件与 Python Hook；命令 Hook 的设置格式与事件见 [interfaces.md](interfaces.md) §13，不加载其他产品的插件或市场包。
- 首个任务前完成预配置 MCP 的后台发现；切换主 Agent 时已连接的 MCP 工具按新限制保留或隐藏。

- `/memory instructions list|show ID|set ID FILE` 查看和编辑分层项目指令；文件正文按 UTF-8 读取，编辑使用当前修订并在冲突时报错。`/memory review` 保持原记忆审查行为；项目指令不能直接冒用原生 MEMORY.md 后端写入。

### 6.2 项目工作流

- `/init`（`box-agent init`）创建 `.box-agent/settings.json` 与 `AGENTS.md`，从项目已声明的脚本中列出检查命令，保留已有文件。
- `/tasks`（`add TEXT`、`done ID`、`set JSON`）使用 Todo 工具与持久日志；`/diff` 与只读 `/git` 显示实际仓库输出，只接受支持的只读参数组合，输出文件、外部diff/textconv及分支写操作报错；常规读取也不启动配置的外部diff。
- `/review`、`/security-review`、`/commit`、`/test`、`/lint`、`/build`、`/explain`、`/fix`、`/refactor`、`/docs`、`/pr`、`/issue` 以固定目标文本（`cli_commands.py` 的 `WORKFLOWS`）创建用户任务，经原生运行服务执行。`/pr`、`/issue` 只在工作区写 Markdown 草稿，不创建远端对象；`/commit` 不推送。
- 不调用模型的本地命令：`/teleport QUERY [--path] [--include] [--limit 1–200]`（ripgrep 搜索工作区，路径与内容结果各默认 20 条，截断明确显示）；`/debug-tool-call`（显示最近一次有效工具调用及按 ID 匹配的结果，缺结果显示 `missing`，缺状态回执显示 `recorded`，不重放工具）。

### 6.3 命令服务补齐

- `/add-dir [PATH ...]`（兼容 `/adddir`）：无参数列出当前会话附加目录；有参数时先校验全部目标存在且为目录，再规范化、去重并一起激活。文件工具、shell 沙箱与输入校验使用同一目录集合。运行中拒绝修改。同一会话 ID 重开或恢复保留这些目录并重新校验；不写用户或项目默认设置，显式新建或切换工作区不继承。
- `/copy`：把当前对话中最近一条可见助手正文复制到本机剪贴板，不含思考、工具输出或控制序列。只使用已有系统剪贴板程序，不自动安装依赖；无可复制正文、提供者不可用、超时、取消或非零退出均明确报告，不能显示复制成功。多行与 Unicode 保留原文。交互终端成功时输出 `  ⎿  Copied to clipboard (<N> characters, <M> lines)`，并把同一内容写入系统临时目录下 `box-agent/response.md`，下一行 `     Also written to <路径>`。
- `/terminal-setup`：调用终端能力诊断，返回检测到的终端、当前输入适配器的已有多行输入按键与是否需要宿主键绑定。legacy只把实际Ctrl+J换行标为应用绑定，不冒用现代输入的反斜杠+Enter/Alt+Enter绑定。当前后端不自动改写第三方终端配置，返回 `changed:false`；不能输出“已配置”。不提供改写第三方终端配置的界面。
- `/todos` 复用当前 `/tasks` 的 Todo 行为及参数。`/help`、Todo 与任务数据继续由宿主服务提供。
- 命令分派、帮助、补全共用名称与别名目录。既有别名仍可显式调用；联想与帮助使用规范名称，别名映射不再靠说明文字猜测。Office 登录、Python 沙箱、ACP 相关原生命令保留。

### 6.4 自定义命令与类型

- `/name [原始参数]` 调用用户/项目 commands 中的有效任务命令，项目同名优先；内置名称及别名始终优先；与Skill同名的含糊 `/NAME` 明确报冲突，显式 `/skills use NAME` 仍可用。五个前言字段、字面参数展开、模型及工具局部上限见 interfaces.md §16。列表提供description/argumentHint/source/revision。
- 输入可使用 `@server:resource` 或 `@"server:resource uri"` 引入已批准MCP普通资源，先准备全部内容再接受输入；失败不发送半条任务。Windows文件路径保持原义。已接受输入重放使用冻结内容。
- 子代理可按 agent_type 选择已有agents定义；字段适用范围与错误见 interfaces.md §17。它沿原sub_agent执行，不切换主Agent或父会话设置。

## 7. 无头模式

输出格式、结果字段与退出码见 [interfaces.md](interfaces.md) §3。本机 Office 共享登录的官方网关接受 `--model MiniMax-M4 --effort high` 这样的正式模型名称与档位组合；无须查找内部 ID 或原始等级。常用运行参数与交互设置使用同一生效路径：`--agent`、`--model`、`--model-profile`、`--effort`、`--permission-mode`、`--execution-profile`、`--auto-compact`/`--no-auto-compact`、`--compact-threshold`、`--token-budget`、`--attach`（可重复）、`--resume`、`--continue`、`--approve-plan`。

## 8. 输出文字规则

- 界面只显示状态、结果、错误与必要的操作选项；不写说明文字、教程、开发过程描述与营销用语。
- 错误给出原因与可执行的下一步（命令或设置项），不堆栈、不显示凭据。
- 文案、符号、颜色、动效与提示语与 Claude Code 一致；用户内容按原样显示。不添加 Claude Code 没有的装饰与提示。
- 颜色只用 [dev-ui.md](dev-ui.md) §1.2 规定的样式定义。

## 9. 验收方式

- 交互行为用伪终端实测（[dev-ui.md](dev-ui.md) §1.3）：POSIX 上用 PTY 进程测试，Windows 上用相同输入逻辑的 pipe-input 测试。
- 进程级测试用回环地址上的模拟 SSE 服务驱动真实 CLI；MCP 用本地 HTTP 与真实 stdio 服务。
- 相关测试：`tests/test_cli_*.py`、`tests/test_terminal_*.py`。
- 真实 Office 账户刷新、物理桌面的 Computer Use 需要对应环境，测试替身不代表已完成外部联调（[pending.md](pending.md)）。
