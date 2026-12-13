# 阶段二补充批次独立审查：X01 / X02 / X03 / X10

本轮结论：**要求修改**。确认本批新增 **P2 3 项、P3 2 项**，另确认 **既有 P0 1 项**。本批新增 P0/P1 为 0。源码审查、两位独立助手的分片及必要最小复现已全部收齐；Windows 尚在运行的 CI 按其实际状态记录，不计通过。

- 固定审查 HEAD：`7daafd1d788d8456b4f65b49cc5e09ab3507fa9d`。其执行树与 `714f97271f67b2dbb6e3cdac586a2b5091d3ea3b` 相同；当前接口定位采用 5a 刷新后的文档与源码。
- CI 状态截止：2026-12-12 23:44:51 UTC（root 最近查询）；助手保存的完整状态快照时间为 23:43:38 UTC。两次查询的普通 Windows terminal 与第四次独立 Windows 全量均为 `in_progress`。
- 审查范围：X01 对外契约、X02 记忆格式及文档权威关系、X03 原脚本/Windows 基线入口与诊断、X10 参考版本与许可证。逐提交归属见 §4.1。
- 审查方式：负责人及两位助手均未参与实现；同一轮只读审查，先归并全部发现，再写本报告。没有修复源码、测试、依赖、配置或普通文档，没有启动复审。本报告是本轮唯一仓库内写入；`docs/dev-plan1.md` 的已有 WIP 归 root。
- 依据：先读 `dev-plan1.md`，按 `dev-core.md` §1.8 分级，并核对当前 `interfaces.md`、`data-model.md`、`decisions.md`、`milestones.md`、`ui.md` 所需契约。D02/H02 的本机专用规则缺失保留，不臆造内容。
- 边界：未启动 Claude Code、真实 Office、付费模型或生产 MCP；未做任何 5b、U/W 界面实现或界面对齐验收；未修改版本、标签、发布或上游。H04/H05 不由静态阅读替代。

## 1. 必须修复

### SUP-X01-01 · P2 · ACP 错误目录把不同错误分支写成同一代码和数据形状

**当前位置：** `docs/interfaces.md:146`。该段把会话占用概括为 `-32010`，把历史修订/幂等冲突概括为 `-32011` 并附 `history_revision_id`。原表述由 `6ac9230` 新增，当前仍存在；下列生产分支在该提交之前已经存在，不是后续行号漂移。

**可构造触发及实际结果：** 用已初始化的真实 `BoxACPAgent`、真实 ACP `AgentSideConnection/Connection` 和内存传输建立会话，完成一个带 `turn_id` 的普通 prompt；再发送同 ID 同正文、同 ID 不同正文，并由第二个 Agent 恢复仍被第一个 Agent 持有写锁的会话。模型仅为离线假实现，正常首轮调用一次；错误请求没有调用模型。

| 场景 | 当前实际 JSON-RPC 结果 | 当前依据 |
| --- | --- | --- |
| 进程内活动会话占用 | `-32010`，`data:{code:"SESSION_BUSY",sessionId?}` | `box_agent/acp/__init__.py:1003` 的 `_session_busy_error` |
| 恢复已被另一运行时持有写锁的日志 | `-32012`，message 为 `SESSION_BUSY`，`data:{code:"SESSION_BUSY",resource:"writer_lock"}`；Windows 已知时可附 `winerror` | `box_agent/acp/__init__.py:3368`、`:3373` |
| 普通 prompt 重复已接受的 `turn_id`，正文相同 | `-32603`，message 为 `Internal error`，`data:{details:"TURN_ALREADY_ACCEPTED"}` | `box_agent/acp/__init__.py:3798`、`:3805` |
| 普通 prompt 重用 `turn_id`，正文不同 | `-32603`，message 为 `Internal error`，`data:{details:"TURN_IDEMPOTENCY_CONFLICT"}` | 同上；另一绑定分支见 `box_agent/acp/__init__.py:3867` |
| 带 `history_edit` 的对应历史修订错误 | `-32011`，`data.code` 与权威 `history_revision_id` | `box_agent/acp/__init__.py:3800`、`:3803`，历史修订提交分支 |

普通 prompt 分支抛出 `ValueError`；锁定的 `agent-client-protocol==0.12.1`（`uv.lock:18`）在 `acp/connection.py:213` 将普通异常转换为 internal error，字符串不是 JSON 时采用 `data.details`。因此前述两个普通轮次错误没有文档所述的 `data.code` 或 `history_revision_id`。复现使用与生产入口一致的 `use_unstable_protocol=True`；没有把默认 SDK 路由未启用 `resume` 的测试准备错误当成产品缺陷。

**影响：** 宿主按目录统一识别忙状态、幂等失败与修订冲突时，会漏掉真实写锁占用、把轮次冲突当成未知内部错误，或读取不存在的修订字段。错误路径可稳定触发，按 P2 记录；本项不声称新增了底层运行错误。

**修复建议：** 按上述真实分支分别修正文档，写明方法、触发条件、RPC code 与 `data` 形状，保留现有线上行为。不能为了迁就新目录，把既有普通 prompt 或恢复错误强行统一为新的代码。若未来要统一错误契约，应单独先改规格并审视宿主兼容。

**证据：** 仓库外 `supplement-x01-errors-repro.json` 保存了三个错误的完整响应与模型调用计数 `[1,0]`；本报告表格保留其关键结果。原生方法、协议路由和序列化异常边界均已沿当前源码核对。

### SUP-X03-01 · P2 · `baseline_ref` 选择插件引入前的有效提交时，主集与 ACP 均在收集前失败

**当前位置：** `.github/workflows/ci.yml:39` 无条件设置 `-p general_review.ci.windows_baseline_diagnostics`，`:47` 又检出 `inputs.baseline_ref`；`:77` 的 ACP 补跑继承同一作业环境。`c37e684` 引入诊断加载，而 `4ee9c6d` 已提供可选历史 ref。当前 D27/`dev-core.md` §10.2 没有限制 ref 必须包含该新模块。

