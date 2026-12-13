# 阶段二 3b：K01 命令 Hook 与生命周期只读审查原始报告

审查者：review_3b_hooks。整批主审：review_3b_permissions。此报告供整批汇总去重；审查者未参与本批实现。

固定源码：05864da00d69a5a8dd30e0908d099ac55aeb4efe（下文 H）。历史归因基线：5bc130b5b0a956701c2a4fe36b1f1383e8c725af。审查范围来自 scope blob 979128654010ac7de56183582af94873a5e0eb87 的 K01 精确集合：24 个 primary 路径、25 条历史 commit-path 补丁。历史补丁归档为 a7b7a72ef0ef9e8d07027f58fcfe43751e524700；涉及 3b726f5852b9a90d79927031044d4472cc1b4dbb、f04bbe410927e6150163dda711d1559495032673、714f97271f67b2dbb6e3cdac586a2b5091d3ea3b。已阅读全部 25 条补丁正文；当前代码另按下方覆盖表逐段审查。元数据数量没有被当作源码阅读证据。

这是一次完整只读审查，未修复源码、未执行测试/编译、未创建 tree/commit/ref、未查询或触发 CI。只持久化本报告 blob。后续修复由主会话在三组报告完成后集中安排，不在本组审查中分段修复或复审。

## 必须修复

新增、暴露或整合问题共 8 条：P1 5 条、P2 3 条。K01-R01 与 T02 管理服务是同一根因，整批汇总只计一次。另有既有 P1 一条，列在“既有问题”。没有确认 P0。

### K01-R01 · P1 · 管理批准后的取消被 CAS 回滚冲突替换

归因：3b 管理事务引入；当前 D54 已修共享叶调用，但未覆盖叶调用成功返回后的外层管理事务。跨 T02/K01，由整批主审合并同根问题。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/command_hooks.py:179–191。同形位置：H:box_agent/permission_rules.py:148–157。

实际链：

1. 宿主通过 session_control.py:52–64 的空闲配置门调用 approve/revoke。
2. command_hooks.py:179 的 set_approved 已成功写入并返回 ApprovalChange。
3. 第 180 行再次在线程池读取候选配置；此 await 中收到取消。run_session_io 在 session_log.py:54–87 结清 worker 后传播 CancelledError。
4. 同期另一个合法写者更新批准文件，使原 SettingsWrite 不再拥有该文件版本。
5. except BaseException 在 command_hooks.py:188–191 直接 await change.rollback；project_approvals.py:42–46 调用 settings_store.py:124–132，CAS 正确保护后写并抛 SettingsConflictError。此新错误替换外层取消，调用方观察为配置冲突/失败，而不是取消。

期望：后写仍受 CAS 保护，未发布的会话快照保持旧代；原取消必须作为主异常，回滚冲突保存在 cause/context 诊断链。不能把取消解释为普通配置错误。D54 的 set_approved/save_rule 叶保护不覆盖上述“叶已返回、外层候选复核被取消”窗口。

最小修复：让两处 manage 的回滚使用同一取消保留规则，结清回滚后重新传播原取消，同时保留已有 cause 与新增清理错误。不要删除 CAS、覆盖后写或仅把清理错误吞掉。

最小验证：分别对 hooks/permissions 在 set_approved 返回后、第二次候选读取中取消；令另一写者在回滚前替换批准文件，含相同字节但不同文件身份的情况。断言最终仍是取消、后写保留、原会话 snapshot 未发布、冲突可在异常链检索。Python 3.10 Task 可能用外层 CancelledError 包装原取消，不能据此错误要求最外层对象 identity 相同。当前 test_command_hooks.py:222–255 覆盖普通取消回滚，未覆盖后写 CAS 冲突。

### K01-R02 · P1 · Stop 命令等待期间已接收的补充输入在正常结束时被丢弃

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

### K01-R03 · P1 · on_invoke 在原生前置门之前触发，batch_files 为拒绝的读取发出 PostToolUse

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

