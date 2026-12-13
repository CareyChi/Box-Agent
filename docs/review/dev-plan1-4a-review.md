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

## 089发布的集中修复记录（历史，adc1b32基线）

本节追加实现与验收事实；以上完整报告、5项发现及b824固定源码锚点原文保持。没有追加审查轮次；五项集中修复和必要同源门禁已完成，随本批普通提交推送，原生新CI待实际结果。

| 编号 | 级别 | 处理状态 | 当前证据 |
| --- | --- | --- | --- |
| 4A-CORE-02 | P1 | 源码测试通过：header五字段log_identity、分代根、legacy迁移和完整根隔离；核验先于采用row/恢复journal | 核心两文件53通过（含新14参数）；新空回合不借旧checkpoint，旧证据保留，新世代仍可恢复 |
| 4A-SESSION-01 | P1 | 源码测试通过：三种session恢复共用配置/输入门，覆盖prepare、durable commit、live activation | 新模块16通过；兼容13通过、真实CLI1通过分别记录，同源组合82通过，原生CI待验 |
| 4A-CORE-01 | P2 | 源码测试通过：保存原取消与诊断，退出取消处理后收束IO并连接迟到故障，原取消主交付 | 核心53通过内含prepare/commit、重复取消和无取消普通错误；原脚本修后task.cancelled为真且文件/历史保持 |
| 4A-SESSION-02 | P2 | 源码测试通过：中立同步激活回调按有效原始用户事实重建来源与真实Bash环境 | conversation/both、压缩前原文、local_reply排除和提交后取消均进入新模块；code-only保持来源 |
| 4A-EFF-01 | P2 | 源码测试通过：最终surface实际替换集合决定resource完成诊断和同口径预算 | 资源模块13通过（含新3节点）、保护切点另3通过；旧实现新3节点失败，修后原探针无虚假完成诊断 |

SESSION冻结为agent_session、session_control、session_history、新test_checkpoint_session_restore及interfaces五文件，328增/7删。真实新回归基线2失败；首修14通过/2新夹具期望失败，按runtime摘要修正并加入local_reply后16通过（2.36秒）；既有兼容13通过（4.23秒）、真实modern-both CLI1通过（6.36秒）。各运行及原脚本分别归属，不相加。新模块四函数16参数没有平台skip；其中真实Bash/Python来源消费沿既有Windows原生PowerShell命令分支，本机仅实际运行Linux。

EFF冻结仅context_engine与resource测试，125增/2删，blob分别`9081e8bf9f5c47c756e77ba30c43fc0819e94288`与`cb7b59138e5439989516126a47a3ca2087566984`。新三节点旧实现3失败（2.62秒）；修后资源模块13通过（3.15秒）、原保护切点另3通过（1.24秒）。修后原探针cutSeq=39、总体10470→1339保持，resource完成诊断为空，summary/PreCompact各一次，零新增持久占位、原文可取且live=replay；修前同探针9399节约与报告原9404属于不同路径长度版本，未混用。

CORE候选清单`5ca7bf8d52dd3cab020882ee4b0ac9b45ba25fb4`、完整补丁`51269e3f5dea09c63cc6220c442bdf4a676f8a42`已回读。产品仅file_checkpoints，测试仅recovery模块，另同步D68/data-model；原test_file_checkpoints未改。原两核心整文件53通过、0失败/错误/跳过/警告（3.111秒），含新14参数；这是adc1会话依赖上的作者组结果。RestorePlan/prepared_history接口保持，log_identity不进入公开operations结果；世代身份与迁移细则见data-model§4.1。原脚本的修前缺陷与修后正确结果按各自source_sha256区分，修后不因沿用b824元数据标签冒称基线已修。