**可构造触发：** 在当前 workflow 上设 `windows_baseline=true`、`baseline_ref=4ee9c6df2658a088aa385de7c346f657a70e787a`。该提交是本批实际使用过的 Windows 基线入口，树内没有 `windows_baseline_diagnostics.py`。pytest 在收集测试之前即加载失败，独立 ACP 步骤亦然。

**实际最小证据：** 只读提取该完整 SHA 的 `general_review/ci/` 及 ACP `src/tests` 的 26 个真实文件到仓库外；使用当前 workflow 原 baseline/fallback shell 片段。主目录仅有一个成功探针，`uv` 代理只把原参数转交现有环境的 `python -m pytest`，不安装依赖、不执行历史主全量。

```text
PYTEST_ADDOPTS=-ra -p general_review.ci.windows_baseline_diagnostics -o faulthandler_timeout=120
baseline-command exit: 1
acp-fallback-command exit: 1
ImportError: Error importing plugin "general_review.ci.windows_baseline_diagnostics": No module named 'general_review.ci.windows_baseline_diagnostics'
```

ACP 实际执行的原命令为：

```bash
PYTHONPATH="test_workspace/acp_eval/src${PYTHONPATH:+:$PYTHONPATH}" uv run pytest test_workspace/acp_eval/tests -q --tb=short -n auto --maxprocesses=2 --dist=load --durations=20
```

环境记录确认 ACP 的 `PYTHONPATH` 已增加 src 前缀，但仍继承同一 `PYTEST_ADDOPTS`，在相同插件导入阶段退出 1，尚未进入 ACP 收集。只将成功探针的 `PYTEST_ADDOPTS` 恢复为插件加入前的 `-ra`，相同探针退出 0，`1 passed in 0.01s`。这是实际入口/导入验证，不冒充完整 Windows Actions 或历史套件执行。

**影响：** 原本受支持的历史基线输入被观测功能阻断，得不到所选源码的测试基线；ACP fallback 也无法补齐独立结果。

**修复建议与取舍：**

| 方案 | 保留的能力与代价 |
| --- | --- |
| 从运行 workflow 的固定版本独立提供诊断代码，放在被测树之外并加入独立 import 路径 | 保留历史 ref 和完整诊断；须明确记录被测 SHA 与诊断代码 SHA，避免模块解析混入被测源码，检查兼容的 pytest/xdist 范围 |
| 为历史树提供不依赖该树内模块的外部观测入口，或明确按历史能力降级诊断 | 可运行原历史脚本；降级时应报告缺失的观测能力，不能记录为完整诊断已启用 |
| 先修改规格，把 `baseline_ref` 限定为具备指定诊断能力的提交并在前置步骤明确校验 | 实现较小，但会主动收窄现有历史基线能力，`4ee9c6d` 等真实旧基线无法再通过该入口重采；不能用隐蔽 ImportError 代替输入契约 |

应由作者按确定后的规格选择方案。所有方案都须保留所选 SHA 的原脚本、用例选择及失败码，并加入一个插件引入前的真实 SHA 入口回归；不要修改历史被测树来填补诊断代码。

**证据：** 仓库外 `x03-review-temp/old-ref/results.json`、`acp-inheritance-results.json`、`proxy-calls.jsonl`、`baseline-command.sh/.log`、`acp-fallback-command.sh/.log` 保存完整命令、环境、SHA 与错误全文。

### SUP-X03-02 · P2 · Windows xdist worker 的诊断输出 FD 指向 NUL，自有心跳和清理期栈丢失

**当前位置：** `general_review/ci/windows_baseline_diagnostics.py:207` 固定 `os.dup(2)`；`:100` 的心跳与 `:116` 的自有栈转储均写该 FD。基线与普通 Windows terminal 都使用这一插件。

**可构造触发：** Windows 上启用插件并运行 xdist。锁定的 `execnet==2.1.1`（`uv.lock:915`）在 worker 启动、pytest 加载前执行下列拓扑转换（已读取安装依赖 `execnet/gateway_base.py:1791`）：

```python
sys.stderr = execmodel.fdopen(os.dup(2), "w", 1)
os.dup2(fd, 2)  # fd 为已打开的空设备
```

此时真实 stderr 保存在 `sys.stderr` 的另一 FD 上；插件后来复制的 fd 2 已是 NUL。`c37e684` 引入该路径，`f07cb2a` 的真实时钟隔离没有改变它。

**最小复现：** 仓库外真实 xdist worker 执行一个休眠 0.2 秒的成功用例；只将测试用诊断间隔缩为 0.03 秒。第二组仅模拟锁定 execnet 的上述 Windows FD 拓扑，其他条件一致。

| 实际观测 | 原 FD 拓扑 | execnet Windows FD 拓扑 |
| --- | ---: | ---: |
| pytest 退出码 | 0 | 0 |
| worker `start` | 1 | 0 |
| worker `active` | 7 | 0 |
| controller `start` | 1 | 1 |
| pytest 内置 timeout 栈 | 1 | 1 |

**真实 Windows 旁证：** 第三次 Windows 全量完整日志 `x03-windows-baseline-49032622175.log` 中有 39 条 `observer=controller` active，worker start/active 均为 0；同时确实存在内置 `Timeout (0:02:00)!` 栈。这与依赖实现及隔离复现吻合。Linux 上模拟 FD 拓扑没有被写成 Windows 本机实测。

**影响：** worker 的真实 `setup/call/teardown`、`sessionfinish/unconfigure/pytest-return` 及插件自己的停滞栈不可见。controller 最后收到的 `setup-reported` 等状态不能代替 worker 当前阶段，也不能覆盖退出清理期。**pytest 内置 `faulthandler_timeout` 仍可输出栈**；本项没有宣称全部栈转储失效，也没有据此解释历史 10 个未定位失败。

