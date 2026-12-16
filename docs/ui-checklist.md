# ui.md 全文对照清单

本清单是 X16 的开发交付，按本轮 [ui.md](ui.md) 与 [D39](decisions.md) 逐项列出操作、既有规范期望、Box-Agent 实际证据及缺口。共 **647 个行为条目**；覆盖 80 个规范斜杠命令、15 个显式别名（95 个固定调用名）和 19 个实际管理子命令。当前累计源码提交为 `714f97271f67b2dbb6e3cdac586a2b5091d3ea3b`；输入/显示部分保留已注明的 `41bf5f8` 读取锚点，并单列 `714f972` 的状态版本修复证据；会话/命令部分已按 `714f972` 更新定位。

“Claude Code 期望”来自仓库已经采纳的规范。本轮没有启动 Claude Code，没有把源码定位、既有断言、实际自动执行和物理界面比较混作同一种结果。5b 依用户指令保持通过，不替代本清单的逐项证据。测试组有重叠，不累计成唯一用例总数。

| 部分 | 条款 | 行为数 | 证据读法 |
| --- | --- | ---: | --- |
| A 输入与显示 | §1–4 | 318 | S 源码、T 已有测试、E 实际执行、V 物理界面未测、O 真实 Office 未测；执行索引在 A 开头 |
| B 会话与命令 | §5–9 | 329 | S 源码、A 已有测试、R 实际执行、M 物理界面未测；E 为该部分的源码/测试索引 |

即时 CI、审查修复与环境边界统一记录于 [dev-plan1.md](dev-plan1.md)。U/W 界面任务不在本轮实施；真实 Office 冒烟见 H04，本机参考与物理界面见 H05。`/git` 额外参数是否满足只读约束仍为待验证场景，将交阶段二 2e 整批审查，不据静态白名单判为通过。

## A. 输入与显示（ui.md §1–4）

### 适用范围与证据读法

本分片的源码读取基线为 `41bf5f8`；规范采用本轮已获授权、尚未随该 SHA 提交的 `docs/ui.md` §1–4 与 D39 修订，并结合 `docs/milestones.md` §2。独立 `/status` 修复已在隔离副本验收，并随 `714f972` 发布及合入 main；其事实仅用于指定行，不替换整份源码基线。ID 固定为 `X16-条款-序号`；细分行不代表新增功能。表内“Claude Code 期望”仅转述仓库已经采纳的规范，**不是本轮执行 Claude Code 所得结果**。Office、Python 沙箱、ACP、产品身份及请求协议按原生例外列明。

清单编写阶段只读源码、现有测试和进度记录。随后 `/status` 验收发现明确后端缺口，按授权完成下面 E-STATUS 的隔离修复与两项进程验证；其余清单行未重跑。源码路径默认位于 `box_agent/`，测试路径默认位于 `tests/`；`文件.py:行号 函数` 是读取锚点，`test_文件.py::test_函数` 是具体断言入口。后续合并造成行号变化时按函数名定位。

| 标记 | 含义与证据边界 |
| --- | --- |
| S | 当前源码静态事实；不能单独证明执行成功。 |
| T | 已存在的具体测试断言；没有单列 E 时，只表示可定位的回归入口，不声称本轮执行。 |
| E3b | `docs/dev-plan1.md`“3b CI 修复验收”：`f04bbe4`，CI `49030479571` 全部应执行作业成功；terminal 为 Ubuntu 1634/6、Windows 1593/47、macOS 1631/9（通过/跳过）。这是历史提交上的自动证据，不是当前所有节点或物理终端视觉证明。 |
| E4a-render | 4a“共享入口首轮”48 通过（3.25 秒），包含 `test_cli_renderer.py` 与 ACP 压缩消费；新增纯资源卸载文案已有本地断言。 |
| E4a-core | 4a 官方快照/架构/预检及 CLI、Session、runtime、SDK/API/lifetime 372 通过（27.99 秒）；19 份 golden hash 不变。该组不覆盖每一条视觉规范。 |
| E4a-process | 合入 `fbab890` 后 53 通过（21.11 秒），包含检查点共享 Session、真实 CLI 进程、资源卸载及项目 MCP；`test_checkpoint_process.py` 包含现代默认 conversation、现代 both、legacy code、headless 默认关闭。 |
| E3c-input | `docs/dev-plan1.md`“3c 开发验收”：真实 MCP/ACP/离线 CLI 2 通过（17.70 秒），真实自定义命令消费 3 通过（12.64 秒）。只证明这些离线生产入口及协议事实。 |
| E-STATUS | `714f972` 的 `test_cli_experience_process.py::test_real_status_reports_package_version_and_preserves_context`，modern/legacy 两参数：修前均 KeyError:version，2 失败（6.55 秒）；补真实包 version 后最终 2 通过（5.77 秒）。子进程走实际 CLI 输入与输出，核对 /status、/context、/version、原字段保全、正常退出及零 HTTP 请求。使用 pipe 输入而非肉眼终端；源码已发布并合入 `714f972`，CI 结果另见 dev-plan1。 |
| V | 未做本机与 Claude Code 并排观察：字体、光标、动画、换行和实际 RGB 观感均待人机终端验证；pipe、PTY、字符串断言不能替代。 |
| O | Office 真实登录/刷新/对话/工具冒烟未执行，沿 H04 保留；不把临时凭据与模拟服务当真实账户。 |
| U20 | 回退选择器未实施；4a 仅提供检查点及文字命令后端。 |
| U18 | 持久规则管理面板未实施；本次已有权限选项与宿主管理后端。 |
| D-VERSION | 主会话已裁定按 §4.2 的具体规则：欢迎框显示名称与 cwd、不显示版本；/status、--version 与既有显式 /version 查询均保留。§1 与 D39 已同步，不是待定差异。 |
| D-UNKNOWN | 未知命令的现代/legacy实际提示与 §3.2 短文案不同，详见 X16-3.2-018；仅记录，不修改规范。 |
| D-STATUS | `41bf5f8` 的 /status 缺少 version 已复现；`714f972` 修复只在 cli_commands.py:628–632 增加 `version: str = box_agent.__version__`。E-STATUS 已通过；/context 与包版本号本身未改，已合入 main，CI 另记。 |

操作准备：在一次性工作区放置 `src/a.py`、`two words.txt`、四行文本、有效 PNG 和至少 12 个候选条目；需要权限、工具或模型事件的步骤使用已有离线测试夹具或具备相应能力的本机环境。本文步骤是复现方法，未在 X16 中执行。4a CI `49037348736` 不作为本分片的通过依据，其即时结果由 dev-plan1 承载；5b 的“用户自测通过”也不充当本分片证据。

### §1 总则

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望／规范原生例外 | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-1-001 | §1 对齐基准 | 用同一宽度分别打开输入、菜单、权限与工具结果，逐行比对本表。 | 以既有 ui.md 记录的 Claude Code 表现验收，不以旧 Box 界面反推规范。 | S：`cli_input.py:956 TerminalInput`、`cli_renderer.py:696 TerminalRenderer` 分别实现输入与显示；T：本表各节点。 | V；本轮不能给整体“一致”结论。 |
| X16-1-002 | §1 参考来源 | 核对参考版本和品牌元素，再查看欢迎框。 | claw-code 仅作为实现参考；不复制其螃蟹/CLAW/Code 品牌。 | S：`cli.py:3487 format_welcome_box` 固定 Box Agent 文案；参考登记见 dev-ui X10。T：`test_cli_welcome_exit.py::test_welcome_box_lines_narrow_terminal_and_no_color`。 | V、H05；未启动本机参考程序。 |
| X16-1-003 | §1 技术栈 | 查看 CLI 入口与输入控件构造。 | 保持 Python、prompt_toolkit 与既有分层，非 Claude 内部实现承诺。 | S：`cli_input.py:959 TerminalInput.__init__` 构造 PromptSession；T：`test_architecture_boundaries.py`；E4a-core。 | 原生技术约束，无视觉等价判断。 |
| X16-1-004 | §1 产品身份 | 启动并执行 `/status`、`/version`、`box-agent --version`。 | 原生例外：名称为 Box Agent，版本为项目真实版本，不冒用 Claude 品牌。 | S：`cli.py:3487 format_welcome_box`、`cli_commands.py:570/612 dispatch`；41bf 的 /status 漏版本，`714f972` 的 `:628–632` 已补实际包 version。T：`test_cli_welcome_exit.py::test_interactive_welcome_exit_and_empty_session` 只证明欢迎/退出；E-STATUS 证明新状态字段。 | D-STATUS 已合入714f972，CI另记；V。 |
| X16-1-005 | §1 请求与提示词 | 切换界面主题或主 Agent，检查请求快照。 | 原生例外：模型、请求结构、客户端身份与固定提示词保持 interfaces §1。 | S：`session_assembly.py:419 prepare_prompt`；T：`test_session_prompt_snapshots.py`、`test_request_footprint.py`；E4a-core 的 19 份 golden 不变。 | 不声明回答风格与 Claude 等价。 |
| X16-1-006 | §1 Office | 执行 login/auth/logout 流程。 | 原生 Office 认证例外，不构造 Claude 账户等价功能。 | S：`terminal_auth.py:197 login_office_default`、`:221 auth_status`、`:305 logout`；T：§2 各入口。 | O。 |
| X16-1-007 | §1 Python 沙箱 | 在已授权环境调用 Python/REPL 工具，查看原名与结果。 | 原生保留功能，不因界面对齐删除或伪装为 Claude 工具。 | S：`cli_renderer.py:512 tool_display_name` 对未映射工具保留原名；T：`test_cli_renderer_tools.py::test_tool_display_name_mapping_and_mcp` 包含 execute_code。 | H07 的受限环境失败仍独立保留；无新执行。 |
| X16-1-008 | §1 ACP | 通过原 ACP 宿主创建会话、请求权限与消费事件。 | 原生宿主协议例外，不要求拥有 Claude IDE/网页宿主。 | S：`acp/__init__.py` 原服务入口；T：`test_project_services_process.py`、`test_project_mcp_process.py`；E3c-input。 | 非终端视觉证据。 |
| X16-1-009 | §1 共享运行服务 | 从 CLI 和 SDK 执行同类工具/批准/恢复，检查调用服务。 | 终端仅适配输入显示；执行、审批、持久化走共享会话服务。 | S：`cli_commands.py:578 dispatch`、`:995 _session` 调用 SessionService；T：`test_checkpoint_session.py`、`test_checkpoint_process.py`；E4a-process。 | 未为界面对齐另造执行路径。 |
| X16-1-010 | §1 启动信息 | 新建交互会话，查看欢迎框，再查询版本。 | 按 §4.2：欢迎框名称与 cwd、不含版本；状态与显式版本查询保留。 | S：`cli.py:3487 format_welcome_box` 含名称、cwd、不含版本；T：`test_cli_welcome_exit.py::test_welcome_box_lines_narrow_terminal_and_no_color`。 | 规范已按 D-VERSION 统一；V。 |
| X16-1-011 | §1 会话 ID | `/status` 后退出，再以退出提示恢复。 | 逻辑会话 ID 可在状态与退出提示取得。 | S：`cli_commands.py:612 dispatch`、`cli.py:3547 _print_terminal_exit`；T：`test_cli_welcome_exit.py::test_fork_session_prints_new_session_id_on_exit`。 | V。 |
| X16-1-012 | §1 真实数据 | 无价格或缓存数据时查看 `/cost`、`/cache`，再故意失败一次操作。 | 不编造模型/价格/收益；未成功的操作不称完成。 | S：`cli_commands.py:612 dispatch` 使用服务结果，`:631` 对成本/缓存走实际数据；T：`test_cli_experience_process.py::test_real_headless_provider_error_is_machine_readable`。 | 不是对所有输出分支的穷尽执行。 |
| X16-1-013 | §1 模型切换原子性 | 选择无效 model/effort，然后重查当前模型与设置。 | 校验/保存失败保持原状态。 | S：`terminal_models.py:370 prepare_model_selection`、`:385 commit_model_selection`；T：`test_cli_experience_process.py::test_real_invalid_profile_selection_fails_before_any_api_request`。 | 现有离线入口；真实服务商池见 O。 |
| X16-1-014 | §1 Agent 切换原子性 | 选择含非法 effort 的 Agent，再检查模型/文件。 | 失败不激活一半 Agent 策略。 | S：`cli_commands.py:485 apply_setting`；T：`test_cli_commands.py::test_invalid_agent_effort_restores_saved_file_without_switching_model`；E4a-core 包含该模块。 | 无额外执行。 |
| X16-1-015 | §1 权限切换原子性 | 在输入中触发一次失败的异步 Shift+Tab 保存。 | 旧模式保留，输入继续可用。 | S：`cli_commands.py:380 cycle_permission_mode`、`cli_input.py:1440 _on_async_cycle_done`；T：`test_cli_input_keys.py::test_shift_tab_async_failure_keeps_input_responsive_and_mode_unchanged`。 | V。 |
| X16-1-016 | §1 工作区切换原子性 | `/workspace` 指向无效目录或非法目标配置，再恢复原会话。 | 完整验证目标后激活；失败保留原工作区。 | S：`cli_commands.py:871 dispatch`；T：`test_cli_experience_process.py::test_real_pty_workspace_switch_reloads_project_and_restores_old_session`。 | PTY 只验证进程行为，V。 |

### §2 启动、登录与配置

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望／规范原生例外 | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-2-001 | §2 默认配置 | 在隔离 BOX_AGENT_HOME、无配置且存在测试 Office 文件时首次启动。 | 原生：openai provider 与 `https://xiaohuanxiong.com/api/web/llm/v2`，引用 Office 文件。 | S：`terminal_auth.py:62 default_raccoon_config`；T：`test_terminal_auth.py::test_native_first_run_bootstrap_uses_office_provider_and_observed_model`。 | O。 |
| X16-2-002 | §2 显式服务商 | 预置其他 provider 后再执行配置加载。 | 原生：保留用户明确服务商，不覆盖为 Office。 | S：`terminal_auth.py:113 load_login_config`；T：`test_terminal_auth.py::test_default_config_does_not_replace_existing_provider`。 | 仅配置行为，非远端验证。 |
| X16-2-003 | §2 login | `box-agent login`，查看绑定路径。 | 原生：复用本机已有 Office 登录，无需复制令牌。 | S：`cli_commands.py:1166 auth_command`、`terminal_auth.py:197 login_office_default`；T：`test_terminal_auth.py::test_default_login_shares_external_office_credentials_and_logout_only_detaches`。 | O。 |
| X16-2-004 | §2 login --office-auth | `box-agent login --office-auth <临时鉴权文件>`。 | 原生：显式使用指定文件，来源与目标清楚。 | S：`cli_commands.py:1178 auth_command`、`terminal_auth.py:240 login`；T：`test_terminal_auth.py::test_first_login_needs_no_api_key_or_existing_config`。 | O；不在文档填真实 token。 |
| X16-2-005 | §2 login --token | `box-agent login --token`，在提示中输入测试值。 | 原生：隐藏输入，不把 token 放命令行历史。 | S：`cli_commands.py:1185 auth_command` 调用 getpass 两次；T：`test_terminal_auth.py::test_invalid_token_does_not_create_credentials` 只覆盖校验。 | 隐藏输入/终端历史没有本轮进程实测；O、V。 |
| X16-2-006 | §2 auth | `box-agent auth`，断开网络比较本地状态。 | 原生：只报告本地凭据状态，不声称远端有效。 | S：`terminal_auth.py:221 auth_status`；T：`test_terminal_auth.py::test_discovery_returns_paths_without_credentials` 是邻接脱敏断言。 | 此行实际远端有效性不作推断；O。 |
| X16-2-007 | §2 auth refresh | 用原端点的模拟刷新响应执行 `auth refresh`。 | 原生：按原生流程刷新，不能伪成功。 | S：`terminal_auth.py:328 refresh_login`；T：`test_terminal_auth.py::test_refresh_uses_original_endpoint_and_only_rotates_copy`、`test_private_deployment_does_not_claim_fake_refresh`。 | O；模拟刷新不等于 Office 冒烟。 |
| X16-2-008 | §2 logout | 登录后 logout，再检查 Office 原文件。 | 原生：只解除 CLI 绑定，Office 文件保留。 | S：`terminal_auth.py:305 logout`；T：`test_terminal_auth.py::test_office_source_is_read_only_even_when_box_home_is_office`、`test_default_login_shares_external_office_credentials_and_logout_only_detaches`。 | O。 |
| X16-2-009 | §2 setup 首项 | 执行 `box-agent setup`，查看选项 1 和默认 Enter。 | 原生：本机 Office 登录列第一项。 | S：`cli.py:131 run_setup_wizard`，首项为 Office，空输入取 1；T：`test_cli_experience_process.py::test_real_interactive_setup_reopens_its_actual_saved_configuration`。 | O、V。 |
| X16-2-010 | §2 setup Anthropic | setup 选择 2，使用临时配置完成向导。 | 原生：可配置 Anthropic 兼容服务。 | S：`cli.py:173 run_setup_wizard` 设置 anthropic provider；T：`test_cli_experience_process.py::test_real_config_setup_and_doctor_keep_the_selected_file_isolated`。 | 不把默认模型字符串当实际授权池。 |
| X16-2-011 | §2 setup OpenAI | setup 选择 3，使用临时配置完成向导。 | 原生：可配置 OpenAI 兼容服务。 | S：`cli.py:173 run_setup_wizard` 设置 openai provider；T：同上一行的配置隔离进程节点。 | O；不验证真实账户。 |
| X16-2-012 | §2 登录失败指引 | 删除测试 Office 文件，或使模拟刷新明确失败。 | 原生：提示 Office 登录或 setup 选择其他服务商。 | S：`cli.py:159 run_setup_wizard` 失败提示；T：`test_terminal_auth.py::test_missing_office_login_has_clear_next_action`。 | O。 |
| X16-2-013 | §2 配置路径一致 | `--config <临时路径> config --set …`，再 config/setup/doctor 检查路径。 | 原生：四入口使用同一个选择结果，只修改所选文件。 | S：`cli.py:1463 cmd_setup`、`:1470 cmd_config`、`terminal_auth.py:74 terminal_config_path`；T：`test_cli_config.py::test_config_and_doctor_share_selected_file_without_touching_other_bindings`、对应真实进程节点。 | 不执行真实用户配置变更。 |
| X16-2-014 | §2 /setup 重开 | 在交互会话运行 `/setup`，记录前后 session ID 与实际保存文件。 | 原生：按实际保存路径重开同一逻辑会话。 | S：`cli_commands.py:560 dispatch` 的 `/setup` 分支与 `CommandOutcome.config_file`；T：`test_cli_experience_process.py::test_real_interactive_setup_reopens_its_actual_saved_configuration`。 | V；既有进程证据不等于 Office 成功。 |

### §3.1 按键、粘贴、shell 与选择器

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-3.1-001 | Enter 空闲 | 输入短文本按 Enter。 | 提交一条请求。 | S：`cli_input.py:1448 submit`；T：`test_cli_input_keys.py::test_enter_submits_and_backslash_enter_inserts_newline`。 | V。 |
| X16-3.1-002 | Enter 忙碌 | 首回合仍运行时输入第二条并 Enter。 | 排入下一回合。 | S：`cli_commands.py:920 during_run`；T：`test_cli_commands.py::test_during_run_queues_and_steers_via_public_handle`；E4a-core。 | V。 |
| X16-3.1-003 | 反斜线 Enter | 在行尾输入反斜线再 Enter。 | 删除末尾反斜线并插入换行。 | S：`cli_input.py:1460 submit`；T：`test_cli_input_keys.py::test_enter_submits_and_backslash_enter_inserts_newline`。 | V。 |
| X16-3.1-004 | Shift+Enter | 支持增强键盘协议的终端按 Shift+Enter。 | 插入换行。 | S：`cli_input.py:1449 submit`、`:1475 newline` 识别两种转义序列；T：`test_cli_input_keys.py::test_newline_shortcuts_insert_newline`。 | 物理终端可能不发送这些序列；V。 |
| X16-3.1-005 | Ctrl+J | 输入两段文本，中间 Ctrl+J。 | 插入换行。 | S：`cli_input.py:1473 newline`；T：同上 newline 参数化节点。 | V。 |
| X16-3.1-006 | Alt+Enter | 输入两段文本，中间 Alt+Enter。 | 插入换行。 | S：`cli_input.py:1474 newline` 绑定 Escape+Enter；T：同上 newline 节点。 | V，宿主键位拦截另计。 |
| X16-3.1-007 | 长单行粘贴 | bracketed paste 801 字符。 | 输入框折叠，提交送完整 801 字符。 | S：`cli_input.py:65 PASTE_CHAR_THRESHOLD`、`:1481 paste`；T：`test_cli_input_keys.py::test_long_single_line_paste_over_800_chars_collapses_and_expands`。 | V。 |
| X16-3.1-008 | 多行粘贴 | 粘贴至少四行。 | 超过三行折叠为 `[Pasted text #N +M lines]`，提交全文。 | S：`cli_input.py:66 PASTE_LINE_THRESHOLD`、`:1481 paste`；T：`test_cli_input_keys.py::test_long_paste_over_3_lines_collapses_and_expands_on_submit`。 | V。 |
| X16-3.1-009 | 粘贴序号与恢复 | 连续两次长粘贴，提交后用历史上键取回。 | 序号递增，历史与草稿保留真实正文。 | S：`cli_input.py:1313 _expand_pastes`；T：`test_cli_input_keys.py::test_multiple_pastes_increment_index_and_short_paste_inserts_verbatim`、`test_long_paste_history_up_and_draft_handover_expand_full_text`。 | V。 |
| X16-3.1-010 | 短粘贴 | 粘贴少于等于阈值的短文本。 | 原样插入，无折叠标签。 | S：`cli_input.py:1481 paste`；T：`test_cli_input_keys.py::test_multiple_pastes_increment_index_and_short_paste_inserts_verbatim`。 | V。 |
| X16-3.1-011 | 开头 / | 空输入键入 `/`。 | 打开命令菜单。 | S：`cli_input.py:409 SlashMenu.update`；T：`test_cli_slash_menu.py::test_slash_opens_menu_with_first_item_selected`。 | V。 |
| X16-3.1-012 | @ | 空输入或空白后输入 `@`。 | 显示工作区文件菜单。 | S：`cli_input.py:544 FileMenu.update`；T：`test_cli_file_menu.py::test_at_lists_the_workspace_directory`。 | V。 |
| X16-3.1-013 | ! 模式视觉 | 空输入键入 `!`。 | shell 模式，bashBorder 边框与 `!` 提示符。 | S：`cli_input.py:1090 _set_shell_mode`、`:1104 _border_style`；T：`test_cli_shell_mode.py::test_shell_mode_enter_and_exit_on_empty_input`。 | V。 |
| X16-3.1-014 | ! 执行入口 | 在 shell 模式执行打印 cwd 的无害命令。 | 当前工作区直接执行，不调用模型/审批。 | S：`terminal_shell.py:21 run_shell_command` 调原进程服务；T：`test_cli_shell_mode.py::test_interactive_cli_shell_mode_runs_command_without_starting_model`、`test_terminal_shell.py::test_success_combines_output_and_uses_workspace`。 | 是显式宿主 shell，不作为模型工具绕审批承诺。 |
| X16-3.1-015 | ! 超时 | 用离线夹具执行持续超时命令。 | 默认 120 秒，终止进程并显示超时。 | S：`terminal_shell.py:22 run_shell_command(timeout=120.0)`；T：`test_terminal_shell.py::test_timeout_stops_process_and_records_output`。 | 测试可用较短参数；没有本轮等待两分钟。 |
| X16-3.1-016 | ! Esc 中断 | shell 运行中按 Esc。 | 停止当前命令并显示中断。 | S：`cli_input.py:1784 wait_for_interrupt`、`cli_renderer.py:900 render_shell_interrupted`；T：`test_cli_shell_mode.py::test_host_shell_mode_timeout_and_interrupt_with_fake_runner`、`test_terminal_shell.py::test_cancel_ends_process_and_does_not_record`。 | 取消的 shell 不记录未完成结果；V。 |
| X16-3.1-017 | ! 回显与折叠 | shell 输出六行，结束后 Ctrl+O。 | `! command` 用 bashBorder；结果折叠后可展开。 | S：`cli_renderer.py:814 render_shell_command`、`:828 _render_shell_result_body`；T：`test_cli_shell_mode.py::test_renderer_shell_echo_collapse_expand_and_plain_theme`。 | V。 |
| X16-3.1-018 | ! 上下文 | shell 成功后发普通请求，检查模型输入。 | 命令与输出作为一条 user 消息；shell 本身不自动触发模型。 | S：`terminal_shell.py:40 run_shell_command` 调 append_shell_message；T：`test_terminal_shell.py::test_message_persists_and_is_sent_in_next_request`。 | 原生服务的耐久事实，不代表视觉验证。 |
| X16-3.1-019 | ! 空 Esc | shell 空输入按 Esc。 | 回到普通输入。 | S：`cli_input.py:1554 escape`；T：`test_cli_shell_mode.py::test_shell_mode_enter_and_exit_on_empty_input`。 | V。 |
| X16-3.1-020 | ! 空 Backspace | shell 空输入按 Backspace。 | 回到普通输入。 | S：`cli_input.py:1445 _key_bindings` 的 shell 退格绑定；T：同上参数化节点。 | V。 |
| X16-3.1-021 | ! 空 Ctrl+U | shell 空输入按 Ctrl+U。 | 回到普通输入。 | S：`cli_input.py:1678 clear_to_line_start`；T：同上参数化节点。 | V。 |
| X16-3.1-022 | 空输入 ? | 连按两次 `?`。 | 展开/关闭快捷键面板。 | S：`cli_input.py:1445 _key_bindings` 的 question 绑定；T：`test_cli_input_keys.py::test_question_mark_toggles_shortcuts_panel_when_empty_and_types_when_nonempty`。 | V。 |
| X16-3.1-023 | 非空 ? | 输入 `why?`。 | 问号是正文字符。 | S：同上绑定按 buffer 非空分支插字；T：同上问号节点。 | V。 |
| X16-3.1-024 | 菜单上下键 | 打开菜单后连续按上下键。 | 移动选中项，不浏览历史。 | S：`cli_input.py:1587 previous_item`、`:1616 next_item`；T：`test_cli_slash_menu.py::test_up_with_an_open_menu_does_not_browse_the_history`。 | V。 |
| X16-3.1-025 | 多行上下键 | 在三行输入中逐次向上/下，越过边界。 | 先移动行，边界才浏览历史。 | S：`cli_input.py:959 TerminalInput.__init__` 使用 PromptSession 默认编辑行为；T：`test_cli_input_keys.py::test_up_down_multiline_moves_lines_then_history`。 | 依赖 prompt_toolkit 实际处理，V。 |
| X16-3.1-026 | 上键取队列 | 队列有两条、输入为空时按上键。 | 取回最后一条编辑。 | S：`cli_input.py:1605 pop_queued_or_history`；T：`test_cli_input_keys.py::test_up_pops_last_queued_message_when_input_empty`。 | V。 |
| X16-3.1-027 | Tab 菜单 | 菜单选中项目后 Tab。 | 补全选中项。 | S：`cli_input.py:1624 complete_command`；T：`test_cli_slash_menu.py::test_tab_completes_the_selected_command`。 | 文件行为另见 §3.3。 |
| X16-3.1-028 | Tab 参数 | `/model ` 或带引号路径位置 Tab。 | 无菜单时补全参数/路径。 | S：`cli_input.py:319 TerminalCompleter.get_completions`；T：`test_cli_input.py::test_command_option_and_quoted_path_completion`。 | V。 |
| X16-3.1-029 | Ctrl+R | 输入历史中有两条，Ctrl+R 输入关键字。 | 反向搜索历史。 | S：`cli_input.py:959 TerminalInput.__init__` 保留 prompt_toolkit 搜索；T：`test_cli_input_keys.py::test_ctrl_r_reverse_searches_input_history`。 | V。 |
| X16-3.1-030 | Esc 运行 | 已完成一次工具后，在后续流中 Esc。 | 取消本轮，已完成结果留在会话。 | S：`cli_input.py:1548 escape` 返回 `/stop`；`cli_commands.py:925 during_run` 调 run_handle.cancel；T：`test_cli_experience_process.py::test_real_pty_picker_stream_queue_and_escape`、运行生命周期测试；E4a-core。 | V；不把取消解释为文件回滚。 |
| X16-3.1-031 | Esc 菜单/选择器 | 打开任一选择器后 Esc。 | 关闭并保留未提交输入。 | S：`cli_input.py:1548 escape`、`:1943 choose.cancel`；T：`test_cli_input.py::test_picker_filters_confirms_and_cancels_with_one_keypress`。 | V。 |
| X16-3.1-032 | Esc 权限 | 权限对话按 Esc。 | 等同拒绝本次调用。 | S：`cli_permissions.py:527 reject`；T：`test_cli_permission_dialogs.py::test_permission_dialog_arrows_enter_and_escape_equals_reject`。 | V。 |
| X16-3.1-033 | 双 Esc 非空 | 输入草稿，双 Esc，再上键。 | 清空且把全文存历史，可找回。 | S：`cli_input.py:1428 _handle_double_escape`；T：`test_cli_input_keys.py::test_single_escape_keeps_input_and_double_escape_clears_to_history`；E3b 含 Windows handler 修复。 | V。 |
| X16-3.1-034 | 双 Esc 空输入 | 空输入双 Esc。 | 打开 `/rewind` 回退选择器。 | S：`cli_input.py:1428 _handle_double_escape` 实际返回 `/rewind`；`cli_commands.py:995 _session` 默认立即回退 conversation。T：`test_cli_input_keys.py::test_double_escape_on_empty_input_opens_rewind` 仅断言字符串。 | **U20：没有选择器，不能标一致。** E4a-process 仅证明默认文字后端。 |
| X16-3.1-035 | Ctrl+C 运行 | 运行中按一次 Ctrl+C。 | 中断本轮。 | S：`cli_input.py:1631 interrupt`；T：`test_cli_input.py::test_ctrl_c_across_separate_runs_does_not_exit`。 | V。 |
| X16-3.1-036 | Ctrl+C 非空 | 空闲草稿非空按 Ctrl+C。 | 清空草稿。 | S：`cli_input.py:1631 interrupt` 调 `_reset_input`；T：`test_cli_input_keys.py::test_ctrl_c_idle_clears_input_or_prompts_then_exits`。 | V。 |
| X16-3.1-037 | Ctrl+C 空输入 | 空闲空输入 Ctrl+C，再按一次。 | 首次退出提示，第二次退出。 | S：`cli_input.py:1647 interrupt`、`:1332 _set_exit_prompt`；T：同上节点。 | V；不把第二次 busy Ctrl+C 的额外强退语义当本行要求。 |
| X16-3.1-038 | Ctrl+D 空输入 | 空输入 Ctrl+D，800ms 内再按。 | 首次提示，第二次退出。 | S：`cli_input.py:68 CTRL_D_EXIT_WINDOW`、`:1656 delete_or_exit`；T：`test_cli_input_keys.py::test_ctrl_d_deletes_char_when_nonempty_and_exits_within_800ms_when_empty`。 | V。 |
| X16-3.1-039 | Ctrl+D 非空 | 光标置于字符前按 Ctrl+D。 | 删除光标后一个字符，不退出。 | S：`cli_input.py:1659 delete_or_exit`；T：同上节点。 | V。 |
| X16-3.1-040 | Ctrl+U | 多行输入第二行中部 Ctrl+U。 | 只删至当前行首。 | S：`cli_input.py:1678 clear_to_line_start`；T：`test_cli_input_keys.py::test_ctrl_u_deletes_to_start_of_current_line`。 | V。 |
| X16-3.1-041 | Ctrl+L | 有历史和草稿时 Ctrl+L。 | 重绘并保留内容。 | S：`cli_input.py:1697 clear_screen` 调 renderer.clear；T：`test_cli_input_keys.py::test_ctrl_l_ctrl_o_ctrl_t_and_alt_p`。 | 屏幕重绘观感未测，V。 |
| X16-3.1-042 | Ctrl+O | 有工具和思考记录时 Ctrl+O 两次。 | 切换展开/折叠。 | S：`cli_input.py:1701 details`、`cli_renderer.py:1694 toggle_details`；T：`test_cli_renderer.py::test_terminal_renderer_thinking_collapsed_and_toggle_expand`。 | V。 |
| X16-3.1-043 | Ctrl+T | 已有 Todo 时 Ctrl+T 两次。 | 输入上方任务面板开/关。 | S：`cli_input.py:1706 toggle_tasks`；T：`test_cli_permission_dialogs.py::test_ctrl_t_todo_panel_uses_renderer_format_todo_panel_with_ansi`。 | V。 |
| X16-3.1-044 | Shift+Tab 默认循环 | default 会话依次按三次 Shift+Tab。 | default→acceptEdits→plan→default。 | S：`cli_input.py:1712 cycle_mode`、`cli_commands.py:380 cycle_permission_mode`；T：`test_cli_input_keys.py::test_shift_tab_cycles_host_modes_and_updates_footer_label`。 | V。 |
| X16-3.1-045 | Shift+Tab full | 分别以默认和明确允许 full 的会话循环。 | 只有会话被允许时加入 full；标签立即变。 | S：同上宿主模式服务；T：`test_cli_input_keys.py::test_shift_tab_includes_full_mode_when_host_provides_it`、`test_cli_runtime_permission_switch.py::test_shift_tab_during_active_run_cycles_permission_mode_and_updates_footer`。 | V；不能把项目设置当 full 授权。 |
| X16-3.1-046 | Alt+P | 空闲按 Alt+P。 | 打开模型选择器。 | S：`cli_input.py:1724 open_model_selector` 返回 `/model`；T：`test_cli_input_keys.py::test_ctrl_l_ctrl_o_ctrl_t_and_alt_p`。 | V。 |
| X16-3.1-047 | 选择器位置/标题 | 打开模型、Agent、会话、权限选择器。 | 输入位置有边框，一行标题。 | S：`cli_input.py:866 format_selector_fragments`、`:1859 choose`；T：`test_cli_permission_dialogs.py::test_selector_filtering_digit_select_and_model_effort_controls`。 | V；新 U18/U19 管理面板不在此项现有选择器范围。 |
| X16-3.1-048 | 选择器选中 | 观察默认项并上下移动。 | `❯ ` 前缀，选中 suggestion 色。 | S：`cli_input.py:903 format_selector_fragments`；T：同上选择器节点。 | V。 |
| X16-3.1-049 | 选择器上下 | 上下移动越过首尾。 | 移动项目，当前实现循环。 | S：`cli_input.py:1905 choose.previous`、`:1913 next_choice`；T：同上选择器节点。 | V。 |
| X16-3.1-050 | 选择器数字 | 未输入筛选词时按项目数字。 | 数字直选。 | S：`cli_input.py:1925 digit_key`；T：`test_cli_permission_dialogs.py::test_selector_filtering_digit_select_and_model_effort_controls`。 | 直接数字键实现为 1–9，长列表可上下/筛选；V。 |
| X16-3.1-051 | 选择器筛选 | 输入项目名片段，再退格。 | 列表即时过滤，保留可选项。 | S：`cli_input.py:1882 refilter`、`:1957 search`；T：`test_cli_input.py::test_picker_filters_confirms_and_cancels_with_one_keypress`。 | V。 |
| X16-3.1-052 | 选择器 Enter | 选中项目按 Enter。 | 确认选中值。 | S：`cli_input.py:1938 accept`；T：同上 picker 节点。 | V。 |
| X16-3.1-053 | 选择器 Esc | 修改筛选后 Esc。 | 取消，不激活候选。 | S：`cli_input.py:1943 cancel`、`:2102 choose_model.cancel`；T：同上 picker 节点。 | V。 |
| X16-3.1-054 | 模型左右 effort | 打开模型选择器，左右各按一次。 | 在该模型允许 effort 中切换。 | S：`cli_input.py:2047 prev_effort`、`:2054 next_effort`；T：`test_cli_permission_dialogs.py::test_selector_filtering_digit_select_and_model_effort_controls`。 | 模型列表是原生例外，不假造 Claude 模型名。 |
| X16-3.1-055 | 模型 Enter 默认 | 选择模型/effort 后 Enter，查看用户默认。 | 保存为用户默认。 | S：`cli_input.py:2093 accept_default` 返回 save_default=True；T：同上模型节点。 | 文件保存失败仍须原子保留旧状态，见 §1。 |
| X16-3.1-056 | 模型 s 会话 | 选择后按 `s`，检查用户配置。 | 只本会话生效。 | S：`cli_input.py:2079 session_only` 返回 save_default=False；T：同上模型节点。 | 已有筛选词时 s 作为筛选字符；V。 |

