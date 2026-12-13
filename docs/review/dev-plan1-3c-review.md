# 3c 完整审查与集中修复

## 绑定与范围

- 固定源码 `60e3f00d26974c09404a199e722b3b32704f2780`，tree `656be769b0df6ae11aa694b23aecba8bcaefbe3a`；分支main。
- 历史归属 `c71786a812ecd34ccb00bbcae1724476590d3e30`、`fbab8901235b61eabd38b2a30751e5957495d351` 的本批变更。以当前完整功能及实际消费者为准，不只看diff。
- 75条唯一主责路径：MCP17、命令19、类型17、宿主22；必要上下游交叉阅读不重复计数。大型宿主文件按下方明确的批次功能覆盖，不冒充整个后端审查。
- 规范：dev-core§1.8及T03/P01/P02、interfaces§15–17、data-model§3.2–3.5/§4、D34–D36及后续已确认边界。三份固定提示词模板、U/W界面不在本次修改范围。
- 完整审查只读，所有发现先入本报告并推送，再进入一次集中修复。MCP子任务曾被平台中断，随后只整理已有材料；主会话实际接手剩余两项普通功能核对，形成T03-06/07，未重试被中断的探测。
- 共确认15项：P0×2、P1×11、P2×2；14项新增/整合暴露、1项既有。严重级别采用本仓库定义，不将合成证据描述为真实用户数据事故。报告先行时修复尚未开始；后续一次集中修复记录见文末。

## 必须修复



### T03-01 / P1：项目 MCP 审批取消被 CAS 回滚冲突替换

**位置**：`box_agent/project_mcp.py:433–488`，直接缺口为 `485–488` 的 `except BaseException` 回滚；对照 3b 已修的权限与 Hook 管理取消处理。

**确定触发场景**：

1. 项目 MCP 当前处于 pending，宿主按正确指纹执行 approve。
2. 私有批准写入成功后，管理操作在第二次候选核对读取处等待。
3. 取消此任务，同时另一真实 `ProjectApprovalStore` 对批准文件执行合法后写。
4. 原管理操作恢复并尝试回滚；CAS 正确发现文件已由后写者替换。

**已取得证据**：仓库外 `3c-mcp-probes.py` 使用真实批准文件及真实后写，仅在候选读取处设置同步屏障。结果为：

```text
error = SettingsConflictError
task_cancelled = false
context = CancelledError
snapshot_approved = false
later_write_preserved = true
```

CAS 保住后写，原运行快照也未发布；错误在于原 `CancelledError` 被 cleanup 异常替换，调用者观察到普通配置冲突，任务不再处于 cancelled 状态。这是取消归属错误，不是文件 CAS 失效。

**来源**：T03 新增管理消费者。与 3b-R01 的根因相同，但该 MCP 消费路径当前仍保留直接 `await rollback()` 的分支；本轮不继承之前中断结论。

**最小修复建议**：在该消费者采用 D54 已有的取消优先及错误链处理：保留原取消为主异常，把回滚失败作为 cause；普通非取消错误的现有传播语义保持，且不得为通过回滚而覆盖合法后写。

**建议回归位置**：`tests/test_project_mcp.py`。至少覆盖取消 + 后写 CAS 冲突、原快照未发布、后写保留；必要的共享服务错误码集成可由主会话安排。

### T03-02 / P1：会话自有 MCP App 丢失响应被记录为已完成的普通失败

**位置**：`box_agent/tools/mcp_loader.py:1379–1380`、`1588–1594`、`4416–4429`；`box_agent/project_mcp.py:490–513`；下游 `box_agent/acp/mcp_apps.py:742–753`。

**确定触发场景**：会话自有服务器的 App 调用已经送达并产生副作用，随后真实传输语义异常 `ReplyBodyLost` 表示回复体丢失。

**根因**：global 工具分支在发送前设置 `awaiting_session_reply`，异常时据此区分未发送、明确拒绝与结果未知。新增 owner 分支直接调用 `ProjectMCPRuntime.call_tool`，没有建立该发送状态；`1588` 的未知结果分支因此不成立。异常被转换为普通失败 `ToolResult`，再由 `call_mcp_app_tool` 转成 `isError: true` 的返回结果。

**已取得证据**：`3c-mcp-probes.py` 使用真实 `ProjectMCPRuntime`、真实 `call_mcp_app_tool` 与本地 Connection 替身。替身先记录一次 `modify` 副作用，再抛 `ReplyBodyLost`。owner 路径返回普通 `isError: true` 结果；相同异常在 global 对照路径抛出 `McpAppError`，机器码 `MCP_APP_OUTCOME_UNKNOWN`。

ACP 下游源码会把正常返回的结果写为 `completed` receipt；只有抛出的未知结果机器码才走相应错误收据。**该 receipt 后果是已读源码的确定调用链推导，本轮未另行执行 ACP receipt 端到端复现**。没有声称业务成功；问题是把“副作用结果未知”改成“已收到普通错误”，破坏宿主的重试和审计依据。

**来源**：T03 新增 owner dispatch 分支。

**最小修复建议**：让 owner 路径保留与实际传输绑定一致的发送/收回复状态；仍区分 `RequestNotSent`、`SessionRejected`、`ReplyBodyLost` 与收到的业务错误。不自动重放可能已经执行的写操作。由实际 lease/connection 提供发送证据，避免仅凭异常类型扩大“已发送”范围。

**建议回归位置**：`tests/test_project_mcp.py`；Apps 对应现有测试模块补自有 owner 的 `MCP_APP_OUTCOME_UNKNOWN` 与 receipt 分类回归，文件归属由主会话确定。

### T03-03 / P0：非法 transport/type 容器值导致整个 Session 初始化崩溃

**位置**：`box_agent/tools/mcp_config_format.py:52–54`；`box_agent/project_mcp.py:171–179`；真实宿主路径为 `AgentSession.open` 的项目服务装配。

**确定触发场景**：工作区 `.mcp.json` 是合法 JSON，但一个服务器写入 `"transport": []`；同类 `type` 对象值也命中相同无类型检查的集合成员判断。

**根因**：验证器直接对容器值执行集合成员测试，抛出 `TypeError` 而不是约定的配置验证 `ValueError`。`ProjectMCPRuntime.load` 仅捕获 `ValueError`/`OSError` 以进入 `MCP_CONFIGURATION_INVALID`，该类型错误逃逸到整个会话装配。

**已取得证据**：

- `3c-mcp-probes.py`：真实 `ProjectMCPRuntime.load` 抛 `TypeError: unhashable type: 'list'`。
- `3c-mcp-input-probes.py`：真实 `AgentSession.open`、本地 Model 替身及 `enable_mcp=False` 仍抛同一异常，未能获得可处理普通非 MCP 输入的 Session。

这直接违反 interfaces §15.1 的初始无效来源收束：本 Session 的 MCP 应进入诊断状态，非 MCP 功能及宿主修复入口应继续可用。依据本仓库 §1.8“启动或主流程崩溃”列 P0；不是声称该无效配置可执行代码。

**来源**：无字符串类型检查的验证表达式此前已存在于旧 terminal 验证器；T03 将其移入共享模块并用于新项目来源初始化，**新增暴露了整个 Session 启动失败**。既有底层表达式与新增影响分别说明，不重复计数。

