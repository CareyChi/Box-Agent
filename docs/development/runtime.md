# 终端 Agent、上下文和会话控制

## 功能边界

新终端在没有已保存选择、项目选择、恢复会话选择或本次参数时使用 `hybrid`。`original` 保留原版工作方式。Python SDK 与 ACP 不读取终端设置，不会因为这些模块的存在而更换默认 Agent。

这里的 Agent 是 Box-Agent 的工作策略：模型、effort、工具与 Skill 可见范围、MCP 服务器范围、执行策略和附加工作指令。内置名称用于选择策略；API 身份仍由原有 Box-Agent 实现负责。没有导入其他产品的固定身份提示词，也没有替换 Box-Agent 的系统提示词、启动注入、请求序列化器或请求头。

共享变化是 `agent.py` 的 `AgentRunOptions.compact_engine` 可选端口，以及 `core.py` compatibility facade 的同名可选透传参数。默认 `None` 不向旧 loop 调用或装配参数新增 keyword；只有显式提供引擎实例才原样传递。原公开参数的顺序、种类和默认值保持不变，契约测试在原冻结签名后单独记录这个可选增量端口，并验证默认省略和显式透传。实际策略位于 `agent_profiles.py`、`cli_settings.py`、`context_control.py` 和 `session_control.py`。

压缩输入另有可选 `CompactionInput.required_history_projector`。默认 `None` 时不向原生算法传入新 keyword；宿主显式提供时，正常摘要和 deterministic fallback 每次重建都会在计价、预算判断和 plan 生成前调用它。终端通过这个通用端口恢复当前策略；kernel 不依赖 Agent 名称或终端设置，SDK/ACP 未提供该端口时保持原路径。

## Agent 定义与切换

| 名称 | 工作策略 | 默认模型与 effort |
| --- | --- | --- |
| `original` | 原有 Box-Agent 指令；不增加工作方式消息 | 继承现有配置 |
| `clawcode` | 先了解项目指令和相关代码，展示短计划，精确编辑，完成验证 | 继承现有配置 |
| `codex` | 自主推进任务，批量独立读取，顺序执行依赖修改，提供验证证据 | 继承现有配置 |
| `hybrid` | 组合交互式计划与自主推进，约束重复读取，缩小输出范围，明确并行分工和交接内容 | 继承现有配置 |

`claudecode` 是 `clawcode` 的选择别名；注册表和持久化设置统一使用 `clawcode`，不创建第二份内置策略。

这些指令是为本仓库编写的短工作策略。Claw Code 的 Agent 定义、会话命令、可变会话设置提供交互目标；Codex 的独立压缩任务和上下文重建提供连续性设计参考；MiniMax Code 的实际 checkpoint 请求实现提供前缀复用与摘要成本的参考。

`AgentRegistry(workspace, home=None)` 支持用户级 `agents/` 和项目级 `.box-agent/agents/`，格式为 JSON、YAML 或带 YAML frontmatter 的 Markdown。`home` 是 Box-Agent 状态目录。项目级同名自定义 Agent 覆盖用户级定义，内置四个 Agent 不允许覆盖；通过 `extends` 派生新名字。循环继承、未知字段、同一目录同名多格式和非法值均报告明确错误。

示例自定义定义：

```yaml
name: repository-reader
extends: hybrid
description: 只读理解当前代码
instructions: 保留准确的文件位置和证据，再给出可执行的修改方案。
tools: [read, search_files, grep, glob, get_skill, list_skills]
mcp_servers: []
skills: [code-analysis]
auto_compact: true
compact_threshold: 0.85
```

列表字段的 `null` 表示继承可用范围，空列表表示不允许该类能力。工具名称支持其原生 alias；`tool_search` 和 `call_tool` 作为发现与路由入口保留，但其可发现、可调用目标同样受到限制。MCP 限制通过原有 exposure manager 检查，已缓存的 schema 不能绕过后续策略收窄。每轮运行在原生 REPL 绑定完成后重新组合过滤器，避免 REPL 的入口选择覆盖 Agent 范围。