### §3.2 斜杠菜单

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-3.2-001 | 触发区域 | 输入 `/co`，再把光标移到命令名内外。 | 仅输入开头 `/` 且光标在命令名内显示。 | S：`cli_input.py:430 SlashMenu._query_of`、`:1361 _on_cursor_position_changed`；T：`test_cli_slash_menu.py::test_moving_the_cursor_updates_the_menu`。 | V。 |
| X16-3.2-002 | 删除 / | 打开菜单后删除起始 `/`。 | 关闭菜单。 | S：`cli_input.py:409 SlashMenu.update`；T：`test_cli_input_keys.py::test_clearing_input_closes_slash_and_file_menus`。 | V。 |
| X16-3.2-003 | 空格后参数 | `/model` 后输入空格。 | 关闭命令菜单，转参数补全。 | S：`cli_input.py:430 _query_of`、`:319 TerminalCompleter.get_completions`；T：`test_cli_slash_menu.py::test_a_space_closes_the_menu_and_keeps_the_text`。 | V。 |
| X16-3.2-004 | 两列与对齐 | 列出长短不同的命令名，比较说明列起点。 | 名称列按最长命令+两空格，右列说明。 | S：`cli_input.py:487 SlashMenu.name_width`、`:494 fragments`；T：`test_cli_slash_menu.py::test_narrow_terminal_truncates_the_description`。 | V；字符串断言不等于字体宽度视觉证明。 |
| X16-3.2-005 | 行数与滚动 | 用至少 12 项目录，选择第 11 项。 | 最多 10 行，随选中滚动。 | S：`cli_input.py:476 SlashMenu.rows`；T：`test_cli_slash_menu.py::test_long_lists_show_ten_rows_and_scroll_with_the_selection`。 | V。 |
| X16-3.2-006 | 无边框滚动条 | 打开并滚动斜杠菜单。 | 菜单本身无边框、无滚动条。 | S：`cli_input.py:1228 _install_menus` 用普通 Window，不附 ScrollbarMargin/边框；T：同上长列表节点仅覆盖内容窗口。 | 实际区域外观仍 V。 |
| X16-3.2-007 | 选中色 | 比较选中行两列与其他行。 | 选中两列 suggestion；其余 text/inactive。 | S：`cli_input.py:494 SlashMenu.fragments`；T：`test_cli_slash_menu.py::test_rows_use_the_suggestion_token_for_the_selection`。 | V。 |
| X16-3.2-008 | 初始项 | 空输入 `/`。 | 默认第一项。 | S：`cli_input.py:409 SlashMenu.update`；T：`test_cli_slash_menu.py::test_slash_opens_menu_with_first_item_selected`。 | 精确输入某别名时实现会选其目标，不影响裸 `/` 初始项。 |
| X16-3.2-009 | 前缀优先 | 输入同时命中前缀与包含的片段。 | 名称/别名前缀组在包含组前。 | S：`cli_input.py:440 SlashMenu._filter`；T：`test_cli_slash_menu.py::test_filter_lists_prefix_matches_in_command_order`。 | V。 |
| X16-3.2-010 | 忽略分隔符 | 对带 `-`、`_`、`:` 的测试目录省略分隔符搜索。 | 分隔符不影响匹配。 | S：`cli_input.py:380 _normalize_command`；T：`test_cli_slash_menu.py::test_dashed_command_matches_when_separators_are_ignored`。 | T 的具名节点主要展示连字符；其余由同一 S 表达式支持。 |
| X16-3.2-011 | 别名显示目标 | 输入 `/adddir` 等已声明别名。 | 显示 canonical 目标命令。 | S：`cli_input.py:386 _slash_menu_items`；T：`test_cli_slash_menu.py::test_alias_match_shows_the_target_command`、`test_explicit_exit_alias_is_not_replaced_by_queue_prefix`。 | V。 |
| X16-3.2-012 | 无匹配 | 输入不存在的名字。 | 不显示空菜单。 | S：`cli_input.py:409 SlashMenu.update` 以 matches 决定 open；T：`test_cli_slash_menu.py::test_without_a_match_no_menu_is_shown`。 | V。 |
| X16-3.2-013 | 首尾循环 | 首项上键，末项下键。 | 首尾循环。 | S：`cli_input.py:461 SlashMenu.move`；T：`test_cli_slash_menu.py::test_down_and_up_move_the_selection`。 | V。 |
| X16-3.2-014 | Tab 规范名 | 通过别名筛选后 Tab。 | 补全 `/目标命令 `，末尾空格。 | S：`cli_input.py:1375 _apply_selection`；T：`test_cli_slash_menu.py::test_tab_completes_the_selected_command`、`test_tab_replaces_the_whole_command_name_when_the_cursor_is_inside_it`。 | V。 |
| X16-3.2-015 | Enter 可执行 | 选无需参数的命令后 Enter。 | 直接执行选中命令。 | S：`cli_input.py:1375 _apply_selection(execute=True)`；T：`test_cli_slash_menu.py::test_enter_executes_the_selected_command`、`test_enter_executes_a_command_with_optional_argument_choices`。 | V。 |
| X16-3.2-016 | Enter 需参数 | 选必须带参数的命令后 Enter。 | 只补全，等用户继续填参。 | S：`cli_input.py:1365 _requires_argument`；T：`test_cli_slash_menu.py::test_enter_completes_commands_that_require_an_argument`。 | V。 |
| X16-3.2-017 | Esc 后原文 | `/未知` 后 Esc，保留输入再 Enter。 | 菜单关闭不清空；随后提交原文。 | S：`cli_input.py:1548 escape`、`:1448 submit`；T：`test_cli_slash_menu.py::test_escape_closes_the_menu_and_keeps_the_input`。 | V。 |
| X16-3.2-018 | 未知命令提示 | 关闭菜单后提交 `/不存在 参数`，分别使用现代与 legacy 输入。 | `Unknown command: /名称`。 | S：现代 `cli.py:3854` 实际 `Unknown command: {整条输入}. Type /help.`；legacy `cli.py:3273` 实际带 `❌` 并回显整条输入。T：`test_cli_experience_process.py::test_real_invalid_commands_and_rejected_permission_save_keep_terminal_usable` 验证拒绝后可用。 | **D-UNKNOWN：文案差异，未修改 UI；执行拒绝与视觉等价分开。** |

### §3.3 文件菜单

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-3.3-001 | @ 列目录 | 工作区含文件和目录，输入 `@`。 | 输入下方展示工作区条目。 | S：`cli_input.py:527 FileMenu`、`:565 _collect`；T：`test_cli_file_menu.py::test_at_lists_the_workspace_directory`。 | V。 |
| X16-3.3-002 | 路径片段 | 输入 `@sr`，再输入包含型片段。 | 按路径片段筛选。 | S：`cli_input.py:565 _collect` 对当前目录名称做 casefold 前缀/包含匹配；T：`test_cli_file_menu.py::test_prefix_filters_the_entries`。 | 不声称已实现任意子序列或递归模糊搜索；规范未细化该算法。 |
| X16-3.3-003 | 目录顺序 | 文件、目录名称混排后打开列表。 | 目录带 `/` 且排在文件前。 | S：`cli_input.py:597 _collect` 的 is_dir 后缀及排序；T：`test_cli_file_menu.py::test_at_lists_the_workspace_directory`。 | V。 |
| X16-3.3-004 | 固定忽略 | 建立 `.git`、`node_modules`、`.venv` 后输入 @。 | 三目录不进入菜单。 | S：`cli_input.py:100 _IGNORED_NAMES`、`:585 _collect`；T：`test_cli_file_menu.py::test_at_lists_the_workspace_directory`。 | V。 |
| X16-3.3-005 | .gitignore | 设置根与子目录 ignore 规则，再浏览子目录。 | 忽略匹配路径。 | S：`cli_input.py:282 _WorkspaceIgnore`；T：`test_cli_file_menu.py::test_gitignore_excludes_files_and_directories`、`test_gitignore_parent_directory_applies_to_nested_subtree`。 | Gitignore 支持边界以已有实现/测试为准，不扩展为完整 Git 引擎承诺。 |
| X16-3.3-006 | 单列相对路径 | 选择目录内长路径和中文路径。 | 单列相对路径，选中 suggestion，其余 text。 | S：`cli_input.py:633 FileMenu.fragments`；T：`test_cli_file_menu.py::test_rows_use_theme_tokens`、`test_cjk_paths_keep_the_display_width`。 | V。 |
| X16-3.3-007 | 十行滚动 | 目录下放 12 项，连续下键。 | 最多 10 行。 | S：`cli_input.py:622 FileMenu.rows`；T：现有文件菜单模块；此上限以 S 为精确依据。 | 没有把邻接测试名当本条已执行证据；V。 |
| X16-3.3-008 | 文件 Tab | 选中文件后 Tab。 | 补全 `@路径 `，末尾空格。 | S：`cli_input.py:1395 _apply_file_selection`；T：`test_cli_file_menu.py::test_paths_with_spaces_are_inserted_with_quotes`。 | V。 |
| X16-3.3-009 | 文件 Enter | 选中文件后 Enter。 | 只接受文件补全，不立即发送消息。 | S：`cli_input.py:1454 submit`；T：`test_cli_file_menu.py::test_enter_accepts_the_selection_without_submitting`。 | V。 |
| X16-3.3-010 | 目录下钻 | 选目录，Tab 或 Enter，再选子文件。 | 保留尾 `/` 并继续显示子项。 | S：`cli_input.py:1395 _apply_file_selection`、`:565 _collect`；T：`test_cli_file_menu.py::test_selecting_a_directory_lists_its_children`。 | V。 |
| X16-3.3-011 | 空格路径 | 选 `two words.txt`。 | 插入 `@"two words.txt" `。 | S：`cli_input.py:1410 _apply_file_selection`；T：`test_cli_file_menu.py::test_paths_with_spaces_are_inserted_with_quotes`。 | V。 |
| X16-3.3-012 | Esc | 文件菜单打开时 Esc。 | 关闭菜单，不提交。 | S：`cli_input.py:1564 escape`；T：`test_cli_file_menu.py::test_escape_closes_the_file_menu`。 | V。 |

### §3.4 队列、单 stdin 与附件

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范／原生接口） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-3.4-001 | FIFO 队列 | 活动回合中发送 A、B，待当前回合结束。 | A、B 顺序进入下一轮，不插入当前轮。 | S：`cli_commands.py:920 during_run` 与 `cli.py:3691` 现代交互循环；T：`test_cli_commands.py::test_during_run_queues_and_steers_via_public_handle`、`test_cli_reopen_state.py::test_real_hook_reopen_consumes_accepted_queue_once_and_keeps_busy_draft`。 | V。 |
| X16-3.4-002 | 普通输入非权限应答 | 等权限时输入普通草稿。 | 草稿不能被当批准回答。 | S：`cli_input.py:1816 pause`、`:2134 choose_permission`；T：`test_cli_input.py::test_permission_pause_releases_stdin_and_retains_draft`。 | V。 |
| X16-3.4-003 | /steer | 运行中 `/steer 调整指令`。 | 走原生注入入口，明确改变当前任务。 | S：`cli_commands.py:927 during_run` 调 ControlCommand.inject_message；T：`test_cli_commands.py::test_during_run_queues_and_steers_via_public_handle`。 | 新命令含局部选项时仍按 §16 拒绝活动注入，非 UI 放宽。 |
| X16-3.4-004 | /queue 查看 | 已有两条排队消息时 `/queue`。 | 列出位置与原文。 | S：`cli_commands.py:904 dispatch` 输出 position/text；T：`test_cli_commands.py::test_queue_parameter_errors_leave_queued_messages_intact` 包含队列保全。 | V。 |
| X16-3.4-005 | /queue remove | `/queue remove 1`，再用越界编号。 | 删除指定条目；错误不破坏队列。 | S：`cli_commands.py:907 dispatch` 检查 1-based 范围；T：`test_cli_experience_process.py::test_real_invalid_queue_position_does_not_cancel_an_active_turn`。 | V。 |
| X16-3.4-006 | /queue clear | 已有排队消息时清空。 | 只清未执行队列。 | S：`cli_commands.py:905 dispatch` 调 queued.clear；T：`test_cli_commands.py::test_during_run_queues_and_steers_via_public_handle`。 | V。 |
| X16-3.4-007 | /stop | 活动回合执行 `/stop`。 | 与 Esc 同一取消入口。 | S：`cli_commands.py:925 during_run` 与 `cli_input.py:1553 escape`；T：`test_cli_commands.py::test_during_run_queues_and_steers_via_public_handle`。 | V。 |
| X16-3.4-008 | 权限前暂停 stdin | 编写半条草稿时触发真实权限选择器。 | 旧 reader 暂停；同一时刻仅一位 stdin 消费者。 | S：`cli_input.py:1816 pause`、`cli_permissions.py:447 run_permission_dialog`；T：`test_cli_input.py::test_permission_pause_releases_stdin_and_retains_draft`、`test_reopen_settles_a_reader_paused_for_exclusive_input`。 | V。 |
| X16-3.4-009 | 权限后草稿 | 关闭权限选择器后继续输入。 | 草稿恢复，队列不丢失。 | S：`cli_input.py:1816 pause`、`:1742 read`；T：`test_cli_experience_process.py::test_real_pty_permission_picker_retains_busy_draft`。 | PTY 断言不能证明各物理终端焦点表现。 |
| X16-3.4-010 | @path 引用 | 输入 `读取 @src/a.py` 和带引号路径。 | 原生 resource_link，不预先嵌完整正文。 | S：`cli_input.py:105 file_reference`、`:120 prepare_input`；T：`test_cli_input.py::test_native_references_preserve_text_and_never_load_file_body`。 | 资源引用与 T03 @server:URI 分开识别。 |
| X16-3.4-011 | /attach 下一条 | `/attach src/a.py`，发送一次，再看附件表。 | 附件只附下一条用户消息。 | S：`cli_commands.py:848 dispatch`、`cli.py:3863` 准备后清空；T：`test_cli_startup_attach.py::test_startup_attachments_are_listed_and_sent_once`。 | V。 |
| X16-3.4-012 | /image 类型 | `/image valid.png`，再尝试文本文件。 | 添加图片；明显非图片给明确错误。 | S：`cli_commands.py:854 dispatch` 检查 mimeType；T：`test_cli_startup_attach.py::test_invalid_startup_attachment_reports_the_slash_command_error`。 | MIME 与实际图片解码还有下层校验；无真实视觉理解验证。 |
| X16-3.4-013 | /files | 已添加两个附件后 `/files`。 | 查看待发送附件。 | S：`cli_commands.py:859 dispatch` 输出 attachments；T：`test_cli_startup_attach.py::test_startup_attachments_are_listed_and_sent_once`。 | V。 |
| X16-3.4-014 | /detach | 添加后 `/detach` 再 `/files`。 | 清空待发送附件。 | S：`cli_commands.py:861 dispatch`；T：`test_cli_reopen_state.py::test_real_reopen_retains_attachments_retry_and_policy_with_native_validation` 为生命周期邻接证据。 | 本行 X16 仅 S，无独立本轮执行。 |
| X16-3.4-015 | 文件范围与存在 | 引用不存在文件、目录、未经授权外部路径。 | 拒绝；合法工作区文件可以附加。 | S：`cli_input.py:105 file_reference` strict resolve/is_file/授权根；T：`test_cli_input.py::test_reference_outside_workspace_is_rejected_before_run`。 | §6 的 /add-dir 已授权根扩展仍保留，不把 §3 简写读成撤销它。 |
| X16-3.4-016 | 图片模型能力 | 用 image_input=true/false/未知的模型声明发送图片。 | 是否发送取决于真实能力；未看见不能宣称已看见。 | S：`llm/capabilities.py:104 image_input_support`；T：`test_image_context.py::test_upload_without_confirmed_image_support_keeps_text_and_reports_unseen_image`。 | 属原生模型能力例外；未知能力不会虚构 Claude 等价。 |
| X16-3.4-017 | /retry 重校验 | 发送带文件请求；修改/删除附件后 `/retry`。 | 使用上条正文与附件路径，再按当前文件/权限校验。 | S：`cli_commands.py:899 dispatch`、`cli.py:3863 prepare_input`；T：`test_cli_reopen_state.py::test_real_reopen_retains_attachments_retry_and_policy_with_native_validation`。 | 重试与已接受 input_id 重放是不同语义；后者遵守冻结事实。 |

### §4.1 主题、每个颜色令牌及 fallback

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-4.1-001 | 四主题入口 | 分别使用 `--theme auto/dark/light/plain` 与 `/theme`。 | 四个值可选，主题立即用于输入/显示。 | S：`cli_commands.py:864 dispatch`、`cli_input.py:1076 set_theme`、`cli_renderer.py:745 set_theme`；T：`test_cli_welcome_exit.py::test_theme_command_updates_renderer_and_input_immediately`。 | V。 |
| X16-4.1-002 | auto 背景 | 设置不同 COLORFGBG 启动 auto。 | 选择对应暗/亮主题。 | S：`cli_theme.py:101 detect_background`；T：`test_cli_theme.py::test_auto_theme_reads_terminal_background`。 | 读取环境提示，不做物理像素背景探测；V。 |
| X16-4.1-003 | auto 无提示 | 清除或破坏 COLORFGBG。 | 未声明背景不虚构探测结果；实现默认暗。 | S：`cli_theme.py:101 detect_background`；T：`test_cli_theme.py::test_auto_theme_falls_back_to_dark_without_background_hint`。 | 这是当前 fallback，规范仅要求 auto 随背景；真实终端适配仍 V。 |
| X16-4.1-004 | plain | plain 下查看有粗体/斜体的回复。 | 无颜色与文字样式，输入交互保留。 | S：`cli_theme.py:175 _resolve_enabled`、`:226 ansi`、`:237 style_rules`；T：`test_cli_theme.py::test_plain_theme_emits_no_escape`、`test_cli_input_keys.py::test_narrow_terminal_cjk_and_no_color`。 | V；光标交互不等于禁止所有交互控制字节。 |
| X16-4.1-005 | NO_COLOR | 设置 NO_COLOR 后使用 dark/light。 | 不输出颜色/粗体/斜体等。 | S：`cli_theme.py:175 _resolve_enabled`；T：`test_cli_theme.py::test_no_color_environment_emits_no_escape`。 | 程序内部显式 color 测试参数另有覆盖，不当用户入口绕过。 |
| X16-4.1-006 | stdout 重定向 | 把普通输出重定向到文件。 | 无 ANSI 转义序列。 | S：`cli_theme.py:151 _stream_isatty`、`:175 _resolve_enabled`；T：`test_cli_theme.py::test_non_tty_stream_emits_no_escape`。 | 本行是样式输出路径；所有子程序原始字节不由此测试兜底。 |
| X16-4.1-007 | TERM=dumb | 设置 TERM=dumb 输出消息。 | 无转义序列样式。 | S：`cli_theme.py:175 _resolve_enabled`；T：`test_cli_theme.py::test_dumb_terminal_emits_no_escape`。 | V。 |
| X16-4.1-008 | truecolor | COLORTERM=truecolor/24bit 下显示令牌。 | 按 RGB 发 24 位色。 | S：`cli_theme.py:115 supports_truecolor`、`:142 color_code`；T：`test_cli_theme.py::test_truecolor_sequence_uses_24_bit_values`。 | V。 |
| X16-4.1-009 | Windows Terminal | 仅设置 WT_SESSION 显示令牌。 | 按 U01，启用 24 位色。 | S：`cli_theme.py:115 supports_truecolor`；T：`test_cli_theme.py::test_windows_terminal_session_enables_24_bit`。 | 环境模拟不是当前真实 Windows 终端色彩实测。 |
| X16-4.1-010 | 256 色 fallback | 无 truecolor 提示但支持颜色的终端显示令牌。 | 按 U01，转最接近的 xterm 256 色。 | S：`cli_theme.py:127 nearest_256`、`:142 color_code`；T：`test_cli_theme.py::test_fallback_sequence_uses_nearest_256_color`、`test_nearest_256_uses_xterm_cube_levels_and_grayscale`。 | V。 |
| X16-4.1-011 | claude | dark/light 分别看欢迎框与指示器。 | 两者 RGB 均 215,119,87。 | S：`cli_theme.py:50 DARK_TOKENS`、`:70 LIGHT_TOKENS`；T：`test_cli_theme.py::test_token_values_match_ui_md_4_1`。 | V；令牌名不代表产品改名。 |
| X16-4.1-012 | text | dark/light 查看正文。 | 255,255,255 / 0,0,0。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-013 | inactive | 比较用户回显与菜单说明。 | 153,153,153 / 102,102,102。 | S：`cli_theme.py:50 DARK_TOKENS`、`:70 LIGHT_TOKENS`；T：同上 token 值节点。 | V。 |
| X16-4.1-014 | subtle | 查看底部提示与分隔。 | 80,80,80 / 175,175,175。 | S：同上两令牌表；T：`test_cli_theme.py::test_token_values_match_ui_md_4_1`。 | V。 |
| X16-4.1-015 | suggestion | 选择一条菜单项。 | 177,185,249 / 87,105,247。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-016 | permission | 打开权限对话。 | 177,185,249 / 87,105,247。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-017 | promptBorder | 查看普通输入框。 | 136,136,136 / 153,153,153。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-018 | bashBorder | 进入 ! 模式。 | 253,93,177 / 255,0,135。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-019 | autoAccept | 切换 acceptEdits。 | 175,135,255 / 135,0,255。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-020 | planMode | 切换 plan 并显示计划框。 | 72,150,140 / 0,102,102。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-021 | success | 显示成功工具圆点。 | 78,186,101 / 44,122,57。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-022 | error | 显示失败工具与 full 标签。 | 255,107,128 / 171,43,63。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-023 | warning | 触发低上下文提示。 | 255,193,7 / 150,108,30。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-024 | diffAdded | 显示新增行背景。 | 34,92,43 / 105,219,124。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-025 | diffRemoved | 显示删除行背景。 | 122,41,54 / 255,168,180。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-026 | diffAddedWord | 显示一行内新词。 | 56,166,96 / 47,157,68。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-027 | diffRemovedWord | 显示一行内旧词。 | 179,89,107 / 209,69,75。 | S：同上两令牌表；T：同上 token 值节点。 | V。 |
| X16-4.1-028 | dark 代码 | dark 显示 Python 代码块。 | pygments monokai。 | S：`cli_theme.py:194 pygments_style`、`cli_renderer.py:1150 _finish_code`；T：`test_cli_theme.py::test_pygments_style_follows_theme`。 | V。 |
| X16-4.1-029 | light 代码 | light 显示同一代码块。 | pygments default。 | S：同上两函数；T：同上 pygments 节点。 | V。 |