**最小修复建议**：在共享验证器检查 `type`/`transport` 为允许的字符串，再作枚举判断；所有非法 JSON 形状统一产生配置验证异常。避免在装配层捕获任意 `TypeError` 掩盖程序错误。

**建议回归位置**：`tests/test_mcp_configuration.py`、`tests/test_project_mcp.py`。非法 list/dict 值应得到明确参数/配置错误；项目无效来源应只关闭本会话 MCP，普通输入仍可接纳、其他会话不受影响。

### T03-04 / P1：MCP 图片和本地文件图片混合时索引碰撞，图片被绑定到错误位置

**位置**：`box_agent/mcp_input_resources.py:303–309`、`347–349`；相关上下游 `box_agent/input_preparation.py:154–158`、`box_agent/agent.py:1185–1205`、`box_agent/input_context.py:241–258`。

**确定触发场景**：同一结构化输入先包含本地 PNG `resource_link`，再包含 `@docs:fixture://blue` 这样的 MCP 图片引用；两张图内容不同，且无先行直接 image block。

**根因**：同步准备阶段为尚未读取的本地文件图片预留 `resourceImages[uri] = 0`。MCP 冻结阶段又把远端图片插入 `images[0]`，没有平移本地图片的预留索引。附件准备最终把本地图追加在 MCP 图片之后。

**已取得证据**：`3c-mcp-input-probes.py` 使用真实 `AgentSession.add_user_input` 及真实 `project_user_message`；本地文件为红图，MCP 返回蓝图，附件准备器返回真实红图 bytes。接纳后的实际事实和 provider 投影为：

```text
resourceImages[local_file_uri] = 0
MCP imageIndex = 0
images[0] = 蓝图的摘要及 imageId
images[1] = 红图的摘要及 imageId

投影顺序：本地红图 File reference → 蓝图 → MCP 标签 → 蓝图 → 红图
```

原本两张不同图片均保留了 bytes，但本地文件标签关联到错误图片，蓝图被重复投影，红图仅由未关联图片的尾部补齐逻辑附加。影响模型对图文位置与来源的判断；不是单纯 UI 排版问题。

**来源**：T03 新增远端图片冻结与既有本地附件准备的组合。

**最小修复建议**：在全部 MCP 内容和数量校验成功、一次发布冻结结果时，按新增的唯一图片数量同步平移既有本地 `resourceImages` 索引；保持直接 image block 及 MCP 索引、重复 URI 共用 bytes、按实际投影次数计限额的既有语义。失败路径不能部分修改索引或 images。

**建议回归位置**：`tests/test_mcp_input_resources.py` 及现有输入契约测试模块。至少覆盖直接图片 + 本地文件图片 + MCP 图片的混合顺序、重复 MCP 引用，以及失败不部分发布。

### T03-05 / P0：借入 global 来源的普通资源错误没有按实际连接配置脱敏

**位置**：`box_agent/project_mcp.py:298–300`、`580–581`；连接侧已有诊断配置记录位于 `box_agent/tools/mcp_loader.py:3136–3142`。

**确定触发场景**：当前会话借用已连接的 global MCP。该连接配置含敏感 env/header；普通 `read_resource` 返回的 MCP 错误消息包含相同值。运行时有该连接的诊断配置，但本 Session 的项目 entries 中没有该借入名字。

**根因**：`ProjectMCPRuntime.redact` 只找项目/显式 entry；entry 不存在即直接 `str(message)`。`read_resource` 的普通异常分支把结果作为 `MCP_RESOURCE_READ_FAILED` 的外显消息。

**已取得证据**：`3c-mcp-input-probes.py` 建立真实 global Connection 结构，env 与 `_diagnostic_config` 均含“测试占位值”；普通资源读取抛真实 `McpError`，消息含同一测试占位值。真实 `ProjectMCPRuntime.read_resource` 返回的 `ProjectMCPError` 仍包含该原值：

```text
code = MCP_RESOURCE_READ_FAILED
known_config_secret_visible = true
```

**证据限制**：全部值均为测试占位值，没有访问真实凭据或真实远端。已执行到共享 API 的外显异常；本项没有另行复现 CLI/ACP 显示。认定的是可触发的已知配置敏感值泄露路径，不能写成发生过真实用户凭据泄露。依据 §1.8 的凭据泄露边界列 P0。

**来源**：T03 新增普通资源读取与 Session owner 诊断路由。

**最小修复建议**：普通资源异常使用本次实际选中的 connection 的诊断配置脱敏；不能以当前同名其他连接或只读最新磁盘定义替代原请求所有者。保持 env/header/URL 中已知敏感值和展开值的原有遮盖规则，外显仍提供明确机器码和非敏感故障信息。

**建议回归位置**：`tests/test_project_mcp.py`。分别覆盖 owned、borrowed global、connector 的已知配置敏感值；使用测试占位值，验证错误码保留且原值不外显。

### P01-R01 — P2：单个深层 YAML 前言使整个命令目录与普通输入失效

**性质：3c 新增。** `custom_commands.py` 的相关解析逻辑由 `c71786a` 引入。

**位置与调用链**

- `box_agent/custom_commands.py:234–244`：`_UniqueLoader.get_single_node()` / `construct_document()` 解析 YAML。
- `box_agent/custom_commands.py:257–279`：只把 `ValueError` 与 `yaml.YAMLError` 转为 `COMMAND_FRONTMATTER_INVALID`。
- `box_agent/custom_commands.py:313–317`：单文件隔离只处理 `OSError` / `ValueError`。
- `box_agent/input_preparation.py:93–94`：每个普通新输入也先加载完整命令目录。

**精确触发**

同时存在合法的 `task-fixture.md` 与一个 1227 字节的 `broken.md`。后者正文为：

```python
'---\ndescription: ' + '[' * 600 + 'x' + ']' * 600 + '\n---\nbody'
```

该文件小于 64 KiB 来源限制，但 PyYAML 在校验字段类型前发生 `RecursionError`。这不是外部进程异常，也没有执行命令正文代码。

**实际证据**

通过真实 `AgentSession.add_user_input` 分别提交 `ordinary user task` 与 `/task-fixture`，两者均抛出 `RecursionError: maximum recursion depth exceeded`，历史仍只有 system 消息。仅删除临时坏定义后，同一个 Session 立即能接受合法命令，内容为 `valid command task`。

**影响与契约**

坏定义没有成为单文件诊断，而是阻断其他有效命令和普通对话。违反 interfaces §16.1 的“无效定义诊断、其余有效命令仍可用”以及输入准备的可恢复边界。ACP 目录发布也调用同一加载器；本轮直接执行证据限于真实 Session 输入入口，不宣称已单独跑过 ACP 复现。

**修复建议**

在 YAML 定义解析边界处理可预期的解析深度失败，使该名称保留为不可用并提供 `COMMAND_FRONTMATTER_INVALID` 诊断，继续加载其他定义；不要将坏项目定义回退为用户同名定义。补充“小于文件限制的深层 YAML + 同目录合法命令 + 普通输入”回归。无需吞掉不相关运行时错误。

### P01-R02 — P1：预先冻结的快照覆盖宿主输入身份，同一 RunRequest 可执行两次

**性质：3c 新增。** 原因在 `c71786a` 引入的冻结调用准备链。

**位置与调用链**