动态工具使用当前完整工具表作为切换基础。`sync_profile_mcp_tools(session, mcp_tools)` 接收 eager MCP 当前全集，沿用原生同步和同名本地 fallback 规则，再应用当前 Agent 的范围；新增、重连替换、禁用和删除不会因后续切换恢复过期对象。`sync_profile_native_tools(session, tools, managed_type=...)` 同步一种原生工具类型的完整集合，空列表撤销该类型；Computer Use app 工具通过这一入口更新。受限 Agent 下同步的工具继续隐藏，切回完整 Agent 后仅恢复当前仍存在且允许的能力。工具名称集合或实例改变时，v2 重新构建原有 direct 工具映射，实际请求不会继续绑定旧对象；没有能力变化时保留已缓存映射。deferred MCP 继续通过原生 catalog 与 profile filter 发现，不把远端全集提前加入请求。

CLI 的三个初次加载入口共用 `_complete_cli_mcp_loading`：实际启动任务完成后，eager 模式读取 loader 当前完整集合并同步到上述基表。后续回合 `mcp_task=None` 无操作，不能用“没有新后台结果”的空返回值撤销当前工具。真正的完整空集合仍表示撤销；deferred 模式保留原生 catalog 路径，无 profile 的旧入口保留公开同步接口的原生 fallback。

Skill 范围同时作用于 `get_skill`、`list_skills` 和自动目录推荐。终端的显式 Skill 选择先调用 `assert_profile_skill_allowed`，再进入原有 SkillRuntime。过去已经加载的消息仍属于历史；切换策略不通过删除历史来实现权限变化。

`apply_agent_profile(session, profile, apply_permissions=True, apply_execution=True)` 只在空闲边界执行。新的工作方式作为一条 `source="runtime"` 消息附加到会话，原 system 消息不重写。恢复相同策略快照不会再追加一次。启动或恢复时，终端先用 `apply_execution=False` 绑定 Agent，再通过 `set_execution_profile` 应用合并后的最终设置，保留会话设置高于 Agent 默认值的优先级。切换回 `original` 会附加撤销此前工作策略的说明，保留历史事实。

`await restore_current_policy(session)` 仅补回当前实际 Agent 快照与 execution 选择所需的缺失工作指令，并写入同一 SessionLog，返回本次补回的消息名。它不重新绑定模型、工具或权限；重复调用不增加消息。`clear_history()` 后调用这一接口即可恢复仍被选中的策略。恢复旧会话的相同快照时，也会核对活动消息，修复此前 clear 或压缩遗失指令的日志；当前 execution 的用户选择不会被 Agent 自身默认值替换。

完整生效的策略快照存入 SessionLog 的 `cli/metadata` 事件。恢复时可用该快照维持原会话策略，而不受同名本地定义后来修改的影响。导出移除来源与继承链，生成可移植的完整定义；导入内置导出件前需赋予新的自定义名字。

## 设置优先级与权限

优先级从低到高为：终端内置默认、选中 Agent 的默认值、用户设置、项目设置、恢复会话已选项、本次 CLI 参数。`load_settings(..., profile=profile.to_dict())` 合并实际存在的字段，因此显式 `permission_mode: default` 不会被 Agent 的 `full` 覆盖。`False`、模型空字符串等有效选择不会被当成缺省。

| 设置位置 | 用途 |
| --- | --- |
| `<Box-Agent home>/config/cli-settings.json` | 用户默认 Agent、权限、上下文、模型与界面偏好 |
| `<workspace>/.box-agent/settings.json` | 项目偏好 |
| 原 SessionLog 的 `cli/metadata` 事件 | 该会话的选择与实际 Agent 快照 |