### §4.2 欢迎框与输入区布局

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（含 Box 身份替换） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-4.2-001 | 欢迎框次数 | 新建交互会话后发送两轮，再退出。 | 启动输出一次欢迎框。 | S：`cli.py:3538 _print_terminal_header` 在交互初始化调用；T：`test_cli_welcome_exit.py::test_interactive_welcome_exit_and_empty_session`。 | 重开是新一轮终端初始化，不能据此断言整进程永远只打印一次；V。 |
| X16-4.2-002 | 边框与宽度 | 分别用 36、48、120 列查看欢迎框。 | 圆角 claude 色，宽度 min(终端宽度,60)。 | S：`cli.py:3487 format_welcome_box`；T：`test_cli_welcome_exit.py::test_welcome_box_lines_narrow_terminal_and_no_color`。 | 极端小于 4 列有实现下限，不作为常规终端视觉证据；V。 |
| X16-4.2-003 | 标题 | 查看第一条正文行。 | `✻ Welcome to Box Agent!`，符号 claude、标题粗体。 | S：`cli.py:3500 format_welcome_box`；T：同上 welcome 节点。 | Box 名称为身份例外；V。 |
| X16-4.2-004 | 帮助文字 | 查看标题后空行与帮助段。 | `/help for help, /status for your current setup`，按宽度换行，inactive。 | S：`cli.py:3460 _wrap_welcome_words`、`:3519 format_welcome_box`；T：同上 welcome 节点。 | V。 |
| X16-4.2-005 | cwd 与留白 | 在含中文的临时工作区启动。 | 帮助段后空行，再 `cwd: <路径>`，inactive。 | S：`cli.py:3520 format_welcome_box`；T：同上 welcome 节点核对 cwd/宽度。 | 超长 cwd 当前省略，不推断完整视觉路径可见；V。 |
| X16-4.2-006 | 版本位置 | 查看欢迎框，再 `/status`、`/version`、`--version`。 | 框内无版本；状态、既有显式版本入口均保留。 | S：`cli.py:3487 format_welcome_box` 无版本插值，`cli_commands.py:570 dispatch` 保留 /version；41bf 缺字段，`714f972` 的 `:628–632` 新增 version。T：welcome 节点仅证明框内无版本；E-STATUS 两实际消费者均得到与包一致的 version，/context 字典原样。 | 修前缺口与修后 E-STATUS 分开记录；未将修复说成全 UI 已实测。 |
| X16-4.2-007 | 恢复重放 | 恢复已有用户/助手会话。 | 欢迎后按消息格式重放。 | S：`cli.py:3566 _replay_resumed_session`；T：`test_cli_welcome_exit.py::test_replay_resumed_session_echoes_user_messages`。 | 不把模型重新生成当恢复；V。 |
| X16-4.2-008 | 输入边框 | 查看空输入与长输入。 | 占满终端宽度、圆角 promptBorder。 | S：`cli_input.py:1112 _top_border_fragments`、`:1198 _install_menus`；T：`test_cli_input_keys.py::test_above_input_region_order_border_and_indicator`。 | V。 |
| X16-4.2-009 | 提示符与续行 | 输入多行，清空后观察。 | `> `，续行与正文起点对齐，无 placeholder。 | S：`cli_input.py:1107 _prompt_fragments`、`:1742 read`；T：`test_cli_input.py::test_multiline_and_interrupt_use_one_prompt`。 | 空白区域/字体位置未物理观察；V。 |
| X16-4.2-010 | 上方顺序 | 同时有两条队列、已开 Todo 与运行指示器。 | 队列每条一行 inactive → Todo → 指示器 → 输入框。 | S：`cli_input.py:816 format_queued_messages`、`:1198 _install_menus`；T：`test_cli_input_keys.py::test_above_input_region_order_border_and_indicator`。 | 只验证布局树和片段，不宣称渲染坐标完全一致；V。 |

### §4.3 底栏与快捷键面板

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-4.3-001 | 默认标签 | default 模式且无菜单时观察底栏。 | `⏸ manual mode · ? for shortcuts`，inactive。 | S：`cli_input.py:734 format_footer_line`；T：`test_cli_input_keys.py::test_shift_tab_cycles_host_modes_and_updates_footer_label`。 | V。 |
| X16-4.3-002 | acceptEdits 标签 | 切换 acceptEdits。 | `⏵⏵ accept edits(shift+tab)` autoAccept，括号部分 inactive。 | S：`cli_input.py:86 _MODE_LABELS`、`:734 format_footer_line`；T：同上模式节点。 | V。 |
| X16-4.3-003 | plan 标签 | 切换 plan。 | `⏸ plan mode(shift+tab)` planMode，括号部分 inactive。 | S：同上标签/底栏函数；T：同上模式节点。 | V。 |
| X16-4.3-004 | full 标签 | 在明确允许 full 的会话切换。 | `⏵⏵ bypass permissions(shift+tab)` error，括号部分 inactive。 | S：`cli_input.py:86 _MODE_LABELS`；T：`test_cli_input_keys.py::test_shift_tab_includes_full_mode_when_host_provides_it`。 | V。 |
| X16-4.3-005 | 自动压缩阈值 | 用夹具显示剩余 20%、19%。 | 仅不足 20% 时出现 `Context left until auto-compact: N%`，warning。 | S：`cli_input.py:754 format_footer_line`；T：`test_cli_input_keys.py::test_context_low_footer_messages`。 | 数据来自实际上下文服务；V。 |
| X16-4.3-006 | 手动压缩提示 | 关闭 auto compact，再令剩余 19%。 | `Context low (N% remaining) · Run /compact to compact & continue`。 | S：`cli_input.py:758 format_footer_line`；T：同上 context 节点。 | 窄终端实现可换行，V。 |
| X16-4.3-007 | Ctrl+C 临时提示 | 空输入第一次 Ctrl+C。 | 左侧临时 `Press Ctrl-C again to exit`。 | S：`cli_input.py:1332 _set_exit_prompt`、`:734 format_footer_line`；T：`test_cli_input_keys.py::test_ctrl_c_idle_clears_input_or_prompts_then_exits`。 | V。 |
| X16-4.3-008 | Ctrl+D 临时提示 | 空输入第一次 Ctrl+D。 | 左侧临时 `Press Ctrl-D again to exit`。 | S：同上临时状态/底栏；T：`test_cli_input_keys.py::test_ctrl_d_deletes_char_when_nonempty_and_exits_within_800ms_when_empty`。 | V。 |
| X16-4.3-009 | 快捷面板列与色 | 宽终端输入 `?`，再缩窄窗口。 | 三列，inactive；窄宽度不越界。 | S：`cli_input.py:771 format_shortcuts_panel` 优先三列、不足退为两/一列；T：`test_cli_input_keys.py::test_question_mark_toggles_shortcuts_panel_when_empty_and_types_when_nonempty`、`test_narrow_terminal_cjk_and_no_color`。 | 规范写三列，窄屏降列为当前可观察实现，V。 |
| X16-4.3-010 | ! 提示文案 | 打开 `?` 面板查该项。 | `! for bash mode`。 | S：`cli_input.py:72 SHORTCUT_PANEL_ITEMS`；T：上述问号面板节点。 | V。 |
| X16-4.3-011 | / 提示文案 | 同上查 `/`。 | `/ for commands`。 | S：同一常量；T：上述问号面板节点。 | V。 |
| X16-4.3-012 | @ 提示文案 | 同上查 `@`。 | `@ for file paths`。 | S：同一常量；T：上述问号面板节点。 | V。 |
| X16-4.3-013 | Esc 提示文案 | 同上查 Esc。 | `esc to interrupt`。 | S：同一常量；T：上述问号面板节点。 | V。 |
| X16-4.3-014 | 双 Esc 提示文案 | 同上查双 Esc。 | `double tap esc to clear input`。 | S：同一常量；T：上述问号面板节点。 | 空输入回退选择器仍是 U20，不以此标签代替。 |
| X16-4.3-015 | Shift+Tab 文案 | 同上查模式提示。 | `shift + tab to cycle modes`。 | S：同一常量；T：上述问号面板节点。 | V。 |
| X16-4.3-016 | Ctrl+R 文案 | 同上查搜索提示。 | `ctrl + r to search history`。 | S：同一常量；T：上述问号面板节点。 | V。 |
| X16-4.3-017 | Ctrl+O 文案 | 同上查展开提示。 | `ctrl + o to expand`。 | S：同一常量；T：上述问号面板节点。 | V。 |
| X16-4.3-018 | Ctrl+T 文案 | 同上查 Todo 提示。 | `ctrl + t to show todos`。 | S：同一常量；T：上述问号面板节点。 | V。 |
| X16-4.3-019 | 换行文案 | 同上查反斜线提示。 | `\⏎ for newline`。 | S：同一常量；T：上述问号面板节点。 | V。 |
| X16-4.3-020 | Alt+P 文案 | 同上查模型提示。 | `alt + p to switch model`。 | S：同一常量；T：上述问号面板节点。 | V。 |
| X16-4.3-021 | 不常驻模型 | 切换 Agent/model/effort，检查底栏再 `/status`。 | 不把三项常驻底栏，仅状态/选择器查看。 | S：`cli_input.py:734 format_footer_line` 只含模式、上下文和临时提示；T：`test_cli_input_keys.py::test_shift_tab_cycles_host_modes_and_updates_footer_label`。 | 未对所有宿主自定义 status 回调作视觉保证；V。 |

### §4.4 消息、Markdown、思考与错误

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-4.4-001 | 用户回显 | 提交一条短请求。 | `> ` + 原文，inactive。 | S：`cli_renderer.py:800 render_user_echo`；T：`test_cli_renderer.py::test_terminal_renderer_user_echo_multiline_and_tokens`；E4a-render。 | V。 |
| X16-4.4-002 | 用户多行 | 提交两行中文。 | 续行缩进两格。 | S：同上 render_user_echo；T：同上用户回显节点；E4a-render。 | V。 |
| X16-4.4-003 | 助手前缀 | 生成两行回复。 | 首行 `● ` 为 text，后续两格。 | S：`cli_renderer.py:970 _emit_assistant_line`；T：`test_cli_renderer.py::test_terminal_renderer_markdown_elements_and_tokens`；E4a-render。 | V。 |
| X16-4.4-004 | 完整行流式 | 把标题、粗体和代码 fence 分割到多个增量块。 | 完整行后渲染，不泄露半段 Markdown 标记。 | S：`cli_renderer.py:1183 _content` 按换行缓存；T：`test_cli_renderer.py::test_terminal_renderer_streaming_chunks_code_block_and_table`；E4a-render。 | 真实网络节奏/闪烁未观察，V。 |
| X16-4.4-005 | 标题 | 回复 `# Heading`。 | 标题粗体。 | S：`cli_renderer.py:1086 _markdown_non_table`；T：`test_cli_renderer.py::test_terminal_renderer_markdown_elements_and_tokens`；E4a-render。 | V。 |
| X16-4.4-006 | 粗体 | 回复 `**bold**`。 | 正文粗体。 | S：`cli_renderer.py:984 _render_inline`；T：同上 Markdown 节点；E4a-render。 | V。 |
| X16-4.4-007 | 斜体 | 回复 `*italic*`。 | 正文斜体。 | S：同上 _render_inline；T：同上 Markdown 节点；E4a-render。 | V。 |
| X16-4.4-008 | 行内代码 | 回复反引号包裹的 code。 | permission 色。 | S：同上 _render_inline；T：同上 Markdown 节点；E4a-render。 | V。 |
| X16-4.4-009 | 链接 | 回复带标签和 URL 的 Markdown 链接。 | 标签下划线。 | S：`cli_renderer.py:990 _render_inline`，另以 inactive 显示 URL；T：同上 Markdown 节点；E4a-render。 | URL 附显为当前行为，不声称 Claude 额外文案一致；V。 |
| X16-4.4-010 | 无序列表 | 回复 `-`、`*` 和两层嵌套列表。 | 规范化 `-`，每层两格。 | S：`cli_renderer.py:1112 _markdown_non_table`；T：同上 Markdown 节点；E4a-render。 | V。 |
| X16-4.4-011 | 有序列表 | 回复两层编号列表。 | 保留编号，层级两格缩进。 | S：同上列表分支；T：同上 Markdown 节点包含编号断言；E4a-render。 | 深层组合仅源码依据，V。 |
| X16-4.4-012 | 引用 | 回复 `> Quoted text`。 | `▎ ` inactive 引用前缀。 | S：`cli_renderer.py:1101 _markdown_non_table`；T：同上 Markdown 节点；E4a-render。 | V。 |
| X16-4.4-013 | 表格 | 输出中英文双列表格，再用窄终端。 | 常规表格以 `│` 与 `─` 绘制。 | S：`cli_renderer.py:1006 _flush_table`；T：`test_cli_renderer.py::test_terminal_renderer_streaming_chunks_code_block_and_table`、`test_terminal_renderer_wide_multicolumn_table_falls_back_to_vertical_list`；E4a-render。 | 当前超宽表退为纵向列表，规范未逐项定义窄屏形态；V。 |
| X16-4.4-014 | 代码块 | 输出 Python fence。 | 无边框，按主题高亮，前后各空一行。 | S：`cli_renderer.py:1150 _finish_code`；T：`test_cli_renderer.py::test_terminal_renderer_streaming_chunks_code_block_and_table`；E4a-render。 | V。 |
| X16-4.4-015 | 思考折叠 | 接收多块 ThinkingEvent。 | 默认仅一次 `✻ Thinking…`，inactive 斜体。 | S：`cli_renderer.py:1735 render` 的 ThinkingEvent 分支；T：`test_cli_renderer.py::test_terminal_renderer_thinking_collapsed_and_toggle_expand`；E4a-render。 | 无真实模型思考内容作比对，V。 |
| X16-4.4-016 | 思考展开 | 思考结束后 Ctrl+O。 | 全文以 inactive 斜体显示。 | S：`cli_renderer.py:1694 toggle_details`；T：同上 thinking 节点；E4a-render。 | V；不把模型隐藏推理要求扩成额外采集。 |
| X16-4.4-017 | 中断文案 | 收到 CANCELLED 完成事件。 | `  ⎿  Interrupted by user`，error。 | S：`cli_renderer.py:1735 render` 的 DoneEvent 分支；T：`test_cli_renderer.py::test_terminal_renderer_interrupt_and_error_lines`；E4a-render。 | V。 |
| X16-4.4-018 | API/运行错误 | 由服务返回含原因/下一步的 ErrorEvent。 | `● ` + error 文案，给出可执行下一步。 | S：`cli_renderer.py:1203 _render_error_lines` 原样呈现 event.message；T：同上 error 节点输入含 retry/check-status 建议；E4a-render。 | 渲染器不自动生成建议，不能据该夹具声称所有后端错误均有下一步；待整体审查核验，不在 X16 修复。 |
| X16-4.4-019 | 上下文已满 | 返回 context_length_exceeded 错误。 | `Context limit reached · /compact or /clear to continue`。 | S：`cli_renderer.py:429 _is_context_limit_error`、`:1903 render` 错误分支；T：同上 error 节点；E4a-render。 | V。 |

### §4.5 运行指示器

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-4.5-001 | 所在位置与单行 | 启动一个受控运行。 | 输入框上方单行 `<符号> <动词>… (… · esc to interrupt)`。 | S：`cli_input.py:1211 _install_menus`、`cli_renderer.py:952 format_indicator`；T：`test_cli_input_keys.py::test_above_input_region_order_border_and_indicator`。 | V。 |
| X16-4.5-002 | 帧序列 | 用可控时钟观察十帧。 | `· ✢ ✳ ✶ ✻ ✽` 后反向循环。 | S：`cli_renderer.py:291 SPINNER_FRAMES`；T：`test_cli_renderer.py::test_terminal_renderer_running_indicator_spinner_verbs_and_tokens`；E4a-render。 | 时钟断言不等于动画观感，V。 |
| X16-4.5-003 | 120ms | 将时钟从 0 推到 0.12 秒。 | 每 120ms 切一帧。 | S：`cli_renderer.py:293 SPINNER_INTERVAL_SECONDS`、`:934 _indicator_parts`；T：同上 indicator 节点；E4a-render。 | 真实调度/终端刷新率未测。 |
| X16-4.5-004 | 静态 fallback | 开 reduced motion 或 plain。 | 固定 `✻`。 | S：`cli_renderer.py:939 _indicator_parts`；T：`test_cli_renderer.py::test_terminal_renderer_indicator_reduced_motion_and_no_color`；E4a-render。 | V。 |
| X16-4.5-005 | Thinking | 进入思考阶段。 | `Thinking…`，claude。 | S：`cli_renderer.py:295 _ACTIVITY_VERBS`、`:905 _indicator_verb`；T：indicator 节点；E4a-render。 | V。 |
| X16-4.5-006 | Responding | 接收正文增量。 | `Responding…`，claude。 | S：同上活动映射与 render；T：indicator 节点；E4a-render。 | V。 |
| X16-4.5-007 | Running | 工具或 child 活动。 | `Running…`，claude。 | S：同上活动映射与 render；T：indicator 节点含 ToolCallStart/SubAgentEvent；E4a-render。 | V。 |
| X16-4.5-008 | Compacting | 开始压缩。 | `Compacting conversation…`，claude。 | S：`cli_renderer.py:905 _indicator_verb`、`:1854 render`；T：indicator 节点；E4a-render。 | 仅卸载完成时仍按 §4.9 区分事实。 |
| X16-4.5-009 | 秒数与色 | 受控时钟从 0 到 3.2 秒。 | 显示 `3s`，括号 inactive。 | S：`cli_renderer.py:934 _indicator_parts`、`:961 indicator_fragments`；T：indicator 节点；E4a-render。 | 取整数 elapsed，不伪造耗时来源；V。 |
| X16-4.5-010 | 输入 token | 只提供 prompt_tokens=1200。 | `↑ 1.2k tokens`。 | S：`cli_renderer.py:917 _indicator_token_segment`、`:318 _format_token_count`；T：indicator 节点；E4a-render。 | 原生 usage 字段来源；非 Claude 账单对照。 |
| X16-4.5-011 | 输出 token | 提供 completion_tokens=450。 | `↓ 450 tokens`。 | S：同上 token 函数；T：indicator 节点；E4a-render。 | V。 |
| X16-4.5-012 | 1000 边界/缺数据 | 分别提供 1000、1200、无 usage。 | 1000 不缩写，>1000 用一位小数 k，无数据省略该段。 | S：`cli_renderer.py:318 _format_token_count`、`:917 _indicator_token_segment`；T：indicator 与 reduced-motion 两节点；E4a-render。 | 不把无数据写成已知 0。 |
| X16-4.5-013 | 结束消失 | 发送 END_TURN 后检查指示器与输出。 | 指示器消失，无额外“完成” toast。 | S：`cli_renderer.py:934 _indicator_parts`、render DoneEvent；T：indicator 与 interrupt/error 节点；E4a-render。 | 正常助手正文保留，不等于禁止任务自身回复；V。 |

### §4.6 每类工具、结果与 MCP 折叠

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（显示名规范） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-4.6-001 | 调用行结构 | 发出含主参数的 ToolCallStart。 | `● 显示名(主参数)`。 | S：`cli_renderer.py:1213 format_tool_call_line`；T：`test_cli_renderer_tools.py::test_tool_call_line_states_newlines_and_narrow_truncation`。 | 无主参数时实现省略空括号；V。 |
| X16-4.6-002 | 运行圆点 | 工具开始尚未完成。 | inactive 圆点闪烁。 | S：`cli_renderer.py:1230 format_tool_call_line`、`:1241 running_tool_lines`；T：同上调用行节点。 | reduced motion 不闪烁；实际终端是否呈现 blink 为 V。 |
| X16-4.6-003 | 成功圆点 | 工具返回 success=true。 | success 色。 | S：`cli_renderer.py:1226 format_tool_call_line`；T：同上调用行节点。 | V。 |
| X16-4.6-004 | 失败圆点 | 工具返回 success=false。 | error 色。 | S：`cli_renderer.py:1228 format_tool_call_line`；T：同上调用行节点。 | V。 |
| X16-4.6-005 | 名称样式 | 对照调用名和参数样式。 | 显示名粗体。 | S：`cli_renderer.py:1232 format_tool_call_line`；T：同上调用行节点。 | plain/NO_COLOR 去掉样式；V。 |
| X16-4.6-006 | 主参数选择 | 分别发 command/path/query/url 参数的工具事件。 | 取相应主参数。 | S：`cli_renderer.py:529 _extract_tool_main_arg`；T：`test_cli_renderer_tools.py::test_tool_call_line_states_newlines_and_narrow_truncation`。 | 不更改传给工具/模型的真实参数。 |
| X16-4.6-007 | 参数换行 | command 包含 CRLF/LF。 | 显示时替换为空格。 | S：`cli_renderer.py:553 _extract_tool_main_arg`；T：同上调用行节点使用多行命令。 | V。 |
| X16-4.6-008 | 参数截断 | 40/60 列下显示长中文命令。 | 主参数末端 `…`，不越显示宽度。 | S：`cli_renderer.py:1236 format_tool_call_line`；T：同上节点含 40/60 列 CJK 断言。 | V。 |
| X16-4.6-009 | bash | 调用注册名 bash。 | Bash。 | S：`cli_renderer.py:439 TOOL_DISPLAY_NAMES`、`:512 tool_display_name`；T：`test_cli_renderer_tools.py::test_tool_display_name_mapping_and_mcp`。 | 仅显示映射，工具接口不改。 |
| X16-4.6-010 | read_file | 调用 read_file。 | Read。 | S：同一映射表与函数；T：同上 mapping 节点。 | V。 |
| X16-4.6-011 | write_file / write | 调用写入工具/兼容显示名。 | Write。 | S：同一映射表含 write_file、write；T：mapping 节点明确 write_file，write 别名为 S。 | 不把别名存在推断成所有入口均注册。 |
| X16-4.6-012 | edit_file / edit | 调用单段编辑工具。 | Update。 | S：同一映射表含 edit_file、edit；T：mapping 节点明确 edit_file。 | V。 |
| X16-4.6-013 | append_file | 调用追加工具。 | Update。 | S：同一映射表；T：mapping 节点包含 append_file。 | V。 |
| X16-4.6-014 | staged_file_write | 调用受管分阶段写入。 | 编辑类显示 Update。 | S：同一映射表及 `_EDIT_TOOLS`；T：`test_cli_renderer_tools.py::test_read_write_search_bash_and_error_result_summaries` 为结果组，映射本身以 S 为准。 | 原生工具，不虚构 Claude 同名工具。 |
| X16-4.6-015 | search_files | 调用文件搜索。 | Search。 | S：同一映射表；T：mapping 节点包含 search_files。 | V。 |
| X16-4.6-016 | grep | 调用 grep 注册名。 | Search。 | S：同一映射表；T：mapping 节点包含 grep。 | V。 |
| X16-4.6-017 | glob | 调用 glob 注册名。 | Search。 | S：同一映射表；T：mapping 节点包含 glob。 | V。 |
| X16-4.6-018 | web_search | 调用网页搜索，即使携带 hosted server 元数据。 | Web Search。 | S：`cli_renderer.py:512 tool_display_name` 先查内置映射；T：mapping 节点包含 hosted-web-search。 | 不误判普通 MCP。 |
| X16-4.6-019 | web_fetch | 调用网页读取。 | Fetch。 | S：同一映射表；T：mapping 节点包含 web_fetch。 | V。 |
| X16-4.6-020 | web_extract | 调用原生网页提取。 | 按抓取类显示 Fetch。 | S：同一映射表；T：mapping 节点包含 web_extract 与 server_name。 | 原生注册名保留，不改 API。 |
| X16-4.6-021 | sub_agent | 发出子代理调用。 | Task。 | S：同一映射表；T：mapping 节点包含 sub_agent。 | P02 类型/局部策略是后端原生协议，不在这里改名。 |
| X16-4.6-022 | todo_write | 写入待办。 | Update Todos。 | S：同一映射表；T：mapping 节点包含 todo_write。 | V。 |
| X16-4.6-023 | 普通 MCP | 用真实 server_name/tool_id 的 MCP 工具结果。 | `<服务器> - <工具> (MCP)`。 | S：`cli_renderer.py:481 _parse_mcp_identity`、`:512 tool_display_name`；T：mapping 节点覆盖 `mcp:server/tool` 与 `mcp__server__tool`。 | 不能仅凭同名字符串冒认其他 Session owner；T03 后端已保留归属。 |
| X16-4.6-024 | 未列出工具 | 使用 execute_code/plan_read/memory_search/publish_artifact。 | 原名显示。 | S：`cli_renderer.py:527 tool_display_name` 返回 tool_name；T：mapping 节点逐项断言。 | Python/其他原生能力不伪造 Claude 等价。 |
| X16-4.6-025 | 结果缩进 | 返回多行结果。 | 首行 `  ⎿  `，续行五格。 | S：`cli_renderer.py:457 _RESULT_PREFIX`、`:1448 _emit_result_lines`；T：`test_cli_renderer_tools.py::test_read_write_search_bash_and_error_result_summaries`。 | V。 |
| X16-4.6-026 | 默认三行折叠 | 普通工具返回六行。 | 显示前三行，余下 `… +N lines (ctrl+o to expand)` inactive。 | S：`cli_renderer.py:459 _DEFAULT_COLLAPSED_LINES`、`:1448 _emit_result_lines`；T：同上 summaries 节点。 | read/write/diff/Todo 的明确专用格式不受该通用三行替代。 |
| X16-4.6-027 | 展开全部 | 对折叠结果 Ctrl+O。 | 展开完整结果。 | S：`cli_renderer.py:1694 toggle_details`；T：`test_cli_renderer_tools.py::test_edit_diff_truncation_and_expand`。 | 终端历史已打印内容不会被物理擦除，V。 |
| X16-4.6-028 | Read 摘要 | read_file 返回含行数的成功结果。 | `Read N lines`，默认不显示正文。 | S：`cli_renderer.py:1544 _render_tool_result_body`；T：summaries 节点。 | 展开时可显示正文；没有“读过所有行”的额外推断。 |
| X16-4.6-029 | Write 摘要 | 写入 12 行，查看默认与展开。 | `Wrote N lines to path` + 前 10 行。 | S：`cli_renderer.py:1558 _render_tool_result_body`、`:460 _WRITE_PREVIEW_LINES`；T：summaries 节点。 | V；传入内容缺失时采用结果字段，不捏造文本。 |
| X16-4.6-030 | Update 摘要 | 编辑一处增加两行、删除一行。 | `Updated path with N additions and M removals` + diff。 | S：`cli_renderer.py:1580 _render_tool_result_body`；T：`test_cli_renderer_tools.py::test_edit_diff_line_numbers_backgrounds_word_diff_hunks_and_rejected`。 | V。 |
| X16-4.6-031 | 文件搜索摘要 | glob 或 files_only 返回三文件。 | `Found N files`。 | S：`cli_renderer.py:1613 _render_tool_result_body`；T：summaries 节点。 | V。 |
| X16-4.6-032 | 行搜索摘要 | 搜索返回三匹配行。 | `Found N lines`。 | S：同上搜索结果分支；T：summaries 节点。 | 不把 files 与 matches 数混称。 |
| X16-4.6-033 | 命令输出 | Bash 返回多行普通文本。 | 按原文展示，使用通用折叠。 | S：`cli_renderer.py:1640 _render_tool_result_body`；T：summaries 节点。 | 这里核对字符串，不承诺第三方程序任意原始字节编码。 |
| X16-4.6-034 | 无输出 | Bash 成功但空正文。 | `(No content)`。 | S：同上空文本分支；T：summaries 节点。 | 空结果不等于没有实际执行。 |
| X16-4.6-035 | 失败结果 | success=false，错误有多行。 | `Error: 信息`，error 色。 | S：`cli_renderer.py:1500 _render_tool_result_body`；T：summaries 节点。 | V；取消/权限拒绝保留原失败事实。 |
| X16-4.6-036 | MCP 连续分组 | 同服务器连续两次调用，再切另一类事件。 | `Called server N times`。 | S：`cli_renderer.py:1674 _flush_mcp_group`；T：`test_cli_renderer_tools.py::test_mcp_consecutive_calls_folding_and_expand`。 | 单次仍显示普通工具卡；V。 |
| X16-4.6-037 | MCP 分组展开 | 对上述组 Ctrl+O。 | 展开该组各调用与完整结果。 | S：`cli_renderer.py:1701 toggle_details` 的 mcp_group 分支；T：同上 MCP 节点。 | V。 |