### K01-R04 · P1 · Notification 丢失运行与子代理身份，直接分发事件的空 runId 规则也未对齐

归因：3b 新事件接线与公开 stdin 契约不一致。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/session_assembly.py:583–585；H:box_agent/agent.py:1044–1046。下游：command_hooks.py:198–210、234–251；execution.py:523–526。

触发场景：CLI/ACP/SDK 的一个活跃运行产生原生权限请求，或两个继承父协商器的 child 同时产生权限请求；配置 Notification 命令读取 JSON stdin。

实际行为：notify_permission 仅传 event/payload，未传 run_id。dispatch 默认 run_id=""，而且其签名不能转交 parentToolCallId/subAgentId；_execute 因而总是把这些 Notification 写成空 runId、无子代理身份。PermissionRuleEvents:231–239 只绑定规则和指令；不会补上这些字段。真实 child 协商器由 agent.py:1635–1645 继承，SubAgentTool:382–384、1025–1044 使用；只有通过 CommandHookProvider 的普通子 Hook 才在 command_hooks.py:325–327 携带 child 身份。Notification 在 PermissionBroker 增补请求 run_id 之前派发，不能依赖稍后的协商器修补已发出的 stdin。

同一契约不一致还包括 agent.py:1135 的 UserPromptSubmit 和 context_control.py:187–188 的手动 PreCompact：均使用空 runId。interfaces.md:590 当前只允许“会话事件”为空。输入接受和手动宿主操作可能本来没有活跃 Run，这部分应明确产品契约，不能制造一个虚假运行 ID 来掩盖空值。

期望：处于真实运行中的 Notification 能关联该运行及具体 child；无运行的输入/手动操作使用明确规定的事件身份，公开文档和数据一致。并行权限通知不能只靠父 sessionId 猜测来源。

最小修复：在运行/调用上下文绑定 Notification 所需的真实 run 和 parent/child 标识，并让直接 dispatch 传递该上下文；对输入接受、手动压缩先明确是否允许空 Run 及如何关联 inputId/宿主操作，再同步接口。不得从全局可变“当前 child”猜身份。

最小验证：两个并行 child 和父调用产生权限通知，逐条对照各自 PreToolUse/SubagentStop 身份；CLI/ACP/SDK 主运行均覆盖。分别验证 idle PromptSubmit/manual PreCompact 的最终约定以及 SessionStart/End 可空语义。

### K01-R05 · P2 · 同步 SDK 输入的 Hook 探测仍读取被 D53 屏蔽的旧用户命名空间

归因：3b Agent 同步桥接引入；与 3a D53 fallback 修复整合遗漏。中央 _entries 的已修 fallback 不重复报为缺陷。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/agent.py:1235–1244。对照：command_hooks.py:79–86、settings_store.py:58–62。

触发场景：新用户 settings.json 明确包含 hooks:{}；旧 config/cli-settings.json 保留一个合法 UserPromptSubmit 命令。创建尚未异步初始化 project services 的直接 SDK Agent，调用同步 add_user_message/add_user_input。

实际：第 1241–1242 行对四个原始层分别 .get 并 any，旧命名空间仍触发 needs_async，拒绝本来没有活动 Prompt Hook 的普通同步输入。若被覆盖的旧 hooks 是 null，则这里对 None 调 .get 产生 AttributeError。中央 _entries 已正确规定“新用户原始文件有 hooks 键就完全跳过 legacy_user”；同一 Agent 先异步初始化后，1237–1238 使用 snapshot 的分支又不会发生该错误。

期望：同步与异步入口使用同一活动命名空间判定；显式空新用户 hooks 遮蔽旧 hooks，未选中的非法旧命名空间不参与解析。真正活动的 Prompt Hook 仍要求异步输入，非法活动配置仍报错。