- `box_agent/agent_service.py:121–127`：对 `user_message` 使用 `run_id` 生成输入身份，并先调用 `accepted_input`。
- `box_agent/input_preparation.py:85–105`：提供快照时只核原指纹；随后用 `invocation.expanded_input` 替代本次输入；仅重新写回 `fingerprint`，未保留本次输入 ID。
- `box_agent/input_preparation.py:159`：有效输入无 ID 时生成随机 ID。
- `box_agent/custom_commands.py:113–170` / `box_agent/api/run.py`：快照内部两份输入的 ID 可以均为 null；原指纹不含 ID，故合法快照不能保证与当前宿主所赋身份一致。

**精确触发**

1. 宿主以 `UserInput.text('/task-fixture')` 解析并冻结一个合法命令；此时没有 ID，符合 CLI 先取得命令结果、后创建运行的模式。
2. 构造公开 API 接受的 `RunRequest('original-run-id', 'session', user_message='/task-fixture', command_invocation=snapshot)`。
3. 使用真实 `AgentService.start` 和 `AgentSession`，连续执行两次同一个 request。

**实际证据**

- 原始 run_id：`original-run-id`；快照 input_id：null。
- 第一次保存 input_facts.id：`15129711f75f40aa818cfc8d9f9d5d80`。
- 再次提交返回不同 handle，模型请求总数为 2，接受的 user 事实总数为 2。
- 第二次保存 ID：`b59f7f4a6d13469287b4d291b386a8e3`。

定义文件没有变化，也未伪造命令正文或授权字段。丢失发生在快照投影覆盖输入身份，不在 RunRequest 自身生成身份的职责。相同原指纹下，显式结构化输入 ID 与快照 ID 不一致也经过同一缺口；本轮动态复现固定为公开 `user_message` / run_id 路径。

**影响与契约**

输入重试不再幂等，可能再次执行模型和工具副作用；同时 Hook 收到的接受 ID 与宿主原请求身份分离。违反 §15.3 的原始身份先去重，以及 §16.2 的冻结展开不能改变原输入身份。

**修复建议**

将冻结内容投影到本次原输入身份，保留本次 `value.input_id`；必要时同步正规化快照内部身份，明确处理两个非空且冲突的身份。不得通过拒绝所有 null-ID 快照破坏宿主先冻结、后建立运行的现有接线，也不得重新打开命令文件。增加同一 request 重放、结构化显式 ID、原指纹冲突与定义变化后重放回归。

### P01-R03 — P1：真实压缩后丢失已接受输入身份，旧命令重试会重新展开并再次执行

**性质：3c 新增的身份查询缺口。** `git blame` 确认 `Agent.accepted_input` 全部逻辑由 `c71786a` 新增。复现使用已有正式压缩操作；本报告不把问题归于压缩算法，也没有展开后续批次的压缩审查。

**位置与调用链**

- `box_agent/agent.py:1079–1088`：已接受判断只扫描当前 `self.messages`。
- `box_agent/agent_service.py:123–135`、`box_agent/input_preparation.py:76–94`：找不到旧事实便作为新输入重新发现/冻结命令。
- `box_agent/context_control.py:229–231`：正常压缩提交后以压缩后的日志投影替换 live messages。
- `box_agent/session_log.py:1285–1310`：原有效历史仍保存在 `history_messages()`，并未被压缩删除。

**精确触发**

1. 使用真实持久 `SessionLog`、`AgentSession`、离线模型，经 `AgentService.start` 接受 `/task-fixture`，显式 input_id=`old-command-input`，run_id=`old-command-run`，正文 `Original frozen task`。
2. 再完成 14 个普通回合，调用公开 `compact_session(session)`，没有直接改动 messages。
3. 确认压缩产生 summary 后修改命令定义为 `Changed live command body`。
4. 用原 run_id、原 input_id、同一原文本再次提交。

**实际证据**

```json
{
  "compaction": {"before_tokens": 20435, "after_tokens": 16422, "mode": "summary", "summary_calls": 1},
  "accepted_before": true,
  "accepted_after": false,
  "historical_count_before_retry": 1,
  "retry_model_calls": 1,
  "historical_count_after_retry": 2,
  "retried_command_body": "Changed live command body"
}
```

原输入事实在有效持久历史中仍有 1 条，查询却返回 None。重试新增一条同 ID 事实及一次模型请求，并执行了后来改变的命令正文。这里没有使用 R02 的预先冻结快照，因此两者根因独立。

**影响与契约**

正常长会话压缩使重试失去冻结语义与幂等保证；同 ID 不同指纹的冲突检测也只受同一个 live 扫描控制。实证覆盖持久会话内压缩后的同指纹重放；恢复会话与不同指纹的后果由相同源码路径导出，未单独计作额外实测结论。

**修复建议**

把接受身份查询与模型上下文表面分离，从会话的有效输入事实恢复/查询身份；压缩只改变模型上下文，不删除已接受身份。沿用既有 SessionStorePort / 原生日志能力，正确保留 reset、历史修订等有效时间线语义，避免把已撤销的输入重新认作当前接受状态。没有持久日志的 Agent 也需在其生命周期内保留原接受事实。增加真实压缩前后、恢复后的重放与冲突验证，不能只测试手工保留旧消息的场景。

### 3C-P02-R01 — P1，新引入：真实父会话的压缩设置没有传给省略/null 类型

**位置**：`box_agent/session_assembly.py:594–600`；实际设置来源为 `box_agent/context_control.py:34–49`，消费为 `box_agent/tools/sub_agent_tool.py:1763–1777,2119–2123`。

**触发**：真实 `AgentSession.open()` 后，经正式 `configure_context(session, auto_compact=False, compact_threshold=0.25)` 设置父策略，再执行未声明压缩字段、或显式给出 `null` 的类型。

**证据**：`3c-types-probe.py` 的 `inherited_compaction` 创建真实 Session，包装实际 `_run_general_loop` 只记录收到的引擎参数，随后继续执行原循环及模型请求。两种类型均观察到：

```json
{"parent":{"auto_compact":false,"compact_threshold":0.25,"token_budget":null},"provider":{"auto_compact":true,"compact_threshold":null},"child":{"auto_compact":true,"compact_threshold":null},"success":true}
```

父设置实际存放在 `session.context_policy`；`AgentSession` 没有 `auto_compact` 和 `compact_threshold` 平铺字段。新增 provider 对不存在字段使用默认值，因此省略/null 的类型也会恢复自动压缩并丢失父阈值。现有 nullable 类型测试直接注入正确的 `ChildParentPolicy`，没有经过真实 Session 接线，所以无法发现此问题。本复现证明实际执行引擎的错误配置，没有把未发生的摘要调用计入证据。

**影响**：破坏 §17 规定的省略/null 继承语义；父设置 `/compact auto off` 或阈值对这些 child 不生效。显式类型设置的局部覆盖仍须保留。

**建议**：从真实 `session.context_policy` 读取当前父压缩开关与阈值，未配置才使用默认值；保留每个 child 独立的引擎与 `ThresholdState`。回归应经 `AgentSession.open` 和 `configure_context`，同时覆盖省略、null、显式覆盖及兄弟隔离。

### 3C-P02-R02 — P1，新引入：fast 把被实际路径上限禁止读取的 Skill 降为不可用引用

**位置**：`box_agent/tools/sub_agent_tool.py:729–754`，尤其 `can_read` 的名称检查及 `include_skill_bodies`；引用内容生成于 `684–708`。