模型 `null` 表示继承；空字符串保留小浣熊网关的默认模型语义。`model_profile_revision` 与模型 ID 一起恢复，避免同名模型绑定到另一条 provider 配置。设置文件不存储登录令牌，也不替代原生 provider 配置。

完全权限只能由用户设置、用户明确保存的 Agent 策略或显式命令选择启用。项目文件不能直接保存 `full`，也不能通过选择一个用户级 `full` Agent 间接提升权限，除非已经有用户、恢复会话或本次参数的明确授权。其他值为 `default` 和 `plan`；`full_access` 是动态权限 API 接受的别名。

`await set_permission_mode(session, mode)` 使用原有 PermissionEngine，更新文件、Shell、图片、视频内部 reader 的权限引用，以及输入附件检查。`full` 同时启用原生危险命令豁免。`plan` 使用原生计划启动与审批机制。修改后的配置是该会话的副本，不提升共享同一旧 Config 的其他会话。

已有 REPL realm 在切换前 reset，随后以新的 sandbox 模式重建 worker。无法提供默认模式所需 sandbox 的平台会报告具体不可用原因。该操作不宣称能改变宿主或 MCP 服务端自身的权限。

`validate_permission_mode(session, mode)` 对复合候选作只读预检查，返回规范化模式，并与 `set_permission_mode` 共用 mode、空闲状态、配置和 REPL sandbox 判断。检查包含当前 Agent 隐藏的基础工具及插件资源；收窄工具范围不会绕过仍存在的 worker 约束。权限引擎构建与 worker reset 仍由实际 setter 执行，复合切换先完成这一阶段，再提交模型和策略；任一 reset 失败前不会改变 runtime 的 sandbox 模式。

`set_execution_profile(session, profile)` 在空闲边界应用执行策略。`fast` 为 Skill reader、catalog 和 selector 增加原生 `FAST_OPTIONAL_SKILLS` 限制，保持用户已有 blocked 集合；返回 `standard` 时移除本次 fast 增量。宿主应先以 standard 装配工具，再调用此函数应用最终设置，从而保留每项限制的来源。`fast` 与 `deep` 都通过持久 runtime 消息给出相应的调查和验证方式，`deep` 不代表修改 provider effort。策略消息与 Agent 指令一同跨压缩恢复。

## 上下文生命周期

`configure_context` 设置自动压缩开关、触发比例和 token 上限。`token_budget` 只能收紧原生模型输入上限；`refresh_context_limit` 在模型切换后重算上限，保留用户预算。`compact_threshold` 只决定何时提前尝试压缩，不缩小真实硬预算。例如安全预算 80,000、比例 0.25 时，20,000 是触发点，32,000 的最新必需用户输入仍能执行。只有当前输入、尚无可压缩模型回合时，不发起无收益的提前摘要。未设置比例时使用原有触发时机；`auto_compact=False` 时到达预算会返回可操作错误，提示手动压缩或重新开启自动压缩，不发送已知超预算请求。

提前尝试不能缩短上下文时保留仍在预算内的原请求；压缩后仍高于触发点时也不以此拒绝任务。该会话会暂停重复的提前尝试，直到输入降到触发点以下或上下文策略／实际预算改变。暂停不影响原生硬预算检查，真正超限或显式 `token_budget` 超限仍按原生流程压缩、验证并在无法容纳时阻塞。这个状态在同一会话的后续运行之间共享，避免每轮重建 options 后反复付出同一笔无收益摘要成本。

`context_run_options` 是每轮的统一入口，组合 Agent 工具范围与上下文策略。原版且无策略调整时返回原来的 options 对象。压缩仍使用原生工具组配对、输入估算、用户原文保留、引用恢复和持久化计划，但增加一个确定性的恢复步骤：从当前真实 Agent 快照与 execution 选择生成必要工作指令，补回被压缩边界移除的内容。正常摘要与摘要重试耗尽后的 fallback 都先将这些指令纳入预算拟合，再写入 plan 和原生日志；不在 commit 后只补内存。切回原版后的撤销说明同样保留。fallback 对旧对话的省略提示和原始日志仍按原生规则保留，不宣称失败的摘要已经总结了所有旧内容。