最小修复：复用来源选择/配置解析的公共纯逻辑，不在同步入口另实现四层 any 判定，也不通过吞掉非法值解决。避免为了这次探测执行任何命令 Hook。

最小验证：fresh Agent 同步入口的旧 Hook+新 hooks:{}、被覆盖旧 hooks:null、新用户未声明 hooks 的真实 fallback、非法活动新用户 hooks；与已初始化入口结果一致。不得只新增 _entries 单元测试。

### K01-R06 · P2 · ACP 从持久日志恢复会话时 SessionStart 被标记为 startup

归因：3b SessionStart 接线引入。与 ACP 同 ID 失败丢 snapshot 是独立问题；后者由 T02 主审报告。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/acp/__init__.py:3088–3100。相关：3020–3025；session_context.py:29；session_assembly.py:556、604–605。

触发场景：新的 ACP 服务进程加载一个存在的持久会话，尚无内存 project_service_snapshot；配置 SessionStart 命令根据 reason 区分新会话初始化和恢复。

实际：ACP 的 open_log 返回 resumed=True，已经进入恢复流程；创建 SessionOptions 却没有传递恢复事实。resume_session_log 默认 False，prepare_project_services 的非继承分支因此把 reason 设为 startup。CLI 在 cli.py:2569 正确传入了 session_open.resumed，所以两侧事件语义不一致。

期望：真实新开为 startup，磁盘恢复为 resume，同 ID 运行时重配置为 reconfigure。恢复不应再次执行仅用于新会话的 Hook 初始化逻辑。

最小修复：将已经确定的生命周期原因传递给共享 SessionStart 装配。注意 resume_session_log 同时控制 session_assembly.py:193–208 的 Skill/日志恢复；ACP 已有恢复工作，不能为了修 reason 盲目导致双重 prepare_resume_projection。采用与现有恢复所有权相容的输入并同步契约。

最小验证：通过真实 ACP load/恢复入口读取现有日志，捕获一个且仅一个 reason=resume 的 SessionStart；分别保留新会话 startup、同 ID reconfigure 以及原日志/Skill 恢复次数。主审已交叉核实没有其他路径恢复该 flag。

### K01-R07 · P2 · PreCompact 的通用异常转换吞掉持久化失败控制信号

归因：3b 新 before_compact_async 的异常适配。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/kernel/context_engine.py:1522–1537。上游：kernel/loop.py:1350–1354；hook_bus.py:324–334。

触发场景：已注册的 before_compact Hook 在真实压缩候选门中做持久化审计，SessionLog 写入失败抛 SessionLogDurabilityError；同样可从公开 CompactionInput.before_compact_async 传入一个发生该持久化错误的回调。阈值与合法候选满足，故实际抵达该 await。

实际链：HookBus 明确把 SessionLogDurabilityError 作为宿主控制信号传播；_maybe_summarize 却用 except Exception 转成普通 BeforeCompactDecision(False,...HOOK_EXECUTION_FAILED)。后续返回 hook_blocked，主循环在 1900–1915 只发 context_length 类错误；手动入口变成普通 RuntimeError。对于已正常完成、已观察到异常的 handler，HookBus._task_finished:235–242 不登记 late error，因此不能指望关闭时补抛原异常。

期望：持久化不可用的控制信号保持类型、异常对象/链和原错误处理路径，普通 Hook 启动/返回错误才转换为门禁失败。仍不得在失败后摘要、降级或发送原请求。

最小修复：在一般异常转换之前单独透传 SessionLogDurabilityError（取消本来就不在 Exception 中）。保留正常错误到 HOOK_EXECUTION_FAILED 的映射，不扩大其他 catch 行为。

最小验证：经过实际 HookBus.before_compact→DefaultCompactEngine 的持久化失败，确认原信号传播、无摘要请求/压缩提交/fallback；普通 ValueError 仍成为 hook_blocked。现有 HookBus 测试检查了 before_tool 的同类传播，未覆盖这层新增压缩适配。

