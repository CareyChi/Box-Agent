# 5a：X16 文档对照与验收修复审查

## 必须修复（P0–P2）

本轮对应 `7daafd1` 文档补全与 `714f972` 验收修复，共 13 条主责路径。初始绑定 `bf7e18d`，4A-CI-01 的夹具问题修复并取得当前 Linux 门禁后，从原检查点继续同一轮只读审查；各组完成时绑定 `ce7d6f53dedc84f5d6bc90d0314b4c8788481522`；随后正常纳入纯文档后继 `f857728cdffa0c6732b7f8e5585509d2776529da`（完整差异已读，root 的决策/进度两篇同步续接，其他主责材料不变），执行源为 `802f8e34a82e03590bdccab69a2ccd7ea05d1d60`。本文先发布完整发现及最小修复规格，再进入一次集中修复。

### 5A-UI-01：legacy 清空会话后丢失所选 Agent 策略（P1，既有实现问题，本批验收声明暴露）

- 位置：`box_agent/cli.py:3198–3220`，`box_agent/agent.py:1613–1631`；错误验收声明在 `docs/ui-checklist.md` 的 X16-5.4-027、X16-6-051、X16-6-052。
- 场景：同一个 legacy 交互会话已选 Agent，在空闲状态执行 `/clear` 或 `/clear_all` 后立即再发普通请求。`clear_history` 同时移除运行策略，两个分支均未恢复；新版入口调用既有 `restore_current_policy`。
- 证据：真实 `cli.run_agent` 与 loopback provider 的四组对照均收到清空前后两次请求，退出码均为 0。旧输入在两入口均移除，新输入均交付；modern 的两次清空保留策略，legacy 的两次清空均丢失策略。不是仅断言恢复方法被调用，也不依赖重开新会话。
- 修复规格：两个 legacy 清空分支在成功清空后调用现有策略恢复逻辑，沿用当前会话选中 Agent 与既有 helper。保留各自历史/沙箱清理语义，不新增策略存储、补偿框架或执行循环。补真实下一次 provider 请求的回归；modern 作为对照。清单按实际覆盖修正。

### 5A-IFACE-01：`llm/prompt` 未区分业务返回与协议错误（P2，既有文档）

- 位置：`docs/interfaces.md:244`；实现链为 `box_agent/acp/__init__.py` 的 `_run_llm_prompt`、`_utility_llm_for_meta`、`_normalize_llm_binding`，以及已安装 ACP 0.12.1 的路由与连接层。
- 场景：有效扩展请求携带非法 `_meta.llm_binding.source` 或 `maxTokens: 0`，归一化在业务捕获范围之前抛错。实际 wire method 是 `_llm/prompt`，收到 JSON-RPC 顶层 `error`，不是 `result.error`。
- 证据：真实 `build_agent_router` 与 `Connection._run_request` 的内存传输捕获：正常请求返回 `result.text/usage` 且调用 LLM 一次；空 prompt 返回 `result.error`、`invalid_args` 且零模型调用；两种非法 binding 均为顶层 `error.code=-32603`，零模型调用。
- 修复规格：仅更正文档的错误层级与示例，分别说明业务返回对象内的 `error` 和 JSON-RPC 顶层错误；原表的成功字段保留。不修改共享归一化器、SDK 或错误协议。原文在 7da 之前已存在，不能计作 7da 新增产品回归。

### 5A-UI-02：资源卸载详情的验收记录遗漏实际界面缺口（P2，新验收记录）

