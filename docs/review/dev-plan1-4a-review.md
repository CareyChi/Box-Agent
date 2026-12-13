# 4a 完整审查与集中修复

## 来源、范围与结论

- 执行源：`b824e6034e8123b2f5ee32570ca75cdbca46d3c2`，tree `bbe0c24265b7cafd56cc51377b350a131d0c83a1`；报告冻结时 main 为纯文档后继 `f82c2e2c0f43c2048a8e1f60bf945fc715bf9fe4`。
- 历史开发：`41bf5f8dc4cc33966de12fcf795e11f5c6b6fd34`，K02/T04。按当前功能、历史实现及真实消费者审查；大型宿主文件的实际覆盖范围逐项保留，没有宣称完成其余全部后端审查。
- 原暂停断点接续为同一轮，只读阶段已完整结束。42 条唯一主责路径为核心 5、会话 10、效率 8、宿主 19；四组完整历史差异共 4576 行。路径/blob、原断点及当前完成状态见[检查点](dev-plan1-4a-checkpoint.json)。
- 确认 **5 项必须修复：P1×2、P2×3**；均为本批新增功能暴露，无新增 P0、P3 或另列既有项。跨组同一根因仅计一次。
- **本次结论：要求修改。** 本报告先于源码修复推送；五项随后统一修复，必要验证完成即更新本批里程碑并推送，不等整体审查，不追加第二轮审查。
- [完整证据档案](dev-plan1-4a-evidence.json)保留四组原始报告、实际阅读范围、来源清单、五份复现脚本及结构化结果。脚本中的临时路径用于定位原运行；所有数据都是隔离的合成场景。脚本 exit 0 表示缺陷观察断言成立，不表示修复通过。

## 必须修复

### 4A-CORE-02 / P1：日志重建后，新回合借用旧文件检查点

**位置：** `box_agent/file_checkpoints.py:500–580,599–607`；真实上游为 `SessionLog.open(recover=True)` 及 `session_log.py:872–910`。

Store 只核验 session/workspace 和 `start_seq`，没有核验日志世代。真实 API 复现先完成 `a.txt: old-history-before → current-file`，随后在隔离日志尾加入非法完整 JSON 行，公开 recover 将旧日志归档并重建空日志；原 sidecar 仍存在。新零写入回合与旧 row 的 `start_seq` 都为 1，list 把两者都标 active，prepare 选旧 ID，restore 把当前回合未写的文件改回 `old-history-before`。

这是恢复归属错误；旧 after 仍与磁盘相符，所以内容预检无法补救。session ID、workspace 和初始 revision 相同也不能证明属于同一日志。修复按 D68 在读取旧 row、恢复 journal 前核验持久日志身份；旧格式普通会话可迁移，重建或不匹配的旧证据隔离保留，新世代仍能捕获和恢复新回合。

### 4A-SESSION-01 / P1：conversation 恢复绕过输入接纳门

**位置：** `box_agent/session_control.py:480–492`；对照同文件 `515–518` 的 code/both 配置门，以及 `agent_session.py:130–146` 的输入接纳。

在真实历史准备完成、提交前设置唯一 barrier，公开 conversation restore 的 `_host_configuration_busy=false`；并发 `session.add_user_input` 成功返回，日志已 flush、幂等查询已确认接纳。恢复继续后返回 restored，但新输入被撤出 live、有效历史及幂等查询。同场景 both 的配置门为 true，在接纳前明确拒绝输入。

原始 JSONL 的 seq 9 仍保留，不是物理删除日志。错误在于已成功接纳的待执行输入被另一事务撤回。D68 要求 session-backed 三种恢复模式共用完整配置边界，覆盖准备、持久提交和 live 激活。

### 4A-CORE-01 / P2：后到 I/O 错误替代原取消

**位置：** `box_agent/file_checkpoints.py:117–145,881–939`。

在真实 prepare 的 rollback blob 保存及 commit 的首次 journal 保存处分别设置线程 barrier，取消宿主任务后让工作线程以合成 ENOSPC 收束。两种场景 `task.cancel()` 都成功，但最终抛 OSError，`task.cancelled()==False`。文件仍为 new、历史未变；没有把该观察扩大成文件损坏。

`_settle` 只捕获取消，后到普通错误越过已保存取消；`_prepare_io` 的外层取消也会被清理错误替代。按 D68 保留原取消作为主异常，先收束实际工作，再连接完整 I/O 因果诊断；没有取消时保留普通错误类型。

### 4A-SESSION-02 / P2：撤回文本仍进入下一 Skill 子进程

**位置：** `session_control.py:486–505`、`cli_commands.py:1166–1178`、`cli.py:3318–3320,3891`、`tools/skill_execution_env.py:24–44`。

真实 CommandController 显式 conversation/both 恢复返回 handled、resume=None，继续使用同一 Session。Agent live 已去掉第二条用户输入，但外层 source_text 与 Bash 的 `BOX_AGENT_SOURCE_TEXT_B64` 仍保留它。按 CLI 实际方法追加下一输入，再用真实 BashTool 启动 Python 子进程，子进程读到“保留项 + 撤回项 + 新项”，live 只有“保留项 + 新项”。两种模式、两个子进程均退出 0。