### K01-R08 · P1 · Hook 配置指纹冲突在 ACP 上返回非法参数码，丢失共享冲突机器码

归因：3b Hook 管理服务/ACP 契约不一致。由 T02 主审提出交叉候选后，本组核对真实入口与异常分支。

主位置：05864da00d69a5a8dd30e0908d099ac55aeb4efe:box_agent/command_hooks.py:174–182。消费者：H:box_agent/acp/__init__.py:5292–5303、5315–5329。

触发场景：宿主已取得有效项目 Hook entryId/64 字符 fingerprint；用户编辑同一 Hook 的命令或 timeout 后，宿主用原指纹调用 hooks/commands approve/revoke。也可在批准写入与配置复核之间发生编辑。

实际：manage 抛 ValueError("Hook configuration changed...")；ACP 落入第 5328–5329 行，返回 -32602，且没有 data.code。相同接口族中的权限规则服务使用 SettingsConflictError，才会命中 5315–5318 的 -32000/CONFIGURATION_CONFLICT。此请求参数形状有效，错误是并发配置冲突。

期望：interfaces.md:574 已规定 §12–14 指纹冲突均为 -32000、data.code=CONFIGURATION_CONFLICT；宿主据此提示刷新/重试，不应把它当作调用参数编程错误。

最小修复：Hook 服务对真实过期/复核冲突使用共享冲突类型，继续把非法 action、缺少参数、不可批准用户来源等保留为参数错误。同步相关服务测试，不用 ACP 字符串匹配模拟分类。

最小验证：真实 ACP hooks/commands 路径的有效旧指纹、批准期间配置变化、缺参数/非法 action；冲突拥有稳定机器码，参数错误仍为 -32602，失败不发布快照或残留本次批准。

## 建议修复

无独立 P3 风格/重构项。本报告没有用“可以更简洁”等建议扩充审查问题数。

## 既有问题

### K01-E01 · P1 · 会话关闭不拥有正在进行的输入准备，关闭后仍可接受输入并发布新 handle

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

## 验证证据

### 方法、边界与现有 CI

本组逐条审阅历史补丁、固定源码、实际调用者与测试断言，所有结论是静态调用链推导。报告中的“最小验证”是后续修复验收要求，不是已经执行的测试。离线环境未重试本机执行，未声称编译、测试、D08 冒烟或 Windows 完整集在本组通过。

先读了进度草稿 blob 2a0faee7d8c6bd41d96e3057e98f1f1b60481edb、dev-core §1.7/§1.8、architecture、interfaces §12–14/§19、data-model §3.2 及相关持久化、decisions D30–D33/D53/D54、ui §6.1。根 AGENTS/private directives 的取证缺口 H02 继承父会话记录；用户对模型派发、无人值守及单轮审查的覆盖规则执行。

读取了父会话已持久化的最终 CI receipt blob 67b7460e75dcefafca2d50ed2524bd1b11df1e36，没有另行查询 CI。它绑定 H 和 run 49076366062：

- 7 个作业 success，4 个条件 skipped，Windows 完整 terminal 作业 cancelled；整次 run conclusion=cancelled。
- Linux Python 3.10：main 17138 passed / 524 skipped；ACP 247 passed / 1 skipped。
- Linux Python 3.12：main 17141 passed / 521 skipped；ACP 247 passed / 1 skipped。
- Windows console-and-pipes focused：131 passed；Ubuntu terminal：2238 passed / 30 skipped；macOS terminal：2235 passed / 33 skipped。
- Windows full job 150962610426 无最终测试计数，终止后三次 log 404 BlobNotFound、artifact_count=0，取消原因未知。不能称整 CI 或 Windows full 通过。H03/D47 的有界处置不改变该缺口。
- H04 的 D08 真实 Office 验证仍缺人工/环境条件；本组未执行。H11 离线执行环境限制保留。

