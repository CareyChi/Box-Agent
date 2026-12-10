# 第四轮完整审查

Verdict: REQUEST_CHANGES

Reviewed SHA: `5d260c9b9d453919ebd0e7fc88e55882aae5fc37`

Preflight: success

TPR: complete

日期：2026-12-10。

**结论：REQUEST_CHANGES。三组已完成原版基线至准确 Head 的全部 69 个分配路径，确认 3 项 P2 和 1 项 P3。P2 分别涉及初次 eager MCP 注册、同 ID 重开的待发输入交接，以及插件提交后的原生关闭异常；P3 是 ACP 恢复策略的文档描述错误。旧问题的原始触发已分别复验关闭，新增边界另列。整轮报告提交推送前未实施本轮修复。**

## 冻结对象与发布顺序

| 对象 | 固定值 |
| --- | --- |
| 原版基线 / merge-base | `da029d484c86eb83d5af1f55f372170c4fb7df1c` |
| 第三轮完整报告 | [`6b210f03c5ee70a62841e3ac87d2409f44e81d2a`](https://github.com/CareyChi/Box-Agent/commit/6b210f03c5ee70a62841e3ac87d2409f44e81d2a) |
| 第三批修复发布 | [`6b4582c942a5068c98e5894447e813b44acba845`](https://github.com/CareyChi/Box-Agent/commit/6b4582c942a5068c98e5894447e813b44acba845) |
| 随后的同树空提交 | [`dd1ea05fca0903624942ae9168d6d64d6cc55cab`](https://github.com/CareyChi/Box-Agent/commit/dd1ea05fca0903624942ae9168d6d64d6cc55cab) |
| 发布回执 / 本轮 Reviewed Head | [`5d260c9b9d453919ebd0e7fc88e55882aae5fc37`](https://github.com/CareyChi/Box-Agent/commit/5d260c9b9d453919ebd0e7fc88e55882aae5fc37) |
| 本地对应提交 | `102e6bac1853b440d34df503ff3a377e3c5c4b8f` |
| 完整 tree | `a29a8f531ab2cfeb5fa964157cbee86d39ed9005` |
| 产品 `box_agent` tree | `7ffa15a562b053d20b68ed7374ae84dd97e84c80` |
| 精确 Head 完整门禁 | `teamwork/local-ci`，job `149041507069`，success |
| GitHub Actions | [运行 48514668050](https://github.com/CareyChi/Box-Agent/actions/runs/48514668050)，全部五个 job completed/success |

第三轮报告先推送，之后完成整批修复和独立安装。两次同树发布与新增回执的来由保留在 [third-repair-publication.md](third-repair-publication.md)；本轮使用的是 `5d260c9` 自身的真实门禁，不继承 `6b4582c` 的运行，也不把无文件差异的 `dd1ea05` 当作已触发相同检查。主会话核验当前 Head 的完整 preflight 和四个平台 job 后，才分派本轮审查。

三个审查工作树固定在上述 Head，新增探针、临时状态及日志分别放在仓库外的证据目录。三份完整终稿到齐后汇总本文，没有改动产品、仓库测试、当前 runtime 文档或既有 review/fixes。本文推送后才开始下一批修复；本文自身产生的新 Head 也需要对应的实际门禁。

## TPR、范围与归属

| 项目 | 核查结论 |
| --- | --- |
| Task | Box 原生身份、固定提示、API 与 SessionLog 保留；终端、主 Agent、上下文、Office 登录、模型/effort、MCP/CUA 和扩展按实际行为验收 |
| Proof | 准确 Head 的四阶段 preflight、矩阵和同产品树安装记录可核查；独立探针确认三项现实失败，证据足以形成审查结论，尚不足以批准交付 |
| Risk | 持久历史、未提交输入、凭据、工具集合、原生 disposer 与 writer 所有权分别核查；真实账号、桌面及宿主更新限制保持明确 |
| Ownership | CLI 复用公开能力服务；kernel 的可选 compaction 端口不包含产品专用策略；R4-01 由 runtime 统一编号、terminal 交叉核对，不重复计数 |

完整 base→Head 差异为 **69 个唯一路径**，分区并集与 Git diff 相同：运行时 19、终端 15、兼容/扩展/交付 35。按类型为 23 个产品文件、19 个测试、19 个文档、2 个 README 和 6 个交付/依赖配置。完整清单见本文末尾，没有只审第三批修复。

各组读取 `AGENTS.md`、仓库审查标准、需求与历史报告，追踪必要原生调用链。图谱停留在 `1298dc225d95d37499ec754b564c8acf0d31d558`（2026-11-16、1,732 文件），仅作导航。结论以当前源码和实际执行为准；三组完成时工作树干净，完整分区差异检查通过。

## 问题索引

| ID | 等级 | 问题 | 与旧项的关系 |
| --- | --- | --- | --- |
| R4-01 | P2 | 预配置 eager MCP 初次后台注册未同步主 Agent 工具基表，切换 Agent 后丢失已可用工具 | R2 的运行中 manage_mcp 原触发关闭；本项是初始接入入口 |
| T4-01 | P2 | 同 ID 重开遗失已接受的后续队列和待发附件 | T3-03 的插件 Hook 组合已修复；新问题在重开交接 |
| C4-01 | P2 | 插件 registry 已提交，native disposer 异常阻断关闭及重开回执，当前交互无法继续 | C2-02 保存失败、C3-02 目录清理失败分别关闭；本项在 native close 阶段 |
| D4-01 | P3 | runtime 文档误称 ACP 默认严格恢复，实际原生 ACP 装配一直选择部分恢复 | 文档契约错误；不是新原生运行时故障 |

## 阻塞问题

### R4-01 — P2：初次 eager MCP 注册在 Agent 切换后丢失

**最小位置**：`box_agent/cli.py:3410–3413`。初次后台加载直接向 `agent.tools` 注册；`box_agent/agent_profiles.py:553–554` 已先建立工具基表，后续 `254–263` 从该基表重建活动工具。Pre-existing：否，新增 profile 基表与既有启动入口组合产生回归。

**触发与根因**：启动前配置可工作的 stdio MCP，并设置 `deferred_loading_enabled=false`。默认 hybrid 首次实际工具任务成功后，切换到同样不限制 tools/mcp_servers 的 codex，再执行该工具任务。初次注册只更新活动表，没有更新 `_profile_base_tools`；profile 切换从旧基表重建，v1 直接工具及 v2 eager catalog 条目随之消失，底层连接仍是 connected。

独立 `probe_startup_mcp_turns.py` 使用真实 `AgentSession.open`、原生后台加载、本地 FastMCP stdio、`run_events`、原生工具和 SessionLog。离线 adapter 只负责记录模型请求并生成确定性调用，没有替换注册、投影、loader、执行器或 transport。

| 场景 | 首轮 | 切换后的下一轮 | 服务端实际调用 |
| --- | --- | --- | --- |
| eager v1，hybrid→codex | 请求有 `mcp__startup__echo`，执行得到 `verified:before-switch` | 请求不再有 echo，adapter 记录 `CAPABILITY_ABSENT` | 仅首轮 1 次；连接仍 connected |
| eager v2，hybrid→codex | `tool_search` 匹配 1，`call_tool` 实际返回上述结果 | 实际搜索匹配 0，没有可调用 tool_ref | 仅首轮 1 次；连接仍 connected |
| deferred v2 对照 | 搜索及 echo 成功 | 搜索及 echo 仍成功 | 2 次 |
| eager v2、启动 profile 限制 MCP 的对照 | 实际 model filter 阻止访问，搜索匹配 0 | 没有执行无关第二轮 | 0 次，未确认权限绕过 |

四个场景 exit 0 表示各自缺陷或对照断言成立；eager 第二轮由固定 adapter 正常结束不等于用户请求的工具任务已完成。更小的独立 v1/v2 诊断也得到 registered True→False、v1 direct True→False、v2 discovery 1→0。终端分区交叉读取相同证据和实际 CLI 调用点。本轮没有把 managed-loop/stdio 实证说成额外运行了完整 CLI PTY/HTTP 场景。

**影响**：正常 Agent 切换使已成功使用的 MCP 能力失效，而连接状态仍正常；不是仅菜单差异、模型回答质量或服务器掉线。

**修复方向**：在实际初次加载完成边界，把当前完整 MCP 集合接入已有 `sync_profile_mcp_tools(session, mcp_tools)`，再应用当前 profile。三个 CLI 调用点 `2713–2715`、`3124–3127`、`3410–3413` 都有原生 session，旧路径应保留无 profile 时的原生 fallback。`terminal_mcp.py:128–132` 的管理 `_sync` 已使用 loader 全集，原 R2 路径继续正确。

同步接口的**空集合表示撤销**，而后续轮 `await_mcp_tools(None)` 返回空列表只是没有新后台结果；原 register 对它是 no-op。不能机械替换调用后，每轮用这个空返回值清空能力。应明确加载边界和完整快照，回归 eager v1/v2 的首轮、切换和后续轮，并保留 deferred、过滤与 v2 target 失效语义。

### T4-01 — P2：同 ID 重开丢失已接受队列与待发附件

**最小位置**：`box_agent/cli.py:3342–3343`。`SessionSwitch` 只带 ID、配置和 workspace；消费者 `3853–3862` 重建 controller，`cli_commands.py:314–317` 重置 `attachments`、`queued`、`last_prompt` 和 `last_attachments`，`SessionSwitch` 定义 `113–118` 没有对应交接字段。Pre-existing：否；统一重开结构属于本次完整差异，第三批 Hook 修复新接入该结构。

**真实触发**：首轮任务在本地 SSE 工具事件闸门处等待，先提交 `/hooks reload`，再提交普通任务。终端分别确认 `Queued message 1`、`Queued message 2`，运行中的 `/queue` 包含第二条全文。释放闸门，首轮完成、Hook 保存成功并同 ID 重开后，`/queue` 变为 `[]`；第二条既没有 provider 请求，也没有 SessionLog 记录。add/remove 分别在独立 PTY 中复现相同结果。

| Hook 操作 | HTTP：闸门前 / 重开后 / 手动后续后 | 已接受的第二条任务 | 手动后续的实际插件行为 |
| --- | --- | --- | --- |
| reload | 1 / 2 / 4 | HTTP 和 SessionLog 均无该任务，queue=[] | 工具及 `hook-1.0.0` 仍生效 |
| add | 1 / 2 / 4 | 同上 | `1.0.0:add-after\|configured\|hook-1.0.0` |
| remove | 1 / 2 / 4 | 同上 | `1.0.0:remove-after\|hook-1.0.0` |

三个场景 busy 期间均未保存 YAML 或 dispose；首轮结束后才正常关闭旧实例并重开，两个实例各打开/关闭一次。原首轮与手动新任务正常入日志，进程正常退出，插件 registry 和 enabled 状态保持。因此丢失的是**已接受但尚未开始的输入**，不是已有历史被改写或插件工具失败。

**同根因附件证据**：对真实工作区文件执行 `/attach pending-reference-c281.txt`，`/files` 先显示该文件；`/hooks reload` 同 ID 重开后列表为空，下一次实际请求没有文件引用。重新手动 attach 后请求出现该引用，原文件始终存在。三次任务 HTTP 与实际附件引用均保留于独立结果。

附件链同时使用自定义 `reopen-policy`、deep、auto_compact=false、threshold=0.77、budget=20,000。重开后的请求和 metadata 仍保留完整策略、原回合及相同 system，说明原生持久状态恢复正常，不能用它代替 frontend 待发状态交接的验收。

**影响与修复方向**：用户已被确认接收的任务或附件在正常配置操作后静默消失，需要自行察觉并重输。同一 logical session/workspace 重建应移交尚未消费状态，使队列按原顺序恰好执行一次，附件在正式采用时仍经过原生校验。草稿及 retry 缓存重置属于源码可见关联，未额外记为独立复现 finding。不能把未开始任务伪装成已完成历史，也不能自动把旧 workspace 附件带入明确新建/跨目标切换；单 writer、保存后重开及 disposer 语义仍须保留。

直接实证限于三种 Hook 命令的队列与 reload 的附件。model=null、Skill 管理、插件 receipt、setup/login、rewind 等同 ID 入口共用相同重开结构，属于源码可达影响，未逐一声称新队列场景已运行。显式新建、选择不同会话或跨工作区的状态策略另行界定。本项与 T3-03 原插件 Hook 丢失触发分别计数。

### C4-01 — P2：native disposer 异常中断已提交插件操作的交接

**最小位置**：`box_agent/terminal_extensions.py:379`；相关关闭 helper `323–330`、回执 `386–388`，CLI 消费点 `cli_commands.py:956–959`。Pre-existing：否。原生关闭行为既有，本次新增服务在 registry 提交后调用它，却只在关闭完全成功时返回必要回执。

**真实触发**：正常显式安装并启用的合法 Python 插件在 session disposer 中先完成 fixture 关闭记录，再抛普通 `OSError`。在已有一轮历史的真实终端执行 update 或 uninstall。候选和 registry 保存成功后，原生 Host 执行 session disposer 并汇总 `PluginCleanupError`；管理服务直接退出，没有返回 committed/关闭状态/restart receipt。CLI 仍显示 prompt，但后续两条任务都失败。

该错误由明确 fixture 抛出，代表普通清理异常；没有 monkeypatch session/runtime/Host/CLI，也没有声称制造了真实 Windows 文件锁或设备故障。

| 观察 | uninstall | update |
| --- | --- | --- |
| 已提交 registry | plugins=[] | 唯一 v2 `2.0.0`，新快照存在 |
| 管理结果 | 抛 PluginCleanupError，无重开回执 | 同左 |
| 旧 disposer / 旧目录 | 执行 1 次；目录清理阶段未到达，旧目录保留 | 同左 |
| 原 source、旧已完成历史 | source 字节与旧日志前缀保持 | v2 source 字节与旧日志前缀保持 |
| 当前 PTY 后续两条任务 | 均 `agent session is closed`，新增 HTTP 0 | 同左 |
| 正常 `/exit` 后新进程 resume | completed、exit 0，新增 HTTP 1 | 同左 |

服务层两次后续输入相应报 `session is not available for input`。独立 native 状态探针进一步核对真实终态：

| 原生对象 | 第一次关闭抛错后 | 明确再次执行原生 close 后 |
| --- | --- | --- |
| AgentSession / PluginSession | closing=True，closed=False | closed=True |
| PluginRuntime | 未 closed，仍登记 1 个 session | closed=True，登记 0 |
| Host session live records | 原 8 条已移除 | 仍为空 |
| 本 fixture SessionCleanup callbacks | 0 | 0 |
| SessionLog writer | log 仍打开，第二 writer 抛 SessionLogInUseError | 仍由 host 负责释放；host 关闭原 log 后才可同 ID 再开 |
| 旧 disposer | 已执行 1 次 | 仍为 1 次，没有重复执行 |

关闭重试并正确释放原 writer 后，按已保存 registry 同 ID 打开，实际 v2 Tool/Hook 返回 `2.0.0:actual-call|hook-2.0.0`，最终 v1/v2 各 dispose 一次。原生 `AgentSession.aclose:447–498`、`PluginSession.aclose:77–93`、`PluginHost._dispose_records:773–796` 的普通异常汇总语义并非本次新增：Host 标记实例 disposed、继续其他 disposer，再报告错误；取消中断具有不同规则，不能混同。

**影响与修复方向**：当前进程仍给出可输入提示，实际却必须退出重启才能继续；没有永久历史损坏、原 source 删除的证据。服务与 host 应保留已提交事实，传递普通 cleanup 错误和真实关闭状态，遵循原生一次性 disposer 与 writer 所有权完成剩余关闭和同 ID 交接。现有 native close 重试已证明不会重复 dispose，可据此修复；不能在第一次异常时虚报 session_closed=True、绕过 writer、回滚已提交 registry 或吞掉任意异常。

**不新增 finding 的恢复边界**：另一个合法新 descriptor 的 initializer 因缺少必需配置文件而失败时，CLI 已打印 committed receipt，明确报 FileNotFoundError 并 exit 1、零模型调用。离线 `plugins disable example.echo` 后同 ID resume 成功，旧历史与 source 保持。这一真实配置错误已有正常恢复，不扩展成通用插件初始化必须容错的新要求。C2-02 保存失败及 C3-02 旧目录清理失败原触发继续关闭。

## 非阻塞建议

### D4-01 — P3：文档误述 ACP 的既有 Skill 恢复策略

**最小位置**：`docs/development/runtime.md:115`，把原生、SDK 和 ACP 的默认值一并写成 False。该说明会使维护者错误理解 ACP 恢复和历史修订契约。

原 base 与当前 Head 的 `box_agent/session_assembly.py:193–196` 均以 `allow_partial_restore=options.profile == "acp"` 装配 SkillRuntime，该原生文件在本次功能差异中未改。直接构造器和普通 Python host 的默认 False 成立；ACP 装配原本选择 True。`session_history.py:112–116` 沿用当前 runtime 的实际选择。

独立只读探针通过真实 `AgentSession.open` 分别装配 python/acp host，得到 **False / True**，两组 provider 请求均为 0。建议在后续修复阶段分别说明构造器/普通 Python、ACP、终端显式选择及 revision 继承。**本项仅修正当前文档契约，不要求改变既有 ACP 行为。** 原审查报告保留历史事实，本轮汇总时未修改 runtime.md。

## 旧问题原触发关闭表

Closed 只指表内原触发，不表示所有邻接组合均正确。R2、T3-03、C3-02 的新增入口分别由 R4-01、T4-01、C4-01 记录；没有以旧触发通过覆盖本轮失败。

| 旧项 | 当前结果与直接证据 |
| --- | --- |
| R1 | Closed；purge 后同 ID resumed=False、无旧 events，唯一 writer、损坏目录和回收占用保护仍有效 |
| R2 | manage_mcp 原触发 Closed；v1/v2 的动态 add/reconnect/disable/remove 与受限切换通过；初次 eager 接入另列 R4-01 |
| R3 | Closed；卸载 Skill 后恢复/rewind 的 v1/v2 probe 通过；物理关闭 log 后重开、rewind、原生工具继续由当前集成测试证明；strict 构造对照保持，ACP 边界见 D4-01 |
| RR1 | Closed；手动/自动 fallback 后活动历史、下一请求、物理关闭重开都含当前 custom/deep，策略参与预算/plan，system 不变 |
| RR2 | Closed；当前 32,058/80,000/0.25 与 69,033/80,000/0.85 均一次主请求、零摘要；真实硬超限仍处理，连续 20 回合正常 |
| T1 | Closed；显式配置的 get/set/setup/doctor 和实际请求使用同一文件，相邻配置保持 |
| T2 | Closed；空闲/忙时非法命令不退出或取消任务；六组 model-null 继承与 pending 恢复后请求完成 |
| T3 | Closed；profile-only 切换保存实际 effort，关闭恢复不携带不支持的旧值，写盘拒绝不改变 binding/metadata |
| T4 | Closed；项目 full 与真实保存拒绝保持当前/恢复权限、消息、日志及设置；合法用户/项目组合通过 |
| TR2-01 | Closed；clear/clear_all 及同 ID resume 的实际请求保留 custom/deep，旧回合按 clear 语义移除，system 相同 |
| TR2-02 | Closed；显式/default/Office sidecar 三组真实 setup 的保存文件、banner 和 HTTP 模型一致，未选文件字节保持 |
| TR2-03 | Closed；独立 revision 的 OpenAI/Anthropic 路由实际运行；未知 revision/模型不匹配在任务请求前拒绝 |
| TR2-04 | Closed；模型切换保留可用继承 effort、清除不兼容值；明确非法 effort 仍拒绝，恢复一致 |
| TR2-05 | Closed；真实原生 REPL sandbox 拒绝下复合 Agent 候选无部分提交；合法复合选择/恢复 PTY 通过 |
| TR2-06 | Closed；tasks set 缺 JSON 返回 usage，错误阶段零请求，后续普通任务完成 |
| T3-01 | Closed；独立启动三阶段 exit 0/1/0、HTTP 1→1→2，拒绝只追加正常 end-seed，messages/metadata 不变，普通恢复不含被拒策略 |
| T3-02 | Closed；真实 config.yaml.tmp 目录写入错误后 YAML 不变，下一次原生 read_file 无未保存 Hook 变换；活动引用和失败 reload 模块行为保持 |
| T3-03 | 原触发 Closed；reload/clear 实际 Tool 与 plugin Hook 均保留，六轮 add/reload/remove/resume 组合正确；已接受输入交接另列 T4-01 |
| C01 | Closed；宿主禁止 CUA 时 enable/start/probe 均拒绝，不接 driver、不改偏好 |
| C02 | Closed；当前 shared catalog、显式 revision pin 和独立复制凭据路线分别保持 |
| C03 | Closed；共目录原 key/provider/revision 保留，derived shared 视图不覆盖源记录 |
| C04 | Closed；两个进程交错 MCP/MCP、CUA-disable/MCP 写入均保留修改，网络 await 不占持久化锁 |
| C05 | Closed；本 Head 各平台实际安装并运行 rg，真实搜索检查保留 |
| C06 | Closed；五份固定文件 base/Head/磁盘相同，LF 属性与期待 hash 保持，Windows gate 通过 |
| C07 | Closed；Office fixture 隔离 HOME/USERPROFILE，auth 当前 15 例与 Windows gate 通过，无真实用户凭据 |
| C08 | Closed；规范化 Path 等价检查及完整 user_paths 29 例、Windows gate 通过 |
| C09 | Closed；Darwin 原生允许/拒绝路径通过，生产权限逻辑保持，macOS gate 通过 |
| C2-01 | Closed；合法 level_1+level_5 probe 仅选 office-shared:new，窗口 32,000、有效预算 19,200、保存偏好 40,000，真实请求 level_5，原 key/provider/source 保持 |
| C2-02 | 保存失败原触发 Closed；registry 不变、插件 enabled、旧 session/runtime 继续；五种动作与真实 Tool/Hook 后续任务通过 |
| C3-01 | Closed；user/project 保存失败还原副本与登记，当前 loader/任务有效，恢复后重试/重装无重复；隔离清理残留不被 native discovery 加载 |
| C3-02 | 目录清理原触发 Closed；准确 committed/cleanup_errors/restart receipt 返回，native/PTY 同 ID 后续两任务成功，v2 Tool/Hook 生效、各实例 dispose 一次；更早 close 异常另列 C4-01 |
| CI3-01 | Closed；本 Head 的 Linux 3.10、Linux 3.12 与 native 三个 job 实际使用校验后的 rg 15.1.0，完整测试均运行成功 |

## 精确 Head 的 CI 与独立安装

本轮门禁来自 `5d260c9` 的 [运行 48514668050](https://github.com/CareyChi/Box-Agent/actions/runs/48514668050)。主会话核验远端状态；兼容 reviewer 另读取五份原始日志，逐一确认 checkout SHA、安装输出与最终结果。

| Job | 本 Head 的真实结果 |
| --- | --- |
| teamwork/local-ci，149041507069 | **15,963 native passed / 486 skipped / 0 failed，928.13 秒**；随后 **243 ACP passed，12.32 秒**；G1.1 锁定安装、G1.2 编译、G1.3 测试和 G1.4 wheel/sdist 构建均成功 |
| Linux Python 3.10，149041508035 | **1,021 passed / 0 skipped / 0 failed，250.73 秒** |
| Linux Python 3.12，149041507788 | **1,021 passed / 0 skipped / 0 failed，293.69 秒**；分发包构建成功 |
| macOS Python 3.12，149041508030 | **1,018 passed / 3 skipped / 0 failed，345.47 秒** |
| Windows Python 3.12，149041507887 | **990 passed / 31 skipped / 0 failed，244.87 秒** |

macOS 三项拒绝 fixture 要求 REPL sandbox 不可用，而该 runner 可用；Windows 跳过 28 个 POSIX PTY 和 3 个 shebang fixture。它们不是已完成 Windows PTY 或物理桌面的证据。原 native 486 个条件跳过保留在日志中。

CI 修复只替换三个 Linux rg 安装 run，结构化比较确认其余 workflow 字段保持；原 `general_review/ci/preflight.sh`、`test.sh` 字节未改，native/ACP、矩阵、构建和真实搜索断言没有缩减。官方固定包 hash 与实际 runner 的 15.1.0 输出相符；reviewer 未冒称重新联网下载。

现有独立安装来自冻结源 `6dc95e1f29de48157ad7d58e3377fc9cea73455a`，与本 Head 产品 tree 相同，pyproject/lock/README/MANIFEST 输入 blob 相同。兼容 reviewer 将本 Head 全部 **1,342 个产品文件**逐一对照既有清单，路径、长度和 SHA-256 相同，并重新计算现有分发包 hash：

| 既有产物 | 字节 | 本轮重新核对的 SHA-256 |
| --- | ---: | --- |
| box_agent-1.0.7-py3-none-any.whl | 125,145,476 | `485a1aa4dbcef3df5d44b9059501ee25e952c545b3df06764e72845cd41396a0` |
| box_agent-1.0.7.tar.gz | 126,323,922 | `20c1a3d40587a8793761a2af54c114d868aa9e2c0c3d75b1eeed09b982241027` |

清单包括 1,009 个 Skill、466 个 Python 文件和 208,812,913 字节，canonical 摘要为 `85fedb188a975da48ae3b35e86f81ad63d7334ca6a201dc4eaeaee8462b9c541`。已有记录中的 Python 3.12.16 非 editable 安装、78 包依赖检查和仓库外 16 个 CLI 探针被独立核对；本轮未重复构建、安装或执行这 16 个进程。完整安装原证据见 [acceptance.md](../development/acceptance.md)，不把本轮源码 probe 改称新安装验证。

## 本轮实际执行与证据边界

所有分区明确设置冻结树 PYTHONPATH、PYTHONDONTWRITEBYTECODE=1，使用既有 Python 3.12.16 环境，pytest 禁用 cacheprovider，临时目录/JUnit/stdout 写入各自证据目录。没有 uv/pip 同步或修改共享环境，没有由 reviewer 重跑完整 native/ACP。

| 实际 reviewer 运行 | 结果 | 解释 |
| --- | --- | --- |
| runtime/profile/context/session/identity 八模块 | **196 passed，15.23 秒** | 当前 frozen source，exit 0 |
| 原生 compaction/commit/replay/plan/budget/retention 七模块 | **83 passed，5.03 秒** | 共享端口及原生提交契约，exit 0 |
| CLI 九模块，含全部 56 个 HTTP/PTY 用例 | **293 passed / 0 failed / 0 skipped，389.40 秒** | 当前全部终端选择集，exit 0 |
| auth/models/MCP/extensions/process/identity/paths 七模块 | **120 passed / 0 failed / 0 skipped，42.71 秒** | 当前完整对应模块，exit 0 |
| runtime 原触发与多策略组合 runner | **10 个进程 exit 0，21.819 秒** | 原触发关闭及策略切换/summary/fallback/物理重开 |
| C4 update/uninstall 真实 PTY 及正常重启恢复 | **2 passed，18.09 秒** | 断言确认故障与恢复；初次相同两例 13.58 秒不另累计 |
| initializer 配置缺失、离线 disable、同 ID 恢复 | **1 passed，11.92 秒** | 已检查的正常错误边界，不是新增 finding |

定向集合可能重叠，不与远端 CI、作者测试或 probe 次数相加为全库计数。关闭 cacheprovider 后既有 cache_dir 配置提示及 forkpty DeprecationWarning 均保留；没有将 warning 当作产品失败。

四个 pytest 选择集实际使用 `python -m pytest -q --tb=short -p no:cacheprovider`，模块如下；每组分别在对应冻结审查树执行，完整 cwd、解释器、PYTHONPATH、JUnit 和原输出位于分区终稿及证据目录。

```text
runtime:
  test_agent_profiles_cli.py test_context_control.py test_session_control.py
  test_runtime_integration.py test_agent_run_options.py test_kernel_compatibility.py
  test_system_prompt_contract.py test_stable_request_prefix.py
native contracts:
  test_context_engine_contract.py test_compaction_commit.py test_compaction_crash_replay.py
  test_session_log_compaction_plan.py test_compaction_budget_convergence.py
  test_context_compaction_retention.py test_compaction_resource_retention.py
terminal:
  test_cli_settings.py test_cli_config.py test_cli_commands.py test_cli_input.py
  test_cli_runtime.py test_cli_session_trace.py test_cli_output.py test_cli_renderer.py
  test_cli_experience_process.py
compatibility:
  test_terminal_auth.py test_terminal_models.py test_terminal_mcp.py
  test_terminal_extensions.py test_terminal_extensions_process.py
  test_terminal_compatibility.py test_user_paths.py
```

### 独立探针和前提修正

- Runtime 的旧触发脚本六份与第三轮相同，第七份只调整被导入 helper 的冻结 worktree 路径。R3 原 probe 在关闭 session/runtime 后复用仍打开的 log；物理关闭 log 再重开并继续的更强证据来自当前集成测试，未混称同一种关闭。
- R4 初次两个 probe 把 workspace 放在显式 BOX_AGENT_HOME 的允许范围外，原生配置正确拒绝，尚未进入待查场景。新 `_valid.py` 使用合法隔离配置，原脚本和两份失败日志保留；之后 v1/v2 目录诊断与 eager/deferred/restricted 四个真实回合场景完成，没有改产品路径校验。
- Terminal 独立重放 T3-01/T3-02/T3-03 三个原入口，并新运行 Hook 三种队列场景与附件/策略组合。附件 probe 最初关闭自动压缩并设置 12,000 预算，实际历史估算 12,918、history limit 11,939，原生正确拒绝；等待 provider 的 probe 因前提不成立超时。只将新 probe 预算调整为合法 20,000 后重跑，原失败脚本和日志保持；这不是额外产品 finding。
- Compatibility 继续使用未修改的合法 level_1+level_5 catalog probe；C2-02 从旧脚本只读加载其保存失败函数，避免执行已经澄清为不合法的无关 singleton fixture。没有修改 normalization、旧报告或旧脚本。
- C4 明确验证初次 disposer 错误、native close 重试、writer 释放、真实 v2 Tool/Hook、新进程恢复及 initializer 配置失败；关闭重试不重复 dispose 与离线 disable 可恢复都是边界证据，不另增加 finding。

多策略组合本轮为 alpha/deep 六轮→beta/fast 六轮→正常 summary→original/standard 两轮→malformed-summary fallback→下一请求→关闭 session/log→同 ID 重开。正常 summary 实测 42,675→15,823、1 次摘要；fallback 15,971→1,740、5 次摘要，当前撤销策略、system、旧日志前缀和工具配对保持。路径相关探针使用本轮观测整数，不沿用旧轮数值。

与路径无关的固定 14 轮成本 fixture 仍复现历史 25,604→9,655、摘要输入 26,561/输出 29、四轮总交换估算 102,730→65,524，101,932 字节前缀和 15/15 用户指令保留、provider_cache_hits=null。这些值不是实际账单、tokenizer、模型任务质量或缓存命中证明，口径见 [benchmarks.md](../development/benchmarks.md)。

### 身份、协议、依赖与终稿来源

五份固定 system/analysis/code prompt、session_prompts 和 client_info 的 base、Head、磁盘字节相同；`box_agent/llm` tree 与原 base 相同。实际 native HTTP 对完整 body、工具配对历史、客户端/组织/bearer/session headers 的检查通过。包名、版本 1.0.7、五个 entry points 保持；140 条依赖 package/version 多重集合与原版相同，新增直接声明及 lock 生成器变化没有引入版本漂移。

142 项 Claw 规范名称与固定生产源码集合、编号一致；STUB 的 106 个名称、交集 104 和额外 login/logout 已重新核对。退出预处理、workspace 双入口、别名、说明型任务和 Git 预检等边界保留，未声称全命令或插件格式一比一兼容。旧三个完整报告的发布 blob 未变，其余旧 fixes 和发布回执也未在本轮汇总中改动。

三份最终只读报告完整归档后再汇总。以下 SHA-256 固定其输入，原始脚本/JSON/JUnit/log 保存在相同分区目录，不作为产品或仓库测试提交：

| 分区终稿 | SHA-256 |
| --- | --- |
| review-fourth-runtime/report.md | `595ee7d5b27ece0ebcb0ab9cee8f62ce40a66fcfdf7a186114b277278475d84d` |
| review-fourth-terminal/report.md | `2d213721a1ef9a741091ae260b5248a789845611a352767cb3618d608f187219` |
| review-fourth-compatibility/report.md | `73f4795351a9d364380849931f66a906a7827b74eeb7505482692b81c6e7804e` |

主要新增证据名为 runtime 的 `probe_startup_mcp_turns.py`、`host-restore-policy.json`，terminal 的 `hook-reopen-queue-results.json`、`hook-reopen-attachments-policy-results.json`，compatibility 的 `extension-transactions.log`、`plugin-close-state.log`、`disposer-pty-recovery.log` 和 `initialization-boundary.log`。全局冻结范围与门禁为 `box-fourth-review-scope.json`、`box-fourth-review-gate.json` 和 `third-repair-final-ci.json`。

## 完整 69 路径覆盖

以下为精确 base→Reviewed Head 的全部分配路径。各组完整阅读差异，新文件完整读取，并追踪相关 native 消费者；额外必要上下文不计入这 69 个分配路径。

### 运行时与会话：19 路径

| 路径 | 完整审查范围 |
| --- | --- |
| `box_agent/agent.py` | 公开 RunOptions 可选端口、默认省略及实际 loop 消费 |
| `box_agent/agent_profiles.py` | 完整 profile 注册/继承、权限与工具基表、MCP 投影、策略恢复；R4-01 调用契约 |
| `box_agent/context_control.py` | 软触发与硬预算、无收益尝试、手动/自动/fallback 与持久策略 |
| `box_agent/core.py` | 公开参数/exports 和可选 engine 透传，保持原调用兼容 |
| `box_agent/kernel/compact_engine.py` | 通用 required projector 默认省略与显式转发 |
| `box_agent/kernel/context_engine.py` | 正常/fallback 投影、预算拟合、plan/source seq、durable commit/replay |
| `box_agent/kernel/context_types.py` | 末尾可选字段及通用类型，不引入终端策略 |
| `box_agent/session_control.py` | 完整会话管理、fork/rewind/export、回收恢复/purge、writer/链接与失败回滚 |
| `box_agent/session_history.py` | revision 前验证与提交，沿用实际 runtime 的恢复选择 |
| `box_agent/skill_runtime.py` | 构造严格默认、只读恢复属性和真实 host 装配 |
| `docs/development/architecture.md` | 运行时归属、固定身份、SessionLog 与通用端口说明 |
| `docs/development/benchmarks.md` | 固定成本、摘要开销、连续性、实际测量边界 |
| `docs/development/runtime.md` | 完整 runtime 契约及宿主差异；D4-01 文档错误 |
| `tests/test_agent_profiles_cli.py` | 完整 profile/工具/Skill/权限、动态 MCP 与策略恢复用例 |
| `tests/test_agent_run_options.py` | 公开选项缺省省略、显式转发及旧调用契约 |
| `tests/test_context_control.py` | 完整压缩、fallback、预算、状态与固定成本用例 |
| `tests/test_kernel_compatibility.py` | 原签名/exports/默认值与可选端口增量兼容 |
| `tests/test_runtime_integration.py` | 真实 session/loop、连续回合、压缩后重开、Skill rewind 后继续 |
| `tests/test_session_control.py` | 真实资源引用、fork 后继续、锁/失败回滚/purge 与严格恢复对照 |

### 终端：15 路径

| 路径 | 完整审查范围 |
| --- | --- |
| `README.md` | 增强终端安装、上游包区分、Office 默认与 SDK/ACP 边界 |
| `README_CN.md` | 中文安装及功能说明与实际行为对照 |
| `box_agent/cli.py` | 完整 CLI 参数、启动事务、输出、session 切换、队列/权限、MCP 初始接入；T4/R4 |
| `box_agent/cli_commands.py` | 全部命令、持久化/激活、扩展/Hook 组合、busy 队列和重开回执 |
| `box_agent/cli_input.py` | 文件引用、补全、单 stdin、草稿/暂停、选择器与取消 |
| `box_agent/cli_output.py` | JSON/NDJSON/text、公开事件、错误结果及 stdout 边界 |
| `box_agent/cli_renderer.py` | Markdown/代码流、工具折叠、usage/plan/artifact 和实际流式显示 |
| `box_agent/cli_settings.py` | 层级覆盖、null 继承、项目 full、原子保存与激活拒绝恢复 |
| `docs/CLI_GUIDE.md` | 完整指南与实际启动/输入/附件/扩展行为；T4-01 承诺边界 |
| `tests/test_cli_commands.py` | 38 项命令与 native 事务/Hook/扩展/项目管理参数结果 |
| `tests/test_cli_config.py` | 完整新增差异及既有上下文，75 项配置/早分派检查 |
| `tests/test_cli_experience_process.py` | 完整 fixture 和 56 个 HTTP/PTY 用例，识别已接受第二条输入缺口 |
| `tests/test_cli_input.py` | 11 项 pipe-input 草稿/暂停/提交/选择器和 grant 用例 |
| `tests/test_cli_output.py` | 5 项公开 event、单结果/启动失败和输出边界 |
| `tests/test_cli_settings.py` | 22 项设置值/层级/scope/null 与保存/激活失败用例 |

### 兼容、扩展与交付：35 路径

| 路径 | 完整审查范围 |
| --- | --- |
| `.gitattributes` | 五份固定资源 LF、base/Head/磁盘 hash 与 Windows 结果 |
| `.github/workflows/terminal-experience.yml` | 触发、四平台矩阵、准确 Head 的原生四阶段及 rg 依赖 |
| `.github/workflows/tests.yml` | 原 main 矩阵保持，只替换 Linux rg 安装步骤 |
| `box_agent/auth.py` | 外部 auth 输入、Windows 模板、原生刷新及 header 行为 |
| `box_agent/config.py` | 主/lite/image auth、owned 路径隔离、Office 默认与模型发现 |
| `box_agent/config/config-example.yaml` | 用户指定 endpoint/provider/auth_file，无 key 或虚构模型 |
| `box_agent/terminal_auth.py` | 共享/复制登录、logout/refresh、同目录原凭据/provider 保留 |
| `box_agent/terminal_extensions.py` | 完整 Skill/插件事务、scope/所有权/锁及所有失败阶段；C4-01 |
| `box_agent/terminal_mcp.py` | 真实 stdio、reconcile、redaction、跨进程保存与 CUA 宿主约束 |
| `box_agent/terminal_models.py` | catalog/derived revision、effort/budget、prepare/commit 和 transport 所有权 |
| `docs/development/acceptance.md` | 各批源码/安装/CI 与外部验证边界，避免跨 Head 归属 |
| `docs/development/baseline-validation.md` | 原版环境失败身份及 focused/ACP/build 的历史边界 |
| `docs/development/compatibility.md` | 身份/API、共享鉴权与 native 模型/MCP/CUA 证据 |
| `docs/development/decisions.md` | D01–D31、事务/资源归属、C3 与 CI 修复决策 |
| `docs/development/extensions.md` | 原生 manifest/Tool/Hook/disposer、Skill 隔离及 receipt 契约 |
| `docs/development/feature-parity.md` | 142 项固定 spec 与 STUB/实际 handler，未实现范围明确 |
| `docs/development/plan.md` | 需求、阶段顺序、默认 Office 与 Box 原生基础 |
| `docs/development/progress.md` | 开发/审查/修复/安装各时间点及准确 Head 归属 |
| `docs/review/first-review-fixes.md` | 首轮 C01–C09 原触发、修复和证据 |
| `docs/review/first-review.md` | 首轮完整报告、原触发与发布 blob 不变 |
| `docs/review/second-review-fixes.md` | C2 事务与合法 catalog 澄清，保留原 normalization |
| `docs/review/second-review.md` | 第二轮完整报告、原证据与发布 blob 不变 |
| `docs/review/third-repair-publication.md` | 两次同树发布和新回执 Head 的精确门禁区分 |
| `docs/review/third-review-fixes.md` | 五项第三轮修复、CI3-01、同产品树新安装与审查前置条件 |
| `docs/review/third-review.md` | 第三轮完整报告、C3 原触发与发布 blob 不变 |
| `general_review/ci/install-ripgrep.sh` | 固定版本/digest/下载校验/安装入口、bash 语法及实际 runner 输出 |
| `pyproject.toml` | pygments/pexpect 声明、原版本/名称/五入口及安装输入 |
| `tests/test_terminal_auth.py` | 完整 15 项 auth、隔离凭据及共享/复制路由 |
| `tests/test_terminal_compatibility.py` | 完整 6 项身份摘要及 native HTTP body/headers 对照 |
| `tests/test_terminal_extensions.py` | 完整 28 项 scope、保存/rename/隔离清理、共享 runtime 和 native 工具 |
| `tests/test_terminal_extensions_process.py` | 完整 3 项真实 PTY 保存失败、提交后目录清理与同 ID 重开 |
| `tests/test_terminal_mcp.py` | 完整 23 项 stdio、跨进程、CUA 允许/拒绝用例 |
| `tests/test_terminal_models.py` | 完整 16 项真实请求、预算/绑定/准备与 transport 用例 |
| `tests/test_user_paths.py` | 完整 29 项 owned 路径隔离与明确外部 auth 输入 |
| `uv.lock` | 全部差异、140 条 package/version 多重集合、markers 与根依赖 |

## 残余边界与下一阶段

本轮新实证以 Linux 源码、真实 CLI/PTY、原生 managed loop、loopback HTTP/SSE、本地 stdio 与原生日志/资源为界。Windows/macOS 证据来自准确 Head 的 CI；本地 POSIX PTY 不等同于 Windows 交互实测。没有使用真实 Office 账户、远端 refresh、付费模型、生产外部 MCP 或物理桌面，也没有 native executable runtime 构建或用户 Office 宿主安装/重启证据。

现有 wheel/sdist 安装证据已独立核对，但本轮没有重新安装，不能据源码 probe 声称宿主已经更新。完整 CI 与所有聚焦检查通过不消除三项已确认现实失败，D4 也仍需在修复阶段纠正文档。

本轮全部审查结束后先提交推送本文，再统一分派下一批修复。修复完成后单独提交推送、取得新准确 Head 的完整门禁，再进行完整只读审查。当前不批准 main 晋升，最终晋升仍等待最后完整报告 Head 的真实成功检查。