**触发**：类型声明 `execution_profile: fast`、`skills: [method]`、`tools: [read_file]`；当前调用上限为 `sub_agent` 与 `Read(data/**)`；已选择 Skill 在 `skills/method/SKILL.md`。该 Skill 正文很短，完整正文能够放入模型预算，但其路径不在当前 reader 的调用范围内。

**证据**：`fast_unreadable_reference` 经共享 `invoke_tool_once` 执行真实 child 循环，模型第一步请求读取 Skill 路径、第二步返回文本。实际 `Read` 拒绝该路径；两个模型请求始终未包含明确选定的 Skill 正文。保持所有参数和路径上限，仅将 profile 改为 standard 作对照：

| 观察项 | fast | standard |
| --- | --- | --- |
| 真实模型请求数 | 2 | 2 |
| 已选 Skill 正文送模 | 否 | 是 |
| 只有“请读取 Skill”的引用 | 是 | 否 |
| 实际读取返回 `INVOCATION_CAPABILITY_DENIED` | 是 | 是 |
| child 最终返回 success | 是 | 是 |

`can_read` 只判断工具名，没有判断该 reader 是否能读取这组 Skill。新增 fast 分支在预算充足时也直接删除完整正文。调用上限本身仍有效；错误发生在准备服务提供了一组无法按既定上限完成的引用。

**影响**：§17/D36 的明确 Skill 完整输入要求失效。调用者选择的方法未送达模型，且结果没有报告这一准备缺口。

**建议**：只有当前能力、specifier 和相应 Skill/文件范围允许读取所需 Skill 时，才采用引用。不能分页但正文可放入预算时保留完整正文；全文确实超预算时返回既有结构化预算错误。不要为了获得正文扩大 `Read` 范围。验证应保留标准对照、受限路径、合法分页 reader 和无 reader/batch 的完整正文行为。

### 3C-P02-R03 — P1，新引入：checkpoint 在类型能力交集之后加入，空集合被扩大且 descriptor 失真

**位置**：`box_agent/tools/sub_agent_tool.py:1930–1932,1950–1959`；类型请求归一化 `445–470`；descriptor 持久化 `337–347,2013–2019`。

**触发**：类型为 `{"name":"worker","tools":[]}`，调用同时提供一个 `work_items`。没有额外命令调用上限。

**证据**：`checkpoint_type_ceiling` 使用真实 SessionLog 和真实 child 模型请求，重开 child 日志读取 `subagent/descriptor`：

```json
{"success":true,"type_tools":[],"recorded_tools":[],"actual_tools":["sub_agent_checkpoint"]}
```

类型能力已被解析为空，但随后仍加入 checkpoint；持久化快照也在追加之前记录成空集合。将类型改成显式允许 `tools:[sub_agent_checkpoint]`，当前又在查找父工具时返回 `REQUIRED_TOOL_NOT_FOUND`，模型调用数为 0。这说明 child-owned 工具没有被完整接入类型能力解析。

**契约依据**：§17/D36 要求类型上限和显式空集合保持其语义，descriptor 记录实际能力；§16 明确 checkpoint 不享受发现/路由入口豁免。现有 handoff 测试使用 `tools=[]` 并期待成功，不能作为类型上限之外自动加工具的契约。主审核对的当前可读取契约没有此项豁免；不声称已读取缺失的本机历史决定，按现行契约定级。

**影响**：类型上限与实际模型工具不一致，空集合失效，descriptor/handoff 的“实际能力”缺少真实提供的工具。

**建议**：将 work_items 必需的 checkpoint 纳入 child-owned 工具解析、类型/显式请求/当前调用上限验证以及最终能力快照。受限类型或请求不允许 checkpoint 时，启动模型前返回现有 `CAPABILITY_CONSTRAINT_CONFLICT`；允许时不能因它不在父原始工具表而错误返回缺失工具。保留未受新类型/调用上限约束的原委派行为。补充空集合拒绝、合法 checkpoint 声明、实际 request 与 descriptor 一致、handoff 恢复不扩权的验证。

### HOST-01 · P1 · 新引入：交互MCP非法尾参改变实际写入范围

位置：`box_agent/cli_commands.py:909–926`。

`/mcp`仅用匹配末尾合法值的正则提取scope。带未知尾参时正则不匹配，或scope值拼错时，代码保留默认user；随后非add动作只消费前两个字段，静默忽略其余文本。

隔离真实用户/项目文件均配置同名same服务器，走生产CommandController.dispatch → manage_mcp → 配置文件事务，MCP连接禁用。分别输入 `/mcp remove same --scope project extra`、`/mcp remove same --scope projec`，两次均返回success，用户文件的same被删除，项目文件same保留。没有模拟配置写入，没有外部命令或模型调用。

修复要求：先完整验证action、参数数量及scope旗标，再执行任何写入；非法、重复、缺值或多余参数均明确拒绝。保留合法user/project选择、JSON原文和显式@FILE，以及原status/enable/disable/reconnect。优先复用共享解析规则，不能先fallback到user再处理错误。

复现脚本：仓库外 `3c-cli-scope-probe.py`。两次输出均为`error:null,user_servers:[],project_servers:[same]`。

### T03-06 / P2：16 MiB 总载荷限制漏计文本

位置：`box_agent/mcp_input_resources.py` 的 `freeze_mcp_resources` 全部内容累计与最终校验。interfaces §15.3 要求整次去重读取的返回内容合计不超过16 MiB；实现分别检查文本4 MiB、blob16 MiB，没有合并总量。

主会话用纯内存 fixture 返回两个不同8 MiB二进制和1 MiB文本，调用真实冻结、SessionResourceStore发布与接纳。输出为 `payload_bytes=17825792, contract_limit=16777216, accepted=true`。没有外部服务或模型请求。问题为T03新增，属于已构造的混合载荷边界错误。

修复要求：唯一资源读取的UTF-8文本字节和解码后二进制共同计入16 MiB总额；保持独立4 MiB文本限制、重复URI只读取一次以及图片投影数量规则。超额不得部分发布资源或修改输入事实。

### T03-07 / P1：直接 Agent 在资源发布期间关闭后仍追加输入事实

位置：`box_agent/agent.py:1090–1100,1135–1183`，以及 `PreparedResourceBatch.publish/accept` 的owner关闭检查。直接公开 `Agent.aadd_user_message` 在资源发布后才追加用户消息，最后 `accept` 才检测store关闭；`Agent.aclose` 没有收束准备中的输入。3b已修复的Session.close不能覆盖直接Agent入口。

主会话创建真实Agent与资源store，资源读取为本地文本fixture，不使用LLM或持久日志。屏障包装真实publish并在其完成后暂停；此时await Agent.aclose返回，再放行输入。结果为 `store_closed=true,new_user_messages=1,input_error={type:ProjectMCPError,code:MCP_OWNER_CLOSED}`。用户历史在关闭后改变，调用者同时收到失败。这不是单纯推测来源撤销会使已冻结事实失效，也未声称正常Session.close仍有该缺陷。

修复要求：直接Agent输入准备和关闭共享生命周期归属；关闭期间新输入不得进入，关闭返回前收束已有准备；失败/取消不能留下未接纳资源或用户事实。保持同步、Session和直接SDK既有入口。不能只把资源授权提前到持久追加之前而留下追加失败时的已授权资源。此为T03异步资源准备新路径的生命周期缺口，交P01唯一agent.py作者集中修复。