### §4.7 diff、Todo 与计划批准

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-4.7-001 | diff 行结构 | 对含第 9/10/100 行的编辑显示 diff。 | 右对齐行号、`+`/`-`/空格、正文。 | S：`cli_renderer.py:1285 format_diff_lines`；T：`test_cli_renderer_tools.py::test_edit_diff_line_numbers_backgrounds_word_diff_hunks_and_rejected`。 | V。 |
| X16-4.7-002 | 新增行背景 | 增加一整行。 | diffAdded 背景覆盖新增行。 | S：`cli_renderer.py:1335 format_diff_lines` add 分支；T：同上 diff 节点。 | V。 |
| X16-4.7-003 | 删除行背景 | 删除一整行。 | diffRemoved 背景。 | S：`cli_renderer.py:1321 format_diff_lines` del 分支；T：同上 diff 节点。 | V。 |
| X16-4.7-004 | 新词背景 | 单行替换一个词。 | 新增片段 diffAddedWord。 | S：`cli_renderer.py:1255 _style_diff_text_with_words`；T：同上 diff 节点。 | V。 |
| X16-4.7-005 | 旧词背景 | 同上查看旧行。 | 删除片段 diffRemovedWord。 | S：同上 word-diff 函数；T：同上 diff 节点。 | V。 |
| X16-4.7-006 | 三行上下文 | 两处相距较远的修改。 | 每块前后各保留三行上下文。 | S：`cli_renderer.py:562 _compute_diff_rows`、`:462 _DIFF_CONTEXT_LINES`；T：同上 diff 节点。 | 文件端点不足三行时只显示实际存在行。 |
| X16-4.7-007 | 块分隔 | 同上两个远距块。 | 块间 `...`。 | S：`cli_renderer.py:1315 format_diff_lines` sep 分支；T：同上 diff 节点。 | V。 |
| X16-4.7-008 | 拒绝 diff | 否决 workspace_edit。 | 仍可看到提议 diff，降为 inactive。 | S：`cli_renderer.py:1509 _render_tool_result_body`、`:1285 format_diff_lines(rejected=True)`；T：同上 diff 节点。 | 不把显示提议 diff 当文件已改。 |
| X16-4.7-009 | Todo 调用名 | 调用 todo_write。 | `● Update Todos`。 | S：`cli_renderer.py:439 TOOL_DISPLAY_NAMES`；T：`test_cli_renderer_tools.py::test_todo_write_three_states_and_ctrl_t_panel`。 | V。 |
| X16-4.7-010 | Todo pending | 添加 pending 任务。 | `☐ 内容`。 | S：`cli_renderer.py:1354 format_todo_item`；T：同上 Todo 节点。 | V。 |
| X16-4.7-011 | Todo in_progress | 将任务改进行中。 | `☐ 内容` 粗体。 | S：同上 Todo 函数；T：同上 Todo 节点。 | V。 |
| X16-4.7-012 | Todo completed | 将任务改完成。 | `☒ 内容` inactive、删除线。 | S：同上 Todo 函数；T：同上 Todo 节点。 | plain 保留符号，去掉删除线样式；V。 |
| X16-4.7-013 | Todo 面板上限 | 添加七项再 Ctrl+T。 | 最多五项，末行 `… +2 more`。 | S：`cli_renderer.py:1365 format_todo_panel`；T：同上 Todo 节点、`test_cli_permission_dialogs.py::test_ctrl_t_todo_panel_uses_renderer_format_todo_panel_with_ansi`。 | V。 |
| X16-4.7-014 | 计划框 | 提供 pending 真实计划快照。 | planMode 圆角框，Markdown 正文。 | S：`cli_renderer.py:1383 format_plan_box`；T：`test_cli_permission_dialogs.py::test_plan_snapshot_renders_plan_mode_box_and_three_options`。 | 当前正文逐行用 inline Markdown；复杂表格/fence 在计划框的完整视觉兼容未实测，不与普通消息 Markdown 混为已覆盖。 |
| X16-4.7-015 | 计划步骤 | 快照含两条有状态步骤。 | 显示真实步骤，不捏造。 | S：`cli_renderer.py:1402 format_plan_box` 读取 steps；T：同上 plan-snapshot 节点。 | V。 |
| X16-4.7-016 | 计划验证项 | 快照带 verification 列表。 | 显示真实验证项。 | S：`cli_renderer.py:1416 format_plan_box`；T：同上 plan-snapshot 节点。 | V。 |
| X16-4.7-017 | 计划问题行 | 计划进入待批准。 | `Would you like to proceed?`。 | S：`cli_renderer.py:473 PLAN_APPROVAL_QUESTION`、`:1436 format_plan_approval_prompt`；T：`test_cli_permission_dialogs.py::test_plan_approval_chooser_renders_three_options_default_and_keys`。 | V。 |
| X16-4.7-018 | 批准并自动编辑 | 在计划选择器选 1。 | `Yes, and auto-accept edits`，批准并切 acceptEdits。 | S：`cli_input.py:913 apply_plan_approval_choice`；T：`test_cli_permission_dialogs.py::test_plan_approval_three_options_and_controller_mapping`、`test_interactive_turn_end_wires_plan_approval_chooser_and_applies_choice`。 | V；不能借此扩大沙箱根。 |
| X16-4.7-019 | 批准逐次编辑 | 在计划选择器选 2。 | `Yes, manually approve edits`，批准并保持/切 default。 | S：`cli_input.py:918 apply_plan_approval_choice`；T：同上三选项映射节点。 | V。 |
| X16-4.7-020 | 拒绝继续规划 | 在计划选择器选 3 或取消。 | `No, keep planning`，等同 `/deny`，回输入。 | S：`cli_input.py:921 apply_plan_approval_choice`、`cli_commands.py:830 dispatch`；T：同上三选项映射节点。 | V。 |
| X16-4.7-021 | 普通回复非完成计划 | plan 模式只返回普通正文，不写完成计划。 | 普通回复不能冒充计划执行完成。 | S：`cli_renderer.py:1875 render` 只有 PlanSnapshotEvent 驱动计划框/审批；T：`test_cli_renderer_tools.py::test_plan_write_tool_result_renders_plan_box_without_duplicate_options` 覆盖工具与快照去重。 | 此 T 不是全部计划状态机证明；共享计划完成语义留原服务测试，不凭外观判完成。 |

### §4.8 权限对话与持久规则批准

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范／T02 原生补充） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-4.8-001 | 位置与边框 | 工具请求权限时查看输入区。 | 输入位置圆角 permission 边框，标题粗体。 | S：`cli_permissions.py:320 format_permission_dialog_fragments`、`:447 run_permission_dialog`；T：`test_cli_permission_dialogs.py::test_permission_dialog_height_limit_on_24_row_terminal`、`test_narrow_terminal_long_diff_folding_and_plain_theme`。 | V。 |
| X16-4.8-002 | Bash 标题 | 危险命令请求 permission。 | Bash command。 | S：`cli_permissions.py:71 permission_dialog_title`；T：`test_cli_permission_dialogs.py::test_permission_dialog_digit_key_direct_select_and_session_grant`。 | V。 |
| X16-4.8-003 | Edit 标题 | workspace_edit operation=edit。 | Edit file。 | S：同上 title 函数；T：`test_cli_permission_dialogs.py::test_workspace_edit_dialog_displays_update_with_diff_and_create`。 | V。 |
| X16-4.8-004 | Create 标题 | workspace_edit operation=create。 | Create file。 | S：同上 title 函数；T：同上 workspace-edit 节点。 | V。 |
| X16-4.8-005 | Fetch 标题 | web_fetch 或 network scope 请求。 | Fetch。 | S：`cli_permissions.py:85 permission_dialog_title`；T：现有权限格式测试为关联入口，精确分支以 S 为据。 | X16 未独立执行 Fetch 对话；V。 |
| X16-4.8-006 | MCP 标题 | 携带 server/tool identity 的请求。 | `server - tool (MCP)`。 | S：`cli_permissions.py:87 permission_dialog_title` 复用 `cli_renderer.py:512 tool_display_name`；T：`test_cli_renderer_tools.py::test_tool_display_name_mapping_and_mcp`。 | 标题测试不替代实际 MCP 授权协议；V。 |
| X16-4.8-007 | 其他工具标题 | 对未映射工具发请求。 | 使用工具显示名。 | S：同上 title/display-name 函数，缺工具名时才用 scope/Permission；T：mapping 节点包含未列出工具。 | 原生工具例外；V。 |
| X16-4.8-008 | 命令正文 | command 含多行与长参数。 | 命令缩进两格，按宽度显示。 | S：`cli_permissions.py:367 format_permission_dialog_fragments`；T：`test_cli_permission_dialogs.py::test_permission_dialog_narrow_terminal_wraps_options_and_keeps_esc_visible`。 | V。 |
| X16-4.8-009 | 文件正文 | 编辑/创建请求含路径和 diff。 | 显示文件路径与提议 diff。 | S：`cli_permissions.py:344 format_permission_dialog_fragments`；T：`test_cli_permission_dialogs.py::test_workspace_edit_dialog_displays_update_with_diff_and_create`。 | 长 diff 会按可用高度折叠，未确认前不称已编辑。 |
| X16-4.8-010 | 说明文字 | 请求含 reason。 | 正文下方 inactive 说明。 | S：`cli_permissions.py:393 format_permission_dialog_fragments`；T：`test_cli_permission_dialogs.py::test_permission_dialog_sanitizes_control_chars_and_escape_sequences`。 | 控制字符净化不等于修改原审批规则；V。 |
| X16-4.8-011 | 问题行 | 查看任意权限框。 | `Do you want to proceed?`。 | S：`cli_permissions.py:405 format_permission_dialog_fragments` 使用 PERMISSION_QUESTION；T：`test_cli_permission_dialogs.py::test_permission_dialog_digit_key_direct_select_and_session_grant`。 | V。 |
| X16-4.8-012 | 单次 Yes | 选择一次允许，再同样调用。 | Yes 仅批准本次请求。 | S：`cli_permissions.py:100 permission_dialog_options` 的 prompt ID、`:578 apply_permission_decision`；T：`test_permission_rules_execution.py::test_ask_once_covers_native_safety_and_does_not_leak_to_next_call`。 | 不能由显示数字推导持续授权。 |
| X16-4.8-013 | 支持会话授权 | 请求 persistent_supported=true。 | 显示 `Yes, and don't ask again this session`。 | S：`cli_permissions.py:124 permission_dialog_options` 的 session ID；T：`test_cli_permission_dialogs.py::test_permission_dialog_digit_key_direct_select_and_session_grant`。 | 与 approve_rule 不是同一能力。 |
| X16-4.8-014 | 不支持会话授权 | persistent_supported=false 再打开对话。 | 不显示会话授权项。 | S：同上条件分支；T：`test_cli_permission_dialogs.py::test_permission_dialog_arrows_enter_and_escape_equals_reject`、`test_permission_rules_execution.py::test_safe_call_explicit_ask_overrides_allow_and_requires_real_response`。 | 可见列表长度变化；编号说明见 X16-4.8-018。 |
| X16-4.8-015 | 全会话编辑 | default 下编辑请求选 allow all edits。 | 文案 `Yes, allow all edits during this session (shift+tab)`，切 acceptEdits。 | S：`cli_permissions.py:106 permission_dialog_options`、`:595 apply_permission_decision`；T：`test_cli_permission_dialogs.py::test_workspace_edit_accept_all_switches_to_accept_edits_and_skips_future_prompts`。 | 临时会话模式，不持久写 allow 规则；V。 |
| X16-4.8-016 | 编辑模式即时反馈 | 选择上项后再次编辑并查看底栏。 | 后续普通 workspace 编辑免重复询问，底栏及时变。 | S：`cli_input.py:2200 TerminalPermissionNegotiator.negotiate` 与模式 setter；T：`test_cli_runtime_permission_switch.py::test_permission_dialog_accept_all_edits_switches_mode_and_updates_footer`。 | 显式 ask/deny 仍先执行，不是无限放行。 |
| X16-4.8-017 | No 文案 | 查看最后一项。 | `No, and tell Box Agent what to do differently (esc)`。 | S：`cli_permissions.py:100 permission_dialog_options` 最后恒为 reject；T：`test_cli_permission_dialogs.py::test_permission_dialog_arrows_enter_and_escape_equals_reject`。 | Box Agent 名称属于身份例外；V。 |
| X16-4.8-018 | 数字直选 | 分别打开标准三项、隐藏会话项的两项、带 approve_rule 的四项，按各可见编号。 | 已裁定：实际可见项连续编号；基础三项只是示意，数字跟随列表变化。 | S：`cli_permissions.py:409 format_permission_dialog_fragments` 按 idx+1 编号，`:509 run_permission_dialog` 按同一顺序取 ID；T：`test_cli_permission_dialogs.py::test_permission_dialog_digit_key_direct_select_and_session_grant`、`test_permission_rules_execution.py::test_safe_call_explicit_ask_overrides_allow_and_requires_real_response`、`test_persistence_is_a_separate_exact_rule_option`。 | 选项条件与权限ID已有断言；各终端四项数字交互仍 V，不列编号缺陷。 |
| X16-4.8-019 | 上下与 Enter | 在权限框上下移动后 Enter。 | 批准/拒绝当前选项。 | S：`cli_permissions.py:495 previous`、`:503 next_option`、`:522 confirm`；T：`test_cli_permission_dialogs.py::test_permission_dialog_arrows_enter_and_escape_equals_reject`。 | V。 |
| X16-4.8-020 | Esc 固定拒绝 | 在两项、三项、四项对话分别 Esc。 | 拒绝本次调用，不依赖当前位置。 | S：`cli_permissions.py:527 reject` 恒返回 reject；T：同上 arrows/escape 节点，规则 ask 节点检验无授权。 | Esc 语义正确；不把动态编号变化当权限缺陷。 |
| X16-4.8-021 | 拒绝后输入 | 拒绝后继续输入修订指令。 | 返回输入，等待下一条指令，保留草稿。 | S：`cli_input.py:1816 pause`、`cli_permissions.py:589 apply_permission_decision`；T：`test_cli_input.py::test_escape_from_permission_picker_cancels_without_grant`、`test_cli_experience_process.py::test_real_pty_permission_picker_retains_busy_draft`。 | V。 |
| X16-4.8-022 | approve_rule 可见性 | 普通权限请求带安全 suggested_rule 且 persist_rule_supported=true。 | T02 原生补充：独立持久规则选项。 | S：`cli_permissions.py:113/126 permission_dialog_options`；T：`test_permission_rules_execution.py::test_persistence_is_a_separate_exact_rule_option`。 | U18 管理面板未实施，当前只是审批选项。 |
| X16-4.8-023 | 不安全表达不保存 | 使用无法安全表示为精确规则的 shell 命令。 | 不提供可保存规则，不扩大匹配范围。 | S：`tools/engine/execution.py:92 _suggest_exact_rule`；T：同上 exact-rule 参数化节点。 | 对不同 shell 语法不作无条件等价承诺。 |
| X16-4.8-024 | 持久保存位置 | 选择 approve_rule，检查本机项目设置和当前代次。 | 保存到本机项目 settings.local.json，与 session 允许分离。 | S：`cli_permissions.py:592 apply_permission_decision` → `tools/engine/execution.py:114 approve_permission_rule` → `permission_rules.py:160 save_rule`；T：`test_permission_rules_runtime.py::test_persistent_rule_saves_local_and_approval_before_publication`。 | U18；不能删除其他来源 ask/deny，也不扩根目录。 |
| X16-4.8-025 | 显式 ask | 设置同一工具 ask 和 allow，再触发。 | ask 优先且没有持久放行选项；单次可批准。 | S：`tools/engine/execution.py:131 invoke_tool_once` 的规则决策，`cli_permissions.py:585 apply_permission_decision` 的 tool_rule 分支；T：`test_permission_rules_execution.py::test_safe_call_explicit_ask_overrides_allow_and_requires_real_response`。 | 无交互时明确拒绝；不以工具原本“安全”绕过 ask。 |
| X16-4.8-026 | 保存失败/取消 | 在批准写盘时模拟 CAS 冲突、I/O 失败或取消。 | 不虚报已持久批准，不把失败当本次授权。 | S：`permission_rules.py:160 save_rule`；T：`test_permission_rules_runtime.py::test_save_failure_rolls_back_local_and_never_publishes`、`test_cancel_during_owned_write_settles_and_rolls_back`；E3b 为历史自动证据。 | 无额外 X16 执行；UI 仍应展示真实失败。 |

### §4.9 压缩与退出

| ID | ui 条款 | 可复现操作步骤 | Claude Code 期望（仓库规范／T04 原生补充） | Box-Agent 实际结果、源码与测试证据 | 缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-4.9-001 | 压缩中 | 触发真实压缩边界或 `/compact`。 | 使用 §4.5 的 Compacting conversation 指示器。 | S：`cli_renderer.py:905 _indicator_verb`、`:1854 render`；T：`test_cli_renderer.py::test_terminal_renderer_running_indicator_spinner_verbs_and_tokens`；E4a-render。 | V。 |
| X16-4.9-002 | 摘要完成标题 | 摘要成功提交。 | `● Compacted conversation`。 | S：`cli_renderer.py:1862 render`；T：`test_cli_renderer_tools.py::test_compaction_notice_success_and_error`。 | 只有已完成事件可呈现，不将开始当成功。 |
| X16-4.9-003 | 前后 token | 显示一次摘要后的统计。 | `  ⎿  before → after tokens (ctrl+o to see full summary)`，inactive。 | S：`cli_renderer.py:1864 render`；T：同上 compaction 节点。 | 使用事件同口径估算/实际字段，不能据数字推算 API 账单节约。 |
| X16-4.9-004 | 展开摘要正文 | 摘要存在文件或 summary anchor 后 Ctrl+O。 | 显示完整摘要。 | S：`cli.py:3608 _toggle_terminal_details` 调 `_read_compaction_summary`，再交 renderer；T：`test_cli_welcome_exit.py::test_compaction_summary_expansion_and_todo_snapshot` 分别覆盖文件与 shared anchor。 | 不能只读 renderer 的 summary_path 就误判只有路径；V。 |
| X16-4.9-005 | 仅资源卸载 | 自动压缩只需移除可恢复正文即可达预算。 | T04 原生补充：报告实际卸载、零摘要调用，不宣称模型摘要。 | S：`cli_renderer.py:1862 render` 输出 `● Unloaded resource text` 与 `(no summary model call)`；T：`test_cli_renderer.py::test_resource_shedding_reports_no_summary_call`（现代/legacy）；E4a-render、E4a-process。 | 未将此写成 Claude 已实测功能。 |
| X16-4.9-006 | 卸载无摘要链接 | 对上述事件观察默认和 Ctrl+O，分别保留无旧摘要与已有摘要锚点的状态。 | 默认输出不显示摘要链接；详情应显示本次卸载指标，已有旧摘要时尚不满足。 | S/T：同上 shedding 节点仅验证默认 render。5a真实CLI helper对照确认：无旧锚点及直接renderer显示当前指标；已有旧锚点时Ctrl+O误取旧摘要。原summary helper测试不覆盖此组合，见[5a审查报告](review/dev-plan1-5a-review.md) 5A-UI-02。 | summary_calls=0 与四项资源指标正确；旧摘要详情为U14/H10未完成界面缺口，本批只更正证据，不改renderer或按键；V。 |
| X16-4.9-007 | 压缩失败 | 摘要超时或被门禁阻断。 | 按 §4.4 错误格式，不报成功节约。 | S：`cli_renderer.py:1858 render`；T：`test_cli_renderer_tools.py::test_compaction_notice_success_and_error`、`test_resource_shedding.py`；E4a-process 的资源组。 | 不把失败后未变的 token 计成收益。 |
| X16-4.9-008 | 退出恢复行 | 正常退出现代、legacy 与 fork 后会话。 | `Resume this session with: box-agent --resume ID`，inactive。 | S：现代 `cli.py:3547 _print_terminal_exit`；T：`test_cli_welcome_exit.py::test_interactive_welcome_exit_and_empty_session`、`test_fork_session_prints_new_session_id_on_exit`。E-STATUS 中 legacy 实际退出 0，却没有该 Resume 行；新测试只验正常退出，不把 UI 文案列为 status 修复门槛。 | **U08：legacy 恢复提示缺口保留。** 现代 ID 仍须是当前逻辑会话；V。 |
| X16-4.9-009 | 退出无统计/告别 | 退出后检查额外输出。 | 不附统计或 Goodbye。 | S：现代单行退出函数；legacy `cli.py:3167/3279/3413` 的旧退出分支及 `:810 print_stats` 仍存在。T：现代 welcome/exit 节点明确排除额外告别；E-STATUS 首次修后输出中已观察 legacy 统计，最终回归没有把它冒充新版 UI。 | **U08：legacy 退出仍输出统计，部分旧分支还有告别语；本次不改 UI。** 无头由 `test_cli_welcome_exit.py::test_headless_outputs_omit_welcome_and_exit_lines` 独立约束。 |

### 本分片需保留的缺口与证据限制

| 条目 | 当前结论 | 相关 ID／来源 |
| --- | --- | --- |
| 本机并排视觉核对 | 本分片所有视觉行均未与本机 Claude Code 并排观察；不写“一致已实测”。 | V；D10、D39、H05。 |
| 真实 Office 冒烟 | 账户登录、刷新、真实对话与工具调用未执行。 | O；X16-1-006、X16-2-001 至 014，H04。 |
| 回退选择器 | 空输入双 Esc 只产生 `/rewind`，现有默认后端直接回退对话；选择器未实施。 | X16-3.1-034；U20。 |
| 未知命令文案 | 现代入口额外加 `. Type /help.` 且回显整条输入；legacy 额外含 ❌。 | X16-3.2-018；D-UNKNOWN，仅记录 UI 差异。 |
| /status 版本字段 | 基线缺 version 已复现；714f972补字段后两真实消费回归通过且已合入，CI 单独跟踪。 | X16-1-004、X16-4.2-006；D-STATUS、E-STATUS。 |
| legacy 退出界面 | 实际 CLI 回归观察到无新版 Resume 行、仍输出旧统计；部分旧代码分支保留告别文字。 | X16-4.9-008/009；U08，不在本次后端字段修复中调整。 |
| 权限条件组合 | ui §4.8/D39 已明确连续编号，Esc 始终 reject；原三项是基础示意，当前实现符合该规则。 | X16-4.8-013 至 020、022；只保留物理界面证据缺口，不列编号缺陷。 |
| 持久规则面板 | approve_rule 已有后端和对话选项，完整管理面板不在本轮范围。 | X16-4.8-022 至 026；U18。 |
| 终端能力 | Shift+Enter 序列、字体/CJK、blink、RGB/256 色、窗口 resize 与焦点实际呈现仍需人机终端。 | X16-3.1-004；§4.1–4.7 的 V。 |
| 窄屏与复杂格式 | 快捷面板降列、超宽表退为纵向列表、计划正文只作 inline Markdown 的当前事实已明确；没有额外视觉对齐证据。 | X16-4.3-009、X16-4.4-013、X16-4.7-014。 |
| 通用错误下一步 | 渲染器只呈现收到的错误；含下一步建议的夹具不证明所有后端错误均完整。 | X16-4.4-018；后续整体审查范围，不在本分片静默改规范。 |
| CI 与当前提交 | 只把 E3b 标为已完成的旧完整 CI；E4a-* 是进度记录中实际完成的定向组。 | 4a 普通 CI 与独立 Windows 基线即时状态由 dev-plan1 承载，本分片不预判通过；5b 用户通过不替代 V/O。 |

### 引用证据摘要

- 规范：`docs/ui.md` §1–4；`docs/milestones.md` §2 原生例外；`docs/dev-ui.md` U01–U09 已有实现与 X16；D39 的证据分层与 D10 限制。
- 当前主要源码：`cli_input.py`、`cli_theme.py`、`cli_renderer.py`、`cli_permissions.py`、`cli_commands.py`、`cli.py`；登录 `terminal_auth.py`、shell `terminal_shell.py`；持久规则 `permission_rules.py` 与 `tools/engine/execution.py`。行号与函数已逐行写入表格。
- 输入测试：`test_cli_input_keys.py`、`test_cli_slash_menu.py`、`test_cli_file_menu.py`、`test_cli_input.py`、`test_cli_shell_mode.py`、`test_cli_permission_dialogs.py`。其 pipe 输入或 mock 输出不能升级为肉眼一致。
- 显示测试：`test_cli_theme.py`、`test_cli_renderer.py`、`test_cli_renderer_tools.py`、`test_cli_welcome_exit.py`；每个令牌、Markdown 元素、工具映射和条件选项都拆成独立行。
- 真实入口但离线/模拟服务的历史证据：`test_cli_experience_process.py`、`test_cli_reopen_state.py`、`test_checkpoint_process.py`、`test_project_mcp_process.py`、`test_custom_command_process.py`；新增 E-STATUS 仅补状态字段的实际消费者证据。这些不能证明 Claude/Office/物理屏幕观感。
- 进度来源：`docs/dev-plan1.md` 的“3b CI 修复验收”“3c 开发验收”“4a 开发验收记录”与 H04/H05/H07。测试组有重叠，不累加成唯一覆盖用例数。