`await compact_session(session, instructions="...")` 手动触发压缩，可附加本次需要保留的重点。它不伪造用户任务、不调用主任务推理循环。摘要使用原有 summary 路由与请求格式；额外重点附在摘要指令末尾。成功结果通过 `commit_compaction` 写入原 SessionLog，然后从日志回放替换活动 Surface。原 system 消息保持相同对象；失败保留未压缩会话并关闭对应尝试记录。

`context_status` 返回当前估算输入量、安全输入上限、声明的模型窗口、触发值、自动开关、消息数及真实 provider 已报告 usage。估算值不冒充实际计费，未提供缓存计数时也不生成缓存命中率。

提前压缩并不总能节省成本：它增加摘要请求，在短任务上可能更贵。固定离线对比、完整请求成本与测量边界见 [benchmarks.md](benchmarks.md)。没有为获得更好数字而默认降低上下文阈值、丢弃最新用户请求或拆开 tool call/result。

## 会话操作

`SessionService` 使用现有会话根目录和 `session.jsonl`。列表与搜索直接读取已写入的完整记录，不获取会话 writer；加载使用原生 `SessionLog.open`，由终端控制器在恢复任务前调用原生恢复流程。

| API | 行为 |
| --- | --- |
| `list / search / latest / resolve` | 工作区筛选、用户消息搜索、最近会话与唯一 ID 前缀解析 |
| `info` | 同步只读返回单个会话的标题、原 cwd、策略和路径；不获取 writer |
| `exists` | 检查完整 ID 的正常会话，`include_deleted=True` 同时检查回收区 |
| `open / load` | 原生唯一 writer 与 workspace 校验，不自动改历史 |
| `open_or_create` | 返回原生 `.log / .resumed` 结果；允许永久清理后的原 ID 创建空白日志 |
| `metadata / record_metadata` | 从有效 revision 读取、仅追加变化的可忽略事件 |
| `rename` | 原日志内保存标题 |
| `fork` | 新 ID、保留 parentSession，复制精确事件序列与图片/Skill 引用资源 |
| `rewind` | 追加 `history/revise`，恢复完整回合边界，不截断日志 |
| `export` | 导出有效原始会话的 Markdown/JSON，不导出 provider request/header |
| `deleted` | 与 `list` 相同的工作区、搜索词和条数筛选，列出已回收会话 |
| `delete` | 将非活动会话的原 JSONL 与资源移动到回收区，返回新位置的 `SessionInfo` |
| `restore` | 保留原 ID 和数据移回正常位置；拒绝覆盖同 ID 的其他数据 |
| `purge` | 永久清理单个已回收会话的数据，保留用于协调的锁标记 |

当前活动会话的 `rename`、`fork` 和 `export` 直接接收其 SessionLog，不再次打开 writer。Fork 保留压缩记录、事件引用、工具配对和恢复资源；指定 `through_turn` 时只能落在已完成回合。原日志不变。

Rewind 包含在 `turn/start` 之前已经持久化的用户输入，避免留下被撤销回合的孤立提示词。传入活动 Session 时使用原生 `revise_agent_history` 恢复 messages、goal、plan、todo、Skill 和图片投影。终端随后读取该 revision 的 metadata 协调模型、Agent 和偏好。它回退对话，不回退磁盘文件或已经完成的外部操作。

历史修订验证沿用当前 `SkillRuntime.allow_partial_restore` 只读策略。该属性为 `False` 表示严格恢复，为 `True` 表示允许部分恢复；实际值由当前宿主的装配路径决定。