三组候选已在独立集成区合并并冻结执行文件。CI保留原90选择顺序、15分钟和完整terminal矩阵，追加12个精确函数共102 selectors，六个缺失路径接入原windows_acp和现有守卫。指定四测试文件同源一次运行实际82通过（6.98秒、exit0），12绑定文件前后不变；没有将作者组计数相加。最终102 selectors实际收集354节点（8.96秒、exit0，无收集skip/error/warning），88精确路径逐条真实main全部触发，既有两个guard函数展开34通过（1.23秒、exit0）。preflight.sh --skip-tests实际exit0（wall51.439秒）：锁定依赖、compile、sdist/wheel完成，没有运行整库测试；53绑定文件前后不变。执行冻结`002f9a91728d6861d546c97a8c6c763fdfe53498`及11候选全文回读相等，原生新CI尚未运行。候选回读和Linux实测均不等同Windows/macOS或整批CI通过，D08/其余环境边界见进度遗留项。

报告中的“审查门禁冻结时仍in_progress”保留原时点：其后b824/run49131488693已completed/cancelled，13成功、1完整Windows取消、2条件跳过。Windows151135516320于16:38:04 UTC结束；16:38:37和16:39:28终态日志均404，artifact为空，最终节点/计数/退出码及原因未知，Verify步骤元数据仍未完成。收据`9813bc9caa3bd17a5a56bf9a9e75b6006a348330`完整回读后封存；按D47/H03继续本批修复，不把整CI或完整Windows计为通过。

## 089并发整合完成

报告先行提交`adc1b32`之后，远端`089b1f64`先发布同一五项发现的修复。本会话候选`559f7c01`创建后因expected-head校验失败而未移动main；没有覆盖并发提交。本次以089为父整合双方有效实现与完整新增回归，仍属于原五项的一次集中修复，没有第二轮审查。

| 接缝 | 最终处理 |
| --- | --- |
| 检查点身份与取消 | 产品原样保留089的五字段log_identity对象、完整SHA256 generation、legacy原地迁移与journal先补身份、完整根隔离和wait收束；保留双方回归，原核心文件不新增兼容分支 |
| 会话恢复与用户来源 | 保留on_activated和原16项回归；单一helper读取有效原始user事实，真实同回合补充保留，runtime/local_reply排除；成功回调一次，门内finally仅补尚未尝试的已提交revision，回调自身失败不重试 |
| MCP原文与压缩计量 | 冻结前沿既有input_context保存原userRequest；旧MCP无可证明原文时省略来源而保留对话重放。资源计量只替换原effective消息content，实际发布集合为零则无完成诊断，双方新增测试完整保留 |
| 必要验证 | 最终七模块同源一次运行209 passed / 11.01s；CI接线106 passed / 6.78s。Windows focused保留原90选择顺序，以六个完整模块覆盖双方全部新增节点，共96选择器实际收集517项 / 5.60s，49条选中产品/测试路径命中触发；时限和完整terminal矩阵保持 |

作者组分别为核心68P、会话/MCP107P、效率34P，最终209P是七模块实际组合输出，未把作者计数拼作未执行的命令。会话合并首轮105P/2F来自新夹具把ACP turn/binding写入职责归给SDK，修正夹具后107P；源码未因这两项失败改动。早期本地54P/87P/31P与089记录的53P/16P/13P及82P组合各按其源码留档，不外推为当前源通过。

组合测试和收集均exit0；随后临时汇总脚本因Python导入路径退出1，修正元数据汇总后exit0，没有重复pytest或把汇总失败隐藏为成功。完整日志、双方原报告、最终源码指纹和收集节点指纹见[整合证据](dev-plan1-4a-integration-evidence.json)，未发布本地候选见[历史证据](dev-plan1-4a-fix-evidence.json)。

历史若将合成续话误存为source=user且没有区分事实，不按文字或回合位置猜测剔除；当前类型化TASK_CONTINUATION明确为runtime。MCP旧记录缺少原用户事实也不事后编造。真实Office、完整Windows和其他环境限制仍单列；本机测试与收集不替代精确推送源CI。4a里程碑维持完成并随本次源码推送，5a正式审查等待对应门禁；5a完成先推送，再进行整体一次完整审查和一次集中修复。

## 5710并发接续引入的两项集成回归（集中修复完成）