- 位置：`docs/ui-checklist.md:430`，X16-4.9-006；真实 CLI 的 `_toggle_terminal_details`、`_read_compaction_summary` 与 renderer 消费链。
- 场景：历史已有摘要锚点，随后只有 `resource_shedding`，触发 Ctrl+O。默认输出及公开事件中的当前指标正确，但 CLI helper 读取旧摘要，详情出现旧内容且省略本次卸载指标。
- 证据：真实公开事件、renderer 与 CLI helper 的三组隔离对照中，无旧锚点的 helper 与直接 renderer 对照均展示当前指标；含旧锚点的 helper 展示旧摘要。事件本身不变。构造的计量数值只用于验证路由，不当作真实 token benchmark；合法生产路径会保留旧摘要锚点。
- 本批处理规格：更正 X16 行为“默认输出已证实，含旧摘要时的详情存在 U14 缺口”，加入 H10 的明确追踪。当前用户范围不实施 U/W，因此不修改 renderer、快捷键或详情 UI，不把后端卸载事件改坏来适配显示。4a 已完成的实际卸载计量修复保持其原来源。

## 建议修复（P3）

本轮选择一并处理以下四项确定的文字问题，不为这些文字改动添加镜像实现的测试。

| ID | 来源与位置 | 可构造的误读 / 已读事实 | 最小处理 |
| --- | --- | --- | --- |
| 5A-DATA-01 | 既有；`docs/data-model.md:37` | `<home>/workspace` 被写成所有入口的默认值；核心无显式 profile 时为 `./workspace`，显式 profile 使用其 state 路径，CLI 未指定 `--workspace` 默认当前目录 | 限定表格适用范围并列明实际入口默认值；不改产品 |
| 5A-UI-03 | 既有；`docs/ui.md:233` | 离线子命令与斜杠命令被写为语法一致；config/provider、sessions 的显式 ID 与 purge 确认形式实际不同 | 说明共享能力与解析入口，具体参数以对应命令为准 |
| 5A-UI-04 | 新清单；X16-6.4-003，`docs/ui-checklist.md:854` | 文档声称所有保留名均参数化验证；实际测试只选 help/todos/info/adddir/q 等代表值，而运行时由共享目录保护全部名字 | 区分完整运行时保护与代表性测试覆盖，不增加大批同构用例 |
| 5A-UI-05 | 既有；`box_agent/cli.py:1437` | install-node help 写 macOS only，实际 `runtime.py:614–626` 分派 macOS、Windows、Linux | 澄清 help 与相关清单平台文字；不改变安装器或版本 |

## 既有问题与范围

UI-01 的 legacy 实现、IFACE-01 的错误表、DATA-01 默认路径、UI-03 命令描述及 UI-05 平台帮助均早于本批。UI-02 与 UI-04 是新增清单的过度验收声明。逐项来源及固定 blob 见本报告的证据文件。

H03 / H13 的 Windows 完整与 focused 证据缺口、H04 的真实 Office 登录/工具冒烟、H05 的原生参考程序交互、H10 的物理界面对齐仍分开记录。X10 参考源码与许可证登记不等于 Windows 交互已验收。H06 的 5c/C07 编号冲突在本轮范围外；5b 仅沿用用户自测通过。本轮不新增相关实现或替代验收。

## 验证证据

### 阅读覆盖

| 分组 | 本轮实际核对 | 结论 |
| --- | --- | --- |
| root：4 篇决策/进度/任务文档 | 全文及完整后继差异，当前 843 行；73 个决策 ID，后端完成状态与任务表交叉核对 | 未新增独立问题；完成跨组来源、状态与规格核对 |
| 数据：2 篇数据模型/补充基线 | 628 行全文与完整 7da 增量；62 个当前消费者的实际读段，历史 CI/ref/许可证按精确源另核 | DATA-01 |
| 接口：1 篇接口文档与 714 的 2 条代码/测试主责 | 文档 964 行全文、756 行历史增量；79 个当前源测路径实际读段，其中 34 个全文；714 的完整差异与受影响作用域 | IFACE-01；交叉问题归 UI 组 |
| UI 证据：2 篇规范/清单与 714 的 2 条代码/测试主责 | 两文档当前 1263 行；647 行逐项决策（A318/B329），80 个规范命令与 15 个别名、19 个 admin 入口按真实消费者核对 | UI-01 至 UI-05 |

