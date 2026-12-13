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