**修复建议：** 在 capture 之前保留实际诊断 stderr 流的有效 FD，不能假定它总是 2；让 worker 诊断绕过 pytest capture 后仍送往 stderr。沿用阻塞 call/teardown 的现有验证，并增加 Windows FD 拓扑或真实 Windows xdist 证据，要求释放阻塞前已收到 worker 实际 phase。保持有界输出、原失败退出码和关闭期观测。

**证据：** 仓库外 `x03-review-temp/windows-fd/results.json`、`native-fd.log`、`execnet-windows-fd.log`；已分别核对插件自身输出与 pytest 内置 faulthandler 使用 `sys.stderr.fileno()` 的路径。

## 2. 建议修复

### SUP-X01-02 · P3 · 公共字段目录遗漏三个已有 ACP 分支

**当前位置：** `docs/interfaces.md:277` 的推送 `_meta` 表、`:294` 附近的 `rawOutput` 表、`:301` 的反向权限请求。三条生产分支在 `6ac9230` 前已存在；本批新增目录及当前 `docs/`、README 均未记录相应关键字。

| 可构造场景 | 实际字段 | 生产者与已有离线消费者 |
| --- | --- | --- |
| 以 `expert_team` 建立会话并运行普通 prompt | `rawOutput.type:"expert_team_progress"`、`event:"team_start"`、`team:{id,name,revision,execution_mode}`、`leader`、`members`、`workflow`、`visible_rules`，可选 `orchestration`；内部规则不进入载荷 | `box_agent/experts.py:651` → `box_agent/acp/__init__.py:6278`；`tests/test_experts.py:397`、`:450` |
| `mcp_app_followup` 成功返回带原卡片 ID 和状态的结果 | `_meta.mcpAppFollowup` 恰为 `{type:"mcp_app_followup",toolCallId,active}`；停止/取消/过期等状态为 false，可与 `mcpApp` 共存 | `box_agent/tools/mcp_app_followup.py:587` → `box_agent/acp/__init__.py:7064`；`tests/test_acp_mcp_app_followup.py:188` 精确断言三键及 active 切换 |
| ACP 图片调用需要计费批准 | 同一 `session/request_permission` 使用独立 `rawInput:{scope:"billing",requested_scope,turn_id,invocation_id}`，`invocation_id` 等于本次 `toolCallId`；不是普通 `PermissionRequestEvent` 的字段集合 | `box_agent/acp/billing.py:43`、`box_agent/tools/image_generation_tool.py:722`；`tests/test_billing_confirmation.py:167` 精确断言四键 |

本轮直接执行真实团队 payload 生产者、MCP followup 的内存请求回调及真实 `BillingConfirmation` 的内存批准回调，核实上述形状；未连接 MCP、图片服务或模型。计费请求仍使用 `approve/allow_once`、`approve_session/allow_always`、`reject/reject_once`，120 秒超时、运行取消或失活均不放行。

**影响与建议：** 集成者无法从目录发现这三个现有分支；当前没有证实运行功能破坏或安全边界失效，合并为一项 P3 文档完整性建议。在对应三表补字段、生产者和消费用例，明确普通权限与计费确认同 RPC、不同 payload；保持现有输出、取消与计费语义。证据片段为仓库外 `supplement-x01-crosscheck.md`。

### SUP-X02-01 · P3 · “仅搜索回退读取旧格式”把搜索规则扩大为所有读取规则

**当前位置：** `docs/data-model.md:226`。该措辞由 `6ac9230` 新增，当前仍存在。

**可构造触发：** 同一临时记忆目录同时存在一条 v2 经验和一条旧 `CONTEXT.md` 正文，直接调用 `MemoryReadTool.execute`，无需先搜索，也无需 v2 无命中。

**实际结果：** `box_agent/tools/memory_tool.py:334` 调用 `MemoryManager.read_context`；`box_agent/memory.py:752` 无条件合并 v2 与 legacy 记录。隔离复现返回：

```text
[Context Memory]
- Current v2 token
- Legacy only token
```

随后搜索 `Current v2 token` 只命中 v2；旧文件原字节不变。`box_agent/memory.py:2844` 的提取路径也把 `read_context()` 作为去重参考，普通追加的精确去重同样通过这一读取入口。

**影响与建议：** 当前文字会使维护者误判显式读取与提取参考的兼容范围，未证实产品功能回归。把“无 v2 命中才回退”限定为 `memory_search`，补充 `memory_read/read_context` 的兼容合并及提取参考路径，保留“不自动迁移、不参与当前维护或提升”的已核实规则；不要反向删改产品兼容行为。仓库外 `supplement-docs-refs-review.md` 含实际执行的最小脚本及输出。

## 3. 既有问题

### SUP-X02-E01 · 既有 P0 · 批准旧核心提升计划会覆盖等待期间成功保存的核心事实，并删除已修正的候选

**当前位置：** `box_agent/memory.py:2111` 的 `MemoryManager.apply_promotion_plan`；生成快照在 `:2004`，按 ID 删除候选在 `:2112`，返回成功在 `:2118`。核心写入实现为 `:704`，空主题文件删除为 `:433`。

**可构造顺序：**

1. 通过正常 manager API 写入核心 `- Existing preference`，在 `preferences` 主题写入候选 `- Candidate preference`。
2. 生成真实 `MemoryPromotionPlan` DTO，`current_core` 为该旧核心，`new_core` 为旧核心加旧候选，`consumed_entry_ids` 指向该候选。
3. 用户批准之前，通过真实 `MemoryWriteTool.execute(category="core",mode="append")` 成功保存 `- New permanent fact added after plan`；再由合法 `apply_context_operations` 将候选改为 `- Candidate preference corrected after plan`，ID 保持不变。
4. 批准此前展示的计划。`apply_promotion_plan` 不检查当前核心是否仍等于 `plan.current_core`，也不检查候选内容是否仍与生成时相同，直接写 `plan.new_core` 并删除当前同 ID 条目。

