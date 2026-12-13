# dev-plan1 阶段二：3b 完整只读审查报告

**结论：要求修改。** 三个分组均完成同一轮完整只读审查；去重后有21项必须修复（P0 3、P1 10、P2 8）和1项P3建议。必须修复中17项为本批新增、暴露或整合遗漏，4项独立既有；普通 approve 的既有范围问题与本批精确规则分支合并在3B-R04，未另算一条。

## 审查对象与原始材料

固定源码：[05864da00d69a5a8dd30e0908d099ac55aeb4efe](https://github.com/CareyChi/Box-Agent/tree/05864da00d69a5a8dd30e0908d099ac55aeb4efe)，执行树 a91698480b47629e60398e3dbafdde21ccb1fd39。以下 H 及无额外说明的源码行号均指这一提交。后续 d0e5373555da3c49d7ec68650fdcefa916795dee 只含进度、历史索引和3a报告，源码及公开契约不变；本次没有因进度文字更新另开一轮审查。

历史范围：3b726f5852b9a90d79927031044d4472cc1b4dbb 的77路径、f04bbe410927e6150163dda711d1559495032673 的13路径，以及714f97271f67b2dbb6e3cdac586a2b5091d3ea3b 中仅 kernel/loop.py 与 tests/test_project_services.py 两路径；共92个 commit/path、85唯一路径、+5388/−259。历史父基线为5bc130b5b0a956701c2a4fe36b1f1383e8c725af。当前后续跨批修复按实际调用单独辨认，没有把旧补丁冒充当前代码。

三位审查者均未参与3b实现。primary 是覆盖责任，不限制交叉读取。全部报告完成后才汇总；审查期间没有源码/测试修复、没有执行测试或CI操作、没有创建tree/commit/ref。仅保存不可变报告blob。后续修复与测试由主会话另行分派；按用户要求修复后不复审。

| 分组 | 原始完整报告 | 不可变 blob | primary / 历史对 |
| --- | --- | --- | --- |
| T02/shared | [dev-plan1-3b-permissions-review.md](dev-plan1-3b-permissions-review.md) | 66314f37f6162a46d0b0328ccd5c237a6f93ad2e | 40 / 43 |
| K01 | [dev-plan1-3b-hooks-review.md](dev-plan1-3b-hooks-review.md) | aacc673eb43b6e1e52c089d007bd74f848c213fb | 24 / 25 |
| E01 | [dev-plan1-3b-instructions-review.md](dev-plan1-3b-instructions-review.md) | 7f54ea3e3b48e6a5af9f1f520fb89d56a1e8caa0 | 21 / 24 |

三份原文均保留完整内容，报告创建者均已创建前保存候选、创建后 fetch_blob 全文逐字符核对；主审已读取两份 helper 原文并核对覆盖。正式合并报告没有把任何未完成审查者、遗漏文件或执行失败改成通过。

准备依据：索引61aff3e19d4bfc27f53a1ad39a0e0ba1654d23b7；scope979128654010ac7de56183582af94873a5e0eb87；历史diff ledger c1e9ce5719076d1fe63bacb3e6c81c71183af364。历史patch归档为fb9d564df14d1034ed58fd9df89775ea8719cb83、b0add6e28acce23b094bfa5387421a4583e18df1、a7b7a72ef0ef9e8d07027f58fcfe43751e524700、226d8364fc1aa52fdf62aa8dc582a2f1e441be5e；hunk完整计数为准备阶段机械证据，语义审查另由三份原文与下文记录。

## 问题索引与去重

| 编号 | 级别 | 问题 | 原始编号 | 归属 |
| --- | --- | --- | --- | --- |
| 3B-R01 | P0 | Jupyter 对尚不存在的控制文件可用大小写别名绕过保护 | T02-R01 | 新增/暴露/整合 |
| 3B-R02 | P0 | 无 PermissionEngine 的附件提取可创建宿主控制文件 | E01-R07 | 新增/暴露/整合 |
| 3B-R03 | P1 | 权限、Hook、指令管理在取消后遇到回滚冲突时覆盖原取消 | T02-R02、K01-R01、E01-R01 | 新增/暴露/整合 |
| 3B-R04 | P1 | 标为单次或精确规则的批准仍写入更宽的 prompt 授权 | T02-R03 | 新增/暴露/整合 |
| 3B-R05 | P1 | ACP 同 ID 重开失败或取消后丢失内存快照，下一次重试隐式读取磁盘 | T02-R04 | 新增/暴露/整合 |
| 3B-R06 | P1 | Stop 等待期间已接受的补充输入被正常收尾丢弃 | K01-R02 | 新增/暴露/整合 |
| 3B-R07 | P1 | 过早的 on_invoke 回执让 batch_files 为原生拒绝派发 PostToolUse | K01-R03 | 新增/暴露/整合 |
| 3B-R08 | P1 | Notification 缺真实 run/child 身份，空 Run 的直接事件契约不一致 | K01-R04 | 新增/暴露/整合 |
| 3B-R09 | P2 | fresh 同步 SDK 的 Hook 探测仍解析已被新用户层遮蔽的 legacy 配置 | K01-R05 | 新增/暴露/整合 |
| 3B-R10 | P2 | ACP 磁盘恢复的 SessionStart 错发 startup | K01-R06 | 新增/暴露/整合 |
| 3B-R11 | P2 | PreCompact 通用异常转换吞掉 SessionLogDurabilityError | K01-R07 | 新增/暴露/整合 |
| 3B-R12 | P1 | 有效旧 Hook 指纹冲突丢失 ACP CONFIGURATION_CONFLICT 机器码 | K01-R08 | 新增/暴露/整合 |
| 3B-R13 | P2 | 真实 ContextEngine 二次投影重复项目指令块 | E01-R02 | 新增/暴露/整合 |
| 3B-R14 | P1 | 同步 SDK 接受文件输入却跳过异步局部指令准备 | E01-R03 | 新增/暴露/整合 |
| 3B-R15 | P1 | JSONL/邮件/表格/搜索/附件写消费者漏接按访问指令激活 | E01-R04 | 新增/暴露/整合 |
| 3B-R16 | P2 | 重叠附加根使合法中间目录指令被漏掉 | E01-R05 | 新增/暴露/整合 |
| 3B-R17 | P2 | 无法 expanduser 的导入路径破坏初始宿主修复入口 | E01-R06 | 新增/暴露/整合 |
| 3B-E01 | P0 | 完整 shell 词被绝对路径旧扫描白名单过滤，混合引号读取可越过目录检查 | T02-E01 | 既有 |
| 3B-E02 | P2 | 设置和 CAS 快照直接读取 FIFO/设备，无法结束启动、管理或取消清理 | T02-E02 | 既有 |
| 3B-E03 | P1 | 会话关闭未拥有输入准备，关闭后仍可接纳输入并发布 handle | K01-E01 | 既有 |
| 3B-E04 | P2 | B30：特殊目标误报创建/被替换，以及文件工具与 CLI 输入 FIFO 阻塞 | E01-R08 | 既有 |
| 3B-S01 | P3 | 长期会话已访问目录与缺失来源目录表无规模策略 | E01-R09 | 建议 |

3B-R03 合并权限manage、Hook manage和指令write三条取消回滚路径，保留各自时序与后写保护验收。3B-R04 合并一次授权与精确保存误落到prompt范围的共同根因，明确普通ACP内置文件写默认不触发 workspace_edit。3B-E02统一记录 SettingsWrite._snapshot 特殊源叶；3B-E04保留文件工具/CLI输入实际入口，未把共享叶重复计数。Jupyter别名与附件提取的控制文件漏洞根因不同，分别保留。3B-R05的失败重开快照与3B-R10的恢复reason错误也不同。

## 1. 必须修复：本批新增、暴露及整合遗漏

### 3B-R01 · P0 · Jupyter 对尚不存在的控制文件可用大小写别名绕过保护

原始编号：T02-R01。处理状态：待整批集中修复。

归因：本批新增控制路径检查的 Windows 边界缺口。

**定位。** [box_agent/tools/jupyter_tool.py:259](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/jupyter_tool.py#L259)–270；进入实际执行的 [box_agent/tools/jupyter_tool.py:2013](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/jupyter_tool.py#L2013)–2024、2266–2277；保护目标定义 [box_agent/tools/control_paths.py:11](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/control_paths.py#L11)–24。契约是 interfaces.md §12:580 的直接 Jupyter 文件操作保护。

**触发与调用链。** 在 Windows 大小写不敏感的卷上，BOX_AGENT_HOME 是已存在且允许 Jupyter 写入的目录（例如工作区内的 profile，或现有临时根内的专用用户目录），其 settings.json 初始不存在。默认/acceptEdits 会话调用 execute_code，执行普通 open 到同一目录下 SETTINGS.JSON，模式 w。JupyterSandboxTool.execute → _execute_owned_code → _execute_session_code → _execute_with_kernel_write_guard 安装审计，open 的写事件确实进入 _box_agent_require_writable。此场景不修改审计变量、不调用任意本地程序、不依赖 full。

**实际与期望。** 检查用 commonpath((target, root)) == root 作字符串比较。Windows ntpath.commonpath 用小写比较组件，却返回第一个参数的原拼写；目标不存在时 realpath 只规范已存在祖先，仍保留缺失尾段的 SETTINGS.JSON。因此 raw/realpath 两种 target 与 protected/realpath 两种 root 均可产生不同大小写的比较结果而漏过；随后普通工作区写根检查通过，创建了 Windows 上同一个受保护 settings.json。期望在创建之前返回 HOST_CONTROL_PROTECTED，不能因目标尚不存在而遗漏别名。

**平台证据与限制。** 已阅读 CPython 3.10.22 的 [ntpath.commonpath:745–791](https://github.com/python/cpython/blob/v3.10.22/Lib/ntpath.py#L745) 和 [非严格 realpath:576–624](https://github.com/python/cpython/blob/v3.10.22/Lib/ntpath.py#L576)。这是按实际代码和 Windows 路径语义构造的触发链，未运行 Windows 复现；不把 POSIX 区分大小写卷、已存在目标常被 realpath 规范的情形混作相同证明。

**最小修复及验证位置。** 在生成的 guard 中采用匹配宿主路径语义的规范化比较，同时保留原路径/真实路径和祖先检查，以及 protect_controls=False 的显式 full 行为。主要文件 jupyter_tool.py；已有 tests/test_control_paths.py:94–106 只测同拼写已存在文件，应增加真实 Windows 子进程审计下的缺失文件大小写别名与普通文件不误拦对照。不能仅断言生成字符串或模拟 POSIX Path.resolve。

**最小实现范围：** box_agent/tools/jupyter_tool.py。

**回归落点：** tests/test_control_paths.py:94–106；真实 Windows 缺失目标别名。上述验证尚未执行。

### 3B-R02 · P0 · 无 PermissionEngine 的附件提取可创建宿主控制文件

原始编号：E01-R07。处理状态：待整批集中修复。


- **位置**：`box_agent/tools/file/email_tool.py:171–194`；构造与注册 `box_agent/tools/file/read_tool.py:171–193`、`box_agent/tools/setup.py:741–767,850–856`；应复用的检查 `box_agent/tools/control_paths.py:11–38`。
- **归因**：T02 新增宿主控制文件保护对现有真实文件写消费者的集成遗漏；本分组主报并已向 T02 主审移交去重信息。与 Jupyter 路径别名问题为不同根因。
- **触发场景**：SDK 使用支持的 `ExtractEmailAttachmentTool(workspace_dir=str(home), allow_full_access=False, permission_engine=None)`，其中隔离的用户数据根同时是 workspace，`settings.json` 尚不存在。workspace 内合法 EML 含一个 JSON 附件，模型调用提取工具把该附件写到 `settings.json`。也可以通过 `add_workspace_tools(..., allow_full_access=False, permission_engine=None)` 的标准注册获得同样实例；这里没有设置 full。
- **调用链证据**：
  1. ReadTool 构造函数默认允许 `permission_engine=None`，且只是把 workspace 规范为路径，不禁止它指向用户根。工具注册函数的同名参数也明确可省略，并原样传给附件提取工具。
  2. 输出路径在第 171–179 行仅校验 workspace、设备名和内置 Skill；第 180–182 行只在特定 `FileWriteInvocationContext` 存在时校验委派范围。普通 invoke 的 context 可以为 None。
  3. 第 183–189 行权限检查受 `if self._perm` 条件控制；没有引擎时直接跳过。第 192–194 行 mkdir 后以独占新建模式写入，不会覆盖已有文件，但会创建缺失的受保护配置。
  4. `Tool.invoke`（`box_agent/tools/base.py:247–265`）只有参数校验与分派；附件 override 在第 147–150 行直接调用 `_execute`。共享 `invoke_tool_once` 的规则、能力和引用检查（`box_agent/tools/engine/execution.py:131–240`）没有替这些工具执行 `control_write_error`。在未设置额外拒绝规则与能力门的合法 SDK 实例中，该写入链完整可达。
  5. `control_paths.host_control_paths` 明确包含用户新 settings、legacy settings、host-control 与 MCP 配置；其他原生 Write/Append/Edit 在无 PermissionEngine 时仍会按非 full 状态调用该 guard。用户层 permissions 在 `box_agent/permission_rules.py:82–97` 加载时不需要项目指纹批准，因此下次新会话会把新创建的用户配置作为宿主授权来源。
- **影响**：受限模型文件工具可以创建影响后续授权的宿主控制文件，跨过 D33 的控制文件写边界。这里只需“尚不存在”的首次配置状态，不依赖覆盖已有文件、符号链接、大小写别名或任意原生代码执行。
- **修复建议**：在所有受限原生附件输出路径上使用共享 host-control 检查，并遵循既有 full 例外语义；保护不能依赖可选 PermissionEngine，也不能仅依赖委派上下文。与 3B-R15 的规则激活分别保证，两者的目的与触发条件不同。
- **建议验证（未执行）**：临时用户根等于 workspace、非 full、无 PermissionEngine、目标不存在；通过 `invoke` 和标准工具注册链断言 settings/legacy/host-control/MCP 目标均拒绝且无目录/文件副作用，普通附件输出仍可写。增加有 PermissionEngine 与既有 full 行为的回归，避免改变授权产品语义。

**最小实现范围：** box_agent/tools/file/email_tool.py；共享 control_paths 仅按需。

**回归落点：** tests/test_control_paths.py；tests/test_email_tool.py。上述验证尚未执行。

### 3B-R03 · P1 · 权限、Hook、指令管理在取消后遇到回滚冲突时覆盖原取消

原始编号：T02-R02、K01-R01、E01-R01。处理状态：待整批集中修复。


**归因。** 三个本批管理事务的同根因；D54 已修 ProjectApprovalStore.set_approved 和 PermissionRulesRuntime.save_rule 的叶路径，不覆盖下表的外层取消窗口。三位审查者的独立原始证据均保留，汇总只计一项。

| 入口 | 固定 H 定位与可构造窗口 | 当前结果 |
| --- | --- | --- |
| CLI /permissions rules approve/revoke、ACP _permissions/rules | permission_rules.py:148 审批回执已成功返回，149 的第二次候选读取等待期间取消；154–157直接 await change.rollback | project_approvals.py:42–46→settings_store.py:124–132 的 CAS 冲突替换原取消 |
| CLI /hooks commands approve/revoke、ACP _hooks/commands | command_hooks.py:179 审批回执已返回，180 的二次 _entries/run_session_io 期间取消；188–191直接回滚 | 同一 SettingsConflictError 替换原取消；未发布快照本应仍是旧代 |
| CLI /memory instructions set、ACP _project/instructions/write | project_instructions.py:525–530 原子写完成但 worker 尚未交付，此时取消；531–536 对回滚冲突另抛 ProjectInstructionConflict | 任务以普通指令冲突结束；tests/test_project_instruction_edits.py:273甚至明确期待此错误，未验证取消状态 |

**共同前提和调用链。** 第三方合法写者在回滚前接管同一路径，包括相同字节但新文件身份。host 入口均经 session_control.py:39–87 的空闲配置事务；run_session_io（session_log.py:54–87）会等待自己拥有的 worker 收束后传播取消。SettingsWrite.rollback 的版本 CAS 正确保护后写，缺陷发生在外层处理把该冲突当主异常。

**实际与期望。** 当前外层 caller 观察为普通配置/指令错误而不是 CancelledError，任务 cancelled 状态错误；ACP 可转换成管理 RPC 错误。interfaces §11.1/§12、D54要求后写仍保留、取消仍归还原拥有者、已有原因及全部清理冲突在 cause/context 链可达，不能吞掉清理诊断或覆盖后写。Python 3.10 跨 Task 可有新的 CancelledError 包装，验收须沿完整链查原取消与冲突，不要求最外层 identity 或直接 cause 相同。

**最小修复。** 分别结清三入口本次拥有的全部回执，取消作为主异常，合并现有原因与新增清理错误后重新传播；普通非取消冲突语义保持。不能只修共享叶、在 ACP 字符串匹配错误或删掉 CAS。

**建议验证（未执行）。** 三个入口分别设置“写/审批回执已产生、尚未发布/返回”的受控屏障；普通取消、取消+后写冲突、同字节新身份后写、普通非取消冲突均覆盖。断言取消状态、后写字节/身份、旧快照及完整异常链；E01 的既有错误测试预期须同步改为取消契约。

**最小实现范围：** box_agent/permission_rules.py；box_agent/command_hooks.py；box_agent/project_instructions.py；共享异常链辅助仅按需。

**回归落点：** tests/test_permission_rules_runtime.py；tests/test_command_hooks.py:222–255；tests/test_project_instruction_edits.py:251–275。上述验证尚未执行。

### 3B-R04 · P1 · 标为单次或精确规则的批准仍写入更宽的 prompt 授权

原始编号：T02-R03。处理状态：待整批集中修复。

归因：既有 B23 后端授权范围与本批新增 approve_rule 分支的共同根因。

**定位。** [box_agent/cli_permissions.py:578](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/cli_permissions.py#L578)–619；[box_agent/tools/permissions.py:734](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/permissions.py#L734)–760、448–453、703–732；[box_agent/acp/__init__.py:7525](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/acp/__init__.py#L7525)–7528、7615–7635、7708–7717；[box_agent/run_control.py:359](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/run_control.py#L359)–370。本批契约 interfaces §12:570 明确普通 approve 只批准本次，approve_rule 只保存准确建议规则，approve_session 保留会话语义。

**主要触发（正常 CLI/ACP/SDK）。** 默认目录策略下先请求读取用户家目录外于工作区的 dir/a.txt；用户选择 CLI Yes / ACP approve（kind=allow_once，文字“仅本次允许”）/ SDK 同名选项。同一轮模型随后访问 dir/b.txt。CLI 直接把 a.txt 的父目录写入 prompt 目录授权；ACP、SDK 通过 GrantStore.apply_permission_grant 做同样操作。PermissionEngine 检查 b.txt 时命中父目录授权，读取以及对应目录的写权限都可扩大，无需再次询问。下一轮才清 prompt 授权；这不是单调用回执。

**新增精确规则子路径及可达前提。** 当 ACP 消费 workspace_edit 请求（例如宿主扩展/嵌入配置的文件工具开启该确认）时，approve_rule 保存 a.txt 的精确 allow 后仍把 grant_scope 设为 prompt，写入 ('workspace_edit','workspace_edit')。后续不匹配精确规则的 b.txt 请求在 ACP:7628 直接缓存放行。真实 Write/Append/Edit 工具会再次生成自己的确认请求；宽放行发生在适配器缓存。正常 ACP 装配关闭内置文件工具的 confirm_workspace_edits，本报告不声称默认 ACP 每次写入都会到达这个子场景。PermissionBroker 同样把 rule 转 prompt 并污染 GrantStore，但其本身不读取 workspace_edit 缓存，因此不把该状态单独说成 SDK 自动跳过下一次文件确认。

**实际与期望、归因。** 普通临时目录授权已存在于3b父提交5bc130b5b0a956701c2a4fe36b1f1383e8c725af（旧 permissions.py:685–711、cli_permissions.py:598–603、ACP:7303/7483–7486）；本批增加精确保存选项并把普通 approve 的单次语义写入公开契约，使冲突必须在本批裁定和修复。已有 tests/test_sdk.py:234–245 还要求 ordinary approve 的目录授权保持至下一用户轮，证实并非只漏了一个断言。approve_session 和显式 acceptEdits 的会话范围应保留。

**最小修复及验证位置。** 明确一次批准的请求身份、路径/操作和本次重试的消费位置，不把一次/精确保存映射为通用 prompt 目录或 workspace_edit 授权；先同步契约、决策及旧兼容预期。主要 files 为 permissions.py、cli_permissions.py、ACP permission negotiator、run_control.py 及共享调用重试接缝。在已有 tests/test_sdk.py:173、CLI permissions 测试、ACP permissions 测试和 tests/test_permission_rules_execution.py 上验证同轮两文件、相同文件不同操作、下一轮、approve_session 以及 approve_rule 未匹配规则的后续调用；不以只检查保存 JSON 代替实际第二次工具执行。

**最小实现范围：** box_agent/tools/permissions.py；box_agent/cli_permissions.py；box_agent/acp/__init__.py；box_agent/run_control.py；共享批准重试。

**回归落点：** tests/test_sdk.py:173–245；CLI/ACP权限测试；tests/test_permission_rules_execution.py。上述验证尚未执行。

### 3B-R05 · P1 · ACP 同 ID 重开失败或取消后丢失内存快照，下一次重试隐式读取磁盘

原始编号：T02-R04。处理状态：待整批集中修复。

归因：本批新增项目服务快照的 ACP 失败重开整合缺口。

**定位。** [box_agent/acp/__init__.py:2551](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/acp/__init__.py#L2551)–2553、2996–2997、3085–3100、3306–3338；旧 state 移除在 [box_agent/acp/__init__.py:2117](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/acp/__init__.py#L2117)–2135；作为正确对照，idle/cancel retirement 在2139/2363保存快照。CLI SettingsReopen 的成功/失败/取消链已交叉读取，未发现同一缺口。

**触发与调用链。** 已成功打开同 ID 会话，随后在磁盘改用户 permissions.allow 或 Hook 配置但没有显式 reload。宿主对同 ID 发起 reconfigure，_new_session 把旧项目服务快照只保存到局部 project_snapshot，关闭并 pop 旧 state，随后 SessionState.open 的 SessionStart 失败（可用已批准脚本只在首次 reason=reconfigure 时 exit2），或在旧 state 已释放后取消候选打开。失败清理关闭候选资源而未把旧快照存入 _project_service_snapshots。宿主再尝试同 ID，previous 不存在、快照缓存也为空，prepare_project_services 重新从磁盘加载权限/Hooks/指令目录状态。

**实际与期望。** 同一个逻辑 ID 可因此得到未显式 reload 的用户 allow、新 Hook 或失去原激活目录。公开契约 §12:568 的不可变 generation/同 ID 继承被破坏；既有休眠恢复保存了缓存，但不能覆盖普通失败重开。不是读取新的合法独立会话，也不是成功 reconfigure 的问题。

**最小修复及验证位置。** 在旧 state 交出所有权时持久保留其内存快照，直到同 ID 候选实际成功发布或显式关闭；候选失败和取消清理不能删除恢复来源。主要文件 ACP __init__.py；tests/test_project_services.py:276 当前只覆盖成功重开/休眠唤醒，需要增加 SessionStart 一次失败及实际取消后同 ID 重试，断言 permission generation/对象值、Hook 批准与激活目录仍为旧快照，明确 reload 后才变化。同时保留其他 ID/工作区的独立性。

**最小实现范围：** box_agent/acp/__init__.py。

**回归落点：** tests/test_project_services.py:276；同ID失败/取消后重试。上述验证尚未执行。

### 3B-R06 · P1 · Stop 等待期间已接受的补充输入被正常收尾丢弃

原始编号：K01-R02。处理状态：待整批集中修复。


归因：3b 新 Stop 接缝暴露的输入归属错误。审查没有把既有所有收尾 await 都声称为本批新增；本条限定新增 Stop 等待窗口。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/kernel/loop.py:3216–3225。相关位置：3191–3192、3247–3267；box_agent/agent_session.py:459–461；box_agent/injections.py:181–220、330–358。

触发场景：普通任务没有目标自动续跑、预算耗尽、取消或完成门问题；Stop 命令读到输入后等待一个受控屏障，最后 exit 0。命令等待期间通过真实 SDK handle.send(inject_message)、CLI /steer 或 ACP inject 提交补充文本，并在释放 Hook 屏障前完成入队。

实际链：

- loop.py:3191 在进入 Stop 前最后检查队列。
- 第 3219 行等待 Hook；该运行仍活跃。
- agent_run.py:284–339 允许当前 handle 的 inject_message；cli_commands.py:1066–1069 走该入口。ACP 在 acp/__init__.py:5424–5449 根据 turn_active 调用同一 asubmit_user_input。
- injections.py:207–220 校验运行仍在，提交项目并返回 pending。
- Hook 允许后 loop.py:3223 仅复核取消，不复核补充队列或本地回复，直接产生 END_TURN。
- SDK/CLI 的 AgentSession finally 调用 end_run；ACP 外层 prompt finally 同样在 acp/__init__.py:4818–4827 结束队列。end_run 把该 pending 项改为 DISCARDED 并移除准备资源；没有下一模型步消费它。

期望：Hook 等待后先重新处理当前运行中已经接收的输入，再决定最终结束。它是正常活跃轮接收的输入，不能只因 Stop 返回 allow 而按遗留项丢弃。这里未声称发生磁盘数据丢失，P1 依据是输入队列归属错误。

最小修复：把正常完成的最终输入/取消检查放在新增 Hook await 之后，继续使用现有 apply_local_replies 和注入流程；收到新输入后重新评估完成候选，保持用户取消、预算及 Stop 两次续跑上限，不能通过补充输入恢复错误/取消的运行。

最小验证：真实命令 Hook 屏障加正常允许，确认 Hook 等待期间收到 pending 的补充文本进入后续请求且回执为 injected；同一入口分别核对 SDK/CLI 与 ACP 消费。再覆盖屏障期间取消不会启动后续模型请求。现有 gates 测试有 Stop 取消、次数和异常退出，没有这条补充输入交错。

**最小实现范围：** box_agent/kernel/loop.py；实际注入/结束接缝按需。

**回归落点：** tests/test_command_hook_gates.py；tests/test_run_api.py；ACP/CLI现有注入集成。上述验证尚未执行。

### 3B-R07 · P1 · 过早的 on_invoke 回执让 batch_files 为原生拒绝派发 PostToolUse

原始编号：K01-R03。处理状态：待整批集中修复。


归因：3b 新公开 on_invoke 参数及 batch Hook 接线。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/tools/engine/execution.py:260–272；H:box_agent/tools/sub_agent_tool.py:1296–1332。

触发场景：batch_files 使用真实 ReadTool 读取需要批准的工作区外文件，宿主拒绝批准或无协商器；配置一个 PostToolUse 命令记录调用。另一个独立公开 API 触发是 invoke_tool_with_permissions(ReadTool, 非法参数, on_invoke=回执)，且没有额外 guard/ancestor ledger 在更早处代为验证 schema。

实际行为：

- execution.py:263–264 在调用 tool.invoke 之前触发 on_invoke。
- Tool.invoke 的 schema 验证在 tools/base.py:255–265；ReadTool 的目录/权限检查在 tools/file/read_tool.py:392–409，拒绝会返回 permission_request，文件内容尚未读取。
- runtime.py:109–114 在没有协商器时返回该 permission_request；拒绝的协商也经 execution.py:544–552 返回未执行结果。
- sub_agent_tool.py:1301–1303 已把 executed 置 True，第 1326 行只看该布尔值，就派发 payload.executed=True 的 PostToolUse。
- 相同拒绝在主 ToolEngine 已由 engine.py:514–518 排除 permission_request、_invocation_rejected、INVALID_TOOL_SCHEMA/ARGUMENTS；batch 没有使用此实际执行判定。
- 批量文件规格解析只规范文件字符串，CapabilityResolver 检查工具能力；_execute_delegation:1779–1782、1909–1919、2028–2046 没有在 ReadTool 前替代其文件访问批准门。此触发能到达真实 batch 预读，并非只可由私有函数伪造。

期望：interfaces.md:600 定义 on_invoke 为 schema/权限前置门后的真实开始回执；PostToolUse 只表示确有执行，不能记录尚未获准的读取。一次原生权限预检再批准重试也不应伪造两次真实执行开始。

最小修复：统一真实执行回执的语义，确保公开 callback 与 batch Post 判定都排除 schema/权限/能力拒绝，不能只看 result.success（真实执行失败仍应有 Post）。若必须调整回执边界，先同步契约；不能靠让拒绝结果“看似执行过”满足现有测试。

最小验证：真实 batch ReadTool 的拒绝/无协商器/批准后执行；直接公开 runtime API 的 schema 拒绝；真实执行失败；批准重试。拒绝和 schema 失败均零真实开始/零 Post，执行失败一次 Post，批准成功只对应一次真实执行。现有 batch 测试只验证 PreToolUse 主动否决，未覆盖原生读取门。

**最小实现范围：** box_agent/tools/engine/execution.py；box_agent/runtime.py；box_agent/tools/sub_agent_tool.py；必要的 Tool 调用接缝。

**回归落点：** tests/test_command_hook_gates.py；tests/test_sub_agent_tool.py；公开 runtime callback 回归。上述验证尚未执行。

### 3B-R08 · P1 · Notification 缺真实 run/child 身份，空 Run 的直接事件契约不一致

原始编号：K01-R04。处理状态：待整批集中修复。


归因：3b 新事件接线与公开 stdin 契约不一致。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/session_assembly.py:583–585；H:box_agent/agent.py:1044–1046。下游：command_hooks.py:198–210、234–251；execution.py:523–526。

触发场景：CLI/ACP/SDK 的一个活跃运行产生原生权限请求，或两个继承父协商器的 child 同时产生权限请求；配置 Notification 命令读取 JSON stdin。

实际行为：notify_permission 仅传 event/payload，未传 run_id。dispatch 默认 run_id=""，而且其签名不能转交 parentToolCallId/subAgentId；_execute 因而总是把这些 Notification 写成空 runId、无子代理身份。PermissionRuleEvents:231–239 只绑定规则和指令；不会补上这些字段。真实 child 协商器由 agent.py:1635–1645 继承，SubAgentTool:382–384、1025–1044 使用；只有通过 CommandHookProvider 的普通子 Hook 才在 command_hooks.py:325–327 携带 child 身份。Notification 在 PermissionBroker 增补请求 run_id 之前派发，不能依赖稍后的协商器修补已发出的 stdin。

同一契约不一致还包括 agent.py:1135 的 UserPromptSubmit 和 context_control.py:187–188 的手动 PreCompact：均使用空 runId。interfaces.md:590 当前只允许“会话事件”为空。输入接受和手动宿主操作可能本来没有活跃 Run，这部分应明确产品契约，不能制造一个虚假运行 ID 来掩盖空值。

期望：处于真实运行中的 Notification 能关联该运行及具体 child；无运行的输入/手动操作使用明确规定的事件身份，公开文档和数据一致。并行权限通知不能只靠父 sessionId 猜测来源。

最小修复：在运行/调用上下文绑定 Notification 所需的真实 run 和 parent/child 标识，并让直接 dispatch 传递该上下文；对输入接受、手动压缩先明确是否允许空 Run 及如何关联 inputId/宿主操作，再同步接口。不得从全局可变“当前 child”猜身份。

最小验证：两个并行 child 和父调用产生权限通知，逐条对照各自 PreToolUse/SubagentStop 身份；CLI/ACP/SDK 主运行均覆盖。分别验证 idle PromptSubmit/manual PreCompact 的最终约定以及 SessionStart/End 可空语义。

**最小实现范围：** box_agent/session_assembly.py；box_agent/agent.py；box_agent/command_hooks.py；运行上下文接缝；docs/interfaces.md。

**回归落点：** tests/test_command_hooks.py；tests/test_command_hook_gates.py；tests/test_project_services_process.py。上述验证尚未执行。

### 3B-R09 · P2 · fresh 同步 SDK 的 Hook 探测仍解析已被新用户层遮蔽的 legacy 配置

原始编号：K01-R05。处理状态：待整批集中修复。


归因：3b Agent 同步桥接引入；与 3a D53 fallback 修复整合遗漏。中央 _entries 的已修 fallback 不重复报为缺陷。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/agent.py:1235–1244。对照：command_hooks.py:79–86、settings_store.py:58–62。

触发场景：新用户 settings.json 明确包含 hooks:{}；旧 config/cli-settings.json 保留一个合法 UserPromptSubmit 命令。创建尚未异步初始化 project services 的直接 SDK Agent，调用同步 add_user_message/add_user_input。

实际：第 1241–1242 行对四个原始层分别 .get 并 any，旧命名空间仍触发 needs_async，拒绝本来没有活动 Prompt Hook 的普通同步输入。若被覆盖的旧 hooks 是 null，则这里对 None 调 .get 产生 AttributeError。中央 _entries 已正确规定“新用户原始文件有 hooks 键就完全跳过 legacy_user”；同一 Agent 先异步初始化后，1237–1238 使用 snapshot 的分支又不会发生该错误。

期望：同步与异步入口使用同一活动命名空间判定；显式空新用户 hooks 遮蔽旧 hooks，未选中的非法旧命名空间不参与解析。真正活动的 Prompt Hook 仍要求异步输入，非法活动配置仍报错。

最小修复：复用来源选择/配置解析的公共纯逻辑，不在同步入口另实现四层 any 判定，也不通过吞掉非法值解决。避免为了这次探测执行任何命令 Hook。

最小验证：fresh Agent 同步入口的旧 Hook+新 hooks:{}、被覆盖旧 hooks:null、新用户未声明 hooks 的真实 fallback、非法活动新用户 hooks；与已初始化入口结果一致。不得只新增 _entries 单元测试。

**最小实现范围：** box_agent/agent.py；box_agent/command_hooks.py 中公共来源选择按需。

**回归落点：** tests/test_project_services.py；tests/test_command_hooks.py。上述验证尚未执行。

### 3B-R10 · P2 · ACP 磁盘恢复的 SessionStart 错发 startup

原始编号：K01-R06。处理状态：待整批集中修复。


归因：3b SessionStart 接线引入。与 ACP 同 ID 失败丢 snapshot 是独立问题；后者由 T02 主审报告。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/acp/__init__.py:3088–3100。相关：3020–3025；session_context.py:29；session_assembly.py:556、604–605。

触发场景：新的 ACP 服务进程加载一个存在的持久会话，尚无内存 project_service_snapshot；配置 SessionStart 命令根据 reason 区分新会话初始化和恢复。

实际：ACP 的 open_log 返回 resumed=True，已经进入恢复流程；创建 SessionOptions 却没有传递恢复事实。resume_session_log 默认 False，prepare_project_services 的非继承分支因此把 reason 设为 startup。CLI 在 cli.py:2569 正确传入了 session_open.resumed，所以两侧事件语义不一致。

期望：真实新开为 startup，磁盘恢复为 resume，同 ID 运行时重配置为 reconfigure。恢复不应再次执行仅用于新会话的 Hook 初始化逻辑。

最小修复：将已经确定的生命周期原因传递给共享 SessionStart 装配。注意 resume_session_log 同时控制 session_assembly.py:193–208 的 Skill/日志恢复；ACP 已有恢复工作，不能为了修 reason 盲目导致双重 prepare_resume_projection。采用与现有恢复所有权相容的输入并同步契约。

最小验证：通过真实 ACP load/恢复入口读取现有日志，捕获一个且仅一个 reason=resume 的 SessionStart；分别保留新会话 startup、同 ID reconfigure 以及原日志/Skill 恢复次数。主审已交叉核实没有其他路径恢复该 flag。

**最小实现范围：** box_agent/acp/__init__.py；共享 SessionOptions/装配原因接缝按需。

**回归落点：** tests/test_project_services.py；tests/test_project_services_process.py，保留恢复次数断言。上述验证尚未执行。

### 3B-R11 · P2 · PreCompact 通用异常转换吞掉 SessionLogDurabilityError

原始编号：K01-R07。处理状态：待整批集中修复。


归因：3b 新 before_compact_async 的异常适配。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/kernel/context_engine.py:1522–1537。上游：kernel/loop.py:1350–1354；hook_bus.py:324–334。

触发场景：已注册的 before_compact Hook 在真实压缩候选门中做持久化审计，SessionLog 写入失败抛 SessionLogDurabilityError；同样可从公开 CompactionInput.before_compact_async 传入一个发生该持久化错误的回调。阈值与合法候选满足，故实际抵达该 await。

实际链：HookBus 明确把 SessionLogDurabilityError 作为宿主控制信号传播；_maybe_summarize 却用 except Exception 转成普通 BeforeCompactDecision(False,...HOOK_EXECUTION_FAILED)。后续返回 hook_blocked，主循环在 1900–1915 只发 context_length 类错误；手动入口变成普通 RuntimeError。对于已正常完成、已观察到异常的 handler，HookBus._task_finished:235–242 不登记 late error，因此不能指望关闭时补抛原异常。

期望：持久化不可用的控制信号保持类型、异常对象/链和原错误处理路径，普通 Hook 启动/返回错误才转换为门禁失败。仍不得在失败后摘要、降级或发送原请求。

最小修复：在一般异常转换之前单独透传 SessionLogDurabilityError（取消本来就不在 Exception 中）。保留正常错误到 HOOK_EXECUTION_FAILED 的映射，不扩大其他 catch 行为。

最小验证：经过实际 HookBus.before_compact→DefaultCompactEngine 的持久化失败，确认原信号传播、无摘要请求/压缩提交/fallback；普通 ValueError 仍成为 hook_blocked。现有 HookBus 测试检查了 before_tool 的同类传播，未覆盖这层新增压缩适配。

**最小实现范围：** box_agent/kernel/context_engine.py。

**回归落点：** tests/test_command_hook_gates.py；tests/test_hook_bus.py；实际 CompactEngine 消费。上述验证尚未执行。

### 3B-R12 · P1 · 有效旧 Hook 指纹冲突丢失 ACP CONFIGURATION_CONFLICT 机器码

原始编号：K01-R08。处理状态：待整批集中修复。


归因：3b Hook 管理服务/ACP 契约不一致。由 T02 主审提出交叉候选后，本组核对真实入口与异常分支。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/command_hooks.py:174–182。消费者：H:box_agent/acp/__init__.py:5292–5303、5315–5329。

触发场景：宿主已取得有效项目 Hook entryId/64 字符 fingerprint；用户编辑同一 Hook 的命令或 timeout 后，宿主用原指纹调用 hooks/commands approve/revoke。也可在批准写入与配置复核之间发生编辑。

实际：manage 抛 ValueError("Hook configuration changed...")；ACP 落入第 5328–5329 行，返回 -32602，且没有 data.code。相同接口族中的权限规则服务使用 SettingsConflictError，才会命中 5315–5318 的 -32000/CONFIGURATION_CONFLICT。此请求参数形状有效，错误是并发配置冲突。

期望：interfaces.md:574 已规定 §12–14 指纹冲突均为 -32000、data.code=CONFIGURATION_CONFLICT；宿主据此提示刷新/重试，不应把它当作调用参数编程错误。

最小修复：Hook 服务对真实过期/复核冲突使用共享冲突类型，继续把非法 action、缺少参数、不可批准用户来源等保留为参数错误。同步相关服务测试，不用 ACP 字符串匹配模拟分类。

最小验证：真实 ACP hooks/commands 路径的有效旧指纹、批准期间配置变化、缺参数/非法 action；冲突拥有稳定机器码，参数错误仍为 -32602，失败不发布快照或残留本次批准。

**最小实现范围：** box_agent/command_hooks.py；ACP保持类型化错误映射。

**回归落点：** tests/test_command_hooks.py；tests/test_project_services.py；tests/test_project_services_process.py。上述验证尚未执行。

### 3B-R13 · P2 · 真实 ContextEngine 二次投影重复项目指令块

原始编号：E01-R02。处理状态：待整批集中修复。


- **位置**：`box_agent/context_input.py:256–266`，特别是第 260–264 行；请求路径第 411–425、520–545 行。
- **归因**：3b 新增项目指令历史投影；后续集成保留此逐消息实现。
- **触发场景**：有效项目指令非空，实际请求包含两条字符串型 system 消息。也可由一条普通字符串 system 加一条已有受管项目块的多段 system 触发。
- **调用链证据**：`DefaultContextEngine.aprepare_request` 先调用 `project_request_messages`，该辅助函数已把全局动态项目块规范为单份。随后 `prepare_request` 调用 `project_ordered_history(..., self.project_history)`，最终进入 `_project_visible`。该方法遍历每条字符串 system，逐条调用 `replace_project_instruction_block(content, prompt)`；对于没有受管块的第二条 system，替换函数会新增同一个块。因此请求和预算视图重新出现重复指令，而不是只在辅助函数层重复。下游 project_legacy_system（skill_context.py:45–55）仅投影第一条 system 的旧 Skill 后缀；默认 effective_system_prompt（第 36–42 行）不做项目块去重，connector/user 投影亦不消除此重复。
- **影响**：违反 interfaces §14 单块替换契约，并增加实际请求字节与预算占用。含多段内容的 system 消息还可能保留原块，同时在另一条字符串 system 上新增一份。单条 system 的常规快照不能覆盖此场景。
- **修复建议**：把“整组消息仅有一个受管块”的所有权规则用于真实历史/预算/压缩投影，保留消息位置、非项目内容与非 system 消息对象的身份。不要通过改变 `project_ordered_history` 的条数来规避，其位置映射使用严格配对。
- **建议验证（未执行）**：通过真实 `DefaultContextEngine.aprepare_request` 及其预算消费链断言块数为 1，覆盖两条字符串 system、多段 system、空指令删除、既有块替换、历史对象不被修改。现有 `tests/test_project_instructions.py:367–383` 仅验证辅助投影，不足以覆盖第二次消费。

**最小实现范围：** box_agent/context_input.py；项目块公共投影仅按需。

**回归落点：** tests/test_context_input.py；tests/test_project_instructions.py:367–383；实际请求/预算投影。上述验证尚未执行。

### 3B-R14 · P1 · 同步 SDK 接受文件输入却跳过异步局部指令准备

原始编号：E01-R03。处理状态：待整批集中修复。


- **位置**：`box_agent/agent.py:1226–1256`；正确的异步准备位于第 1118–1128 行；运行入口第 1588 行。
- **归因**：3b 新增项目服务与异步准备后的同步兼容入口遗漏。
- **触发场景**：工作区 `nested/AGENTS.md` 含独有规则，`nested/data.txt` 是合法输入文件。无自定义命令、MCP 资源、UserPromptSubmit Hook 或图片；低层 SDK 用 `Agent.add_user_input` 传入普通文本与该文件的 `resource_link`，随后启动模型运行。
- **调用链证据**：同步 `add_user_input` 转给 `add_user_message`。它会拒绝命令、MCP 资源、需要异步的 Hook 和资源图片，但 `prepare_user_input` 仍可把普通文件规范为已验证 `context.files` 并接受该输入。`_prepare_project_input` 中逐文件的 `activate_authorized_path` 仅在异步准备路径调用。`run_events` 后续只做 `_ensure_project_services`；首次创建 runtime 时 refresh 的是固定来源，不会重放该已接受输入的 `context.files`。请求边界的 refresh 也只重扫已激活目录。
- **影响**：同一个合法文件输入，经异步 SDK/CLI/ACP 入口会激活局部规则，经同步 SDK 则被静默跳过，模型在缺少已提供文件对应规则的情况下运行。interfaces §9.1 已明确需要异步项目服务时同步入口必须拒绝。
- **修复建议**：在同步输入被接纳前明确要求该类输入使用异步入口，或在既有异步接纳流程中统一完成准备；不能先接受后再默默漏掉准备。保留纯文本兼容和已接受输入的幂等返回，不改变原输入事实。
- **建议验证（未执行）**：普通文本+文件的同步调用明确报异步入口要求且零接纳；异步调用的真实模型请求含 nested 指令；同 ID 重放保持已接受事实；CLI、ACP 与正常 SDK 异步准备行为一致。

**最小实现范围：** box_agent/agent.py。

**回归落点：** tests/test_sdk.py；tests/test_project_services.py，真实异步三入口请求对照。上述验证尚未执行。

### 3B-R15 · P1 · JSONL/邮件/表格/搜索/附件写消费者漏接按访问指令激活

原始编号：E01-R04。处理状态：待整批集中修复。


- **位置**：`box_agent/tools/file/email_tool.py:40–53,89–111,171–194`；`box_agent/tools/file/jsonl_tool.py:326–349`；`box_agent/tools/file/validate_table_tool.py:447–455`；`box_agent/tools/ripgrep_tool.py:614–635,1030–1049`。接线差异见 `box_agent/tools/file/read_tool.py:207–270,404–409` 与 `box_agent/tools/setup.py:848–924`。
- **归因**：3b E01 集成遗漏。工具本身多为既有工具，但新契约要求的目录激活只加到了部分 execute 路径。
- **触发场景**：工作区局部目录含尚未激活的 AGENTS/CLAUDE，先通过 `query_jsonl`、`read_email`、`validate_table` 或以该目录为明确搜索路径的 `grep/glob` 访问文件；另一个更直接的场景是从根目录 EML 提取附件到该局部目录中的新文件。
- **调用链证据**：`ReadTool.execute` 在完成授权后 await `instruction_access`，但其同步 `_validate_readable_file` 不承担激活；Jsonl/Email/Table 复用的是后者并自行读取文件，因此没有进入新增钩子。`GlobTool/GrepTool` 验证搜索路径后直接启动搜索。`ExtractEmailAttachmentTool._execute` 对输出路径做 workspace/权限检查后直接 mkdir 与 `open("xb")`，未对授权实际目标调用 `instruction_access(..., for_write=True)`。标准工具注册表会实际注册这些工具，父类 invoke 和共享执行器没有补做项目指令激活。
- **影响**：读/搜索后的下一模型请求缺少刚访问目录的局部规则；附件提取还会在模型尚未收到规则时创建文件，无法满足 interfaces §14 的首次写入前交付与重试要求。不能以正常 `read_file` 测试通过推断这些消费者已覆盖。
- **修复建议**：把授权后的异步访问接缝接入实际原生消费者，在真实读取/搜索和写入之前使用其已解析且已授权的目标；写入必须使用 first-write/retry 语义。外部 full/单次授权仍不能扩展项目指令根。避免仅在一个父类同步校验函数里增加无法 await 的标记。
- **建议验证（未执行）**：分别驱动 JSONL、邮件、表格与明确目录搜索的真实工具入口并检查后续请求；附件第一次写入返回项目指令变更且目标不存在，交付规则后重试才落盘；覆盖拒绝权限、无效规则、允许外部单文件和显式附加根。此项不要求解析任意 Bash/Jupyter 程序内部访问的全部路径。

**最小实现范围：** box_agent/tools/file/jsonl_tool.py；email_tool.py；validate_table_tool.py；box_agent/tools/ripgrep_tool.py；共享 read/instruction_access 接缝按需。

**回归落点：** 对应现有工具测试；tests/test_project_services.py；首次写零副作用与重试。上述验证尚未执行。

### 3B-R16 · P2 · 重叠附加根使合法中间目录指令被漏掉

原始编号：E01-R05。处理状态：待整批集中修复。


- **位置**：`box_agent/project_instructions.py:446–458`，特别是第 450 行；可达配置见 `box_agent/terminal_directories.py:11–29`。
- **归因**：3b 新增动态目录选择策略。
- **触发场景**：workspace 为 `/work`，显式附加目录含 `/work/a/b`，`/work/a/AGENTS.md` 有正文。首次合法访问 `/work/a/b/data.txt`。
- **调用链证据**：规范化目录函数允许合法的工作区内嵌套附加根；runtime 的 allowed_roots 同时含 workspace 和该额外根。`activate_authorized_path` 选包含目标的最深根，然后只由目标父目录向该根回溯。这里仅加入 `/work/a/b`；固定来源只覆盖用户、工作区祖先及工作区，不会覆盖 `/work/a`，故该中间层永远未激活。没有额外根时同一次访问反而会加载该规则。
- **影响**：增加一个冗余授权根会减少生效指令，破坏由浅到深的分层顺序；首次写入也可能无法发现被跳过中间层的规则。
- **修复建议**：合并所有适用且已授权根形成的必要目录链，或选择能保留完整合法祖先链的遍历起点；外部附加根仍不得向其未授权父目录越界。不要简单丢弃所有嵌套附加根，目录服务还有其他真实消费者。
- **建议验证（未执行）**：工作区内冗余嵌套根、两个互相嵌套的外部根、工作区与外部父根交叠、根顺序交换，以及首次写入交付重试；相同授权集合的局部指令结果应一致。

**最小实现范围：** box_agent/project_instructions.py。

**回归落点：** tests/test_project_instructions.py；tests/test_project_services.py，重叠根顺序/首次写。上述验证尚未执行。

### 3B-R17 · P2 · 无法 expanduser 的导入路径破坏初始宿主修复入口

原始编号：E01-R06。处理状态：待整批集中修复。


- **位置**：`box_agent/project_instructions.py:320–324`；初始装配 `box_agent/session_assembly.py:552–555`；低层 Agent 懒装配 `box_agent/agent.py:1047–1051`。
- **归因**：3b 新增 import 处理缺少与其他路径错误一致的诊断转换。
- **触发场景**：某个可管理的 AGENTS/CLAUDE 含独立行 `@~nonexistent_review_user/rules.md`，运行平台无法解析该用户目录。确定性测试也可让实际路径展开返回仍以波浪号开头的结果。
- **调用链证据**：loader 的 resolve 路径错误在第 233–237 行被转成来源诊断，但 import 在第 320 行先无保护地调用 `Path(...).expanduser()`。CPython 在无法确定主目录时会抛 `RuntimeError`，见 [CPython 3.12.16 pathlib 的 expanduser](https://github.com/python/cpython/blob/v3.12.16/Lib/pathlib.py#L1398)。该异常逃出 `_load/_build/refresh`，初始会话装配在 await refresh 时失败，未形成可供 list/read/write 修复的带诊断 snapshot。
- **影响**：一个错误 import 不只是阻止不完整模型请求，还破坏 interfaces §14 明确保留的初始查看/修复入口。真实 POSIX 未知用户是可构造触发条件；未声称已经运行 Windows 复现。
- **修复建议**：对 import 路径构造、展开与解析统一生成带父来源、修订、行号和目标的结构化路径诊断，保留父文件编辑能力；模型请求仍因无效 snapshot 被阻断。不得把无法展开的路径静默当作缺失或忽略。
- **建议验证（未执行）**：真实未知用户路径或确定性 expanduser 替身；会话仍可建立，list/read 可定位父来源与行号，write 修复父正文后下一请求恢复；错误期间不提交部分 prompt。

**最小实现范围：** box_agent/project_instructions.py。

**回归落点：** tests/test_project_instructions.py；tests/test_project_instruction_edits.py；tests/test_project_services.py。上述验证尚未执行。

## 2. 建议修复 P3

### 3B-S01 · P3 · 长期会话已访问目录与缺失来源目录表无规模策略

原始编号：E01-R09。处理状态：待整批集中修复。


- **位置**：`box_agent/project_instructions.py:372,395–397,454–459`、第 228–230、333–349 行。
- **归因**：3b 新增的会话累计目录状态。
- **具体构造与证据**：依次访问 N 个不同且没有 AGENTS/CLAUDE 的合法子目录，每次都向 `_active_directories` 添加目录；每次 refresh 遍历全部 active directories，且缺失的两个种子也先进入 sources。64 个文件的计数只对实际存在的普通文件增长，import target 计数也不覆盖这些种子，因此 N 不受这两个限制约束。后续每次请求的扫描和来源 revision 序列化随 N 增长；顺序新增 N 个目录时重复扫描次数为累积增长。这是代码路径推导，未测量真实耗时或内存。
- **建议**：按照 dev-core §1.4 明确目录发现/负来源目录表的有界策略和会话释放语义。应先确定可公开解释的目录数量/资源上限或压缩存储策略，再实现可诊断的超限行为；不能静默驱逐已经生效的指令，也不能把“64 个指令文件”擅自改解释成“64 个目录”。当前没有足够性能门限依据判定某个具体使用规模必然失败，所以本条仅列 P3，不伪造基准结果。

**最小实现范围：** box_agent/project_instructions.py；文档先明确策略。

**回归落点：** 按所选策略验证不静默卸载有效指令；当前无性能门限实测。上述验证尚未执行。

P3目前没有已执行的性能门限证据，集中修复时可按产品资源策略取舍；如暂不实施，应在进度与该项处理中写明理由。不能静默卸载已生效指令或把64个文件上限改称64个目录。

## 3. 既有问题：当前本批调用链内仍须修复

### 3B-E01 · P0 · 完整 shell 词被绝对路径旧扫描白名单过滤，混合引号读取可越过目录检查

原始编号：T02-E01。处理状态：待整批集中修复。

归因：既有 B31；在3b父提交亦存在，本批直接消费的路径判定仍受影响。

**定位。** [box_agent/tools/permissions.py:1068](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/permissions.py#L1068)–1084、1173–1178、1195–1307；[box_agent/tools/safety.py:1064](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/safety.py#L1064)–1069、1112–1152、1199–1215；实际 [box_agent/tools/bash_tool.py:2001](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/bash_tool.py#L2001)–2080，legacy 分支2081–2108；shell_inspection.py:1334–1335。

**精确场景。** POSIX shell，工作区 /work/project；/work/project sibling/secret.txt 存在且进程可读，但不在工作区、显式附加目录、产品路径或既有授权中；无 full、无匹配 allow/ask/deny 会额外阻断此读取。命令为 cat /dev/null "/work/project"' sibling/secret.txt'。shell 将相邻双/单引号片段拼成一个绝对实参 /work/project sibling/secret.txt。这里的路径只是可复现夹具名称，不是实际私密路径。

**实际调用链。** dangerous-command 判定不禁止普通 cat，控制路径写守卫也不拦读取。detect_scope_escape 的首个 /dev/null 允许，二次正则只得到工作区前缀 /work/project。extract_absolute_paths 也分开看引号片段，保留的绝对路径只有安全前缀。真实 shell inspector/shlex 已能得到完整实参，但 extract_relative_shell_paths.include 在绝对路径分支要求 force 或 value 已在旧 absolute_paths 集合中；cat 的 force=False，完整绝对词因此被丢掉。BashTool 最终只对抽取出的工作区前缀运行 PermissionEngine.check，随后执行原命令。正常 CLI/ACP 共享装配可建立 default/session_workspace 权限引擎（session_assembly.py:1088–1105），不会在适配器另作一次完整实参检查。legacy 无引擎分支同样复用失真的检测。

**期望、归因与平台。** 该字面量读取应触发目录拒绝/所需批准，不能靠引号分段跳过。父提交旧 permissions.py:1017–1033 与旧 safety.py:1064–1150 已含同一过滤，属于既有问题而非3b新引入；用户范围要求现存本批调用链的 P0–P2仍修。未运行 Bash/ACP 复现；Linux/macOS POSIX 语义成立。Windows Git Bash 的 POSIX/盘符映射需独立真实用例，未把这个 POSIX 路径例子冒充 Windows 实测。既有 shell 是启发式而非 OS 沙箱，但本例是现有 inspector 已识别出的直接文件实参被丢弃，不要求扩大到任意程序静态分析。

**最小修复及验证位置。** 路径授权以完整已解析 shell 实参及其读写角色为来源；消除用旧正则片段集合排除已确认直接路径的条件，同时保持 sed/awk/Python 代码文本与 URL 的现有排除。主要 permissions.py/safety.py，BashTool 接线按需；扩展 tests/test_safety.py、目录权限测试和真实 Bash→ACP/CLI 离线流程，验证混合引号、带空格兄弟路径、正常工作区、变量展开及现有语言文本不会误判。

**最小实现范围：** box_agent/tools/permissions.py；box_agent/tools/safety.py；Bash接线按需。

**回归落点：** tests/test_safety.py；实际 Bash 与 CLI/ACP 目录授权流程。上述验证尚未执行。

### 3B-E02 · P2 · 设置和 CAS 快照直接读取 FIFO/设备，无法结束启动、管理或取消清理

原始编号：T02-E02。处理状态：待整批集中修复。

归因：既有共享 settings 读取叶；3b 的规则/审批及指令回滚直接调用。

**定位。** [box_agent/settings_store.py:43](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/settings_store.py#L43)–48、107–114、124–128；[box_agent/permission_rules.py:69](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/permission_rules.py#L69)–84、143/149；[box_agent/project_approvals.py:74](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/project_approvals.py#L74)–81；[box_agent/session_log.py:54](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/session_log.py#L54)–87。E01 的 project_instructions.py:531–536 也把本次写回执交给同一 SettingsWrite.rollback。

**触发。** POSIX 上将项目 .box-agent/settings.json 设为无 writer 的 FIFO，或指向 /dev/zero 的符号链接，然后打开会话或显式 reload。read_settings_file 的 read_bytes 在 open/read 等待或持续读取非 EOF 的设备，不会及时进入 JSON 校验。另一可构造分支是取消尚未发布的指令/审批/设置写入后，后写者把目标换成 FIFO；SettingsWrite.rollback 在比较文件身份之前调用 _snapshot.open/read，于是 CAS 尚未判定后写就已阻塞。旧 _snapshot/reader 在父提交内容一致，问题既有；3b 新调用使其直接影响新增管理与取消路径。

**实际与期望。** run_session_io 正确等待自己拥有的 worker 收束，但该 worker 没有普通文件约束，遇到特殊源可以永不收束；取消不能完成，reload/open/close 所有权不能释放，设备流还可持续分配。期望对非普通源在读取前给出受控错误，保持拒绝/失败语义与后写保护，而不是把它视为空配置或回退到更宽权限。普通大 regular JSON 当前没有公开设置大小上限；本条不把“大 JSON”本身定为已违反契约，也不臆造现有上限。

**最小修复及验证位置。** 以一个共享读取/快照原语在打开后检查实际 descriptor 的普通文件身份，POSIX 用不会在 FIFO open 阶段阻塞的方式；CAS 不先无限读取一个已经属于后写者的特殊目标。若决定新增普通 settings 大小上限，须先补规格并给出兼容取舍，不能复制项目指令64 KiB上限当作旧约定。主要 settings_store.py；tests/test_settings_store.py 与 tests/test_permission_rules_runtime.py 增加真实 FIFO/设备或受控平台替身、取消 worker 收束与后写不被覆盖的回归，E01 的回滚用例交叉验证。与 E01 原生文件工具/CLI 输入的非普通目标问题共享原则但入口不同，汇总时共享 _snapshot 叶只计本条。

**最小实现范围：** box_agent/settings_store.py；实际读取/回滚调用方按需。

**回归落点：** tests/test_settings_store.py；tests/test_permission_rules_runtime.py；tests/test_project_instruction_edits.py。上述验证尚未执行。

### 3B-E03 · P1 · 会话关闭未拥有输入准备，关闭后仍可接纳输入并发布 handle

原始编号：K01-E01。处理状态：待整批集中修复。


主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/agent_session.py:124–134、490–553；H:box_agent/agent_service.py:132–150；H:box_agent/agent.py:1165–1183、1266–1274。

历史归因已读取基线正文：5bc130b5b0a956701c2a4fe36b1f1383e8c725af:box_agent/agent_session.py:113–121、449–499 已有同样的 _preparing_input 标志与不等待准备的 aclose；基线 agent.py:999–1019 在附件/Skill 校验、日志写入前后已有 await。因此不把整个准备关闭竞争归给本批新增。K01 新 SessionStart/PromptSubmit/指令准备扩大了该链的使用范围。

触发场景：直接 SDK 的 AgentSession 已初始化为空 Hook 集合，普通文本输入正在等待指令文件读取或 Skill 验证；另一个宿主任务调用并完成 session.aclose；再允许输入准备继续。不要求活动 Run 或虚构工具类型。可以用真实异步读取的受控屏障稳定复现，且无日志的普通 AgentSession 即可显示历史突变。

实际：

- add_user_input 仅入口检查关闭状态，并设置布尔 _preparing_input；没有保存该准备任务的关闭归属。
- aclose 只结清 _active_run_task / _run_handle，未处理 _preparing_input；SessionEnd、命令/MCP/资源清理后设置 _closed=True。
- 输入继续执行。空 Hook 的 dispatch 没有条目，因此不会进入 _execute 的 _closed 检查。普通文本 freeze_mcp_resources 在 mcp_input_resources.py:264–265 返回 None，prepared.publish/accept 不会通过已关闭 resource store 的检查。
- agent.py:1274 仍把文本加入历史；若调用来自 AgentService.start，它在第 132 行返回后还会在 149–150 把新 handle 发布/启动，随后运行才因会话已关闭失败。

期望：close 返回代表该会话所有准备/运行工作已结清，之后不再接受输入或发布运行。已持久接受的输入仍应按事务事实保留；尚未接受的准备应被取消/回收，不能靠清空历史修复。

最小修复：把输入准备作为 Session 明确拥有的工作；关闭先阻止新的准备，取消或等待当前准备及其文件 I/O 结清，再派发 End/释放资源。start 的预留与发布要参与同一生命周期。仅在最后追加 _closed 检查无法保证 close 返回后的后台工作已经停止。

最小验证：直接 add_user_input 与 AgentService.start 两条入口，在准备前段、持久接受边界分别并发 close；无日志及真实 SessionLog，普通文本及带准备资源输入；断言 close 返回后无新历史/新 handle/未结清准备，已接受事务不被撤销。此为用户要求范围内已确认的既有 P1，集中修复不能因历史归因跳过。

**最小实现范围：** box_agent/agent_session.py；box_agent/agent_service.py；输入接受边界按需。

**回归落点：** tests/test_run_api.py；tests/test_run_lifetime.py；tests/test_project_services.py，真实日志与无日志。上述验证尚未执行。

### 3B-E04 · P2 · B30：特殊目标误报创建/被替换，以及文件工具与 CLI 输入 FIFO 阻塞

原始编号：E01-R08。处理状态：待整批集中修复。


- **位置**：`box_agent/tools/workspace_edit_diff.py:52–58,100–127`；`box_agent/tools/file_tools.py:1242–1265,1665–1666,1814–1824`；`box_agent/tools/file/read_tool.py:404–413`；`box_agent/cli_commands.py:1253–1263`。备份旁证 `box_agent/tools/safety.py:1278–1280`，收据旁证 `box_agent/tools/file_change_receipts.py:386–424`；既有记录为 `docs/bugs.md:21`。
- **归因**：B30 的特殊目标语义和 Append/Edit 无类型读取是既有问题，当前仍实际可达；E01 在 ReadTool 校验与打开之间新增 await，使该竞态可以在正常协作调度窗口稳定安排；CLI instructions set 是本批新增消费者。按本轮授权一并修复，不因“既有”推到后续阶段。
- **触发 A：已有 FIFO 被显示为创建并替换**。在 POSIX workspace 放置 FIFO，使用启用 workspace 编辑确认的 WriteTool 向同路径提交普通文本。 `read_workspace_edit_before` 对非普通文件返回 None，`_confirm_workspace_edit` 将其标为 `operation=create` 并展示空文件到新内容的 diff。批准后，`abefore_write` 将非普通文件的读取错误变成 UNKNOWN；`backup_file` 跳过非普通目标；`os.link` 对已存在目标失败后执行 `os.replace`，FIFO 被普通文件替换。目标原先存在且是特殊文件的事实既未阻断，也未出现在批准内容中。
- **触发 B：Append/Edit 在确认之前阻塞事件循环**。合法 workspace FIFO 无对端写者，调用 append_file 或 edit_file。路径/权限与 E01 指令发现不读取该 FIFO 本体，也不拒绝该类型；随后同步 `read_bytes()` 在事件循环中等待打开/读取。workspace 编辑确认发生在读取之后，取消检查无法取得执行机会。即使调用方在协程外包 async timeout，也不能中断已经阻塞的事件循环。
- **触发 C：ReadTool 校验后的替换竞态**。起始目标是合法普通文本文件，在第 407–408 行等待指令激活时由另一参与者替换为 FIFO；之后第 413 行普通阻塞 open 没有基于描述符复核类型。最初就是 FIFO 的 read_file 会被 `is_file` 拒绝，这不能覆盖校验后到打开前的窗口。diff helper 的 stat/read_bytes 分离亦存在同类外部进程竞态。
- **触发 D：宿主 /memory instructions set 的输入 FIFO**。CLI 命令接受 FILE 参数，第 1258 行先普通阻塞 open 再读 64 KiB+1；这个字节上限不能限制 FIFO 的打开或等待读取。虽然 IO 放在线程里，`run_session_io` 为保证归属会等待工作线程收束，因此该输入可使取消一直等待。
- **影响**：特殊文件身份可被错误批准后丢失；读取或取消流程可能一直停住。这里没有声称一般大 JSON 文件违反某个不存在的大小契约，也没有把 POSIX FIFO 测试等同于 Windows 设备测试。
- **修复建议**：对模型文件编辑统一拒绝不支持的非普通目标，或在契约与批准内容中明确表达支持的特殊替换语义；最小修复优先拒绝。读取应在实际打开后的描述符上确认普通文件身份，并采用可避免 FIFO 阻塞的打开策略；读取字节上限与取消收束分别落实。不要仅修复可选收据哈希，因为它已使用 NONBLOCK/fstat，阻塞及错误替换发生在其他实际消费者。CLI 指令输入同样应明确只接受可有界读取的普通文本文件。
- **建议验证（未执行）**：在隔离子进程中构造 FIFO，并用外部监督期限验证 Write/Append/Edit/Read/CLI 输入的明确拒绝及退出；构造校验/await 后替换目标的窗口。确认拒绝前无替换与备份伪成功；保留普通文件确认、原子写入、用户拒绝和取消回归。Windows 分支需按其实际设备/文件 API 验证，不能无条件复用 POSIX mkfifo。
- **共享叶去重**：E01 写入取消后的 `SettingsWrite.rollback` 还会调用 `settings_store.py:107–127` 的 `_snapshot`，它在 CAS 身份比较前普通 open/read；若后写把指令文件换为 FIFO，同样无法完成取消收束。本证据已交给 T02/shared，合并进其设置特殊源读取条目，本文不另加编号或计数。

**最小实现范围：** box_agent/tools/file_tools.py；box_agent/tools/file/read_tool.py；box_agent/tools/workspace_edit_diff.py；box_agent/cli_commands.py。

**回归落点：** 对应 Write/Append/Edit/Read 测试；tests/test_project_services.py:214；受监督真实特殊文件子进程。上述验证尚未执行。

以上4项均在当前实现可构造，用户要求在本批集中处理；不能仅因历史归因而转交阶段三。3B-R04中的普通approve既有行为另在该合并项明确，既有部分不重复计数。

## 4. 验证证据、覆盖与排除

### 4.1 本轮实际执行范围

本轮执行的是不可变Git源码/历史/测试源码读取、调用链分析和报告内容核对，没有运行pytest、构建、CLI/ACP真实进程或Windows测试。各问题的触发说明是根据当前源代码和明确前提构造的场景，未标成执行复现；所有“最小验证/回归落点”均是修复后的必要证据建议。

执行环境offline，既有本机执行尝试在进程创建前返回502；不能据此称本机已同步或任何命令已运行。AGENTS/private directives取证缺口按H02既有记录保留；用户覆盖模型/额度/外部CLI/TRAE安排，本轮不执行这些派发。没有启动Claude Code，没有U/W视觉开发。5b用户已自测通过是进度事实，不替代本次后端验证。

### 4.2 固定源码的既有 CI 终态

三组读取了主会话提供的终态metadata blob67b7460e75dcefafca2d50ed2524bd1b11df1e36，未另查询、重跑或取消CI。[运行49076366062](https://github.com/CareyChi/Box-Agent/actions/runs/49076366062)绑定精确H，状态completed/cancelled：7个成功、4个条件跳过、1个取消。

| 已有作业证据 | 结果 | 限制 |
| --- | --- | --- |
| Linux Python 3.10 | main17138 passed / 524 skipped；ACP247 / 1 | 源码为H，非本轮新回归执行 |
| Linux Python 3.12 | main17141 / 521；ACP247 / 1 | 同上 |
| Ubuntu terminal | 2238 / 30 | 同上 |
| macOS terminal | 2235 / 33 | 同上 |
| Windows console-and-pipes focused | 131 passed | 不替代完整terminal门 |
| changes、teamwork/local-ci | success | 不能补足测试门缺口 |
| Windows完整terminal，job150962610426 | cancelled；无最终测试数量或失败节点 | 终态后三次日志404、artifact0，取消原因未知 |
| windows-baseline、render、export、ripgrep | 条件skipped | 跳过不算通过 |

D47/H03的有界处置允许继续本次审查，不能称整CI、Windows完整terminal或Windows基线通过。D08真实Office/H04仍未执行；本机参考程序/H05及离线环境/H11仍按进度遗留保留。后续修复必须重新取得精确修复提交的验证证据，不能继承本表覆盖新增交错场景。

### 4.3 85个 primary 路径覆盖账本

核对结果：T02/shared40、K01 24、E01 21；合计85、唯一路径85，缺项0、额外primary0、重复primary0。每个路径的所选历史补丁已完整阅读；当前实际相关实现与调用方已审查。原文对确已全文阅读与相关区段阅读分别说明，长文件没有因路径登记而被声称所有无关代码都逐行审过。阶段三的全后端审查仍是后续独立阶段。

| Primary | 路径 | 固定H blob | 状态 |
| --- | --- | --- | --- |
| T02_shared | .github/workflows/ci.yml | 9932f0de1ee41034b4ed85d4d03a587eed8544e4 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/acp/__init__.py | 82f22a53564d253f65f2515be18517f6f00676e9 | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/acp/project_context.py | e55962a8089eb4b73d036a22de24075164e71e40 | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/agent.py | 9520c8cb84f1af877dc672aa272d681c16abf3d2 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/agent_profiles.py | 9851a91a3a5eae2bba0a723e89deb0ce2517298d | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/agent_service.py | 80004138fdfc77882a3cd26d39aded9157559079 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/agent_session.py | 48318002cd506c3a9caa5a4b3d729eb4643e287f | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/cli.py | 6f652bc9226c6fe08e59a02142942fc7ca0e0dab | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/cli_commands.py | 8bed661ffcb2dbc57674e497f7a51e8e8f8ac0f7 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/cli_permissions.py | 2adb23c82bf69013187bb75d213541bc108d3050 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/command_hook_process.py | ade4c3f26fbea2101095439f8fcb3e30f3ab1c73 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/command_hooks.py | 7b3688eea6475ed1c1c1efcbf75be0b5febd8949 | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/composition.py | 4d611e7cac39ee7e41f1c2a2890d1e26a741ba89 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/context_control.py | 805b358774ac341f1a8cf407e81efd8427acfee7 | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/context_input.py | 75cb3545faa25054c66b4d364a0db95815bbd7b0 | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/context_resources.py | e89fa266aee8100ff3959e384da3b4a246eec728 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/events.py | 0b8cc159a77542f8349a8341ab147d4edc8a5267 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/hook_bus.py | 980a905b255a061e939e261aab1a39e263b48366 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/kernel/compact_engine.py | 544eeb6c3b8581d4719051eebc4488918e15e2ac | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/kernel/context_engine.py | ae8635443e587964852b2b57938d8e3e46195787 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/kernel/context_types.py | 195be4f5da50a2d63bc3ea412aa85965f4cdd236 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/kernel/hook_types.py | 57f59a704d131edad793c416b28154542674ade1 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/kernel/loop.py | 4aa7a9783c8d627236aae49165ec39e7c1dcf6f4 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/kernel/ports.py | b4c3973bf7547d73ae2468ca5f5c09000648f4f1 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/permission_rules.py | 4a0ad85b08370e84441072b01a751246f7a71e3c | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/project_approvals.py | 29303e7604e1ffd12f408ec912a546e1451fc1f1 | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/project_context.py | 7265f19d65952f895f81506c677bd9eb11cf5597 | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/project_instructions.py | efc99e00b624b9ade2af4299a7468b0ab2a21074 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/run_control.py | 97d3d1f40653b37f4696e2e2dedee40ba240f9ea | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/runtime.py | 0a86f3ba47326cc4952a767a9208cf185d7eb97e | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/session_assembly.py | d0369069df56b342f3dee79c93e1ff13030f83fe | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/session_control.py | a820e09cd3ce4c04b40f5e3be2a090bcc9f7bb46 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/terminal_commands.py | 0a17e6347b204431a4bb1bda02fe9631b0046c88 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/tools/bash_tool.py | bcf008947ffc16f3ab0a67ad86d59e02b6f370dd | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/tools/bash_windows_job.py | 6776ccd5d671a82c093d80961c0cce0f21349d3e | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/tools/control_paths.py | 977f6b1c4a3f2ae5d994ac07e1b461b77cfb5c9b | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/tools/engine/engine.py | 4bad1230c92d8bdcb00c4c425896846d3825feb0 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/tools/engine/execution.py | af9ebe5f2008cc107892bd4f7206a1cca95bad8d | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/tools/file/read_tool.py | 54b0e44ef5a14dbd65a5cdb6a97aca189869dd5d | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/tools/file_tools.py | d830327627654d6f30a3c429637d9fa6f9244cc9 | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/tools/instruction_access.py | a42850c2c5c8051d8eeb702b74c5447733e1e975 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/tools/jupyter_tool.py | b1c9ab86c609e640b3f2f90ce2ae0164d5e325a2 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/tools/mcp_tool_search.py | d664d1a7e7669d89ed238c3ec4bf68752a257954 | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/tools/permissions.py | d7a83679da69a6cca0b3b1b071936661adce38ac | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/tools/safety.py | 718b99f5cb7f46a4d6292e36c03657e75f499630 | 完成本轮历史及实际消费链核查 |
| E01 | box_agent/tools/setup.py | 2be92fbe68c9a7ddcc4524655bdf8c1aa017bfd7 | 完成本轮历史及实际消费链核查 |
| K01 | box_agent/tools/sub_agent_tool.py | edae58eee3681586d81e4ae4a8269e23c40ac4be | 完成本轮历史及实际消费链核查 |
| T02_shared | box_agent/tools/tool_rules.py | d63697fe7503481050fd88a085e0c8f1851ba2f5 | 完成本轮历史及实际消费链核查 |
| T02_shared | docs/data-model.md | 96c927a07c62adc0cdd4729bbd31832f35b1eb3f | 完成本轮历史及实际消费链核查 |
| T02_shared | docs/decisions.md | dd5c52efa65125445cc91c02e436e98ca097ed00 | 完成本轮历史及实际消费链核查 |
| T02_shared | docs/dev-core.md | 644fde9c5b7f1aaa02cd8e52d4917dce1fca7b9c | 完成本轮历史及实际消费链核查 |
| T02_shared | docs/dev-plan1.md | 8cea578d202daf3c9daf5b02fd871e3386019d1a | 完成本轮历史及实际消费链核查 |
| T02_shared | docs/interfaces.md | 6fd30c4fa51604e98e57ba05442ec6319adf8a40 | 完成本轮历史及实际消费链核查 |
| T02_shared | docs/milestones.md | e30e3cd700dc78bff722c3195bc9ed82f067ff72 | 完成本轮历史及实际消费链核查 |
| T02_shared | docs/review/dev-plan1-supplement-baseline.md | b02a65c051d816628ff0ed82f29f092e2453e799 | 完成本轮历史及实际消费链核查 |
| T02_shared | docs/ui.md | 619acc17149a6baec1ec317e17ea9a7633f9bdf4 | 完成本轮历史及实际消费链核查 |
| T02_shared | general_review/ci/changed_scopes.py | 8e9ff89f4f55fcfbe2e740799cda45d34e139eb1 | 完成本轮历史及实际消费链核查 |
| E01 | tests/fixtures/request_footprint.json | 042a5202c4b9a14f635d40b1cf357c67d17bf943 | 完成本轮历史及实际消费链核查 |
| E01 | tests/fixtures/session_prompts/acp_code_agent.md | d39c976dd28bd832f26e682130453aa56c1c1530 | 完成本轮历史及实际消费链核查 |
| E01 | tests/fixtures/session_prompts/acp_code_agent_minimal_tools.md | 4c5b5a83d56d133e0a30a7be2cd39a71842650ee | 完成本轮历史及实际消费链核查 |
| E01 | tests/fixtures/session_prompts/acp_code_agent_no_file_tools.md | 591f8d1b94c07c6a2ac73ddbb474fbd63d1e4739 | 完成本轮历史及实际消费链核查 |
| E01 | tests/fixtures/session_prompts/cli_code_agent.md | 0ca812547f7bc16efa023099f9d19af876724b90 | 完成本轮历史及实际消费链核查 |
| E01 | tests/fixtures/session_prompts/python_code_agent.md | 4647d2667c7bc4b365d083711d4728b8055ba5fe | 完成本轮历史及实际消费链核查 |
| E01 | tests/fixtures/session_prompts/sub_agent_from_acp_code_agent.md | ce4d1ae9778ff00711ce8bdebf550f22b0d7d2b5 | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_acp_auto_mode.py | 725040e698e3bebf581309e31a8ec8d239a6ffdd | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_cli_headless_tool_rules.py | f04a79452e5974c7182e580c370d78a604b59a2e | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_cli_input_keys.py | 9dd28e151c7fc011bd4818db1b6286a4341a6c0b | 完成本轮历史及实际消费链核查 |
| K01 | tests/test_command_hook_gates.py | 478b73fee7f644ed6b5e08248c79e2defa5ceddf | 完成本轮历史及实际消费链核查 |
| K01 | tests/test_command_hooks.py | 821d63a9a221a968249a728dd41783395c0586c0 | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_control_paths.py | 9c0c9c6e1a4fdad79a49920c4f47053621b34259 | 完成本轮历史及实际消费链核查 |
| K01 | tests/test_hook_bus.py | 602d02aae1402d1ca668c63cd79fdef5937d3e2e | 完成本轮历史及实际消费链核查 |
| K01 | tests/test_kernel_compatibility.py | 7849b39069464c1aa59e6b0ba046ebe19887a643 | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_permission_rules_execution.py | 26f184c98bde53bf5f024232d26d5d08f1120d52 | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_permission_rules_runtime.py | 3848f4665ebd0a964b4e412cafa7eba7f36995d3 | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_plugin_host.py | 4fe1fb9cb57470c1a8fe6aaed27fcebb64a9e24b | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_preflight.py | d4f2e12b42ddefa3d617b149d7faaffcee66d21b | 完成本轮历史及实际消费链核查 |
| E01 | tests/test_project_instruction_edits.py | 9ab54ff10e5747c81345f9afc2100900ade1a17c | 完成本轮历史及实际消费链核查 |
| E01 | tests/test_project_instructions.py | 11be0a1ad0815d291ddaec6f7c8f4d1f6d1457b1 | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_project_services.py | a912a96519d32306c6d736271688220adc393230 | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_project_services_process.py | e14c15060b83907abd0002b4e430732ffa080f9c | 完成本轮历史及实际消费链核查 |
| K01 | tests/test_run_api.py | 78afd39780f7adddb1ee8d760a9d6adf44a1ab57 | 完成本轮历史及实际消费链核查 |
| K01 | tests/test_run_lifetime.py | 521654cd8f75e4ad975f28eb0923b743867c8451 | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_sdk.py | f71ade34235cf3c04b8fad37325f3d49d9334338 | 完成本轮历史及实际消费链核查 |
| E01 | tests/test_sub_agent_prompt_projection.py | 6bc67a53868ef3c89f73043bcba25b5a541f243d | 完成本轮历史及实际消费链核查 |
| T02_shared | tests/test_tool_rules.py | 2851d2e4012a0ab6da6fd1ddca9cd02fa85f4ffd | 完成本轮历史及实际消费链核查 |

### 4.4 实际跨读与契约核查

| 关系 | 已核对的重点 | 结论/剩余问题 |
| --- | --- | --- |
| deny→ask→allow与执行上限 | tool_rules、PermissionRuleEvents、invoke_tool_once、MCP发现/实际调用、父/child能力ContextVar、plan与full绑定 | 整工具deny从暴露移除；ask不提供持久规则；单调用ask用请求身份隔离；allow不自动移除目录/能力限制。已确认范围问题见3B-R04/B31，未据此否定其他门 |
| 权限持久与来源 | 不可变snapshot/generation、项目/本机指纹批准、save_rule顺序、审批与设置CAS、组件独立reload | D54叶保留；外层取消见3B-R03，ACP失败重开见3B-R05 |
| Hook命令及进程 | JSON stdin、stdout/stderr各32KiB继续排空、POSIX进程组、Windows挂起创建→Job→恢复、取消/超时收束 | 未发现当前路径向ACP stdout直写Hook输出；新增生命周期/回执/身份/错误问题已列 |
| CLI/ACP/SDK接口 | 共享管理服务、SESSION_BUSY/冲突/指令错误机器码、EventEnvelope可选字段、无头ask拒绝、旧Python Hook命令 | Hook冲突机器码见3B-R12；新增字段保留null/false默认与原生请求可省略规则；无头拒绝测试源码已核对，未冒称执行 |
| SettingsReopen与同ID | CLI成功/失败/取消保存project_service_snapshot，shared rebind不就地改变旧值；ACP普通release/retire/wakeup | CLI未构造出快照热读；ACP问题分别见3B-R05/R10 |
| 项目指令 | 用户/祖先/工作区/访问子目录、import及符号链接真实根、深度/文件/字节上限、诊断与宿主CAS编辑、空块删除、pin | 已有loader普通读取NONBLOCK/fstat有效；遗漏消费者、二次投影、重叠根与展开错误另列，不把helper单测当真实请求证明 |
| 取消及输入所有权 | shared IO收束、调用重试、RunHandle、InjectionManager、AgentSession/AgentService的准备/发布/关闭 | Stop新窗口见3B-R06；既有准备/关闭归属见3B-E03；不要求CPython3.10最外层取消identity |
| 直接控制路径与平台 | 文件/Bash/Jupyter、符号链接/祖先、产品目录豁免顺序、无PermissionEngine和full例外 | Jupyter Windows缺失尾段与附件提取漏接分别见3B-R01/R02；未把启发式边界扩大为任意同UID程序的OS隔离 |

### 4.5 已核查但未作为现存缺陷重复登记

- B19：当前safety.py:613–619、631–657已用POSIX字符串路径判断；Windows测试仍有skip，但未取得当前失败链。本轮不把旧说明自动改写成现存产品错误。
- B29：darwin分支在builtin_skill_command_write_error的cp尾斜线内容保护，而非detect_dangerous_command。未构造出当前错误行为，不能仅因平台分支存在而评级。
- B28：CLI同ID路径仍消费会话metadata/设置恢复；新ID和新工作区按独立来源解析。未证明同ID必然退回default。
- B24：PlanWriteTool维持Tool.parallel_safe=False，真实engine串行start→finish后再处理下一调用；其余并行工具不改写该plan变量。未证明内置链发生所述竞争。
- B25：工作区内shell直接写无需文件工具编辑确认属于明确设计，不自行改成额外审批。
- 非法permissions diagnostics会进入invoke_tool_once的INVALID_PERMISSION_RULES拒绝；没有将其错误报告为load失败后静默放权。
- D53中央Hook fallback和D54已修叶没有重复登记；3B-R09与3B-R03分别指仍遗漏的同步探测和外层管理窗口。
- 宿主instructions.write是显式管理入口；用户来源可导入用户指令根内普通文本，本身不构成模型工具绕过。附件提取问题的实际模型可达链另有具体证据。
- 子工具串行scheduler为调用新建Task，不能只凭ContextVar写入推断父后续调用污染；本轮未把该猜测评级。

### 4.6 集中修复的文件归属提示

按上列“最小实现范围”安排单文件单作者，尤其ACP、agent.py、command_hooks.py、project_instructions.py、settings_store.py与文件工具接缝同时涉及多个发现。可以按文件负责者合并处理不同编号，但必须保留每个编号的独立验收与处理记录。此表不授权在整批报告完成之前边审边修；本报告固化后才进入集中修复。

## 5. 结论与交付要求

**要求修改。** 三组完整审查及85唯一路径覆盖已经完成；没有缺失审查者或待定范围。21项P0–P2均需集中修复，P3按明确理由处理。处理结果须逐项记录，提交推送后按用户要求确认CI；失败要定位修复，不把仅部分成功或无日志的取消称为整门通过。

本报告没有给出修复后通过结论。修复完成后只进行必要测试和CI验收，不进行第二轮审查；随后主会话立即推进下一批，人工/环境遗留继续留在dev-plan1.md，不等待用户。

## 6. 主会话处理决定

本节记录主会话在三份完整报告及合并计数验收后的产品处理决定，不改变原始审查发现、级别或证据。

- 3B-S01 保持 P3 分级，本轮也实施修复。先同步规格，再为 canonical active_directories 设置明确的1024上限；新激活超过上限时以结构化诊断拒绝，旧快照和已生效目录保持不变，不静默驱逐。该上限独立于64个指令文件的现有上限，不混用两者。
- 三份原始报告按本文件材料表的 permissions/hooks/instructions-review.md 路径随报告提交完整保留。3B-R03的三个原始编号映射保持，修复与后续验收逐入口记录。
- 以上是处理决定，尚无修复提交或新测试结果；本报告不因此改为通过。

## 7. 同轮集中修复处理记录

本节位于原报告完整688行之后；原22项发现、评级、05864审查锚点及三份分报告原文一字不改。D55–D59先行规范manifest为`8586b0ec5da938a723536968076f8ce82a1ce8e6`。21项必须问题与P3一项全部已实施，不新增发现编号或审查轮次；当前已知本机失败均已修复。下表定位对应最终1d8合并后的源码，必要回归按相同候选版本记录；局部Linux通过和平台skip均不能替代原生Windows或新CI。

| 编号 | 原级别 | 集中处理 | 最终源码定位 | 最小回归与验证边界 |
| --- | --- | --- | --- | --- |
| 3B-R01 | P0 | `tools/jupyter_tool.py`按平台规范化控制路径比较，原显示路径保留；缺失尾段别名也受保护。 | `box_agent/tools/jupyter_tool.py:207`、`box_agent/tools/jupyter_tool.py:259` | `test_control_paths.py::test_windows_jupyter_audit_rejects_missing_control_case_alias`；原生Windows待CI |
| 3B-R02 | P0 | `tools/file/email_tool.py`在目标锁、mkdir和写入前执行独立于PermissionEngine的host-control保护与指令准备，保留full例外。 | `box_agent/tools/file/email_tool.py:158`、`box_agent/tools/file/email_tool.py:210` | `test_email_tool.py`四种控制路径、full及首次发现规则零写入；早期失败版本保留，最终同源完整文件结果见§7.2 |
| 3B-R03 | P1 | 三个管理入口及save_rule/批准leaf先保存取消及links，离开原except后收束IO，再连接完整cause/context；ApprovalChange在finally按仅内存owner恢复仍属本次的live记录，保留磁盘/同store后写。 | `box_agent/command_hooks.py:159`、`box_agent/permission_rules.py:134`、`box_agent/permission_rules.py:172`、`box_agent/project_instructions.py:497`、`box_agent/project_approvals.py:46`、`box_agent/settings_store.py:33` | `test_permission_rules_runtime.py`、`test_command_hooks.py`取消节点及`test_project_instruction_edits.py`取消节点；最终59项全部通过，旧owner和ff24失败证据保持；跨解释器/Windows仍由CI验收 |
| 3B-R04 | P1 | `tools/permissions.py`、共享执行链、CLI、RunControl及ACP共同使用调用内精确continuation；单次/规则批准不产生粗prompt授权，排队后只复用显式session授权。 | `box_agent/tools/permissions.py:68`、`box_agent/tools/engine/execution.py:65`、`box_agent/cli_permissions.py:578`、`box_agent/acp/__init__.py:7548` | `test_invocation_permission_receipts.py`及`test_permission_negotiation.py`覆盖连续门、嵌套/并行、排队取消和规则精度；SDK真实文件消费保留 |
| 3B-R05 | P1 | `acp/__init__.py`按session ID/workspace保留旧权限、Hook和active instruction快照，失败/取消不隐式reload。 | `box_agent/acp/__init__.py:2543`、`box_agent/acp/__init__.py:3408` | `test_acp_project_lifecycle.py::test_acp_failed_reopen_retains_snapshot_until_retry_or_explicit_close` |
| 3B-R06 | P1 | `kernel/loop.py`在Stop成功await后重取本Run已接受输入和本地回复，保留取消/预算及两次续跑上限。 | `box_agent/kernel/loop.py:681`、`box_agent/kernel/loop.py:1540` | `test_run_api.py`与真实ACP注入/取消节点；原异常完成和Stop上限回归保留 |
| 3B-R07 | P1 | 共享`tool_result_was_executed`按实际结果确认；main/batch一致，原生文件、搜索、附件、Bash前置拒绝使用私有标记，公开结果不变。 | `box_agent/tools/engine/execution.py:176`、`box_agent/tools/engine/execution.py:183`、`box_agent/tools/engine/engine.py:469` | `test_invocation_permission_receipts.py`、`test_command_hook_notifications.py`、`test_native_permission_receipts.py`；普通执行失败一次，拒绝/控制信号零推定，callback不触发重试 |
| 3B-R08 | P1 | `permission.requested` observer与显式可选notify_permission使用真实call HookContext，保留provider parent/child和inputId，无Run不造身份。 | `box_agent/command_hooks.py:321`、`box_agent/tools/engine/execution.py:513`、`box_agent/tools/sub_agent_tool.py:211`、`box_agent/tools/sub_agent_tool.py:652` | 真实parent/并行child、无队列batch上下文、callback/fallback唯一通知及ACP stdio；最终批处理身份节点在59项中通过，ToolInvocationContext字段未改 |
| 3B-R09 | P2 | `command_hooks.parse_command_hook_entries`纯解析活动来源；`agent.py`同步探测复用D53选择，隔离被遮蔽legacy错误。 | `box_agent/command_hooks.py:77`、`box_agent/agent.py:1025` | `test_project_services.py::test_fresh_sync_sdk_uses_selected_hook_namespace`及纯解析回归，无Hook执行/批准IO |
| 3B-R10 | P2 | `SessionOptions.project_service_start_reason`为keyword-only内存选项；ACP磁盘恢复传resume，事件reason与日志/Skill恢复分离。 | `box_agent/session_context.py:30`、`box_agent/session_assembly.py:519`、`box_agent/acp/__init__.py:3408` | 磁盘恢复只触发一次resume、构造参数验证和真实stdio；无新持久字段 |
| 3B-R11 | P2 | `kernel/context_engine.py`在普通Hook错误适配前透传原SessionLogDurabilityError。 | `box_agent/kernel/context_engine.py:1522` | `test_command_hook_gates.py::test_hook_bus_durability_error_reaches_real_compact_engine_unchanged` |
| 3B-R12 | P1 | `command_hooks.py`将真实过期指纹及批准复核冲突保留为SettingsConflictError，由既有ACP映射CONFIGURATION_CONFLICT；形状错误仍ValueError。 | `box_agent/command_hooks.py:159` | 过期指纹、批准复核、非法参数形状及真实ACP管理消费；原报告错误码证据保留 |
| 3B-R13 | P2 | 项目指令纯消息组投影由真实ContextEngine请求、预算与压缩共用；保留消息槽、非项目内容、canonical history与无system既有行为。 | `box_agent/project_instructions.py:608`、`box_agent/context_input.py:251`、`box_agent/context_input.py:403` | `test_context_input.py::test_context_projects_one_instruction_block_for_requests_budget_and_compaction`及kernel兼容节点 |
| 3B-R14 | P1 | `agent.py`在同步文件输入接纳前拒绝需要异步准备的输入，明确异步入口；文本与已接纳ID幂等不变。 | `box_agent/agent.py:1002`、`box_agent/agent.py:1221` | 同步SDK零接纳、异步真实请求和ACP嵌套指令输入节点 |
| 3B-R15 | P1 | JSONL/邮件/表格/目录grep/glob与附件输出在实际授权后激活；首次写发现规则先交付并要求重试，零创建。 | `box_agent/tools/file/jsonl_tool.py:289`、`box_agent/tools/file/validate_table_tool.py:434`、`box_agent/tools/file/email_tool.py:44`、`box_agent/tools/file/email_tool.py:158`、`box_agent/tools/ripgrep_tool.py:627`、`box_agent/tools/ripgrep_tool.py:1045` | `test_project_instruction_consumers.py`真实消费者、非法新规则拒绝及附件目标副作用断言 |
| 3B-R16 | P2 | `ProjectInstructionRuntime`按所有合法根保留完整祖先链，冗余根不缩减已授权指令。 | `box_agent/project_instructions.py:450` | `test_project_instructions.py::test_overlapping_roots_keep_every_authorized_ancestor`覆盖三种根布局及双顺序 |
| 3B-R17 | P2 | import构造、expanduser、resolve失败转含父sourceId/revision/line/原target诊断，宿主list/read/write仍可修复且模型零部分指令。 | `box_agent/project_instructions.py:215` | `test_project_instructions.py::test_import_path_failures_leave_parent_diagnostics_and_repair_access` |
| 3B-E01 | P0 | `tools/safety.py`及`tools/permissions.py`按完整shell词和读写角色校验，去除旧片段白名单，保留URL/代码等原排除。 Python -c完整程序词与masker共用既有解析位置接口，保留真实shell实参与inline路径fallback。 | `box_agent/tools/safety.py:555`、`box_agent/tools/permissions.py:1062`、`box_agent/tools/python_shell_inspection.py:381` | 混合引号/变量/重定向与正常例、`test_shell_path_arguments.py`及两个既有masker文件；最终59项及72通过/1可选pypdf跳过分别记录，B31后端状态同步 |
| 3B-E02 | P2 | `regular_files.open_regular_file`先非阻塞打开并fstat regular descriptor；settings/CAS复核后写identity、特殊目标，不作为missing。 | `box_agent/regular_files.py:19`、`box_agent/settings_store.py:66`、`box_agent/settings_store.py:183` | `test_settings_store.py`及`test_special_file_io.py`；POSIX特殊源与Windows NUL分平台执行，不以跨平台skip当通过 |
| 3B-E03 | P1 | `AgentSession`拥有输入准备和完成Future，close先拒绝新工作再收束；`AgentService.start`在handle发布前再次核对生命周期，已接纳事实保留。 | `box_agent/agent_session.py:127`、`box_agent/agent_session.py:499`、`box_agent/agent_service.py:45` | `test_run_lifetime.py`准备/IO取消、已持久接纳、未绑定服务关闭及自关闭保护 |
| 3B-E04 | P2 | 文件编辑器前像/backup/final descriptor及CLI指令FILE统一普通文件边界，full不支持设备；CLI64KiB+1上限保持。 | `box_agent/tools/workspace_edit_diff.py:52`、`box_agent/tools/file_tools.py:97`、`box_agent/cli_commands.py:1245` | `test_special_file_io.py`类型/替换竞态、文件权限标记、输入上限；B30候选记录保留最终平台验收边界 |
| 3B-S01 | P3 | canonical active_directories设置1024硬上限，独立于64文件/512KiB；超限候选不发布，rebind/已接纳别名与owner释放遵从D59。 | `box_agent/project_instructions.py:28`、`box_agent/project_instructions.py:450` | `test_project_instructions.py::test_directory_limit_preserves_accepted_snapshot_and_pending_state`；不升等级、不宣称实测性能阈值 |

### 7.1 最终候选与来源

| 来源 | 不可变manifest/证明 | 最终归属 |
| --- | --- | --- |
| IO与直接路径 | `aa36291ac1a53b7f2bbdf7eb6b36a36d2641eda8` | 10文件；settings_store仅由最终验证delta追加中立异常图帮助函数，原IO/CAS边界保留 |
| 指令与消费者 | `e1b42d67b5d41155cba6aebed7b74d44bb67ddb5`，证明`972d817b292b787827c91b5b948a6382473d1b42` | 原11文件，Email/Ripgrep由接续替换；project_instructions及其编辑测试再按最终delta替换 |
| 权限/Hook/执行链 | `99d3fb7afbd5f9d96c32e464a72e817d15e507ef` | 原17文件；后续变更一律由最终delta指定SHA接续，保留共享execution的a548d478版本 |
| 宿主 | `635b7df4421409067f315ee5aeb75b7c9df5f3df` | 14文件，7产品/7测试；未被后续delta改变 |
| 原生拒绝/接续 | `21a687bbd63146b0a6ab5ab7665a08adb729a235`，证明`39979439ec052f87ba78dd1b98c66c87fb85a4bf` | 7文件；仅原Email/Ripgrep二项被替换，其余追加；较早依赖SHA只作历史，不覆盖当前执行链 |
| 原生拒绝夹具修正 | `dd6e15b5f4ce106fb76aa88ce58e8ce582431253` | 单行测试候选`2d52cc1bcc30f2511c23abb931c0169dd02b3803`，无产品变动/新增skip |
| 最终同轮验证修复 | `1d8f973e78bb0d4a1cd3f4b232517d656951fa98`，前置SHA补充`a80ec367099af0c89abb49d57f28273383aa71eb` | 12项精确覆盖；新增现有仓库文件project_approvals/python_shell_inspection到本批范围，合计59唯一源码/测试（35产品/24测试，8新增） |

最终合并59个唯一路径（35产品、24测试、8新增），每项只保留一个最终blob。12项delta按原previous SHA变换，并用a80ec元数据明确68快照的owner前置20a7/0329以及来自d0的第69路径；代码/proof未借元数据更改。ff24和owner312仅保留失败/阶段历史，不纳入最终产品树。

### 7.2 分版本的实际验证

| 执行版本/范围 | 实际结果 | 证据与边界 |
| --- | --- | --- |
| IO作者早期实验 | 257通过/1跳过/3失败；随后275通过/1 Windows跳过，4.81秒 | 对应safety75266cd、随后6df与当时settings，最终safetycaa7撤回raw-token删除实验；不能外推后续拒绝标记 |
| 指令作者初轮 | 140通过/10失败，5.96秒 | 4项锁前副作用、6项拒绝断言；当时修正后断线未重跑事实保持 |
| 62文件快照，hosts六节点 | 20通过、0失败/错误/跳过/警告，8.297秒、exit0 | `fc733e06f6200022ea9415edfad78a8e234e7684`；32产品编译exit0且62hash不变，未含最终C接续 |
| 同62快照，IO十二节点 | 42通过、0失败/错误/跳过/警告，27.080秒、exit0 | 相同冻结版本；不是最终全部35产品验证 |
| 同62快照，execution独立组 | 11通过/1失败，0错误/跳过/警告，3.677秒、exit1 | manage的False-same_bytes暴露live批准未恢复 |
| 67快照，execution剩余组 | 112通过/4失败，0错误/跳过/警告，4.177秒、exit1 | snapshot `3920d9f7d245ae97cbb4593c5b6128e9c4f8bd51`，3个batch父身份及1个Python程序正文误判 |
| 同67快照，指令/原生消费者 | 279通过/3失败/4跳过，0错误/警告，29.549秒、exit1 | 两个Hook取消诊断及一个unverifiable夹具；4skip均原生Windows大小写节点；完整收据`6cc16cc5d269cf04855659a8fc0288c55af01d61` |
| owner checkpoint初测 | 21通过/1失败，0警告，2.14秒、exit1 | `312a62aef59280dfe6f89fed393c6f10c556573a`；原6管理分支/4同store组合通过，新增测试误接旧尾断言导致NameError，断言随后归位 |
| 68快照，修正owner与原生夹具两个整文件 | 52通过，0失败/错误/跳过/警告，3.978秒、exit0 | snapshot `3593b75f049a4bab42905c4a1f16d05cacb032dc`，receipt `771868c4a59ce31e79ac93c13497c5dfdf907e60`；不代替后续12项delta |
| 69候选，失败中间delta ff24 | 48通过/11失败，0错误/跳过/警告，3.552秒、exit1 | `ff24e769697cef066a789578e0e121cb354dd1ab`；batch/Python已过，11失败均为cleanup_context在helper入口前被活跃except中的await覆盖 |
| 同轮最终1d8，定向59项 | 59通过，0失败/错误/跳过/警告，2.737秒、exit0 | 保存取消并退出except后收束，不新增Task；12变更文件编译、diff-check、全部69hash保持 |
| 最终1d8，两个既有Python masker文件 | 72通过/1跳过，0失败/错误/警告，2.064秒、exit0 | 唯一skip为锁定环境缺少可选pypdf；不改断言；与59项合计131通过/1跳过，另1诊断trace通过不重复计入 |
| 最终1d8，统一副本12完整相关文件 | 393通过/4跳过，0失败/错误/警告，33.680秒、exit0 | 4skip均原生Windows大小写路径；69hash与`9b5ba5de7d0bcb34d2de689bc8f350beaa15afc97cb3e3bf71abb4fd9a5746a4`一致；不能与前131机械相加 |

最终产品/测试集合固定于d0基线，59个候选SHA与验证收据`d9c9642f438e2ad939abeef1cabc609038731289`的source_candidates逐项一致；69项验证快照另含当时10份文档，执行集合摘要为`9b5ba5de7d0bcb34d2de689bc8f350beaa15afc97cb3e3bf71abb4fd9a5746a4`。文档现行锚点随后机械同步，不能将旧文档hash称为最终72路径hash。Python3.12.16、pytest8.4.2来自锁定依赖，无editable；原工作区未知WIP未恢复。新隔离副本可运行，启动目录仅新建为空占位，不含源码或恢复的旧WIP。没有以恢复进程能力代替源码验证。

初始67快照的33产品语法覆盖由30份未变先前编译与3份更新/新增编译组成，另4份接续测试编译；零错误不改变其实际失败结论。各表中不同版本/范围的通过数不相加成整批通过，诊断trace不重复计数。最终1d8的131通过/1可选依赖跳过与统一393通过/4原生平台跳过各自保留范围。

### 7.3 实际失败的处理理由

早期62/67快照共8个不同失败节点已按同轮集中修复处理：manage的`[False-same_bytes]`、batch的`[reject]/[approve]/[execution_failure]`、Python -c程序正文误作文件参数、Hook取消的`[different-bytes]/[same-bytes]`、Bash原生拒绝的`[unverifiable]`。原始完整节点、退出码和hash记录在6cc16cc5收据，不删除失败事实。owner先行规范在`f0235f59c87ca8493d0dfa2047a07846fca718ce`、`c0d39fe8ab6ad16017bfa914dc4ad527efcb27be`、`3a4433dc26374acd6c42f510cb9e07e2ff4c83aa`全文回读后实施；随后异常控制流先行补充为interfaces `9205d12d03a70e9a70c76178c6e02f9af5a509df`、decisions `551b279cc1504f4f4f58b125d55319d345829422`。这些是规范先于源码的检查点，现行定位由最终作者映射更新。

R03最终处理有两个独立边界：磁盘CAS冲突不再跳过仍属本次的live批准恢复；每次合法live发布更新内存owner，不能凭空tuple identity判断归属。取消清理则先保存原取消/links、退出原except再await，避免解释器在帮助函数读取前覆盖cleanup原context；只连接全部异常图，不新建Task、不吞冲突、不回滚后写、不改变普通错误类型及持久schema。原有四参数ApprovalChange构造及四dataclass字段保持。

Bash的单行夹具只把`cd .. && pwd`换为`cd / && pwd`（相对前候选+1/-1）：前者可确定越界，Access denied正确；后者按既有escape pattern与根路径noise规则命中实际Cannot verify门，不称为动态cwd。特定错误、零permission_request、零回执/零进程及私有字段不序列化断言保持，没有产品改动或新增skip。该候选最终SHA为`2d52cc1bcc30f2511c23abb931c0169dd02b3803`，旧52项与最终整合结果按各自收据分别记录。

### 7.4 CI接线及剩余平台边界

CI内容固定为ci.yml `336a7a251d75fbd1686c46728ad142b78611b3f4`、changed_scopes `3dba0fc2a0a99e42973afb3e8b8c448438e5f2c1`。原24选择参数逐字保留，追加45个明确节点，共69个选择参数；这不是收集数量或通过数量。35产品与19个所选测试模块的54精确路径全部覆盖，新增44条patterns，已有覆盖不重复、无全仓glob；project_approvals及python_shell_inspection均纳入。Python3.12/15分钟、原参数、Linux主集和ACP、完整三平台terminal及其他job不变，preflight源码不改。CI内容逆向/回读证明为`729e62af87e9c4a021e5f350cbbd13aae6dc7ecc`，节点定义在最终源中唯一且名称/行号未变；统一副本一次Linux collect实际收集246个test cases，exit0、6.830秒、0警告/收集跳过；不是Windows执行。54个声明路径经changed_scopes真实main入口逐条检查均触发windows_acp，原26路径及全部旧scope保持；加入CI后的71项hash不变。完整不可变整合收据为`469c891a12d1864e77642ed67da11961d10bf7df`，71路径物化manifest为`36f4b9f796cc9728224d422056e0776321aa8e0e`；均已全文回读。最终35产品语法覆盖由27份未变编译加8份新增/替换产品编译组成，错误为0。

尚未推送本轮修复，也无新3b CI。原生Windows、Python3.10完整运行及D08真实Office按实际环境单列，H03/H04/H11不因Linux结果消除；历史封存运行不重查、不重跑。公开文档只保存脱敏摘要和不可变证据对象，不放连接信息、私有工作区路径或原始诊断日志。最终提交后由真实CI继续验收，失败必须先修，不复审。