该 receipt 是既有相同源码证据，不覆盖本报告提出的新增交错回归。读取测试源码也不等于执行它们。

### 24 个 primary 的实际覆盖

“全文件”仅用于确实读过当前全文的路径。其他行给出当前相关读取范围；每个路径的本批历史补丁均完整阅读。未涉及的文件段没有因为路径列在 scope 中而被算作已读。

| # | Primary 路径 | 当前实际读取范围与重点 | 结果关联 |
| --- | --- | --- | --- |
| 1 | box_agent/agent_service.py | 全文件 1–155；输入接受、合成续跑、去重、handle 预留/发布 | R02、E01；重放不重复 Prompt Hook |
| 2 | box_agent/agent_session.py | 全文件 1–558；同步构造补 Start、managed open/run、End 与清理、配置/输入互斥 | E01；真实 open/close 与异常清理 |
| 3 | box_agent/command_hook_process.py | 全文件 1–144；stdin、输出排空、进程创建、取消/超时/回收 | 进程所有权和协议隔离静态核对 |
| 4 | box_agent/command_hooks.py | 全文件 1–340；来源解析、D53、指纹批准、snapshot/rebind、九事件映射 | R01、R04、R05、R08 |
| 5 | box_agent/context_control.py | 全文件 1–246；手动压缩、指令刷新、写锁、候选门与失败保留 | R04、R07 |
| 6 | box_agent/hook_bus.py | 全文件 1–612；冻结索引、legacy 兼容、门类型、deadline、取消 drain、late durability | R07；取消不复活、后置错误保留结果 |
| 7 | box_agent/kernel/compact_engine.py | 全文件 1–40；可选 before_compact_async 透传 | R07；旧调用默认值 |
| 8 | box_agent/kernel/context_engine.py | 1–50、1390–1887；阈值、cut、T04 cut0、前置门、摘要重试与 fallback、结果计划 | R07；阻断不经过 fallback |
| 9 | box_agent/kernel/context_types.py | 全文件 1–178；输入/结果 DTO、hook_blocked、兼容迭代 | 门禁结果消费者一致性 |
| 10 | box_agent/kernel/hook_types.py | 全文件 1–255；不可变上下文、BeforeFinish/BeforeCompact 决策约束 | 与 HookBus/消费方对照 |
| 11 | box_agent/kernel/loop.py | 73–85、800–944、1090–1539、1720–1961、2018–2120、2380–2485、2990–3036、3048–3278、3308–3370；主/初始模型转换/reactive 压缩、请求 header、正常结束、预算/权限门 | R02、R07；B24 未确认 |
| 12 | box_agent/kernel/ports.py | 全文件 1–507；HookRunGate、可选预算端口、KernelServices | 必选端口兼容，无新增执行循环 |
| 13 | box_agent/run_control.py | 全文件 1–428；取消归属、PermissionBroker、approve_rule 应答与生命周期 | 与 T02 共享门跨读，取消语义 |
| 14 | box_agent/runtime.py | 全文件 1–137；独立工具执行、回调、协商/重试和进度转发 | R03 |
| 15 | box_agent/tools/bash_windows_job.py | 全文件 1–252；挂起创建、Job assign/resume、失败关闭与子进程所有权 | Windows 命令 Hook 的真实实现依赖 |
| 16 | box_agent/tools/engine/engine.py | 全文件 1–1010；最终 Hook 参数、二次 admission、真实执行判定、预算与串并行结果 | R03；B24 无现有并发触发 |
| 17 | box_agent/tools/engine/execution.py | 全文件 1–619；schema/能力/规则、ask批准、Notification、原生协商回路与 callback | R03、R04；与 lead 去重 |
| 18 | box_agent/tools/sub_agent_tool.py | 1–100、248–305、375–521、980–2136；runtime 注入、实际 general/batch 路径、读取、Stop、预算/取消/handoff/资源清理 | R03、R04；一次 batch 模型调用保持 |
| 19 | tests/test_command_hook_gates.py | 全文件 1–375；Stop 次数、异常退出、真实进程取消、child身份、三种压缩、batch 门 | 既有断言已读；新增交错缺口见 R02/R03/R07 |
| 20 | tests/test_command_hooks.py | 全文件 1–418；字面JSON/CJK/输出上限、退出/超时/取消、来源批准与 D53、Windows工厂、matcher | R01/R05/R08 的未覆盖场景明确 |
| 21 | tests/test_hook_bus.py | 全文件 1–410；旧行为、匹配重写、并发隔离、取消所有权与持久化异常 | R07 未跨到 CompactEngine |
| 22 | tests/test_kernel_compatibility.py | 1–322；本批全部 signature 改动、公开可选参数/compact 透传、stdout 断言 | on_invoke 的签名被覆盖，R03 语义未覆盖 |
| 23 | tests/test_run_api.py | 全文件 1–420；fake 适配改动、真实 Session 输入、忙/关闭/取消、旧handle与broker | E01 现有测试只覆盖准备前/准备后边界 |
| 24 | tests/test_run_lifetime.py | 1–241、395–509；本批修改的失败局部变量与真实Agent夹具、Hook取消/managed清理，并跨读其所有权用例 | 失败与 cleanup 未被当作丢弃取消证据 |