不需要线程竞争、损坏格式、未支持 API 或外部进程写文件；上述顺序即可稳定触发。

**本次实际文件前后事实：** 下表路径相对于隔离的 `BOX_AGENT_HOME`；记录头与索引完整原字节保存在证据 JSON。

| 文件/事实 | 等待批准期间合法更新完成后 | 批准旧计划后 |
| --- | --- | --- |
| `memory/MEMORY.md` | `- Existing preference\n- New permanent fact added after plan\n` | `- Existing preference\n- Candidate preference\n`；新保存事实消失 |
| `memory/v2/experiences/preferences.md` | 存在；原候选 ID 未变，正文为 `- Candidate preference corrected after plan` | 文件被删除；修正记录消失，旧候选正文进入核心 |
| `memory/v2/experiences/_index.json` | `preferences` 项 count 为 1，terms 已反映 corrected/after/plan | 内容为 `{}\n` |
| `apply_context_operations` 返回 | `True`，候选 ID 保持 | 不适用 |
| `apply_promotion_plan` 返回 | 不适用 | `{"applied":1,"consumed":1}` |

真实 `MemoryWriteTool` 的序列化成功返回为：

```json
{
  "success": true,
  "content": "Memory updated (core, append). Current core memory:\n- Existing preference\n- New permanent fact added after plan",
  "error": null,
  "permission_request": null,
  "raw_output": null,
  "model_context": null
}
```

**真实消费与等待窗口：**

- `box_agent/kernel/loop.py:977` 生产提升事件及计划；CLI 在 `box_agent/cli_memory_proposal.py:134` 等待输入，`:138` 随后应用相同计划。
- ACP 在 `box_agent/acp/__init__.py:7784` 等待宿主 `session/memory_proposal`，最长 120 秒，`:7814` 随后应用相同计划。普通本地会话在 `:3102` 绑定同一个 server-level manager；`box_agent/session_assembly.py:144` 仅为外部后端复制会话对象。
- 本轮另外执行了真实 `_MemoryProposalNegotiator` + 内存宿主 Future：协商仍 pending 时，真实 `MemoryWriteTool.execute` 已返回成功并落盘；随后收到 `{decision:"apply"}`，新核心事实被覆盖。输出明确为 `write_api_success_while_approval_pending: True True`、`valid_api_update_lost: True`。

**影响与分级：** 两项已经持久保存的用户数据在成功批准路径中丢失，符合 `dev-core.md` §1.8 的 P0 定义。实例级提交锁只能串行化当次提交，不能证明等待前生成的计划仍新鲜；本项的构造也不依赖跨进程锁缺失。

**建议保护边界：** 在同一提交边界先校验当前核心与生成快照/修订相符；只允许消耗用户批准且当前仍对应同一版本的候选。候选除了 ID 还需保留生成时正文摘要或相应修订事实；候选修改、删除、核心追加等变化应明确拒绝旧计划并重新提议。校验失败不得写核心或消费任何候选；不能静默合并后继续应用，因为那会改变用户刚才看到并批准的对象。应分别保留等待期间核心变化、候选修改及候选删除的精确回归。

**既有证明：** `git diff --name-only 6ac9230^ HEAD -- box_agent/memory.py box_agent/memory_maintainer.py box_agent/desktop_memory` 为空；`6ac9230^:box_agent/memory.py` 与当前文件 SHA256 同为：

```text
3f348125022df92941796a17888453bba64aed68a7c183fe95dd57e18751c84d
```

因此单列既有 P0，不计为本批生产改动引入。未在审查中修复。仓库外 `supplement-memory-promotion-repro.py`、`supplement-memory-promotion-repro.json` 保存可重放脚本、成功返回和三个文件的完整前后字节；`supplement-x01-crosscheck.md` 保存真实 ACP 等待消费链的执行结果。

### 其他既有事实与证据边界

| 记录 | 本轮保留的事实 |
| --- | --- |
| H02 / D02 | 本机专用规则远程不存在；没有虚构规则或以此阻塞已授权审查 |
| H03 | 两次 Windows 全量达 60 分钟时限取消；第三次有实际失败和内部错误；第四次仍在运行。详见 §4.4，均未被写为通过 |
| H04 | 真实 Office 登录、对话与工具冒烟未执行；模拟服务及 CI 不替代这项证据 |
| H05 | 固定参考源码/许可证可验证；Windows 本机参考程序的真实输入交互未实测，不启动 Claude Code |
| H07 | 原 Linux 基线 12 个 Jupyter/ZeroMQ、14 个渲染通道失败已有 EPERM 环境证据；本轮没有重新归因为补充产品回归 |
| B32 / H08 | 原 Linux 基线另有 18 个 PPT stderr JSON 额外输出失败，独立模块 57 通过/3 跳过，根因未定；后续不重现不能证明已修复 |
| H09 | 3c 的旧普通 Windows 作业取消且日志 BlobNotFound，缺少具体终态用例汇总；不与本批新发现混为一项，不编造失败节点 |

上述无法定位的失败不追加缺陷等级；没有把明确排除的 U/W 界面任务误报成后端问题。

## 4. 验证证据

### 4.1 固定范围、改动归属与文档权威

仓库外 `phase2-batch-manifests.json`、`phase2-review-map.md` 用于查漏；审查同时读取实际提交 diff 与当前生产/消费源码，没有用清单替代源码审查。

