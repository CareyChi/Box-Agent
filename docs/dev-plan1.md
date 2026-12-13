# 后端开发、批次审查与整体审查进度

## 执行基线

- 开始日期：2026-12-13。
- 基线：`main`，`955c9bf184ee51a080709ff2cc69dbfa99c69dcb`。
- 当前阶段：阶段二3a一轮审查的五项修复已随`5b1a0ab445eebcd9883849fab37c001e084b95dc`推送，当前同轮CI修复中。精确源CI49073869201已确认9 success、4 failure、2 skipped，唯一Windows完整作业仍in_progress；四份失败日志去重为8个FAILED节点，不能计为整批通过。D54先行澄清后，五测试文件候选均已完成且全文回读，待九路径统一冻结、普通推送与新CI，尚未新推。原审查仍为5项P1×3/P2×2，不追加发现或审查；3b与阶段三正式审查未开始。本机offline，H11保持；各平台及新候选验证只按实际CI记录。
- 开发顺序：补充批次 → 2e → 3a → 3b → 3c → 4a → 5a。开发全部结束后，再按同一顺序各做一次完整审查与集中修复，最后做一次整个后端的审查与集中修复。
- 主会话负责规格、拆分、验收、集成与进度；子代理负责实现、测试、只读审查与 Git。每批独立提交并推送 `main`，不强推、不改历史、不改版本、不打标签、不发版、不操作上游。
- 界面 U/W 任务不实施；需要界面配合的功能提供后端接口，并在下表或遗留事项列出缺口。
- 进度中的“完成”只表示已取得对应证据。源码测试、CI、真实 Office 冒烟与 Windows 本机实测分别记录，不能互相替代。
- 恢复工作时先读本文件；批次提交号在提交成功后立即补记，随下一次提交或最终进度提交同步。

## 批次进度

| 批次 | 任务 | 开发（状态与提交号） | 审查（状态与问题数） | 审查修复（状态与提交号） | 备注 |
| --- | --- | --- | --- | --- | --- |
| 补充 | X01、X02、X03、X10；审查修复E02 | 文档与基线记录 `6ac9230`；Windows入口 `4ee9c6d`；驱动修复 `5bc130b`；诊断 `c37e684`；时钟隔离 `f07cb2a` | 一轮完成；新增P2×3/P3×2、既有P0×1；见review/dev-plan1-supplement-review.md | 六项修复 `ae261da`、`4b1d194`；CI修复 `874f553`、`687ae426`、`00d2b30`、`9d49682`、`447b1e5`；Windows验证保留H03 | D42定向96通过；D44/D45组合101通过，背压2通过；D46现有9项通过。447的Linux主集/ACP、Ubuntu/macOS terminal及辅助共13作业成功；Windows取消且取证受阻，按D47继续。 |
| 2e | L05 | 开发 `3c66dd1`；CI修复 `5e36f5a`、`604b477` | 一轮完成；31路径，P1×5/P2×3，见review/dev-plan1-2e-review.md；含既有Git根因1项、后续3b整合1项 | 八项修复`11086d2c`及CI修复`f835425b`、`ac37295b`完成；原生focused95通过，同源10作业成功；Windows完整取消且计数/原因未知，按D47/H03继续。 | 原有分组与最小验证见下文；D48–D52及现行契约同步。环境离线后本机未执行，不把此前结果当作新候选通过；U17/U22不实施。 |
| 3a | L06 | 开发已推送 `bf82a82`；普通CI通过 | 一轮完成；21路径，P1×3/P2×2；新增/整合2、既有3，无P0/P3；见review/dev-plan1-3a-review.md | 五项修复及CI接线已推`5b1a0ab`；CI49073869201：9成功/4失败/2跳过/1在途，8个不同失败节点的五测试候选完成，待推待CI | 3A-R01/R02、3A-E01/E02/E03均在本批修复；D53/D54先行，离线agent沿用既有字段验证；修复后不复审，阶段三未开始。 |
| 3b | T02、K01、E01 | 开发 `3b726f5`；CI修复 `f04bbe4` 已推，普通CI全部通过 | 未开始；问题数 — | 未开始；提交 — | 三项共享接线及五个ACP管理RPC完成；定向315通过，CI修复225通过及文件身份53通过。U22首次信任界面不实施，后端管理接口已提供。 |
| 3c | T03、P01、P02 | 开发 `c71786a`；CI修复 `fbab890` 已推；该CI被4a接续取消，累计验证中 | 未开始；问题数 — | 未开始；提交 — | T03及共享入口、P01命令/实际能力上限、P02类型/局部策略三线；先文档后实现，单文件单作者。U18/U19管理面板及新命令选择器不做，后端提供列表和操作接口。 |
| 4a | K02、T04 | 开发 `41bf5f8`；旧Windows诊断失败由f07cb2a修复；累计跨平台结果见下方记录 | 未开始；问题数 — | 未开始；提交 — | 文件与对话检查点、资源卸载与后台输出效率；两Linux主集/ACP及Ubuntu/macOS终端已实际通过。 |
| 5a | X16 | 开发已独立推送 `7daafd1`；647项全文清单、846契约锚点；验收修复714f972 | 未开始；问题数 — | 未开始；提交 — | 80规范命令+15别名、19管理子命令；纯文档未触发CI，执行树等于714f972；物理界面/D08缺口独立记录。 |
| 5b | 用户自测差异批次 | 通过（用户已自测）；不产生提交 | 通过（用户已自测）；不开展审查 | 不适用 | 按本次授权直接标为通过，不开展任何工作。 |