本节仅追加`5710cba23925aa35628ec682fb5a55317515397e`接续实现的两项回归，固定tree为`e89f23fdcbee5ae30eae5fb141cd7a445945864d`，父提交为089b。完整22路径只读集成核对最终报告`7c51c475b82e44aa286a12858267a8d6af5447f9`已被主会话接受，替代初版；原完整审查42路径、5项发现、评级、b824固定锚点及以上全部历史内容保持。本次没有新增完整审查轮次。以下两项分别为P1/P2，来源是5710并发接续，不重计原五项。

### 4A-INTEGRATION-01 / P1：共享会话反向依赖终端宿主helper

**5710位置：** `box_agent/agent_session.py:130–134`；`box_agent/session_control.py:110–133`。

**触发与证据：** AgentSession恢复用户来源时，从session_control导入`_restored_user_source_text`。session_control归终端宿主服务，agent_session归共享会话层，现行架构与dev-core§1.1/§1.2要求依赖由宿主指向共享；延迟导入不改变反向依赖事实。089共享实现没有这项宿主依赖。证据为精确差异与分层契约核对，本项尚未运行新复现或修复测试。

**修复边界：** 把单一helper归回既有共享/中立层，或由AgentSession保持唯一实现；两处新增测试的导入随实际所有者同步。D70的有效原始用户事实、真实同回合补充、runtime/local_reply排除、MCP旧记录缺原文时省略来源及现有回调/签名/断言全部保留。不增加层、RPC、设置键、持久字段或重复实现。

**处理状态：** 已修。单一helper已归回共享AgentSession，宿主调用共享能力，两处相关测试导入同步；原helper字节移动相等，D70事实选择与全部既有断言保持。D71/接口先行，最终86P同源组合包含分层及来源回归，编译与差异检查通过；本节5710证据锚点保持，最终现行定位由契约文档同步。待本次统一普通提交与精确新源CI。

### 4A-INTEGRATION-02 / P2：finally补来源失败覆盖原主异常或恢复结果

**5710位置：** `box_agent/session_control.py:561–567`，回调定义及尝试标记为`:525–528`。共同前提为非code恢复已经持久修改revision、log未失败，且该revision尚未尝试来源回调。

**原异常路径：** conversation恢复在持久提交后、`on_activated`前激活失败，随后finally补来源再抛另一个异常，当前代码会用补来源故障替换原激活异常。取消变体是在提交后worker被barrier阻塞时取消拥有者，再释放worker并令激活和补来源分别失败；session_log原本收束worker并交还原CancelledError，finally的第二个错误却覆盖它。需要保留原主异常/取消对象和此前cause/context图，并使补来源故障沿图完整可达；不能吞掉次级故障、替换原取消或仅连接helper而不重新交付原主异常。

**正常recovery_required路径：** both恢复的live激活在on_activated前抛OSError/ValueError/RuntimeError时，file_checkpoints将原故障加入现有`LIVE_RESTORE_FAILED` warnings并返回正常字典，`state='recovery_required'`。其位置为`file_checkpoints.py:991–1000`，既有结果定义为`:753–764`。finally补来源的普通故障当前会阻止该字典交付。修复须保留state、全部原字段及旧warnings，把新增普通补来源故障记入既有warnings；不能改为restored、丢旧诊断或静默忽略新增故障。这里确认的是既有recovery_required返回分支，不泛化为吞掉任意成功结果的来源故障；新的CancelledError、KeyboardInterrupt、SystemExit按D71的控制权边界传播，不得按普通warnings吞掉。

**一次回调与验证边界：** 来源回调在调用前登记已尝试revision，回调自身失败不重试。取消清理仍保留task.cancelled及原主异常，原激活/来源错误都可从cause/context追溯；正常recovery_required保持原字典语义和旧warnings并记录新增普通故障。必要回归使用现有持久提交前后激活故障夹具及明确barrier，覆盖原取消、普通主异常、正常recovery_required和新控制异常，不增加新公开字段。