| 提交 | 本批归属 |
| --- | --- |
| `6ac92302d6dd8c26806cbb30bdb77f86e769d7cf` | 契约/记忆目录、基线、参考与任务登记的全部改动 |
| `4ee9c6df2658a088aa385de7c346f657a70e787a` | 按需 Windows 全量入口、D27 与契约 |
| `5bc130b5b0a956701c2a4fe36b1f1383e8c725af` | 真实终端权限切换测试 driver 监督与回收 |
| `c37e6843f2b58b579cd191669329a25fcdeed697` | Windows 基线诊断插件、workflow 与证据 |
| `fbab8901235b61eabd38b2a30751e5957495d351` | 仅 `.github/workflows/ci.yml` 与 `tests/test_windows_baseline_diagnostics.py`；其余 3c 源码不属于本批增量 |
| `f07cb2a1a8e05c64d9e0f46e72af6aa513e4aec5` | 诊断真实时钟隔离与守卫 |

共 12 个去重路径：`.github/workflows/ci.yml`、`general_review/ci/windows_baseline_diagnostics.py`、`tests/test_cli_runtime_permission_switch.py`、`tests/test_windows_baseline_diagnostics.py`，以及 `docs/bugs.md`、`docs/data-model.md`、`docs/decisions.md`、`docs/dev-core.md`、`docs/dev-plan1.md`、`docs/dev-ui.md`、`docs/interfaces.md`、`docs/review/dev-plan1-supplement-baseline.md`。其中 2 个 CI/工作流文件、2 个测试文件、8 个文档文件；无直接产品源码增量，但所有相关产品调用方和消费者仍纳入审查。

当前权威关系已检查：任务内容与验收以开发文档为准；外部契约和持久格式分别在 interfaces/data-model；ui 的可观察行为与 D11 的对齐依据一致，claw-code 为实现参考。README 与相关文档导航的本地链接已查，唯一缺失的 `milestones.md:27` → `workflow.md` 属于 D02 本机内容，未误报。补充基线报告与后续 X16 目录没有被当成运行证明。

### 4.2 当前源码与调用链覆盖

| 范围 | 实际覆盖路径与检查内容 |
| --- | --- |
| X01 公开名称、方法与 DTO | 包根 `__all__`、`api/`，`Agent`、`AgentSession`、`AgentService`、`AgentRunHandle`、SDKClient、RunControl、PermissionBroker、LLMClient、Hook API；逐项核对签名/默认值/结果，关联 input preparation、会话装配、运行生命周期与关闭路径 |
| CLI 消费 | `cli.py` 的共享 turn、headless 与 main 结果链 → `cli_output.py` 的 JSON/NDJSON → 原生 result/termination；核对错误、取消、最终输出和 0/1/2/130 退出语义，关联终端输入/权限暂停及 driver 归属 |
| ACP 标准入口与双向消费 | initialize/new/load/resume/prompt/cancel/close；会话 ID、轮 ID、history_edit、输入上下文、回放、短路错误、写锁和清理标记；真实 SDK 路由/序列化、stdio 输出隔离；反向权限、记忆提议、SkillHub、计费确认 |
| ACP 扩展目录 | 当前 `_dispatch_ext_method` 的 31 个直接名称及 `mcp/apps/` 前缀，共 32 个分派项；前缀下再展开 5 个具体 Apps 方法，合计 36 个具体方法。逐项读分派与实际处理函数的参数、返回、错误、取消/所有权；所有名称均在文档中，不能把“32 个分派项”误写成只有 32 个具体方法 |
| ACP 推送 | `_run_turn` → `_send` → 宿主 `session/update`；messageDisplay、plan/progress/usage/artifact、工具 rawOutput、子代理、权限/记忆通知、团队与 Apps marker；检查旧轮输出所有权与实际消费测试 |
| 原生事件/结果 | `events.py` 的 23 个 `AgentEvent` 成员，连同 `api/run.py`、输入/投递 DTO、`run_result.py` 聚合；核对 CLI/ACP/SDK 消费及可选值，没有只凭类型名字判定字段正确 |
| Session Log | 26 个 `KNOWN_EVENT_TYPES`，create/open/append/replay；事件头、seq、surface/reset、history/revise、turn/binding、输入事实、request/context/header、tool call/result、compaction、child descriptor；核对 kernel/tool_messages、输入准备与历史重建调用方，兼容未知可忽略事件及错误处理 |
| X02 记忆 | `memory.py`、`memory_maintainer.py`、配置、session_assembly、tools/setup、memory_tool、kernel/loop、两宿主协商器、desktop_memory backend/transport/launch；检查 v2/legacy 格式、索引/slug、维护/压缩/归档、提取重试、提升、快照、身份、remote/desktop 边界与默认配置 |
| X03 CI 与 driver | workflow 条件/并发组/ref/选择 → 原 `test.sh` 主集/ACP → fallback marker/pipefail/退出码；driver/application 共同监督 → TerminalInput read/stop/finish → finally 回收；插件早期加载/真实时钟/controller/worker/phase/有界标签/栈/退出清理与 cwd/Windows 依赖拓扑 |
| X10 参考 | 三个实际参考 Git HEAD、浅克隆与 detached 状态、工作树、忽略登记、许可证完整字节；claw-code 版本/bin/input 依赖及登记一致性；没有用源码替代真实交互 |

X01 的独立静态查漏结果保存为 `supplement-x01-static-check.json`：31 个直接名称、5 个 Apps 方法、23 个事件名、26 个日志类型均无目录缺名；这些计数不代表所有内容自动正确，已确认差异仍按本报告列出。X02 §5 的 194 个定位出现次数、151 个去重定位均落到存在的文件与对应名称，仅作导航证据。

本轮已覆盖本批全部直接改动与上述所需调用链。未声称审透仓库所有无关模块，也未以公开方法目录的核对替代真实服务或 UI 验收。

### 4.3 本轮实际执行与证据边界