| 装配入口 | `allow_partial_restore` | 恢复语义 |
| --- | --- | --- |
| 直接构造 `SkillRuntime` 时省略该参数，或普通 Python host 的原生装配 | `False` | 严格恢复；缺失必要 Skill 时拒绝恢复，历史修订在写入 revision 前报错 |
| 原生 ACP assembler | `True` | 允许部分恢复；这是原版已有的 ACP 装配选择 |
| 增强终端的扩展会话 | 显式 `True` | 允许恢复当前仍可解析的 Skill；同 ID 恢复、rewind 和后续执行使用一致策略 |

`revise_agent_history` 按当前 runtime 的属性构造验证候选，不根据宿主名称另设默认值。已使用的 Skill 卸载后，部分恢复仍保留旧指令消息与 tool call/result 的历史，不重新授予已卸载 Skill。构造默认、ACP 和终端装配分别见 [skill_runtime.py](../../box_agent/skill_runtime.py)、[session_assembly.py](../../box_agent/session_assembly.py) 与 [terminal_extensions.py](../../box_agent/terminal_extensions.py)；revision 继承见 [session_history.py](../../box_agent/session_history.py)。

### 回收、恢复与永久清理

会话删除采用可恢复回收，补齐参考 Claw Code 的会话存在检查和删除能力，同时满足保留原会话信息的要求。回收位置是 `<sessions>/.trash/<原 ID 的哈希>/`，不改变 SessionLog 格式或增加伪造的运行事件。`delete` 移动所有会话自有内容，包括图片、Skill 引用、分支来源与原生日志恢复副本；原始 JSONL 字节保持不变。普通列表和恢复选择不显示已回收会话。`restore` 和 `purge` 接受回收区中的完整 ID 或唯一前缀；`info(..., deleted=True)` 可只读查询同一条目。

接口 `delete(session_id, active_session_id=None)` 明确拒绝当前会话。三个变更操作都按固定顺序持有正常位置与回收位置的原生 `.writer.lock`，其他进程持有任一 writer 时立即报告占用，不关闭对方会话。内容逐项移动、JSONL 最后公布；普通文件系统移动错误会将已经移动的内容退回原位置。这不是跨文件系统的复制，也不宣称多文件操作具备断电原子性。

锁文件保留在原位置，不随内容移动，也不在操作结束时删除。这保留同一个原生锁对象，并适应 Windows 持锁文件不能删除或重命名的语义；回收或永久清理后的空槽位只剩锁标记，不会被 `exists` 或列表算作会话。恢复时如果原 ID 已被另一条会话占用，拒绝覆盖；永久清理旧归档也不会删除该正常会话的数据。

指定 ID 仍在回收区时，终端要求先 `restore` 或 `purge`，不会隐式恢复旧内容或另建同 ID 会话。完成 `purge` 后，`open_or_create(session_id, cwd=..., origin="cli", prepare_resume=False)` 仅为正常位置和回收位置都只剩原生 `.writer.lock` 的成对槽位新建日志：保留锁 inode，持有回收位置锁，由原生 `SessionLog.create` 获取正常位置 writer 并独占创建文件。其他缺失日志、残留资源或损坏目录继续报告原生错误。新日志返回 `resumed=False`，没有旧消息、附件或 Skill 资源；之后再打开才是正常恢复。原生 `SessionLog.open_or_create` 的目录损坏保护不变。

生命周期操作仅使用会话根目录内由 ID 映射的两个位置，拒绝会话根下的目录链接或 junction 重定向，不跟随资源链接删除工作区或外部文件。没有隐式批量清理、自动过期清理或遍历用户工作区。不可恢复的 `purge` 只接受已回收条目，由终端交互或显式无头参数承担最终确认。

## 实际运行验证

`tests/test_runtime_integration.py` 使用真实 `AgentSession.open`、PluginRuntime 装配、运行循环和 SessionLog，摘要与主请求使用固定离线模型。每个场景先完成 12 轮调查，再分别手动压缩或在下一真实回合触发自动压缩，然后关闭并重新打开同一日志继续执行。摘要故意不复述任务标记和策略标记，验证原任务验收条件、决策文件位置、Agent 指令与 `deep` 工作策略仍进入恢复后的实际请求；system 内容不变、工具范围生效、tool call/result 配对通过原生校验，恢复不重复追加策略消息。该测试覆盖运行循环对压缩端口的实际调用，不以直接调用压缩模块替代。