**处理状态：** 已修。先保存原主异常及已有链接、退出原异常处理，再执行一次必要来源补绑；普通补绑故障连接完整异常图并交付原取消或普通错误。recovery_required保留原state、files、conflicts及旧warnings，普通补绑故障追加既有warnings；已有控制异常保持原拥有者，只有原普通错误时新控制异常接管并保留原完整诊断。无原失败时普通回调错误原样抛出，任何分支都不重复回调。原5710定向8F/3P修后11P，最终86P组合包含这些边界；这是真实新源验证，不借用旧209P/106P或82P/34P。待本次统一普通提交与精确新源CI。

### 集中修复分工与当前验证

| 项目 | 当前状态 | 所有权与下一步 |
| --- | --- | --- |
| 4A-INTEGRATION-01 / P1 | 已修，同源86P及编译/diff检查通过 | 单一helper归共享AgentSession；21处接口+2处data-model现行定位同步，历史不变 |
| 4A-INTEGRATION-02 / P2 | 已修，定向8F/3P→11P，最终86P包含其中 | 原主/完整诊断、recovery_required旧字段与warnings、新控制异常及一次回调边界保持 |
| 进度与中央报告 | 已据实际修复与验证完成候选，待统一普通提交 | 原5710中央报告完整前缀保持；原5项和两项接续回归分别记录，CI须绑定新推送源 |

原089 CI已封存，脱敏终态收据`bf51d61faae4ed8c1e07d5d15cdd4d98815ce935`已全文回读：10 success、4 cancelled、2 skipped。Windows focused348P/6S/1W（151.01秒）与Ubuntu2523P/34S/44W（743.63秒）实际成功；3.12主集17650P/529S/4W（1006.78秒）完成但ACP29%中断，3.10主集17647P/532S/2W（982.19秒）与ACP247P/1S（13.18秒）虽有完整摘要，job仍cancelled；macOS90%中断无最终汇总。完整Windows于17:31:08 UTC取消，21分40秒，两次日志404、artifact为空、原因及计数/exit未知。3.10另有未定位节点的ipykernel pending Task诊断，不计pytest失败或已修。不能将取消作业、quiet参数推测或构建门计作整CI通过。

新5710/run49140393474的17:33:56 UTC快照为8 success、6在途、2 skipped，local-ci --skip-tests构建成功；该旧源仍独立记录，不能代替本次新修复CI。作者随后已在隔离候选上取得本节实际验证，未知原工作区/WIP仍未恢复。5a与整体正式审查未开始，原5b用户通过状态不变。

### 本次两项修复的同源运行

D71先行`5a984099f5f29613217bce9c9cc78e45eeb3de43`与接口先行`5ee1af9f2532e83447f7ecde9a826d09cddbb2bc`在源码之前完成。原5710基线定向11例实际8失败/3通过（4.64秒），修后同组11通过（2.27秒）。最终一次组合为两会话完整模块、既有分层模块与MCP来源/幂等函数，实际86通过、0失败/错误/跳过/警告（pytest10.95秒、wall13.559秒、exit0）；14绑定输入SHA前后相同，11定向已包含其中，不相加。两个产品及四个测试编译exit0，git diff --check exit0，helper原文字节移动核验相等。

最终9路径作者候选均已云端创建并全文回读，源码/测试已停止写入；接口只在先行规范上再更新21处当前锚点，data-model另2处，原历史发现位置保持。CI选择、矩阵、时限均未改，不做额外测试或本地完整构建。本次必要验证通过后统一普通提交，实际新源CI结果再独立登记。

冻结源码与实际验证完整收据为`8d67e8f5e5ac800cdd63247be72c27d804572eae`，完整相对5710补丁为`cedf92f82566480611ae6ed71ba23111f91f093b`，均已全文回读。作者9路径（2产品、4测试、3规范）全部冻结，发布代理再合入本进度与中央报告；新增会话恢复10参数由既有Windows focused整模块选择覆盖，CI文件、96选择、92触发路径及矩阵/时限保持。该覆盖事实不等于已经运行新原生CI。

## bf7发布后的CI夹具修正