| 验证 | 实际结果/边界 |
| --- | --- |
| X01 真实内存 ACP 错误响应 | 三个错误精确复现，首轮离线模型调用 1 次，第二个 Agent 0 次；无网络 |
| X01 三组遗漏字段 | 真实 payload 生产者/内存回调得到团队、followup 三键与 billing 四键；读取已有消费测试，未调用真实 MCP/图片服务 |
| X02 legacy 显式读取 | 退出 0；v2 与旧正文同时返回，搜索当前 token 仅命中 v2，旧文件原字节保持 |
| 既有提升数据丢失 | 顺序 manager 复现、真实 ACP 等待窗口、真实 MemoryWriteTool 与文件字节核对全部复现；无模型请求 |
| X03 现有两个测试模块 | `tests/test_windows_baseline_diagnostics.py`、`tests/test_cli_runtime_permission_switch.py`：**11 passed, 1 warning in 6.25s，exit 0**；warning 为禁用 cacheprovider 后已有 cache_dir 配置未注册 |
| X03 历史 ref | 原 baseline 与原 ACP fallback 均在缺失插件导入阶段 exit 1；成功探针对照 exit 0；没有运行历史全量 |
| X03 Windows FD | 真实 xdist 子进程，两组均 exit 0；自有 worker 输出只在 Windows FD 拓扑下消失，内置 timeout 栈仍有；模拟拓扑与 Windows 原日志分别标明 |
| X03 fallback/失败码 | 读取当前 workflow 原 shell 片段，在真实 Bash/pipefail/tee 下以 fake-uv 验证下表；不是套件通过率 |

上述 pytest 使用现有 `.venv`、`UV_NO_SYNC=1`、`PYTHONDONTWRITEBYTECODE=1`，隔离 `BOX_AGENT_HOME` 与 `--basetemp`，外层启用实际诊断插件与 120 秒 timeout；没有另跑无理由的全量或同步依赖。命令主体为：

```bash
.venv/bin/python -m pytest tests/test_windows_baseline_diagnostics.py tests/test_cli_runtime_permission_switch.py -q --tb=short -p no:cacheprovider --basetemp=<临时目录>
```

| 主集模拟退出码 | ACP 模拟退出码 | baseline 步骤退出码 | fallback 步骤退出码 | 实际调用次数/含义 |
| ---: | ---: | ---: | ---: | --- |
| 0 | 0 | 0 | 不执行 | 主集一次、ACP 一次 |
| 23 | 0 | 23 | 0 | 主集失败保留，ACP 独立补跑一次 |
| 23 | 17 | 23 | 17 | 两段失败分别保留 |
| 0 | 17 | 17 | 0 | marker 识别 ACP 已执行，fallback 不重复；原 ACP 失败仍在 baseline |

原 `test.sh` 与 `preflight.sh` 自基线入口提交前至当前没有改变；主集仍 `-n auto --maxprocesses=4 --dist=loadfile`，ACP 仍 `-n auto --maxprocesses=2 --dist=load`。4 是上限，第三次 Windows 原日志实际显示两个 worker。driver 原 2/3/5 秒约束与成功断言保留，异常传播与任务回收已检查。

诊断输出保留 8 个 active 项与 300 字符节点上限。真实 monotonic 独立引用及有限时钟 pass/fail 守卫已读并执行；当前测试树没有找到对共享 `os.write`、`os.getpid` 或 `faulthandler.dump_traceback` 的替换，不以没有可构造触发的猜测新增缺陷。

### 4.4 开审门禁、普通 CI 与 Windows 基线

`714f972` 与固定 HEAD 执行树相同。相应 Linux 3.12 主集与 ACP 成功，以及已完成的依赖/编译/构建证据，构成本次开审采用的门禁事实。`preflight.sh --skip-tests` 的依赖、编译、sdist/wheel exit 0 **本身不是全量测试通过**。纯文档 HEAD `7daafd1` 没有被虚构为另跑了一次相同 CI。

普通 CI run `49039057315`：

| 作业 | 来源 SHA | 已取得的实际结果 |
| --- | --- | --- |
| Linux 3.12，job `150840816533` | `714f972` | success；主集 16947 passed / 497 skipped / 957.16s；ACP 247 passed / 1 skipped / 13.51s |
| Linux 3.10，job `150840816534` | `714f972` | success；主集 16944 passed / 500 skipped / 1075.31s；ACP 247 passed / 1 skipped / 13.27s |
| Ubuntu terminal | `714f972` | success；1984 passed / 6 skipped / 648.18s；该 terminal 作业无独立 ACP 段 |
| macOS terminal | `714f972` | success；1981 passed / 9 skipped / 734.05s；该 terminal 作业无独立 ACP 段 |
| Windows terminal，job `150840878017` | `714f972` | 报告截止查询仍 in_progress；测试于 23:16:21 UTC 开始，尚无最终通过/失败汇总，未计通过 |

独立 X03 Windows 全量：

| run | 被测 SHA | 已取得的实际结果 |
| --- | --- | --- |
| `49018431715` | `4ee9c6d` | 60 分钟时限取消，无完整汇总，ACP 补跑跳过；不能从 99% 推算完成 |
| `49025569336` | `5bc130b` | 第二次同样达 60 分钟时限取消；没有再见同一 driver 异常，不足以认定整段停滞解决 |
| `49032622175`，job `150819970582` | `c37e684` | 主集 10 failed / 14324 passed / 1022 skipped / 4 warnings / 1 error，2084.75s、exit 3；ACP 独立补跑 244 passed / 4 skipped / 22.97s |
| `49038162581`，job `150837870850` | `f07cb2a` | 报告截止查询仍 in_progress；主集于 23:07:09 UTC 开始，ACP pending，普通 jobs skipped；未计通过 |