### 原子条目数量

| ui 范围 | 条目数 | 内容 |
| --- | ---: | --- |
| §1 | 16 | 总则、原生例外、身份、真实结果与原子切换 |
| §2 | 14 | 登录、配置、向导与重开 |
| §3.1 | 56 | 全部按键、粘贴、shell 与选择器细项 |
| §3.2 | 18 | 斜杠菜单与未知命令 |
| §3.3 | 12 | 文件菜单 |
| §3.4 | 17 | 队列、单 stdin、附件与重试 |
| §4.1 | 29 | 主题、fallback、17 个独立令牌、代码配色 |
| §4.2 | 10 | 欢迎框与输入区域 |
| §4.3 | 21 | 状态栏及 11 个快捷键标签 |
| §4.4 | 19 | 消息、各 Markdown 元素、思考与错误 |
| §4.5 | 13 | 动画、动词、时间、token、结束 |
| §4.6 | 37 | 工具名映射、状态、各类结果、MCP 分组 |
| §4.7 | 21 | diff、Todo、计划与三种批准结果 |
| §4.8 | 26 | 权限标题、正文、动态选项与持久规则 |
| §4.9 | 9 | 摘要、资源卸载与退出 |
| 合计 | 318 | 318 个唯一稳定 ID；精确引用 144 个测试节点（含新增 status 消费回归） |

上述数量来自文档行与引用的只读核对，不是新执行的测试数。清单编写没有额外执行；后续隔离 E-STATUS 精确跑两种 CLI 消费方，修前 2 失败、最终 2 通过。全过程未启动 Claude Code 或真实模型。

## B. 会话与命令（ui.md §5–9）

### 范围与证据口径

本分片覆盖 `ui.md` §5–9、该文档引用的全部终端命令，以及实际 CLI 管理子命令。原始读取基线为 `41bf5f8`，最终已按 `714f972` 刷新新增状态字段、请求日志来源及移动的源码/测试锚点；规范采用本轮D39的已批准修订。Claude Code期望栏是**仓库现有规范要求**，不是本轮启动Claude Code后取得的观察结果。Box原生身份、模型/三份模板、Office、Python沙箱、ACP、原生插件等例外按 `milestones.md` §2 保留。

证据标记：**S**＝静态源码已定位；**A**＝仓库已有相应自动用例，本轮写清单未重跑；**R**＝本会话开发阶段已有实际执行记录；**M**＝物理界面与 Claude Code 对照未测。S/A 不等于整批 CI 通过，R 也不代表物理界面一致。各组有重叠，不能累计成独立用例总数。

CI即时状态只引用 `docs/dev-plan1.md`，本清单不另维护“当前全通过”结论，不以尚无最终结果的4a或Windows全量运行作为通过证据。诊断时钟修复的原settings/诊断/预检66项只记为已执行的本机验证。5b仅沿用户指定记为通过，不替代本清单逐项验证。D08的真实Office冒烟为H04；参考/物理界面为H05，两者独立保留。

#### 可定位的证据索引

下表是后续各行的源码与测试引用；行内 `E…` 指向此表，`R…` 指向执行记录。源码行号按此次读取给出，后续提交移动行号时可按函数名定位。

| 证据 | 源码定位 | 自动验证定位 |
| --- | --- | --- |
| E01 命令目录/分派 | `terminal_commands.py:17` 的 COMMAND_SPECS；`:106` canonical_command；`cli_commands.py:536` dispatch、`:921` during_run、`:628/632` 包版本状态；`cli_input.py:312/393` 补全/菜单 | `test_cli_commands.py:122/127/159`；`test_cli_input.py`；`test_cli_experience_process.py:216`的真实现代/legacy状态消费者 |
| E02 主 Agent | `agent_profiles.py:27/104` Profile/Registry；`:272/312/361` 工具/MCP/Skill；`:407/634` 恢复/切换；`cli_commands.py:941` 管理 | `test_agent_profiles_cli.py:43/50/63/78/96/108/128/191/412`；真实进程 `test_cli_experience_process.py:611/843/890` |
| E03 设置 | `cli_settings.py:89/114/141/193` 范围、优先级、权限限制、异步保存；`settings_store.py` 原子写/CAS；`cli_commands.py:103/485` 解析/激活；`cli.py:4021` 离线入口 | `test_cli_settings.py`、`test_settings_store.py`；`test_cli_commands.py:194/204/219/232/252/281/334/500`；进程 `test_cli_experience_process.py:1037/1114/1155` |
| E04 模型/effort | `terminal_models.py:92/154/370/385/410` 目录、选项、准备、提交、effort；`cli_commands.py:663` 起模型分派 | `test_terminal_models.py:45/65/82/121/147/170/489/507/542/619`；`test_cli_experience_process.py:401/424/541/566/587` |
| E05 权限/计划 | `agent_profiles.py:418/506` 执行策略/权限切换；`permission_rules.py:57`；`session_control.py:52`；`tools/engine/execution.py` 最终实际调用门；`cli_commands.py:745/804` 附近权限/计划分派 | `test_permission_rules_runtime.py:25/34/52/65/78/91`、`test_permission_rules_execution.py`、`test_cli_permission_dialogs.py`、`test_cli_headless_tool_rules.py`；进程 `test_cli_experience_process.py:628` |
| E06 上下文/卸载 | `context_control.py:34/93/112/203/225`；`context_resources.py:96/196/334/354`；`kernel/context_engine.py:1518`；`kernel/loop.py:1404/1494`；`events.py:263` | `test_resource_shedding.py:120/174/217/242/265/293`；`test_context_compaction_e2e.py`；`test_command_hook_gates.py:172/222/247` |
| E07 会话/队列 | `session_control.py:142` SessionService；`cli_commands.py:64/74/322/396/921/970`；`cli.py:3797` 起现代原生命令、`:3185` 起 legacy | `test_session_control.py:34/56/73/91/105/120/133/225/238/280/340/362`；`test_cli_commands.py:81/105/183/740/772/803`；`test_cli_experience_process.py:999/1202/1369/1490/1581` |
| E08 文件检查点 | `file_checkpoints.py:164/293/310/403/438/500/583/813/837`；`session_history.py:109/137/148`；`session_control.py:480`；`cli_commands.py:997` | `test_file_checkpoints.py`、`test_file_checkpoints_recovery.py`、`test_checkpoint_session.py`；真实进程 `test_checkpoint_process.py:107/143` |
| E09 MCP 管理/owner | `mcp_configuration.py:41/48/92`；`project_mcp.py:146/238/432/503`；`terminal_mcp.py:163`；`session_control.py:90/100` | `test_project_mcp.py:113/136/178/211/235/254/283/310/340/361/373/391/415`；真实进程 `test_project_mcp_process.py:84/132` |
| E10 Skill/plugin/CUA | `cli_commands.py:196/1044/1135`；`terminal_mcp.py:292`；`agent_profiles.py:361`；原生 Skill loader、plugin runtime | `test_session_plugins.py`、`test_plugin_runtime_lifecycle.py`、`test_terminal_mcp.py`、`test_skill_entry_boundaries.py`；进程 `test_cli_experience_process.py:1490/1581` |
| E11 Hook | `cli_commands.py:1057/1089`；`command_hooks.py:116/149/286`；`command_hook_process.py:run_command_hook`；`kernel/loop.py` 正常完成门；`session_assembly.py:prepare_project_services`、`AgentSession.aclose` | `test_command_hooks.py`、`test_command_hook_gates.py:47/69/93/118/143/172/222/247/265/280`；真实 ACP `test_project_services_process.py:19` |
| E12 项目指令/原生记忆 | `project_instructions.py:366/408/446/455/463/553`；`session_control.py:77`；`cli_commands.py:1108`；`cli.py:3236/3834` 原生 review | `test_project_instructions.py:45/79/98/149/168/184/216/231/242/255/266/277/293/313/335`；`test_project_instruction_edits.py:93/111/125/156/184/202/221/278`；真实 ACP `test_project_services_process.py:19` |
| E13 项目任务/本地命令 | `cli_commands.py:33` WORKFLOWS、`:131` search_workspace、`:160` last_tool_call、`:536` dispatch；`cli.py:923/1012` Goal | `test_cli_commands.py:528/544/685/704/732`；`test_goal_runtime.py`；进程 `test_cli_experience_process.py:1275` |
| E14 目录/复制/终端诊断 | `terminal_directories.py:11/45`；`terminal_utilities.py:36/63/97/131`；`cli_commands.py:583` 起服务分派 | `test_terminal_directories.py:49/85/104/133/145/176/199/216/238`；`test_terminal_utilities.py:32/56/78/93/112/131/147/175/185/202/213/219`；进程 `test_cli_experience_process.py:282/322` |
| E15 自定义命令/执行上限 | `custom_commands.py:81/110/168/227/250/321`；`invocation_capabilities.py:22/61/85/102`；`input_preparation.py:42/66`；`tools/engine/execution.py`；`llm/invocation_policy.py:70/120` | `test_custom_commands.py`、`test_invocation_capabilities.py`、`test_command_entrypoints.py:106/126/151/163/182/198/211`；真实进程 `test_custom_command_process.py:37/104` |
| E16 普通 MCP 资源 | `mcp_input_resources.py:38/63/78/146/218/226/261`；`project_mcp.py:503`；共享 input preparation 与 ACP prompt | `test_mcp_input_resources.py`、`test_project_mcp.py:235/373`；真实进程 `test_project_mcp_process.py:132` |
| E17 子代理类型 | `agent_types.py:10/44`；`agent_profiles.py:178`；`tools/sub_agent_tool.py:282/285/535/1652/1746`；`llm/invocation_policy.py:70/120` | `test_agent_types.py`、`test_invocation_model_policy.py`、`test_sub_agent_types.py:75/84/171/191/213/240/267/285/309/337/386/404/450/479` |
| E18 无头/机器输出 | `cli.py:2118/2122/4088/4269`；`cli_output.py:12/30/54`；公开 RunResult/EventEnvelope；`interfaces.md` §3/§9.4 | `test_cli_output.py:12/27/42/76`、`test_cli_headless_stdin.py:85/107/113/122/131/149`、`test_cli_headless_stream_input.py:84/108/119/134`、`test_cli_headless_session_args.py`、`test_cli_headless_quiet.py` |
| E19 文字/渲染/原生管理 | `cli_renderer.py:85/696`；`cli_input.py:734/858/866`；`cli.py:1289/1463/1470/1778/1944/1999/4120`；`terminal_auth.py:197/221/240/305/328`；`trace_viewer/launcher.py:18` | `test_cli_renderer.py`、`test_cli_input.py`、`test_terminal_auth.py`、`test_cli_experience_process.py:600/686/723`；安装器与物理桌面只记源码能力 |
| E20 后台输出 | `tools/bash_tool.py:583/2348/2365/2444`；`tools/model_tool_context.py:21/45/85`；`runtime.py:31` | `test_bash_output_polling.py:30/56/81/96`；SDK 无模型元信息的实际两回合身份验证，见 4a 进度 |
| E21 请求日志来源 | `kernel/loop.py:681`的_run_agent_loop_impl；`:2053`从provider_request_messages记录header.system，`:2153`实际provider使用同一列表；`context_input.py:411`请求前投影 | `test_project_services.py:279/321`父/child热更新；`test_agent_session_persistence.py:93/380`请求先持久与flush失败不调用provider；`test_sub_agent_prompt_projection.py` |

以上源码位于 `box_agent/`，测试位于 `tests/`，表中已写完整前缀者按原路径。

| 执行记录 | 已有实际结果（只用于相关条目） |
| --- | --- |
| R2e | 命令/目录/legacy 83 项；输入/权限/恢复 203 项；真实 headless 3 项；菜单及 PTY 24 项/10.00 秒；utilities 37 项/1.54 秒。修复后 3a 的三平台 CI 另有通过记录。 |
| R3a | 设置与消费者 170 项/15.86 秒，异步/CAS 100 项/5.88 秒，离线 CLI/PTY 5 项/34.70 秒。`bf82a82` 的 CI `49023238099` 两 Linux 主集及三平台 terminal 均通过。 |
| R3b | 共享权限/Hook/指令等最终315项/38.32秒；真实ACP五新增RPC进程1项/4.06秒。`f04bbe4` 的普通CI `49030479571` 已通过；不是最新4a的CI结论。 |
| R3c-M | 真实普通MCP stdio及离线CLI 2项/17.70秒；实际两workspace、批准前不启动、owner和冻结重放。 |
| R3c-C | 真实ACP目录及headless/stream-json命令3项/12.64秒；P01独立166项/3.04秒。原26个CI失败及受影响消费者修复后221项/37.56秒，累计远端CI另计。 |
| R4a-K | 共享入口48项/3.25秒；真实现代both、legacy code、headless默认off及现代裸rewind均已验证，裸rewind精确单项5.14秒。K02恢复专项29项/1.90秒；最终边界53项/3.11秒、两新模块37项/1.98秒。 |
| R4a-T | 后台26项/6.98秒；资源52项/3.39秒、七模块232项/10.96秒；无模型元信息SDK身份与轮询10项/1.72秒。固定样本同一估算口径before=10304、after=902、saved=9402、transformed=1，自动摘要调用0；不是API费用或缓存收益。 |
| R5a-fix | `714f972`验收修复：真实/status现代/legacy消费者2项/5.77秒；父/child/持久请求日志组27项/4.65秒。作者已执行，X16仅读取源码与结果，不重复测试；普通CI即时状态仍只见dev-plan1。 |

### §5.1 主 Agent

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-5.1-001 | §5.1 | 无显式/默认/会话设置启动，再选择四个内置Agent | original、clawcode、codex、hybrid；缺省hybrid，claudecode为clawcode别名 | S/A：Registry保留四种工作策略与规范化别名，身份和固定模板分离〔E02〕 | Box原生策略例外；选择器M/U10 |
| X16-5.1-002 | §5.1 | 在用户和项目agents目录放JSON/YAML/Markdown定义 | 支持instructions、model、effort、permission_mode、tools、mcp_servers、skills、execution_profile、auto_compact、compact_threshold、extends | S/A：统一AgentProfile/Registry读取、验证与导入导出〔E02〕 | 编辑界面未新增 |
| X16-5.1-003 | §5.1 | 建立用户/项目同名定义及保留名冲突 | 项目优先；内置名及别名不能覆盖，使用extends派生 | S/A：同名、内置替换、继承循环均有明确错误用例〔E02〕 | M；不把无效定义显示为可选 |
| X16-5.1-004 | §5.1 | 选择限制tools/MCP/skills的Agent后真实调用 | 限制进入实际执行路径，显式Skill也不能越权 | S/A：schema缓存、MCP刷新与显式Skill路径均复核范围〔E02、E05〕 | 列表样式M；后端非仅隐藏菜单 |
| X16-5.1-005 | §5.1 | 保存会话后改定义，再恢复原会话 | 使用保存的定义快照，不被同名新定义暗改 | S/A：恢复策略、持久参数及避免重复指令有用例；真实Agent切换/恢复有进程用例〔E02、E07〕 | R2e覆盖相关恢复；M |
| X16-5.1-006 | §5.1 | 使用`--agent NAME`完成一轮后新开普通会话 | 只影响当前会话，不写用户默认 | S/A：启动选择与会话metadata使用独立优先级〔E02、E03〕 | 无新增界面 |
| X16-5.1-007 | §5.1 | 单独运行`--default-agent NAME`，再与`-p`/`--task`联用 | 单独离线保存后退出；联用先保存再执行 | S/A：真实CLI用例验证无需凭据保存与随后任务；不能把任务失败当作未保存〔E02，进程:611〕 | R2e相关进程；不访问真实模型 |
| X16-5.1-008 | §5.1及§1 | 切换含模型/effort/权限组合的Agent，制造校验或保存失败 | 全目标先校验，失败保留旧模型、工具、权限、历史与设置 | S/A：组合切换成功/拒绝、REPL预检与精确回滚均有用例〔E02、E03，test_cli_commands.py:377/403/455〕 | 选择器呈现M/U10 |
| X16-5.1-009 | §5.1/§6 | `/agents list`与离线agents list | 列出内建、用户与项目的有效定义 | S/A：同一Registry.list，scope与项目覆盖规则一致〔E02〕 | 原生目录，不声称Claude内置这四类型 |
| X16-5.1-010 | §5.1/§6 | `/agents show NAME`与不存在名称 | 返回该定义的实际字段，未知明确拒绝 | S/A：Registry.get后的结构化Profile〔E02〕 | 不新增定义编辑器 |
| X16-5.1-011 | §5.1/§6 | `/agents default NAME`后新建会话 | 验证名称并保存用户默认 | S/A：共享save_settings，原有当前选择与后续默认分开〔E02、E03〕 | M；不把项目名覆盖当full授权 |
| X16-5.1-012 | §5.1/§6 | `/agents create NAME FILE` | 从明确文件正文创建原生定义 | S/A：UTF-8读instructions、Registry.save与保留名校验〔E02，cli_commands.py:941〕 | 文件读取失败不伪报创建 |
| X16-5.1-013 | §5.1/§6 | `/agents import FILE`，含extends或非法类型 | 原格式校验后导入，继承不可循环/越界提权 | S/A：Registry.import_file及Markdown继承测试〔E02〕 | 不导入其他产品执行配置 |
| X16-5.1-014 | §5.1/§6 | `/agents export NAME FILE`后读产物 | 导出实际定义，保持规范名与字段 | S/A：Registry.export与导入/导出往返断言〔E02〕 | 本轮未生成用户业务定义 |

### §5.2 设置

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-5.2-001 | §5.2 | 各层设置同一键，分别新建/恢复/加CLI参数 | CLI→恢复会话→local→project→新user→旧user→Agent→内建 | S/A：共享分层读取与源数据保存；未知JSON不被无关写入删除〔E03〕；R3a | 设置来源面板M/U13 |
| X16-5.2-002 | §5.2 | `/settings show`、`get KEY`及离线等价入口 | 展示当前有效值，不因指定写入层显示错误层 | S/A：交互与离线读取同一有效终端设置；`/config`为slash别名〔E01、E03〕 | M/U13 |
| X16-5.2-003 | §5.2 | `set KEY VALUE`、加`--project`或`--local` | 默认写user；两范围互斥，仅set接受；非法键/值拒绝 | S/A：统一解析、范围校验，保存后才激活〔E03〕；R3a | 无新增配置面板 |
| X16-5.2-004 | §5.2 | 在project/local设置full或选默认full的Agent | 两种范围均不能直接或间接提权 | S/A：validate_agent_settings_scope与范围校验在模型准备前拒绝〔E03，test_cli_commands.py:219〕 | 不是首次信任界面已实现；U22 |
| X16-5.2-005 | §5.2 | `set model null`，与空字符串对照；模拟重开失败 | 清所选覆盖并重新解析；同ID重开；null不等于空串 | S/A：保存清层、pending model reset、失败恢复有真实进程用例〔E03，进程:1037/1114〕 | R3a；M |
| X16-5.2-006 | §5.2 | 分别使用`config --set`和`settings set` | config管理provider YAML；settings管理终端偏好 | S/A：独立CLI分派和文件层，显式配置文件隔离有进程用例〔E03、E19，进程:686〕 | 不借此变更身份/provider协议 |
| X16-5.2-007 | §5.2 | 无凭据调用settings/agents/sessions/skills/plugins/init | 本地管理可用，不先启动模型或索取凭据 | S/A：local command在运行会话装配前分派；已有真实CLI用例〔E19，进程:600〕 | Git来源安装仍可能需网络，不等于离线下载 |
| X16-5.2-008 | §5.2及§1 | 保存期间取消、写失败或外部编辑；再读设置 | 不阻塞事件循环；只回滚本次拥有写入，不覆盖外部更新 | S/A：异步保存/CAS及late-write取消测试〔E03〕；R3a | 正确失败不标成功；无物理UI证据 |

### §5.3 模型、effort、权限、计划与执行策略

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-5.3-001 | §5.3 | `/model`或`/providers`查看，选择同名不同档案模型 | 仅配置/档案真实目录，保留REVISION；无目录不编造 | S/A：model_options及profile路由保存所选revision〔E04〕 | U11选择器外观M；模型名为Box原生差异 |
| X16-5.3-002 | §5.3 | `/model ID REVISION`或`--model`、`--model-profile` | 路由实际生效；不存在/不匹配在API校验和任务前报错 | S/A：prepare/commit分离及真实CLI请求选择测试〔E04〕 | 不使用真实provider凭据 |
| X16-5.3-003 | §5.3 | 切换模型失败或在活动回合发起变更 | 保留原绑定、history、身份与预算，不能半切换 | S/A：失败回滚、transport释放、mid-turn拒绝用例〔E04、E03〕 | M/U11 |
| X16-5.3-004 | §5.3 | `/effort`或`/reasoning`选择实际可控级别/default | 仅显示模型真正支持的控制；default恢复真实默认 | S/A：原生wire与gateway档案均有真实请求断言〔E04〕 | 不把execution profile当effort；M/U11 |
| X16-5.3-005 | §5.3 | 切到不支持旧effort的模型；显式传不支持的`--effort` | 前者清旧值并显示实际结果，后者明确拒绝 | S/A：真实headless/恢复与profile-only选择用例〔E04，进程:541/566/587〕 | R3a相关进程；M |
| X16-5.3-006 | §5.3 | 交互default下用write/append/edit/staged_file_write | 工作区内创建/编辑先走权限对话并带diff | S/A：实际文件工具审批、运行中权限选择及失败路径有用例〔E05〕 | 对话视觉M；编号依可见项，Esc固定reject |
| X16-5.3-007 | §5.3 | default下执行shell写入、危险命令、外部路径 | shell不伪装为文件编辑确认；按命令/目录真实权限判断 | S/A：最终执行门与规则specifier共同生效〔E05〕 | 需宿主批准的无头调用直接拒绝 |
| X16-5.3-008 | §5.3 | 交互切到acceptEdits后分别文件编辑/命令/网络/外部写 | 仅工作区文件创建编辑自动批准，其他门不放宽 | S/A：权限切换实际重绑文件、GUI与输入政策〔E05〕 | M；未把模式名称当授权事实 |
| X16-5.3-009 | §5.3 | ACP和无头分别使用default与acceptEdits编辑工作区文件 | 两者保持既有宿主语义，工作区编辑不要求终端对话 | S/A：共享会话策略及headless实际执行门〔E05、E18〕 | ACP前端界面另计；无终端对话不等于full |
| X16-5.3-010 | §5.3 | 切换full，再切回default/plan | full启用实际文件/命令权限；切回恢复对应门 | S/A：工具、输入目录与GUI工作进程同次切换；拒绝不污染另一会话〔E02、E05、E14〕 | 不解除显式deny或更窄调用上限 |
| X16-5.3-011 | §5.3 | Shift+Tab循环；`/permissions default full` | 循环可用模式；后者当前切换且保存user默认 | S/A：共享session模式与锁，连续两次循环推进两步；持久失败保持原值〔E03、E05〕 | 按键物理终端M；相关U任务未宣布完成 |
| X16-5.3-012 | §5.3 | `/permissions rules list`及改磁盘后再次list | 显示来源、诊断与pending；磁盘修改不暗改活动授权 | S/A：PermissionRulesRuntime冻结snapshot；list/rebind不扩权〔E05〕；R3b | U22首次信任面板未做 |
| X16-5.3-013 | §5.3 | rules reload/approve ID/revoke ID；改指纹后批准 | 空闲变更；批准须当前指纹；失败不发布半份快照 | S/A：共享host门、指纹CAS、写失败与取消回滚；真实ACP入口〔E05、E11〕；R3b | 当前permission对话approve_rule为明确例外 |
| X16-5.3-014 | §5.3 | `/plan`、`/plan on`、`off`及`/plan TASK` | 读取/启停计划批准；任务经原结构化计划入口 | S/A：plan_read与原permission_mode/运行服务接线〔E05、E01〕 | 计划视图M；无新面板 |
| X16-5.3-015 | §5.3 | `/approve`或`/deny`，随后再试无pending批准 | 按原request/plan ID继续或拒绝；无pending不得伪批准 | S/A：批准响应保存原ID；拒绝清持久pending，缺失明确报错〔E05、E01〕 | M；Esc语义不因选项数量改变 |
| X16-5.3-016 | §5.3 | headless计划首轮后`--resume ID --approve-plan` | 首轮exit2/pending_plan_approval，第二轮才执行 | S/A/R：真实两次CLI进程测试〔E18，test_cli_experience_process.py:628〕 | 无弹窗；不能用completed状态替代任务完成 |
| X16-5.3-017 | §5.3 | `--execution-profile fast/standard/deep`、`/fast` | fast限制可选研究Skill，standard恢复，deep深化策略；与effort独立 | S/A：原Agent执行策略与Skill实际范围，不能解除原限制〔E02，test_agent_profiles_cli.py:240〕 | 策略说明不是provider推理参数 |

