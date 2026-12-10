# 第二轮完整审查

Verdict: REQUEST_CHANGES

Reviewed SHA: `3f121958a6feef09597637920cdc01a54f894700`

Preflight: success

TPR: complete

日期：2026-12-10。

**结论：REQUEST_CHANGES。三组完整审查已全部结束，共确认 10 项问题，全部为 P2。首轮原始复现与相邻契约分别判定；T1/T4 的相关契约和 C02 的共目录场景仍有未关闭问题。整轮报告提交推送前没有实施代码修复。**

## 冻结对象与执行顺序

| 对象 | 固定值 |
| --- | --- |
| 原版基线 | `da029d484c86eb83d5af1f55f372170c4fb7df1c` |
| 首轮完整报告 | [`b459d4de64233df857a926fbb50535922d2cbf0f`](https://github.com/CareyChi/Box-Agent/commit/b459d4de64233df857a926fbb50535922d2cbf0f) |
| 已发布首轮修复／本轮审查 Head | [`3f121958a6feef09597637920cdc01a54f894700`](https://github.com/CareyChi/Box-Agent/commit/3f121958a6feef09597637920cdc01a54f894700) |
| 本地对应提交 | `f24613fd518b4f28827a19c292ca72914c9940b6` |
| 完整 tree | `0fbd111878e9da07107d2b3f19044ab5cc2dacdf` |
| 产品目录 `box_agent` tree | `264102ba1dce20467b764ce2b4ce3dcc93c86fe7` |
| 精确 Head 的完整门禁 | `teamwork/local-ci`，job `148977177552`，success |
| GitHub Actions | [运行 48495661068](https://github.com/CareyChi/Box-Agent/actions/runs/48495661068) |

首轮报告完整发布后才实施整批修复，修复及验收记录已先推送。本轮各独占审查树在确认上述 Head 的完整 preflight 成功后，才开始完整代码审阅；范围是原版基线至本次 Head 的全部相关差异，包含此前保留的外部 CI/fixture、输入交接和 PTY 修改。没有仅审最新修复补丁，也没有覆盖这些额外提交。

产品、测试和既有文档在本轮审阅期间保持冻结。审查探针与原始输出保存在独立临时目录，不加入产品补丁。三组完整报告汇总、提交推送之后，才分派下一批修复。原 [first-review.md](first-review.md) 和 [first-review-fixes.md](first-review-fixes.md) 保留其各自检查点的事实。

## TPR、覆盖与归属

| 项目 | 本轮核查 |
| --- | --- |
| Task | 以 Box 原生运行时改善主 Agent、上下文、终端、Office 登录、模型/effort、MCP/CUA 与扩展生命周期；固定身份和原生协议保留 |
| Proof | 本次准确 Head 的四阶段门禁、平台矩阵、冻结安装验收、各分区原触发复验与新操作组合探针分别归档 |
| Risk | 持久化、工作区、权限来源、provider 路由、恢复与真实账号/桌面边界已记录；以下新确认问题没有被当作已接受限制 |
| Ownership | 原生循环、SessionLog 和 provider 继续提供共享契约；终端负责交互与入口，新增策略与生命周期位于能力模块 |

完整差异共 58 个路径：20 个产品路径、18 个测试、14 个文档、2 个 README，以及 `.gitattributes`、workflow、`pyproject.toml`、`uv.lock`。三组均完整阅读基线至 Head 的分配差异和必要调用上下文，所有路径归入下列范围：

| 分区 | 完整覆盖 |
| --- | --- |
| 终端 | `cli.py`、`cli_commands.py`、`cli_input.py`、`cli_output.py`、renderer 差异、`cli_settings.py`；所有命令分派、输入/权限交接、headless、配置、模型/Agent、恢复与工作区；新增或修改的 CLI 测试及现有 runtime/trace/renderer 契约、CLI 指南和 README |
| 运行时与会话 | Agent 定义/继承/策略与工具投影、上下文/压缩、会话 inventory/回收/恢复/rewind；`agent.py`/`core.py` 可选端口、`session_history.py`/`skill_runtime.py`；全部对应测试、runtime/architecture/benchmarks/计划与验收文档，并追踪原生 engine、SessionLog、MCP/Skill 接缝 |
| 兼容与扩展 | `terminal_auth.py`、`terminal_models.py`、`terminal_mcp.py`、`terminal_extensions.py`，`auth.py`、`config.py`、配置模板与对应测试/`test_user_paths.py`；共享/复制鉴权、能力目录/实际请求、MCP/CUA、插件/Skill；`.gitattributes`、workflow/preflight、依赖与锁、README 和全部相关开发及首轮报告文档 |

交叉入口按触发与责任保留一次 finding，未以文件重叠重复计数。导航图仍是 `1298dc225d95d37499ec754b564c8acf0d31d558` 的旧索引，结论依据冻结源码、测试与实际探针。三组结束时源码工作树均干净，Head 与两项 tree 保持固定。

## 问题索引

| ID | 等级 | 问题 | 首轮关系 |
| --- | --- | --- | --- |
| TR2-01 | P2 | clear 后当前与恢复请求都丢失 Agent/execution 指令 | 新入口；与 RR1 共享恢复背景但不是同一触发 |
| TR2-02 | P2 | 交互 setup 写入显式配置后，却重开相邻旧配置 | T1 原触发通过；配置选择契约重新打开 |
| TR2-03 | P2 | 单独 `--model-profile` 被忽略，未知 revision 也继续执行 | 新启动参数边界 |
| TR2-04 | P2 | headless 改模型重新应用不支持的继承 effort | T3 原触发通过；普通启动覆盖仍缺同步 |
| TR2-05 | P2 | 复合 Agent 权限激活失败后，模型与 metadata 已部分提交 | T4 原触发通过；复合事务契约重新打开 |
| TR2-06 | P2 | `/tasks set` 缺少 JSON 直接退出交互会话 | T2 原触发通过；另一新增命令入口 |
| RR1 | P2 | fallback 压缩成功后丢失活动 Agent 与 execution 指令 | 新压缩入口；与终端 clear 问题共享策略恢复背景，分别保留 |
| RR2 | P2 | 自动压缩比例被用作硬预算，拒绝仍能容纳的用户输入 | 新确认的上下文阈值问题 |
| C2-01 | P2 | 共目录且 native key 非 placeholder 时，共享模型仍匹配旧目录 | C02 部分修复，共目录组合重新打开；C03 本身关闭 |
| C2-02 | P2 | 插件注册表写入失败后，CLI 继续持有已关闭会话 | 新扩展生命周期失败边界 |

## 终端分区

### TR2-01 — P2：清空对话后丢失当前 Agent 和执行策略

- **最小位置**：`box_agent/cli.py:3318–3324`，调用 `agent.clear_history()` 后没有恢复仍被选中的运行策略；`/clear_all` 共用此入口。
- **条件与复现**：建立含唯一指令标记的自定义 Agent，并选择 `execution_profile=deep`；在真实 PTY 中对 localhost HTTP/SSE fixture 完成一轮，执行 `/clear` 后再输入任务，退出并以同一 ID 恢复后再执行任务。
- **证据**：第一条实际请求包含 Agent 与 deep 指令；clear 后与 resume 后的两条请求均不包含。`/status` 和 metadata 始终显示同一 Agent/deep。clear 删除 `source=runtime` 工作指令，恢复逻辑却因选择未变化而不重加。
- **影响**：界面显示所选策略有效，后续请求已失去主要工作指令，重启恢复仍不能纠正。证据是请求内容，未从 fixture 回复推测真实模型质量。
- **建议**：清空后按当前完整快照和执行策略重建必要工作指令并持久化，或让共享恢复逻辑核对实际有效消息。回归须验证下一轮及关闭恢复，固定 system 内容保持。
- **Pre-existing/关联**：否。原生 clear 已有，新增策略与该入口组合失效。RR1 是摘要 fallback 的另一入口，保留两个 finding 和各自复现。

### TR2-02 — P2：交互 setup 绕过显式配置重开旧绑定

- **最小位置**：`box_agent/cli_commands.py:460–462`，wizard 返回后再次调用 `terminal_config_path(self.config_path)`。
- **条件与复现**：目录中同时准备 `custom.yaml` 与 `terminal-config.yaml`，模型分别可区分；用 `--config custom.yaml` 启动，交互 `/setup` 选择通用 OpenAI provider 并保存 `chosen-wizard-model`，随后向本地 provider 执行一条任务。
- **证据**：wizard 正确更新 custom 文件；重开界面和真实请求却采用 sibling 配置的 `unselected-binding-model`，进程 exit 0。写入路径正确，错误在重开时重新采用默认发现。
- **影响**：用户刚保存的 provider/model 没有被当前会话采用，明确配置优先级被破坏。本复现仅使用本地服务，不声称实际用户数据已发往其他远端。
- **建议**：setup 返回并使用实际选中绑定；普通 provider 更新后不得重新发现并覆盖显式路径。Office 登录若生成独立配置，应明确传回其实际结果路径。
- **Pre-existing/首轮映射**：否，新增显式配置和终端重开接入。T1 的 CLI config/setup/doctor 与交互 doctor 原触发通过，但交互 setup 的配置选择契约 **reopened**。

### TR2-03 — P2：单独 model-profile 被静默忽略

- **最小位置**：`box_agent/cli.py:2524–2525`，仅 `terminal_settings.model is not None` 时调用 `set_model`。
- **条件与复现**：新会话没有显式 terminal model，仅指定 `--model-profile REV -p TASK`。在合成本地 provider 配置下，先用合法 alternate revision，再用 `--model-profile nonexistent-review-provider`。
- **证据**：合法替代 profile 没被绑定；不存在的 revision 也不校验，仍请求原配置 provider，返回 completed、exit 0。CLI 参数说明未要求与 `--model` 同时提供。
- **影响**：自动化明确选择 provider 后得到成功结果，实际仍走原路由，难以察觉选择被丢弃。
- **建议**：revision 独立存在时也解析校验并绑定当前/配置模型，保持与交互 profile-only 语义一致；若要求模型必填，应在发送请求前明确拒绝。不能忽略后继续发向默认 provider。
- **Pre-existing**：否，新增启动 profile 参数与条件分派的组合；首轮没有这个独立参数触发。

### TR2-04 — P2：headless 改模型重新应用不支持的继承 effort

- **最小位置**：`box_agent/cli.py:2526–2533`，普通 CLI 模型覆盖不采用切换 receipt 的实际 effort 结果，只在 model-reset-pending 路径清理旧值。
- **条件与复现**：本地原生绑定 fixture 首次执行 `--session-id saved-effort --model gpt-5 --effort high -p TASK`；随后只执行 `--resume saved-effort --model gpt-4o -p TASK`，没有再次显式指定 high。
- **证据**：新模型绑定后重新应用继承 high，报 `Effort 'high' is unavailable for gpt-4o: fast, low`，exit 1，第二次不发任务请求。相同恢复命令补 `--effort default` 则 exit 0，实际请求使用新模型且不含 high。模型名与能力来自该离线 fixture，不是对远端可用性的声明。
- **影响**：会话中本应允许的模型切换在 headless 恢复时被旧选择阻塞，与指南的“不支持原 effort 时清除旧值”不符。
- **建议**：区分 effort 来源，对明确改变模型/路由的启动覆盖，按实际绑定结果清理不支持的继承值并保存；本次显式传入的不支持 effort 仍拒绝。
- **Pre-existing/首轮映射**：否，新增 headless 设置恢复路径。T3 profile-only 和 model-null pending 原触发均已通过，本项是普通 `--model` 覆盖的另一入口。

### TR2-05 — P2：复合 Agent 激活失败后留下部分运行状态

- **最小位置**：`box_agent/cli_commands.py:391–397`，模型绑定和 `remember_model` 先于可失败的权限激活。
- **条件与复现**：真实 Session 处于 original、gpt-5/high、full，含原生 `ReplTool`/`ReplRuntime`；自定义 `restricted-new` 同时要求 gpt-4o 与 default 权限。当前 Linux 的原生 `sandbox_available()` 实际为 false；执行 `/settings set agent restricted-new`。
- **证据**：原生权限激活报 `The REPL sandbox is unavailable; restart the session with default permissions`。保存文件恢复原字节，但活动模型已为 gpt-4o、effort 已清除，controller 和 SessionLog 的 model 也已改变；Agent 仍 original、权限仍 full。使用真实 LLM binding、SessionLog 和 REPL 组件，**没有注入写盘失败、没有 monkeypatch 激活异常**，也没有启动 worker 或请求远端模型。
- **影响**：被拒绝的 Agent 切换留下混合状态，后续任务及恢复会使用已改变模型；只回滚设置 JSON 不足以实现 D22 所述的完整激活事务。
- **建议**：在任何绑定/metadata 提交前完成完整 Agent 候选的可失败验证，或建立覆盖模型、effort、权限、策略与日志的共同提交边界。
- **Pre-existing/首轮映射**：否，新增复合 Agent 切换事务。T4 项目 full、磁盘写失败的原触发通过；多设置候选的原生活动切换失败契约 **reopened**。

### TR2-06 — P2：tasks set 缺参使交互进程退出

- **最小位置**：`box_agent/cli_commands.py:654–655`，直接读取 `tail.split(maxsplit=1)[1]`。
- **条件与复现**：打开真实交互 PTY，在空闲时输入 `/tasks set`，不提供 JSON。
- **证据**：抛出 IndexError，main 输出 `Error: list index out of range`，exit 1；provider_request_count 为 0，下一条输入无法继续。
- **影响**：普通命令缺参关闭会话，用户必须重新恢复；原日志仍在，不是历史丢失。
- **建议**：在该参数边界检查 JSON 是否存在，返回既有 usage/ValueError，再调用 JSON 解析和 Todo。验证错误后仍能接受下一条普通消息，避免广泛吞掉所有异常。
- **Pre-existing/首轮映射**：否，新增 tasks 命令入口。T2 queue 越界、未知键和合法 model-null 原触发均已关闭，此入口另列。

## 运行时与会话分区

### RR1 — P2：fallback 压缩后附加 Agent 与 execution 策略从实际请求中消失

- **最小位置**：`box_agent/context_control.py:52–57`。控制指令恢复只挂到 `compacted_history_projector`；原生 `box_agent/kernel/context_engine.py:1589–1600` 的 deterministic fallback 使用 `_fit_fallback`，不调用该 projector。`box_agent/agent_profiles.py:469–475,488–493` 在恢复相同策略快照时又不重新追加指令。
- **条件**：已选择内置或自定义附加 Agent 策略和非 standard 执行策略；摘要连续返回非法格式，耗尽重试后进入原生 fallback。手动 `/compact` 和自动压缩均受影响。
- **复现与证据**：用真实 `AgentSession.open`、运行循环和 SessionLog，离线摘要 fixture 每次返回没有 `<summary>` 包装的文本；先完成 12 回合，分别触发手动和自动压缩。压缩后实际执行一轮，再物理关闭并重开日志、恢复同一策略快照，再执行一轮。手动路径由 42,533 token 压到 5,024，`mode=fallback`，摘要调用 5 次；两条路径的活动控制消息均从 `agent_profile/execution_profile` 变为缺失，当前及恢复后的真实请求均没有 custom/deep 指令，而 metadata 仍选择这两项策略。
- **影响**：UI 与会话记录显示策略仍有效，实际后续模型请求已经失去其工作指令，且关闭恢复不能纠正。原 system 内容未变，原策略文本仍在 durable 历史中；这是活动策略连续性丢失，不是原 Box 身份改写、原日志删除或硬工具权限绕过。
- **建议**：所有成功压缩结果都应恢复当前有效控制指令，包括 fallback；这些消息必须参与最终预算、compaction plan 和 durable commit。恢复相同快照时也需确认相应活动指令存在。补手动/自动 fallback、继续运行与关闭恢复后的请求回归。
- **Pre-existing**：否。原生 fallback 已有，本次新增 Agent/execution 连续性层遗漏了该路径。终端 clear 通过另一入口移除活动指令，另记为独立 finding，不重复计作同一复现。

### RR2 — P2：提前压缩触发比例同时缩小硬预算

- **最小位置**：`box_agent/context_control.py:53–56`，将传入原生引擎的 `inputs.token_limit` 直接乘以 `compact_threshold`。
- **条件**：最新用户规范等不可压缩的必需内容超过比例触发点，但仍小于真实安全输入预算。原生引擎同时把被缩小的 token_limit 用于最终容量判断与 `mode=blocked`。
- **复现与证据**：真实 AgentSession 的安全预算为 80,000，离线模型记录主任务与摘要调用。同一首次用户输入分别不设阈值和设置阈值运行，对照如下；两种无阈值输入均发送主任务请求并正常 END_TURN。

| 输入估算 | 比例 | 配置比例后的实际结果 |
| ---: | ---: | --- |
| 32,042 | 0.25 | 只发摘要，主任务不发；ERROR 显示 32,478 estimated history tokens，history/total limit 却均为 80,000 |
| 69,017 | 0.85 | 同样只发摘要；ERROR 显示 69,453 estimated history tokens，history/total limit 均为 80,000 |

- **影响**：启用提前压缩后，原本仍能容纳的最新输入被阻塞，额外消耗摘要请求。新建会话不能解决同一份输入，用户只能撤销阈值或删减原本合法的内容；文档常见的 0.85 也能触发。
- **建议**：区分“何时尝试压缩”和“能否发送请求”的容量判断。最终阻塞仍按真实安全预算及用户 `token_budget`；无法压得更小但仍在实际预算内的输入应能继续。补同输入的原生/提前模式和最新用户原文保留对照。
- **Pre-existing**：否。新增比例替换原生 token_limit 引入；原生无阈值对照已实际完成。

## 兼容与扩展分区

### C2-01 — P2：共目录且 native key 非 placeholder 时仍选旧共享能力

- **最小位置**：`box_agent/terminal_models.py:31–35,48–56`；隐式匹配的 credentials 限制为 `110–114`。
- **条件与复现**：将合成 `BOX_AGENT_HOME` 与 Office agent 目录设为同一路径；原生 `model-profiles.json` 的 Raccoon 条目具有合法、非 `box-agent-auth-json` 的 apiKey。默认共享登录先导入 context 128,000、仅 level_1 的旧记录，再由 Office 添加同模型的新 revision，context 32,000、仅 level_5。调用真实 `set_model(session, 'catalog-model')`，用原生客户端和 HTTP MockTransport 捕获请求。
- **证据**：同路径保留 native 角色和原 key，去重后没有共享能力视图；与 placeholder 绑定的共享客户端做严格 key 匹配时，当前记录被排除。实际仍返回旧 terminal-office revision、context **128,000**、token limit **96,000**、effort `off/level_1`；请求为 `model=catalog-model`、`max_tokens=8000`、`raccoon_thinking_level=level_1`。选择器当前 native 和旧 shared-import 还同时显示 selected，但不经选择器也能触发。
- **影响**：Office 更新后默认共享登录仍使用旧窗口及旧 effort，新目录缩小窗口时自动压缩预算可能过大；并非只有标签错误。
- **建议**：保留 native 原凭据及其他 provider 的同时，为共享登录提供当前 Office 文件的能力选择语义；不能统一把所有 native key 改成 placeholder。显式旧 revision 与独立复制登录的绑定继续保留，补此四条件组合的预算与实际请求回归。
- **Pre-existing/首轮映射**：否，新增共享目录组合。C02 的独立目录原场景通过，但本共目录条件 **重新打开 C02**；C03 保留自定义 provider/原凭据本身已修复。全程使用合成数据，不代表真实账号请求或鉴权文件损坏。

### C2-02 — P2：插件注册表写失败后仍持有已关闭会话

- **最小位置**：`box_agent/terminal_extensions.py:356–364`，尤其关闭后的 `357–359`；CLI 只在成功 receipt 后重开，见 `box_agent/cli_commands.py:933–936`。
- **条件**：已安装并启用插件；执行 disable 等生命周期变更，候选验证通过、旧 session/runtime 关闭后，注册表 `write_json` 抛出 OSError。其他同路径变更也依赖这个失败处理，直接复现使用 disable。
- **复现与证据**：先让本地原生插件 Tool/Hook 完成一轮，仅在扩展注册表写函数处注入 `OSError('fixture registry storage unavailable')`。原生 managed-session 层确认注册表字节未变、插件仍 enabled，但 session/runtime 均 closed，后续输入失败。真实 POSIX PTY + localhost HTTP/SSE 再完成一条任务，然后 `/plugins disable example.echo`；落盘错误后输入两条普通任务，均显示 `Error: agent session is closed`，provider 请求总数仍为 1。`/exit` 可正常退出。
- **注入范围**：只有注册表落盘函数被替换，模拟存储不可用；命令解析、真实终端、disposer、AgentSession、连接和后续输入为真实路径。没有把这一注入描述为本机实际磁盘故障，也不与 TR2-05 的真实权限激活失败混同。
- **影响**：一次保存失败使当前终端持续不能执行任务，须手动重新打开；历史和旧安装记录未丢失，不是不可逆损坏或权限绕过。
- **建议**：协调持久化和关闭的失败处理。若必须先关闭，失败后也应按原注册表重开同 ID 的可用会话，明确报告变更未保存；覆盖继续执行、原插件/历史保留和 disposer 次数。
- **Pre-existing**：否，新增插件生命周期的失败边界，首轮没有同触发 finding。

## 首轮问题的关闭映射

原始触发是否关闭和相邻契约是否仍有缺陷分别记录，不将首轮 16 项笼统标为全部关闭。新增 finding 的 ID 保留各分区原编号。

| 首轮 ID | 本轮判定 | 直接证据 |
| --- | --- | --- |
| T1 | 原触发关闭；相关契约 reopened | CLI config/setup/doctor、交互 doctor 的选中配置正确；交互 setup 重开仍错误，见 TR2-02 |
| T2 | 原触发 Closed；新入口另列 | 空闲/忙时 queue 越界、未知设置与六组 model-null 继承恢复通过；tasks 缺参另见 TR2-06 |
| T3 | 原触发 Closed；启动覆盖另列 | PTY 仅改 profile revision 后 effort=null，关闭恢复请求无旧 high；普通 headless 模型覆盖另见 TR2-04 |
| T4 | 原触发关闭；复合事务 reopened | 项目 full 与写盘失败不改变权限/metadata；用户 full 下合法项目设置通过；复合候选激活失败见 TR2-05 |
| R1 | Closed | 使用 CLI 已接入的 `SessionService.open_or_create`，purge 后同 ID 创建返回 `resumed=False`，新日志无 events；锁、回收未 purge、残留资源和损坏目录仍拒绝 |
| R2 | Closed | 真实 stdio MCP 的 v1/v2 原触发复验，hybrid→codex 后有效 target 或 registry/catalog/search 保留；重连替换、撤销、受限切换和 v2 direct mapping 更新回归通过 |
| R3 | Closed | 项目 Skill 选用、两轮任务、卸载、恢复和 rewind 在 v1/v2 均成功；物理关闭重开与保留消息/工具配对测试通过，原生严格模式仍拒绝缺失 Skill 且不写 revision |
| C01 | Closed | 宿主 disabled 的 enable/start/probe 在已注册与未注册路径均拒绝，不修改偏好、不调用 driver |
| C02 | 部分修复；共目录条件 reopened | 独立目录 live 更新、显式 pin 和复制凭据通过；共目录非 placeholder key 仍选择旧能力，见 C2-01 |
| C03 | Closed | 同路径 native registry 保留合法 provider、原凭据及跨 provider 显式选择，源文件不变 |
| C04 | Closed | 两个真实进程的 MCP/MCP、CUA-disable/MCP 交错均保留；文件事务内 fresh-read，网络 await 前释放锁 |
| C05 | Closed | 各 OS 安装并验证实际 rg；本轮精确 Head 四矩阵通过真实搜索 |
| C06 | Closed | 五文件 LF 属性、原期望 hash 保留；本轮 Windows CI、原 Git bytes 与 wheel 对照通过 |
| C07 | Closed | HOME/USERPROFILE 同时隔离；本轮 Windows CI 与鉴权聚焦通过 |
| C08 | Closed | 平台 Path 等价比较保留原生规范化；本轮 Windows job 通过 |
| C09 | Closed | 原生权限 JSON 的允许/拒绝两分支通过，生产 OS 权限检查保留 |

原报告单列的 preflight 缺口已关闭：本轮真实运行原四阶段脚本、按准确 Head checkout，并支持报告路径触发。本文提交形成的新 Head 仍需其自身实际检查结果，不能继承旧 SHA 的 success。

## 验证证据

### 精确 Head 的完整 preflight 与平台矩阵

[运行 48495661068](https://github.com/CareyChi/Box-Agent/actions/runs/48495661068) 的全部五个 job 成功；不是旧 incoming `bdb6320` 的运行，也不是审查者重新跑了一次全仓测试。

| Job | 实际结果 |
| --- | --- |
| `teamwork/local-ci` / `148977177552` | 锁定依赖同步、编译、原生及 ACP 测试、wheel/sdist 构建四阶段成功；原生 **15,886 passed / 486 skipped / 0 failed，812.66 秒**；ACP **243 passed，12.20 秒** |
| Linux Python 3.10 / `148977177359` | **944 passed，158.45 秒** |
| Linux Python 3.12 / `148977177466` | **944 passed，176.80 秒**；wheel/sdist 构建成功 |
| macOS Python 3.12 / `148977177039` | **944 passed，225.97 秒** |
| Windows Python 3.12 / `148977177398` | **925 passed / 19 skipped，182.00 秒** |

Windows 的 19 项跳过分别为 16 项 POSIX PTY 和 3 项依赖 shebang 的可执行 fixture；没有按 944 项全部运行计数。原生的 486 项 skip 也保留。真实 job 使用原 `general_review/ci/preflight.sh`；没有伪造外部 commit status 或声称部署了仓库外 teamwork/WSL 服务。

### 本轮分区运行与原触发复验

运行时分区在隔离 HOME/USERPROFILE、显式冻结源码 PYTHONPATH 下，禁用写入候选树的 pytest cache，执行以下仓库文件选择：

```bash
python -m pytest -q --tb=short -p no:cacheprovider \
  tests/test_agent_profiles_cli.py tests/test_cli_settings.py \
  tests/test_context_control.py tests/test_session_control.py \
  tests/test_runtime_integration.py tests/test_agent_run_options.py \
  tests/test_kernel_compatibility.py
```

结果 **162 passed，9.00 秒**；唯一 warning 为禁用 cacheprovider 后现存 `cache_dir` 配置未被识别。输出与 JUnit 位于独立临时目录。R1、R2 v1/v2、R3 v1/v2 的五次原触发探针全部关闭原问题；RR1/RR2 的四次离线实际运行探针则确认上述新问题，探针 exit 0 表示断言复现成立，不表示产品问题已修复。

终端分区使用同样的冻结源码/隔离 HOME、USERPROFILE、BOX_AGENT_HOME 原则，运行：

```bash
python -m pytest -q -p no:cacheprovider \
  tests/test_cli_settings.py tests/test_cli_commands.py tests/test_cli_input.py \
  tests/test_cli_output.py tests/test_cli_config.py

python -m pytest -q -p no:cacheprovider tests/test_cli_experience_process.py \
  -k 'purged or config_setup_and_doctor or invalid_commands or invalid_queue or null_model or pending_model_reset or profile_only or permission_picker or picker_stream or workspace_switch'
```

分别为 **141 passed，4.27 秒**，以及 **16 passed / 14 deselected，133.67 秒**。真实边界探针另覆盖 clear、setup、独立 profile、headless effort、复合 Agent 激活和 tasks 缺参，复现步骤与输入已逐项给出。额外正向对照：先持久保存用户 full 默认，再设置项目 model、effort、auto_compact、budget、threshold，实际请求与恢复成功，项目文件不写 full 字段；没有将合法继承用户权限误报为项目提权。

兼容分区在隔离环境清除外部 Office/MCP override，使用合成鉴权、本地服务执行：

```bash
python -m pytest -q --tb=short -p no:cacheprovider \
  tests/test_terminal_auth.py tests/test_terminal_models.py \
  tests/test_terminal_mcp.py tests/test_terminal_extensions.py \
  tests/test_terminal_compatibility.py tests/test_user_paths.py
```

结果 **96 passed，19.93 秒，无失败、无 skip**。另以原生 managed session、HTTP MockTransport、真实 PTY 和本地 HTTP/SSE 完成 C2-01/C2-02 两层复验。共目录鉴权完整周期也通过：共享登录、logout、再次启动仍 signed_out、重新登录、原生 refresh，以及保留明确的其他 provider；Office auth/config 除合成 refresh 的预期 token 轮转外保持，未误删源凭据。

各分区都没有修改产品来使探针通过；探针准备阶段的预算、路径或错误文案适配不列为产品问题。禁用 cacheprovider 的配置 warning 和 POSIX forkpty 的既有 DeprecationWarning 没有造成测试失败。以上选择集合可能重叠，不相加当作新的完整套件结果。

### 身份、成本、安装与平台边界

运行时与兼容分区逐字节对照原基线，五个固定 prompt/identity 文件全部相同；`box_agent/llm`、固定提示、`session_prompts.py`、`client_info.py` 与包身份文件的基线差异为空。完整 native/terminal-bound HTTP 请求序列化、工具调用配对及原生 client/organization/bearer/session/turn/title headers 对照通过。可选 compaction port 的默认省略、显式透传与公开签名测试通过；原生 SDK/ACP 不自动读取终端设置，SkillRuntime 默认严格恢复保持。

离线 benchmark 重跑与文档一致：25,604→9,655；摘要输入 26,561、输出 29；四次后续任务总交换量 102,730 对 65,524；101,932 字节原前缀完整保留，`provider_cache_hits=null`。这些是合成 fixture 的结构与成本对照，不表示真实账单或模型质量。

兼容分区直接核对已构建 wheel `4cf21389505ae4d74d5da4d6ce500880d75d5e3e9a9a52488cce56d1e62a2673`：全部 **1,342 个 box_agent 文件**、其中 **1,009 个 Skill 文件**与本轮产品树逐字节一致。构建提交 f2cb7d3 与报告 Head 的完整 tree 不同，产品 tree 相同。base/current lock 的 package/version 集合一致；文档相对链接、142 项规范名及连续序号通过核对。

本轮门禁构建、reviewer 的 wheel 内容核对、前述独立安装各有来源，具体产物和 16 项仓库外安装探针见 [acceptance.md](../development/acceptance.md)。审查者没有重新安装 wheel、使用真实 Office 账号、付费模型或实体桌面，也没有重启已安装 Office 宿主、构建原生可执行分发或访问真实外部 Git 插件服务器。新复现使用真实 SessionLog/运行循环、本地 stdio/HTTP、离线模型及合成凭据，Git 生命周期使用本地 Git，范围逐项说明。

## 非阻塞建议

无独立 P3。未证实猜想、个人风格意见和假设平台风险不计入确认问题。

## 后续顺序

三份完整报告已最终确认，统一提交推送本文及进度更新后才分派整批修复。下一批修复完成后单独提交推送，对新 Head 重跑完整 preflight 并再次完整复审。存在未关闭 P2 时不晋升 main，最终报告 Head 仍需取得真实检查成功。