第三次诊断插件读取了被测试替换的 `time.monotonic`，有限序列耗尽导致内部错误，`f07cb2a` 已修这一已确认问题，本报告不重复登记已修缺陷。其原日志没有正常的 FAILED/ERROR 节点清单，剩余 10 个失败原因没有足够证据，不能统一归因于时钟或 SUP-X03-02。前两次尚未启用该插件，也不能用后来引入的时钟问题解释之前停滞。

普通 Windows 与第四次独立全量的终态将由 root 后续追加验证事实；不会因日志迟到另起第二轮源码审查。本轮没有重跑、取消任何 CI，也没有调整时间限制、worker、测试选择或失败判定。原日志和状态保存在仓库外的 `ci-acceptance-*.log`、`ci-acceptance-49039057315-observer-status.json`、`supplement-ci-final-status.json`、`x03-windows-baseline-*.log`。

### 4.5 X10 固定参考、许可证与登记

三个实际参考目录均为 shallow、detached、工作树 clean；LICENSE 字节与各自 `git show HEAD:LICENSE` 相同。主仓库不跟踪这些目录，`git check-ignore -v` 均命中 `.gitignore:87:/reference/`。

| 参考目录 | 实际完整 HEAD | 许可证 | LICENSE SHA256 |
| --- | --- | --- | --- |
| `reference/claw-code` | `45e18d33340ea5ee70644b9df695d6ccf2199979` | MIT | `67acca2d161ded9bb36eb6cfab68bad810a23d334e3c04fa9d801c23e9924462` |
| `reference/codex` | `3ce49efb2151da65cd03d45b6ba46441b7edcfcd` | Apache-2.0 | `d17f227e4df5da1600391338865ce0f3055211760a36688f816941d58232d8dc` |
| `reference/minimax-code` | `eccd4e06eef3dac11878fecdc33c034ef215b9f3` | MIT | `28bb5c2948742f9f8d27ed84882844d09dff07cb5df64f20729875e8582a18ea` |

固定提交日期与登记的 2026-12-08、2026-12-10、2026-12-10 一致。claw-code `rust/Cargo.toml` 版本 0.1.17、CLI bin 名 `claw`、rustyline/crossterm 依赖及 `CompletionType::List` 与登记相符。没有安装 Rust、编译或启动参考程序；登记与就位可以确认，H05 的 Windows 输入界面完整交互仍未验证。

## 5. 结论

**要求修改。** 本轮完整审查确认新增必须修复问题 3 项：SUP-X01-01、SUP-X03-01、SUP-X03-02，均为 P2；文档建议 2 项：SUP-X01-02、SUP-X02-01，均为 P3。另有独立单列的既有 P0：SUP-X02-E01，其顺序操作、真实宿主等待路径、成功返回与持久化数据丢失均已复现。

本批全部直接改动、相关公开契约、CLI/ACP/SDK 消费、原生事件与日志、错误/取消、CI 选择与退出、Windows 诊断路径、参考版本/许可证均已覆盖。剩余边界是仍在运行的两个 Windows 作业、历史未定位失败、H04 真实 Office 与 H05 本机参考交互；没有将它们写成通过或虚构已定位原因。

报告交由 root 统一安排整批修复；审查者没有在报告完成前分段要求作者修复，没有修改实现，没有进行第二轮审查。

## 6. 审查后的集中处理

本节为完整审查结束后的处理记录，不改写前文固定 HEAD 的问题、行号、定级与证据，也不构成复审。修复提交与最终 CI 由 `docs/dev-plan1.md` 汇总。

| 编号 | 处理状态 | 变更与验证依据 |
| --- | --- | --- |
| SUP-X01-01 | 文档已修正 | `interfaces.md` §8.1 分列进程内占用、恢复写锁、普通 prompt 重复/冲突和历史修订分支的代码与 data，保留既有线上行为。按原审查复现及当前 `_session_busy_error/_restore_session/_prompt` 定位核对；未改协议实现，未另跑测试。 |
| SUP-X01-02 | 文档已修正 | `interfaces.md` §8.4 补齐 `expert_team_progress`、三键 `mcpAppFollowup` 和四键计费 `rawInput`，附真实生产方法及现有消费断言；保留内部规则不推送、计费取消不放行等原语义。只做源码/字段定位，不将其写成新执行通过。 |
| SUP-X02-01 | 文档已修正 | `data-model.md` §5.2/5.4 把无 v2 命中才回退限定到搜索，说明显式读取合并旧正文，以及提取与追加去重的兼容参考；未迁移或改写旧记忆。依据原审查最小复现与 `MemoryReadTool.execute/read_context/_extract` 现有调用链。 |
| SUP-X03-01 | 本地修复验证完成；远端提交/CI另记 | 工作流先从触发的固定 `github.sha` 把单个诊断模块置于 `RUNNER_TEMP/box-agent-ci-diagnostics`，以独立模块名加载，再检出 `baseline_ref`；日志分别记录诊断与被测SHA。历史树不再需要新插件，原脚本、ACP fallback及失败码保留。精确证据见§6.2。 |
| SUP-X03-02 | 本地修复验证完成；真实Windows CI待验 | `windows_baseline_diagnostics.py:206` 在capture前保存 `sys.stderr.fileno()` 的副本，保持execnet原stderr而非已指向NUL的fd 2。新增真实xdist NUL拓扑的call/teardown两例修前2失败、修后2通过，释放阻塞前已收到worker阶段与栈，故意失败仍exit1；见§6.2。 |
| SUP-X02-E01 | 本地修复验证完成；远端提交/CI另记 | E02/D40契约已先补；核心/候选快照、同目录线程及进程事务、stale/busy双宿主通知和已启动IO取消收束均已接线。旧计划缺快照不再消费候选；无关新增及访问元数据保留。九模块279通过，最后初始化索引纳入事务后三模块50通过；见§6.1。 |