## 建议修复

无独立P3项。上列建议均对应已复现缺陷，不增设风格重构。

## 既有问题

### T03-E01 / P1 / 既有：user scope 的交互 MCP 变更在异步输入准备期间仍可执行

**位置**：`box_agent/terminal_mcp.py:123–125`、user 变更分支约 `203–204`；对照 `box_agent/agent_session.py:126–142` 的 `_preparing_input` 及共享 `session_configuration_change`。

**确定触发场景**：真实 `AgentSession.add_user_input` 已进入 `UserPromptSubmit` 异步 Hook，尚未接纳；此时 `_preparing_input=True`，但 `turn_active=False`、`run_handle.is_active=False`。另一宿主管理请求对 user scope 执行 `remove`。

**已取得证据**：`3c-mcp-management-probes.py` 使用真实会话和 user 配置文件，MCP 启动关闭、模型为本地替身。结果：

```text
before = {preparing: true, turn_active: false, run_active: false}
remove result.success = true
servers_after = {}
```

调用确实删除 user 配置，且回复成功。`_idle` 只检查运行状态，未使用共享输入准备/宿主配置互斥门。T03 project scope 分支已接共享门，不应把 project 分支也描述为同样缺失。

**来源**：该 user scope `_idle` 逻辑在 T03 历史改动之前已存在；本轮只证实既有缺口，不记作新引入问题。

**最小修复建议**：user scope 变更也使用共享会话空闲和配置变更互斥门，覆盖 `_preparing_input` 以及等待后的重验；保留全局管理锁。只读 status/list/get 不因该修复受限。

**建议回归位置**：`tests/test_terminal_mcp.py` 或共享 MCP 管理回归模块，使用真实 Session 输入准备屏障，覆盖变更拒绝与只读可用。

## 验证证据

| 范围 | 本轮实际执行 | 结果 |
| --- | --- | --- |
| T03 MCP | mcp_config_tool、mcp_configuration、mcp_input_resources、project_mcp、owned_resources、project_mcp_process六模块 | 86通过，22.27秒 |
| P01 命令 | custom_commands、custom_command_process、invocation_capabilities、invocation_model_policy、sdk、agent_session_persistence、tool_engine_compatibility七模块 | 198通过/1跳过，17.45秒 |
| P02 类型 | agent_types、sub_agent_types、sub_agent_tool、control_paths、managed_kernel_services五模块 | 151通过，5.48秒 |
| 宿主 | command_entrypoints、cli_commands、run_api、preflight、acp_memory_logging全模块；acp上传图片与MCP重发现两个节点 | 249通过，13.77秒 |

合计684通过、1跳过；Linux Python3.12.16。跳过为旧投影兼容测试缺旧git对象3e83bb3b287e244dd1a2887fd4bc14be2eb19e32，不记通过。上述既有回归均未覆盖新复现场景；各发现有独立实际调用证据。未执行真实Office或物理Windows界面验证。3b的修正源CI49120665030仍运行，不能据旧源结果称其通过；Windows既有H03、环境H07和PPT未定位H08继续单列。

复现使用仓库外临时目录、合成配置、本地服务替身或离线模型，未访问生产凭据。MCP已知配置脱敏只使用测试占位值。T03-02的ACP receipt后果为明确源码推导，非该路径端到端实测。正常默认MCP配置的terminal/offline写锁经实测互斥；未将函数名称不同误报为锁错误。P02的child task不经过MCP输入freeze，Skill provider不可用时实际拒绝，两个候选已排除。P01未取得Skill目录冲突的可构造错误，未列缺陷。

## 结论

要求修改。75条本批主责覆盖与必要消费者审查已完成；15项确认问题先完整报告，再集中修复并执行相称验证。报告推送不意味着里程碑完成；本批修复完成时立即更新milestones并推送。整体审查尚未开始，5a推送检查点后才启动；修复不追加第二轮审查。

## 逐路径覆盖

### T03 / MCP：17路径

| 路径 | 当前全文范围 | 历史及语义审查内容 | 本路径结论 |
| --- | --- | --- | --- |
| `box_agent/acp/mcp_apps.py` | 1–819 | owner 参数接入、历史快照、当前连接绑定、connector request-local 选择、App 资源回退、授权、取消、持久 receipt 与 followup | T03-02 的 receipt 下游影响；其余已读路径未确认独立问题 |
| `box_agent/mcp_configuration.py` | 1–108 | user/project 路径、显式 JSON/@FILE、共享字段验证、list/get 脱敏、锁内读改写、原子写及异步取消边界 | 未确认独立问题；共享验证器问题见 T03-03 |
| `box_agent/mcp_input_resources.py` | 1–358 | 引用解析、去重、文本/blob/图片校验、store 所有权、哈希路径与 grants、发布/接受/丢弃、恢复与 fork、SessionLog 修订 | T03-04；主会话补齐总载荷和直接Agent关闭核对，见T03-06/07 |
| `box_agent/project_mcp.py` | 1–598 | 全部来源快照、protected names、批准指纹、复合目录、无效初始状态、同 ID rebind、重连/网络恢复、关闭、审批/reload、工具与普通资源调用 | T03-01/03/05；T03-02 调用上下游 |
| `box_agent/terminal_mcp.py` | 1–366 | 新 scope/list/get 分派、project 共享服务、user 旧管理、路径锁、连接状态与保存事实 | T03-E01；正常路径锁实测互斥；CLI 原始字符串 scope 解析由 root 独立报告 |
| `box_agent/tools/file/read_tool.py` | 1–480 | 新精确 input resource grant 分支；已有路径规范化、权限、文件类型、摘要/读取及大小处理 | 未确认独立问题；对应 PermissionEngine 上下游与 P02 交叉核对 |
| `box_agent/tools/mcp_config_format.py` | 1–122 | 已知字段验证、变量运行副本展开、缺失变量诊断、配置与错误脱敏 | T03-03；借入连接未调用脱敏的问题归 T03-05，未归咎本函数 |
| `box_agent/tools/mcp_config_tool.py` | 1–448 | 原生模型 add/update/remove/enable/disable 的 full/宿主保护边界；只读、browser 会话动作；配置保留与原子保存 | 未确认独立问题 |
| `box_agent/tools/mcp_loader.py` | 1–4429 | 全文包含 transport/auth、配置/凭据来源、全局 registry、会话构造、catalog generation、资源 capability、工具调用与恢复、App admission、进程与网络关闭；历史 owner/resource/redaction 接缝逐一对齐 | T03-02；T03-05 的实际连接诊断配置上下游；未确认其他独立问题 |
| `box_agent/tools/mcp_tool_search.py` | 1–1446 | 当前 capability ceiling、权限/connector 过滤、激活及引用、稳定定义交付、generation、child 继承与实际调用验证、历史收束 | 未确认独立问题；child task 不进入 MCP 输入准备的候选由 P02 排除 |
| `box_agent/tools/setup.py` | 1–1096 | 全文工具装配、global loading、源配置接线、保留入口/工具同步、McpConfigTool 会话复制及 full 权限绑定、子代理工具准备 | 未确认独立问题 |
| `tests/test_mcp_config_tool.py` | 1–416 | 全部现有测试与本批 full 显式授权 fixture 变更，核对覆盖的行为与断言 | 已读并纳入 86 passed；不能覆盖上述 runtime 新问题 |
| `tests/test_mcp_configuration.py` | 1–112 | 离线 scope、保护、字段/文件写入及原生工具边界 | 已读并纳入 86 passed；缺非法容器 type/transport 的验证回归 |
| `tests/test_mcp_input_resources.py` | 1–517 | 引用边界、数量/字节、重复 URI、blob hash、图片、准备/发布取消、接受失败、伪造 context | 已读并纳入 86 passed；缺本地 file image 与 MCP image 混合回归 |
| `tests/test_project_mcp.py` | 1–465 | owner/source、批准、绑定、资源、generation、调用接缝及当前 reload 行为 | 已读并纳入 86 passed；缺本报告对应取消/App/脱敏场景 |
| `tests/test_project_mcp_owned_resources.py` | 1–186 | owned store、持久/SDK、恢复和 fork 所有权相关回归 | 已读并纳入 86 passed；未将测试通过扩大为所有接纳时序已验证 |
| `tests/test_project_mcp_process.py` | 1–286 | 真实离线 CLI；ACP 两工作区资源-only stdio 服务、批准/撤销、同 ID 重放、恢复与关闭 | 已读并纳入 86 passed；使用本地假服务和模型，不是生产远端验证 |