九篇主责文档当前合计 3698 行。四条 714 代码/测试路径核对完整改动、受影响函数及直接消费者，不据此称整个巨大 CLI/loop 文件已经完成整体代码审查。行数和 hash 仅用来绑定实际阅读；全文、范围、逐行事实、交叉归属与验证限制见[完整证据](dev-plan1-5a-evidence.json)。已有 5a 检查点保留原历史，不把当时的 pending 状态改写成当时已完成。

root 独立核对了数据组 64 个主责/消费者绑定、接口组 79 个源测绑定、UI 组 65 个实际读段路径及 647 行原文/133 条判定引用，以及三种复现的实际源 hash 与结果。源身份核对不另算语义审查，也不重复执行探针。

### 当前门禁与平台界限

[802 的 CI 49146152697](https://github.com/CareyChi/Box-Agent/actions/runs/49146152697) 的 attempt 1 已取回日志并核 checkout：Linux 3.12 主集 17714 通过 / 529 跳过，ACP 247 / 1；Linux 3.10 主集 17711 / 532，ACP 247 / 1；Ubuntu terminal 2581 / 34。build 的 `preflight.sh --skip-tests` 只计锁定依赖、编译与构建。d7、ce7、f857 均为纯文档后继，不能称它们另外执行了一遍测试。

19:01:01 UTC 观察到 attempt 1 终态：run API 的 conclusion 为 `failure`，作业分组为 5 success / 4 skipped / 3 cancelled，没有可读的 FAILED 测试节点。macOS 与两项 Windows 的取消不计通过，取消原因未知；三项终态日志均未取得可读 pytest 结果。802 的单次 macOS 重试于 19:01:21 UTC 被接受，新 job 151196007342 在 attempt 2 中运行；不重跑其他作业，API 给其他条目的新 ID/沿用结论不算新执行数。完整结果另按精确源追加。

本轮按 D73 接续已开始的同一轮只读审查；平台缺口保持 H03/H13/H14，整次 CI 未判通过。真实 Office 与物理 UI 未执行。文档组没有为重复计数启动整库测试，四例 CLI 与四例协议探针和三组详情路由对照分别保留其来源。

### 集中修复的验收计划

UI-01 使用真实 CLI/loopback provider 的下一次请求，覆盖两入口与两种清空命令，核对策略保留、旧输入清除与新输入交付；选择既有受影响回归组并按原生 CI 现有门禁补证。其余文档/帮助改动核对真实消费者和差异即可。保持当前测试范围、断言与时限，不以跳过或旧源码成功抵消新失败。

## 结论

**要求修改。** 本轮完整只读审查已结束：3 项必须处理（P1×1、P2×2），4 项 P3 建议均选择修正。UI-02 的处理是修正本批验收声明并明确 U14/H10 的界面缺口，不冒称 UI 已修；其余条目按上述规格集中实施。既有/新增出处分别保留，接口组单独的“仅评论”结论不替代本批结论。

报告发布前没有产品、测试或相关契约修复。完成本轮集中修复与必要验证后立即更新 5a / X16 状态并推送；整体审查此时尚未开始，后续严格采用完整审查后一次集中修复，不追加第二轮正式审查。

## 集中修复结果

完整审查报告、647项证据及D74已先于修复推送为 `2296010d458ad053f288705d396f94c14a616256`。本轮七项处理和必要验证现已完成，原发现、级别及来源保持；没有第二轮正式审查。

| 问题 | 本轮完成的处理 |
| --- | --- |
| UI-01 / P1 | 两个 legacy 清空分支复用 `restore_current_policy`，在同一活会话下一次真实请求中保留唯一策略；原历史/来源/沙箱行为保持 |
| IFACE-01 / P2 | 明确业务 `result.error` 与顶层 JSON-RPC `error`；四段完整 JSON 与已有 wire 捕获逐值一致，产品协议不变 |
| UI-02 / P2 | 更正 X16-4.9-006 的证据和验收状态，H10及U14记录旧摘要详情缺口；该界面实现仍待办，本批未改renderer或按键 |
| DATA-01 / P3 | 区分显式BOX_AGENT_HOME、无profile核心默认路径与CLI当前目录 |
| UI-03 / P3 | 说明共享管理能力与config/session入口的实际参数区别 |
| UI-04 / P3 | 区分全部保留目录保护和代表性参数化/ACP测试覆盖 |
| UI-05 / P3 | 帮助与清单明确现有macOS/Windows/Linux安装入口，安装器和版本不变 |

### 同轮必要验证

| 源码阶段 / 解释器 | 实际选择与结果 |
| --- | --- |
| 修复前 / Python3.12 | 新四参数节点：2通过、2失败，15.09秒，exit1。仅legacy两格在真实下一请求中策略出现0次；modern对照、两次请求和旧/新输入事实均符合预期 |
| 修复后 / Python3.12 | 新四格＋原status两格＋原modern清空/重开两格：8通过、2警告，30.54秒，exit0 |
| 修复后 / Python3.10 | 同一组8节点：8通过，33.80秒，exit0 |

最终命令的三个函数选择为：

```bash
python -m pytest -q --tb=short \
  tests/test_cli_experience_process.py::test_clear_preserves_selected_agent_policy_for_next_provider_request \
  tests/test_cli_experience_process.py::test_real_status_reports_package_version_and_preserves_context \
  tests/test_cli_experience_process.py::test_real_clear_preserves_selected_agent_and_execution_in_following_requests
```

两个解释器的精确路径、版本、全部命令与初始/最终源hash见[集中修复证据](dev-plan1-5a-fix-evidence.json)，不把重叠节点相加。新增四格同时断言两次真实请求、旧输入清除、新输入到达、策略恰一次和固定system不变。两个3.12警告来自既有PTY测试的多线程forkpty弃用提示。九项绑定输入在最终测试起止一致，647个清单主ID保持；差异与文档示例核验通过。没有重新执行协议探针、整库测试或物理Office/UI验证。

新增函数通过一个selector接入现有Windows focused；三平台terminal原有 `tests/test_cli*.py` 已覆盖该文件，路径触发已有覆盖，矩阵/时限/断言未改。Linux主集的 `--skip-pty` 明确忽略该文件，不能以其成功替代新回归的终端平台验证。

### 批次状态与下一阶段

X16及5a在本次修复提交中立即标为“开发、审查与修复完成”，与源码一起推送。当前本地定向结果不冒充新执行源的原生CI；19:10:42 UTC的旧802 Mac唯一重试仍在途，两Windows取消且结果不可读，旧源平台结果继续按来源另记，不阻止本批及时推送。整体审查此时尚未开始，待本次推送并核对应门禁后再冻结整个后端的一次只读审查；全部发现汇总后一次集中修复、必要验证并直接推送。


## 同一轮接续闭合、来源归并与D75先行规格

本节追加在4b1af944的中央报告完整原文之后，前文的七项发现、等级、处理和验证不改。2296010的原80行报告与两份原证据保留在原Git对象和历史中；4b现行前缀为`ab9f8fe9c4439f6dd4a1d92518b55169fe2d0b20`。bd873906只补充七项的真实发布回执、进度与全仓范围，更新后的集中修复证据`94fe0f2f692e262f618f17dfc9cafc1aea0c2aeb`继续保留。前文“本批完成”是D74七项在4b的完成范围；归并下列接续结果后，当前5a仍有两项源码集中修复待统一验证和发布。

接续四逻辑组均固定`f857728cdffa0c6732b7f8e5585509d2776529da`，执行源码同802，沿18:10开读、18:13暂停后的同一轮继续，13条唯一主责现已全部完成。主会话回读四份完整报告和覆盖账本，按根因归并后闭合本轮，不新增完整审查。各原报告ID及级别保留，小型[接续证据](dev-plan1-5a-continuation-evidence.json)记录完整追加发现、13主责精确blob、实际阅读方法、报告与账本hash及验证边界；不重复上传庞大逐行账本或原始诊断日志。

| 原来源 | 中央归属 | 归并说明 |
| --- | --- | --- |
| 接续UI组5A-UI-01 / P1 | 已发布5A-UI-01 | legacy清空策略丢失同根，只计一次；保留4b实际修复及双版本验证 |
| 接续数据组5A-DATA-01 / P0 | 新增5A-DATA-02 | 与公开DATA-01默认目录P3不同，避免同号混义 |
| 接续接口组5A-IF-01 / P2 | 新增5A-IFACE-02 | 最终发送投影与持久请求头不一致，与公开错误协议IFACE-01不同 |
| 接续UI组5A-UI-02 / P3 | 新增5A-UI-06 | Skill管理查看范围，与公开UI-02资源详情验收P2不同 |
| 接续records组 | 无新增独立项 | 完整阅读与跨组来源/状态核对；IF问题只作交叉证据 |

接续UI曾撤回的命令计数候选没有成为发现；它不替代公开5A-UI-03的离线语法问题。所有旧编号按各自原文解释，不改历史等级或将同根重复计数。

### 5A-DATA-02：合法下划线主题的追加覆盖既有正文（P0，既有实现）

- **位置与调用链：**固定f857的`box_agent/memory.py:362–369、415–439、847–903`及`box_agent/tools/memory_tool.py:232–303`。主题slug接受前导下划线，但`list_topics`宽泛排除`_*.md`；`read_all`因而遗漏旧记录，追加路径分组后以全量内容覆盖原文件。714对应历史实现也有相同过滤，来源不算本批新引入。
- **触发与影响：**真实`MemoryWriteTool`向`context/_project`先追加ORION、再追加LYCHEE，两次均返回成功。首次内容已经落盘，却不在默认read/search中可见；第二次追加后首条正文消失。普通`project`对照保留两条。成功返回掩盖实际数据丢失，单次恢复读取也不能补回被覆写内容。
- **实际证据：**隔离临时数据上的真实产品API探针exit0、墙钟1.851秒，读回磁盘并执行默认read/search；这不是pytest通过或完整候选指纹验证。原报告与探针摘要hash在接续证据中，不发布用户数据。
- **先行修复契约：**合法`_*.md`与普通Markdown主题共同参加枚举、读取、追加合并和索引，合法主题清空/替换也遵循同一集合。内部`_index.json`按精确文件类型排除，合法`_index.md`仍是主题。不能用事后拒绝此前已接受名称、重命名或强制迁移代替兼容修复。
- **处理边界：**TopicStore与既有工具测试由Memory作者独占；SessionMemoryHistory的dispatch消费修改另属接口作者，按独立hunk整合。本检查点只发布先行规格，产品候选尚未统一发布；最终同源验证须覆盖普通/下划线主题、连续追加、默认read/search/index及清空后不复活。

### 5A-IFACE-02：最终撤销后持久header.system不同于实际发送（P2，集成问题）

- **位置与调用链：**固定f857的`box_agent/kernel/loop.py:2037–2096、2120–2177`（header投影复制在2053）、同文件`204–228`，`box_agent/context_input.py:485–504`及`box_agent/memory.py:3370–3394`。准备头在主日志耐久边界前固定，随后`on_dispatch`的最后同步资格检查会正确移除已撤销记忆；旧准备头未随这一最终发送事实区分。
- **触发与影响：**在真实SessionLog的`request/context` flush期间撤销记忆资格，provider首次读取前实际请求已去掉fixture记忆，磁盘准备头仍保留旧system。问题是实际发送审计错误；没有据此证明撤销记忆被发送或canonical replay已损坏。
- **强证据：**真实Session/Service/SessionLog链在provider入口冻结不可变字符串，并读取实际磁盘JSONL；一次model call且completed，`durable_header_equals_saved=true`、`durable_header_equals_actual=false`，header含fixture而实际请求不含，exit0、墙钟2.222秒。前一次可变kwargs探针只保留尝试历史，不替代这份入口/磁盘证据；两次私有fixture setup失败也如实保留，不能算通过。
- **先行修复契约：**保留已落盘prepare header和旧JSONL完整字节前缀；只在最后复核单调移除记忆并实际改变system时追加同类型`request/header`修订，`data.replacesHeaderSeq`指同日志同turn/step的原准备头。`request/context.headerSeq`关联原准备头，修订复用原context，config/tools不变。消费者先排被替代seq，再按同turn的`undispatchedHeaderSeq`排未发送最终头；旧日志无字段时保持原语义，崩溃而无发送证据仍是未知。
- **顺序与取消：**纯同步`PreparedContext.prepare_dispatch`只作资格复核/移除，不提前pin；仅移除分支持久修订，复核取消后才调用原最终`on_dispatch` claim，至provider首读无await。原主header/context或新修订append/flush失败均零provider调用，`cancel_before_dispatch`零调用且保留本请求未发送seq归属。可选memory的`stage_ignorable`不替代主耐久门，不停用撤销、不把日志移到provider之后，不新增执行循环、配置、版本或无关RPC。
- **处理边界：**dispatch作者维护内核/准备投影/日志读取者及必要回归，详细契约已先于源码写入interfaces§9.5和data-model§4.3。最终验证须保留原父/子热更新、重开、最后撤销、取消/主日志失败、旧字节前缀和canonical；当前仅有原源码证据，不把候选实施当通过。

### 5A-UI-06：Skill管理查看被误写为执行可见范围（P3，验收文字）

- **位置与事实：**固定f857的X16-6.1-018与X16-6.1-062（`docs/ui-checklist.md:761、805`），消费者为`box_agent/cli_commands.py:1207–1218`、`box_agent/terminal_extensions.py:439–470`。管理list/show可包含禁用定义并返回`available:false`；不因此激活Skill、写Skill日志或开始对话。use、显式调用与模型调用另受执行ceiling约束。
- **证据与处理：**已完整读取既有`tests/test_terminal_extensions.py:391–418`的`test_skill_show_returns_body_and_native_availability_without_activating`及直接消费者，本轮未重跑该测试。当前检查点只校正两行清单和接口管理/执行范围文字，647个行ID及产品行为保持；不为文字修正添加镜像实现测试。

### 四逻辑组的实际覆盖与验证边界

| 接续组 | 唯一primary及实际方法 | 结果 |
| --- | --- | --- |
| records | decisions、dev-plan1、dev-ui、milestones四篇全文及完整历史差异；实际843行当前记录与440行历史/恢复材料 | 无新增独立项，跨读来源和当前状态已核 |
| data | data-model及supplement-baseline两篇，628行全文与完整7da增量，按实际消费者核相关字段 | DATA-02；真实产品API探针证明数据丢失 |
| interfaces | interfaces全文及7da完整可逆增量；714 loop/test两条主责的完整差异与受影响作用域，相关消费者 | IFACE-02；入口不可变投影与磁盘证据，另原父/子热更新两节点2P |
| UI | ui与ui-checklist全文，647行逐项判定；714 cli_commands/test_cli_experience_process两条完整差异与受影响作用域 | UI-01同根归并、UI-06文字；80规范命令/15别名/19管理入口 |

四条巨大代码/测试文件的差异、受影响函数与直接消费者阅读不换算为整个文件或全仓已完成语义审查。小证据按13路径唯一归属保存每组方法，原797KB UI账本仅存hash与方法，不重复发布全文。

接口两个既有热更新节点在Python3.10实际2P、1配置警告、2.37秒、exit0；警告来自禁用cache插件后cache_dir选项未知。UI默认解释器一次pytest尝试在收集前报告No module named pytest，零测试执行；另一隔离3.10/3.12环境可用，不能推断全局依赖丢失。接续没有整库、原生Windows/macOS或真实Office/UI通过声明。4b双版本各8P保持其九绑定输入与原收据，不与这些探针或后续候选相加。

### 统一十类当前处理表

| 中央ID | 等级 | 当前处理 |
| --- | --- | --- |
| 5A-UI-01 | P1 | 4b已修；legacy复用当前策略恢复，双版本真实下一请求验证沿原收据 |
| 5A-IFACE-01 | P2 | 4b已修文档错误层级；产品协议保持 |
| 5A-UI-02 | P2 | 4b已修验收记录；U14/H10实际界面仍未实施 |
| 5A-DATA-01 | P3 | 4b已修默认工作区文字 |
| 5A-UI-03 | P3 | 4b已修离线/斜杠语法文字 |
| 5A-UI-04 | P3 | 4b已修保留名运行时保护与代表性测试范围说明 |
| 5A-UI-05 | P3 | 4b已修三平台安装帮助，安装器/版本不变 |
| 5A-DATA-02 | P0 | D75兼容规格先行；Memory候选集中实施，待同源整合验证/发布 |
| 5A-IFACE-02 | P2 | D75及详细日志/消费者契约先行；dispatch候选集中实施，待同源整合验证/发布 |
| 5A-UI-06 | P3 | 本检查点修正Skill管理/执行范围文字；零产品变更 |

**合并结论：完整只读审查已闭合，集中修复尚未全部完成。** 十类为P0×1/P1×1/P2×3/P3×5，五项P3均选择修正；七项既有修复与本次Skill文字处理保留，两项源码须完成统一必要验证和实际CI处置后立即更新5a里程碑并发布。当前全仓范围快照只是机械准备，整体正式审查尚未开始；5b用户通过、U/W与环境缺口保持。

## D75两项源码集中修复与同源验收

本节接续1fd9f6c的十类归并结论，原发现、等级、固定f857锚点及所有已发布处理正文保持。D74七项的4b双版本各8P、Skill管理文字的1fd检查点分别保留来源，不与本节结果合计；本次没有新增正式审查。

| 追加项 | 本次实现与范围 |
| --- | --- |
| 5A-DATA-02 / P0 | TopicStore取消两处宽泛的前导下划线过滤，合法Markdown主题共同参加读取、合并、索引及清空；内部_index.json继续按类型排除，不拒绝旧合法名称。真实连续追加、默认read/search/index和清空后不复活由既有两个测试模块覆盖 |
| 5A-IFACE-02 / P2 | 最终记忆资格检查只单调移除，主日志在provider前追加替代header并保持原字节前缀；当前请求context与未发送标记按实际seq归属，读取者排除被替代/未发送头。无seq返回的最小Store沿已先行兼容契约，不制造seq；主耐久失败、取消及原始控制异常保持零provider调用与原收束语义 |

两作者的memory.py修改按TopicStore与SessionMemoryHistory各自hunk合入真实1fd基线；详细兼容规格和现行源码锚点随最终实现同步，D75原决定不改。单组Memory修前4F/2P、改后36P/1配置警告，以及dispatch两版本各41P均是各自候选证据。下面只记录最终合并后的实际组合，不能将这些单组数字相加充当同源通过数。


### 最终合并源的实际验证

| 实际执行 | 结果与绑定 |
| --- | --- |
| Python3.10.22，同一组合 | 77P，12.19秒，wall13.232秒，exit0；0F/E/S/W |
| Python3.12.16，同一组合 | 77P，11.74秒，wall12.658秒，exit0；0F/E/S/W |
| 两解释器输入核对 | 2431个非docs输入在四份快照全等，f99d011b5f800e80d356d8debadb4422dc5f67364385d650b8d4e77f8acfe7c4 |
| 测试后最小CI接线 | 仅test.sh主集追加新增嵌套consumer精确函数；bash -n及uv参数stub为exit0，stub零pytest执行，原范围/排除/矩阵/时限保持 |

17个dispatch函数与Memory两个既有测试模块实际同次运行，全部原生数据与拒绝/取消断言保留；两个77P是两解释器分别的结果。验证收据`394e5c3d6fe4d7b11c9a2b2d39966c46801a4880`绑定完整候选、命令、节点与hash。产品/tests在wrapper接线前后相同；最终执行输入指纹为4fb24527b89457da660835daa4c215d52cf97aae76ab54ddd296f58dbcaabba6，真实wrapper尚待新CI，不能把调整前的非docs指纹冒称最终全部执行文件指纹。

**当前处理结论：十类集中修复已完成，新源CI待验。** DATA-02和IFACE-02已实现并通过上述同源必要组合；UI-06已在1fd修正文档，原七项修复保持。此前1fd节的“待实施/待统一发布”是当时状态。本次随源码及时同步进度和里程碑，最终5a验收处置及完成检查点将在实际CI结果后单独推送；整体正式审查仍未开始。旧4b取消或成功、本机定向组合和Windows/Office未知均保留各自边界。


## 最终同周期CI修复与5a完成处置

联合源码已发布为`4636d2baf5ef85f2cd5b32f8bf457ebfa7db2914`，parent1fd、tree78e98869bfb9b9754b103838e11d6850b8fcdcae；完整冻结清单`5a60109441a61dc8126706b2a2056365a8090a6b`、发布核验收据`e1f6d5de6d53b5e4e384a827319cc6bdb6816e70`均保持。原两版本各77P只绑定其实际产品/测试，随后真实CI的三项基线夹具失败单独记录，没有把定向成功扩成整库通过。

4636/run49156894234的准确终态为10success/2failure/2cancelled/2skip。两Linux均失败于`test_external_observer_survives_old_tree_checkout_and_original_suite_entries`的none/main/acp：复制最新test.sh的模拟旧检出未构造新增nested精确入口，pytest收集返回5。既有`42ac004f63b4dc7e7793d76abd2be7e0bff765ef`接续修复该夹具，保留原三个场景、外置observer、返回码、日志及ACP补跑约束，新增nested失败和入口只在主集出现一次的断言。产品、test.sh、workflow及原函数外字节保持；未另做同根候选或新增完整审查。静态接缝收据`9fac9e06f3363f25064b74d1ec8f2001f48a5b6b`与完整并发差异收据`2962031cb40eb8a3e5a6ec853c4dbb19396b6ce9`保留其范围，42ac所述串行尝试不代替真实supervisor/xdist CI。

[CI49163318992](https://github.com/CareyChi/Box-Agent/actions/runs/49163318992) attempt1已完整核源为42ac/tree0109，GitHub结论completed/success，实际changes与两Linux共3success、7skip：

| 解释器 | 主集实际结果 | 独立ACP实际结果 |
| --- | --- | --- |
| Python3.10 | 17739P / 532S / 2W，1149.97秒 | 247P / 1S，13.21秒 |
| Python3.12 | 17742P / 529S / 4W，952.32秒 | 247P / 1S，13.60秒 |

两份完整日志无FAILED/ERROR/FAILURES，原三项夹具失败未再出现；`-q`没有逐参数成功行，不虚构单节点日志。terminal、Windows focused等原生矩阵及local-ci均跳过，未新增其平台执行证据。旧4b的12success及各源取消/未知状态保持；4636的12success误记在当前进度中精确改为10，不更改原发现、等级或历史锚点。

**本批后端开发、唯一完整审查、十类集中修复与同周期CI修复完成。** 沿D47/D73按当前可取得的精确源验收范围收口，现有一般门禁和CI范围/断言/时限保持；原生Windows、Office及U14等缺口仍按H03/H04/H10/H13/H14分别保留，不把跳过算实跑。3.10 IOPubThread pending仅是未定位node的M3/M9线索，未计FAILED或标已修。执行环境offline/runtime reset按H11接续，不假设文件丢失或本地已同步。本完成状态立即随进度和里程碑推送，整体正式审查仍待主会话下一步显式启动；5b用户通过不变。

精确源CI的脱敏收据`fb4758d55cfe9cd582e25600ec62650cb0a951d4`已全文回读，记录完整日志核源、主集与ACP计数和跳过边界；原始日志只曾存于私有会话缓存，不承诺离线后长期可恢复。