两个 P3 均已选择修复，没有未处理的 P3。H04 真实 Office、H05 本机交互和仍待收的 Windows 运行保持原验证边界。

### 6.1 记忆一致性修复证据

生产定位为 `MemoryPromotionConflictError/MemoryTransactionBusyError`（`box_agent/memory.py:574/582`）、`_memory_transaction/_promotion_candidate_revision`（`:601/612`）、`MemoryManager.context_transaction`（`:670`）、`plan_promotion/_validate_promotion_plan/apply_promotion_plan/reject_promotion_plan`（`:2049/2177/2197/2213`）。CLI计划消费位于 `box_agent/cli_memory_proposal.py:116`，ACP延迟应用与反向协商分别位于 `box_agent/acp/__init__.py:6103/7763`。

- 修前精确新增核心追加、同ID候选修改和候选删除三种场景，均没有拒绝旧计划：**3 failed / 1.09s**。修复在写入前检查生成时核心与19个语义字段组成的候选修订；不将等待结束后的新候选摘要补入旧计划。
- 原记忆、提升、上下文、工具、维护、提取、ACP、架构及新增一致性共九模块：**279 passed / 9.96s**。初始化索引随后也纳入同一事务，最终三个相关模块：**50 passed / 4.06s**。组间重叠，不累加为唯一用例数；没有运行本地全量。
- 新一致性模块含 **22个用例**，覆盖真实 `MemoryWriteTool` 成功后的文件字节保留、CLI/ACP批准等待及取消、旧DTO缺字段、延迟RPC格式错误、正常apply/reject、无关新增/访问元数据、两manager的验证至写入窗口、真实第二进程协作锁与超时、busy通知、模型等待期间候选变化、已启动IO取消收束。
- 新模块及既有ACP记忆模块已接入原三平台terminal及其路径触发：选择检查 **2 passed / 1.42s**；实际 **44 collected / 2.17s**（22+22），没有新增平台跳过。收集成功不等于Windows/macOS执行通过。

实现到达源码测试通过。`interfaces.md` 与 `data-model.md` 的受影响限定名定位已按冻结源码刷新；这项静态同步不构成复审或新增运行证明。事务不宣称隔离外部直接编辑，也没有增加跨文件崩溃恢复或修改旧逐条决定的语义。

### 6.2 Windows诊断修复证据

- 实际execnet NUL拓扑的阻塞call/teardown：修前 **2 failed / 41.63s**，修后 **2 passed / 2.98s**；保留故意失败退出1。测试包含原生与模拟Windows FD拓扑，不把模拟称为真实Windows执行。
- 外置诊断、无插件旧树、原main脚本和ACP fallback的成功/主集失败/ACP失败三组合：**3 passed / 7.48s**。为Windows把测试代理shell明确写为LF字节后，同三组合再次 **3 passed / 8.10s**。
- 真正启用插件运行诊断、settings_store和preflight三模块：**71 passed / 17.16s**，保留有限monotonic替身隔离、有界输出、关闭期观测、选择与退出码守卫。
- 历史完整SHA `4ee9c6df2658a088aa385de7c346f657a70e787a` 的原脚本及26个ACP Python文件在独立树验证。主集故意失败已真正进入pytest并保持exit1；原fallback完成历史ACP收集与执行：**1 failed, 246 passed, 1 skipped / 14.39s**，失败码1保留。失败为 `test_post_write_validation_detects_corrupt_evidence[raw-mismatch-raw_stdout_protocol_mismatch]`；精确复跑有插件串行、有插件原两worker及无插件原两worker分别通过（0.28/0.58/0.59s）。该失败未稳定复现，未改历史断言，也没有宣称已修复其原因。

以上确认历史入口不再被新插件导入阻断，原失败结果仍如实传出。未运行历史完整主集或本机Windows；实际Windows路径转换、当前全量与普通CI终态由后续运行补证。没有改测试时限、worker数量、原 `test.sh/preflight.sh`、版本或依赖。远端提交与CI结果以进度文档后续记录为准。

### 6.3 CI日志驱动的B33后续修复

原六项集中修复提交后，第四次Windows全量的实际日志定位到持续等待的MCP App跟进节点。随后在原调用流程中显式使用相同 `started_at`，稳定复现观察变化丢失；按D42先补契约再修复。此项是同批CI验证期间的B33修复，不增加审查轮次，也不改变前文六项审查问题的计数或定级。原日志没有记录观察时间值，不能把该复现写成已直接观察到当时Windows的时间值或唯一根因。

`Observation.order_key`（`box_agent/tools/mcp_app_followup.py:98`）使用请求开始时间与首次观察到达序号组成排序键，`observe/configure/acknowledge/consume_update/start`（`:212/242/258/286/315`）沿用同一事实。旧请求保持原先的先后关系；重选与确认不重新编号，未变内容继续去重。内部序号不进入工具回执或ACP载荷，provider、持久格式与生产等待生命周期均未改变。当前公开工具消费定位同步为 `McpAppFollowupTool._invoke_validated`（`:589`）。

作者的相同时间形状变化与类别重选用例修前 **2 failed, 51 deselected / 2.63s**；修后最终整个跟进模块与既有ACP消费模块 **96 passed / 50.34s**（54个跟进用例、42个ACP用例）。原较旧请求、所有者隔离、同内容去重、停止/取消、可见性与接管、真实ACP并发、传输关闭/重连、结果隐私、大结果和批量聚合断言保留；没有新增平台跳过或用sleep推进观察时钟。受影响测试驱动增加有界等待，使回归明确失败而非挂住worker，生产等待不因此增加新时限。

本项达到本地源码测试通过；真实Windows CI仍待后续运行。文档只同步这一受改模块的定位与作者验证事实，没有重扫记忆契约、执行pytest、修改原审查历史定位或开展复审。提交与平台终态继续由进度文档记录。