### 实际跨读的调用者/宿主/持久化路径

- box_agent/session_assembly.py:180–208、519–609：恢复所有权、项目服务装配、批准/规则/Hook/指令快照重绑定、真正 SessionStart；R04/R06。
- box_agent/session_context.py 全文：SessionOptions 恢复默认值与宿主/Run 上下文；R06。
- box_agent/session_control.py:1–114：空闲配置门、组件单独管理与 project_service_snapshot；R01/R08 及同 ID 继承。
- box_agent/agent.py:975–1310、1496–1498、1560–1665：直接 SDK 服务初始化、输入去重/准备/持久接受、同步桥接、父子协商器；R04/R05/E01。
- box_agent/composition.py:69–217：HookBus 的运行装配、legacy/plugin 注册与 standalone batch 的实际 Hook 来源。
- box_agent/agent_run.py:281–345 与 box_agent/injections.py:180–428：SDK 注入入口、prepared input 所属运行、pending/injected/discarded 回执与结束；R02。
- box_agent/cli.py:2522–2600、2650–2704、2750–2765、3760–3781、3930–4006、4433–4531；box_agent/cli_commands.py:60–197、555–626、1044–1080：真实 Session open、恢复原因、权限适配、SettingsReopen 成功/失败/取消回执、/steer 与快照传递。
- box_agent/acp/__init__.py:2110–2154、2341–2376、2527–2576、2967–3028、3075–3138、3309–3348、4640–4835、5270–5336、5356–5462：release/retire/rebind/load、宿主管理错误、注入与 prompt 队列结束。完整 ACP/T02 主审由 lead 负责，本组只就这些实际 K01 消费路径给证据。
- box_agent/permission_rules.py:104–251、box_agent/project_approvals.py 全文、box_agent/settings_store.py 全文、box_agent/session_log.py:41–107：规则上下文、叶/外层事务、CAS所有权、取消后文件工作结清；R01/R04/R05/R08。
- box_agent/tools/base.py:1–55、185–213、220–324；box_agent/tools/file/read_tool.py:1–292、361–414；box_agent/tools/sub_agent_capabilities.py:335–407、604–735：Tool schema 与原生路径权限、批量能力入口；R03。
- box_agent/tools/engine/scheduler.py:173–257、281–327 及调度函数/取消路径定位；box_agent/tools/plan_tool.py:182–350：实际 invocation 回执位置、归属取消、现有 PlanWrite 串行性。
- box_agent/tools/bash_tool.py:1300–1496：POSIX 进程组及 Windows Job 的实际终止/回收实现。
- box_agent/compact_policy.py 全文：自动开关/阈值与 force 的实际前置控制，未新增第二执行循环。
- box_agent/input_preparation.py 全文、box_agent/mcp_input_resources.py:78–218、261–286、box_agent/project_instructions.py:390–418：文本准备无 resource batch、指令异步等待与 publish/accept；E01。指令图全模块由 E01 helper 审查。
- tests/test_project_services.py 全文及 tests/test_project_services_process.py 全文：宿主 SessionStart/End、PromptSubmit/replay、同 ID 快照、ACP/CLI 管理接线与真实进程 stdout 断言。
- 额外读取基线 5bc130b5 的 agent_session.py:113–121、449–499 与 agent.py:988–1023，专用于 E01 历史归因。