两项集成回归已随`bf7e18d08e3d7fb9480345fa2b94b864ab81b836`发布，tree为`78f06f8a2323cf52fdb5d6d4a9fd882e8c4e7388`。以下是已定位CI失败的必要处理，不追加4a完整审查。原五项及两项集成回归的发现、分级和历史证据保持。

### 4A-CI-01 / P2：异常诊断夹具的预设context在真实抛错时失效

**位置与触发：** bf7的`tests/test_checkpoint_session_restore.py:510–534`，`test_restore_source_fallback_keeps_all_primary_error_diagnostics`的ValueError、CancelledError两个参数。实际[CI49142906993](https://github.com/CareyChi/Box-Agent/actions/runs/49142906993)的Python3.10作业151173436932在该函数的四诊断可达断言失败：2 failed、17709 passed、532 skipped、1 warning，923.37秒；主集exit1后没有运行ACP。

**确定原因：** 现有Python3.10.22环境独立运行原两个节点同样2失败。pytest-asyncio在Python<3.11使用backports.asyncio.runner.Runner，其Task继承纯Python`asyncio.tasks._PyTask`。`__wakeup`的外层异常处理仍活动，夹具执行`raise source`时解释器把预设的source context改成activation；实际产品trace证明旧context在进入`_link_cleanup_diagnostics`之前已不可达。该独立进程没有调用nest_asyncio.apply，不归因为其他测试污染。标准库的3.10/3.12、C Task/纯PythonTask对照也确认这是Task抛错边界差异，不是产品helper丢弃收到的诊断。

**集中修复边界：** 仅在该测试的fail_source回调里先真实抛出并捕获既有source context，再抛出source，使四诊断以解释器真实异常链交给产品。主异常身份、四个原诊断全部可达、回调一次、revision及配置门断言保持原样；产品代码、D71控制流契约、测试选择和CI矩阵均不变。两版本完整会话恢复测试模块及显式纯PythonTask下原两个节点用于必要验证；不以增加产品yield或减弱断言消除失败。

**先行与处理记录：** 本节完整定位和修复边界先行blob为`6ad45c3fba63b739c44dd230cfd44f695cad35d5`，随后仅应用该测试三行净增加。Python3.10完整模块30通过/3.94秒，Python3.12完整模块30通过/2.94秒；3.12显式纯PythonTask原两节点2通过/1.51秒，三次exit0，五个绑定源/测试指纹前后一致。测试blob为`76b2c3e89879bc3a93712c13847ac87c00f2d668`，原两参数及五条assert的AST相同，产品未改。完整源绑定、诊断与分源门禁见[CI证据](dev-plan1-4a-ci-evidence.json)；本次普通推送后新CI独立记录，不追加审查或扩大验证。

### 精确源门禁及5a暂停

bf7的Linux3.12主集17714通过/529跳过、ACP247通过/1跳过；Ubuntu终端2581通过/34跳过；macOS终端2578通过/37跳过。构建作业使用--skip-tests，仅证明依赖、编译与构建。Windows focused取消且日志404，Windows完整作业尚在观察；未将整CI或Windows记为通过。

5a于2026-12-13 18:10:56 UTC按当时已取得的上述成功门禁开始；18:13:54 UTC取得3.10失败日志后立即暂停，保留已读范围继续同一轮，未实施5a修复。3.10失败输出时间为18:10:31 UTC，早于实际取证，二者分别记录。5a范围补齐X16验收提交714f972的四条实现/测试路径，共九篇完整文档加四条验收路径；整体审查仍未开始。

## D72最终取舍：保留802夹具与已捕获异常图契约

本节为同一4a CI修复的并发取舍，不增加完整审查轮次。上方802的4A-CI-01全文、原42主责/五项发现、D71两项接续编号及原源码锚点全部保持。最终采用`802f8e34a82e03590bdccab69a2ccd7ea05d1d60`的自然异常链夹具；全部产品、测试、CI和新CI证据文件保留。

D54/D71从服务实际捕获到的异常图起保护。两份实际trace都表明：旧夹具手填source context在第一次raise进入服务前已被语言重新链接，捕获点已经不再含该边；没有捕获后丢图证据。802用真实except构造原诊断分支，产品收到四个诊断后仍须通过全部原断言；因此本次不改变共享run_session_io。802作者五个输入绑定前后相同，双版本完整模块各30P及显式纯PythonTask两节点2P按上方收据分别保留，没有在本次取舍中重复执行。

未发布的等待边界方案及候选规格`845e1f30d8be7170a5b53d31c80511ac526f59d8`/`494683699cd012214c30ff434e2e35fda1c8147a`已撤下。`a660c63367494ab533c3ae83dea07b64cd994c19`中的双版本各46P、`d4e114f5cd753453555b8a5b2af3edf4bf334430`完整差异和`1192a05d9e8ca5368ef44a4db9d25612451c5dd0`诊断仅为未采用候选历史；它们从未进入main，不是revert或历史改写，不计作802测试结果，也不把原手填边的丢失继续定性为服务已捕获后的产品缺陷。

bf7/run49142906993现已终态封存为5成功/1失败/2Windows取消/4跳过，收据`88fe62652fe3f57b2fedb5983d0aef7c63228c43`全文回读。两Windows分别两次终态日志404、artifacts为空，计数/exit/原因未知；3.10两FAILED及ACP未到达原记录保持。新802/run49146152697的18:27:03 UTC快照为2成功/5在途/1排队/4条件跳过，run层queued，尚无完整验收结论。5a继续上方已开始后暂停的同一轮13主责及已读范围，尚无完整报告或集中修复；整体审查未开始。当前详细进度见[dev-plan1](../dev-plan1.md)。

## D73：802实际验收边界与5a同轮接续

本节只追加当前验收处置，原42主责、五项发现、D71两项集成回归、4A-CI-01分级/位置和全部历史原文保持；不增加4a审查轮次。当前执行源为`802f8e34a82e03590bdccab69a2ccd7ea05d1d60`，d7b纯文档检查点没有改动执行内容，D72未采用的共享IO候选仍未发布。

精确[802 CI49146152697](https://github.com/CareyChi/Box-Agent/actions/runs/49146152697)已取得五个成功作业：Python3.10主集17711P/532S/2W（926.91秒）及ACP247P/1S（10.52秒）；Python3.12主集17714P/529S/4W（744秒）及ACP247P/1S（10.24秒）；Ubuntu2581P/34S/44W（790.10秒）；changes与local-ci锁依赖/编译/构建成功。未取得FAILED，bf7两实际失败未再出现；local-ci不重复计pytest/ACP。

Mac151183959683于18:40:31 UTC取消，steps为空、runner_id为0、名称/组为空且labels为macos-latest；18:42:20、18:43:09两次终态日志404，18:43:08 artifact为空。没有测试执行证据、最终计数、exit、可定位平台配置错误或已确认取消原因，单列H14，不猜quota/timeout。18:44:49 UTC已取得快照中两个Windows作业仍在途，H13/H03保持未知；整CI未通过，未将未知平台判为成功。

D73按用户授权及D47对该证据边界作有限处置，依据已实际成功的同源范围接续5a18:10开读、18:13暂停的同一轮13主责余项，保留已读内容而不重开完整审查。不修改一般审查标准、产品、测试、矩阵或时限，不盲重跑；如后续取得具体失败立即同轮处理并可暂停5a。3.10独立IOPubThread pending诊断仍无node，仅留整体M3/M9线索，不计FAILED或已修。5a报告尚未完整，集中修复尚未开始；整体正式审查尚未开始，5b用户通过保持。

本次18:44:49 UTC紧凑事实收据为`f34fad73e6de390698f0803a0b44699305f82d7c`，9862字节、全文回读；逐job源绑定、计数、时间及日志可恢复性边界据该收据保留。

18:46:01 UTC后续实际快照更新为5成功/2取消（Mac及focused）/1完整Windows在途/4跳过，无failure step。focused151183959651于18:45:32 UTC取消，18:25:32开始；当时终态取证刚开始，节点/计数/exit/原因未知。前述18:44:49收据保留原时点，H13不计通过，不按时长归因为timeout。