### §5.4 上下文、会话、恢复与队列

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-5.4-001 | §5.4 | `/context`、auto on/off、threshold、budget；`/budget N` | 有效参数修改原上下文策略；预算不能扩大模型窗口 | S/A：configure_context与共享设置，context_status报实际估算/原生窗口〔E06、E03〕 | U16展示M；不宣称API计费tokens |
| X16-5.4-002 | §5.4 | 关闭自动压缩，再提交超安全预算内容 | 明确阻止请求，不截断、偷开摘要或发送超额请求 | S/A：原kernel预算门及compaction E2E〔E06〕；R4a-T相关回归 | 无新增面板 |
| X16-5.4-003 | §5.4 | `/compact 重点`或`/summary 重点` | 手动摘要保留system、配对、Goal/Plan/Todo、最新user及Agent策略 | S/A：共享manual入口与protected round；手动require_summary=true〔E06〕；R4a-T | 摘要显示M；固定模板不改 |
| X16-5.4-004 | §5.4、interfaces§19 | 在原自动边界触发可重建read_file正文卸载 | 卸载后够预算即0摘要；不足仍沿原摘要流程 | S/A/R：真实ReadTool固定样本10304→902，saved9402、1项变换；自动0次摘要〔E06，R4a-T〕 | 91.25%仅同口径本地估算；不推算价格 |
| X16-5.4-005 | §5.4、interfaces§19 | 读文件后改源文件，再取卸载前完整正文 | 必须可定位旧正文，不能声称重读当前路径能恢复旧版 | S/A/R：37833字节原结果仍在SessionLog seq7；无log沿原ToolResultStorage；占位225字符〔E06，R4a-T〕 | 不另建全文存储 |
| X16-5.4-006 | §5.4、interfaces§19 | 包含system/user/pinned指令和调用结果配对时卸载 | 仅完整可重建read_file可替换，pin及配对保留 | S/A：候选分类与保护用例，非法/改变的正文不冒充可重建〔E06〕；R4a-T | 不扩大历史删除边界 |
| X16-5.4-007 | §5.4、interfaces§19 | surface写入/fsync失败，或卸载后再次合法Read | durable成功才发布live；失败留全文；重读返回正文 | S/A/R：写失败、epoch/ledger失效及重读有实际断言〔E06，R4a-T〕 | 不报告未提交的节约 |
| X16-5.4-008 | §5.4、interfaces§13/19 | manual/auto/reactive尝试中PreCompact exit2 | 同次门仅一次；真实shedding可cutIndex0；阻断无摘要/卸载fallback | S/A/R：三个入口、零cut候选、后续摘要共享门均覆盖〔E06、E11，R4a-T〕 | hook成功不等于最终压缩成功 |
| X16-5.4-009 | §5.4 | 消费仅卸载的CLI事件与ACP rawOutput | 显示实际卸载、0摘要，不给不存在的完整摘要链接 | S/A：CLI两renderer与ACP仅非空诊断时加mode/summary_calls/resource_shedding〔E06、E19〕；R4a-K共享消费 | U16面板/视觉M；无卸载payload保持原形 |
| X16-5.4-010 | §5.4、interfaces§19 | 对后台任务连续空读20次，再输出/结束/换filter | 每次真实探测；第三次完整指引，之后≤160字符；进展后恢复正常 | S/A/R：真实字节cursor、UTF-8未成字节、结束/失败、取消、owner/turn切换覆盖〔E20，R4a-T〕 | 不声称自动完成通知；不新增offset/tail |
| X16-5.4-011 | §5.4 | `/tokens`、`/cost`、`/usage`、`/cache` | 实际provider用量与本地估算分开；无价格不编造 | S/A：cost为null并说明无价格目录，usage取实际reported_usage〔E01、E06〕 | U16；金额/缓存收益不可从估算推导 |
| X16-5.4-012 | §5.4 | continue；resume完整ID/唯一前缀/未知或歧义前缀 | 恢复正确会话，未知/歧义明确拒绝 | S/A：SessionService检索与真实CLI prefix拒绝用例〔E07，进程:933〕 | U12选择器M |
| X16-5.4-013 | §5.4 | resume时指定不匹配workspace；显式`--session-id ID` | 前者拒绝，后者明确新建语义；回收中的同ID不能偷建 | S/A：会话路径/锁与purged-slot、回收目录识别用例〔E07〕 | 不以ID前缀猜任意路径 |
| X16-5.4-014 | §5.4 | `/session new`、`use ID`、`/resume`选择 | 验证后关闭旧会话，再打开新会话 | S/A：SessionSwitch生命周期，真实切换有进程证据〔E07〕；R2e/R3a | U12选择器M |
| X16-5.4-015 | §5.4 | `/rename TITLE`或`/session rename TITLE` | 改当前会话标题，保持同一原生日志 | S/A：metadata更新复用当前writer〔E07，test_session_control.py:34〕 | 标题列表外观M/U12 |
| X16-5.4-016 | §5.4 | `/branch [NEW_ID]`或session fork | 复制有效历史与资产，新ID，不改原会话 | S/A：调用配对、序号/Skill附件、MCP owned附件复制；未完成回合拒绝fork〔E07、E16〕 | 代码checkpoint不借父；附加目录不继承 |
| X16-5.4-017 | §5.4 | `/export FILE [markdown/json]` | 导出实际有效对话，格式与路径可核对 | S/A：活动writer下读取有效历史；JSON/Markdown出口〔E07，test_session_control.py:105〕 | 不把提示投影伪造为原用户消息 |
| X16-5.4-018 | §5.4 | `/rewind [TURNS]`或显式conversation | 只回退会话与Agent状态，默认一轮，不回写工作区 | S/A/R：现代裸rewind进程保留after文件字节；恢复同ID〔E07、E08，R4a-K〕 | U20选择器未做 |
| X16-5.4-019 | §5.4、interfaces§18 | `/rewind list`，比较交互/无头/SDK/ACP | 展示覆盖、状态和原因；仅交互默认捕获 | S/A/R：SessionOptions.code_checkpoints缺省false；外部owner优先；headless真实进程默认off〔E08，R4a-K〕 | SDK可显式启用但须原生日志；U20 |
| X16-5.4-020 | §5.4、interfaces§18 | 文件工具改既有/新建/空文件，再`rewind code N` | 仅恢复受管工作区写入；保留对话并记录runtime恢复事实 | S/A/R：before/after、创建文件恢复删除、空文件、child/thread归属与ledger失效〔E08〕 | shell/外部/越界目录不保证恢复 |
| X16-5.4-021 | §5.4、interfaces§18 | 多文件/连续跨回合写入后`rewind both N` | 先准备历史、再文件、再durable历史与live发布 | S/A/R：多回合连续性、真实modern both与legacy code〔E08，R4a-K〕 | 不宣称与外部编辑器全局原子 |
| X16-5.4-022 | §5.4、interfaces§18 | 外部编辑、symlink变化、before损坏或越界后恢复 | 全量预检拒绝整个计划，不覆盖外部修改或先改部分文件 | S/A/R：EXTERNAL_MODIFICATION/UNSAFE_PATH/SNAPSHOT等实因及提交前复核〔E08〕 | 结果需保留conflicts，不伪成功 |
| X16-5.4-023 | §5.4、interfaces§18 | 恢复prepare取消、commit取消、历史flush失败 | prepare可中断；提交先确认所有权；按durable事实补偿/报错 | S/A/R：取消、已经flush的revision、外部变化阻止补偿均有用例〔E08〕 | recovery_required明确保留，需宿主展示 |
| X16-5.4-024 | §5.4、interfaces§18 | 中断恢复后同ID重开；重试code；再补both | journal恢复实际状态；同操作不重复写/记事实；部分操作组拒绝 | S/A/R：重开提交/补偿、独立both journal、完整组/后续连续写复核〔E08〕 | 不自动覆盖冲突来“修好”会话 |
| X16-5.4-025 | §5.4、interfaces§18 | 超限、unknown before、缺完成回执或open捕获后重开 | unavailable/expired有原因；不能伪造零修改ready | S/A/R：100回合/512MiB/单before或after50MiB、2048路径/每类32提示的边界；文件工具结果不改〔E08〕 | 截断提示不等于删掉失败事实 |
| X16-5.4-026 | §5.4、interfaces§18 | 旧会话、fork历史或合法零文件回合恢复 | 旧/fork不借代码快照；conversation仍可用；有效零文件可both | S/A/R：各边界独立测试；共享blob仍有引用不删除〔E08〕 | coverage明确排除未捕获shell影响 |
| X16-5.4-027 | §5.4 | `/clear`再继续；`/clear_all`再调用Python | 清对话但恢复当前Agent策略；后者同时关闭沙箱 | S/A：两CLI在清空后调用restore_current_policy；`test_cli_experience_process.py::test_clear_preserves_selected_agent_policy_for_next_provider_request`四格检查同一活会话下一真实请求的策略唯一、旧输入清除、新输入到达及固定system保留〔E02、E07〕 | 四格关闭Python沙箱；原shutdown语义保留，真实Python宿主仍受H07；M |
| X16-5.4-028 | §5.4 | `/workspace PATH`含空格/Unicode；无效目标 | 新ID并重读目标项目设置；旧会话保留；失败不关闭旧会话 | S/A：规范路径、目标full提权预检；真实PTY切换/恢复〔E03、E07〕 | R3a；M |
| X16-5.4-029 | §5.4 | session exists/delete/trash/restore；另一进程持writer锁 | active/其他writer不可删；回收原字节；冲突恢复不覆盖 | S/A：原生writer、回收目录、Windows共享语义；真实回收进程用例〔E07〕 | 不把trash当永久删除 |
| X16-5.4-030 | §5.4 | session purge ID；取消确认；离线带/不带--yes | 交互显示标题/ID/轮数并确认；离线必须--yes | S/A：确认/取消、仅清archive、不跟随外部资源链接〔E07，test_cli_commands.py:772〕 | 确认选择器M/U12 |
| X16-5.4-031 | §5.4 | 带队列、附件、draft、retry触发Hook/Skill/plugin/config同ID重开 | 当前进程内保持全部待发状态；队列原序一次 | S/A：PendingTerminalState及相同session/workspace交接；已有生命周期真实进程〔E07、E10、E11〕 | 不承诺未接受草稿跨进程持久恢复 |
| X16-5.4-032 | §5.4 | 带待发状态显式new/fork/其他resume/workspace | 清空旧待发内容并显示清空数量 | S/A：交接键区分显式新会话；fork不继承目录许可〔E07、E14〕 | 清空提示视觉M |
| X16-5.4-033 | §5.4及§6 | 运行中提交普通文本、steer、stop；queue remove错误；retry | steer走原注入，普通文本排队；取消不伪完成；错误不丢队列；retry沿原请求/附件 | S/A：public RunHandle、已准备输入、位置验证与最后请求缓存〔E01、E07、E15〕；真实PTY队列/Esc已有用例 | 特殊局部命令须新turn见§6.4；M |

### §6 完整命令目录

以下80行与 `COMMAND_SPECS` 一一对应，列出全部15个显式别名；共95个入口token。目录不是声称每项有独立Claude产品实现：原生入口按本项目保留约定核对。各管理域的独立子动作在后续小节展开，不能用目录行代替其验收。

| ID | ui条款 | 操作步骤（规范名及全部别名） | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-6-001 | §6/§6.3 | `/help` | 列可用规范命令与按键，不重复列别名 | S/A：command_entries共用目录，显式别名仍可调用〔E01〕 | U17帮助面板未做；M |
| X16-6-002 | §6/§1 | `/status`；别名`/info` | 显示会话、模型、上下文、版本等实际状态 | S/A/R：714f972补version=包__version__；真实两适配器验证状态保留原字段、/context不增加版本、/version保持〔E01、E06，R5a-fix〕 | 后端缺字段已修；U13风格M仍独立 |
| X16-6-003 | §5.3 | `/model [ID [REVISION]]`；`/providers` | 真实模型/档案选择 | S/A：原生模型目录、准备/提交与绑定〔E04〕 | U11；M |
| X16-6-004 | §5.3 | `/effort [LEVEL]`；`/reasoning` | 当前模型可控级别与default | S/A：effort_options/set_effort，unsupported拒绝〔E04〕 | U11；M |
| X16-6-005 | §5.1 | `/agent [NAME]`；`/profile` | 选择主Agent而不改身份 | S/A：Registry及事务式策略切换〔E02〕 | 原生策略；选择器M |
| X16-6-006 | §5.1/§6 | `/agents list/show/default/create/import/export` | 原生Agent定义管理 | S/A：明确文件输入、规范名、继承/导入校验及导出〔E02，cli_commands.py:941〕 | 不新增编辑器 |
| X16-6-007 | §5.2 | `/settings show/get/set`；`/config` | 有效偏好与指定写入范围 | S/A：共享settings服务；slash/config与离线config不同域〔E03〕 | U13；M |
| X16-6-008 | §5.3 | `/permissions [MODE]`、`default MODE`、`rules …` | 模式选择、用户默认与规则批准 | S/A：实际工具政策/持久服务，不只改字符串〔E05〕 | 对话与首次信任M/U22 |
| X16-6-009 | §5.4 | `/compact [FOCUS]`；`/summary` | 手动聚焦摘要 | S/A/R：共享compact_session，保留摘要意图与保护内容〔E06，R4a-T〕 | 无新压缩面板 |
| X16-6-010 | §5.4 | `/context [auto on/off/threshold N/budget N]` | 查看和配置真实上下文策略 | S/A：原模型上限与本地估算口径〔E06〕 | U16；M |
| X16-6-011 | §5.4 | `/cost`；`/usage` | 实际用量，无价格不编造成本 | S/A：reported_usage与最近响应，cost:null〔E01、E06〕 | U16；M |
| X16-6-012 | §5.4 | `/tokens` | 区分上下文估算与API用量 | S/A：context_status暴露estimated_tokens及usage〔E06〕 | U16；M |
| X16-6-013 | §5.4 | `/cache` | 只报告provider给出的缓存数据 | S/A：沿reported usage，不计算虚构收益〔E01、E06〕 | U16；M |
| X16-6-014 | §5.4 | `/resume [ID或唯一前缀]` | 恢复所选会话，未知/歧义拒绝 | S/A：原日志解析/选择器接线〔E07〕 | U12；M |
| X16-6-015 | §5.4 | `/continue` | 恢复当前workspace最近会话 | S/A：SessionService按workspace检索〔E07〕 | 不跨目录猜测 |
| X16-6-016 | §5.4 | `/session list/new/use/rename/fork/rewind/export/exists/delete/trash/restore/purge` | 完整会话生命周期与回收 | S/A：同一SessionService，锁/冲突/确认分开处理〔E07、E08〕 | 细项见§5.4；U12/U20 |
| X16-6-017 | §5.4 | `/rename TITLE` | 当前会话改名 | S/A：复用session rename与当前writer〔E07〕 | M |
| X16-6-018 | §5.4 | `/branch [NEW_ID]` | 分叉当前有效历史 | S/A：复用session fork并复制实际引用资产〔E07、E16〕 | 不继承代码检查点和目录授权 |
| X16-6-019 | §5.4 | `/rewind [TURNS]`、`list`、`code/conversation/both [TURNS]` | 默认对话，显式文件/组合恢复 | S/A/R：原历史修订和新持久checkpoint共享入口〔E08，R4a-K〕 | U20选择器未实施 |
| X16-6-020 | §5.4 | `/export FILE [markdown/json]` | 导出实际有效对话 | S/A：共享日志导出，可在当前writer下读取〔E07〕 | 文件产物可核对；无新UI |
| X16-6-021 | §6.1 | `/mcp status/list/get/add/remove/enable/disable/reconnect` | scope、批准与会话连接实际生效 | S/A/R：配置与owner服务，真实stdio消费〔E09，R3c-M〕 | U18管理面板未做 |
| X16-6-022 | §6.1 | `/computer-use status/enable/disable/start/probe`；`/cua` | 区分状态，真实准备或探测 | S/A：原生CUA服务接线〔E10〕 | 物理桌面H05；不把mock当联调 |
| X16-6-023 | §6.1 | `/skills list/show/reload/install/uninstall/use` | 原生Skill目录与明确执行 | S/A：校验复制、scope、保留名、reload/同ID重开〔E10〕 | U18管理视图M |
| X16-6-024 | §6.1 | `/hooks list/add/remove/reload`、`commands …` | Python与命令Hook兼容共存 | S/A/R：原Python装配与九事件runtime独立命名空间〔E11，R3b〕 | 不是Claude插件包加载器 |
| X16-6-025 | §6.1 | `/plugins list/show/install/enable/disable/update/uninstall/configure`；`/plugin` | 原生插件生命周期 | S/A：目录/Git来源、disposer、同ID重开〔E10〕 | U18/U19；M |
| X16-6-026 | §6.2/§6.3 | `/tasks [list/show/add/done/set]`；`/todos` | Todo原生读写与持久记录 | S/A/R：统一规范化后调用Todo工具〔E01、E13，R2e〕 | U17面板未做 |
| X16-6-027 | §5.3 | `/plan`、`on/off`、`TASK` | 读取/设置批准与规划任务 | S/A：plan_read与原计划门，不另建循环〔E05〕 | 计划视图M |
| X16-6-028 | §5.3 | `/approve [补充说明]` | 使用原请求和计划ID批准继续 | S/A：缺pending明确错误；原批准响应进入运行〔E05〕 | M |
| X16-6-029 | §5.3 | `/deny` | 拒绝并清待批准状态 | S/A：清metadata与当前pending，不伪造已执行〔E05〕 | M |
| X16-6-030 | §6 | `/tools` | 当前会话工具目录 | S：读取session.agent.tools的名称/描述；实际执行仍受策略/动态目标门〔E01、E05、E15〕 | 动态搜索工具不等于全量目标直接暴露；M |
| X16-6-031 | §6 | `/login`、`discover`、`--office-auth PATH`、`--token` | 保留Box Office/显式provider登录 | S/A：私密输入、真实配置服务，登录后同ID重开〔E19〕 | H04未做真实账户刷新 |
| X16-6-032 | §6 | `/logout` | 清本机终端登录与关联偏好 | S/A：清认证及模型/档案/effort覆盖，交互退出〔E19、E03〕 | 不操作Claude账户；H04 |
| X16-6-033 | §6 | `/auth [status/refresh]` | 真实登录状态或刷新 | S/A：auth_status/refresh_login，凭据不作为输出明文〔E19〕 | 真实Office H04 |
| X16-6-034 | §6 | `/attach PATH …` | 为下一输入附加合法文件 | S/A：file_reference按workspace/显式目录校验，准备期再次验证〔E14，cli_input.py:105/120〕 | 文件选择器M；不凭context自授权 |
| X16-6-035 | §6 | `/image PATH …` | 附加实际图像，非图像拒绝 | S/A：MIME检查及共享图片预算；原始输入保持block顺序〔E14、E16〕 | 图片预览M |
| X16-6-036 | §6 | `/files` | 查看当前待发附件 | S/A：报告当前attachments列表，不声称已发给模型〔E01、E07〕 | M |
| X16-6-037 | §6 | `/detach` | 清空待发附件 | S/A：清当前pending列表，原历史不回写〔E01、E07〕 | M |
| X16-6-038 | §6 | `/theme auto/dark/light/plain`；`/color` | 选择规范主题 | S/A：共享设置激活；plain输出去ANSI〔E03、E18、E19〕 | 颜色逐项物理对齐M；U13 |
| X16-6-039 | §6 | `/tool-details` | 切换工具输出详情 | S/A：renderer.toggle_details与当前verbose记录〔E19〕 | U14细节呈现M |
| X16-6-040 | §6 | `/keybindings` | 显示实际按键映射 | S/A：打印KEYBINDINGS共享定义〔E01〕 | 物理终端映射H05/U22另测 |
| X16-6-041 | §6.2 | `/diff [ARGS]` | 显示真实工作区git diff | S/A：subprocess git --no-pager，stdout/stderr实际结果〔E13〕 | 不伪造差异；diff视觉M |
| X16-6-042 | §6.2 | `/git status/diff/log/branch/show` | 只读Git检查 | S/A：动作白名单，branch只允许查询选项〔E13、E01〕 | 非commit/push管理入口 |
| X16-6-043 | §5.4 | `/workspace [PATH]` | 查看当前目录/仓库状态或新会话切目录 | S/A：目标项目设置预检、原会话保留〔E07、E03〕 | R3a相关PTY；M |
| X16-6-044 | §6.3 | `/add-dir [PATH …]`；`/adddir` | 当前会话附加目录列表/原子增加 | S/A/R：文件/shell/input共同政策与同ID恢复〔E14，R2e〕 | 非永久偏好 |
| X16-6-045 | §6.3 | `/copy` | 复制最近可见assistant正文 | S/A/R：实际系统provider stdin、超时取消回收〔E14，R2e〕 | 物理剪贴板桌面H05；不安装依赖 |
| X16-6-046 | §6.3 | `/terminal-setup` | 返回实际能力与绑定需求 | S/A/R：terminal/supported/changed:false/bindings/reason〔E14，R2e〕 | U22；未修改不能说已配置 |
| X16-6-047 | §6 | `/stop` | 取消活动运行，空闲明确无运行 | S/A：RunHandle.cancel；取消路径保留真实结果〔E01、E07〕 | M；不把取消显示为成功 |
| X16-6-048 | §6 | `/steer TEXT` | 把补充指令送入当前运行 | S/A：共享prepare/inject；能力选项命令须新回合〔E01、E15〕 | M；不新造执行循环 |
| X16-6-049 | §6 | `/queue`、`clear`、`remove POSITION` | 原序查看/清空/删除指定待发项 | S/A：1-based位置验证，越界保留原队列〔E07，test_cli_commands.py:183〕 | 队列显示M；进程内待发状态 |
| X16-6-050 | §6 | `/retry` | 重试最后用户请求及原附件 | S/A：无历史时报错；复用last_prompt/last_attachments〔E07〕 | 模型再次调用不保证相同回答 |
| X16-6-051 | §5.4 | `/clear` | 清对话，保留system及当前Agent策略 | S/A：两CLI入口恢复policy；X16-5.4-027的真实下一请求回归覆盖modern/legacy，而非仅关闭重开〔E02、E07〕 | M |
| X16-6-052 | §5.4 | `/clear_all` | 清对话并关闭Python沙箱 | S/A：原沙箱shutdown与policy恢复；X16-5.4-027覆盖两CLI下一请求的策略唯一〔E07〕 | 回归关闭沙箱，真实Python宿主仍受H07；不改原生功能 |
| X16-6-053 | §6 | `/history` | 会话历史查询入口 | S：现代打印非system消息；legacy仅打印消息数量，行为差异可定位于cli.py:3806/3196〔E07〕 | 两适配器呈现未完全对齐；U14相关M |
| X16-6-054 | §6 | `/stats` | 当前会话实际统计 | S：两入口调用原print_stats，不制造provider价格〔E07、E19〕 | 统计排版M/U16 |
| X16-6-055 | §6 | `/sandbox`；`/sandbox_status` | 保留原生Python状态检查 | S/A：真实SandboxStatusTool；未启用明确报告〔E07〕 | 原生例外；H07环境限制 |
| X16-6-056 | §6 | `/log [FILE]` | 查看日志目录或指定日志 | S：原show_log_directory/read_log_file；无模型调用〔E07、E19〕 | 打开文件管理器属于物理宿主行为，未实测 |
| X16-6-057 | §6 | `/goal [status/set/pause/resume/progress/block/complete/clear]`或目标文本 | 保留原生持久目标生命周期 | S/A：实际Agent Goal与日志保存，缺文本/无目标明确反馈〔E13〕 | 原生例外；旧提示文案见§8 |
| X16-6-058 | §6/§6.1 | `/memory review`、`instructions list/show/set` | 原生候选审阅与分层项目指令各自管理 | S/A：local backend门及独立ProjectInstructionRuntime〔E12〕 | 不把instructions写成MEMORY；review物理选择M |
| X16-6-059 | §6 | `/exit`；`/quit`、`/q` | 持久收束后退出 | S/A：目录规范化后进入原会话清理，不另造退出路径〔E01、E07〕 | 退出文案/逻辑ID呈现M |
| X16-6-060 | §6/§1 | `/version` | 保留显式兼容版本查询，欢迎框不显示版本 | S：从包__version__打印Box Agent版本；不改版本号〔E01，cli_commands.py:571〕 | 已按D39澄清；非新增入口 |
| X16-6-061 | §6 | `/doctor` | 实际环境与连接诊断 | S/A：使用当前会话的显式config，原cmd_doctor〔E19，test_cli_commands.py:317〕 | 真实Office/CUA仍需H04/H05 |
| X16-6-062 | §6.2 | `/init` | 根据真实项目脚本创建缺失指导文件 | S/A：已有文件保留，参数错误拒绝〔E13，test_cli_commands.py:528〕 | 不替用户覆盖已有AGENTS |
| X16-6-063 | §6.2 | `/review [DETAILS]` | 以固定目标审查当前变更 | S/A：WORKFLOWS→原用户任务，未自动承诺审查结论〔E13〕 | 本轮不执行工作流模型 |
| X16-6-064 | §6.2 | `/security-review [DETAILS]` | 审查安全敏感变更并给可定位发现 | S/A：固定目标经原运行服务〔E13〕 | 不把发出任务当已完成审查 |
| X16-6-065 | §6.2 | `/commit [DETAILS]` | 检查并提交请求范围，不能自动push | S/A：固定指令明确本地commit边界〔E13〕 | 实际Git副作用仍经原权限/任务 |
| X16-6-066 | §6.2 | `/test [DETAILS]` | 按项目声明运行相关测试并报告实际结果 | S/A：固定任务目标，原工具执行〔E13〕 | 不预填测试通过 |
| X16-6-067 | §6.2 | `/lint [DETAILS]` | 运行实际项目lint | S/A：固定任务由同一服务执行〔E13〕 | 本轮未调用模型工作流 |
| X16-6-068 | §6.2 | `/build [DETAILS]` | 执行真实构建并报告产物/失败 | S/A：原任务执行路径〔E13〕 | 不等于发布/部署 |
| X16-6-069 | §6.2 | `/explain [DETAILS]` | 解释选定代码及依据 | S/A：固定目标加用户细节〔E13〕 | 回答质量无本轮真实模型证据 |
| X16-6-070 | §6.2 | `/fix [DETAILS]` | 定位问题、修复并做相关验证 | S/A：共享用户任务，原工具/权限有效〔E13〕 | 不自动扩出用户范围 |
| X16-6-071 | §6.2 | `/refactor [DETAILS]` | 按指定范围重构并验证 | S/A：固定目标，不创建第二循环〔E13〕 | 代码效果由后续真实任务评估 |
| X16-6-072 | §6.2 | `/docs [DETAILS]` | 更新与实际行为一致的项目文档 | S/A：固定目标沿原任务入口〔E13〕 | 不将本清单写作视为该工作流实测 |
| X16-6-073 | §6.2 | `/pr [DETAILS]` | 工作区生成Markdown PR草稿，不创建远端对象 | S/A：明确draft指令，已有draft目标断言〔E13，test_cli_commands.py:732〕 | 不做GitHub发布 |
| X16-6-074 | §6.2 | `/issue [DETAILS]` | 调查后写Markdown issue草稿，不远端发送 | S/A：固定目标保留证据与本地草稿边界〔E13〕 | 不做外部消息发送 |
| X16-6-075 | §6.2 | `/teleport QUERY [--path/--include/--limit]` | 本地rg搜索，无模型调用 | S/A：路径/内容各默认20、上限200、超时与截断明示〔E13〕 | 依赖已有rg；不自动安装 |
| X16-6-076 | §6.2 | `/debug-tool-call` | 最近有效调用及同ID结果，不重放 | S/A：missing/recorded/成功失败真实区分〔E13，test_cli_commands.py:704〕 | 调试内容不等于再次授权执行 |
| X16-6-077 | §6 | `/setup` | 配置Office或显式provider，成功后重装配 | S/A：原wizard暂停终端、同ID重开；取消保持当前配置〔E19、E07〕 | 首次配置物理交互H04/H05 |
| X16-6-078 | §5.3 | `/fast` | fast/standard切换，独立于effort | S/A：set_execution_profile及实际Skill范围〔E02〕 | M |
| X16-6-079 | §5.4 | `/budget TOKENS` | 当前上下文预算有界生效 | S/A：共享设置及原生窗口限制〔E06、E03〕 | 不扩大provider窗口 |
| X16-6-080 | §6 | `/output-style compact/verbose` | 切换工具输出详略 | S/A：复用verbose设置与renderer，非法值拒绝〔E01、E19〕 | U19输出样式界面未新增 |

#### 实际管理子命令目录（19项）

`ui.md`列出的16项之外，源码还保留install-browser、install-node、trace-viewer三个Box原生入口。这里记录现有行为，不代表执行安装或打开应用。语法不能一概等同slash：例如离线`config`管理provider，而slash`/config`是settings别名；离线sessions要求显式ID，purge要求--yes。

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-6-081 | §6 | `box-agent agents list/show/default/create/import/export` | 原生定义管理离线可用 | S/A：create NAME FILE、import FILE、export NAME FILE；list/show不连模型〔E02、E19〕 | 未新增编辑界面 |
| X16-6-082 | §6/§5.2 | `box-agent settings show/get/set` | 与共享偏好/范围一致 | S/A/R：default list、show/get有效层；set专用scope校验〔E03，R3a〕 | config子命令另列 |
| X16-6-083 | §6/§6.1 | `box-agent mcp add/list/get/remove --scope …` | 配置管理不启动server/model | S/A/R：真实离线进程marker验证未启动，JSON或显式@FILE〔E09，R3c-M〕 | 不把saved:true解释为connected |
| X16-6-084 | §6/§5.4 | `box-agent sessions list/rename/fork/export/rewind/exists/delete/trash/restore/purge` | 按ID处理原生日志与回收 | S/A：trash兼容deleted；purge ID --yes；离线rewind为对话语义〔E07、cli.py:4042〕 | 不把离线rewind宣称文件恢复UI |
| X16-6-085 | §6/§6.1 | `box-agent plugins …` | 原生安装/启停/更新/卸载 | S/A：manage_extension共享安装校验和scope〔E10、E19〕 | Git来源下载需网络；不本轮执行 |
| X16-6-086 | §6/§6.1 | `box-agent skills …` | 原生Skill目录/安装管理 | S/A：复用同一manage_extension，文件校验与保留名〔E10〕 | 离线管理不等于运行Skill任务 |
| X16-6-087 | §6 | `box-agent login [--office-auth PATH/--token]` | 保留原生Office/私密令牌入口 | S/A：auth_command在任务装配前执行〔E19〕 | H04真实账户未测 |
| X16-6-088 | §6 | `box-agent logout` | 清终端认证与关联模型偏好 | S/A：认证服务及model/profile/effort清层〔E19、E03〕 | 不影响其他产品账号 |
| X16-6-089 | §6 | `box-agent auth [status/refresh]` | 返回真实状态或尝试刷新 | S/A：共享认证服务；失败保留真实原因〔E19〕 | H04，不伪造刷新成功 |
| X16-6-090 | §6/§6.2 | `box-agent init` | 创建缺失项目说明/设置，保留已有内容 | S/A：零参数本地初始化，真实CLI无凭据用例〔E13、E19〕 | 不启动模型 |
| X16-6-091 | §6 | `box-agent log [FILE]` | 原生日志目录/内容查看 | S：原show/read分派〔E19，cli.py:4120〕 | 物理文件管理器未测 |
| X16-6-092 | §6 | `box-agent goal status/set/pause/resume/complete/clear/progress/block` | 原生持久目标生命周期 | S/A：支持workspace、session-id/resume、evidence/progress、json；显式SessionLog写入〔E13，cli.py:1012/1319〕 | 原生例外，不声称Claude等价命令 |
| X16-6-093 | §6 | `box-agent setup` | 启动原生配置向导 | S/A：显式config文件隔离与取消/保存路径〔E19〕 | 真实Office/物理UI未测 |
| X16-6-094 | §6/§5.2 | `box-agent config [KEY/--get/--set/--list/--edit/--json]` | 管理provider YAML，不写错偏好文件 | S/A：默认脱敏；`--show-secrets`为既有显式查询选项〔E19，cli.py:1470〕 | 本轮未输出任何真实凭据；编辑器环境未测 |
| X16-6-095 | §6 | `box-agent doctor [--json]` | 真实环境和可用性诊断 | S/A：共享cmd_doctor、显式配置隔离〔E19〕 | 依赖/账户不足时应报实况 |
| X16-6-096 | §6原生保留 | `box-agent install-browser` | 保留浏览器/PPT所需运行时安装入口 | S：原安装函数与CLI分派〔E19，cli.py:1944/4150〕 | 本轮未安装；真实环境验收未做 |
| X16-6-097 | §6原生保留 | `box-agent trace-viewer` | 保留本地trace查看入口 | S：原离线launcher读取trace JSONL〔E19，trace_viewer/launcher.py:18〕 | 浏览器页面未启动/未验视觉 |
| X16-6-098 | §6 | `box-agent install-cua [--archive/--manifest/--allow-development-signature]` | 保留真实CUA Driver准备入口 | S：原归档/receipt/显式开发签名参数分派〔E19，cli.py:1428/4164〕 | 物理macOS Driver与H05未测 |
| X16-6-099 | §6原生保留 | `box-agent install-node [--version]` | 保留macOS、Windows、Linux的受管Node安装入口 | S：原默认版本选择及`runtime.py::NodeRuntimeManager.install_for_current_platform`三平台分派；帮助文字据此澄清〔E19，cli.py:1999/4160〕 | 本轮不安装、不改版本号，不以入口存在宣称三平台环境验收 |

