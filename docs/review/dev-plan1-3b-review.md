# 3b 重新完整审查与集中修复

## 基线与范围

- 审查基线：`0668fc5b3646f990dd368605bb4e0fd6064fa0f9`。本次从零重新审查，未继承原中断会话的结论；该提交相对 `05864da` 只有文档变更。
- 历史归属：`3b726f5`、`f04bbe4` 的全部变更，以及 `714f972` 的 `kernel/loop.py`、`tests/test_project_services.py`。以当前实现和现行契约为准。
- 完整覆盖本批 85 条唯一主责路径：T02/shared 40、K01 24、E01 21，并沿实际 CLI、ACP、SDK、文件工具及子代理调用链交叉读取。大型模块按本批改动及上下游审查，未将其全部既有实现冒称整体审查完成。
- 审查过程只读；全部发现与复现完成后先提交本报告，再集中修复。原有 Windows 完整验证与真实 Office 冒烟缺口分别保留 H03/H04。

## 必须修复

### 3B-R01 · P1 · 取消被回滚冲突替换

位置：`permission_rules.py:154–157`、`command_hooks.py:192–195`、`project_instructions.py:531–540`，共享回执 `project_approvals.py:42–46`。三个消费者的同一根因合并计数。

权限/Hook 批准或指令写入已落盘、候选读取尚未返回时取消；另一合法写者在清理前原子改写文件。CAS 正确保护后写，但上层将原 `CancelledError` 替换为 `SettingsConflictError` 或 `ProjectInstructionConflict`。实际任务 `cancelled=False`，而后写仍保留。D54 已修复存储叶调用及 save_rule，未覆盖这些管理消费者。

修复要求：原取消继续作为控制流，全部清理错误沿 cause/context 可达；仍等待本次 IO 收束并保护后写。普通非取消错误保持既有语义。回归使用真实写入和取消屏障，跨解释器不强求最外层异常 identity。

### 3B-R02 · P1 · 显式重载沿用过期批准

位置：`project_approvals.py:74–87`、`permission_rules.py:95,143`、`command_hooks.py:110,172`；共享 MCP 消费 `project_mcp.py:223,440`。

两个真实批准存储实例指向同一工作区：另一宿主撤销批准后磁盘 `entries=[]`，本宿主显式重载权限、Hook、MCP，三者仍为 `approved=True`。复现未模拟审批，也未执行外部命令或连接。保持会话快照直到显式操作符合设计，但显式重载仍不读当前批准来源违反契约。

修复要求：显式重载在候选准备时严格读取当前批准文件，候选与批准视图一起提交；读取失败或取消零发布。只更新所选组件，其他组件的运行快照保持；list、执行及同 ID 重开不热读。MCP 仅按共享根因修复，不替代后续 3c 审查。

### 3B-R03 · P2 · Hook 指纹冲突缺失机器码

位置：`command_hooks.py:174–182`，ACP 映射 `acp/__init__.py:5315–5330`。列出配置后修改命令，再用旧指纹批准，真实 ACP 分派得到 `code=-32602,data=None`；批准后复核的冲突分支也抛 ValueError。

修复要求：配置版本冲突用共享 `SettingsConflictError`，按既有契约返回 `-32000 / data.code=CONFIGURATION_CONFLICT`；真正非法参数仍为 `-32602`，失败不得部分发布。

### 3B-R04 · P2 · 被屏蔽的旧 Hook 阻断同步输入

位置：`agent.py:1235–1244`，有效解析 `command_hooks.py:75–117`。legacy_user 有 UserPromptSubmit，而新 user 显式 `hooks:{}`；新 Agent 的同步输入仍被拒绝。完成共享服务初始化后实际 entries 为空，相同输入转为成功，证明判断依赖初始化顺序。

修复要求：同步输入复用有效 Hook 来源及批准语义，遵守 D53 的整个用户命名空间后备；实际启用的提交 Hook 仍必须走异步入口。

### 3B-R05 · P1 · Stop 等待期间的新输入被留在队列

位置：`kernel/loop.py:3217–3247`。已批准 Stop 命令等待期间向活动运行注入补充输入，命令 exit 0 后真实循环直接结束。实测 `model_calls=1,queue_pending=1,followup_in_history=false,Done(end_turn)`。

修复要求：前置完成门返回后通过已有队列/本地回复路径再次复核并处理新输入，继续原循环；不得把旧完成候选作为最终结果。保持取消、异常结束与原 Stop 续跑上限。

### 3B-R06 · P2 · 非法导入路径关闭宿主修复入口

位置：`project_instructions.py:320–324`。有效 UTF-8 文件含 `@~box_agent_missing_review_user_93761/rules.md`，不存在的用户导致 expanduser 抛 RuntimeError；refresh、list_sources、真实 Session.open 均失败，无法返回来源诊断。

修复要求：路径展开失败转为父来源、行号、原目标对应的诊断；保留可编辑父文件、正文和 revision，阻止不完整模型请求，允许宿主修复，不能忽略错误。

### 3B-R07 · P2 · 上下文准备重复添加项目指令

位置：`context_input.py:258–266`，对照 `project_instructions.py:572–623`。两条合法字符串 system 消息经直接投影的指令块数为 `[1,0,0]`，再经真实 `DefaultContextEngine.aprepare_request` 变成 `[1,1,0]`，重复内容进入最终请求及 token 预算。

修复要求：请求、预算和压缩投影采用同一单块规则，其他 system 仅清除旧受管块；保留原固定内容、结构化文本、非 system 消息及位置映射，不能在要求等长的同步投影中删除历史条目。

### 3B-R08 · P1 · 同步 SDK 附件未加载局部指令

位置：`agent.py:1226–1257`；正常异步路径 `_prepare_project_input:1124–1128`。同步 add_user_input 接受 src/note.txt 的合法 resource_link，却不加载 src/AGENTS.md；真实首请求缺少规则，异步同输入正常。

修复要求：需要异步项目准备的文件事实应在接受前明确要求异步入口，或完成等价共享准备；不得在活动循环内阻塞执行异步方法。保持已接受输入的幂等性，拒绝时零新增历史，异步首请求包含局部规则。

### 3B-R09 · P1 · 搜索和分段写缺少指令访问接线

位置：`tools/ripgrep_tool.py:614–617,1030–1033`、`tools/staged_file_write_tool.py:293–311,391–403`。

Glob/Grep 对 src 目录/文件授权后成功访问，但未加载 src/AGENTS.md；兼容的 staged_file_write 经 begin、append_text、commit 首次成功写入 src/output.txt，也未交付规则。append_file 的输入源同样漏接。

修复要求：实际目标解析及授权后接共享 instruction_access；搜索只激活明确且已授权的根/文件。分段写提交前执行 for_write 门并保留事务供重试，读入源文件前执行读取激活。保持外部路径、编辑确认、错误及取消语义。

## 建议修复

无独立 P3 项；不加入风格调整或无证据的防御性工作。

## 既有问题

### 3B-E01 · P1 · 会话关闭没有收束输入准备

位置：`agent_session.py:124–134,490–554`；输入接受 `agent.py:1160–1184`。真实 Session 的输入在附件准备 await 暂停时关闭，close 返回 `_closed=True,_preparing_input=True` 且任务未结束；放行后仍向已关闭会话成功追加用户消息。3b 父提交已经存在该遗漏，本次新增异步 Hook/指令步骤扩大触发窗口，归为既有问题。

