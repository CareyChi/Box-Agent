# 第五轮完整审查

Verdict: REQUEST_CHANGES

Reviewed SHA: `ba34dd6d535024a968d824299d929485325fd622`

Preflight: success

TPR: complete

日期：2026-12-10（Asia/Taipei）。

**结论：REQUEST_CHANGES。三份完整只读报告已全部完成并经主会话核验，原版基线至准确 Head 的 74 个分派路径全部覆盖，确认两项新 P2：交互启动附件被静默忽略，以及无效 steering 引用使终端丢失对仍在运行任务的控制。没有新增 P0、P1 或 P3。第四轮 R4-01、T4-01、C4-01、D4-01 的原始触发均已独立复验关闭；新的输入边界分别记录，不能用旧触发关闭或完整 CI 成功覆盖。整轮报告推送前未实施第五批修复。**

## 冻结对象与审查前门禁

| 对象 | 固定值 |
| --- | --- |
| 原版基线 / merge-base | `da029d484c86eb83d5af1f55f372170c4fb7df1c` |
| 第四轮完整报告 | [`eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e`](https://github.com/CareyChi/Box-Agent/commit/eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e) |
| 第四批首次发布 | [`42286536056b97351cbfeb923476ec9e3fdc06c1`](https://github.com/CareyChi/Box-Agent/commit/42286536056b97351cbfeb923476ec9e3fdc06c1) |
| CI4-01 补正 / 本轮 Reviewed Head | [`ba34dd6d535024a968d824299d929485325fd622`](https://github.com/CareyChi/Box-Agent/commit/ba34dd6d535024a968d824299d929485325fd622) |
| 完整 tree | `c750eb0b0ed15d887540c6668e161474c0c9cee3` |
| 产品 `box_agent` tree | `538286ae5dd7750863265a8ee699372f387cad86` |
| 精确 Head 完整门禁 | `teamwork/local-ci`，job `149092094754`，success |
| GitHub Actions | [运行 48529265667](https://github.com/CareyChi/Box-Agent/actions/runs/48529265667)，attempt 1，五个 job completed/success |
| 门禁完成 / 主会话独立核验 | `2026-12-10T11:07:01Z` / `2026-12-10T11:08:05Z` |

第四批首次发布的 Windows doctor 超时使旧运行 `48525246970` 整体 failure；完成定向诊断与局部测试环境修正后，主会话等待本轮准确 Head 的五个 job 全部成功，才开始第五轮完整审查。[fourth-repair-ci.md](fourth-repair-ci.md) 保留首次失败、诊断和修正来源。新成功不能反推旧 Windows 日志未提供的内部阻塞原因，没有覆盖旧日志或把旧失败重写为成功。

完整原版 base→Head 差异为 **74 个唯一路径**，运行时 19、终端 17、兼容/扩展/交付 38；分区并集与 Git diff 精确一致、无交叉遗漏。按类型为 23 个产品文件、21 个测试、22 个文档、2 个 README 和 6 个交付/依赖配置。额外原生消费者用于核实调用链，不冒充额外分派路径。

三组读取 AGENTS、审查标准、需求、当前实现及历史报告，完整阅读各自原版差异和新增文件；必要调用链回到实际源码与原生日志。图谱仍停留在 `1298dc225d95d37499ec754b564c8acf0d31d558`（2026-11-16、1,732 文件），仅用作导航。三个工作树结束时均干净；本轮脚本、日志、JSON/JUnit 只在独占证据目录保存。四份历史正式报告发布 blob、既有 fixes 和原 probe 未改。

## TPR 与归属

| 项目 | 核查结论 |
| --- | --- |
| Task | complete；保持 Box 原生身份、固定提示、provider 与 SessionLog，按实际行为核查终端、主 Agent、上下文、Office、模型/effort、MCP/CUA 和扩展 |
| Proof | sufficient for review；准确 Head 的完整门禁、同产品安装来源和独立真实进程可核查；新失败已证明，尚不能批准交付 |
| Risk | complete；待发输入、活动 run 所有权、持久历史、凭据、工具范围、关闭/writer 和用户宿主边界分别记录 |
| Ownership | CLI 消费原生 RunHandle、EventEnvelope/RunResult 与共享服务；通用 compact/projector 端口无产品名称分支，未复制 provider serializer 或 ACP 循环 |

## 问题索引

| ID | 等级 | 问题 | 原触发边界 |
| --- | --- | --- | --- |
| T5-01 | P2 | `--attach FILE` 被接受但未进入交互 controller 的初始待发附件 | T4-01 的同 ID 重开交接关闭；本项为首次启动参数接线 |
| T5-02 | P2 | 活动回合中的缺失 steering 文件使 UI 回 idle，旧 run 仍执行且取消/下一输入失效 | T2 的 queue 参数等错误触发关闭；本项为 OSError 与 finally 重放组合 |

## 阻塞问题

### T5-01 — P2：交互启动附件被静默丢弃

**最小位置**：`box_agent/cli.py:2900–2908`。`run_agent` 已接收的 `attachments` 没有传给增强交互 `_run_interactive_terminal`，新 controller 的待发列表仍为空。参数在 `1275–1276` 声明可重复文件/图片附件，`3843/3861` 从命令行传入；无头分支 `2765–2767` 实际消费。Pre-existing：否；参数与交互 adapter 均属于本次原版差异。

**触发与证据**：工作区存在 `STARTUP_ATTACHMENT_7fe129.txt`，执行 `box-agent --attach STARTUP_ATTACHMENT_7fe129.txt`，不加 `-p/--task`。CLI 正常接受并启动，但 `/files` 返回 `{"attachments": []}`；普通首条任务的实际 HTTP 只有用户文本，原生首个 user `input_facts.blocks` 也只有 text，`input/adopted` seq 12 的 `files=[]`。这是资源从未进入输入的接线缺口，不只是列表渲染遗漏。

同一进程执行 `/attach` 选同一文件，再提交任务，第二条 HTTP 含原生 `[File reference]` 与准备信息，日志 blocks 含 `resource_link`，adopted seq 21 含文件及版本。另一个进程以相同 `--attach` 加 `-p` 运行，单次 HTTP 正常采用该文件并 exit 0，证明文件、原生校验与 serializer 均能工作。

原始证据为 terminal 目录中的 `startup_attachment-xndzk9gj/{result.json,pty.txt,http-requests.json,events.json}`、`startup-attachment-detail.json` 与 `headless-attachment-control-results.json`。交互场景完整执行两次 HTTP、CLI exit 0；无头对照一次 HTTP、exit 0。包含交互场景的 `probe_cli_boundaries.py` 因后续不同场景的等待前提失败而整体 exit 1，未将整个组合脚本记为通过。

**影响**：用户明确指定的初始附件被静默忽略，模型实际缺少所选引用，用户无法从正常启动和完成结果看出输入不完整。flag help 和指南没有限定仅供无头使用。

**修复方向**：将初次命令行附件接入交互待发状态，在首条实际请求时复用 `prepare_input` 和原生校验。协调同 ID 交接与明确跨目标清空，只采用一次，不能重开后重新注入已消费附件。应直接验证启动 `/files`、首次采用、消费后清空和无头对照。本轮仅记录，不修改产品或现有测试。

### T5-02 — P2：无效 steering 引用使活动任务脱离终端控制

**最小位置**：`box_agent/cli.py:3457–3461`；相关 finally `3475–3493` 与外层错误处理 `3507–3508`。`controller.during_run` 经 `prepare_input` 解析缺失文件时，`Path.resolve(strict=True)` 抛 FileNotFoundError/OSError；活动边界只捕获 ValueError/RuntimeError，且尚未清空已消费 `input_task`。finally 再次取出同一输入、重分派并抛相同 OSError，跳过旧 run 的剩余收尾。外层打印错误后重新进入 idle，原 agent task 仍执行。Pre-existing：否；该交互控制组合为本次新增。

独立探针使用实际本地 HTTP/SSE、原生 `read_file` 和 provider 事件闸，保留首轮活动前提：

| 顺序 | 实际结果 |
| --- | --- |
| 首轮停在 `Preparing tool request`，闸门未释放 | HTTP=1；native journal 有一条 turn/start、零条 turn/end |
| 活动时提交 `/steer Inspect @NO_SUCH_STEERING_REFERENCE_891fa.py` | 打印真实缺失文件错误；原生回合仍未结束 |
| 再提交 `/stop` | UI 返回 `No active run`，原 run 仍在等待 |
| 提交普通下一条任务 | 返回 `Error: session already has an active run`；该输入没有发往 HTTP，也未留在待执行队列 |
| 释放 provider 闸门 | 旧工具实际返回 `VALID_TOOL_RESULT_891fa`，原任务正常完成；之后新输入才能成功，总 HTTP=3、最终进程 exit 0 |

因此不是旧任务已取消，也不是普通引用拒绝后控制仍正常。已确认的是 **UI 与仍在执行的 run 脱离，取消命令错报，下一条普通输入被拒绝并丢失**。

`probe_active_steering_reference.py` 完整 exit 0 表示缺陷断言复现成立，不表示产品通过。`active-steering-reference-results.json` 和 `active-steering-reference-2yx16tsz` 的 PTY、HTTP、before-release-events、SessionLog/result 保留全过程。未 mock CLI、RunHandle、stdin、文件校验或原生工具；仅使用合成凭据与本地 provider 事件闸。

**影响与修复方向**：缺失引用是普通输入错误，不应使用户失去当前任务的取消、排队和后续 steering 控制。活动输入边界应处理已有资源准备可能产生的 OSError，并保证已消费输入只处理一次；错误清理不能跳过仍持有的 agent task。真实闸门验证须证明错误后控制和后续输入仍有效，不应通过静默删去错误引用后提交来规避问题。T2 的旧参数错误仍按原触发关闭。

## 非阻塞建议

无。没有把未复现的理论风险、样式偏好或真实账号/桌面未联调重复列为 finding。

## 第四轮原触发关闭

### R4-01 与 D4-01

运行时 reviewer 新执行生产 CLI 的 **10 项用例，10 passed / 0 failed / 0 skipped，44.82 秒**：6 个实际 HTTP/PTY/stdio 交互、2 个无头、2 个无 profile 原生对照。eager v1/v2 的 hybrid→codex 与随后回合均真实调用服务端；deferred 对照保持；受限初始 Agent 不调用，放开后正常调用。`mcp_task=None` 是 no-op，初次等待后读取 loader 完整集合并同步已有 profile 基表，三个入口均接入。R4-01 原触发关闭。

同一批原始证据另经只读审计：tool call/result 配对、系统消息逐字一致、SessionLog seq、三个用户阶段的顺序与次数、最终 codex metadata、服务端实际调用和受限首轮零调用均一致。审计不是额外运行 10 个场景。终端 reviewer 审查同一 helper 和测试，未重复执行。

D4-01 当前说明准确区分 `allow_partial_restore=False` 的严格恢复与 `True` 的部分恢复：构造器/普通 Python host 为 False，原生 ACP 与增强终端装配为 True，revision 沿用当前 runtime。实际消费者函数与第四轮相同；此前真实 host probe 的 False/True、各零 provider 请求在核对来源后复用，未声称本轮重跑。文档错误关闭，原生 ACP 行为未改。

### T4-01

终端 reviewer 由第四轮原始 probes 复制并记录原/新脚本 hash，只改变冻结树、输出位置和修复后观察断言。三组 `/hooks reload/add/remove` 在 busy 时接受的后续任务均自动执行：闸门前 HTTP=1，同 ID 重开后=3，再手动后续工具任务后=5。原生用户消息恰好一次、busy 时未保存或提前 dispose，registry 不变，两个插件实例各 opened/closed 一次。插件 Hook 保持，配置 Hook 按 add/remove 生效或撤销。

原 pending `/attach` 在 Hook reload 后仍列于 `/files`，下一实际 HTTP/原生输入采用，无需手动重选。custom/deep、auto=false、threshold=0.77、budget=20,000、既有历史和 system 保持。另 **9 passed / 0 failed / 0 skipped，14.82 秒**覆盖 reader 已提交/草稿交接、暂停 reader、session/workspace 绑定、附件与 retry 重新校验、显式新会话/跨工作区清空。缺失 retry 附件拒绝且零新增 HTTP，文件恢复后成功。原 T4-01 关闭；首次 `--attach` 接线与本次活动 OSError 另列为 T5。

### C4-01

兼容 reviewer 新执行未改变原无条件 `raise OSError('review disposer release failed')` 的合法插件原触发：update/uninstall 两个真实 PTY **2 passed，21.23 秒**。两者 registry 已保存，回执均 committed/session_closed/restart_required=true，并带 session_close 诊断；同 ID 自动重开后两个任务完成，uninstall 新增 HTTP=2、update=3，后者实际工具/Hook 结果为 `2.0.0:post-disposer-proof|hook-2.0.0`。source 与旧日志前缀保持，后续正常追加，旧目录完成清理，旧实例 dispose 一次。正常退出后另进程 resume 也完成；update 的两个不同 v2 实例各关闭一次，不能误作重复 dispose。

另一个真实 native 状态 probe 确认服务返回时 AgentSession、PluginSession、PluginRuntime 均实际 closed，runtime sessions=0、Host live records 为空；原 SessionLog 仍由 host 持有，第二 writer 被真实拒绝。host finally 释放后才能同 ID 打开，真实 v2 Tool/Hook 成功，旧 disposer 未重复。

普通 session/process 聚合与 cancellation、BaseException、嵌套取消、非聚合 RuntimeError 五个边界控制 **5 passed / 35 deselected，2.14 秒**。这五项没有声称包含单独注入第二次 close 失败的测试；该异常继续传播为源码可见行为。C4-01 原普通 disposer 错误触发关闭，未扩张为任意初始化配置失败都必须自动恢复。

## 全部旧问题原触发状态

Closed 仅指表中原触发。新执行、未变源码/环境与旧证据复用、准确 Head CI 的作用分别说明；不把历史通过数改标为第五轮新运行。

| 旧项 | 当前结论及证据来源 |
| --- | --- |
| R1 / R1 CLI | Closed；纯锁槽位识别、purge 后同 ID 新历史、回收/损坏目录及唯一 writer 契约保持；运行时源/旧证据核对与当前真实进程 CI |
| R2 | Closed；管理入口 loader 全集、v2 map 失效、fallback/受限/撤销保持；旧 stdio 原证据与当前 CI，另一初始入口 R4-01 本轮新验 |
| R3 | Closed；revision 继承当前 SkillRuntime，卸载后恢复/rewind 与物理 log 重开后继续契约保持；旧原探针及当前集成 CI，不把 ACP 描述为 False |
| RR1 | Closed；正常/fallback 拟合先恢复并计价必要策略，硬预算拒绝不提交；旧 manual/auto/重开与当前 CI |
| RR2 | Closed；软比例只触发提前尝试，无历史/无收益不会反复摘要，硬预算仍生效；旧真实原触发与持续回合测试/当前 CI |
| T1 | Closed；selected config 贯穿 get/set/setup/doctor 与实际请求；CI4 仅隔离无关 npm 访问，不改断言和原生调用 |
| T2 | 原触发 Closed；空闲/活动 queue 参数、setting、model-null/pending 恢复正确；新的 OSError steering 控制缺口见 T5-02 |
| T3 | Closed；profile-only 切换保存实际 model/revision/effort，写盘失败不改绑定；源码/旧实证与当前 CI |
| T4 | Closed；项目 full 与保存拒绝保持权限/metadata，合法用户 full 组合通过；当前 CI |
| TR2-01 | Closed；clear/clear_all 重建当前 custom/deep，恢复保留策略并按语义移除旧回合；当前 CI |
| TR2-02 | Closed；setup 的 explicit/default/Office sidecar 配置、banner、实际模型一致，待发附件新断言已审计；当前 CI |
| TR2-03 | Closed；revision 的实际 provider/model 路由和请求前拒绝；源码与当前 CI |
| TR2-04 | Closed；路由改变时协调继承 effort，显式非法值仍拒绝，不用无变化掩盖坏配置；当前 CI |
| TR2-05 | Closed；复合 Agent 候选先完成模型与原生权限预检，失败无部分激活；当前成功/恢复 CI |
| TR2-06 | Closed；tasks set 缺参返回 usage，后续真实请求完成；当前 CI |
| T3-01 | Closed；启动验证后才持久化策略，旧拒绝测试/源码与当前 CI；正常 lifecycle 追加不等于历史篡改 |
| T3-02 | Closed；Hook YAML 保存成功前不替换活动引用或模块，真实目录错误回归继续通过；当前 CI |
| T3-03 | Closed；配置 Hook 与 enabled 插件 Hook 组合保持；本轮三组原生工具/Hook 队列场景新验证及当前 CI |
| C01 | Closed；宿主禁止 CUA 时 enable/start/probe 拒绝，不接 driver、不改偏好；相同源码/旧原触发与当前 CI |
| C02 | Closed；当前 shared catalog、显式 pin 与复制凭据路由分别保持；模型/auth 源及合法旧探针、当前 CI |
| C03 | Closed；共目录 native key/provider/revision 保留，shared 视图不覆盖源；全文核对及当前 CI |
| C04 | Closed；跨进程 MCP/MCP、CUA-disable/MCP 修改保持，网络 await 不占保存锁；相同源码/旧双进程实证与当前 CI |
| C05 | Closed；当前平台日志实际安装/运行 rg，真实搜索检查保留 |
| C06 | Closed；五固定文件 base=Head=disk，LF/hash 保持；本轮源审计与当前 Windows gate |
| C07 | Closed；Office fixture 同时隔离 HOME/USERPROFILE；相同鉴权测试与当前 Windows/native CI |
| C08 | Closed；Path 等价与原生规范化保持；完整 user_paths 消费者核对、旧实证与当前 Windows CI |
| C09 | Closed；Darwin granted/denied 权限 fixture 与生产 driver 消费保持；当前 macOS CI |
| C2-01 | Closed；合法 level_1+level_5 的窗口 32,000、有效预算 19,200、用户偏好 40,000 和实际 level_5 为已归档原结果，本轮未重跑；源/current CI 保持 |
| C2-02 | Closed；registry 保存失败先于 close，旧 session/Tool/Hook 保持；提交前源段/AST 相同、旧五动作/PTY 与当前 CI |
| C3-01 | Closed；Skill 保存失败恢复副本，重试/重装无重复，隔离残留不进 discovery；manage_skill 相同、旧两 scope 实证与当前 CI |
| C3-02 | Closed；提交后目录 OSError 返回 committed/cleanup_errors/restart，并与 native 错误合并；旧目录注入与当前 CI，本轮新 close PTY不冒充重跑目录注入 |
| R4-01 | Closed；本轮 10 个实际生产 CLI/stdio/原生场景与同批证据审计，见前节 |
| T4-01 | Closed；本轮三组队列和一组附件原触发、9 项新运行回归，见前节 |
| C4-01 | Closed；本轮原无条件 disposer 两个 PTY、真实 close/writer probe、五项边界控制，见前节 |
| D4-01 | Closed；当前文档与未改消费者一致；核对并复用原 host False/True、零请求 probe |
| CI3-01 | Closed；当前三个 Linux job 校验固定 rg 后完成完整检查，原 apt 失败记录保留 |
| CI4-01 | Closed，验收补正；当前准确 Head Windows 和全门禁成功，原失败及内部原因未知事实保留 |

## 精确 Head 的完整 CI

主会话实时核验当前远端状态，兼容 reviewer 独立读取五份原始日志，逐一确认 checkout SHA、最终测试结果、跳过原因、rg 与构建。运行时 reviewer 另核对 native 日志的准确 SHA、G1.1–G1.4 和分发包完成行。

| Job | 本 Head 的实际结果 |
| --- | --- |
| teamwork/local-ci，`149092094754` | **15,999 native passed / 486 skipped / 0 failed，900.23 秒**；随后 **243 ACP passed / 0 failed，12.19 秒**；锁定安装、编译、native/ACP、wheel/sdist 构建全部成功 |
| Linux Python 3.10，`149092095198` | **1,057 passed / 0 failed / 0 skipped，316.88 秒** |
| Linux Python 3.12，`149092095350` | **1,057 passed / 0 failed / 0 skipped，308.11 秒**；分发包构建成功 |
| Windows Python 3.12，`149092095339` | **1,012 passed / 0 failed / 45 skipped，273.51 秒** |
| macOS Python 3.12，`149092095370` | **1,054 passed / 0 failed / 3 skipped，378.71 秒** |

Windows 的 45 项跳过为 42 个 POSIX PTY 与 3 个 shebang fixture；macOS 三项原生拒绝 fixture 要求 REPL sandbox 不可用，而该 runner 实际可用。native 的 486 项条件跳过保留，包括未配置 live provider、真实浏览器及平台条件。这些结果不能证明 Windows PTY、真实账号或物理桌面已经验收，也不与本轮本地重复场景相加为唯一测试总数。

CI3-01 的三个 Linux 安装点实际使用固定官方 rg 15.1.0 与校验 digest；本 Head Windows/macOS 安装得到 16.0.0。workflow 结构对照确认原 preflight/test 和测试范围未缩减，原生脚本与 base 字节相同。兼容 reviewer 的 `bash -n` 通过，没有声称其在本地重新下载或运行 main workflow。

CI4-01 的实际修正仍仅为一个配置隔离测试的子进程 env 副本加入 `NPM_CONFIG_OFFLINE=true`，保留生产 doctor、真实 CLI/npx、25 秒测试预算、全部断言和共享 fixture。当前测试 SHA-256 与已执行修复源一致；原两参数跨 Python 3.12/3.10 的作者验证及慢 registry 过程证据在本轮核对来源后复用，没有由 reviewer 重跑。新 Windows 完整 job 已实际通过，因此验收补正关闭；旧 Windows 当次具体阻塞阶段仍未确定。

## 同产品安装、身份与能力边界

独立安装仍来自冻结源 `c7c323f78303d7da4b3f83602cc7ab174f135eaa` 的 `package-repair-final-czor2pxr`。其产品 tree 与 Reviewed Head 相同；pyproject、uv.lock、README、MANIFEST 四个构建输入 blob 相同。兼容 reviewer 本轮逐一核对全部 **1,342 个 tracked 产品文件**的路径、长度及 SHA-256，与既有 manifest 全部一致，含 1,009 个 Skill 文件、466 个 Python 文件及 208,816,689 字节。

| 既有产物 | 字节 / 成员 | 本轮重算 SHA-256 |
| --- | --- | --- |
| box_agent-1.0.7-py3-none-any.whl | 125,146,365 / 1,348 | `6005db7950c0b5b6c35ceb8265a7fa465ac4be87a80b0c2fbc6e44e5792a5084` |
| box_agent-1.0.7.tar.gz | 126,335,169 / 2,166 | `9b1a268401c6050a03afcd8062fceb3798653595eaefcf20304543e119723bff` |

canonical 清单摘要为 `4bc2e542e39cf13528d9cbd508e0d5ac0921b52a877493f7d4f046dba9e62cc4`；格式化 JSON 文件为 250,335 字节，原字节摘要 `cf084b1ad5e49568e085cfa944bc3a255355628183015dff20a3e05aa0e780e0`。两种序列化口径分开保存。

既有非 editable Python 3.12.16 安装、78 包依赖检查和仓库外 16 个 CLI 进程回执均已读取；两个安装任务为真实本地 native HTTP/SSE，管理命令零 provider 请求。**本轮 reviewer 没有重新构建、安装或执行这 16 个进程**；本轮新证据是源/输入/全文件/现有产物 hash 的重新核对，以及各分区冻结源码实际运行。准确 Head CI 自己完成的新构建另列于上节，旧 sdist 不被称为包含 ba34 的新测试/文档快照。完整安装来源见 [acceptance.md](../development/acceptance.md)。

五份固定 system/analysis/code prompt、session_prompts 与 client_info 的 base/Head/磁盘字节相同，`box_agent/llm` 整棵树与原版相同。包名、原 description、版本 1.0.7 和五个 entry points 保留；原生请求 body/headers 的既有实际检查继续受当前完整 CI 与同产品安装证据覆盖。附加主 Agent 是 Box 运行时工作策略，没有替换为官方 Claude/Codex 引擎，也不据此承诺服务端绝对无法从 timing/tool/model 行为辨识差异。

Office 默认仍为 `https://xiaohuanxiong.com/api/web/llm/v2`、openai 与 Windows `%USERPROFILE%\.office-raccoon\agent\config\auth.json`；Unix 对应 home 路径。共享登录只读源状态，refresh 沿原协议，logout detach 不删除 Office 文件；显式 import 的独立副本与共目录 sidecar 保留 native key/provider。未使用真实凭据，remote_verified=false 不被写成远端登录已验收。

140 条 lock name/version 多重集合与 base 相同；直接声明 pygments 与 POSIX dev pexpect 未新增锁定版本，revision/markers 变化已核对。固定 Claw/Codex/MiniMax 参考及 142 项规范名、106 个 STUB 名称（其中 104 属于 spec，额外 login/logout）保持一致；能力矩阵不是全命令、插件格式或账号生态一比一兼容证明。

固定成本 fixture 仍明确 `ceil(character_count/4)`、14 轮历史、4 次续行，摘要输入/输出计入成本；历史 25,604→9,655、四轮总交换估算 102,730→65,524、首次更贵而第二次才回本、101,932 字节共享前缀与 15 条用户指令保留均与既有测量一致。`provider_cache_hits=null`，未虚构真实 tokenizer、账单、缓存命中或模型任务质量，详见 [benchmarks.md](../development/benchmarks.md)。

## 本轮实际运行与复用证据

| 本轮 reviewer 新执行 | 结果与口径 |
| --- | --- |
| runtime：`tests/test_terminal_startup_mcp.py` | **10 passed，44.82 秒，exit 0**；6 PTY、2 headless、2 native/no-profile；terminal 共享此结果，不再计一组 |
| terminal：reader/pending/retry/跨目标选择集 | **9 passed，14.82 秒，0 failed/skip**；正常 pytest fixture 链 |
| terminal：原 Hook queue 与 attachment probes | reload/add/remove 三场景及一附件场景完整、各脚本 exit 0；是原触发关闭，不计作新增 pytest 数 |
| terminal：启动附件场景及 headless 对照 | 实际交互两次 HTTP、无头一次；交互首轮证实缺陷，成功对照采用文件；包含它的组合脚本整体 exit 1 |
| terminal：最终 active-steering 事件闸 probe | 脚本与被测进程 exit 0，表示 T5-02 缺陷完整复现；不是产品正确性通过 |
| compatibility：原无条件 disposer 两例 | **2 passed，21.23 秒**，真实 PTY/HTTP、同 ID 重开及后续独立 resume |
| compatibility：普通/非普通 close 控制 | **5 passed / 35 deselected，2.14 秒**；与前两例为七个不同 pytest 用例 |
| compatibility：native close/writer probe | exit 0；真实闭合状态、单 writer 和工具后续；另列，不算第八个 pytest 用例 |
| 源、日志与产物审计 | 各分区源 provenance、同批 MCP 请求审计、包/CI/hash/历史核对均完成；未增加模型或 MCP 场景运行 |

这些运行不与作者回归、以前 196/83/293/120 等 focused 组、完整远端 native/ACP 或矩阵累计为全库唯一数。未改运行时路径通过本轮完整重读、Git/AST 源段对照、相同解释器与依赖来源、旧不可变实证和当前完整 CI 联合核查。本轮没有由 reviewer 再跑整个 preflight、同步依赖或重建安装。

各命令使用 Python 3.12.16 的 `/workspace/scratch/d4bbcf5abbcf/box-validation-venv/bin/python`，cwd/PYTHONPATH 指向各自冻结工作树。runtime、compatibility 使用 `PYTHONDONTWRITEBYTECODE=1` 与 `-p no:cacheprovider`；terminal pytest 把 cache、basetemp、JUnit 定向独占证据目录。主要 pytest 选择如下，完整命令、stdout、JUnit 和退出码保存在各分区 report/commands/evidence-manifest：

```text
runtime:
  -m pytest -q --tb=short -p no:cacheprovider tests/test_terminal_startup_mcp.py

terminal:
  -m pytest
  tests/test_cli_input.py::test_reopen_finishes_the_old_reader_before_restoring_draft
  tests/test_cli_input.py::test_reopen_settles_a_reader_paused_for_exclusive_input
  tests/test_cli_reopen_state.py::test_pending_state_is_bound_to_the_logical_session_and_workspace
  tests/test_cli_reopen_state.py::test_real_reopen_retains_attachments_retry_and_policy_with_native_validation
  tests/test_cli_reopen_state.py::test_real_explicit_target_change_clears_old_pending_input_with_notice
  -q -o cache_dir=<本轮证据目录>/pytest-cache

compatibility original trigger:
  -m pytest -q -s --tb=short -p no:cacheprovider
  <本轮证据目录>/test_original_disposer_trigger.py
compatibility controls:
  -m pytest -q --tb=short -p no:cacheprovider tests/test_terminal_extensions.py
  -k 'reports_session_and_process_disposer_failures or propagates_nonordinary_cleanup or does_not_swallow_unaggregated_close_errors'
```

### 失败探索与前提修正

`probe_cli_boundaries.py` 的启动附件首场景完整落盘并结束，后续 steering 草稿把“slow first”作为首轮分类，而固定 provider 看到随后注入的 runtime 日期用户消息，返回普通回答，没有进入预期慢流。该组合脚本整体 exit 1，不记通过，也不把等待前提错误新增为产品 finding。

第二份 `probe_steering_reference.py` 已 warmup，观察到真实文件错误与旧回复继续，但错误地等待不会重印的 startup footer而超时，exit 1，不作完整缺陷证明。最终 `probe_active_steering_reference.py` 使用明确 native tool/provider 事件闸，独立记录未结束回合、错误控制回执、后续任务丢失和旧工具完成，才作为 T5-02 确证。两份失败脚本、日志及原始场景目录均保留；未修改产品或降低断言来得到结果。

终端独立过程 probes 通过 `runpy` 使用当前 `terminal_process.__wrapped__`，保留真实隔离 home、HTTP 服务与 CLI，但没有运行 pytest 的其他 autouse fixtures；九项 pytest 则正常执行完整 fixture 链。两类证据分开记录。cache_dir 配置提示及 forkpty 多线程弃用 warning 均保留，不当成产品失败。

历史 C2-01 的 singleton level_5 前提不合法、D4 的 ACP 描述校正，以及以往探针前提修正都保留原归属；本轮没有修改旧报告、原 normalization 或旧失败日志。

## 终稿与证据来源

三个正式 report、findings.json、evidence-manifest.json 完整到齐并获主会话确认后才定稿本文。主会话另读 T5 原始结果及生产缺失接线/异常清理点，接受两项 P2。`box-fifth-review-complete.json` 固定全局结论和三组全部文件摘要，本次文档汇总重新核对一致：

| 分区正式 report.md | SHA-256 |
| --- | --- |
| review-fifth-runtime/report.md | `72896446d5c378ee0be7cd72e07a0aa0623b33ad66040be111f25c54a13765a3` |
| review-fifth-terminal/report.md | `eca890b33bcfba02b0c28f6d9667a8888abe1ff1154f1a9eda42f46023fefe25` |
| review-fifth-compatibility/report.md | `778af79cd885e258916b88342fb6e4fc4d332710343c5e8f150fb24336a0d048` |

全局冻结文件为 `box-fifth-review-final-scope.json`、`box-fifth-review-gate.json`；准确 Head 完整 CI 为 `fourth-repair-final-ci.json` 和五份原始 job 日志。runtime 的 `startup-evidence-audit.json`、`source-provenance.json`、`host-restore-source.json`、`reused-evidence.json`，terminal 的 `commands.json`、`probe-adaptation.json`、两项 T5 结果及原始 HTTP/PTY/SessionLog，compatibility 的 `probe-provenance.json`、`close-handoff.log`、`source-audit.json` 和两组 pytest 回执均保存在 `/workspace/scratch/d4bbcf5abbcf/review-fifth-*` 对应目录。原始日志、脚本和合成配置不提交到产品仓库。

## 完整 74 路径覆盖

下列清单来自三组最终报告，逐项与原版基线至 Reviewed Head 的 Git diff 核对。每个路径恰属一组；额外共享消费者的阅读不扩大路径数，MCP 初始接入的交叉验证只登记一次。

### 运行时与会话：19 路径

| 路径 | 本轮完整审查范围 |
| --- | --- |
| `box_agent/agent.py` | 完整差异、AgentRunOptions 可选末尾端口、缺省省略/显式透传及真实 run 消费 |
| `box_agent/agent_profiles.py` | 全模块；定义/继承/别名、来源与 full 授权、工具/Skill 过滤、动态全集与 fallback、v2 映射、策略持久化/恢复、execution 和权限隔离 |
| `box_agent/context_control.py` | 全模块；软比例/硬预算、关闭/手动/自动策略、无收益暂停、必要策略组合、原生 summary/commit/replay、使用量口径 |
| `box_agent/core.py` | 完整差异及 facade 调用上下文；旧参数顺序/默认、显式 compact-engine 端口 |
| `box_agent/kernel/compact_engine.py` | 默认不传新 keyword、显式 projector 透传 |
| `box_agent/kernel/context_engine.py` | 完整差异与拟合/plan 前后算法；正常和 fallback 每次重建先投影再预算，原配对/回放契约 |
| `box_agent/kernel/context_types.py` | 可选末尾 required-history-projector 字段、默认 None 与通用类型 |
| `box_agent/session_control.py` | 全模块；只读 inventory、元数据、open/create、fork/rewind/export、回收/恢复/purge、双 writer 锁、路径/移动/原字节保持 |
| `box_agent/session_history.py` | 完整差异与验证/提交上下文；revision 前工具配对与当前 SkillRuntime 策略继承 |
| `box_agent/skill_runtime.py` | 只读属性、构造默认及实际装配/恢复消费者 |
| `docs/development/architecture.md` | 全文；服务 ownership、固定身份、原生日志、原 SDK/ACP 默认路径与通用端口 |
| `docs/development/benchmarks.md` | 全文；固定 fixture、成本完整口径、首次额外成本、前缀/指令与真实效果限制 |
| `docs/development/runtime.md` | 全文；优先级、权限、策略、上下文、会话、引用及本轮 D4/R4 文档事实 |
| `tests/test_agent_profiles_cli.py` | 全文件；scope/权限真实效果、MCP 动态对象、clear 幂等与用户执行选择、隐藏 REPL 候选检查 |
| `tests/test_agent_run_options.py` | 完整差异与 run 选项消费，显式/缺省 compact-engine 对照 |
| `tests/test_context_control.py` | 全文件；summary/fallback、必需策略定价、硬预算、不重复摘要、固定 benchmark |
| `tests/test_kernel_compatibility.py` | 完整差异、冻结旧签名与独立可选增量、默认 keyword 省略、原导出/接口契约 |
| `tests/test_runtime_integration.py` | 全文件；真实 session/loop、手动/自动与正常/fallback、物理关闭重开、20 回合、已卸载 Skill rewind/继续 |
| `tests/test_session_control.py` | 全文件；配对/图片/Skill 引用、原字节、fork 后真实继续、双锁、跨平台锁 inode、移动失败、purged ID、严格恢复 |

### 终端：17 路径

| 路径 | 本轮完整审查范围 |
| --- | --- |
| `README.md` | Git仓库安装与上游PyPI区分、默认Office读取、四profile与SDK/ACP边界；相对链接 |
| `README_CN.md` | 同上，中文说明与实际接口一致；相对链接 |
| `box_agent/cli.py` | 完整新增参数/配置选择、启动事务、真实run输出/计划/退出码、三MCP调用、交互queue/input/permission/session重开、local管理/main路由；T5-01/T5-02 |
| `box_agent/cli_commands.py` | 全部commands/workflows、模型/effort/Agent/settings事务、上下文/会话、pending handoff、MCP/CUA/Skill/Hook/plugin、附件/retry/steer/queue；实际共享消费者 |
| `box_agent/cli_input.py` | completion、native资源引用、快捷键、单stdin归属、pause/finish_read、草稿、选择器和权限grant |
| `box_agent/cli_output.py` | 原生result/event输出、init/error/result、stdout纯JSON/NDJSON与text最终输出、ANSI处理 |
| `box_agent/cli_renderer.py` | 所有新增事件渲染、完整行Markdown/代码、折叠工具结果、状态/usage/计划/取消显示；原renderer保留 |
| `box_agent/cli_settings.py` | 分层覆盖、null模型语义、别名、项目full边界、实际持久化事务与失败回滚 |
| `docs/CLI_GUIDE.md` | 全部公开命令/按键/参数、pending同目标保留/跨目标清空、原生权限、输出/退出码、外部能力和验证边界；发现--attach入口缺口 |
| `tests/test_cli_commands.py` | 完整28函数及参数：public run control、事务、native权限、真实Hook保存/模块错误、session/搜索/草稿工作流 |
| `tests/test_cli_config.py` | 完整新增显式配置/doctor/早dispatch差异，与原有消费者；当前选中路径契约 |
| `tests/test_cli_experience_process.py` | 全部真实HTTP/SSE/PTY fixture与34函数；路由、启动拒绝、settings、输出、queue、setup、Hook/plugin/Skill/workspace/permission；CI4变更及新增附件断言 |
| `tests/test_cli_input.py` | 原有10函数及新reader交接2函数，真实pipe输入；选定3参数新执行 |
| `tests/test_cli_output.py` | 全部5函数与公开协议、renderer，不用自造兼容输出 |
| `tests/test_cli_reopen_state.py` | 全部9参数用例的状态绑定、三Hook队列/draft、retry校验与跨目标清空；本轮选定6项执行、原三Hook另独立probe |
| `tests/test_cli_settings.py` | 全部13函数与参数：优先级、非法值、用户/项目授权、null和revision、磁盘拒绝与恢复 |
| `tests/test_terminal_startup_mcp.py` | 全部10参数和production helper：6真实交互、2无头、2native no-profile；运行时分区新执行并共享证据 |

### 兼容、扩展与交付：38 路径

| 路径 | 本轮完整审查范围 |
| --- | --- |
| `.gitattributes` | 五份固定资源 LF 属性；原 base/Head/磁盘字节一致，Windows gate 保持原 hash。 |
| `.github/workflows/terminal-experience.yml` | 完整新 workflow：触发、准确 checkout、平台矩阵、全量 native/ACP preflight、构建及真实 rg。 |
| `.github/workflows/tests.yml` | 原 main 矩阵完整上下文；唯一安装 run 替换，无选择范围缩减。 |
| `box_agent/auth.py` | 完整 base diff 与 token/refresh 消费；Office 模板/外部 auth 输入不改变原生协议。 |
| `box_agent/config.py` | 主/lite/image auth 路由、owned state 隔离、原始 default discovery 与实际 Office 模型发现。 |
| `box_agent/config/config-example.yaml` | 用户指定 endpoint、openai、Office auth_file 默认；无凭据或虚构模型。 |
| `box_agent/terminal_auth.py` | 全文：默认共享、显式复制、同目录 sidecar、logout detach、refresh、源文件和秘密输出边界。 |
| `box_agent/terminal_extensions.py` | 全文及完整 base diff：原生 descriptor/Tool/Hook、scope/source/锁、Skill 事务、保存前后失败、普通 disposer 与真实重开；C4-01 fresh proof。 |
| `box_agent/terminal_mcp.py` | 全文：fresh-read 跨进程事务、host 所有权、状态脱敏、真实 reconcile、MCP/CUA readiness 和工具撤销。 |
| `box_agent/terminal_models.py` | 全文：catalog 优先级、共目录 derived shared 视图、native key、effort/预算、prepared selection、commit 与 transport 所有权。 |
| `docs/development/acceptance.md` | 全文；全部历史 source/build/install/CI 检查点归属、第四批新包与 CI4 首次失败/局部修正、真实验证边界。 |
| `docs/development/baseline-validation.md` | 全文；未修改原版的 27 个环境失败及原 focused/ACP/build 来源，未包装成当前故障。 |
| `docs/development/compatibility.md` | 全文；Box 身份/请求、Office 默认与共享目录、模型控制、MCP/CUA、实际 gate/外部边界。 |
| `docs/development/decisions.md` | 全文 D01–D36；需求决策、事务资源归属、第四批交接/文档修正和 CI4 测试隔离。 |
| `docs/development/extensions.md` | 全文；显式原生 Python 插件、Skill 安装/隔离、普通 cleanup receipt、取消/非普通错误及 native writer 归属。 |
| `docs/development/feature-parity.md` | 全文；固定参考 revision 的 142 规范名与连续序号、104 spec 内 reference stubs、实际实现/限制。 |
| `docs/development/plan.md` | 全文；完整用户需求、基线、独占文件所有权、开发/报告/修复/发布顺序及 proof。 |
| `docs/development/progress.md` | 全文；开发与各轮审查/修复时点、同树发布、准确 Head 和 CI4 事件归属。 |
| `docs/review/first-review-fixes.md` | 全文；第一批 16 项实现与当时证据，不将历史 ACP 误述作为当前契约。 |
| `docs/review/first-review.md` | 全文；第一轮原触发和当时失败、incoming 提交保留；发布 blob 未变。 |
| `docs/review/fourth-repair-ci.md` | 全文；旧 422 Windows 原日志限制、Linux 25/30 秒机制、局部 offline 环境与新 gate 分离。 |
| `docs/review/fourth-review-fixes.md` | 全文；四项第四轮修复、原触发证据、source/package/runtime 边界。 |
| `docs/review/fourth-review.md` | 全文；原 C4 native close/writer/PTY 故障、D4 文档错误及旧关闭表；发布 blob 未变。 |
| `docs/review/second-review-fixes.md` | 全文；合法 level_1+level_5 catalog 澄清、模型候选、保存前事务和精确历史断言。 |
| `docs/review/second-review.md` | 全文；C2 原触发、T/R/C 分区与当时 gate；发布 blob 未变。 |
| `docs/review/third-repair-publication.md` | 全文；顺序发布、同树空提交、0-run Head 与新 receipt gate 的区分。 |
| `docs/review/third-review-fixes.md` | 全文；C3 Skill/目录清理修复、CI3 rg 事件、新安装和整合来源。 |
| `docs/review/third-review.md` | 全文；C3 两阶段原触发和旧问题关闭；发布 blob 未变。 |
| `general_review/ci/install-ripgrep.sh` | 全文；官方固定 15.1.0 asset digest、下载校验/安装、bash -n 与本 Head 三个 Linux job 实际输出。 |
| `pyproject.toml` | 完整 diff/identity/build 上下文；pygments 及 POSIX dev pexpect 声明，名称/版本/五入口保留。 |
| `tests/test_terminal_auth.py` | 全文 255 行；合成凭据、HOME/USERPROFILE 隔离、共享/复制/共目录/原生 refresh。 |
| `tests/test_terminal_compatibility.py` | 全文 92 行；五固定 hash、真实 native HTTP full body/headers 与终端绑定对照。 |
| `tests/test_terminal_extensions.py` | 全文 912 行；原生生命周期、scope/Skill 保存/回滚/清理及普通/非普通 disposer；fresh 5 项边界控制。 |
| `tests/test_terminal_extensions_process.py` | 全文 204 行；保存失败、目录清理、native close 的真实 PTY/HTTP、同 ID 和 Tool/Hook。 |
| `tests/test_terminal_mcp.py` | 全文 477 行；stdio、两进程修改、Darwin 权限 fixture 和 CUA 宿主禁止。 |
| `tests/test_terminal_models.py` | 全文 639 行；live catalog、native profile/reasoning、完整候选、transport 与实际请求/预算。 |
| `tests/test_user_paths.py` | 完整差异及全文上下文；owned state containment 与显式 auth 输入的区别、Win 路径契约。 |
| `uv.lock` | 全部 76+/72- 差异；140 package/version 多重集合不变、revision 3→5 与 markers 规范化，未手改版本。 |

## 交付边界与下一步

本轮新执行到达冻结源码、聚焦回归、真实本地 CLI/HTTP/SSE/stdio、原生工具、会话和 writer 证明；准确 Head CI 完成完整源码门禁与构建；相同产品的独立安装与本地 installed 任务按明确来源复用。没有把新增复杂源码场景称为在安装包上全部重跑。

尚未验证真实 Office 登录/远端刷新、付费 provider、生产 MCP/marketplace、物理 Computer Use、native executable runtime、用户 Office 宿主安装/重启及其真实任务。Linux PTY 不代替 Windows/macOS 用户实机体验，固定模型的结构断言不证明模型推理质量。这些是现有验证边界，不另外新增 finding。

两项 P2 尚未修复，本轮完整报告须先提交推送，随后才开始统一修复；修复完成后准确新 Head 仍需完整门禁与下一轮只读审查。本文自身未来发布 SHA、CI 结果、修复关闭与最终 main 晋升均未发生，也未预写结论。