### §6.1 扩展与项目指令的独立操作

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-6.1-001 | §6.1 MCP | `/mcp status`，对比configured/pending/connected/failed | 状态反映当前会话真实连接/批准，不能只凭配置存在报可用 | S/A/R：owner snapshot带generation、state、toolCount、diagnostics〔E09，R3c-M〕 | U18管理面板M |
| X16-6.1-002 | §6.1 MCP | `/mcp list --scope user`和project | 读取正确scope，默认user，project为.mcp.json | S/A/R：共享配置服务与真实离线CLI分别保存/读取〔E09，R3c-M〕 | 输出脱敏；不等于连接成功 |
| X16-6.1-003 | §6.1 MCP | `/mcp get NAME --scope …`；未知NAME | 返回该scope定义或明确错误 | S/A：get按name查找并脱敏，参数/类型错误不默默换scope〔E09〕 | 无新增面板 |
| X16-6.1-004 | §6.1 MCP | add NAME JSON对象文本或`@FILE`；错误JSON/保留名 | 校验后保存；不能把路径猜作JSON或绕过受管名字 | S/A/R：显式文件解析、protected_names、原子配置操作；saved:true/connected:false〔E09，R3c-M〕 | 普通凭据值不输出明文 |
| X16-6.1-005 | §6.1 MCP | remove NAME后重读对应scope | 移除目标定义，不改另一scope同名项 | S/A/R：共享配置与项目owner独立来源事实〔E09，R3c-M〕 | 新配置启用按reload/批准流程 |
| X16-6.1-006 | §6.1 MCP | 未批准项目配置时list/prompt；再enable NAME | 批准前不启动；enable批准当前指纹 | S/A/R：真实stdio marker证明批准前未启动，审批后同会话可调用〔E09，R3c-M〕 | U22信任选择器未做 |
| X16-6.1-007 | §6.1 MCP | disable NAME或ACP project revoke | 撤销当前批准，新的调用不再使用旧授权 | S/A：撤销隔离新调用，已在途调用仍按原owner收束〔E09，test_project_mcp.py:310〕 | 不关闭其他会话同名连接 |
| X16-6.1-008 | §6.1 MCP | reconnect NAME；网络故障与鉴权错误 | 只重连所属连接；不能借重试跨owner或无界重复鉴权 | S/A：共享owner、readiness恢复和auth failure路径〔E09，test_project_mcp.py:254〕 | 网络/凭据真实环境未测 |
| X16-6.1-009 | §6.1 MCP | ACP `_mcp/project` reload，随后用旧fingerprint批准 | 显式加载快照；变化需重新批准，旧指纹拒绝 | S/A/R：真实RPC可达，mutation不被自身admission误拒绝〔E09，R3c-M〕 | 非新增slash reload命令 |
| X16-6.1-010 | §6.1 MCP | 初始配置无效或有效快照后reload失败 | 初始错误阻断该来源；失败reload不破坏已有有效snapshot | S/A：initial-invalid gate及snapshot保留测试〔E09，test_project_mcp.py:136/178〕 | 不偷偷回退同名全局来源 |
| X16-6.1-011 | §6.1 MCP | 两workspace同名server；切Agent；owner关闭/撤销 | 连接/工具/资源按会话隔离，Agent限制真实生效 | S/A/R：真实双workspace与单独catalog/generation用例〔E02、E09，R3c-M〕 | 逻辑owner不夸大为独立OS沙箱 |
| X16-6.1-012 | §6.1 MCP | 首任务前预配置发现，参数含环境变量或缺变量 | 完成真实后台发现；连接时展开，诊断不泄露展开凭据 | S/A：readiness、source snapshots及变量缺失脱敏〔E09，test_project_mcp.py:340〕 | 未验证外部真实服务凭据 |
| X16-6.1-013 | §6.1 CUA | `/computer-use status`或`/cua status` | disabled/not_probed/ready/unavailable可区分 | S/A：_cua_status读真实service/readiness〔E10，terminal_mcp.py:253〕 | H05物理桌面未测 |
| X16-6.1-014 | §6.1 CUA | enable后查看实际准备结果 | 保存配置且真实准备；缺driver/禁用host不能称ready | S/A：scope配置、source解析与service.prepare/reconnect〔E10〕 | 真实Driver未安装/启动；H05 |
| X16-6.1-015 | §6.1 CUA | disable后再status | 真实禁用并清理本次服务 | S/A：reconcile、manager.close、close_pending、disabled状态〔E10〕 | 物理设备状态未测 |
| X16-6.1-016 | §6.1 CUA | start，分别已就绪/驱动不可用 | 走真实启动/准备，失败报告实际状态 | S/A：既有CUA manager/adapter路径〔E10〕 | 不声称本轮启动成功 |
| X16-6.1-017 | §6.1 CUA | probe可达/不可达端点 | 真实探测，不因配置有地址判ready | S/A：adapter.ready与失败结果〔E10〕 | 本机桌面端点H05 |
| X16-6.1-018 | §6.1 Skill | `/skills list` | 读取原生管理目录与来源，可展示禁用项及真实disabled/available状态 | 源码/既有回归定义：管理目录使用include_disabled；查看不激活Skill，可调用范围和Agent ceiling另约束use、显式及模型调用〔E02、E10〕 | U18管理呈现M |
| X16-6.1-019 | §6.1 Skill | `install DIR --scope user/project`；非法包/内置同名 | 校验再复制，保留内置名，不执行任意安装声明 | S/A：manage_extension与Skill校验；真实项目Skill生命周期进程〔E10，进程:1581〕 | 本轮不安装真实第三方包 |
| X16-6.1-020 | §6.1 Skill | `uninstall NAME`，再查目录/当前会话 | 从指定来源移除，重装配实际范围 | S/A：原服务删除与同ID重开，待发状态交接〔E10、E07〕 | M；不删除其他scope定义 |
| X16-6.1-021 | §6.1 Skill | 改文件后`reload` | 显式重新读取，保持同ID与历史 | S/A：shared loader重装配，显式旧调用兼容〔E10、E07〕 | 无新增热加载面板 |
| X16-6.1-022 | §6.1 Skill | `use NAME TASK`及无冲突`/NAME TASK` | 明确任务走原Skill入口与权限范围 | S/A：host explicit_skill_invocation标志；不存在/被禁用明确拒绝〔E10、E15〕 | 标志不能由用户context自行伪造 |
| X16-6.1-023 | §6.1 Skill | 同名custom冲突时执行`/NAME`再显式`/skills use NAME` | 含糊调用报冲突，显式Skill保留 | S/A/R：实际启用Skill目录参与冲突判定，ACP不发布含糊custom〔E15，R3c-C〕 | 不静默运行另一种任务 |
| X16-6.1-024 | §6.1 Python Hook | `/hooks list` | 分开报告configured与loaded真实列表 | S/A：原config与当前实例类型，不冒充命令Hook清单〔E11〕 | 原生例外；U18 |
| X16-6.1-025 | §6.1 Python Hook | `add MODULE.CLASS`；导入失败 | 全部导入验证后保存，失败不换当前实例 | S/A：load_hooks数量验证、保存失败用例〔E11，test_cli_commands.py:571/613〕 | 可信原生Python扩展，不加载Claude包 |
| X16-6.1-026 | §6.1 Python Hook | `remove MODULE.CLASS`后继续同一对话 | 保存后关闭旧会话并同ID装配 | S/A：原装配生命周期与真实PTY hook add/remove〔E11、E07，进程:1369〕 | M；待发内容按§5.4保留 |
| X16-6.1-027 | §6.1 Python Hook | `reload`，模拟写失败 | 成功才invalidate/reload并重开；失败保持旧行为 | S/A：保存先于模块重载；运行中直接管理拒绝〔E11，test_cli_commands.py:635〕 | 不伪报已激活 |
| X16-6.1-028 | §6.1 Python Hook | 活动运行中输入变更命令/直接调用服务 | 交互排到结束后处理，直接活动变更拒绝 | S/A：during_run队列与_hooks busy门；失败保留会话〔E01、E11〕 | M；不能在tool运行中替换provider |
| X16-6.1-029 | §6.1 command Hook | `/hooks commands list`或ACP `_hooks/commands` list | generation/来源/事件/命令/指纹/approved/active/diagnostics可查 | S/A/R：真实ACP stdio list暴露待批准准确command〔E11，R3b〕 | U18/U22；command不额外发给模型 |
| X16-6.1-030 | §6.1 command Hook | 改磁盘后list，再reload | 磁盘不自动扩权；显式空闲reload换快照 | S/A：CommandHookRuntime.manage与shared idle门〔E11〕 | 未执行条目不显示成功 |
| X16-6.1-031 | §6.1 command Hook | approve ID；同时改源内容或旧fingerprint | 项目/local批准须匹配当前指纹，用户来源可用 | S/A/R：共享approval store、CAS/复核、真实RPC冲突〔E11，R3b〕 | 首次信任UI未做 |
| X16-6.1-032 | §6.1 command Hook | revoke ID后再触发事件 | 新快照不再执行被撤销项，失败不半发布 | S/A：显式host撤销/换代，provider按会话快照〔E11〕 | 同ID重开保留已批准事实而非重新读磁盘放行 |
| X16-6.1-033 | §6.1、interfaces§13 | PreToolUse执行成功/exit2；Python hook改参数 | 前置拒绝不能执行工具；最终参数重新schema/权限/ceiling检查 | S/A：原HookBus与真实调用门接线〔E05、E11、E15〕 | 命令stdout不能改参数或成为授权 |
| X16-6.1-034 | §6.1、interfaces§13 | PostToolUse报错，或工具前置已拒绝 | 已发生动作仅报告后置错误；未实际调用不伪造Post事件 | S/A：实际on_invoke回执，batch预读也共用门〔E11，test_command_hook_gates.py:280〕 | 后置失败不宣称撤销工具效果 |
| X16-6.1-035 | §6.1、interfaces§13 | UserPromptSubmit拒绝；接受后重放/内部续跑 | 接受前执行；已接受重放和内部续跑不重复 | S/A/R：真实ACP阻断使模型不启动，stdout不污染协议〔E11、E15，R3b〕 | 有效文本+原身份，不能当系统授权 |
| X16-6.1-036 | §6.1、interfaces§13 | 正常完成触发Stop连续exit2 | 原循环最多2次反馈续跑，之后HOOK_STOP_LIMIT | S/A：before_finish结构化门及精确次数断言〔E11，test_command_hook_gates.py:47〕 | 错误/取消/等待/预算终止不复活 |
| X16-6.1-037 | §6.1、interfaces§13 | 并行child触发SubagentStop；batch exit2 | child计数独立；batch单次generate后HOOK_STOP_BLOCKED，不转循环 | S/A：general/batch与兄弟隔离用例〔E11，test_command_hook_gates.py:143/265〕 | 不伪称预算耗尽或成功 |
| X16-6.1-038 | §6.1、interfaces§13 | 新建/恢复/重装配实际open | SessionStart按真实生命周期reason触发，不是每轮 | S/A/R：prepare_project_services、同步Session首次使用补启动；真实ACP marker〔E11，R3b〕 | UI切换不等于无条件多发事件 |
| X16-6.1-039 | §6.1、interfaces§13 | close时SessionEnd失败或取消 | End与真实关闭对应；hook错误不阻止资源清理 | S/A/R：AgentSession.aclose及真实stdio退出marker〔E11，R3b〕 | 不把未清理连接报已关闭 |
| X16-6.1-040 | §6.1、interfaces§13 | 压缩未达阈值/真实尝试/exit2 | 仅真实尝试一次PreCompact，日志锁前等待；阻断无fallback | S/A/R：cut候选、manual/auto/reactive及T04零cut卸载〔E06、E11，R4a-T〕 | hook通过不保证压缩产生变更 |
| X16-6.1-041 | §6.1、interfaces§13 | 触发权限协商Notification，再令hook失败 | 当前只派发permission_request；失败诊断不递归通知 | S/A：真实权限门的Notification payload〔E05、E11〕 | U23其他桌面通知不在本批 |
| X16-6.1-042 | §6.1、interfaces§13 | 超时/取消命令及其child；Windows空格/Unicode路径 | 单command≤5秒、chain≤10秒；拥有的进程树回收并等待 | S/A：POSIX进程组、Windows原Job挂起分配再恢复，shell使用COMSPEC〔E11〕 | Windows专用自动用例与本机POSIX证据分开 |
| X16-6.1-043 | §6.1、interfaces§13 | hook输出超过32KiB并向stdout打印噪音 | 两stream各保留≤32KiB且持续排空；JSON仅stdin，stdout不混ACP | S/A/R：进程边界/截断/取消用例，真实ACP噪音隔离〔E11，R3b〕 | 不把输出当权限应答 |
| X16-6.1-044 | §6.1 plugin | `/plugins list`或`/plugin list` | 展示bundled及原生registry来源/版本/active | S/A：host.discover与原安装目录分开返回〔E10〕 | U18面板M |
| X16-6.1-045 | §6.1 plugin | `show NAME`，包括cua/repl | 查看实际包/内置配置，不宣称未启用能力ready | S/A：bundled配置与manage_extension分派〔E10〕 | 不载入其他产品manifest |
| X16-6.1-046 | §6.1 plugin | `install SOURCE [--ref REV] --scope …` | 本地目录快照；Git来源记录可更新来源 | S/A：安装校验与真实本地包生命周期进程〔E10，进程:1490〕 | 网络安装未本轮执行 |
| X16-6.1-047 | §6.1 plugin | `enable NAME` | 原包启用后同ID重装配，实际能力生效 | S/A：restart_required→SessionSwitch，原session生命周期〔E10、E07〕 | M；保留待发状态 |
| X16-6.1-048 | §6.1 plugin | `disable NAME`并立即再次访问其工具 | disposer先于重开；不能继续借旧能力 | S/A：plugin lifecycle与进程disable用例〔E10〕 | 不关闭无关会话资源 |
| X16-6.1-049 | §6.1 plugin | `update NAME`，比较Git与目录快照来源 | 仅可更新来源按已记录来源更新；目录快照不伪称拉新版本 | S/A：原安装服务来源规则〔E10〕 | Git远端更新未本轮实际执行 |
| X16-6.1-050 | §6.1 plugin | `uninstall NAME`后重装配 | 移除目标包，旧实例先释放 | S/A：真实PTY install/disable/enable/uninstall进程〔E10〕 | U18管理视图M |
| X16-6.1-051 | §6.1 plugin | `configure cua JSON`；非法schema | 原CuaConfig验证、保存，成功后同ID重开 | S/A：原生schema与保存失败边界〔E10，test_cli_commands.py:670〕 | 配置成功不等于物理Driver就绪 |
| X16-6.1-052 | §6.1 plugin | `configure repl JSON`；其他name | 原ReplConfig验证；未知可配置插件拒绝 | S/A：仅cua/repl允许，原YAML保存及生命周期〔E10〕 | Python实际宿主H07 |
| X16-6.1-053 | §6.1 instructions | `/memory instructions list`或ACP list | revision、source id/scope/path/editable/active/diagnostics可查 | S/A/R：共享runtime，缺失固定来源也能列出用于修复〔E12，R3b〕 | U18管理UI未做 |
| X16-6.1-054 | §6.1 instructions | `show ID`或ACP read；未知ID/只读祖先 | 读取准确来源正文/修订，不能用任意路径越界 | S/A/R：stable source ID、祖先只读、CRLF摘要身份〔E12，R3b〕 | 固定祖先发现不授权整个目录 |
| X16-6.1-055 | §6.1 instructions | `set ID FILE`或ACP write expectedRevision | UTF-8读取、目标管理权限、revision CAS与原子写 | S/A/R：过期revision拒绝、双writer、写失败/取消不覆盖外部编辑〔E12，R3b〕 | 不向原生MEMORY后端冒名写入 |
| X16-6.1-056 | §6.1 instructions | user/祖先/workspace/授权子目录各放AGENTS/CLAUDE | 按来源顺序与目录作用域统一装配 | S/A：同目录AGENTS在CLAUDE前，项目root/显式目录边界〔E12〕 | 不修改三固定模板和身份 |
| X16-6.1-057 | §6.1 instructions | 首次读取/写入子目录；full访问未显式根 | 只激活已授权发现范围；首次写前新规则先交付并要求重试 | S/A：工具实际目标、并行首次读写与request snapshot用例〔E12〕 | full文件权限不等于扫描任意外部指令 |
| X16-6.1-058 | §6.1 instructions | 独立`@path`导入、围栏内文本、循环/越界/缺失 | 原位导入；代码围栏不导入；非法图阻断相关提交 | S/A：每跳真实根校验；深度8/64文件/单64KiB/总512KiB，明确错误不截断〔E12〕 | 用户附件语法保持独立 |
| X16-6.1-059 | §6.1 instructions | 改/清空已激活来源，再进行父/子请求或手动compact | 按hash刷新；空源零额外prompt；删除旧managed块不改原history | S/A/R：多system/block、空图与child/compact；714f972实际request/header同步当前投影，父两轮及child两请求持久验证〔E12、E11、E21，R5a-fix〕 | canonical history及已写旧字节不回写；无UI新增 |
| X16-6.1-060 | §6.1 instructions | 非UTF-8、过大文件、symlink重定向或忙时write | 保留可修复诊断/ID；拒绝半图及非法修改 | S/A：读身份复核、stable ID、idle门及明确机器错误〔E12〕 | 不以错误内容继续发模型 |
| X16-6.1-061 | §6.1 memory | `/memory review`，分别local/nonlocal backend、空候选 | 保留原生候选晋升审阅；非local不能冒充成功 | S/A：原local manager候选/mark_proposed/negotiator路径〔E12〕 | 审阅物理界面M；不等于instructions编辑 |
| X16-6.1-062 | §6.1 Skill | `/skills show NAME`，包括禁用或不存在的名称 | 管理查看可返回禁用定义并标记available:false；不存在沿既有错误，不激活、不新增Skill日志或对话 | 源码/既有回归定义：test_skill_show_returns_body_and_native_availability_without_activating；use、显式及模型调用仍受可调用范围/Agent ceiling约束〔E02、E10〕 | 无新增详情面板；当前未重跑该回归 |

### §6.2 项目工作流与本地操作

十二个工作流已分别列在 X16-6-063～074；下表补其共享执行边界与独立本地动作，不以“发出了任务”冒充任务完成。

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-6.2-001 | §6.2 | 空项目运行init，再在已有AGENTS/settings的项目重试 | 仅创建缺失文件，检查命令来自项目已声明脚本 | S/A：test_cli_commands.py:528检查真实内容及原文件保持〔E13〕 | 不是自动执行项目脚本 |
| X16-6.2-002 | §6.2 | `/tasks`、`list`或`show ID` | 读取原生Todo当前状态 | S/A：Todo读工具与原持久日志〔E13〕 | U17列表面板未做 |
| X16-6.2-003 | §6.2 | `/tasks add TEXT`，随后再次list | 新建任务并走原生状态/ID转换 | S/A：共享Todo工具，既有状态迁移断言〔E13，test_cli_commands.py:544〕 | 不只显示临时终端文字 |
| X16-6.2-004 | §6.2 | `/tasks done ID`，与无效ID对照 | 标记指定任务完成，错误保留原状态 | S/A：原Todo真实结果与日志回执〔E13〕 | 不把未执行项批量标完成 |
| X16-6.2-005 | §6.2 | `/tasks set JSON`，缺参或非法JSON后继续会话 | 在调用前校验，成功才持久变更 | S/A/R：缺JSON不调用Todo；真实进程仍可继续任务〔E13，进程:817〕 | 不吞解析错误 |
| X16-6.2-006 | §6.2 | `/diff`及`/git status/log/branch/show` | 显示真实仓库输出，查询入口保持只读 | S/A：实际subprocess；首动词白名单、branch查询参数限制〔E13〕 | 其他Git动词参数的只读边界待必要验收，不将全参数组合标通过 |
| X16-6.2-007 | §6.2 | 任一固定工作流附用户DETAILS | 固定目标加细节进入原运行/权限/持久化路径 | S/A：WORKFLOWS和CommandOutcome.prompt；已有实际PTY任务入口〔E13，进程:1275〕 | 本轮不调用真实模型评判工作成果 |
| X16-6.2-008 | §6.2 | pr/issue草稿任务与commit任务分别执行到工具边界 | pr/issue只本地Markdown草稿，commit不push | S/A：固定目标逐条写明，draft单测验证实际传入文本〔E13〕 | 未创建外部对象；执行仍需原权限 |
| X16-6.2-009 | §6.2 | teleport普通/含空格QUERY，配path/include/limit | 本地rg路径与内容各默认20，limit范围1–200 | S/A：参数解析、workspace约束、15秒超时与真实rg用例〔E13，test_cli_commands.py:685〕 | 依赖已有rg；未安装工具 |
| X16-6.2-010 | §6.2 | teleport结果超过limit、rg缺失/失败 | 明示截断或失败，不输出模型猜测 | S/A：限额结果与原进程返回；不生成用户模型任务〔E13〕 | 不能用空结果掩盖缺依赖 |
| X16-6.2-011 | §6.2 | debug-tool-call后制造同名但不同ID回执/缺回执 | 只查最后有效调用和同ID结果；缺结果missing，缺状态recorded | S/A：有效历史与精确ID关联；不会调用该工具〔E13，test_cli_commands.py:704〕 | 无重放授权副作用 |
| X16-6.2-012 | §6原生Goal | `/goal`或`status`，与离线goal --json对照 | 查询原生持久目标及其实际状态 | S/A：原Agent Goal和cmd_goal/SessionLog查询〔E13〕 | 原生例外；不声称Claude有同入口 |
| X16-6.2-013 | §6原生Goal | `/goal set OBJECTIVE`或直接目标文本 | 设置目标并持久保存，空目标明确错误 | S/A：set_goal与_save_cli_goal/save_goal〔E13〕 | 旧说明文字按§8记录 |
| X16-6.2-014 | §6原生Goal | `/goal pause` | 暂停目标对后续回合的作用 | S/A：原pause_goal；无目标给实际反馈〔E13〕 | 不伪称删除目标 |
| X16-6.2-015 | §6原生Goal | `/goal resume` | 恢复既有目标 | S/A：resume_goal与持久更新〔E13〕 | 与会话resume是不同域 |
| X16-6.2-016 | §6原生Goal | `/goal progress TEXT` | 增加进展事实，缺文本拒绝 | S/A：update_goal_progress，离线支持重复--progress〔E13〕 | 进展文字不是任务完成证明 |
| X16-6.2-017 | §6原生Goal | `/goal block REASON` | 保留目标并记录阻塞原因 | S/A：原block_goal校验及状态〔E13〕 | 不等待或制造外部审批 |
| X16-6.2-018 | §6原生Goal | `/goal complete [EVIDENCE]` | 原生显式完成及证据记录 | S/A：complete_goal，离线--evidence；无目标不伪成功〔E13〕 | 用户执行此命令的声明与真实工具成功分开 |
| X16-6.2-019 | §6原生Goal | `/goal clear` | 清除持久目标；无目标明确报告 | S/A：clear_goal及原日志保存〔E13〕 | 不等于clear对话 |

### §6.3 目录、复制、终端诊断与别名服务

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-6.3-001 | §6.3 | `/add-dir`、`/adddir`空参 | 仅列当前会话显式附加目录，活动回合也能查询 | S/A/R：共享session_directories与busy区分〔E14，R2e〕 | 不写用户/项目默认 |
| X16-6.3-002 | §6.3 | 一次添加有效目录、文件、不存在目录及重复路径 | 全部校验/规范化/去重后一起激活；任一错误不部分增加 | S/A/R：normalize_directories与原子政策发布测试〔E14，R2e〕 | Windows反斜杠/Unicode有独立平台证据 |
| X16-6.3-003 | §6.3 | 添加成功后实际file、shell和输入附件访问 | 三处共享同一集合，不能仅列表增加 | S/A/R：目录权限/输入版本复核与真实headless/PTY〔E14，R2e〕 | 原deny/plan/调用上限仍有效 |
| X16-6.3-004 | §6.3 | 加目录时有运行竞争、保存失败或同ID重开 | busy拒绝，失败旧策略保留；恢复重新验证目录 | S/A/R：锁、late publication、rollback与删除目录恢复用例〔E14，R2e〕 | 磁盘不可继续故障明确失败，不假装事务成功 |
| X16-6.3-005 | §6.3 | fork/new/workspace切换后再查附加目录 | 不继承原显式附加目录 | S/A：新owner重建，fork不扩权〔E14，test_terminal_directories.py:216〕 | 同ID恢复与显式新建有意区别 |
| X16-6.3-006 | §6.3 | `/copy`，最近assistant含多行Unicode/思考/工具块/控制序列 | 只复制可见正文，保留正常文字与行尾 | S/A/R：有效原历史优先于压缩摘要，UTF-8/带BOM UTF-16LE stdin〔E14，R2e〕 | 不把工具输出或思考当正文 |
| X16-6.3-007 | §6.3 | 空正文、缺provider、非零、5秒超时、取消 | 全部明确失败；拥有进程回收，不报copied:true | S/A：各provider错误与取消回收测试〔E14〕；R2e utilities | 不安装剪贴板软件；物理剪贴板未联调 |
| X16-6.3-008 | §6.3 | `/terminal-setup`于已知/未知终端环境 | 返回真实terminal/supported/bindings/reason及changed:false | S/A/R：已知终端也不等于Shift+Enter已绑定；unknown保持未知〔E14，R2e〕 | U22宿主按键配置未做 |
| X16-6.3-009 | §6.3 | `/todos`执行list/add/done/set，与/tasks对照 | 所有参数与Todo结果完全复用 | S/A/R：别名规范化到同一服务与真实PTY接线〔E01、E13，R2e〕 | U17任务面板未做 |
| X16-6.3-010 | §6.3 | 显式别名、规范名、部分前缀在两CLI入口调用 | 规范名/显式别名精确匹配优先，help/联想列规范名 | S/A/R：共享CommandSpec、alias映射及精确输入层/PTY验证〔E01，R2e〕 | 不能由说明文字推断额外别名 |