修复要求：会话明确拥有准备中的输入任务及完成回执，close 先取消/等待并收束该操作，再结束生命周期与资源释放；不能仅检查布尔值，也不能等待外部消费者整个任务而造成重入死锁。

## 验证证据

| 范围 | 已实际执行结果 |
| --- | --- |
| permission_rules_runtime / execution、tool_rules、control_paths | 98 passed，3.23 秒 |
| command_hooks / command_hook_gates | 75 passed，23.17 秒 |
| project_instructions / edits、sub_agent_prompt_projection、相关 project_services（排除其他主责 Hook/permission） | 73 passed / 5 deselected，3.37 秒 |
| 完整 session_prompt_snapshots 与 request_footprint 两模块 | 107 passed，8.26 秒；未重生成快照 |

以上为 Linux / Python 3.12.16 的修复前既有回归；新增问题另以生产服务、真实文件、事件屏障及本地假模型逐项复现，不调用真实模型。现有用例通过不抵消新问题。旧执行树的完整 CI 证据见 dev-plan1 的 3a 记录，Windows 完整作业仍为未通过，真实 Office 冒烟未执行。

## 审查结论

**要求修改**。去重后共 **10 项：P1 × 6、P2 × 4**；其中新引入或整合 9 项，既有 P1 一项。所有主责范围已审完，先推送此报告，再统一修复。修复后的工作仅验证这些改动和必要门禁，不增加第二轮审查。

## 集中修复与验收

报告先行推送：`84e2bafff24ee990bae641007df4bf4f71346a97`。随后按全部发现进行一次集中修复，已推`17b400ff42a9299ec13118dfc487e34f566a4544`（tree `fbf6a0466ca1658b0806427a9ba354a9f8375c3c`），没有追加审查轮次。

| 问题 | 已实施处理与回归 |
| --- | --- |
| 3B-R01 | 权限/Hook 管理及指令写入保持取消控制流，清理冲突沿原因链保留、CAS 不覆盖后写；`test_permission_rules_manage.py`、`test_project_instruction_edits.py` |
| 3B-R02 | `ProjectApprovalStore.refreshed` 准备新的批准视图并统一提交；三组件 reload 消费，失败/取消零发布，其他组件与 rebind 保持；MCP 撤销断连及重批准恢复已验证 |
| 3B-R03 | 两处 Hook 版本冲突使用 SettingsConflictError；ACP 批准前/后冲突均返回 CONFIGURATION_CONFLICT 且不发布 |
| 3B-R04 | 同步 guard 复用实际 Hook 来源与批准解析；legacy 覆盖、项目待批准/已批准及冻结快照回归 |
| 3B-R05 | Stop allow 后处理本地回复、取消与待注入输入；普通队列/管理队列/本地回复三种场景均覆盖 |
| 3B-R06 | 导入展开失败形成父来源诊断；真实会话创建、阻断错误输入、宿主读取/CAS修复后恢复均覆盖 |
| 3B-R07 | 纯投影函数同时服务请求与预算，字符串/结构化 system 均保持一个块，同步空消息位置保留 |
| 3B-R08 | 同步文件资源接受前要求异步准备；拒绝零历史、异步目录规则生效、已接受输入幂等回归 |
| 3B-R09 | Glob/Grep 授权后激活，staged 读取源/提交目标接入门；新规则阻断时保持目标和 chunks，交付后仍经原编辑确认 |
| 3B-E01 | close 取消并等待本次输入准备完成回执，调用者 finally 再 close 不死锁，已落盘事实保留 |

规格同步：D55/D56、interfaces §9/§12–15、data-model §3.2；没有新增公开配置键、RPC 或持久字段，没有改三份固定提示词模板。