### 已核对但未形成缺陷的重点

命令进程 JSON 通过 stdin UTF-8 发送，事件不拼接 shell；stdout/stderr 各保留 32 KiB 且继续排空，未看到直接写 ACP stdout 的路径。POSIX 创建独立 session 后按进程组回收；Windows 使用挂起创建→Job 分配→恢复，失败时关闭所属 Job，跨平台工厂变更保持原 exec 默认。取消/超时清理等待属于命令处理器，未因单次逻辑超时把进程所有权释放。

中央 Hook 解析的 D53 后备选择正确；批准记录指纹绑定规范来源/事件/matcher/命令/timeout，单条批准不会装载未选择的新增命令。当前 snapshot 与运行 provider 冻结，hooks reload 不连带刷新权限/指令。CLI 同 ID SettingsReopen 的 options 保留项目快照，普通失败的一次恢复仍传入它；取消经既有回执收束。ACP 同 ID 候选失败的快照遗失已交 lead 主报，本报告不重复计数。

父/普通 child 的 Stop 正常候选、两次上限、预算/等待输入/错误/取消不复活，以及 batch_files 的一次模型调用与 HOOK_STOP_BLOCKED 路径均已核对。R02 是新 await 后输入复核缺失，不否定已有 Stop 计数门。真实 PreToolUse 改写后走最终 admission、schema 与权限；R03 是 batch 回执语义差异，不是已证明的权限绕过。

PreCompact 的阈值、候选 cut、实际资源卸载 cut0、写锁之外等待、摘要重试与确定性 fallback 均在同一次门后；主动拒绝不会发出原超预算请求。初始模型转换和 reactive 消费也检查 blocked。R07 限定特殊持久化控制信号被错误转换。

PromptSubmit 在实际持久接受前，已接受 ID 的重放、合成续跑不重复。End 普通命令错误保留诊断后仍执行清理。旧 Python Hook 继续按 LegacyHookAdapter 的原协程/ContextVar 与错误语义运行；新端口为可选成员。

docs/bugs.md B24 的 nonlocal plan_write_requires_approval 未被本组定级：Tool.parallel_safe 默认 False（base.py:185），PlanWriteTool 没有覆写；engine.py:778–785、821–828 对该真实工具执行 start→finish 后才进入下一调用。loop.py:1193–1194 仅 plan_write 更新该变量，其他并行工具不重写它。没有构造出当前内置调用链下由并行前检造成的错误，不能只看 nonlocal 就报告竞争。

## 结论

要求修改。

本组完成了 K01 精确 primary 集合的全部历史变更审查，以及固定 H 上与其相关的真实实现、调用者、CLI/ACP/SDK/child、取消/异常/持久化和跨平台路径核对。8 条新增/暴露/整合问题和 1 条既有问题均有可构造触发链；R01 与 T02 合并一次，ACP 同 ID 失败 snapshot 项归 lead 单报。没有把未证明的 B24 或 CPython 3.10 取消包装作为缺陷。

本轮审查结束后由主会话集中修复，使用测试与 CI 验证，不做第二轮审查。Windows 完整 CI、D08 和离线环境缺口按进度文档保留；既有通过作业不替代新回归的执行证据。