该来源实际由现有 Skill 的事实核对消费；报告不推断已生成错误文档或发生越权。按 D68 从有效用户事实重建外层来源与工具环境，包括历史已提交激活、随后才传播取消的情况；code-only 不裁剪来源。

### 4A-EFF-01 / P2：摘要前缀候选被计成已完成资源卸载

**位置：** `kernel/context_engine.py:1545–1557,1730–1807`；消费为 `kernel/loop.py:1410–1509`、`context_control.py:217–228`。

真实完整文件读取的 seq 为 7，之后完成八个短回合并执行 manual compact，最终摘要 cutSeq=39。实际新增资源占位持久替换和 live 占位均为 0，但完成日志报告 transformed=1、tokens_saved=9404（10465→1061）；最终摘要 after 为 1328。PreCompact、摘要各一次，原全文仍可取，live=replay。

候选确实减少过摘要请求正文，但最终被切掉的前缀没有对应持久占位变换。完成指标仍沿用全部候选，违反实际替换数与持久完成事实的契约。按 D69 仅统计最终发布 surface 中的实际资源替换，并对该同一集合重算同口径 before/after。无日志而原文已外置的合法 suffix 仍可计数；不能仅以 seq/rewrites 字典为空漏计。保留有效 suffix、resource-only、手动摘要意图及一次 PreCompact，不增加前缀写入凑数。

## 覆盖与排除的疑点

| 主责组 | 路径数 / 历史行 | 完整覆盖的批次行为 | 独立确认 |
| --- | --- | --- | --- |
| checkpoint_core | 5 / 1879 | 五文件全文；捕获 owner、before/after、容量、锁、预检、替换、补偿、journal、重开与取消；实际文件工具/child/线程消费者 | CORE-01/02 |
| checkpoint_session | 10 / 1031 | SessionOptions、装配、turn/stream 归属、完整日志与历史服务、输入接纳、分叉、投影、队列及下一工具来源；大型 Agent 的受影响方法逐段记录 | SESSION-01/02 |
| efficiency | 8 / 999 | 候选/原文保存、同口径预算、摘要保护、提交与事件、真实 Bash 字节游标/owner/turn/filter/结束/取消；两份新测试全文 | EFF-01 |
| root_host | 19 / 667 | CLI 显式/默认入口、无头默认关闭、两种终端消费、ACP 有界通知、三平台 CI 接线、当前契约和实际入口测试 | 无重复计数 |

已排除“手动压缩完全漏写资源替换”：保留 suffix 会经 `_compaction_plan.rewrites` 持久保存；EFF-01 只针对最终计划之外的候选指标。恢复后的资源 ledger 在真实消费前 reconcile，不能仅因未显式 rotate 判为错误。队列、accepted cache、图片、Goal/Plan/Todo、Skill 投影已有恢复路径；未构造的 current_turn_id/waiting 疑虑没有评级。默认 rewind 的同 ID 重开与显式模式原地恢复分别核对，没有要求它们改成同一 UI 路径。

## 验证依据

当前执行源的 [CI 49131488693](https://github.com/CareyChi/Box-Agent/actions/runs/49131488693) 对应门禁已通过后才恢复余下正式阅读，所有日志校验了 checkout b824。重叠测试不相加。

| 作业 | 实际结果 |
| --- | --- |
| Linux 3.10 主集 / ACP | 17606 passed、532 skipped；随后 ACP 247 passed、1 skipped |
| Linux 3.12 主集 / ACP | 17609 passed、529 skipped；随后 ACP 247 passed、1 skipped |
| Ubuntu terminal | 2490 passed、34 skipped |
| macOS terminal | 2487 passed、37 skipped |
| Windows focused | 315 passed、6 skipped，321 个完整节点 |
| native/build、三平台 render/ripgrep | 成功；build 使用 --skip-tests，不重复算全量 pytest |
| Windows 完整 terminal | 审查门禁冻结时仍 in_progress，按既有 D47/H03 单列，未计成功 |

五个仓库外复现都使用当前虚拟环境和真实业务入口，Linux/Python 3.12.16；最小 barrier/合成磁盘故障仅用于对应问题。依赖清单与原始输出见证据档案。它们确认缺陷，不冒充原生 Windows/macOS 的新验证。先前 core 39 passed 保留其原运行时间与源码归属，本轮没有重复启动同源全量。

## 集中修复状态

报告先行时五项均待修复。文件单作者分工：核心组修改 file_checkpoints 及核心测试；会话组修改共享 Session 恢复及会话测试；效率组修改共享 context engine 及资源测试；主会话同步规范、必要集成和发布。修复结束后在本节记录真实命令与结果，即时更新 4a 里程碑并推送；5a 结束并推送后才开始整体审查。