| 集中修复验证 | 实际结果 |
| --- | --- |
| 权限/Hook/MCP 四模块（新增 manage、runtime、command_hooks、project_mcp） | 103 passed，24.05 秒 |
| 指令、搜索/分段写、上下文投影相关模块 | 223 passed，11.99 秒 |
| project_services、command_hook_gates、run_lifetime | 72 passed，4.78 秒 |
| compileall / 包构建 | 编译通过；uv build 成功产生 sdist 与 wheel；不等于独立运行时安装或真实 Office 冒烟 |
| 修复提交的 GitHub CI | [49118794497](https://github.com/CareyChi/Box-Agent/actions/runs/49118794497)，精确源17b400f；两版Python主集各仅1项已定位测试调用失败，Linux/macOS终端成功，Windows完整终端待收 |
| 原全量脚本 `bash general_review/ci/test.sh` | 主集 33 failed / 17285 passed / 493 skipped / 53 warnings，878.23 秒，exit 1；候选 tree `2dc7f99b47bd917fe5a3d00097e598dabb499368` 的源码、测试及门禁与17b400f完全相同，差异仅进度文档 |
| 原脚本被主集失败阻断的独立 ACP 段 | 按原范围单独执行：247 passed / 1 skipped，16.11 秒，exit 0 |
| 文件输入调用测试迁移 | `user_input_contract`、`project_services`、`run_lifetime`：93 passed，9.88 秒；失败节点改走异步文件准备入口，原版本/重试断言保持 |

十项审查修复已经完成并立即同步 milestones.md。原全量失败分为：1项仍使用同步文件资源入口的测试调用，5项PPT设计错误响应的额外JSON输出，13项真实Python内核启动失败，14项渲染子进程失败。第一项已保留全部原断言迁移到异步入口并验证。PPT短日志未保存附加行，独立捕获26次子进程返回时5节点通过（10.71秒），预期错误均为单行JSON；没有确认原根因，B32/H08保留到整体审查，不放宽解析或把复跑通过称为修复。后27项的日志显示网络接口/ZeroMQ和渲染控制通道受限，独立最小复现确认 `psutil.net_if_addrs()` 与 AF_UNIX bind 均返回 errno 1，IPv4 loopback bind 成功；不修改环境安全设置或缩减测试。

同源GitHub CI的Python3.10主集为1 failed / 17190 passed / 524 skipped / 2 warnings（763.47秒），Python3.12为1 failed / 17193 passed / 521 skipped / 4 warnings（915.62秒），两者唯一失败均为已迁移的文件输入调用，没有Jupyter/PPT/render失败；Ubuntu terminal 2289通过/30跳过（742.27秒），macOS terminal 2286通过/33跳过（828.11秒）。其他结果在dev-plan1的3b节记录；完整CI尚未通过，Windows与真实Office的证据不互相替代。本次仅修正具体测试调用并补齐记录，没有追加审查轮次。

## 路径覆盖

### T02/shared（40）

| 路径 | 本批已读内容与结论 |
| --- | --- |
| `.github/workflows/ci.yml` | terminal 的规则/控制路径/Hook/指令/服务测试选择及现行 Windows focused 接线；无独立发现 |
| `box_agent/acp/__init__.py` | 项目服务快照的重开/休眠/取消退役继承与清理、五个管理 RPC、错误映射、prompt 空闲门、approve_rule 应答；共享缺陷由 R01/R02 覆盖 |
| `box_agent/agent_profiles.py` | 3b 附加目录指令接线及现行 D54 权限发布边界；不热读权限快照；无独立发现 |
| `box_agent/cli.py` | 移除 CLI 专属规则上下文后的共享 Session 接线、现代/legacy 管理分派、同 ID SessionSwitch；无独立发现 |
| `box_agent/cli_commands.py` | SessionSwitch 快照归属、rules 管理、hooks 子命令与指令文件有界读取；无独立发现 |
| `box_agent/cli_permissions.py` | approve_rule 独立选项、ask 禁用持久授权、现有会话许可；无独立发现 |
| `box_agent/events.py` | PermissionRequestEvent 的四个新增字段与默认值；无独立发现 |
| `box_agent/permission_rules.py` | 全文：解析、来源、快照、管理、保存、上下文绑定；R01/R02 |
| `box_agent/project_approvals.py` | 全文：指纹、记录格式、锁/CAS、取消回执、重绑定；R01/R02 |
| `box_agent/session_assembly.py` | 项目服务准备、新会话/重开、三个审批消费者、通知与清理绑定；R02 跨组件影响 |
| `box_agent/session_control.py` | 宿主变更锁/空闲判定、共享管理、快照与重绑定；无独立发现 |
| `box_agent/terminal_commands.py` | permissions/hooks/memory 的规范命令、别名与帮助来源；无独立发现 |
| `box_agent/tools/bash_tool.py` | host-control 检查在目录豁免前、full 显式例外、一次权限重试的 task 本地状态；无独立发现 |
| `box_agent/tools/control_paths.py` | 全文：宿主路径、真实路径/符号链接、祖先移动删除、shell 与 inline code 复用；无独立发现 |
| `box_agent/tools/jupyter_tool.py` | 3b audit guard 的写入/删除/移动保护及 full 绑定；无独立发现 |
| `box_agent/tools/mcp_tool_search.py` | 动态 MCP、local tool、模型可见性三处 deny 接线；无独立发现 |
| `box_agent/tools/permissions.py` | 文件写保护、目录许可优先级、tool_rule 单次应答与新增 PowerShell 修改分类；无独立发现 |
| `box_agent/tools/safety.py` | `_path_guard` 在直接 shell、重定向、复制/移动/删除、inline code 的调用链与祖先语义；无独立发现 |
| `box_agent/tools/tool_rules.py` | 全文：解析、Bash 子命令、精确/前缀规则、ask/deny 与 allow 不同组合语义、路径与 domain；无独立发现 |
| `docs/data-model.md` | §3.2 的权限/Hook/批准文件真实字段及快照承诺；R02 需同步明确显式刷新语义 |
| `docs/decisions.md` | D30/D31/D32/D33 与后续 D53/D54；R01 未覆盖的同根因管理入口 |
| `docs/dev-core.md` | §1.8、T02、K01/E01 及测试/CI 验收；无独立发现 |
| `docs/dev-plan1.md` | 当前 3b 重开与既有平台缺口、任务分组；不把中断状态视为完整审查 |
| `docs/interfaces.md` | §12 完整权限契约、§13/14 的共同批准/管理/错误边界及新字段；R01/R02 |
| `docs/milestones.md` | 3b 范围及本次状态同步规则；无独立发现 |
| `docs/review/dev-plan1-supplement-baseline.md` | 3b 所携历史 Windows 取证变更；不把历史条件/结果当作本次验证 |
| `docs/ui.md` | §4.8/§5.3/§6.1 的持久选项与管理命令边界，未将 U18 面板计已完成 |
| `general_review/ci/changed_scopes.py` | 3b 新测试路径范围及现行 terminal/focused 选择；无独立发现 |
| `tests/test_acp_auto_mode.py` | f04bbe4 将项目指令断言移到真实请求投影；没有削弱固定模板/来源断言 |
| `tests/test_cli_headless_tool_rules.py` | 全文：ask 覆盖 allow、无头拒绝、实际副作用、plan/目录限制、动态 MCP deny；无独立发现 |
| `tests/test_cli_input_keys.py` | f04bbe4 Esc 驱动同步/时钟与 finally 清理变更，原行为断言保留 |
| `tests/test_control_paths.py` | 全文与执行：三种文件写入、full、shell/PowerShell、符号链接、inline code、Jupyter 祖先；未覆盖的任意原生执行不作 OS 保证 |
| `tests/test_permission_rules_execution.py` | 全文与执行：deny/ask/allow、单调用/取消隔离、approve_rule、ACP/SDK/child；无独立发现 |
| `tests/test_permission_rules_runtime.py` | 全文与执行：pending、审批指纹、snapshot、保存失败/取消、D54 多层冲突；缺少 R01/R02 的管理刷新边界 |
| `tests/test_plugin_host.py` | f04bbe4 HookRunGate 结构/服务字段兼容断言；无独立发现 |
| `tests/test_preflight.py` | 3b 三平台收集/路径选择守卫及现行工作流条件；无独立发现 |
| `tests/test_project_services.py` | 新/同 ID 会话、管理/运行互斥、ACP机器码、有效请求头、父子指令投影；无独立发现 |
| `tests/test_project_services_process.py` | 全文：真实 ACP stdio 两工作区隔离、fingerprint、pending/approve/reload、Hook阻断、stdout纯净与关闭；没有覆盖同工作区双宿主审批刷新 |
| `tests/test_sdk.py` | f04bbe4 SDK session 输入准备接口夹具与真实共享输入调用约定；无独立发现 |
| `tests/test_tool_rules.py` | 全文与执行：解析/组合规则/路径域名/并发及取消；无独立发现 |

### K01（24）

| 路径 | 当前审查内容与结论 |
| --- | --- |
| box_agent/agent_service.py | 新输入统一异步入口、synthetic continuation 不重触发、预接受幂等与 handle 预留；关闭并发归 E01 |
| box_agent/agent_session.py | 服务懒绑定、SessionStart/End、run 配置冻结、close 清理；E01 |
| box_agent/command_hook_process.py | JSON 输入、双输出限额/排空、绝对链期限、spawn/取消/归属收束；无额外确认问题 |
| box_agent/command_hooks.py | 四层来源、D53、批准/撤销/reload、provider 映射、诊断、关闭；R01/R02/R03 |
| box_agent/context_control.py | 手动 PreCompact 在锁外、失败历史不替换、错误传播；无额外确认问题 |
| box_agent/hook_bus.py | 注册归属/冻结、旧 Python Hook 兼容、每链预算、门类型、等待本次命令清理、后置失败保留结果；无额外确认问题 |
| box_agent/kernel/compact_engine.py | 可选 before_compact_async 传递、默认调用兼容；无额外确认问题 |
| box_agent/kernel/context_engine.py | 候选 cut 后单次前置门、阈值/force/资源卸载、阻断不进入 summary/fallback；无额外确认问题 |
| box_agent/kernel/context_types.py | CompactionInput 可选接缝、hook_blocked 与 blocked 对外含义；无额外确认问题 |
| box_agent/kernel/hook_types.py | gate 决策有效值、只读 payload、未改旧种类语义；无额外确认问题 |
| box_agent/kernel/loop.py | 正常完成 gate、预算/取消排除、两次续跑、自动/reactive 压缩传播；R05 |
| box_agent/kernel/ports.py | 新可选 HookRunGatePort/ToolBudgetStatusPort、KernelServices 增量、不扩旧必选端口；无额外确认问题 |
| box_agent/run_control.py | PermissionBroker 选择/取消绑定及 rule 批准调用、共享运行停止；T02 交叉，不重复定级 |
| box_agent/runtime.py | on_invoke 可选新增、真实调用回执、错误/权限链与事件清理；无额外确认问题 |
| box_agent/tools/bash_windows_job.py | 挂起创建、Job 归属后恢复、失败清理、关闭所有权；只读平台路径，Linux 运行含工厂顺序测试 |
| box_agent/tools/engine/engine.py | PreTool 参数改写后重新校验、最终调用回执、实际执行才 PostTool、预算收尾排除；无额外确认问题 |
| box_agent/tools/engine/execution.py | notify_permission 接入、schema/权限后 on_invoke、共享重试与取消；T02 交叉，无额外 Hook 根因 |
| box_agent/tools/sub_agent_tool.py | general 独立 provider/计数、batch 预读前后门及一次调用 stop 阻断、结果持久；无额外确认问题 |
| tests/test_command_hook_gates.py | 逐条阅读现有 gate 场景并执行；缺失 Stop 等待期间输入竞争回归 |
| tests/test_command_hooks.py | 逐条阅读现有配置/进程/审批场景并执行；缺失跨实例 reload 与取消+CAS组合、RPC版本冲突 |
| tests/test_hook_bus.py | 当前完整模块与新增超时后取消用例；原取消/任务释放断言不放宽 |
| tests/test_kernel_compatibility.py | 历史差异与当前公开签名、旧端口/上下文兼容、ACP输出纯净相关场景；无额外确认问题 |
| tests/test_run_api.py | f04 夹具迁移、当前输入/handle/busy/close/取消契约；未覆盖准备中 close |
| tests/test_run_lifetime.py | f04 真实Agent夹具、取消/异常/资源持有回收、Hook drain 回归；未覆盖准备中 close |

### E01（21）

| 路径 | 已核对内容与结果 |
| --- | --- |
| box_agent/acp/project_context.py | 兼容 re-export，移除旧静态读取器，与共享 builder 接线一致 |
| box_agent/agent.py | 同步/异步输入、接受幂等、资源准备、服务初始化、运行 ContextVar；R04 |
| box_agent/composition.py | 3b HookProvider 与 hook_run_gate 注册/冻结改动，向 K01 交叉核对；未发现 E01 独立问题 |
| box_agent/context_input.py | 请求、预算、压缩投影的动态块和历史保全；R03 |
| box_agent/context_resources.py | canonical pinned_paths 判定、卸载候选二次检查；未发现 E01 独立问题 |
| box_agent/project_context.py | 动态标记转义、替换、空源移除；静态 builder 不再重复加载 AGENTS，固定内容未变 |
| box_agent/project_instructions.py | 全加载器、层次/导入/去重/大小限制、原子写/CAS/取消、目录候选发布、请求投影；R01/R02 |
| box_agent/tools/file/read_tool.py | 已授权解析目标后激活，读失败不伪造成功，资源 pin 接线；无额外发现 |
| box_agent/tools/file_tools.py | search_files 与 write/append/edit 的授权后激活、首次写重试和事务保全；跨读引出 R05 的遗漏工具 |
| box_agent/tools/instruction_access.py | 错误诊断与 PROJECT_INSTRUCTIONS_CHANGED 回执，成功只返回 None；无额外发现 |
| box_agent/tools/setup.py | 当前实际文件工具清单及归属，搜索工具用 grep/glob；R05 |
| tests/fixtures/request_footprint.json | f04 历史 165 字节静态块移除及当前实际请求比对；107 项门禁通过 |
| tests/fixtures/session_prompts/acp_code_agent.md | 旧空 AGENTS 说明移除；当前完整快照比对通过 |
| tests/fixtures/session_prompts/acp_code_agent_minimal_tools.md | 相同动态块边界及最小能力；当前完整快照比对通过 |
| tests/fixtures/session_prompts/acp_code_agent_no_file_tools.md | 不提示不存在工具；当前完整快照比对通过 |
| tests/fixtures/session_prompts/cli_code_agent.md | CLI 固定模板与动态块职责；当前完整快照比对通过 |
| tests/fixtures/session_prompts/python_code_agent.md | SDK 固定模板与动态块职责；当前完整快照比对通过 |
| tests/fixtures/session_prompts/sub_agent_from_acp_code_agent.md | 子代理 prompt 所有权与固定模板；当前完整快照比对通过 |
| tests/test_project_instruction_edits.py | 全文件测试和 CAS/取消/编码/大小/别名路径；R01 现有错误取消预期需修 |
| tests/test_project_instructions.py | 全文件来源顺序、八层/64 文件/总大小、alias/cycle、父子刷新和无空开销；缺少 R02/R03 的真实后续调用层证据 |
| tests/test_sub_agent_prompt_projection.py | 全文件父/子固定模板、用户同名标题、主目录规则与请求头一致性；运行通过 |


## D62 并发集中整合记录

本文件此前234行保留`60e3f00d26974c09404a199e722b3b32704f2780`中报告blob `0dca0da415354066a4140c1cd3a066437e61a889`的完整原文，原编号、级别、0668审查基线与已发布验证更新不改。17b的229行版本（blob `608205b7105856086f726f1baf3ec72db86d5f53`）仍在Git历史；现行规范中的229指该历史报告，不是本版前缀统计。本节处理与另一份已完成审查及候选的并发整合，不开展新的正式审查，也不将分支历史里的“重新审查”变成本会话的重复工作。

另一份[05864审查与处理档案](dev-plan1-3b-review-05864da.md)直接保存blob `c7519cd03afc3dd2f7105ef8ab9acbba84fe3fa5`，含原688行与随后22项处理记录，逐字不改；其权限、Hook、指令三分报告分别保持`66314f37f6162a46d0b0328ccd5c237a6f93ad2e`、`aacc673eb43b6e1e52c089d007bd74f848c213fb`、`7f54ea3e3b48e6a5af9f1f520fb89d56a1e8caa0`。相同3B编号只有在注明报告来源后才有含义。

### 编号与根因映射

| 0668中央报告 | 原级别 | 05864档案对应 | 原级别 | 合并归属 |
| --- | --- | --- | --- | --- |
| 3B-R01 取消被回滚冲突替换 | P1 | 3B-R03 权限、Hook、指令管理在取消后遇到回滚冲突时覆盖原取消 | P1 | 同类根因，双方回归/边界保留 |
| 3B-R02 显式重载沿用过期批准 | P1 | 独立保留的显式reload批准刷新 | — | 新增保留根因；D55/D62 |
| 3B-R03 Hook 指纹冲突缺失机器码 | P2 | 3B-R12 有效旧 Hook 指纹冲突丢失 ACP CONFIGURATION_CONFLICT 机器码 | P1 | 同类根因；各自原等级保持，不合写评级 |
| 3B-R04 被屏蔽的旧 Hook 阻断同步输入 | P2 | 3B-R09 fresh 同步 SDK 的 Hook 探测仍解析已被新用户层遮蔽的 legacy 配置 | P2 | 同类根因，双方回归/边界保留 |
| 3B-R05 Stop 等待期间的新输入被留在队列 | P1 | 3B-R06 Stop 等待期间已接受的补充输入被正常收尾丢弃 | P1 | 同类根因，双方回归/边界保留 |
| 3B-R06 非法导入路径关闭宿主修复入口 | P2 | 3B-R17 无法 expanduser 的导入路径破坏初始宿主修复入口 | P2 | 同类根因，双方回归/边界保留 |
| 3B-R07 上下文准备重复添加项目指令 | P2 | 3B-R13 真实 ContextEngine 二次投影重复项目指令块 | P2 | 同类根因，双方回归/边界保留 |
| 3B-R08 同步 SDK 附件未加载局部指令 | P1 | 3B-R14 同步 SDK 接受文件输入却跳过异步局部指令准备 | P1 | 同类根因，双方回归/边界保留 |
| 3B-R09 搜索和分段写缺少指令访问接线 | P1 | 3B-R15 JSONL/邮件/表格/搜索/附件写消费者漏接按访问指令激活 | P1 | 既有消费者缺口扩展，保留staged读源/提交 |
| 3B-E01 会话关闭没有收束输入准备 | P1 | 3B-E03 会话关闭未拥有输入准备，关闭后仍可接纳输入并发布 handle | P1 | 同类根因，双方回归/边界保留 |

按上述原文归并为23类：05864档案22项，加0668报告的显式reload旧批准一类；staged_file_write是已有消费者缺口的扩展。原评级各自保留，尤其0668的R03为P2、05864对应R12为P1，不创造混合评级或额外审查结论。全部23类继续集中处理。

当前决策保留远端D55/D56原ID与原文；05864冻结决策的现行增量同时映射D55→D57、D56→D58、D57→D59、D58→D60、D59→D61。档案中的历史编号不替换；D62协调双方接缝，先行规范manifest `e7b1c9dcb8c26461b17599946c7482be412cbabc`已在源码整合前全文回读。

### a53文档检查点时的整合边界

共同基线d0正常快进经0668、84e2到17b；发布前检查发现新main后，483f冻结候选没有创建tree/commit或更新ref。完整差异证据`0f464645b150261d9d5d7308b7144ad907b3ad40`包含27路径、20交集和7独有路径的全部patch与blob/mode；随后文档发布前main又单父前进到60e3，新增四份文档证据及一个文件输入测试修正；本检查点的执行基线保留60e3全部已发布代码和测试，文档父提交随仅文档增量正常前进并在当前进度记录，既有文档事实均保留。纯文档检查点不改变产品、测试或CI执行内容，合并源码候选已交付，统一验证尚未完成。

显式reload严格新批准视图与本组件候选原子发布；成功refreshed才取得新内存owner，失败/取消零发布。旧ApprovalChange必须在原store锁内先核published_owner，失归属即冲突且零磁盘rollback；仍拥有才既有CAS和finally恢复，核验至收束与同store发布串行，禁止持同锁重入，不新增锁或持久字段。fresh Hook探测复用纯活动来源parser：user/legacy选择不读批准，需判定project/local批准才严格load，已有runtime冻结。双方输入关闭、Stop、位置投影及授权后消费者保留，避免重复激活或提前副作用。

### 验证版本不能互相替代

| 来源 | 已有记录 | 对本次整合的边界 |
| --- | --- | --- |
| 0668/17b中央报告与60e3验收更新 | 定向103、223、72及构建；原全量33失败、文件输入修正93通过、独立ACP247通过/1跳过，以及两版CI各1项已修测试调用失败见前缀原文 | 保留全部失败/跳过及PPT未定位、环境限制边界，只属于已发布分支，不称D62合并源通过 |
| 483f冻结候选 | 最终59定向通过，两个masker72通过/1可选pypdf跳过；另12完整文件393通过/4原生Windows跳过 | receipts `d9c9642f438e2ad939abeef1cabc609038731289`、`469c891a12d1864e77642ed67da11961d10bf7df`，组间不机械相加；只对应原59源测候选 |
| 483f CI候选的本机接线 | 69选择参数实际collect246项、54精确路径触发检查通过 | 两个CI候选未应用于main，收集不是Windows执行；D62整合后重新按最终版本核对必要接线 |
| 17b早期CI快照 | run49118794497，2026-12-13 14:08:32 UTC：6success/5in_progress/3skipped，整体in_progress，无已报告failure/cancelled | 快照blob `fda1e9fced42095f67e9eae38e511683c38d398e`，精确源17b；未取得测试用例数，不作合并候选验收 |
| a53时D62合并源码 | 当时合并候选已交付、统一验证未完成 | 本轮实际整合及验证见文末完成节，旧版本结果保持历史归属 |

受影响现行源码锚点仍待最终合并作者映射；原报告固定锚点不变。H03完整Windows、H04真实Office、H11原工作区/WIP缺口保持，恢复的独立测试副本不等于原工作区恢复。后续源提交观察真实CI并修复具体失败，不追加审查。所有状态以[当前进度](../dev-plan1.md)为准。

## D62 源码集中整合完成

本次在已发布 `6413cd00095a62c2aab530f10464efaf3da0ab54` 上整合原冻结 manifest `483f71aa0ef62901b24af58724ba4507774724e9` 和较新的执行线 checkpoint `4dcbcc6342bab42a634593939cd271485022bbf2`。逐路径候选正文、字节数及 Git blob SHA 均已核对，分别以 d0/17b 的指定基线做三方合并；最终改动34产品、26测试、2CI路径。两份原审查的23类问题完成本轮集中处理，B30/B31及B23后端部分关闭；Windows与真实Office证据仍按既有缺口记录。

Agent/Session六处文本冲突保留3c的输入身份、有效历史幂等、每操作完成信号与共用关闭锁；加入未绑定服务收束及handle发布前关闭检查。Stop、同步文件guard、Grep/Glob激活的机械重复合并为一次原有操作；子代理实际策略、Skill可读性及checkpoint能力上限保持。D62最终请求只删除撤销受管项目块产生的空system，内部等长索引、canonical与原本为空的非受管消息不变，双消息视图及token预算一致。CLI保留3c完整MCP参数解析，项目MCP及60e文件输入测试未被旧候选覆盖。

| 验证范围 | 实际结果 | 集中修复与边界 |
| --- | --- | --- |
| 权限/普通文件IO六模块 | 首轮416通过、5跳过、1失败；修复后safety与shell-path两模块292通过、1跳过 | 原失败是安全拼接引号参数被旧fallback切出伪绝对路径，收紧词起始边界后原断言通过；其余文件未改，不机械相加 |
| Hook/实际执行回执/子代理九模块 | 278通过，33.68秒 | 测试期间产品/测试SHA稳定；包含3c类型、Skill与checkpoint回归 |
| 指令/SDK/会话生命周期十二模块 | 首轮281通过、8失败；修复后受影响三模块48通过 | 修正profile外workspace、旧诊断文字及fake未初始化接受事实三类夹具，289个不同节点均有通过证据；没有宣称修复后整组重跑 |
| CLI/ACP权限协商、命令与控制路径四模块 | 203通过、4原生Windows跳过，13.74秒 | 单次、精确规则与显式session批准按各自边界生效；3c CLI解析保留 |
| ACP生命周期、项目MCP、Session组装与架构四模块 | 首轮80通过、3失败；修正共享TextModel合法tools位置参数后ACP八项全部通过 | 产品和原断言保持；实际八项复跑4.46秒 |
| CI接线与包构建 | preflight测试84通过；锁定依赖检查、compileall、sdist/wheel构建成功 | 构建保留1.0.7版本，未发布发行包；`--skip-tests`构建门不冒充全量测试 |
| Windows focused选择 | 72参数，267项实际收集；30个测试文件触发路径均匹配 | 已合入45个候选节点和3个reload-owner节点；收集不等于原生Windows执行 |

首轮12个失败均已定位并修复：一处实际shell扫描回归，十一处测试夹具接缝；原失败结果保留，没有弱化断言或增加跳过。全部源码及测试只做这一轮集中修复，未开启第二轮审查。3b里程碑立即更新完成并与源码正常推送，后续接4a。最终提交CI仍须按其精确HEAD记录，旧运行和本机结果不替代平台执行。


## D66 候选接续与已定位门禁修复

`98b2f5d50ba06fd419e3acbbf8b0ff27a7996243`先行发布D66与交接，执行源仍为b74。冻结manifest `fa4130fdbdeef981b2ce2c7cb9efb6890d33609a`全文19939字节，Git blob及集合指纹 `f2f5e28e12a2c66d75f8ed52a756b3768ee2507618e4765a1854c67f244e6e52`均实算核对。37产品、29测试中48条与b74相同，18条不同；18个候选均逐一核对SHA与字节数并读取完整差异。以下是已完成审查的候选整合，不新增审查轮次，不把48条对象一致当作新的语义审查。

### 18条差异裁决

| 路径 | 类型 | 裁决与证据 |
|---|---|---|
| `box_agent/agent.py` | keep_b74_newer_3c | 候选 pure guard 与现源等价；其余会删除 3c 已接受输入登记、队列回调、准备归属和关闭锁等。保留 b74。 |
| `box_agent/agent_session.py` | keep_b74_newer_3c | 候选使用旧输入准备字段并删除 Agent 关闭资源接线；b74 已保留每操作 Future 和未绑定服务 fallback，同时完成 3c 生命周期。保留 b74。 |
| `box_agent/cli_commands.py` | keep_b74_newer_3c | 候选会恢复旧 split/regex MCP 解析并删除 3c JSON-aware 完整参数验证。保留 b74。 |
| `box_agent/context_input.py` | necessary_candidate_product_increment | 仅移植 _read_reference 的最终请求预算投影，复用 b74 _project_request_history；其余原位置映射、canonical 和请求投影保留。 |
| `box_agent/kernel/loop.py` | equivalent_formatting | 仅空行和 fire_step_end 调用排版变化。保留 b74。 |
| `box_agent/project_instructions.py` | equivalent_diagnostic_wording | 仅 Cannot expand / Cannot resolve imported instruction path 的消息文字变化，错误码、来源、行号和行为不变。保留与当前测试一致的 b74。 |
| `box_agent/project_mcp.py` | current_source_integration_fix_not_candidate_replacement | 旧候选撤销 3c on_dispatch 实际发送分类、连接级资源脱敏和原取消保护，不可覆盖。另在 b74 当前 manage 依 D58/D66 最小补齐退出取消 except 后 rollback 与完整诊断链连接。 |
| `box_agent/session_assembly.py` | keep_b74_newer_3c | 候选读取 Session 上不存在的直接 auto_compact/compact_threshold 属性；b74 已从真实 context_policy 映射构建子类型策略。保留 b74。 |
| `box_agent/tools/safety.py` | necessary_candidate_product_increment | b74 单行 slash 边界修正会遗漏已审候选附着选项 -I/outside/include 的 secondary fallback；既有四参数对照 b74 1F/3P，候选 4P。整合精确 e933f836 实现，仅遮蔽已解析且许可的简单文件命令完整词，保留语言/选项 fallback。 |
| `box_agent/tools/sub_agent_tool.py` | keep_b74_newer_3c | 候选仅检查继承 invocation 对 checkpoint 的许可，并以工具名判断 skill 可读；会删除 b74 类型/请求 checkpoint 上限、真实技能读取能力检查及最终 child_tools 快照约束。保留 3c 全部实现。 |
| `tests/test_context_input.py` | necessary_candidate_test_increment | 只摘取两条 seq=[11,12,14] 断言，保留 b74 string/list 空 system、metadata、canonical 全部回归；添加两参数真实 Skill 读取预算回归。 |
| `tests/test_project_instruction_review.py` | test_wording_only_keep_current_pair | 仅配合候选旧错误文字的 regex 变化；当前产品/测试已一致，不单边移植。 |
| `tests/test_project_mcp.py` | current_source_integration_regression_not_candidate_replacement | 候选只删除 b74 3c 的 13 参数回归及其导入；完整保留。另追加 8 参数 D58 双链/owner/CAS/普通错误回归，未删除原线程取消用例。 |
| `tests/test_project_services.py` | candidate_test_only_increment | 移植项目/本地参数化、严格批准读取观察、活动命名空间选择、无关 Hook 与批准读取失败的测试增量；保留现有产品行为。root 确认已应用且包含在 82P 集成组。 |
| `tests/test_run_api.py` | keep_b74_3c_fixture | 候选只删除 fake _accepted_inputs 初始化，会破坏已修 3c fixture。保留 b74。 |
| `tests/test_run_lifetime.py` | keep_b74_3c_fixture | 候选断言采用旧 _input_prepare_* 私有名；b74 已对应 3c _input_preparation_*，行为断言不减少。保留 b74。 |
| `tests/test_safety.py` | necessary_candidate_test_increment | 移植既有四参数 secondary-language/option 断言，直接证明 option_path 旧失败与候选修复；原全部测试和 skip 保留。 |
| `tests/test_sdk.py` | keep_b74_3c_fixture | profile 局部变量提取等价，删除 fake _accepted_inputs 会破坏 3c；保留已处合法 profile/workspace 的现测试及所有授权断言。 |


### 当前源修复

实际接续四处产品接缝：Skill读取预算复用最终请求投影；安全扫描仅遮蔽已验证的完整文件参数，仍识别附着选项与二级语言里的外部路径；MCP取消退出原except后执行既有rollback，再连接原取消与清理的全部cause/context；Bash在没有absolute扫描结果但已有真实relative解析结果时继续逐路径检查权限，保留系统根噪声与不可验证拒绝。后者的变量解析不授予权限，运行时文件写入仍拒绝，读操作仍按实际scope批准。

安全候选的四条既有参数对b74为1失败/3通过，漏判的是`-I/outside/include`；同参数对精确候选为4通过。MCP新增八参数先在原执行源得到3失败/5通过，失败的三个后写取消分支会丢失原context；修复保留取消对象、两支完整诊断、磁盘后写、live owner、CAS及普通错误语义，不新增Task。Windows原focused失败仅因测试把所有外部路径拒绝都假设为无批准请求：现在硬拒绝分支明确固定不可升级决策，另用真实home内外部路径检验完整升级请求；全部保留零进程、零执行回执和私有标记不序列化断言。

b74原全量结束前没有修改执行源码或测试，终态时工作树为空。之后正常快进两份98b文档并应用修复，没有丢弃并发文档，也没有用旧候选覆盖3c。

### b74完整门禁原结果与分类

原命令为`bash general_review/ci/test.sh`，仅增加仓库外PPT stderr观测插件；主集67失败、17620通过、501跳过、51警告，890.27秒，exit 1。日志SHA-256为`877ba00a6195242be9b612a02f516b66fb0f128e1fcb3edf18fd4cfe7600abb2`，67条失败栈全部保留。脚本遇主集失败退出，原脚本后续ACP段未执行；下方独立ACP回归另列。

| 数量 | 失败范围 | 已确认原因与处理 |
| --- | --- | --- |
| 18 | PPT design_plan 5、design_recovery 13 | 每条失败均关联同nodeid的原始JSON+颜色warning，严格解析报Extra data；按下节修复测试环境污染。 |
| 12 | Windows基线观察器自身测试 | root为取证设置的PYTEST_PLUGINS被隔离子pytest继承，但子环境重建PYTHONPATH后无法导入仓库外捕获模块。属于本次观测接线干扰；无捕获插件运行原完整模块27通过，产品及观察器源码不改。 |
| 27 | 13内核启动、14渲染生命周期 | H07宿主能力限制；内核stderr含ip_resolver EPERM，渲染控制通道失败及其未产生日志/产物后果保留。两版同源Linux CI没有这些失败，未修改安全设置或增加skip。 |
| 4 | managed_soffice权限 | Bash在已得到带读写角色的relative路径后仍提前报不可验证，未进入原权限检查。修复此接缝，保留运行时写入拒绝与外部读取审批，四原节点通过。 |
| 2 | 文件变更回执 | FIFO旧测试期待替换，现行D58要求拒绝特殊目标；改为限时拒绝、保留原inode/设备/模式及FIFO空内容。Append旧测试在已不用的Path.read_bytes处注入P，实际未执行；移到真实前像读取后，仍严格得到APX且不认领外部字节，并断言注入恰好一次。产品文件工具未改。 |
| 2 | ACP请求所有权 | 旧测试要求两个独立调用共用prompt与批准。按D57验证取消旧RPC释放其future，下一调用使用独立RPC；同时保留仅本次不留目录grant、显式session留grant、取消后无pending。 |
| 1 | 子代理预算 | 旧测试把未完成的取消当作确认执行。按D60检查真实进入一次，普通异常确认一次，取消归还未确认额度；原取消与scope清理断言保留。 |
| 1 | 真实CLI拒绝保存 | D58现行普通文件检查文字已变，旧PTY仍等待Is a directory。使用实际regular-file拒绝文字，并检验目录保留、会话权限不变、可继续对话和重开。 |

### B32已定位并修复

当前Node为v24.24.0。`tests/test_acp_session_storage.py`中的真实`InProcessKernelManager.start_kernel()`调用ipykernel的`ZMQInteractiveShell.init_environment`，向pytest进程写入FORCE_COLOR等六键；关闭kernel后不恢复。继承的NO_COLOR=1与FORCE_COLOR=1让Node在已输出的错误JSON后追加自身warning。只执行JSON输出的最小Node程序也能复现，原脚本并未生成第二个JSON对象。

最终观测文件共234条子进程返回，219条含颜色warning，涉及59个节点；这些不等于失败数量。实际18个失败均找到同nodeid、非零退出及JSON+warning原文，18条pytest栈均为Extra data。修复仅在该真实kernel测试登记并恢复TERM、CLICOLOR、FORCE_COLOR、CLICOLOR_FORCE、PAGER、GIT_PAGER六键的原值和存在性；NO_COLOR不动，不全量回滚环境，不屏蔽warning，不改vendor或JSON断言。正常产品factory只创建隔离的JupyterKernelSession；保留InProcess类的直接调用不因此宣称也已隔离。

同一pytest进程依次运行候选真实kernel节点和两PPT模块，没有xdist：58通过、3跳过、1警告，114.80秒，exit 0；另有真实kernel→Node探针证明六键及NO_COLOR恢复，错误响应整个stderr可严格解析。退出时原IPython SQLite只读atexit traceback保留，未改变退出码。应用到仓库的fixture与已验证候选逐字节一致。B32从未修复缺陷表移除，H08保留历史证据并注明本次关闭。

### 集中修复的验证

| 范围 | 实际结果 | 边界 |
| --- | --- | --- |
| native权限、安全、shell路径、MCP、managed_soffice五完整模块及六Bash节点 | 初次365通过/1跳过/4失败；修复Bash后571通过/1跳过，9.07秒 | 16个依赖SHA前后相同；四个原managed失败和MCP八参数均通过。 |
| ACP请求、预算、context_input、project_services、真实CLI拒绝节点 | 82通过、1警告，13.92秒 | 包含D66预算和pure guard候选增量，CLI原进程场景通过。 |
| 文件回执与文件大小门 | 88通过、1取消选择，12.94秒 | 唯一未选为原全量已停在H07内核启动的nested[True]；源文件未加skip，其他参数正常执行。六个依赖SHA前后相同。 |
| 原Windows观察器模块，无捕获插件 | 27通过，19.23秒 | 解除root取证插件的子pytest导入干扰，不修改门禁实现。 |
| 独立ACP离线集 | 247通过、1跳过，14.63秒 | 真实离线假服务，不调用模型；原full脚本未到此段，两者分开记录。 |
| B32顺序污染回归 | 58通过、3跳过，114.80秒 | 来源与上节一致，不重复计数。 |

各版本、范围和重叠组不相加为全量通过。CI新增节点接线与本次构建结果在当前进度记录；后续精确源CI尚须取得实际结果。

### 原b74 CI证据

[run49125442980](https://github.com/CareyChi/Box-Agent/actions/runs/49125442980)两个Linux主集均失败：Python3.10为9失败/17551通过/532跳过/2警告（737.89秒），Python3.12为9失败/17554通过/529跳过/3警告（789.74秒）；九个节点一致，都是上表managed_soffice四项、文件回执两项、ACP两项和预算一项，脚本后续ACP段均未执行。Ubuntu terminal为3失败/2463通过/34跳过/44警告（637.23秒），macOS为3失败/2460通过/37跳过/44警告（871.29秒），共同失败是CLI旧文字及文件回执两项。Windows focused为1失败/266通过/1警告（124.91秒）；此原始失败不改写为本次源码已经原生通过。Windows terminal在2026-12-13 15:27:40 UTC仍运行，未预填终态。

上述修复属于既有3b/3c审查的集中整合与已定位验收修正。两批里程碑保持完成；4a完整审查尚未完成，依§1.8在新执行源门禁通过后接续。

### dda75e 原生 Windows 夹具前提

[CI49128402724](https://github.com/CareyChi/Box-Agent/actions/runs/49128402724)绑定`dda75e044e96e2f9fb8b2930ddd7f09a143104b6`。Windows Server 2022 / Python3.12.10的focused job151127228243实际为1失败/286通过/6跳过/1警告（106.66秒）。唯一失败是`test_bash_native_path_refusal_has_no_receipt_or_process[unverifiable]`：日志中的原路径为`/`，absolute提取为空，权限引擎解析成D盘根后返回具体scope拒绝，未到测试期待的“无可验证路径”分类。此前的零进程、零执行回执断言通过。原日志42895字节、SHA-256 `f9874e063623ffd7eec997841714bda5d8aa607c1ab6fa828c335140080d2483`；完整relative字典未记录，Linux PureWindowsPath诊断没有被写成原生中间值事实。

修复仅在该参数内固定absolute与relative提取结果为空，使前提与断言一致；真实Bash拒绝门仍执行，原错误、零请求/进程/回执及私有标记不序列化断言全部保留。没有新增产品盘符特判，没有修改路径权限边界、CI选择器、skip或时限。最终测试blob`2b62092937d37fbeca0d192580aef31192cbd192`，native整个模块及两个managed_soffice函数六参数37通过（1.81秒），8个依赖SHA稳定，diff-check通过。产品Bash、permissions、safety与dda75e逐字节相同；此Linux回归不宣称Windows已通过。

dda75e后续两版Linux完整脚本均成功：Python3.10主集17595通过/532跳过/2警告（827.02秒），独立ACP247通过/1跳过（10.29秒）；Python3.12主集17598通过/529跳过/3警告（871.98秒），独立ACP247通过/1跳过（10.98秒）。Ubuntu terminal2484通过/34跳过/44警告（757.83秒），macOS2481通过/37跳过/44警告（873.28秒）。完整日志已取得，四个作业checkout SHA一致。原九个Linux失败和三个Ubuntu/macOS失败在此源实际消除，不能据此把Windows focused的原失败改写为通过。

收齐上述终态后，最小测试修正及文档正常推送`0cd5cb7930fb6371d26cdf808f7a7c90e33e3464`；对应[CI49130671055](https://github.com/CareyChi/Box-Agent/actions/runs/49130671055)另行验收。此提交的全部产品文件与dda75e相同，只有一个测试文件及两份文档变化；没有增加审查轮次。

## D67与dda来源的同轮接续

以上完整前缀来自`5da1aab595e7bf904b808f9f7b798a67c19eb5c4`，包含dda的全部原发现、分级、固定锚点、D66逐路径裁决、B32定位关闭、分组验证，以及0cd追加的原生夹具前提/37项验证和5da追加的dda完整终态。该版本表中“取消归还未确认额度”保留为来源历史，本轮按源码实施前已确定的D67纠正：结果确认与delegated硬额度分离；进入真实tool.invoke后的取消或耐久错误仍零确认并传播原异常，但不退款已用额度。调用前取消或明确typed前置拒绝才释放未执行预留。既有23类与3c十五项不变，不新增审查轮次。

本会话以98b执行树制作的24路径候选`1c1755915f16a4c6d207fd5d7e7510c9066d9e28`因main已前进dda而未发布，未建立tree/commit/ref。完整22条并发增量见`2c999347a460ca8729ab4c64ac968d98c1476cf8`；远端全部独有内容保持，五个相同源码/测试blob直接继承。Bash候选与dda只差一处`not any`/`all`的等价谓词，唯一替换后全文相同，保留dda的`c6e86061ead2961e588b26cd62a667a82f400805`；收据`286b0ad48afc78c9a2f0b6616f0333189ca469de`为文本证明，不称新head执行通过。

| 当前接续 | 处理与边界 |
| --- | --- |
| D67硬额度与D60结果确认 | 保留已进入与未进入两边的真实invoke次数、原取消/耐久异常、零确认和额度断言；不把已消耗硬额度当作结果回执补偿 |
| child checkpoint前置拒绝 | 保留3c类型/请求/调用能力上限；只在尚未实际执行的能力拒绝上加既有私有拒绝标记，实际执行失败仍确认一次 |
| 测试正常合并 | ACP保留published独立串行RPC函数及reply_session参数，加入过期回复和本次批准不留grant断言；MCP/Context双方已发布回归保留；文件回执沿dda的更强FIFO身份与append注入断言；CLI采用dda现行诊断 |
| 已发布验证与候选验证 | dda的571/82/88、独立ACP及B32顺序验证仍只绑定该来源。未发布十六路径指纹`d70fe277e6808cdb6fd65f37d005550327fa8ffa5120834e912463985e647e27`上的同一次16项通过见`5da1fd0677af69bd808924af559a22db8751e4aa`；86参数302项收集见`e9623689ec452f83967fad43444b50e785a8c0fb`，均不外推新合并源 |
| H07未通过 | 本会话六文件333通过/1失败/1警告（exit1），唯一未改nested SDK writer[True]停在localinterfaces/ZeroMQ EPERM的内核ready阶段，未执行SDK写操作。原测试与失败保留，不加skip、不以其他组通过代替 |

一次精确dda push查询与新Windows focused日志已冻结于`dde78df53ccaea686682956ca6f5be11dd0e2a5f`：run49128402724、job151127228243为1失败/286通过/6跳过/1警告，106.66秒、exit1。唯一失败是native权限夹具的`unverifiable`参数用`cd / && pwd`，Windows已解析为当前驱动器根并作硬拒绝，故与“Cannot verify”预期不一致；原`permission`参数此次未失败。15:49:14 UTC快照为8成功/1失败/5在途/2跳过，两Linux和完整terminal未给最终结果。该具体失败交本轮测试作者处理，不用降低拒绝/零回执/零进程保证替代验证。

0cd接续前冻结候选实际剩余两产品、七测试；必要选择在该候选上一次35通过、exit0、2既有警告（forkpty、InProcessKernel localinterfaces EPERM），pytest15.57秒。该版native按实际cwd/drive-root与POSIX区分拒绝类型，Linux七参数通过；0cd新发布的空提取unverifiable前提完整保留，后续用独立drive-root第八参数保留真实平台拒绝覆盖，零回执/零进程不减。原生Windows仍待CI。两CI保留published选择与门禁，旧预算函数改用D67的真实entered函数，ACP复用published串行独立请求函数；最终90参数实际收集320项、67逐路径触发全通过，exit0、零收集跳过，pytest8.37秒/墙钟10.105秒。20项绑定内容前后不变；不是整CI或Windows执行通过。普通提交的精确CI随后登记于[进度](../dev-plan1.md)。原3b/3c审查不重做；4a仅保留dda所述未完成部分阅读，在同源门禁后接续唯一完整一轮。

0cd接续前相对dda的11条执行/CI候选与同源验证摘要见`7e1f8d529c7849451acef766b6c0261b995f1a75`；两产品、七测试、两CI的必要35项及90参数320项收集不改写以上已发布版本结果。

### 0cd单文件夹具增量的保全

最终推送前发现0cd只追加native不可验证前提及两文档，以上新发布原文全部保留。最终候选`0a3470dd37b0f31f44897d9592ed51f61e1b38fb`保留空提取的unverifiable分支，新增独立drive-root第八参数承接真实平台拒绝，原home-escalation及所有零副作用断言不减。唯一两个变动参数实际2通过、零警告（1.80秒）；原90选择重新收集321项，exit0、零收集跳过，67声明触发全通过。其余产品、测试候选与CI原文不变；不将先前35项/320收集或0cd原37项相加为新组通过，原生Windows和整CI仍待本次精确源结果。

0cd唯一测试接续与实际2项、90参数321项收集/67触发的精确证据为`26730b05191983fd7e08a638190d123101b510a6`；仅替换原11清单中的native候选，其余十份执行/CI候选不变。

该唯一增量的完整逐case与接线收据为`6f7bb7450c73cdb8f21d8b119fd80bfc0feb04b2`，原35项完整收据`a4bc05b50bb136922a4a76c026909ef18211d563`继续绑定其先前版本。

### b824已发布源码的接续验证

上述增量已发布`b824e6034e8123b2f5ee32570ca75cdbca46d3c2`。接续核对其相对5da的两处产品、七测试及两CI差异，没有发现需追加修复的整合冲突。D67的两种控制异常保留已用硬额度及原异常、零结果确认；调用前取消和typed拒绝仍释放未执行预留。child前置标记只用于能力拒绝，真实预取失败继续确认一次；3c合法检查点及恢复时能力重验保持。

实际变动、相关旧回归及preflight同一次执行115通过（8.41秒）；权限、ACP请求状态、MCP及输入投影的必要12参数另一次执行12通过（3.81秒）。各自记录的12/13个依赖SHA未变；115项执行期间HEAD由b824正常前进efa1，但仅两份文档不同，执行源码和测试字节保持。

当前90个Windows focused选择器实际收集321项，无重复；37个被选测试文件均可单独触发对应作业，原平台、15分钟限制及其他步骤保持。[CI49131488693](https://github.com/CareyChi/Box-Agent/actions/runs/49131488693)的原生Windows job151135516237随后真实success：315通过/6跳过/1警告（103.83秒），完整日志核实checkout为b824。其余完整门禁在当前进度登记。
