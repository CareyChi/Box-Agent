# 决策记录

主会话自行做出的设计与技术决策。每条写明决策、理由与影响范围；编号唯一，不复用。用户对主会话的行为要求不记在本文件。

| 编号 | 日期 | 决策 | 理由 | 影响 |
| --- | --- | --- | --- | --- |
| D01 | 2026-12-11 | 文档体系按 pikatok 的结构建立，不设需求文档；pikatok 的 `plugin-spec.md` 对应本项目的 [interfaces.md](interfaces.md)，`pricing.md`、`sources.md`、`price-notes.md` 无对应内容，不建 | 用户要求开发体感与 pikatok 相同且不要需求文档；本项目的对外契约是 ACP、无头输出、SDK 与扩展包格式 | 全部文档 |
| D02 | 2026-12-11 | `AGENTS.md`、`CLAUDE.md`、`docs/workflow.md`、`quota.md`、`trae.md`、`directives.md`、`.claude/` 与 `reference/` 只在本机，不入库；`docs/review/` 的审查记录入库 | 与 pikatok 一致；含额度、模型与本机工具信息，不放入公开仓库。审查记录按用户原始要求提交推送 | `.gitignore` |
| D03 | 2026-12-11 | 第五轮审查未修复的 T5-01、T5-02 重编为 [bugs.md](bugs.md) B01、B02，修复任务为 [dev-core.md](dev-core.md) L01、L02 | 旧审查文档已归档，不再作为依据；缺陷按现行格式登记 | L01、L02 |
| D04 | 2026-12-11 | 参考仓库的基线提交以 [dev-ui.md](dev-ui.md) X10 克隆时的最新提交为准，不沿用旧文档记录的基线 | 旧基线来自已归档文档，未经核实 | X10–X13 |
| D05 | 2026-12-11 | 对齐工作先做差距调研（X11、X12、X13），由主会话据此修订 [ui.md](ui.md) 并拆任务，再派实现；已知的斜杠命令联想菜单（U02）与 `@` 文件菜单（U03）可先行 | 用户反馈现有实现与 Claude Code 差距大，需要完整清单才能规划；联想菜单是用户点名的差距 | U、L、K、T 任务 |
| D06 | 2026-12-11 | 发行渠道：暂只提供源码安装（克隆后 `uv sync`，或 `uv tool install` 从本仓库 Git 地址安装），不建 Release、不发布包；终端对齐达到可用阶段后再定是否在本仓库发布 | PyPI 包名与上游 Release 归上游；对齐工作未完成，过早发布会固化未定的行为 | [dev-core.md](dev-core.md) §10 |
| D07 | 2026-12-11 | 四个只在拉取请求触发的平台工作流加上推送 `main` 的触发，保留原路径过滤（C03） | 本仓库直接在 `main` 工作，不加则这些检查永远不运行 | `.github/workflows/` |
| D08 | 2026-12-11 | 外部环境验证：每个开发阶段集成时做一次真实冒烟测试，只用用户本机已登录的 Office 凭据与默认模型（凭据只读，`BOX_AGENT_HOME` 指向临时目录），覆盖启动、登录状态、一轮对话与一次工具调用；付费服务商、生产 MCP 市场不测；Computer Use 只在相关任务时于 Windows x64 实测 | 默认登录就是 Office 小浣熊，必须有真实请求证明原生请求结构与认证可用；单次冒烟成本低 | 各阶段集成验收 |
| D09 | 2026-12-11 | 删除 `.understand-anything/` 知识图谱（C04），代码导航以源码检索为准 | 图谱基线旧、引用已归档文档，会误导读取子代理；重新生成需另装工具且很快再次过期 | 仓库、AGENTS.md |
| D10 | 2026-12-13 | 单元测试与 CI 不启动 Claude Code。界面对照用独立实例：单独的配置目录、不使用用户账户，接用户指定的第三方 API（用户授权，2026-12-13）；启动前配置好引导状态，任何步骤不得进入 claude.ai 登录 | 首次引导中选择默认项会触发 claude.ai 登录并打开授权页，可能被判定为异常登录而影响用户账户 | X11、U 任务与界面验收 |
| D11 | 2026-12-11 | 终端界面的符号、文案、颜色令牌与布局按 Claude Code 的可观察表现逐项写入 [ui.md](ui.md) §3、§4，作为实现与验收的唯一依据；官方文档未写明的取值由主会话按 Claude Code 的实际界面确定，用户对照发现差异时先改 ui.md；claw-code 只作实现参考，不照搬其品牌元素；Box-Agent 原有的状态栏（Agent、模型、effort 常驻显示）与 Alt+M/E/A 取消，改由 `/status` 与选择器查看 | claw-code 没有弹出菜单、输入框与底部栏，且带有自身品牌，不能直接作为样式依据；把取值写进文档才能逐项实现、测试与修正 | ui.md §3、§4，U01–U09 |
| D12 | 2026-12-11 | 交互终端的 `default` 模式在工作区内创建与编辑文件前先确认（附 diff），新增独立的 `acceptEdits` 模式自动批准这类编辑；该确认只由交互终端经运行设置开启，无头模式与 ACP 的行为不变。`!` shell 模式的输出以 `$ <命令>`、输出、`(exit code N)` 的纯文本写入用户消息，不使用 Claude Code 的内部标记 | 与 Claude Code 的编辑审批、Shift+Tab 模式循环与权限对话一致；ACP 宿主与无头脚本依赖现有的免确认行为，不改其契约；内部标记属于 Claude Code 的请求结构，不搬运 | ui.md §3.1、§5.3，L03、L04、T01 |
| D13 | 2026-12-12 | 无头 `-p TEXT` 与管道输入合并时，管道内容在前、TEXT 在后，以空行连接；给出 TEXT 时 stdin 3 秒内无数据则忽略（L08） | 与 interfaces.md §3 的“以空行连接”一致；避免脚本与后台环境中 stdin 保持打开而挂起（B03） | `cli.py` 无头路径 |
| D14 | 2026-12-12 | `--add-dir` 与 `--mcp-config` 作为会话级运行选项传入（`SessionOptions` 新字段），权限策略重建（含权限模式切换）时保留附加目录；MCP 参数来源以最高优先级接入现有来源解析，同名覆盖（L13） | 仅在 `cli.py` 追加配置会被 `set_permission_mode` 重建策略时清空；复用来源解析避免另写合并逻辑 | `session_context.py`、`session_assembly.py`、`agent_profiles.py`、`tools/mcp_*` |
| D15 | 2026-12-12 | `--allowedTools/--disallowedTools` 规则语法为 `Tool` 与 `Tool(specifier)`（Bash 前缀 `前缀:*`、路径 glob、`domain:`），解析与匹配为纯函数模块 `tools/tool_rules.py`，供后续权限规则（T02）复用；deny 优先，整工具 deny 从工具列表移除，allow 只免确认不绕过沙箱与 plan 限制（L12） | 与 Claude Code 的规则写法一致，匹配器与 CLI 解耦 | `tools/tool_rules.py`、`tools/engine/execution.py`、`session_assembly.py` |
| D16 | 2026-12-12 | `--append-system-prompt` 走主 Agent 配置档指令通道，不改三份内置提示词模板与固定能力提示；压缩、恢复、切换配置档后仍保留追加文本（L07） | 保持请求结构原样，默认路径的提示词快照不变 | `agent_profiles.py`、`cli.py` |
| D17 | 2026-12-12 | `prefers_reduced_motion` 只作为 `TerminalRenderer` 的构造参数，不读取环境变量或设置键 | 不新增文档之外的对外配置面（AGENTS.md「功能范围」） | `cli_renderer.py`、`cli.py` |
| D18 | 2026-12-12 | 输入层按键间隔：空闲连按两次 Ctrl+C 取 1.5 秒，连按两次 Esc 取 0.6 秒；单行超 800 字符的粘贴折叠显示为 `+1 lines`（U04） | ui.md 未规定取值，按 Claude Code 的实际手感取值 | `cli_input.py` |
| D19 | 2026-12-12 | 压缩摘要的 Ctrl+O 展开读取压缩锚点消息的 `summary_body`，不读取 `summary_path`（它不是磁盘文件路径） | 按实际字段含义取数，不改事件结构 | `cli.py` |
| D20 | 2026-12-12 | `BOX_AGENT_HOME` 不隔离 Office 登录文件（`auth_file`）是设计如此；plan 模式对问候与短确认不强制先出计划（`turn_policy.py` 的短非任务回复判定）是有意设计，只读保证由计划批准门禁加交互编辑确认承担 | AGENTS.md 规定 Office 登录凭据由 Office 管理，只读取与按原生流程刷新；短确认不应被计划流程打断 | bugs.md 不再记录 B13、B15 |
| D21 | 2026-12-12 | CLI 入口统一标准流编码：stdout/stderr 为管道或文件时用 UTF-8（严格），为终端时保留控制台编码并 `errors="replace"`；B04（中文参数乱码）在本机复现不出，以 `tests/test_cli_encoding.py` 固化中文参数到会话追踪的链路后从缺陷表移除 | 无头 JSON 输出要求 UTF-8（interfaces.md §3）；终端输出不应因编码抛异常 | `cli.py`、子进程类测试需显式 `encoding="utf-8"` 解码 |
| D22 | 2026-12-12 | 基线既有的 Windows 测试失败（B17、B18）与 M1 回归同批处理，不留到推送之后；按根因分组派修复任务，产品代码里的真实编码缺陷修产品，测试构造问题修测试，无法在 Windows 表达的行为以具体原因跳过 | R09 要求已知问题（含基线既有的测试失败）在推送之前解决；首次推送时我误按“只处理回归”收口，与 R09 不符，本条取代原先“不并入 M1”的取舍 | bugs.md B17、B18，tests/ 与相关产品代码 |
| D23 | 2026-12-12 | B17、B18 最后一批修复的取舍：① FFmpeg 契约不动产品（宿主为 FFmpeg 4.4），测试按本机 FFmpeg 是否接受 `-vsync` 做能力探测并带具体原因跳过；② 命令守卫按 BashTool 实际执行的 shell 解析（有内置 bash 走 POSIX，否则 PowerShell），只在 BashTool 调用点显式传入；③ 图像检查的 `source_path` 保留解析后的原始大小写，`normcase` 只用于比较；④ CRLF：不改 overlay 与同步脚本，测试写入用 LF 并在哈希比较前统一换行；⑤ 缺 `python-docx`、`openpyxl` 的用例用 `importorskip` 跳过，不在本机安装；⑥ 同文件里的符号链接权限用例就地按 WinError 1314 窄跳过 | ① 目标环境是宿主 FFmpeg 4.4，本机 9.0.2 只是开发环境版本；② 守卫解析语法与实际执行语法不一致会漏判，Windows 上已复现 `cp -t`、`install -t` 漏判；③ 展示给模型的路径不应被小写化；④⑤⑥ 属于 Windows 平台与环境因素 | `box_agent/tools/video_tool.py`、`safety.py`、`shell_inspection.py`、`bash_tool.py`、`image_inspection_tool.py` 与对应测试 |
| D24 | 2026-12-13 | 推送触发的 CI 合并为单一 `ci.yml`（C07）：一次推送只出现一条运行，作业并发；`changes` 作业按路径决定专项作业；`test` 矩阵取 Python 3.10 与 3.12 并跳过伪终端用例（该类用例只在 `terminal` 作业运行）；`native-suite` 只做编译与构建预检，不重复跑测试集；只改文档的提交不触发；同一分支的旧运行被取消 | 原先一次推送触发 4～5 个工作流、全量测试在 Linux 上重复运行 4 遍，单次 20 分钟以上，纯文档提交也跑全量测试；单个工作流内的作业并发才能共享取消与路径判断 | `.github/workflows/`、`general_review/ci/` |
| D25 | 2026-12-13 | `detect_dangerous_command` 在 Windows 宿主、`posix=True`（内置 Git Bash）时启用与 Linux/macOS 相同的字面可执行路径特例，不再因宿主是 Windows 而禁用 | 结果只由命令、工作区与 `posix` 参数决定，才能让同一用例在三个平台一致；`$TOOL` 解析为字面路径后仍按真实可执行文件检查（`rm` 等仍要求审批），只是不再因“动态命令”本身要求审批 | `tools/safety.py` |
| D26 | 2026-12-13 | 完整记录视图（U14）提前于 2c 批次与 U10 并行；底部提示行取 `Showing detailed transcript · Ctrl+O to toggle`，视图内按键取官方全屏渲染的滚动与退出键，不含搜索、写回滚动区与外部编辑器 | U14 与 U10 无文件重合；官方文档未给出提示行原文，该文案未经 Claude Code 实机对照 | `docs/ui.md` §4.10 |
| D27 | 2026-12-13 | M2 剩余面板与选择器：`/status`、`/config`、`/usage`、`/cost` 合为一个三标签设置面板；`/context` 只分系统提示词、工具定义、消息、压缩预留、空闲五类；用量不估算金额；历史搜索行、各提示行与 `/context` 图形符号按本项目拟定 | 官方文档未给出这些文案与版式，未经 Claude Code 实机对照；现有估算器分不出记忆与 Skill 占用，服务商不报价格 | `docs/ui.md` §5.5 |
| D28 | 2026-12-13 | `/help` 用 `general`、`commands`、`custom-commands` 只读标签面板；新增 `/todos` 面板，无参数 `/tasks` 打开同一面板，带子命令的 `/tasks` 不变；`/tasks` 的后台任务内容随 Ctrl+B 后台运行（4b）实现 | Box-Agent 尚无后台任务能力，现有 `/tasks` 管理的是任务项；版式与文案未经 Claude Code 实机对照 | `docs/ui.md` §5.5 |
| D29 | 2026-12-13 | `/resume` 选择器的标题、搜索行、重命名行、空态与预览前缀按本项目拟定；Ctrl+R 查询为空时 Enter 提交输入框现有内容 | 官方文档未给出这些文案；空查询提交与 shell 历史搜索一致 | `docs/ui.md` §5.5 |
| D30 | 2026-12-13 | 用量累计按会话 ID 在本进程内保留，切回原会话沿用原累计；子代理的模型调用计入会话总量，不改“最近一次响应”；`/context` 图例的占比基数取上下文上限与已用量中的较大值 | 累计属于会话而不是一次打开；已用超过上限时占比仍不超过 100% | `box_agent/cli.py`、`box_agent/cli_panels.py` |
| D31 | 2026-12-13 | 未命名会话在 `/session list` 与 `/resume` 中读取首条用户消息作标题 | 没有标题的会话只凭 ID 无法辨认；内容只在本机显示 | `box_agent/session_control.py` |
| D32 | 2026-12-13 | `/help` 的 `custom-commands` 只列用户可见的 Skill；隐藏的 Skill 仍可用 `/NAME` 调用 | 隐藏只控制是否列出，不改变可调用范围 | `box_agent/cli_help.py`、`box_agent/cli_commands.py` |
| D33 | 2026-12-13 | `/effort` 对没有可调档位的模型确认 `Provider default` 按用户的显式选择处理，保存默认时清除已保存的档位 | 用户在面板中确认的就是模型默认 | `box_agent/cli_commands.py` |
