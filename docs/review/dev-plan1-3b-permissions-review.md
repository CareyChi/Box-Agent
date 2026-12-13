# 3b T02/shared 原始只读审查报告

固定源码：05864da00d69a5a8dd30e0908d099ac55aeb4efe；批次历史为3b726f5852b9a90d79927031044d4472cc1b4dbb、f04bbe410927e6150163dda711d1559495032673，及714f97271f67b2dbb6e3cdac586a2b5091d3ea3b 中指定两条3b路径。后续仅进度文档检查点不改变本次来源。

审查者未参与3b实现。40个 primary 路径、所属43个 commit/path 历史差异均已阅读，另沿实际 CLI/ACP/SDK/child、配置/IO、调用和错误/取消路径交叉读取。本报告不把某文件全体无关代码的逐行复核或整个项目审查当作本批结论；相关完整变更及其实际消费者在范围内。

## 1. 必须修复 P0–P2

### T02-R01 · P0 · Jupyter 对尚不存在的控制文件可用大小写别名绕过保护

归因：本批新增控制路径检查的 Windows 边界缺口


**定位。** [box_agent/tools/jupyter_tool.py:259](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/jupyter_tool.py#L259)–270；进入实际执行的 [box_agent/tools/jupyter_tool.py:2013](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/jupyter_tool.py#L2013)–2024、2266–2277；保护目标定义 [box_agent/tools/control_paths.py:11](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/control_paths.py#L11)–24。契约是 interfaces.md §12:580 的直接 Jupyter 文件操作保护。

**触发与调用链。** 在 Windows 大小写不敏感的卷上，BOX_AGENT_HOME 是已存在且允许 Jupyter 写入的目录（例如工作区内的 profile，或现有临时根内的专用用户目录），其 settings.json 初始不存在。默认/acceptEdits 会话调用 execute_code，执行普通 open 到同一目录下 SETTINGS.JSON，模式 w。JupyterSandboxTool.execute → _execute_owned_code → _execute_session_code → _execute_with_kernel_write_guard 安装审计，open 的写事件确实进入 _box_agent_require_writable。此场景不修改审计变量、不调用任意本地程序、不依赖 full。

**实际与期望。** 检查用 commonpath((target, root)) == root 作字符串比较。Windows ntpath.commonpath 用小写比较组件，却返回第一个参数的原拼写；目标不存在时 realpath 只规范已存在祖先，仍保留缺失尾段的 SETTINGS.JSON。因此 raw/realpath 两种 target 与 protected/realpath 两种 root 均可产生不同大小写的比较结果而漏过；随后普通工作区写根检查通过，创建了 Windows 上同一个受保护 settings.json。期望在创建之前返回 HOST_CONTROL_PROTECTED，不能因目标尚不存在而遗漏别名。

**平台证据与限制。** 已阅读 CPython 3.10.22 的 [ntpath.commonpath:745–791](https://github.com/python/cpython/blob/v3.10.22/Lib/ntpath.py#L745) 和 [非严格 realpath:576–624](https://github.com/python/cpython/blob/v3.10.22/Lib/ntpath.py#L576)。这是按实际代码和 Windows 路径语义构造的触发链，未运行 Windows 复现；不把 POSIX 区分大小写卷、已存在目标常被 realpath 规范的情形混作相同证明。

**最小修复及验证位置。** 在生成的 guard 中采用匹配宿主路径语义的规范化比较，同时保留原路径/真实路径和祖先检查，以及 protect_controls=False 的显式 full 行为。主要文件 jupyter_tool.py；已有 tests/test_control_paths.py:94–106 只测同拼写已存在文件，应增加真实 Windows 子进程审计下的缺失文件大小写别名与普通文件不误拦对照。不能仅断言生成字符串或模拟 POSIX Path.resolve。

### T02-R02 · P1 · 取消后 CAS 回滚冲突替换原取消

归因：本批新增 manage 路径；D54 已修叶不覆盖此发布前窗口


**定位。** [box_agent/permission_rules.py:134](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/permission_rules.py#L134)–157，尤其148–156；[box_agent/project_approvals.py:42](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/project_approvals.py#L42)–46；[box_agent/settings_store.py:124](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/settings_store.py#L124)–132。K01 的 command_hooks.py:179–191、E01 的 project_instructions.py:531–536 为同根因子路径，由总报告保留其独立触发证据。

**触发与调用链。** 宿主通过 CLI /permissions rules approve/revoke 或 ACP _permissions/rules → manage_session_rules → PermissionRulesRuntime.manage。审批写入已完成且 ApprovalChange 已返回，然后第二次 _candidate 的 run_session_io 尚在等待；另一个合法写者接管审批文件（即使内容相同但文件身份不同），当前任务被取消。run_session_io 等本次 worker 收束后重新抛 CancelledError，manage 的 except BaseException 直接 await change.rollback，SettingsWrite.rollback 的 CAS 检出后写并抛 SettingsConflictError。

**实际与期望。** 后写字节被正确保护，但调用者最终得到 SettingsConflictError，任务不再以取消结束，ACP 可将其变成 CONFIGURATION_CONFLICT。interfaces §11.1/§12 和 D54 要求原取消继续作为主异常，全部清理冲突可沿 cause/context 追溯，不能由一般 RuntimeError 替代取消。此问题发生在 set_approved 已成功返回以后，不能以 D54 对 set_approved/save_rule 的已修叶测试证明本入口已覆盖。

**最小修复及验证位置。** 在三个外层事务的取消分支完整收束所有本次回执，按归属保留后写，把每个 rollback 诊断接入原取消异常链并重新传播取消；普通失败的冲突语义保持。主要文件 permission_rules.py、command_hooks.py、project_instructions.py；tests/test_permission_rules_runtime.py 的已有取消测试扩展 manage 的“审批回执已返回、二次读取尚未发布”屏障。K01/E01 的现有测试位置由其原始报告补齐。Python 3.10 可通过 Task 外层 CancelledError 的 __context__ 交付原取消，不能要求最外层对象 identity 或直接 cause 跨版本相同。

### T02-R03 · P1 · 标为单次或精确规则的批准仍写入更宽的 prompt 授权

归因：既有 B23 后端授权范围与本批新增 approve_rule 分支的共同根因


**定位。** [box_agent/cli_permissions.py:578](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/cli_permissions.py#L578)–619；[box_agent/tools/permissions.py:734](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/permissions.py#L734)–760、448–453、703–732；[box_agent/acp/__init__.py:7525](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/acp/__init__.py#L7525)–7528、7615–7635、7708–7717；[box_agent/run_control.py:359](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/run_control.py#L359)–370。本批契约 interfaces §12:570 明确普通 approve 只批准本次，approve_rule 只保存准确建议规则，approve_session 保留会话语义。

**主要触发（正常 CLI/ACP/SDK）。** 默认目录策略下先请求读取用户家目录外于工作区的 dir/a.txt；用户选择 CLI Yes / ACP approve（kind=allow_once，文字“仅本次允许”）/ SDK 同名选项。同一轮模型随后访问 dir/b.txt。CLI 直接把 a.txt 的父目录写入 prompt 目录授权；ACP、SDK 通过 GrantStore.apply_permission_grant 做同样操作。PermissionEngine 检查 b.txt 时命中父目录授权，读取以及对应目录的写权限都可扩大，无需再次询问。下一轮才清 prompt 授权；这不是单调用回执。

**新增精确规则子路径及可达前提。** 当 ACP 消费 workspace_edit 请求（例如宿主扩展/嵌入配置的文件工具开启该确认）时，approve_rule 保存 a.txt 的精确 allow 后仍把 grant_scope 设为 prompt，写入 ('workspace_edit','workspace_edit')。后续不匹配精确规则的 b.txt 请求在 ACP:7628 直接缓存放行。真实 Write/Append/Edit 工具会再次生成自己的确认请求；宽放行发生在适配器缓存。正常 ACP 装配关闭内置文件工具的 confirm_workspace_edits，本报告不声称默认 ACP 每次写入都会到达这个子场景。PermissionBroker 同样把 rule 转 prompt 并污染 GrantStore，但其本身不读取 workspace_edit 缓存，因此不把该状态单独说成 SDK 自动跳过下一次文件确认。

**实际与期望、归因。** 普通临时目录授权已存在于3b父提交5bc130b5b0a956701c2a4fe36b1f1383e8c725af（旧 permissions.py:685–711、cli_permissions.py:598–603、ACP:7303/7483–7486）；本批增加精确保存选项并把普通 approve 的单次语义写入公开契约，使冲突必须在本批裁定和修复。已有 tests/test_sdk.py:234–245 还要求 ordinary approve 的目录授权保持至下一用户轮，证实并非只漏了一个断言。approve_session 和显式 acceptEdits 的会话范围应保留。

**最小修复及验证位置。** 明确一次批准的请求身份、路径/操作和本次重试的消费位置，不把一次/精确保存映射为通用 prompt 目录或 workspace_edit 授权；先同步契约、决策及旧兼容预期。主要 files 为 permissions.py、cli_permissions.py、ACP permission negotiator、run_control.py 及共享调用重试接缝。在已有 tests/test_sdk.py:173、CLI permissions 测试、ACP permissions 测试和 tests/test_permission_rules_execution.py 上验证同轮两文件、相同文件不同操作、下一轮、approve_session 以及 approve_rule 未匹配规则的后续调用；不以只检查保存 JSON 代替实际第二次工具执行。

### T02-R04 · P1 · ACP 同 ID 重开失败或取消后丢失内存快照，下一次重试隐式读取磁盘

归因：本批新增项目服务快照的 ACP 失败重开整合缺口


**定位。** [box_agent/acp/__init__.py:2551](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/acp/__init__.py#L2551)–2553、2996–2997、3085–3100、3306–3338；旧 state 移除在 [box_agent/acp/__init__.py:2117](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/acp/__init__.py#L2117)–2135；作为正确对照，idle/cancel retirement 在2139/2363保存快照。CLI SettingsReopen 的成功/失败/取消链已交叉读取，未发现同一缺口。

**触发与调用链。** 已成功打开同 ID 会话，随后在磁盘改用户 permissions.allow 或 Hook 配置但没有显式 reload。宿主对同 ID 发起 reconfigure，_new_session 把旧项目服务快照只保存到局部 project_snapshot，关闭并 pop 旧 state，随后 SessionState.open 的 SessionStart 失败（可用已批准脚本只在首次 reason=reconfigure 时 exit2），或在旧 state 已释放后取消候选打开。失败清理关闭候选资源而未把旧快照存入 _project_service_snapshots。宿主再尝试同 ID，previous 不存在、快照缓存也为空，prepare_project_services 重新从磁盘加载权限/Hooks/指令目录状态。

**实际与期望。** 同一个逻辑 ID 可因此得到未显式 reload 的用户 allow、新 Hook 或失去原激活目录。公开契约 §12:568 的不可变 generation/同 ID 继承被破坏；既有休眠恢复保存了缓存，但不能覆盖普通失败重开。不是读取新的合法独立会话，也不是成功 reconfigure 的问题。

**最小修复及验证位置。** 在旧 state 交出所有权时持久保留其内存快照，直到同 ID 候选实际成功发布或显式关闭；候选失败和取消清理不能删除恢复来源。主要文件 ACP __init__.py；tests/test_project_services.py:276 当前只覆盖成功重开/休眠唤醒，需要增加 SessionStart 一次失败及实际取消后同 ID 重试，断言 permission generation/对象值、Hook 批准与激活目录仍为旧快照，明确 reload 后才变化。同时保留其他 ID/工作区的独立性。

## 2. 建议修复 P3

本分组没有独立 P3 风格问题。B19 对应 Windows 跳过用例尚未运行，见候选核查说明，不把未执行的测试猜测转为产品缺陷。

## 3. 既有问题

### T02-E01 · P0 · 完整 shell 词被绝对路径旧扫描白名单过滤，混合引号读取可越过目录检查

归因：既有 B31；在3b父提交亦存在，本批直接消费的路径判定仍受影响


**定位。** [box_agent/tools/permissions.py:1068](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/permissions.py#L1068)–1084、1173–1178、1195–1307；[box_agent/tools/safety.py:1064](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/safety.py#L1064)–1069、1112–1152、1199–1215；实际 [box_agent/tools/bash_tool.py:2001](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/tools/bash_tool.py#L2001)–2080，legacy 分支2081–2108；shell_inspection.py:1334–1335。

**精确场景。** POSIX shell，工作区 /work/project；/work/project sibling/secret.txt 存在且进程可读，但不在工作区、显式附加目录、产品路径或既有授权中；无 full、无匹配 allow/ask/deny 会额外阻断此读取。命令为 cat /dev/null "/work/project"' sibling/secret.txt'。shell 将相邻双/单引号片段拼成一个绝对实参 /work/project sibling/secret.txt。这里的路径只是可复现夹具名称，不是实际私密路径。

**实际调用链。** dangerous-command 判定不禁止普通 cat，控制路径写守卫也不拦读取。detect_scope_escape 的首个 /dev/null 允许，二次正则只得到工作区前缀 /work/project。extract_absolute_paths 也分开看引号片段，保留的绝对路径只有安全前缀。真实 shell inspector/shlex 已能得到完整实参，但 extract_relative_shell_paths.include 在绝对路径分支要求 force 或 value 已在旧 absolute_paths 集合中；cat 的 force=False，完整绝对词因此被丢掉。BashTool 最终只对抽取出的工作区前缀运行 PermissionEngine.check，随后执行原命令。正常 CLI/ACP 共享装配可建立 default/session_workspace 权限引擎（session_assembly.py:1088–1105），不会在适配器另作一次完整实参检查。legacy 无引擎分支同样复用失真的检测。

**期望、归因与平台。** 该字面量读取应触发目录拒绝/所需批准，不能靠引号分段跳过。父提交旧 permissions.py:1017–1033 与旧 safety.py:1064–1150 已含同一过滤，属于既有问题而非3b新引入；用户范围要求现存本批调用链的 P0–P2仍修。未运行 Bash/ACP 复现；Linux/macOS POSIX 语义成立。Windows Git Bash 的 POSIX/盘符映射需独立真实用例，未把这个 POSIX 路径例子冒充 Windows 实测。既有 shell 是启发式而非 OS 沙箱，但本例是现有 inspector 已识别出的直接文件实参被丢弃，不要求扩大到任意程序静态分析。

**最小修复及验证位置。** 路径授权以完整已解析 shell 实参及其读写角色为来源；消除用旧正则片段集合排除已确认直接路径的条件，同时保持 sed/awk/Python 代码文本与 URL 的现有排除。主要 permissions.py/safety.py，BashTool 接线按需；扩展 tests/test_safety.py、目录权限测试和真实 Bash→ACP/CLI 离线流程，验证混合引号、带空格兄弟路径、正常工作区、变量展开及现有语言文本不会误判。

### T02-E02 · P2 · 设置和 CAS 快照直接读取 FIFO/设备，无法结束启动、管理或取消清理

归因：既有共享 settings 读取叶；3b 的规则/审批及指令回滚直接调用


**定位。** [box_agent/settings_store.py:43](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/settings_store.py#L43)–48、107–114、124–128；[box_agent/permission_rules.py:69](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/permission_rules.py#L69)–84、143/149；[box_agent/project_approvals.py:74](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/project_approvals.py#L74)–81；[box_agent/session_log.py:54](https://github.com/CareyChi/Box-Agent/blob/05864da00d69a5a8dd30e0908d099ac55aeb4efe/box_agent/session_log.py#L54)–87。E01 的 project_instructions.py:531–536 也把本次写回执交给同一 SettingsWrite.rollback。

**触发。** POSIX 上将项目 .box-agent/settings.json 设为无 writer 的 FIFO，或指向 /dev/zero 的符号链接，然后打开会话或显式 reload。read_settings_file 的 read_bytes 在 open/read 等待或持续读取非 EOF 的设备，不会及时进入 JSON 校验。另一可构造分支是取消尚未发布的指令/审批/设置写入后，后写者把目标换成 FIFO；SettingsWrite.rollback 在比较文件身份之前调用 _snapshot.open/read，于是 CAS 尚未判定后写就已阻塞。旧 _snapshot/reader 在父提交内容一致，问题既有；3b 新调用使其直接影响新增管理与取消路径。

**实际与期望。** run_session_io 正确等待自己拥有的 worker 收束，但该 worker 没有普通文件约束，遇到特殊源可以永不收束；取消不能完成，reload/open/close 所有权不能释放，设备流还可持续分配。期望对非普通源在读取前给出受控错误，保持拒绝/失败语义与后写保护，而不是把它视为空配置或回退到更宽权限。普通大 regular JSON 当前没有公开设置大小上限；本条不把“大 JSON”本身定为已违反契约，也不臆造现有上限。

**最小修复及验证位置。** 以一个共享读取/快照原语在打开后检查实际 descriptor 的普通文件身份，POSIX 用不会在 FIFO open 阶段阻塞的方式；CAS 不先无限读取一个已经属于后写者的特殊目标。若决定新增普通 settings 大小上限，须先补规格并给出兼容取舍，不能复制项目指令64 KiB上限当作旧约定。主要 settings_store.py；tests/test_settings_store.py 与 tests/test_permission_rules_runtime.py 增加真实 FIFO/设备或受控平台替身、取消 worker 收束与后写不被覆盖的回归，E01 的回滚用例交叉验证。与 E01 原生文件工具/CLI 输入的非普通目标问题共享原则但入口不同，汇总时共享 _snapshot 叶只计本条。

T02-R03 的普通 approve 目录范围已在本批父提交存在，因新契约与新增 approve_rule 共用根因在第1节合并展示，不重复计数。

### 已核查但不按现有证据定级的候选

- B19：当前 safety.py:613–619、631–657 对 POSIX literal/HOME 执行路径用字符串前缀而不是宿主 Path.is_absolute；测试仍有 Windows skip。没有当前实际失败链，不能只引用旧文档称其仍未修。
- B29：sys.platform == darwin 位于 builtin_skill_command_write_error 的 cp 递归尾斜线内容保护，safety.py:361–367，并不在 detect_dangerous_command。本地 cp 的复制语义可能需要该平台区分；没有构造出错误行为，不因存在平台判断自动定级。
- B28：CLI 的 SessionSwitch 外层没有再次传启动参数 permission_mode，但同 ID 会按既有会话 metadata/设置恢复；新 ID/工作区按独立来源解析。没有证据证明同 ID 必然降回默认，因此不把“可能”写成缺陷。
- B25：工作区内直接 shell 写操作无需逐文件确认是已明确的产品设计，不自动收紧。
- 非法 permissions 不能被误判为静默放权：PermissionRulesRuntime.load 的 diagnostics 通过 invocation_rules.error 抵达 invoke_tool_once:167–171，返回 INVALID_PERMISSION_RULES。本轮没有报告这一已拒绝执行的路径为 fail-open。
- D53 已修 CommandHookRuntime._entries 的用户 Hook fallback；D54 已修 set_approved/save_rule 取消叶。只记录未覆盖的调用点，不重复旧修复。

## 4. 验证证据与覆盖

本轮为一次只读审查，没有修改源码/测试，没有本机测试、CI查询或重跑、tree/commit/ref 写入。当前环境 offline，前序进程创建前502不算测试。Git 固定源读取成功和测试源码的覆盖分析只证明审查取材，不能算执行通过。

已读取并核对父会话固化的CI终态metadata blob 67b7460e75dcefafca2d50ed2524bd1b11df1e36：精确05864的运行49076366062为 completed/cancelled，7成功/4条件跳过/1取消。Linux3.10主集17138/524、ACP247/1；Linux3.12主集17141/521、ACP247/1；Ubuntu terminal2238/30、macOS2235/33、Windows focused131通过。Windows terminal job150962610426取消，三次终态日志404、artifact0，最终数量、节点和原因未知。D47/H03允许继续本批审查，不等于整CI、Windows terminal或Windows基线通过。D08真实Office/H04与D10本机参考/H05仍是独立人工遗留；没有启动Claude Code。上述是继承证据，非本审查者执行或查询CI。

覆盖依据：scope blob979128654010ac7de56183582af94873a5e0eb87、历史ledger c1e9ce5719076d1fe63bacb3e6c81c71183af364、T02/shared原始patch archive fb9d564df14d1034ed58fd9df89775ea8719cb83 与 b0add6e28acce23b094bfa5387421a4583e18df1。全批85唯一路径/92历史记录的hunk完整性为准备索引既有机械证据；本分组负责以下40路径的语义审查与接缝核查。

| primary 路径 | 固定源码 blob | 历史差异与当前相关实现/调用方 |
| --- | --- | --- |
| .github/workflows/ci.yml | 9932f0de1ee41034b4ed85d4d03a587eed8544e4 | 已读；T02/shared |
| box_agent/acp/__init__.py | 82f22a53564d253f65f2515be18517f6f00676e9 | 已读；T02/shared |
| box_agent/agent_profiles.py | 9851a91a3a5eae2bba0a723e89deb0ce2517298d | 已读；T02/shared |
| box_agent/cli.py | 6f652bc9226c6fe08e59a02142942fc7ca0e0dab | 已读；T02/shared |
| box_agent/cli_commands.py | 8bed661ffcb2dbc57674e497f7a51e8e8f8ac0f7 | 已读；T02/shared |
| box_agent/cli_permissions.py | 2adb23c82bf69013187bb75d213541bc108d3050 | 已读；T02/shared |
| box_agent/events.py | 0b8cc159a77542f8349a8341ab147d4edc8a5267 | 已读；T02/shared |
| box_agent/permission_rules.py | 4a0ad85b08370e84441072b01a751246f7a71e3c | 已读；T02/shared |
| box_agent/project_approvals.py | 29303e7604e1ffd12f408ec912a546e1451fc1f1 | 已读；T02/shared |
| box_agent/session_assembly.py | d0369069df56b342f3dee79c93e1ff13030f83fe | 已读；T02/shared |
| box_agent/session_control.py | a820e09cd3ce4c04b40f5e3be2a090bcc9f7bb46 | 已读；T02/shared |
| box_agent/terminal_commands.py | 0a17e6347b204431a4bb1bda02fe9631b0046c88 | 已读；T02/shared |
| box_agent/tools/bash_tool.py | bcf008947ffc16f3ab0a67ad86d59e02b6f370dd | 已读；T02/shared |
| box_agent/tools/control_paths.py | 977f6b1c4a3f2ae5d994ac07e1b461b77cfb5c9b | 已读；T02/shared |
| box_agent/tools/jupyter_tool.py | b1c9ab86c609e640b3f2f90ce2ae0164d5e325a2 | 已读；T02/shared |
| box_agent/tools/mcp_tool_search.py | d664d1a7e7669d89ed238c3ec4bf68752a257954 | 已读；T02/shared |
| box_agent/tools/permissions.py | d7a83679da69a6cca0b3b1b071936661adce38ac | 已读；T02/shared |
| box_agent/tools/safety.py | 718b99f5cb7f46a4d6292e36c03657e75f499630 | 已读；T02/shared |
| box_agent/tools/tool_rules.py | d63697fe7503481050fd88a085e0c8f1851ba2f5 | 已读；T02/shared |
| docs/data-model.md | 96c927a07c62adc0cdd4729bbd31832f35b1eb3f | 已读；T02/shared |
| docs/decisions.md | dd5c52efa65125445cc91c02e436e98ca097ed00 | 已读；T02/shared |
| docs/dev-core.md | 644fde9c5b7f1aaa02cd8e52d4917dce1fca7b9c | 已读；T02/shared |
| docs/dev-plan1.md | 8cea578d202daf3c9daf5b02fd871e3386019d1a | 已读；T02/shared |
| docs/interfaces.md | 6fd30c4fa51604e98e57ba05442ec6319adf8a40 | 已读；T02/shared |
| docs/milestones.md | e30e3cd700dc78bff722c3195bc9ed82f067ff72 | 已读；T02/shared |
| docs/review/dev-plan1-supplement-baseline.md | b02a65c051d816628ff0ed82f29f092e2453e799 | 已读；T02/shared |
| docs/ui.md | 619acc17149a6baec1ec317e17ea9a7633f9bdf4 | 已读；T02/shared |
| general_review/ci/changed_scopes.py | 8e9ff89f4f55fcfbe2e740799cda45d34e139eb1 | 已读；T02/shared |
| tests/test_acp_auto_mode.py | 725040e698e3bebf581309e31a8ec8d239a6ffdd | 已读；T02/shared |
| tests/test_cli_headless_tool_rules.py | f04a79452e5974c7182e580c370d78a604b59a2e | 已读；T02/shared |
| tests/test_cli_input_keys.py | 9dd28e151c7fc011bd4818db1b6286a4341a6c0b | 已读；T02/shared |
| tests/test_control_paths.py | 9c0c9c6e1a4fdad79a49920c4f47053621b34259 | 已读；T02/shared |
| tests/test_permission_rules_execution.py | 26f184c98bde53bf5f024232d26d5d08f1120d52 | 已读；T02/shared |
| tests/test_permission_rules_runtime.py | 3848f4665ebd0a964b4e412cafa7eba7f36995d3 | 已读；T02/shared |
| tests/test_plugin_host.py | 4fe1fb9cb57470c1a8fe6aaed27fcebb64a9e24b | 已读；T02/shared |
| tests/test_preflight.py | d4f2e12b42ddefa3d617b149d7faaffcee66d21b | 已读；T02/shared |
| tests/test_project_services.py | a912a96519d32306c6d736271688220adc393230 | 已读；T02/shared |
| tests/test_project_services_process.py | e14c15060b83907abd0002b4e430732ffa080f9c | 已读；T02/shared |
| tests/test_sdk.py | f71ade34235cf3c04b8fad37325f3d49d9334338 | 已读；T02/shared |
| tests/test_tool_rules.py | 2851d2e4012a0ab6da6fd1ddca9cd02fa85f4ffd | 已读；T02/shared |

## 5. 结论

要求修改。本分组6个去重主题：P0 2项、P1 3项、P2 1项；其中2项独立既有问题、R03含既有授权语义与新增保存分支。取消问题待和K01/E01原始报告按三个明确子路径合并，不能据此提前开始修复。全批必须等另外两份完整报告到齐并核对85唯一路径后才给出正式合并报告。修复后按用户要求只用测试与CI验收，不开启第二轮审查。