### P01 / 命令：19路径

| 路径 | 当前实现 / 历史差异及真实消费检查 | 结论 |
| --- | --- | --- |
| `box_agent/custom_commands.py` | 全模块；双来源覆盖、casefold 重名、保留名/Skill 冲突、严格 YAML 与字段、文件/数量限制、原始 args、CRLF、1 MiB 替换前预算、不可变 JSON 快照与解析；对应创建历史 | R01；R02 的内部快照校验链 |
| `box_agent/invocation_capabilities.py` | 全模块；规则组交集、None 与空集合、工作区路径、实际参数、native 访问入口例外、ContextVar 包装及关闭恢复 | 未确认额外缺陷 |
| `box_agent/llm/invocation_policy.py` | 全模块；当前模型/候选池约束、局部 clone、关联信息、真实 effort 能力、default thinking、快照与事件边界 | 未确认额外缺陷 |
| `tests/test_custom_command_process.py` | 全模块；独立进程命令目录/冻结行为，核对 fixture 与断言；已执行 | 未覆盖 R01 的解析深度隔离 |
| `tests/test_custom_commands.py` | 全模块；源覆盖、保留名、Skill 冲突、前言、结构化 blocks、参数原文、展开限额/冻结快照；已执行 | 未覆盖提供快照后宿主分配 ID |
| `tests/test_invocation_capabilities.py` | 全模块；真实 invoke、参数规则、缓存准备对象、动态入口、Hook 改写再核验、上限交集；已执行 | 未确认额外缺陷 |
| `tests/test_invocation_model_policy.py` | 全模块；真实 provider 请求字段、自动池/手动锁、并行上下文与 aclose；已执行 | 未确认额外缺陷 |
| `box_agent/agent.py` | P01 全输入接纳/同步拒绝链、工程服务绑定、恢复入口、prepared facts、Hook/附件顺序、continuation、注入入口、RunOptions、真实 run_events 的局部 model/capabilities 包装及 finally；对照两次历史改动 | R03；R02 接受身份消费 |
| `box_agent/agent_run.py` | 运行所有权、事件/控制收发、结构化 INJECT_MESSAGE 异步入口、取消/完成与关闭；包括历史从同步注入改为 awaited asubmit | 未确认额外缺陷 |
| `box_agent/agent_service.py` | 全模块；busy/closed 判断、宿主原身份、重放、输入准备、run handle 保留、current_turn_text 与冻结调用传递 | R02、R03 的可达执行入口 |
| `box_agent/agent_session.py` | Session 创建/恢复、异步输入准备所有权、default thinking provider、run 激活、关闭取消/回执/资源释放；核对 P01/P02/T03 接线历史 | 未确认额外缺陷 |
| `box_agent/injections.py` | 全模块；同步/异步注入、同 ID 锁和去重、活动命令局部选项拒绝、原始/有效输入事实、准备资源发布与取消/丢弃、应用阶段 | 未确认额外缺陷；共享接受查询受 R03 影响 |
| `box_agent/input_preparation.py` | 全模块；原身份先查、目录及 invocable 筛选、冻结快照、model 预校验、block/context/files、资源冻结、事实 ID/指纹 | R01、R02、R03 的共有入口 |
| `box_agent/tools/engine/contracts.py` | 全模块；PreparedTools 的 cached 定义、native transport、routed ref、工具身份/owner/schema、严格参数解码及最终 validate | 未确认额外缺陷 |
| `box_agent/tools/engine/execution.py` | 真实 invoke、normalized arguments 后上限复核、执行/流式、budget 未执行释放、allow/ask/deny、permission retry 与实际调用边界 | 未确认额外缺陷 |
| `box_agent/tools/engine/preparation.py` | 全模块；可见 schema 与实装工具一致、stable/deferred 目录、可用交集与 native transport 筛选 | 未确认额外缺陷 |
| `tests/test_sdk.py` | 全模块及历史 fixture 变化；AgentClient 正常/取消/授权/注入/语言提示/continuation 接线；已执行 | 原 fixture 只覆盖不带 command_invocation 情形，未发现 R02 |
| `tests/test_agent_session_persistence.py` | 当前持久/restore/compaction/输入编号/兼容 store 相关测试及 fbab890 的资源归属断言；已执行整个模块 | 未覆盖压缩后原命令 ID 重放，见 R03；旧版本投影 1 skip |
| `tests/test_tool_engine_compatibility.py` | setup / schema / 原调用兼容与 P02 agent_type schema 增量、引擎真实准备路径；已执行整个模块 | 未确认额外缺陷 |

### P02 / 类型：17路径