## 2e当前验收

L05的一轮完整报告与八项处理记录见[2e审查报告](review/dev-plan1-2e-review.md)，P1五项/P2三项均已实施修复。集中修复为11086d2c，随后两次原生CI修复为f835425b、ac37295b；完整开发与验证过程、失败尝试及冻结证据已移入[执行历史](dev-plan1-execution-record.md)，不追加审查轮次。

当前被测源码为`ac37295b4f95815158d517c82fd142bab2039cfc`，tree`1f537a42179cf1b416930f67ae2a0dbcb305fb07`；[CI49066034794](https://github.com/CareyChi/Box-Agent/actions/runs/49066034794)按该精确源运行。

| 当前作业 | 已确认结果 |
| --- | --- |
| Windows console-and-pipes，150929879668 | success，95通过/1警告（43.05秒），04:26:14 UTC完成；包括29项PowerShell原生回归 |
| Linux Python3.12主集与ACP，150929822457 | success，04:37:11 UTC完成；主集17098通过/521跳过/4警告（711.23秒），独立ACP247通过/1跳过（10.09秒） |
| Linux Python3.10主集与ACP，150929822531 | success，04:41:48 UTC完成；主集17095通过/524跳过/2警告（981.65秒），独立ACP247通过/1跳过（12.88秒） |
| Ubuntu terminal，150929879682 | success，04:35:16 UTC完成；2202通过/30跳过/44警告（594.98秒） |
| macOS terminal，150929879662 | success，04:39:07 UTC完成；2199通过/33跳过/44警告（802.24秒） |
| Windows terminal，150929879629 | completed/cancelled，05:00:01 UTC结束；三次终态日志均404 BlobNotFound，artifact=[]；最终用例计数、退出码及具体取消原因未知；快速作业不能替代完整验证 |
| 辅助与条件作业 | 已取得changes、三平台ripgrep及teamwork成功日志；baseline/render/export按条件skipped，不计通过 |

05:02:29.419 UTC复核，精确源ac37295b的run49066034794与Windows完整作业150929879629均为completed/cancelled。整次run为10 success、1 cancelled、3个条件作业skipped；10个成功作业的完整日志当时均已取得，并暂存observer会话store；这些历史原始日志的当前可恢复性未确认，不将当时取得等同于当前仍可恢复。Windows三次终态日志请求均返回404 BlobNotFound，最终artifact=[]；没有取得FAILED/ERROR节点、最终suite计数、退出码或可确认取消原因。完整取证时间见执行历史，不能将达到配置时间点解释为取消原因。

该run现已封存，不再查询或重跑。该2e检查点按现行D47/H03保留Windows完整验证缺口并继续下一批独立只读审查；当时3a尚未开启，最新3a状态见下节。后续真实推送若取得具体失败，必须按证据修复。此为已有D47应用，不修改§1.8一般标准、CI范围或断言，不宣称run或完整Windows验证通过。

本轮7文件云端提交为61增/15删，冻结blob与mode核对一致，其他已比较844目录项及子树SHA保持。环境离线前的本机记录与后续云端验证分开：ac候选只做精确文本/全文回读核验，本机pytest、编译、目录同步未执行；实际原生95通过来自CI。该轮完整日志当时仅暂存在工具会话store，因offline未落盘；现保留已确认的取得事实与脱敏摘要，原始日志当前可恢复性未确认。公开仓库不保存原始日志，H11待环境恢复后核对本地WIP。

剩余阶段二范围的规划blob为`989c1c481316c2ecc706913a33831910fbc52d90`：3a21、3b85、3c75、4a42、5a9路径，共153去重路径，8个历史提交祖先及当前blob均核对，无未匹配。fbab890排除ci.yml与test_windows_baseline_diagnostics两条归补充，其他13归3c；这是绑定ac时期的阶段二历史范围规划，不是当前全仓库存，也不能替代阶段三逐文件清单；当时仅做元数据规划，未提前开展正式审查。

## 3a审查与集中修复

本轮固定审查提交为`b8d7b22ce7866a7d18234fdb9dfa280c403a264a`，执行源码与`ac37295b`等同。三组完整只读审查已经收齐，21条primary按13+2+6唯一覆盖；正式[3a报告](review/dev-plan1-3a-review.md)为一轮结论“要求修改”，5项问题为P1三项、P2两项，其中新增/整合两项、既有三项，无P0/P3。报告原始发现与锚点保留，全部P0–P2按本次授权在本批处理，不移交阶段三。

| 问题 | 级别与来源 | 先行规格与当前状态 |
| --- | --- | --- |
| 3A-R01 | P1，跨批整合 | D53：新用户hooks命名空间明确声明后不再追加legacy用户Hook；保留raw迁移及显式重复，修复已提交`5b1a0ab`，整批CI尚未通过，后续同轮修复见下文 |
| 3A-R02 | P1，新引入 | D54：取消时CAS冲突保留后写，原取消及两层清理诊断同存；终端及权限保存/批准存储共享叶已提交`5b1a0ab`，整批CI尚未通过，后续同轮修复见下文 |
| 3A-E01 | P1，既有 | D54：权限实际提交后取消，先完成文件/metadata/实际状态/控制器视图收束；修复已提交`5b1a0ab`，整批CI尚未通过，后续同轮修复见下文 |
| 3A-E02 | P2，既有 | D54：model null先准备完整继承模型/revision，真实同ID重开纳入事务和输入归属；修复已提交`5b1a0ab`，整批CI尚未通过，后续同轮修复见下文 |
| 3A-E03 | P2，既有 | Registry lookup前完成既有agent字段校验，非法容器值走exit2且无traceback；修复已提交`5b1a0ab`，整批CI尚未通过，后续同轮修复见下文 |

D53/D54及L06验收先于源码修复更新；R01的3份Hook源码/测试候选与其余4项的11份宿主/共享调用源码测试候选均已完成作者精确变换的逆向原文核验和候选全文回读。Host最终交接为`a82683111a5ebdbf5bf1d0c5485037c382aeb87b`，保留此前8文件交接`545dc626eb3ef9359e707a388b17bddd4879b711`；R02追加权限保存及批准存储的共享清理属于同根因处理，不增加发现或审查轮次。现行契约定位按最终候选声明更新，报告原始b8发现与锚点保持。

本机仍offline，未执行本轮编译、pytest、原生进程或目录同步；候选文本核验不等于运行通过，也不以原CI成功代替新候选验证。已提交的CI接线：工作流追加15个精确函数节点（Hook4、Host11），现有windows_acp为源7条及测试7条的单路径变更保留永久触发，既有patterns只补7条尚未覆盖的精确路径，并在现有preflight增加17个源码定义的正/负守卫场景。原9个选择参数、95项实测基线、15分钟时限及完整terminal矩阵保持，不增加job/依赖、不放宽断言或追加大型整套；15个节点和17个场景均为文本清单，不是本机收集或执行结果，最终实例总数及结果按实际CI输出记录。Host11、Hook3、CI3共17路径与六份文档已在同一提交推送；当前仅观察该精确新源的真实CI，不复审、不提前开展3b。

本批修复已云端普通推送[5b1a0ab445eebcd9883849fab37c001e084b95dc](https://github.com/CareyChi/Box-Agent/commit/5b1a0ab445eebcd9883849fab37c001e084b95dc)，parent`b8d7b22ce7866a7d18234fdb9dfa280c403a264a`，tree`bfbb21b2638e0a8b72418ffcf154dfb13a18c39d`。GitHub实际统计23路径、1602增/111删，22修改/1新增/0删除；23个远端blob及100644 mode与最终冻结清单相同，CAS以预期parent及force:false成功。相关9棵树的785条目中754条目及其中25个未改子树保持，差异仅23授权叶和8祖先目录；这些是树比较条目，不是全仓文件数。

当前待验收源码为`5b1a0ab445eebcd9883849fab37c001e084b95dc`，[CI49073869201](https://github.com/CareyChi/Box-Agent/actions/runs/49073869201)尚未终态。脱敏元数据已保存并全文回读为`5a2aa165f3ddeafcf6bfd9f5247d5f74bfe410e1`；状态快照为06:08:55.810 UTC，日志领取另按各作业时间记录。已取得13份成功或失败作业日志；该对象保存摘要与取证事实，不提供raw日志的耐久恢复，原始日志不上传公开仓库。

| 作业 | 真实结果与边界 |
| --- | --- |
| Windows focused，150953414661 | success，131通过/1警告，98.93秒；05:56:01 UTC完成 |
| Windows render，150953414675 | success，57通过，29.59秒；05:55:57 UTC完成 |
| Linux Python 3.12，150953341210 | failure，3失败/17138通过/521跳过/3警告，732.64秒，exit1；无已取得的独立ACP汇总 |
| Linux Python 3.10，150953341468 | failure，8失败/17130通过/524跳过/2警告，813.91秒，exit1；无已取得的独立ACP汇总 |
| Ubuntu terminal，150953414688 | failure，3失败/2235通过/30跳过/44警告，759.71秒，exit1 |
| macOS terminal，150953414742 | failure，3失败/2232通过/33跳过/44警告，836.59秒，exit1 |
| Windows terminal，150953414652 | in_progress，conclusion与completed_at均为null；尚无最终计数、退出码或结论 |
| 其余作业 | 其余7作业success；baseline与export两作业skipped，不计通过 |

四个失败作业合计17个失败实例，去重为8个节点；这属于原五项审查修复后的实际CI反馈，不是新增8项审查发现，不重新分级或增加审查轮次。

| CI失败组 | 精确FAILED节点 | 当前处理 |
| --- | --- | --- |
| 三个跨平台回调fixture | `tests/test_cli_permission_dialogs.py::test_interactive_turn_end_wires_plan_approval_chooser_and_applies_choice`；`tests/test_cli_runtime_permission_switch.py::test_permission_dialog_accept_all_edits_switches_mode_and_updates_footer`；`tests/test_cli_runtime_permission_switch.py::test_permission_dialog_mode_switch_failure_keeps_mode_and_shows_error` | 旧test double不接`_on_committed`而抛TypeError；两测试文件候选完成，原断言保持，未执行新候选 |
| 3.10的两个取消保存参数 | `tests/test_cli_settings.py::test_cancelled_save_keeps_later_writer_and_cancellation[different-bytes]`；`tests/test_cli_settings.py::test_cancelled_save_keeps_later_writer_and_cancellation[same-bytes]` | 外层取消的直接cause为None；按D54区分服务原对象与解释器Task外层，三测试文件候选完成，待新CI |
| 3.10的三个权限保存参数 | `tests/test_permission_rules_runtime.py::test_cancelled_rule_save_keeps_newer_settings_and_approval_writes[leaf]`；`tests/test_permission_rules_runtime.py::test_cancelled_rule_save_keeps_newer_settings_and_approval_writes[settings]`；`tests/test_permission_rules_runtime.py::test_cancelled_rule_save_keeps_newer_settings_and_approval_writes[both]` | 同一Task交付边界；原取消直接cause、全部可达冲突、后写及task.cancelled保证保持 |

回调fixture交接对象为`5c455c87f67dc6cc7a8276e1a6bbca7e3c49cdf5`：`tests/test_cli_permission_dialogs.py`候选`302f61023efc99f1ca859ad1b6ba0b48f5a34bec`，`tests/test_cli_runtime_permission_switch.py`候选`6d60277bd8bf4b150a39bcd12c7b67359ff61c16`；唯一替换可逆恢复5b原文，全文回读相等，原断言与pytest标记不变。本机未执行，尚未发布。

实际作业解释器为Python3.10.22与3.12.16。CPython3.10原生Task可新增外层CancelledError并以context连回服务原取消，3.12相应实现可直接转交原对象；这不等于生产代码丢弃诊断。D54先行澄清服务边界与解释器交付边界，接口草稿`6fd30c4fa51604e98e57ba05442ec6319adf8a40`及决策草稿`dd5c52efa65125445cc91c02e436e98ca097ed00`已全文回读。测试调整范围为`test_cli_settings.py`、`test_permission_rules_runtime.py`、`test_cli_experience_process.py`：捕获服务原对象，严格保留其直接cause断言，并要求首次Task交付沿cause/context完整可达原取消及全部诊断；保留取消状态、后写/版本/快照/receipt/input/次数断言，不skip、不加版本分支、不改产品代码。三份候选已完成，与前两份回调fixture组成最终五文件交接`a2b47a435fa97785912c22c78786ecfe2705dcf7`（12358 ASCII字节），固定5b原文，全部精确替换可逆且全文回读相等。7个既有测试节点、16个源码定义的参数实例只是文本清单，不是collect或通过结果；本机未执行。待五测试及四文档统一冻结后普通提交，不能把已有5b成功作业当作新候选验证。

原131项focused与render成功仅证明对应5b作业；四个可定位失败必须修复，H03不豁免它们。Windows完整作业继续由observer收取终态，当前不重跑、不宣称run通过；本机未验证、未同步，不启动3b正式审查。

## 当前验收与 CI

开发与历次CI明细保存在[执行历史](dev-plan1-execution-record.md)，补充批次一轮报告为[补充审查报告](review/dev-plan1-supplement-review.md)，Windows原始取证与来源另见[补充基线报告](review/dev-plan1-supplement-baseline.md)。上方3a节记录当前修复源与CI观察状态，2e节保留已封存的历史运行；历史成功结果不替代新执行树的验证。

补充批次最后源码447b1e5的CI49056493168：两Linux主集分别17025/500跳过、17028/497跳过，ACP各247/1跳过；Ubuntu terminal2134/6跳过、macOS2131/9跳过，合计13个应执行的非Windows-terminal作业成功且日志保存。Windows terminal150897793494超过30分钟job上限cancelled；原第七full源9d496823/job150886444283超过1小时cancelled。各三次终态日志404且artifact为空，无可定位节点或最终Windows计数，已封存，不再盲目重取或重跑。

D47按用户“无法自行解决的卡点记录后继续”授权，将上述未验证Windows完整门禁保留为H03，继续有同执行树其他对应成功证据的审查。当前连接没有run日志ZIP接口，网页登录需人工；本轮不等待。此限定不修改§1.8一般标准、不缩减Windows范围或断言，不把未知取消解释为已知环境问题。每次真实推送仍观察CI，所有可读具体失败先修；2e已取得的可定位失败已经修复，后续取得的具体失败仍须先修复，不适用H03豁免。

D47进度提交868e4529只改4份文档，docs/外2417个Git条目与447b1e5逐项相同；两次查询均未触发新CI，未宣称该文档提交运行过CI。主副本与两隔离副本正常快进，备份保留。精确SHA、tree、时间、日志尝试和证明摘要均移入执行历史，事实保持原样。

## 下一步与门禁

1. 3a五项修复已随`5b1a0ab`推送，其真实CI的8个不同失败节点现有五测试文件修复候选全部完成，D54释义先行，原断言保证保持。按最终九路径清单统一普通提交，再用精确新源CI验证；当前尚未新推，不以文本回读或旧源成功代替新测试结果。旧5b的Windows完整作业仍由observer观察，原五项发现不重写、不复审、不启动3b；H03不豁免可定位失败，H11保持。
2. 完成3a集中修复与实际验证后，按3b → 3c → 4a → 5a依次完成各一轮完整只读审查与集中修复。每批整轮报告结束后统一修复，修复后不复审；提交推送并核对实际CI，所有可定位失败先修，H03依上述限定处理。
3. 最后进行一次整个后端的完整审查，汇总去重后统一修复、推送、确认CI。H04/H05等人工环境限制独立保留，不阻塞可自主完成的工作。

## 整体审查



- 状态：未开始。
- 报告：`docs/dev-plan1-review.md`（阶段三建立）。
- 审查范围：整个后端，包括本次改动之外的既有模块；分模块只读审查后汇总去重，再统一修复。
- 范围规划历史：714f972时期的2428路径（2235纳入、193排除）及714/ac模块初案只保留为历史规划；旧逐文件tool-store检查点不可恢复的事实保持。该缺口现已补上新的不可变路径基线，索引为`57d524e4f103a5370c47aaa9c3b1e5d40644981c`（21326字节），固定source`5b1a0ab445eebcd9883849fab37c001e084b95dc`、tree`bfbb21b2638e0a8b72418ffcf154dfb13a18c39d`。完整2437个文件加357个目录树，共2794条目，按路径累计blob字节228459535；2327个唯一primary候选、110个pending、0排除。索引及13个分片共14个Git blob已完成全文回读；这是路径/mode/type/SHA/size元数据，没有读取实现正文或判定二进制，也没有进行整体源码审查。
- 阶段三开审仍须绑定届时最新HEAD，将其与5b库存做差集核对，更新新增、删除、改名及元数据变化路径，未变条目按既有SHA延续；110个pending还须明确primary，不能静默排除。重新核对总数、唯一覆盖与分配后分片持久化并全文回读，保留本次基线作历史证据；当前正式阶段三仍未开始。
- 曾为bugs.md的B17–B32共16条历史记录建立仓库外分工清单，并记录证据状态及生成者/provenance跨读；该临时清单当前可恢复性未确认，新路径库存不等于旧条目证据已恢复，阶段三仍按最新HEAD重新提取并随更新后的库存持久化。B25明确为设计行为，B22/B23遵守D10与U/W边界；未给出的实现路径、B21确切生成者及外部依赖源码当时只记定位缺口，未据此审查源码或判定已修/未修。正式整体审查仍未开始。
- 此前CI的定向进程排障未发现terminal所选3c夹具向组0、父PID或无归属进程发终止的路径。合成ACP替身退出后，后代继续持有stderr时，真实AcpHostProbe.stop在tests/acp_host/probe.py:101等待stderr任务，可在Linux3.12.16隔离复现；后代释放后完成（约0.60秒、exit0）。实际项目MCP使用独立stderr管道，不满足该直接继承前提，不能解释当时的Windows挂点或冒充原生Windows验证。上述历史观察仅作阶段三候选线索，原始临时日志或检查点的当前可恢复性未确认：M3主读probe、M9交叉读acp_eval/lifecycle.py；未评级、未修复、未增加正式审查轮次。

## 遗留事项

| 编号 | 事项 | 已确认事实与影响 | 后续处理 |
| --- | --- | --- | --- |
| H01 | 本机工作区连接 | 当前连接返回需重新认证，无法读取本机未提交内容；改在从已授权 GitHub 仓库检出的独立副本工作。 | 需要人工恢复连接后核对本机改动；本轮不等待。 |
| H02 | 本机专用规则 | D02 规定 `AGENTS.md`、`AGENTS.local.md`（若有）、`docs/directives.md` 等只在本机；远程无这些文件。本轮已尝试读取，无法获得全文。 | 按本次用户指令、可读取的项目文档与已提供的项目约束推进；不臆造缺失规则。 |
| H03 | X03 Windows全量及日志取证 | 第七9d496823/job150886444283与D46普通447b1e5/job150897793494分别超过1小时/30分钟job上限取消；各三次终态日志404且artifact为空，无当前失败节点、监督事件或完整计数。D46其余13作业成功。 本次ac37295b/run49066034794为10 success、1 cancelled、3 skipped；Windows150929879629于05:00:01 UTC取消，三次终态日志均404且artifact为空，未取得失败节点、最终suite计数、退出码或具体取消原因。 | 当前连接无run日志ZIP接口，网页登录需人工，不能无人值守补取；D47封存并按用户的卡点继续授权开展后续批次。Windows未通过，原完整作业与断言保留；未来可读具体失败仍修复，不沿用旧轮F/E计数。 |
| H04 | D08 真实 Office 冒烟 | 用户本机 Office 凭据不可访问，不能开展指定真实登录、对话与工具调用验证。 | 各阶段用模拟服务验证协议与行为；真实冒烟单独标为未执行，留待具备本机环境时执行。 |
| H05 | X10 本机参考程序 | 文档记录了本机参考仓库与 Windows 构建产物，本轮无法访问这些目录或验证其交互启动。 | 整理可核对的参考来源与许可证；不能完成的 Windows 输入界面实测保留待办，禁止启动 Claude Code。 |
| H06 | 5c 编号不一致 | `milestones.md` 的 5c 把独立运行时收尾标作 C07，而 `dev-core.md` 的 C07 已用于且已完成 CI 合并；本次明确批次清单止于 5a（5b 用户通过）。 | 不重新占用 C07 或擅自宣称 5c 已完成；独立运行时安装、宿主重启与新任务实测单独记录验证边界。 |
| H07 | Linux 执行环境能力限制 | 12个真实Jupyter用例需要的网络接口/ZeroMQ操作、14个渲染进程用例需要的AF_UNIX控制通道被当前沙箱以EPERM拒绝，最小socket程序已确认。 | 不修改安全设置或放宽测试；以每次推送的真实CI结果补充可用平台证据，保留本轮失败记录。 |
| H08 | PPT 基线失败未重现（B32） | 原全量18项stderr JSON额外输出失败；独立模块、xdist单例及全套收集单例均通过，根因未定。 | 后续CI与阶段三继续检查；不以复跑通过宣称已修复。 |
| H09 | 3c普通Windows终端长运行 | 150821558425超过配置30分钟后API仍in_progress、日志BlobNotFound，22:49:45 UTC结束为cancelled，早于修复推送；步骤仍无完成记录，具体取消原因与最终用例汇总未取得；22:52:20/22:52:51/22:53:22 UTC三次重取仍BlobNotFound，未创建伪日志，不能计为通过。 | fbab890把现有节点/线程诊断接入Windows terminal并保持原范围/时限；旧运行已封存；后续真实推送收集新CI，有可定位失败按证据修复。 |
| H10 | 本轮不实施的界面缺口 | X16记录U20双Esc回退选择器、U18管理面板、未知命令文案，以及legacy的/history仅消息数、退出统计/告别语/ANSI行为；源码或PTY证据不等于物理界面对齐。 | 留在全文对照清单，后续U/W任务按条目处理；本轮只完成相关后端接口，不以5b用户通过覆盖这些具体证据。 |
| H11 | 执行环境离线 | 本轮环境由reconnecting转offline；无法核对本地未提交文件或执行本机测试，一次补丁调用失败且无成功回执。已推f835及此前快进/冻结证据保留。 | 按D52使用固定远端源码、不可变候选blob和原有CI继续；不覆盖本地WIP、不称本机已验证。恢复后先核对文件与HEAD再合并同步；新CI和远端结果独立记录。 |