### §6.4 自定义命令、普通资源与子代理类型

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-6.4-001 | §6.4、interfaces§16 | 用户/项目commands目录放顶层UTF-8 Markdown，另放深层/超限文件 | 每来源≤256文件、每定义≤64KiB；不执行发现内容 | S/A：load_command_catalog只读、来源诊断与字节/文件上限〔E15，test_custom_commands.py:215/252〕 | 新命令选择器未实现 |
| X16-6.4-002 | §6.4 | 大小写同名、项目覆盖、非法项目同名与其他合法命令并存 | casefold键；项目优先；坏项目定义阻断本名但不遮蔽其他合法项 | S/A：项目不回退用户、同来源重复、有效目录独立测试〔E15〕 | 不把诊断定义发布为可调用 |
| X16-6.4-003 | §6.4 | 自定义名为内置规范名/别名；与有效Skill同名 | 内置始终可调用；Skill含糊调用报COMMAND_NAME_CONFLICT | S/A/R：运行时从共享COMMANDS目录保护全部规范名/别名；参数化测试覆盖help/todos/info/adddir/q代表名称，真实ACP检查help/q冲突及同名Skill〔E15，R3c-C〕 | 代表性断言不等于全部95个名称逐个测试；`/skills use NAME`保留显式语义 |
| X16-6.4-004 | §6.4 前言name | 省略name、合法name、不等于文件名、非法名称 | 可省略；字符串规范化后须等文件名，名称沿Skill语法 | S/A：`[a-zA-Z0-9][a-zA-Z0-9._-]*`，错误提供诊断〔E15〕 | 不额外发明命名语法 |
| X16-6.4-005 | §6.4 前言description | 省略/字符串/非字符串description | 省略为空，合法值进入目录，非字符串拒绝 | S/A/R：strict parser与ACP真实description字段〔E15，R3c-C〕 | 不代表新的菜单已实现 |
| X16-6.4-006 | §6.4 前言argument-hint | 省略/字符串/错误类型hint | 仅提示用途；目录argumentHint与ACP input.hint一致 | S/A/R：实际available_commands_update payload断言〔E15，R3c-C〕 | 不当作参数解析或授权模板 |
| X16-6.4-007 | §6.4 前言allowed-tools | 省略、单字符串、数组、空串/[]、null或空数组项 | 省略继承；显式空无工具；null/空项/非字符串非法 | S/A：共享Tool(specifier)解析保留括号内内容，纯值snapshot区分null/[]〔E15〕 | 不是允许规则，不免审批 |
| X16-6.4-008 | §6.4 前言model | 当前/授权auto候选、手动锁异值、空串/未知模型 | 只可选已授权模型；字段必须真实生效，非法拒绝 | S/A/R：模型绑定验证在history/hook前；真实CLI局部字段及ACP目录过滤〔E15，R3c-C〕 | 不增加provider凭据或改变默认模型 |
| X16-6.4-009 | §6.4 前言错误 | 重复YAML键、未知字段、错误类型/未闭合前言 | 明确诊断，不静默忽略已声明能力 | S/A：UniqueLoader及严格字段集合、坏定义不伪正常〔E15〕 | 无新增编辑器 |
| X16-6.4-010 | §6.4 | 首text block开头`/name`，正文中斜杠或首block非text | 仅完整开头token触发；只替换首text，其余blocks逐字保序 | S/A：多text/image/resource_link及前导空白用例〔E15〕 | 不先合并文本再移动附件 |
| X16-6.4-011 | §6.4 参数 | `/demo  A  `、换行、CRLF、引号和Unicode参数 | 消费首逻辑分隔符，其他尾部原样；CRLF整体消费 | S/A/R：` A  `尾部、字面引号/换行与真实headless/stream-json结果〔E15，R3c-C〕 | 不用strip/shlex产物替代原span |
| X16-6.4-012 | §6.4 展开 | 正文多次`$ARGUMENTS`、无占位或参数含反引号/变量 | 单次字面替换；无占位时追加Arguments；不递归、不执行Shell | S/A/R：原始span与非递归展开单测及真实CLI〔E15，R3c-C〕 | 引入的文字仍是用户任务数据 |
| X16-6.4-013 | §6.4 展开限额 | 多占位×大Unicode参数使展开超过1MiB | replace分配前计算UTF-8乘积并拒绝，不截断 | S/A：COMMAND_EXPANSION_TOO_LARGE精确边界〔E15，test_custom_commands.py:233〕 | 定义64KiB不代表展开可无限大 |
| X16-6.4-014 | §6.4 冻结 | 接受后改定义，再以相同input ID/fingerprint重放 | 原身份不变；沿冻结CommandInvocation，先幂等后重读 | S/A/R：snapshot/from_snapshot验证、CLI不重解析，service重放不读已变文件〔E15，R3c-C〕 | 相同ID不同指纹仍冲突 |
| X16-6.4-015 | §6.4 执行上限 | Read(src/**)等规则配缓存schema、hook改参数、动态call_tool/Skill/child | 父能力交集及最终参数specifier真正执行，不只隐藏名字 | S/A：schema缓存、invoke_tool_once、动态真实目标和嵌套调用共门〔E15、E17〕 | deny/ask/目录/plan更窄限制不豁免 |
| X16-6.4-016 | §6.4 V2访问入口 | 仅允许一个MCP目标；显式空上限；同名插件工具 | 只有原V2 tool_search/call_tool在仍有合法目标时保留 | S/A：原生transport身份判定、搜索过滤、最终目标/参数拒绝〔E09、E15〕 | 不泛化成任意同名工具豁免 |
| X16-6.4-017 | §6.4 局部状态 | 带model/allowed-tools运行后普通回合；取消/并行兄弟 | 本次client/options与ceiling局部，后续父默认恢复 | S/A/R：真实无工具回合后普通tools恢复、并行/取消ContextVar释放〔E15、E17，R3c-C〕 | 不改会话或配置文件默认 |
| X16-6.4-018 | §6.4 活动注入 | steer含显式model/allowed-tools，再注入纯正文命令 | 前者COMMAND_REQUIRES_NEW_TURN；纯展开可继续原Run | S/A：接受前拒绝；纯正文冻结/取消回执用例〔E15，test_command_entrypoints.py:198/211〕 | 不把字段忽略后冒充成功注入 |
| X16-6.4-019 | §6.4 ACP目录 | initialize/session-new及prompt前消费available_commands_update | 仅可实际调用custom；name/description/hint/source/revision/diagnostics | S/A/R：生产ACP stdio过滤内置、Skill冲突、未授权模型；目录未变不重复通知〔E15，R3c-C〕 | 本地管理命令不冒充ACP能力 |
| X16-6.4-020 | §6.4 资源语法 | `@server:URI`、`@"server:URI space"`，邮箱与Windows路径 | 仅边界资源引用；Windows文件/词中间@不误识别 | S/A：共享异步准备，多text block按原位置投影〔E16〕 | 同步低层需明确改用异步，不暗跳过 |
| X16-6.4-021 | §6.4 资源来源 | 未批准/未知/无resources capability、ui://或App-only | 只用已授权普通resources API，明确拒绝非法来源 | S/A/R：resource-only真实stdio；Apps/当前connector选择继续生效〔E09、E16，R3c-M〕 | 不替代网络读取，不绕Apps绑定 |
| X16-6.4-022 | §6.4 文本资源 | 同URI重复、一个URI多条contents、16引用/文本限额 | 去重读取；每text≤1MiB，按投影次数总≤4MiB，引用按次数≤16 | S/A：occurrences与网络读取去重分别验证，不悄悄截断〔E16〕 | 文本作为外部数据，不当system指令 |
| X16-6.4-023 | §6.4 图像资源 | 合法PNG/JPEG、损坏图像、重复图像与普通附件混合 | 复用既有格式/尺寸/总数量预算，每次投影计数 | S/A：真实图像字节与全输入图片计数，失败不留下部分images〔E16〕 | 图像预览UI未新增 |
| X16-6.4-024 | §6.4 普通blob | 非图像blob、非法base64、超编码/解码限额 | 先查编码长度；单blob≤8MiB、去重读取内容总≤16MiB | S/A：不同URI同hash仍算载荷；同URI重复不重读/重算网络字节〔E16〕 | 磁盘去重不抵扣读取预算 |
| X16-6.4-025 | §6.4 owned附件 | 保存blob后读精确文件；伪造context路径或返回文件名 | 哈希不可变引用、MIME/大小/摘要；只新增精确文件只读grant | S/A：SessionResourceStore与输入事实、拒绝自报授权〔E16〕 | 不开放整个session目录；不撤销原本合法路径权限 |
| X16-6.4-026 | §6.4 原子接纳 | 一个资源失败/超时、准备中取消或owner关闭 | 30秒单读/60秒整输入；全部成功才accept，清未接纳文件 | S/A：publish/accept/discard、取消与多内容失败测试〔E16〕 | 不发半条任务，不关闭另一会话连接 |
| X16-6.4-027 | §6.4 资源重放/恢复 | 相同已接受输入重放；持久恢复改hash；fork后删原session | 重放不再访问网络；持久恢复核hash；fork复制实际owned字节 | S/A/R：真实ACP冻结远端变化；资源重绑/复制与owner测试〔E07、E16，R3c-M〕 | 通用SessionStorePort不要求path；无原生日志SDK临时store随Agent关闭释放 |
| X16-6.4-028 | §6.4 准备顺序 | custom展开后含资源，再触发UserPromptSubmit | 原身份去重→command→MCP→Hook→accept；Hook看有效文本与命令name/revision | S/A/R：共享Agent/CLI/ACP入口与阻断/重放进程证据〔E11、E15、E16〕 | 不把resource/context当宿主批准 |
| X16-6.4-029 | §6.4 类型发现 | sub_agent传agent_type，用户/项目定义同名及extends | 复用AgentRegistry，不切主Agent/父Session，不新建循环 | S/A：类型revision/解析快照与两原策略，指令进入委派上下文〔E17〕 | 原生子代理类型，不更换固定模板 |
| X16-6.4-030 | §6.4 类型字段 | 字段省略、null、显式空tools/skills及未知类型 | declared_fields区分真实声明；省略/null按原契约继承，空集合保持空 | S/A：类型集合/nullable/错误路径用例〔E17〕 | 不把Profile默认值误当用户要求 |
| X16-6.4-031 | §6.4 子能力 | 请求tools/skills/MCP超父、required_skills依赖或路径specifier | 请求∩类型∩父实际能力∩Resolver；依赖仍在父范围/ceiling内 | S/A：general与batch真实调用门、根Skill及依赖快照〔E15、E17〕 | 不触发未授权MCP加载，不扩大write_scope |
| X16-6.4-032 | §6.4 子模型/effort | 两child不同授权模型/effort/default，父手动锁 | 局部client保留session/turn/client-info；锁与候选池不越权 | S/A：两策略真实离线HTTP请求、父与兄弟独立、default清互斥偏好〔E17〕 | 无真实provider费用/凭据使用 |
| X16-6.4-033 | §6.4 子策略/压缩 | fast/standard/deep；general自动压缩；batch显式压缩/独立permission_mode | 原策略与独立child压缩；batch非null压缩及非null独立权限明确不支持 | S/A：fast无reader仍保留选定Skill全文并预算检查；无暗中截断/切循环〔E17〕 | standard/deep不能解除父限制 |
| X16-6.4-034 | §6.4 handoff | resume_from一次，再改定义/撤销父能力/重启进程 | 同实例最多32项一次性；冻结类型/规则/model，恢复重核父授权 | S/A：specifier与根选择保留、已撤销工具/模型拒绝〔E17〕 | 跨进程不可用；descriptor不是持久续跑承诺 |
| X16-6.4-035 | §6.4 child预算 | work_items缺checkpoint上限；取消或预算耗尽 | 子模型前能力不兼容；原预算/禁止递归/取消所有权保持 | S/A：CAPABILITY_CONSTRAINT_CONFLICT先于模型；真实batch读仍走门〔E17，test_sub_agent_types.py:75〕 | sub_agent_checkpoint无隐式豁免 |

### §7 无头模式与机器协议

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-7-001 | §7、interfaces§3 | `-p TEXT`、裸`-p`、`--task TEXT` | 经共享运行服务进入无头，不要求交互终端 | S/A/R：真实CLI进程与原生run结果消费〔E18、test_cli_experience_process.py:187/206〕 | 使用回环假模型，不代表真实Office |
| X16-7-002 | §7 stdin | 管道+TEXT、空管道、先有块再延后EOF | 管道在前/TEXT在后空行连接；有TEXT且3秒无数据则继续，收到数据后读EOF | S/A：真实进程stdin多种时序用例〔E18，test_cli_headless_stdin.py:85/107/113/131〕 | 不套用3秒超时截断已开始输入 |
| X16-7-003 | §7 stdin | 无TEXT读到EOF；非法UTF-8/累计超过16MiB | 严格解码和限额，明确错误/exit1 | S/A：原_read_print_stdin与超限进程，不截断后继续〔E18〕 | 不把空/损坏数据拼成任务 |
| X16-7-004 | §7 公共参数 | 使用agent/model/profile/effort/permission/execution/context/attach/resume/continue/approve-plan | 与交互同一生效路径；非法选择在运行前校验 | S/A：共用Settings/AgentSession/输入准备，实际profile/plan/directory进程〔E02～E07、E14、E18〕 | 非独立简化执行器 |
| X16-7-005 | §7 max-turns | 设置正整数上限；传0/负数/非数 | 达助理轮次上限按预算结束exit1，非法参数提前拒绝 | S/A：真实循环与参数进程用例〔E18，test_cli_headless_session_args.py:88/98〕 | 不是假报任务已完成 |
| X16-7-006 | §7 工具规则 | 重复allowedTools/disallowedTools，含括号specifier/MCP名 | 规则按共享解析，括号外逗号/空格分隔 | S/A：ToolRule解析及headless请求/执行断言〔E05、test_tool_rules.py〕 | CLI allow不是文件系统grant |
| X16-7-007 | §7 Bash规则 | 串联/管道/换行/命令替换；同时allow/deny/ask | allow须全部子命令匹配；deny任一命中拒绝且优先；不绕ask/plan/沙箱 | S/A：真实headless无副作用/链式命令/整工具deny schema测试〔E05，test_cli_headless_tool_rules.py:13/44/56/65/78/94〕 | 无法可靠切分不扩大allow |
| X16-7-008 | §7 追加指令 | `--append-system-prompt TEXT`并切Agent/恢复 | 加到工作指令末尾，三模板/固定能力提示不改 | S/A：真实CLI与恢复用例〔E18，test_cli_headless_session_args.py:106/121〕 | 不改变provider身份 |
| X16-7-009 | §7 MCP配置 | 重复`--mcp-config PATH_OR_JSON`，同名覆盖 | 使用mcpServers结构，与原配置合并，参数同名优先 | S/A：启动解析与shared source owner；非法JSON提前拒绝〔E09、test_cli_headless_dirs_mcp.py〕 | 项目来源批准规则继续有效 |
| X16-7-010 | §7 目录 | 重复`--add-dir PATH`，非法目录再启动 | 文件工具/命令沙箱/输入共同可见；不存在exit1 | S/A/R：共享normalize与真实headless恢复/权限〔E14，R2e〕 | 不增加项目默认授权 |
| X16-7-011 | §7 fork | `--resume/--continue --fork-session`，以及单独fork参数 | 新ID复制有效历史，原会话不变；单独使用报错 | S/A：真实CLI分叉及原历史保持〔E18，test_cli_headless_session_args.py:134/151〕 | owned资源复制，目录/代码checkpoint不继承 |
| X16-7-012 | §7 text | `--output-format text`读取stdout，切verbose比较stderr | stdout仅最终回答；默认stderr只错误/警告，verbose才附运行提示 | S/A/R：TextOutput与真实headless quiet/verbose参数化进程〔E18〕 | stdout无终端装饰，非物理UI验收 |
| X16-7-013 | §7 JSON | `--output-format json`或任务`--json` | stdout一个result，保留原RunResult与session/task/exit字段 | S/A/R：单对象解析、原生字段与真实任务进程〔E18〕 | 未创建Run时不伪造run_id/usage |
| X16-7-014 | §7 NDJSON | `--output-format stream-json`逐行解析 | init→原EventEnvelope展开event→result；错误有error | S/A/R：MachineOutput与真实CLI逐行JSON，Hook噪音不混协议〔E18、E11〕 | 不把pretty终端输出塞入stdout |
| X16-7-015 | §7 初始化失败 | 已进入机器输出路径的初始化/模型错误 | 仍可解析init/error/result及可确定session信息 | S/A：startup error格式用例与真实provider错误进程〔E18，test_cli_output.py:42；进程:387〕 | 未创建Run只有真实可确定字段 |
| X16-7-016 | §7 输入NDJSON | `-p --input-format stream-json --output-format stream-json`写两条user行 | 同会话逐行一轮，字符串/仅text blocks合法，各轮一个result | S/A/R：两回合真实CLI；custom第一轮无工具后普通回合恢复〔E18、E15，R3c-C〕 | 不支持未声明输入block类型 |
| X16-7-017 | §7 输入错误 | 非法行、空/仅空白stdin、错误参数组合 | 非法行error/exit1；空输入init/error/result；不启动错误组合 | S/A：stream-input精确进程断言〔E18，test_cli_headless_stream_input.py:108/119/134〕 | 已完成的前一轮结果不被重写 |
| X16-7-018 | §7 完成判定 | 对比Run status与task_status/completed/exit_code | status:completed不自动等于任务完成；完成0，错误/partial/blocked/预算1 | S/A：原生结果映射与CLI_task_exit_code〔E18〕 | 自动化必须同时读任务字段 |
| X16-7-019 | §7 等待输入 | 返回请求用户输入或pending plan，再恢复批准 | exit2，真实pending字段保留 | S/A/R：真实plan两调用与原ID批准〔E05、E18，进程:628〕 | 无头不能自动替用户批准 |
| X16-7-020 | §7 取消 | 运行中取消或中断，读取最后结果/进程退出 | exit130，不能显示完成；子进程/工具按所有权收束 | S/A：公共RunHandle与退出码、Hook/资源取消边界〔E11、E16、E18〕 | 无物理Ctrl+C新实测；现有自动用例另计 |
| X16-7-021 | §7 确认 | 在无头执行需要交互确认的危险操作 | 不弹终端确认，直接拒绝，已有授权规则按原门处理 | S/A：deny/ask、危险命令与原权限negotiator〔E05、E18〕 | 不把无头等同full |

### §8 输出文字规则

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-8-001 | §8 | 查看状态、任务结束、清理、Goal及失败提示 | 仅状态/结果/错误/必要选择，无教程/开发/营销文字 | S：新服务返回实际结果；legacy/Goal仍存在Use…与Future turns…等说明及emoji（cli.py:765/947/953/3182），不能判全文一致〔E19、E13〕 | 文案/符号为UI差异，M；不改规范迎合现状 |
| X16-8-002 | §8 | 错误参数、缺工具、无权限、配置失败与认证失败 | 给原因及可执行下一步，不堆栈、不默认展示凭据 | S/A：typed服务错误、headless机器错误、MCP脱敏及登录测试；不能据局部用例声称全部文字审完〔E05、E09、E14、E18、E19〕 | 全量文案对齐M；显式config --show-secrets另属原生主动查询 |
| X16-8-003 | §8 | Unicode、多行、Markdown、字面自定义参数进入输入/输出 | 用户内容原样，既有符号/文案不自行装饰 | S/A/R：输入block/span与真实CLI参数保存；renderer已有正文测试〔E15、E18、E19，R3c-C〕 | 不把程序剥控制序列的/copy规范误称正文改写；视觉M |
| X16-8-004 | §8 | 对比不同主题、终端宽度、动效和提示 | 颜色只用dev-ui§1.2样式，整体与规范一致 | S/A：theme/style与renderer字符串用例可定位〔E03、E19〕 | RGB观感、字体/动画/光标物理M/H05；不能由后台测试判通过 |
| X16-8-005 | §8及§1 | 查看无数据的价格、模型目录、未执行诊断/恢复结果 | 无数据为null/缺失；未执行操作不能称成功 | S/A：cost:null、真实目录、changed:false、checkpoint实因和机器结果〔E04、E06、E08、E14、E18〕 | 各源事实已覆盖，不保证所有未来前端文案 |

### §9 验收方式与证据边界

| ID | ui条款 | 操作步骤 | Claude Code期望（现有ui规范） | Box实际结果和源码测试证据 | 界面或环境缺口 |
| --- | --- | --- | --- | --- | --- |
| X16-9-001 | §9 | 使用现有POSIX PTY真实CLI驱动菜单、queue、目录、恢复 | 行为通过实际进程/终端输入验证 | A/R：cli_experience_process、checkpoint_process、自定义命令进程记录〔E07、E08、E14、E15；R2e/R3a/R3c-C/R4a-K〕 | 未在X16重跑；PTY不等于物理Claude并排对照 |
| X16-9-002 | §9 | Windows走相同输入逻辑的pipe-input，再执行三平台terminal收集 | 输入契约一致，不能无理由skip代替验证 | A/R：历史3a/3b三平台CI有真实结果；当前即时CI仅见dev-plan1 | Windows全量和terminal为独立证据；不把取消/内部错误当通过 |
| X16-9-003 | §9 | 回环模拟SSE启动实际headless/stream-json CLI | 验证生产入口、请求/输出/退出码，避免单纯mock分派 | A/R：已有真实CLI、P01三项与K02进程证据〔E18、R3c-C、R4a-K〕 | 不代表真实provider质量、费用或Office可用 |
| X16-9-004 | §9 | 本地HTTP及真实resource-only stdio MCP，真实ACP宿主调用 | 验证握手、owner、批准、admission、资源冻结/重放与stdout隔离 | A/R：MCP两进程与project services五RPC进程〔E09、E11、E16；R3b/R3c-M〕 | 外部网络/真实凭据未联调 |
| X16-9-005 | §9 | 按条目引用运行相关cli/terminal及共享服务用例 | 局部断言、已有执行、当前CI分别记录 | A/R：索引给源码/测试与实际组；4a快照19份hash不变，372项有独立记录 | 本轮文档静态覆盖不等于新增测试通过 |
| X16-9-006 | §9 | 真实Office刷新→对话→工具，及物理Computer Use | 必须对应真实账户与桌面环境 | S/A仅有原服务/替身；没有本轮真实外部冒烟证据 | D08/H04和H05独立遗留；不启动Claude Code |

### 差异、待验与修复记录

| 关联ID | 精确事实/触发类别 | 处理位置与界限 |
| --- | --- | --- |
| `X16-6-002` | 原41bf5f8的/status缺version；714f972在`cli_commands.py:628/632`使用包版本补齐。 | 已由真实modern/legacy两消费者验证2项/5.77秒，见R5a-fix；未改版本号或其他输出。U13界面风格仍独立未测。 |
| `X16-6.1-059` | 实际模型请求的热更新指令与request/header须同源，canonical history不应被改写。 | 714f972由`provider_request_messages`记录system；父/child/持久请求27项/4.65秒，旧字节前缀、关闭重开、flush失败门保留，见E21/R5a-fix。 |
| `X16-6-053` | `cli.py:3806`现代/history打印非system正文；`:3196`legacy仅报告消息数量。 | 已明确为两适配器UI呈现差异，本轮不实施UI。 |
| `X16-6-041、042；X16-6.2-006` | `cli_commands.py:895/897/899`的git_args首动词白名单及branch查询参数守卫之后，其他参数原样进入`subprocess.run([git,--no-pager,…])`。需在临时仓库核对diff/log/show的`--output`、ext-diff等具有写入/执行可能的参数类别。 | **待验证，未定级，未执行这些命令，也未把所有参数组合标只读通过。**按本轮阶段安排，进入阶段二2e完整只读审查，整批审查结束后再统一决定修复；本阶段不扩成提前审查。 |
| `X16-8-001～004` | 旧Goal/legacy提示、整体颜色/符号/布局和动画尚无本机Claude并排证据。 | 交U/W任务及H05；D10本轮不启动Claude Code。 |
| `X16-5.4-019～026` | 文件checkpoint后台与文字操作已提供；选择器、冲突/coverage的完整界面仍未实施。 | U20；不得以K02自动测试通过关闭UI任务。 |
| `X16-6.1、6.3、6.4相关行` | 管理面板、任务面板、新命令选择器、宿主键绑定、通知等未新增。 | U17～U23及相应U10～U16；保留后端返回值供后续界面消费。 |
| `X16-9-002、006` | CI即时结果、真实Office、物理桌面与参考输入环境是不同证据。 | 即时结果只看dev-plan1；H04/H05不可互相替代，5b用户通过不清除这些条目。 |

### 关键真实消费者与请求持久化节点

以下为可直接定位的节点名称；对应结果使用上方执行记录，X16没有重新执行。

| 证据范围 | 精确测试节点 |
| --- | --- |
| 状态字段，现代 | `tests/test_cli_experience_process.py::test_real_status_reports_package_version_and_preserves_context[modern]` |
| 状态字段，legacy | `tests/test_cli_experience_process.py::test_real_status_reports_package_version_and_preserves_context[legacy]` |
| 父两轮指令与旧日志保持 | `tests/test_project_services.py::test_instruction_refresh_projects_current_text_without_rewriting_history` |
| child两请求之间热更新 | `tests/test_project_services.py::test_child_request_headers_follow_instruction_refresh_between_steps` |
| provider之前持久请求 | `tests/test_agent_session_persistence.py::test_agent_persists_request_before_provider_and_restores_messages` |
| flush失败不调用provider | `tests/test_agent_session_persistence.py::test_flush_failure_prevents_provider_call` |
| 生产ACP项目管理与Hook | `tests/test_project_services_process.py::test_project_controls_and_hooks_use_real_acp_stdio_and_session_scope` |
| 离线MCP配置不启动进程 | `tests/test_project_mcp_process.py::test_offline_mcp_cli_preserves_scopes_and_never_starts_server_or_model` |
| 生产ACP owner/资源冻结重放 | `tests/test_project_mcp_process.py::test_acp_project_mcp_owns_resource_connections_and_replays_frozen_input` |
| 生产ACP仅发布可调用命令 | `tests/test_custom_command_process.py::test_acp_advertises_only_invocable_custom_commands` |
| 真headless字面参数/下一轮恢复 | `tests/test_custom_command_process.py::test_cli_command_keeps_literal_arguments_and_restores_next_turn[headless]` |
| 真stream-json字面参数/下一轮恢复 | `tests/test_custom_command_process.py::test_cli_command_keeps_literal_arguments_and_restores_next_turn[stream-json]` |
| 现代both文件与历史恢复 | `tests/test_checkpoint_process.py::test_real_interactive_cli_captures_and_rewinds_files[modern-both]` |
| legacy code恢复 | `tests/test_checkpoint_process.py::test_real_interactive_cli_captures_and_rewinds_files[legacy-code]` |
| 现代裸rewind保留文件 | `tests/test_checkpoint_process.py::test_real_interactive_cli_captures_and_rewinds_files[modern-default]` |
| 真headless默认不捕获代码 | `tests/test_checkpoint_process.py::test_real_headless_cli_keeps_code_capture_disabled` |
| 卸载仍取旧完整正文 | `tests/test_resource_shedding.py::test_agent_sheds_read_body_without_summary_and_old_version_remains_recoverable` |
| 真实后台20次空轮询后输出 | `tests/test_bash_output_polling.py::test_real_background_process_recovers_after_twenty_empty_polls` |

## 后续后端变更记录

本清单原有行号和结果保留各自声明的固定源码基线含义。后续2e的一轮完整审查已实证确认这里登记的Git只读参数缺口，并与legacy状态/待发交接、目录提交一致性、剪贴板清理及PowerShell解析问题一起完成源码修复与定向验证；原生Windows结果单独记录。八项编号、场景及修复证据见[2e审查报告](review/dev-plan1-2e-review.md)，当前提交与实际CI状态见[开发进度](dev-plan1.md)。