| 主责路径 | 本功能审查内容 | 结果 |
| --- | --- | --- |
| `box_agent/agent_types.py` | 全部纯值字段、冻结 dataclass、JSON 往返与嵌套 tuple 恢复、ChildParentPolicy 默认值 | 已覆盖；无独立发现 |
| `box_agent/tools/sub_agent_tool.py` | 全部类型实际接线；tools/skills 默认和交集；两真实策略；局部模型/effort/压缩；父 scope；WriteScopedTool；模型预算；descriptor；32 项、一次恢复、权限重验；浏览器/Python/日志取消清理 | 已覆盖；R02/R03；R01 的消费 |
| `tests/test_agent_types.py` | 声明来源/继承链/revision、null/省略/空、非法类型、内置别名及项目权限限制 | 已读并通过 |
| `tests/test_sub_agent_tool.py` | 历史 schema 增加 agent_type；跨读原两策略、显式/省略工具、Skill 完整输入与范围、权限重试、写范围、取消/日志、并行及浏览器归属用例 | 已覆盖本功能及相关既有测试；模块通过 |
| `tests/test_sub_agent_types.py` | 完整新类型用例；真实两模型请求；empty/null；无 reader/batch；路径 specifier；独立压缩；handoff 类型冻结、Skill 根/闭包、撤销与预算重验；descriptor | 已读并通过；指出 R01 接线及 R02/R03 测试盲区 |
| `box_agent/agent_profiles.py` | Registry 三格式、内置保留、来源覆盖、继承声明与 revision；现有 profile 过滤/Skill 范围；MCP 来源过滤接缝；抽出执行策略逻辑 | 已覆盖；未增加独立发现 |
| `box_agent/compact_policy.py` | 完整迁移与参数验证；独立 ThresholdState、早阈值、禁止自动压缩、保留策略消息 | 已覆盖；R01 不在本模块算法 |
| `box_agent/context_control.py` | 完整迁移调用与真实 context_policy 存储/读取；manual/auto 接线 | 已覆盖；R01 事实来源 |
| `box_agent/execution_profile.py` | 全部中立策略常量、normalize、Skill blocked 与 policy message 恢复 | 已覆盖；无独立发现 |
| `box_agent/llm/llm_wrapper.py` | 新 reasoning policy 克隆/互斥清理；实际 for_model 与 SessionBoundLLM 关联/限制/请求转发 | 已覆盖本功能；无独立发现 |
| `box_agent/session_assembly.py` | 全文及类型绑定实际路径；准备/借用资源、父策略、MCP rebind 与 cleanup、Skill/prompt 装配 | 已覆盖；R01 |
| `box_agent/session_context.py` | 全部 SessionOptions/HostBindings/RunContext；mcp_config 关键字字段及现有构造兼容 | 已覆盖；无独立发现 |
| `box_agent/session_control.py` | 历史变化及实际配置串行/idle 边界、MCP snapshot/reload/config 管理与 fork owned resource 接缝 | 已覆盖；T03 交叉读 |
| `box_agent/tools/control_paths.py` | 全文；宿主 MCP 来源路径、上下文 owned 资源只读、shell/直接写保护顺序 | 已覆盖；与 T03 同步，控制测试通过 |
| `box_agent/tools/permissions.py` | 3c 变更及 PermissionEngine 实际读取/写入顺序；GrantStore 精确文件/hash/只读授权、祖先写入保护与继承 | 已覆盖相关接缝；T03 交叉读 |
| `tests/test_control_paths.py` | 全部 host control、直接工具、shell、别名、Jupyter audit 与 full 模式断言 | 已读并通过 |
| `tests/test_managed_kernel_services.py` | 全部 managed services identity、真实执行、旧 hooks、early close、错误归属；MCP exposure 真实对象修正 | 已读并通过 |

必要跨读：`agent.py`/`agent_session.py` 的真实类型 provider 与当前策略；`invocation_capabilities.py` 的嵌套交集和 specifier 执行；`llm/invocation_policy.py` 与 `model_routing.py` 的局部选择/冻结重验；`tools/sub_agent_capabilities.py` 的原解析与 capability resolver；`tools/sub_agent_handoff.py` 的工作项/完成状态；`tools/mcp_tool_search.py:975–1005` 的继承与 child-local exposure；共享 `Tool.invoke`/schema validation。MCP 来源/普通资源与 P01 命令/模型由各主责 reviewer 完成，本组记录实际消费交界。

### 宿主：22路径

| 路径 | 已审查内容 |
| --- | --- |
| `.github/workflows/ci.yml` | 3c相关既有测试在三平台terminal接线；原主集及条件范围保持 |
| `box_agent/acp/__init__.py` | 复合MCP目录同步、available commands发布、原输入身份/异步冻结、历史编辑前置准备、接纳、scope管理RPC错误与空闲归属、network_state按owner传播 |
| `box_agent/api/run.py` | CommandInvocation纯JSON验证、原指纹匹配及旧DTO形状；身份丢失根因交P01统一 |
| `box_agent/cli.py` | 现代/legacy命令冻结、附件/原始参数与真实RunRequest接线、无头共享入口、离线MCP配置与显式来源 |
| `box_agent/cli_commands.py` | 目录/保留命令、冻结完整输入、局部模型验证、原Skill入口、MCP scope与原JSON处理；HOST-01 |
| `box_agent/cli_input.py` | 普通MCP引用从文件扫描中排除，实际文件与额外目录解析、附件顺序 |
| `box_agent/terminal_models.py` | effort纯逻辑迁移后的原宿主消费、原生capability和当前选择保持 |
| `docs/data-model.md` | MCP来源、命令/类型纯值快照、输入事实/owner及当前日志字段 |
| `docs/decisions.md` | D34/D35/D36及原生身份、能力上限、两策略和来源归属约束 |
| `docs/dev-core.md` | T03/P01/P02任务、验收、只读审查和既有CI标准 |
| `docs/dev-plan1.md` | 本批历史范围/后端边界、批次顺序及H03/H04/H08验证缺口；不是新的CI成功证明 |
| `docs/interfaces.md` | §15–17全部规范及实际CLI/ACP/SDK入口、机器码、重放与能力交集 |
| `docs/review/dev-plan1-supplement-baseline.md` | 本批增量只登记既有Windows诊断运行；不将历史结果当当前通过 |
| `docs/ui.md` | MCP scope与自定义命令/类型服务约束，新增选择器/面板仍归U任务 |
| `general_review/ci/changed_scopes.py` | 新功能和回归路径触发范围与工作流实际选择一致 |
| `tests/fixtures/request_footprint.json` | 本批增加agent_type参数的工具结构指纹变化，固定模板不在本批修改范围 |
| `tests/test_acp.py` | 结构化图片异步接纳与事实身份、项目复合目录发现/调用回归 |
| `tests/test_acp_memory_logging.py` | 异步准备后的错误日志脱敏与prompt保留清理 |
| `tests/test_cli_commands.py` | 真实分派适配及配置/别名回归，缺非法MCP尾参守卫由HOST-01补足 |
| `tests/test_command_entrypoints.py` | RunRequest/CLI完整输入冻结、已接纳重放、局部选项/活动注入、MCP引用回归 |
| `tests/test_preflight.py` | 各批相关测试触发及三平台执行接线守卫 |
| `tests/test_run_api.py` | 新异步输入接口兼容、运行身份和事件/结束路径回归 |

## 一次集中修复与验收

完整报告已先行推送`f0cac4f9bcddabf3c3aa4f208c74bed219859e67`。随后按全部15项集中修复；本节为该轮修复与验证记录，没有开展第二轮审查。milestones与T03/P01/P02任务状态随本批完成立即更新。