执行策略测试另外验证 fast 的 Skill 限制在原生 reader/catalog/selector 生效、返回 standard 保留原有禁止项，以及恢复会话的 fast 选择高于 Agent 自身 standard 默认。这里的固定模型只验证生命周期、持久化和请求内容，不评价真实模型回答质量。

`tests/test_session_control.py` 在真实文件系统验证回收列表、精确字节恢复、同 ID 冲突、当前及另一进程 writer 占用、失败移动回滚和外部资源不删除。附件场景先 Fork 含图片和 Skill 引用的会话，再回收、恢复并完成一个真实 AgentSession 回合，确认图片数据和原任务实际进入模型请求。跨平台测试验证持锁标记始终留在原路径；Windows 原生锁用对应平台测试验证，在 Linux 上不会将 Win32 专用测试跳过解释成 Windows 实机通过。

第一轮运行时修复增加三条回归链：purge 后同 ID 新建、锁占用与损坏目录拒绝；真实 stdio MCP 在工具接口 v1/v2 下新增、重连、禁用、删除和受限 Agent 来回切换；项目 Skill 使用、卸载、物理关闭重开日志、rewind 并继续调用原生工具。Skill 场景验证保留回合的全部消息与 tool call/result 精确恢复，同时对照原生严格策略仍拒绝缺失 Skill 且不追加 revision。MCP 传输使用本地测试进程，不调用真实账号；Computer Use 工具表测试不操作桌面。

第二轮增加手动／自动 fallback 的真实继续请求与关闭重开回归，验证当前策略和 system 不变、plan 回放与活动 Surface 一致，且必要策略本身超出硬预算时不提交错误压缩。提前压缩另覆盖 0.25／0.85 的大输入、显式预算与真实总预算超限、无收益尝试在后续 options 中不重复，以及连续 20 回合的合法执行。`clear_history()` 的共享恢复回归核对幂等、保存快照和用户 execution 优先级；只读权限候选回归确认隐藏 REPL 的拒绝不改变模型、权限或 metadata。

## 参考实现与取舍

- [Claw Code Agent definitions](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/rust/crates/commands/src/lib.rs)、[session control](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/rust/crates/runtime/src/session_control.rs) 和 [compaction](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/rust/crates/runtime/src/compact.rs)：参考显式配置、自定义 Agent、上下文预算和会话操作的用户语义。保留 Box 原有日志格式，避免迁移原会话。
- [Codex compaction](https://github.com/openai/codex/blob/bd7e23d85fa559dd5f9d0017dd03bc2a5f639d1b/codex-rs/core/src/compact.rs)：参考自动压缩开关和压缩后重建当前上下文的设计。此处确定性恢复工作策略，同时保持 Box 固定 system 内容。
- [MiniMax Code checkpoint request](https://github.com/MiniMax-AI/minimax-code/blob/328e8f73de9aa993a94533d7f387b953cd0d0456/packages/local-runtime-v2/src/service/turn-system/compaction/segment/checkpoint-request.ts)：其实现会根据 checkpoint 是否降低 effort 选择 shared-prefix 或 isolated 请求；保留共享系统与工具前缀不等于保证缓存命中。本实现不照搬隔离身份 prompt 或未经本 provider 验证的 effort 改写，记录并验证真正保持不变的前缀。

以上文件是功能与工程取舍的参考，短工作指令及 Python 实现为本次编写。MCP 服务连通性、登录凭据、真实模型输出质量和平台 Computer Use 由各自原生能力决定，需要对应运行环境完成联调；离线测试不代表这些外部条件已经验证。