| 问题 | 已完成处理 |
| --- | --- |
| T03-01 | 审批回滚冲突保留原取消和完整因果链，CAS继续保住合法后写；跨Python断言沿D54检查cause/context可达性，不要求最外层直接cause |
| T03-02 | owner在实际session/lease通过dispatch检查后回传发送实例，复用未发送、会话拒绝、丢回复分类；收到业务错误仍按业务错误，无自动重试 |
| T03-03 | type/transport先验证字符串类型，非法JSON形状只关闭本会话MCP并提供修复诊断，普通输入继续可用 |
| T03-04 | 成功冻结MCP图片时同步调整后续本地文件图片索引；inline索引、重复引用关系与失败零发布保持 |
| T03-05 | 资源错误使用本次实际connection的诊断配置脱敏，包含owned/global/connector来源 |
| T03-06 | 唯一server/URI返回的文本UTF-8与解码二进制共同计入16 MiB；精确边界允许，17 MiB混合输入拒绝且不残留资源 |
| T03-07 | 直接Agent普通输入、ainject/asubmit按每次操作完成信号收束；关闭去重取消Task、等待清理，丢弃未应用队列，再关owner；Session共享关闭锁并保留SessionEnd/plugin顺序。持久已提交事实和授权保持，追加失败无残留授权 |
| P01-R01 | YAML解析深度错误变为单定义COMMAND_FRONTMATTER_INVALID，不回退坏项目同名项，不阻断其他定义和普通输入 |
| P01-R02 | 冻结内容绑定当前宿主input_id；null快照继续可用，双方非空冲突在接受前报错，调用者快照保持不变 |
| P01-R03 | native/custom事件Store复用有效原历史查询；无可读历史的Store和直接Agent在实例内保留接受事实；压缩保留身份，clear/restore/历史修订及队列回执遵守有效时间线 |
| 3C-P02-R01 | 从真实context_policy继承当前压缩开关和阈值，类型显式覆盖仅作用于本child，各child状态独立 |
| 3C-P02-R02 | fast按实际Skill/文件读取能力核对全部显式Skill与依赖；不可读则提供完整正文并沿原预算检查，不扩大路径权限 |
| 3C-P02-R03 | checkpoint作为child-owned能力先校验类型、显式请求及当前上限；合法声明可执行，实际工具、descriptor/handoff一致，恢复重验当前上限 |
| HOST-01 | 完整解析动作参数和尾部scope后才管理配置，非法/重复/缺值/多余参数零写入；JSON内部字面内容及显式带空格文件输入保持 |
| T03-E01（既有） | user scope在全局管理锁之后进入会话配置门并重新检查准备期忙状态；只读管理不受限 |

规格同步为D63/D64/D65、interfaces§15–17、data-model§4；不新增公开RPC、配置键或日志schema，不改固定提示词模板。

| 修复验证 | 实际结果 |
| --- | --- |
| MCP七个相关模块 | 233通过，40.44秒；含30个新增回归及增强的失败原子性用例 |
| MCP取消跨版本断言调整 | 仅该节点1通过，1.54秒；产品代码未变，不重新运行完整组 |
| 子代理七模块 | 289通过，8.77秒；含真实Session策略继承、模型请求与读取、checkpoint合法执行及handoff重验 |
| 命令/输入十三模块 | 338通过/1跳过，31.52秒；首次焦点89通过，7.50秒 |
| 最后关闭/注入接线后的八模块 | 223通过/1跳过，37.32秒；原生/自定义Store/直接Agent真实压缩、并发准备、提交边界、预入队关闭与旧输入行为 |
| CLI解析 | 首次模块126通过/2失败（测试用户文件错误放在BOX_AGENT_HOME外）；夹具改到真实合法home后，24个新增MCP用例全过，2.49秒；原104个其他节点此前已通过，未缩减任何断言 |
| MCP Apps、ACP Apps、架构边界、请求结构及预检五模块 | 310通过，173.88秒；该组在最后输入生命周期修改之前开始，不能代替最终八模块和精确提交CI |
| 编译与构建 | bash general_review/ci/preflight.sh --skip-tests成功，锁定依赖检查、compileall、sdist/wheel构建均通过；该命令不执行全量测试 |

各定向组有重叠，不相加伪造唯一用例总数。唯一历史兼容skip因旧Git对象缺失；MCP图片夹具的动态可选属性monkeypatch问题已修，包含在最终233通过中。全部验证使用合成数据或本地进程，真实Office与完整Windows证据保持独立。

恢复边界：提供有效原历史的存储可在新Agent实例中恢复旧接受身份；只实现最小写入Port、没有原历史读取能力的Store只能保留当前实例事实，不能从压缩表面还原缺失记录。原生恢复、撤销历史、同ID重放均有实际回归。B32/H08和环境H07仍留给已安排的整体审查，不因本批通过而关闭。

本批修复完成；精确提交后的完整CI将单列收集，有具体失败在同轮修正。4a、5a和整体审查尚未开始。

### 并发文档接续

推送前发现main新增a53fe06（仅13份文档），含05864来源的3b完整审查、D57–D62及待合并源码记录。本轮保留该提交全部新增报告和规范；3c原D57–D59改用空闲编号D63–D65，避免覆盖历史。产品/测试候选未因该文档合并改变，原定向验证与preflight仍对应同一产品候选。3b的D62源码整合保持未完成标识，将在后续批次前按已有报告接续处理，不能把规范先行当作源码已修。


### D66同源集成与门禁接续

6413的后续Linux主集四个FakeAgent初始化失败已在b74保留原断言修正。D66在当前MCP源码补齐D58取消诊断控制流，完整保留本报告十五项修复、实际发送分类、连接级脱敏和原测试；旧冻结MCP及child候选会回退3c的部分均未采用。八参数取消/普通错误与后写/owner/CAS回归先在原源3失败/5通过，修复后包含在571通过/1跳过组。D66对输入/CLI/child交叉路径的裁决以及b74精确CI的九项已定位失败详见[3b中央报告D66节](dev-plan1-3b-review.md#d66-候选接续与已定位门禁修复)，不追加第二轮审查，3c里程碑保持完成。

### D67与dda后续验收

以上dda新增的D66接续及本报告全部十五项原发现、分级、固定锚点和6413验证保持原文。当前正常整合保留dda的MCP取消诊断与八参数回归，再接续D60 child前置能力拒绝的零确认标记及D67实际调用硬额度归属；不恢复会删除3c能力上限或transport/脱敏的旧候选，不新增完整审查。

本会话未发布十六路径候选的同源16项集成、86参数302项收集及H07未通过边界仅证明其精确版本；dda既有571/82等结果同样不外推当前合并。dda真实Windows focused另取得native夹具`unverifiable`文案失败，1失败/286通过/6跳过/1警告，原e35候选按Windows实际drive-root与POSIX不可验证分支分别修正严格夹具断言，Linux七参数包含在该版同源35通过内；0cd的空提取unverifiable前提随后保留，并以独立drive-root参数接续真实平台覆盖，产品权限未变，完整terminal当时仍在途。最终90参数实际收集320项、67触发全通过，只是接线证据，仍待普通推送的精确源CI。当前接续、来源映射及最终同源结果见[3b D67记录](dev-plan1-3b-review.md#d67与dda来源的同轮接续)与[进度](../dev-plan1.md)；3c十五项集中修复已经发布，最终交叉验收依本次精确源CI，不将候选或收集计作原生通过。

0cd接续前相对dda的11条执行/CI候选与同源验证摘要见`7e1f8d529c7849451acef766b6c0261b995f1a75`；两产品、七测试、两CI的必要35项及90参数320项收集不改写以上已发布版本结果。

0cd后续仅修改native夹具与两文档，原文保留；最终以空提取unverifiable前提加独立drive-root参数正常融合，两个必要参数2通过，原90选择重新收集321项、67触发全通过。产品/其余候选不变，先前35项只绑定旧e35夹具；没有追加3c审查，最终CI按新提交记录。

0cd唯一测试接续与实际2项、90参数321项收集/67触发的精确证据为`26730b05191983fd7e08a638190d123101b510a6`；仅替换原11清单中的native候选，其余十份执行/CI候选不变。

该唯一增量的完整逐case与接线收据为`6f7bb7450c73cdb8f21d8b119fd80bfc0feb04b2`，原35项完整收据`a4bc05b50bb136922a4a76c026909ef18211d563`继续绑定其先前版本。
