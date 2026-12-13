# 后端开发与 CI 历史执行记录

本文件保留阶段一开发与阶段二补充批次取证的逐次记录。当前状态以 [dev-plan1.md](dev-plan1.md) 为准；这里的运行中、待采等表述是各次记录时的状态，不作为最新结论。各轮测试计数不跨运行混合，组间重叠不累计。

## 验收与提交记录

| 批次/阶段 | 最小验证与结果 | CI | D08 真实冒烟 | 验证状态链 |
| --- | --- | --- | --- | --- |
| 补充/基线 | `bash general_review/ci/test.sh`：16304通过、505跳过、44失败，675.43秒；ACP离线段247通过、1跳过，15.80秒。PPT两模块复跑57通过、3跳过；其余复现与44项逐项目录见 `review/dev-plan1-supplement-baseline.md` | `6ac9230` 的 push 工作流列表为空，纯文档按路径过滤；最近代码 `b61f269` 的 `ci` 运行 `49010215094` 成功 | 未执行：H04 | Linux源码基线已采集，主套件未通过；ACP离线通过；不等于Windows/宿主验证 |
| 补充/Windows入口 | 独立工作副本先记录D27再修改既有ci.yml；YAML与条件校验、13个现有preflight测试通过（3.75秒）。原全量脚本与失败状态保持不变 | `4ee9c6d` 的 `ci` 运行 `49018431715`：Windows 2022/Python 3.12，依赖安装通过；原全量到99%后停滞并达60分钟时限取消，ACP补跑跳过；详见基线报告§5 | 未执行：H04 | 工作流写入及Windows执行能力已确认；首次结果不完整，正修测试驱动并重采 |
| 2e/开发 | 集中命令/目录/legacy入口83通过；输入准备/注入/最终版本复核、权限与会话回归203通过；真实headless恢复/隔离/删除目录重校验与既有file/bash权限3通过；最终菜单及真实PTY24通过（10.00秒）；utilities独立37通过（1.54秒）。各组有重叠，不累加为唯一用例数 | `3c66dd1` 的 `ci` 运行 `49019689189`：预检成功；Ubuntu terminal为1失败/1368通过（479.24秒），失败 `test_interactive_turn_end_wires_plan_approval_chooser_and_applies_choice`；最终失败收齐为3类根因，见下方CI修复记录；修复先于3a推送 | 未执行：H04 | 源码测试与POSIX伪终端通过；失败替身与真实初始化契约已核对，未以生产默认值隐藏测试问题 |
| 3a/开发 | 共享设置、CLI、Agent、权限与架构边界170通过（15.86秒）；最终异步取消/CAS服务组100通过（5.88秒）；实际离线CLI与PTY组5通过、56未选（34.70秒）。三平台设置用例收集接线2通过（1.44秒），17项收集成功；组间有重叠 | `bf82a82` 的 `ci` 运行 `49023238099` 全部通过：Linux3.10主集16443通过/500跳过（689.09秒）、ACP247/1（10.13秒）；Linux3.12主集16446/497（740.10秒）、ACP247/1（12.98秒）；Ubuntu terminal1405/6（560.97秒）、Windows1364/47（582.88秒）、macOS1402/9（583.13秒）；其父604的运行49023034327被接续取消，不计通过 | 未执行：H04 | 源码测试及POSIX终端通过；Windows/macOS/Linux设置与终端门禁均已实际通过；此证据与旧Windows全量分别记录 |
| 2e/CI修复 | 缺字段用例修前精确复现1失败，修后相关三模块33通过（5.45秒）；macOS替身改pbcopy，Linux真实PTY/平台选择9通过（6.70秒）；Windows输出编码相关25通过/6本机平台跳过（4.59秒），新增六项真实Windows用例交CI执行 | 原CI已结束，Linux3.12为1失败/16407通过/491跳过，Linux3.10为1失败/16404通过/494跳过，均仅替身问题，ACP段未执行；三平台terminal合计3类根因。`5e36f5a` 的CI `49021461431` 已结束，仅新Windows测试的两个夹具错误，见下行；B32原CI未出现 | 未执行：H04 | 生产不加兜底掩盖替身失真；中文断言保留，不跳过macOS；原本机记录与真实Windows结果分别保留 |
| 2e/第二次CI | 新Windows用例中的后台读取状态及ANSI文件准备已修；独立副本定向16通过/6个原Windows专用跳过，静态读取命令守卫检查通过；生产原中文目录及新增其余4项编码检查已在Windows通过 | `49021461431` 已结束：Linux3.10主集16405通过/500跳过，ACP247通过/1跳过；Linux3.12主集16408通过/497跳过，ACP247通过/1跳过。Ubuntu terminal1369通过/6跳过；macOS1366通过/9跳过（700.72秒）；Windows terminal2失败/1327通过/46跳过，其余专项通过 | 未执行：H04 | 夹具修复已单独推送604b477，由3a接续CI验证；不把已确认生产用例通过当作整条CI成功 |

### 3b 开发验收证据

- 独立提交 `3b726f5852b9a90d79927031044d4472cc1b4dbb`，parent `5bc130b`，77文件5090增/173删；远端树与冻结本地树一致。普通CI `49028158350` 已结束，失败及修复证据见下节；X03独立基线另行采集。

- 最终定向315通过（38.32秒）：规则执行/快照、控制路径、共享服务与生产ACP进程、项目指令、命令钩子、架构边界、全部提示快照、预检、CLI权限应答。存储写失败保留`-32000/PROJECT_INSTRUCTION_WRITE_FAILED`，Hooks列表保留批准所需command字段，均有精确断言。
- 其他集成证据：共享服务/Agent/运行控制/输入189通过（12.43秒）；ACP同ID继承/唤醒/快照37通过、412未选（3.67秒）；官方快照入口100通过（2.22秒）。六个空指令fixture仅移除旧无AGENTS占位说明，三份固定模板未变。较广工具组542通过/7原跳过/3项Jupyter EPERM环境失败，沿H07记录；各组重叠不累计。
- 既有三平台terminal和changed_scopes已收集新增规则、控制路径、Hooks、项目指令与共享服务模块；不另建工作流。本批不做阶段审查，待全部开发结束后依序进行。

- E01 独立模块：空指令增加动态块的接线回归已修为无有效正文零追加并移除旧块，不修改模型预算。首轮两个模块39通过（1.55秒）；动态多消息块去重、缺失导入候选预算及相关边界收尾10通过/16未选（1.23秒），两组有重叠，空源收口后相关12通过/19未选（1.28秒）、最终清空9通过/23未选（1.18秒），当前共47项；全部组有重叠。空源不增加请求内容，旧块移除。共享接线已随最终315项验收通过。
- X03首次Windows全量：见 [补充批次基线](review/dev-plan1-supplement-baseline.md) §5；已确认test_cli_runtime_permission_switch的游离driver只在CLI正常返回后才被await，提前失败缺少finally清理。旧受控driver失败被5秒外层超时掩盖且任务异常无人取走（7.03秒）；修复共同监督及finally release/close/cancel/gather后，main与隔离副本各4通过（1.54/1.56秒），原2/3/5秒界限及成功断言保留。尚不能认定是全部停滞的唯一原因，已独立推送5bc130b，第二次重采49025569336仍取消，详见补充基线§6。

- K01 集中回归380通过（36.39秒），原reactive两例保持原预算和断言恢复通过；Windows shell工厂之后执行/所有权组51通过、7个原Windows专用跳过（24.03秒），新增空格/Unicode真实进程用例无平台skip。另6项取消/压缩边界通过（6.26秒），组间有重叠；child定向114通过、1项Jupyter EPERM环境失败记H07。
- 新ACP管理入口真实进程：直接生产server、临时配置与两工作区，1通过（4.06秒）；覆盖5RPC、配置批准/重载、指令CAS与范围隔离、PromptSubmit阻断且无模型请求、Hook stdout协议隔离、End失败仍关闭和EOF退出0。

### 3b CI 修复验收

- 原普通CI `49028158350` 已结束：Linux3.10为41失败/16575通过/500跳过（753.70秒），Linux3.12为41失败/16578通过/497跳过（910.81秒），两者为同一组失败；Windows terminal为26失败/1561通过/47跳过/2错误（608.84秒）。Ubuntu/macOS terminal及其余专项成功。原始日志保存在仓库外。
- 实际源码回归：`context_input` 只在指令投影正文变化时复制system消息，保留原压缩E2E的对象身份断言。运行API/SDK测试替身补齐真实输入与项目服务生命周期，保留取消、错误传播和忙碌拒绝；能力目录补同一HookBus派生gate；项目指令断言移至真实请求与child边界，安全正文及父级catalog隔离断言保留。
- Windows文件读取修复：跨stat/fstat仅比较稳定身份、大小和mtime，分别保留同API前后完整版本（含ctime）比较，未放松CAS或TOCTOU检查。受控修前3失败；新增5种稳定差异、期间修改和身份替换用例。过长参数ID改为短ID且测试正文不变；真实ACP夹具以显式LF字节写入。
- Windows Esc夹具等待真实handler，再用可控0.1秒时钟验证双击；生产0.6秒窗口、默认双Esc字节用例和清空/历史恢复断言保留，finally回收读取任务。
- 验证：运行/SDK/生命周期/投影/footprint/按键九模块225通过（15.87秒）；官方提示及footprint快照入口107通过（6.30秒）；指令读写及真实ACP进程53通过（6.03秒）；受影响既有消费者6通过、26未选（2.46秒）。组间重叠不累加。footprint只在acp_code_agent_chat删除旧空指令占位，system减少165字节、request减少169字节，其余场景、工具和非system消息不变。
- 修复独立提交 `f04bbe410927e6150163dda711d1559495032673`，13文件204增/72删，远端树与本地一致；普通CI `49030479571`：Windows terminal1593通过/47跳过（506.71秒），Ubuntu terminal1634通过/6跳过（537.94秒），真实Windows按键及文件身份验证已通过；macOS terminal1631通过/9跳过（661.93秒），Linux3.12主集16624通过/497跳过（696.89秒）、ACP247通过/1跳过（10.41秒）；Linux3.10主集16621通过/500跳过（966.50秒）、ACP247通过/1跳过（13.37秒）；该普通CI全部应执行作业成功。主副本无损快进并保全全部3c源码/未跟踪文件，只有进度文档冲突已合并。阶段审查仍未开始。

### 3c 开发验收记录

- T03、P01、P02规格及任务/验收已先写入interfaces§15–17、data-model、ui与D34–D36，再开始实现。runtime负责MCP和共享入口，contracts负责命令目录/调用上限，memory负责类型与局部策略；agent_profiles的Registry段完成后已交runtime单写MCP接线。
- 实施前已裁定结构化输入首text块展开且保持附件顺序、一个逻辑空白分隔符、1MiB展开上限、Skill名称冲突、V2自有访问入口保留及实际目标复核，均先更新文档。
- T03接缝核对确认原生mcp_config可直接写用户文件并被热加载，现按D34收口默认模式持久写入，保留查询与显式full；不将项目文件本身变成不可编辑，也不扩大D33的OS隔离声明。
- P01独立命令目录/冻结调用/实际执行上限已交接：5文件，定向166通过（3.04秒），其中93新增、73既有权限规则回归；首次收集导入环已由P02作者修复，夹具full默认已按测试意图明确关闭，未放宽生产守卫。共享CLI/ACP/SDK、真实V2目录和局部model发布校验仍待整批集成，不能视为整项完成。
- P02类型/声明集合、局部model/effort/thinking、general独立压缩及handoff/specifier快照已接线并交共享集成。首次导入环和SessionBoundLLM复制递归已修；既有thinking/模型路由/Agent profiles/context control定向91通过（5.78秒）；类型及周边195通过/1旧schema断言失败（14.35秒），旧schema按新增agent_type更新后精确1通过（1.42秒）。实际离线provider、父/兄弟局部配置隔离、恢复当前能力和根Skill依赖已覆盖；官方快照与最终整批集成待完成。
- T03真实入口：新增test_project_mcp_process.py，2通过（17.70秒），运行生产ACP与真实资源专用MCP stdio。覆盖两RPC、批准前不启动、同名双工作区隔离、环境占位/脱敏、重复引用去重、owned二进制侧车、命令先展开、原ID重放及冲突、撤销/独立关闭、进程重启恢复冻结事实；离线CLI无模型配置/凭据执行scope CRUD与@FILE且不启动服务。首轮fixture误用保留命令已更名，产品无改；Windows/macOS由后续CI验证。
- 资源单元中额外@@前缀断言不属于既有server命名与正式词法契约，移除该猜测夹具；原Windows路径、邮箱、引用边界及预算/权限/取消断言保留。共享集成首轮195通过/3失败，已按原契约修异步注入冲突码和无Agent字段的未知命令入口，最终复核待收齐。


- P01生产消费方验收：test_custom_command_process.py最终3通过（12.64秒），覆盖ACP可用命令过滤与调用、headless恢复和stream-json同进程两回合。首轮1失败/2通过，发现四个消费者误读不存在的Skill目录属性；改用真实list_skills后原冲突断言通过。命令保留全部字面参数，冻结显式当前model/空工具上限，下一回合恢复默认模型与V2工具，配置原字节不变。不同授权候选的局部模型选择另由共享服务用例验证。
- 最小共享验收：入口/owner/resource/架构76通过（6.10秒），新增owner/配置/命令/类型57通过；较广SDK回归首轮63通过/8个旧替身缺accepted_input失败（4.28秒）；memory只修改test_sdk.py/test_run_api.py，复用真实接受/准备与Message.input_facts，相关三文件最终66通过（2.49秒），原取消/异常/幂等断言保留。test_run_lifetime原样通过，生产未加兼容兜底。最终快照、预检及相关既有MCP/SDK消费者仍在收尾。

- T03权限验收裁定：owner隔离约束新资源grant与冻结事实，不能把调用方原本已授权读取的工作区路径误判为跨会话泄漏；先补D34/§15，保持既有workspace/附加目录/full行为，避免引入第二套全局文件拒绝规则。两Agent共用工具的测试分别验证无新grant串用及既有权限保留。

- T03初始坏配置错误路径：按D34/§15补充无有效快照时明确阻断本Session MCP绑定，避免把解析失败当空配置而回退同名全局服务；非MCP与宿主修复保留。已存在有效快照的reload失败不改变原运行来源。先写契约后补门与定向验证。

- 3c旧MCP消费者组773通过/7失败/3原跳过（148.24秒）；失败为两处实际接线回归：eager全局reconcile未刷新会话私有catalog（1项），Apps已收到结果在EOF后的后验绑定过早要求连接在线（6项）。由原作者在共享所有者路径修复，保留原测试预期，仅复核失败组与受改动边界。

- X03诊断实现已验收：仅Windows基线作业启用插件和120秒dump-only；实际uv/xdist的call与teardown心跳及阻塞栈在进程仍运行时可读，原故意失败exit1不变。插件5项及既有preflight共30通过（6.12秒）；原脚本/4worker/60分钟/ACP条件不变，已独立推送 `c37e6843f2b58b579cd191669329a25fcdeed697`（7文件425增/7删，树一致）；第三次Windows全量 `49032622175`、job150819970582已启动。 插件自身在父pytest启用诊断插件的实际环境中复核5通过（4.62秒），重复注册、capture与tracker均正常。


- 3c整批已冻结、全部已知验收失败修复。两处旧MCP问题在46项精确复核中全部通过（23.40秒）；官方快照/架构/预检/入口组196通过、1个新增eager夹具失败（14.66秒），夹具按原构造规则修正；随后配置错误/真实SDK/owner网络恢复/401/CLI/门禁52通过（4.84秒），覆盖该夹具及CLI组82通过/1个旧skill_loader替身失败的修正；最后utility隔离和实际ceiling24通过（2.67秒）。不重跑已通过773项；各组重叠不相加。
- 官方快照只有request_footprint.json四场景sub_agent schema各增加178 UTF-8字节（agent_type）；18份prompt golden、四场景system/messages/tool_count均无变化。SDK、CLI、ACP、输入事实及模型快照字段已同步interfaces§8/9/15.4/16.3/17.1及data-model；新增跨平台用例全部进入原三平台门禁，不添加平台跳过。本批阶段审查未开始，D08仍见H04。


- 3c普通CI49033085048：Ubuntu terminal1849通过、6跳过（515.74秒），macOS terminal1846通过、9跳过（760.25秒）；两套Linux全量均有26失败（见下节），Windows终端随后取消，整批CI未通过。

### 3c CI修复验收

- 3c开发独立提交 `c71786a812ecd34ccb00bbcae1724476590d3e30`，parent c37e684，70文件6813增/455删；远端与本地树一致。

- 普通CI49033085048的Linux3.12 job150821461524结束：26失败、16830通过、497跳过（909.18秒）；ACP离线段因主集失败尚未执行。Linux3.10 job150821461311也为相同26失败、16827通过、500跳过（1043.66秒）。Ubuntu/macOS终端已通过，Windows终端随后取消，结束日志待取。两份Linux完整日志保存在仓库外。
- 失败涉及MCP发现/旧会话工具名/浏览器tool_ref/服务器指令、原生replay缺省消费、ACP输入与日志替身、子代理schema断言及managed服务替身。contracts在干净隔离副本逐项定位修复；main的4a改动保留，3c修复独立提交，确认已知失败修好后才允许4a推送。本项为CI修复，不是阶段二审查。

- 隔离c71786a已精确复现原26个失败（6.24秒）。已确认两处实际回归：SessionStorePort不要求path，持久资源目录只能使用原生SessionLog，合法其他存储须沿Agent自有临时store；MCP load默认全局catalog覆盖了既有exposure目录，造成SDK旧引用和就绪状态丢失。作者按原端口与owner/generation契约修复，输入/schema和managed替身另按真实契约核对。

- 3c隔离修复后，原26失败及直接消费者/owner边界最终221通过（37.56秒），涵盖initial-invalid、同名Session、snapshot重绑定/撤销/凭据、真实ACP资源重放与离线CLI、Apps已知回复EOF、浏览器续接、legacy工具名/代次与无replay存储。修复随后独立发布fbab890，远端CI验证中。

- 旧3c Windows terminal150821558425于22:14:45 UTC启动，超过原30分钟时限后API仍in_progress且日志接口BlobNotFound，尚无最终失败列表。预备06cb271未挂main；按已补D27，将既有120秒节点/线程诊断复用到Windows terminal后重做修复提交，继续发布已验证修复，不缩减测试或改变时限。原运行结果继续补收。

- Windows诊断接线追加完成：terminal用matrix.os条件启用既有插件及120秒dump-only，现有守卫按两个Windows场景同步；加载插件下预检与诊断42通过（6.88秒）。基线原来也使用相对PYTHONPATH，现两入口均改github.workspace绝对路径；从/tmp启动精确守卫且实际加载插件1通过（1.24秒）。YAML核对仅这些观测环境配置变化，测试命令、worker、时限及其他job保持，修复已再次冻结。

- 最终CI修复独立推送 `fbab8901235b61eabd38b2a30751e5957495d351`，parent c71786a，tree 59ad0cbd4ed65066779a093550dee93924753427；15文件79增/18删，远端树一致。未挂引用的预备06cb保留记录，未改写分支历史。新普通CI49036729180已启动，Linux与Windows进入执行。旧普通Windows作业于22:49:45 UTC结束为cancelled（35分钟），早于本次修复推送，不能归因于接续提交；日志接口尚未提供内容，见H09。

### 4a 开发验收记录

- 4a在实现前已补interfaces§18/19、data-model§4.1/4.2、ui§5.4、D37/D38及K02/T04任务行；固定MiniMax参考的X13取舍表亦已补齐。本轮不实施U20选择器。
- 拆分：memory负责K02文件捕获、持久检查点、恢复journal及共享历史事务；contracts负责T04资源卸载和BashOutput；runtime负责K02会话/CLI接线、三平台收集与整批集成。按文件单写，共享边界先对齐，最多两个pytest作者进程。

- 4a接口细化已先补文档：T04给原SummarizationEvent/compaction-end增可选四项卸载诊断，只有durable成功才报告节约；手动require_summary与自动force语义区分。轮询缺省turn标识仅在工具上下文使用，不改变provider请求。K02服务API已由memory与runtime对齐，既有回执同步点按路径汇总有界元数据，正文立即沿原快照I/O保存，回合收束异步持久化。

- 4a捕获上限已先定为每回合2048路径、每类提示32项；未完成open重开不能成为零修改ready。T04既有CLI/ACP事件消费补实际卸载事实，ACP无卸载payload原形不变，不新增U/W界面。

- T04后台输出首轮：新轮询与既有后台输出两模块26通过（6.98秒）；20次真实空轮询仅一次完整指引，后续不超过160字符，过滤实际UTF-8游标、新输出及成功/失败终止、取消和owner/turn/filter/shell切换均覆盖，无新增skip。资源持久卸载和整批接线验收继续。

- 4a共享入口首轮48通过（3.25秒）：实际WriteTool/child、取消后新回合、外部checkpoint优先及本地unavailable、同ID重开/fork、code/both和仅conversation、SDK/ACP默认关闭、ACP原payload与新增指标消费均通过。首轮新增夹具按现有Config/StreamEvent契约修正，无生产绕测；真实CLI进程组随后验证。

- K02基础新增12项通过（1.39秒），涵盖创建文件恢复删除、空文件/空回合、连续及跨回合写、完整预检、未知before、任务/线程归属、外部owner、部分失败补偿和fork。较广组90通过/3失败：实际runtime来源持久字段漏入已定位修复，新system装配夹具已修，旧Jupyter EPERM仍列H07；修后精确复核及journal/取消/历史IO/容量组待完成。
- 4a真实CLI三例首轮2通过/1个现代stdout夹具失败（12.25秒）；按实际PlainOutput转发stdout修夹具后该例通过（5.60秒）。现代both、legacy code的实际文件、JSON和耐久历史及headless默认off均已验证；legacy恢复事实重开仍为runtime来源。新增现代CLI裸rewind实际进程节点test_checkpoint_process.py::test_real_interactive_cli_captures_and_rewinds_files[modern-default]通过（5.14秒）：历史回退但工作区保留after字节，宿主正常发出同ID重开控制信号；恢复组合另由服务专项覆盖。

- 4a集成补充边界：合法SDK模型无model/max_output_tokens时保持原ModelToolContext=None，工具session/turn身份改为独立短作用域绑定；正式§19.1/D38先补，provider参数不变，加入真实无元信息入口与取消释放验证。

- T04资源卸载首轮52通过（3.39秒）；增加实际fsync失败后，压缩E2E/recovery/retention/context contract/storage/kernel兼容七模块232通过（10.96秒）。源文件改变后的旧完整正文仍从原日志或外置存储取得；自动零摘要、手动一次摘要、三种阻断/同次前置门一次、durable失败均有断言。与首轮重叠不累计，独立turn身份helper收尾精确验证中。

- T04固定样本：240行源文件36,000 UTF-8字节，经真实ReadTool得到37,833字节全文；同一ReadingModel的ceil(UTF-8字节/4)估算与固定校准，日志记录before=10,304、after=902、saved=9,402、transformed=1（91.25%本地估算减少，不代表API计费）。占位225字符，指向原SessionLog seq 7；源文件改变后仍能取回原37,833字节，无日志变体沿原ToolResultStorage精确路径恢复。独立工具turn身份及轮询精准组10通过（1.72秒）。
- K02恢复专项29通过（1.90秒）：prepare/commit取消归属、begin清理、外部变化阻止补偿、flush前后故障按durable revision区分、journal收尾失败重开、历史未提交时补偿、完整code组补both/部分组拒绝/后续写入连续性、共享blob保留和捕获限额均覆盖；少量最终提交前复核与历史边界用例收尾中。

- 4a官方快照/架构/预检及CLI、AgentSession、runtime、SDK/API/lifetime旧消费者372通过（27.99秒）。19份golden hash完全不变（18 prompt及footprint）；该定向组不含本轮3c CI的26失败，不等于CI通过。

- K02最终边界与共享Session消费53通过（3.11秒）：prepare后快照损坏仍全量拒绝、同operation重试前复核外部变更、文件提交中历史改变后补偿、manifest失败不伪造工具失败、缺completion不可伪零修改、Windows大小写锁键、重开清理补偿blob后仍可幂等重试。加POSIX sidecar目录fsync和损坏journal诊断后，两新模块37通过（1.98秒）；再补保护恢复证据保留与严格历史事实识别的精确组6通过、21未选（1.55秒），已冻结。

- 4a源码全部冻结，K02实际共享API、manifest/journal/历史事实字段与错误码已同步interfaces§18.4和data-model§4.1，T04实现及消费锚点同步§19.4。

- 主副本无损快进fbab890：42个原dirty/untracked文件均已保全，38个逐字不变；ci.yml、agent.py、test_acp.py只合入已验收的3c增量，唯一进度文档冲突由root合并，7个新文件完整恢复。合入后检查点Session/真实CLI/资源卸载/项目MCP/原NoReplay节点及ACP图像/readiness共53通过（21.11秒）；预检和诊断守卫并行49通过（7.02秒）。无源码、测试或golden修改，两个测试槽均释放，4a再次冻结。

### 5a 开发中记录

- 4a独立提交41bf5f8dc4cc33966de12fcf795e11f5c6b6fd34，parent fbab890，tree 1009b7832736377ae46fa0b7846a65b4accbea8e；42文件3453增/113删，远端树一致，主副本干净。普通CI49037348736已创建，首次jobs为空，不计为测试通过。
- X16任务行、验收及D39已先补；清单按ui.md全文分两部分编写，接口/数据模型源码锚点独立核对，单文件单写。UI工作不实施，实际后台证据与未实测界面分别标注；5b按用户指定通过，不做工作。

- X03第三次全量49032622175已失败：主集10失败、14324通过、1022跳过、4警告、1错误（2084.75秒），退出3；ACP补跑244通过、4跳过（22.97秒）。确证内部错误为诊断插件monitor读取测试对共享time.monotonic的有限序列替身，StopIteration导致pytest内部错误；不能据此把其余10失败都归为同一原因。完整原日志保存在仓库外。暂停X16命令片段作者，先在干净隔离副本修插件与真实子进程回归；其他两份文档继续。
- X16规范冲突裁定：ui§1欢迎框的版本描述服从§4.2具体规则，改为启动只显示名称与工作目录，版本在/status与--version，显式/version兼容入口保留。双Esc仅返回/rewind而无选择器、未知命令文案差异列界面缺口，不伪称一致。
- X16静态契约核对发现general_loop实际请求使用指令投影，但request/header仍读取旧canonical system；data-model要求记录实际送模指令保持，待作者以真实回合复现并修正后再完成本批。
- X03时钟隔离修复已冻结：诊断插件在导入时保存真实monotonic引用，8个观察时间点统一使用；不改产品时钟、不吞异常。新增真正启用插件和两个xdist worker的pass/fail子进程回归，修前2失败（3.09秒），修后原settings_store、诊断及preflight在插件启用下66通过（10.75秒），有限时钟只被测试消费，真实失败退出1。原日志无10项FAILED节点摘要，暂不能确定其身份。修复将独立推送触发第四次基线。
- X03时钟修复已推送 `f07cb2a1a8e05c64d9e0f46e72af6aa513e4aec5`，parent41bf5f8，tree13b814c927facbcf81dbf6702c92dff273bec0c6；仅2文件47增/9删，远端树一致。第四Windows全量49038162581、job150837870850已启动，普通作业按基线标记跳过；主副本5a文档保留，待E01修复后一次无损集成。
- ui§4.8补充条件权限项按可见顺序连续编号，原三项数字为示意；Esc固定拒绝，与approve_rule和会话选项的显隐无关。这里只消除旧文档固定“选项3”与T02可变列表的冲突，不改权限语义或界面代码。
- X16命令核对确认/status响应缺少ui§4.2原已要求的版本，/version与--version正常。按D39与interfaces§10补当前包version数据，不改版本值或界面；runtime在片段冻结后单写隔离cli_commands及消费验证，与memory的请求日志来源修复合成下一普通验收修复提交。
- 4a普通CI49037348736的Ubuntu terminal已通过：1981通过/6跳过（580.42秒）；Windows terminal150835437777在旧诊断插件读取settings测试时钟处内部错误，与X03第三次同一确证缺陷，f07cb2a已修。完整日志已保存，Linux与macOS仍执行；新普通修复提交将验证累计代码，不将旧Windows失败标通过。
- X16输入/显示分片冻结：318个唯一原子ID，覆盖ui§1–4全部子节及17个颜色令牌；142个具体测试节点只读定位存在。标注静态/既有执行/未实测视觉的区别，未知命令文案、U20选择器等保留缺口；未新跑界面或Claude Code。
- X16接口与数据模型目录冻结：548与298个“限定名+行号”锚点、111个源码/测试文件均按AST定位核对；32个ACP扩展分派字符串、26个已知日志事件、23类AgentEvent和10个keyword-only SessionOptions已核对。新增目录项与当前字段保持，静态完整性不当作运行通过。
- /status独立验收修复：真实modern/legacy CLI读取/status、/context、/version、/exit，修前两者精确缺version（2失败，6.55秒）；最小增加当前包version后最终2通过（5.77秒），原context字段、session/workspace/model/权限/工具数、正常退出和零HTTP均有断言。新增用例的legacy退出文案假设已去掉，旧legacy统计/ANSI显示差异另列UI缺口，产品显示代码未改。
- E01日志修前以真实SessionLog复现1失败（1.67秒）：provider收到First项目指令，但持久header仍canonical旧system；新增断言同时覆盖Replacement第二轮、旧日志字节前缀、内存history不变及关闭重开后的两条header，最小来源修复验证中。
- E01修复已冻结：kernel日志header的system改取实际provider_request_messages，只改这一处来源。精确复现修后1通过（1.40秒）；project_services、child投影及request耐久先于provider/flush失败两个节点最终27通过（4.65秒）。覆盖两轮First/Replacement、旧字节前缀与canonical不变、重开一致及child两步热更新；golden和模板不变。和/status共4个源码/测试文件冻结，规定preflight执行中。
- 4a Linux3.12普通主集16944通过/497跳过（694.59秒），ACP247通过/1跳过（10.19秒）；完整日志已保存。它不包含随后f07cb2a时钟和本轮两处小修，累计新普通CI将另行记录。
- 4a原CI49037348736已结束failure，16作业中13成功/1失败/2跳过：Linux3.10主集16941通过/500跳过（779.98秒）、ACP247/1（10.24秒）；macOS terminal1978通过/9跳过（878.16秒）。唯一失败为旧Windows诊断时钟。四个完整主/终端日志已保存，macOS无独立ACP段，不补造计数。
- 收尾预检：默认preflight.sh会调用全量，主会话误认为轻量入口后及时停止，exit130，约5%时中止，无最终测试汇总、ACP未执行；作者已回收全部相关进程。随后只跑公开支持的`preflight.sh --skip-tests`，exit0：121依赖检查、编译、sdist及wheel构建完成。没有修改脚本、版本或CI范围；仅编译构建通过，完整开审门禁等待新普通CI。
- 验收修复独立提交 `714f97271f67b2dbb6e3cdac586a2b5091d3ea3b`，parentf07cb2a，treea6d2e91ca0425922b6e62824655258b2c5fa0af7；4文件164增/15删，远端树一致。新普通CI49039057315已启动，Windows terminal150840878017。主副本正常快进至同SHA，7个5a文档WIP逐字恢复且无冲突，备份保留；没有把文档/构建产物混入修复提交。
- X16另外保留两类边界：legacy的/history仅显示消息数、退出统计/告别语与现代不同，属界面缺口；/git现有首动词白名单后的`--output`等参数是否维持只读，需在阶段二2e整批审查构造验证，本阶段没有把未验证参数组合标为通过。
- X16全文已集成为docs/ui-checklist.md：输入显示318项+会话命令329项，共647个无重复稳定ID；80规范命令+15显式别名、19真实管理子命令均逐项列出。输入部分144个精确测试节点、命令部分53个测试文件及18个关键消费者节点已由作者静态定位；原已执行的测试结果单独索引，无新增物理/Claude实测。
- 两份契约目录最终以714f972为定位基线，846个限定名/行号仍全部存在；本次合入只使两个已引用CLI方法起始行移动2行，已同步。全部5a文档已冻结准备独立提交，正式批次审查尚未开始。
- 5a独立提交 `7daafd1d788d8456b4f65b49cc5e09ab3507fa9d`，parent714f972，treeffea4ace51cf28724298c4660dff1ac4dc2446ed；9份Markdown共1481增/345删，远端树一致。2414个非文档Git条目的mode/type/blob/path与714f972逐项相同；新SHA的push工作流列表为空，明确为未触发、不算CI成功。源码CI49039057315及独立Windows基线继续执行，未被文档推送取消。

## 阶段二：逐批审查与修复

- 阶段一全部批次已提交。714f972的CI49039057315中test(3.12) job150840816533已success：主集16947通过/497跳过（957.16秒），ACP247通过/1跳过（13.51秒）。结合已完成依赖/编译/构建，满足dev-core§1.8的“CI对应作业”开审门禁；`--skip-tests`本身仍不算全量通过。其余矩阵继续采集，本批修复后的完整CI仍须确认通过。
- 每批由未参与实现的审查者一次完整只读审查，整批报告收齐后才修复；P0–P2全部修复，P3逐项裁定。只用测试和CI核验修复，不复审；本批CI确认后才进入下一批。
- 补充批次由全新独立负责人及只读助手进行，固定HEAD7daafd1；先看全部改动、当前契约与消费方，再统一报告，当前尚无结论。范围清点是阶段三规划，不代表提前开展整体审查。
- 714f972新普通CI的已完成平台：Ubuntu terminal1984通过/6跳过（648.18秒），macOS terminal1981通过/9跳过（734.05秒）。两者无独立ACP段；完整日志已保存。Linux3.12/3.10主集及Windows terminal仍执行中，未以部分成功越过开审门禁。
- 随后Linux3.10 job150840816534也success：主集16944通过/500跳过（1075.31秒）、ACP247通过/1跳过（13.27秒），完整日志已保存。普通CI只剩Windows terminal150840878017；其测试步骤仍in_progress，不将较长耗时推测为具体缺陷。
- 补充整轮报告已收齐并落盘：SUP-X01-01错误目录、SUP-X03-01历史ref导入、SUP-X03-02Windows worker输出，共三项P2；三组ACP字段目录与legacy读取说明共两项P3；另有既有SUP-X02-E01记忆提升数据丢失P0。六项全部修复，不把既有P0归为本批引入，不复审。
- 先补E02任务/验收与D40/D41、接口及记忆规格，随后三位作者分别修记忆批准一致性、CI加载/输出及目录文档。提升提交复核核心和候选版本，同目录正常写入口协调，过期计划零写入并明确重新提议；历史baseline诊断由触发SHA外置提供，保留原测试树。普通Windows日志在23:48:03 UTC仍返回BlobNotFound，无虚构输出。
- X03输出修复的实际xdist回归先红后绿：Windows execnet的fd 2=NUL拓扑下阻塞call/teardown两例修前失败（41.63秒），改为capture前保存真实stderr后两例通过（2.98秒）；释放阻塞前已取得worker阶段和栈，故意失败仍exit1。历史ref外置加载及ACP入口验证继续。当前普通Windows公开网页仍显示运行中，日志要求登录；未进入认证或等待人工，继续使用已有连接采集结果。
- 普通Windows job150840878017于23:50:40 UTC结束cancelled（35分钟），此前没有接续源码推送；23:51:32 UTC重取日志仍BlobNotFound，具体取消原因及用例汇总未取得。不能用已修诊断FD问题替代未知停滞原因。第四独立全量仍执行，先收其真实终态再推新基线，避免同并发组自动取消。
- E02首轮：核心追加/同ID候选修改/候选删除的精确回归修前3失败（1.09秒）；新一致性组修后19通过（3.16秒），含真实CLI/ACP批准等待、旧DTO拒绝、无关新增/访问元数据、两个manager、真实第二进程、文件锁超时及已启动I/O的取消收束。原记忆/提升/ACP与最初回归119通过（2.84秒）；组间重叠不累计，busy消费及现有工具/维护边界仍在收尾。
- E02最终冻结：新增busy通知/模型等待快照、旧记忆/维护/提取/工具/ACP与架构共9模块279通过（9.96秒）；初始化索引纳入同事务后3模块50通过（4.06秒）。新一致性22用例无新增平台跳过；Windows/macOS执行由CI补证。三平台接线单独验证2通过（1.42秒），新一致性与ACP两模块44项收集成功（2.17秒），收集不等于执行。
- X03两项审查修复最终冻结：实际启用插件的诊断/有限时钟/预检71通过（17.16秒），明确LF脚本后原主集/ACP三种退出组合3通过（8.10秒）。真实旧4ee9c6d原脚本已越过插件导入，故意失败主探针exit1；ACP原26文件1失败/246通过/1跳过（14.39秒），失败raw-mismatch节点在有/无插件与原两worker的三次精确复跑均通过，不能宣称其根因已修，不修改历史断言。该证据验证历史入口可运行及退出码保留，不冒充历史全量通过。
- 最终契约同步：interfaces/data-model共283处旧行号按冻结源码刷新，当前333个受影响命名锚点有效；ui-checklist的相关事件行及CLI来源未移动，无界面改动。审查报告原固定HEAD证据不改，仅末尾逐项记录六项处理。
- 整批最小集成构建 `bash general_review/ci/preflight.sh --skip-tests` exit0：锁定依赖同步（按原脚本补装31可选库）、compileall与sdist/wheel成功，版本保持1.0.7；测试段明确跳过，未重复功能测试。七个记忆源码/测试前后SHA256一致，相关进程已回收，全部作者冻结。构建不替代后续完整CI。
- 第四基线49038162581/job150837870850于00:06:32 UTC自然结束cancelled，完整日志已保存；末尾99%，无最终测试汇总或ACP命令执行证据。共有15个F、4个E进度标记，但无命名失败列表，不能换算成已定位缺陷，也不能沿用第三轮10项失败。gw0在test_mcp_app_followup.py的test_new_result_shape_is_delivered_without_overwriting_state_and_can_be_selected持续23:21:10→00:05:10（最后2661.06秒），gw1已finished；实际worker栈处于pytest call/asyncio Proactor等待，不是退出清理。
- 收齐旧终态后依次推送 `ae261da56c8d1c9b8991a0ac84a9e876e6f2a81d`（3诊断文件，tree658a767）和 `4b1d194c51b871575e8f1f1a7a11fae64ba56677`（16其余修复/文档，tree3e8c42a），远端树均与冻结树一致。先确认第五独立基线49043900959/job150856521580实际启动，再推普通CI49043976816。主副本正常ff到4b1d194，18个原WIP文件逐字保全且已入提交；备份与stash保留，无冲突。
- D42/B33的CI驱动定位：直接执行上述原测试函数，正常时钟通过；仅给合法观察相同started_at=123.0，0.25秒外层界限稳定捕获最终wait阻塞，新结果在candidates/latest但被旧确认时间的>=比较跳过。日志没有实际观察时间值，不能宣称已直接证明Windows唯一根因。原生产与测试在f07/ae/4b各自blob一致；先补D42和契约，再统一用内部稳定到达次序修相同时间，保留严格旧请求与去重。不追加审查轮次。
- D42源码/测试已冻结：同时间形状流与重选两个回归修前2失败（2.63秒），修后跟进54项与原ACP消费者42项共96通过（50.34秒）。统一稳定order_key，确认/重配置不重编号，严格旧请求与原wire保持；B33移出未修表，证据保留在补充基线§8.2。三平台收集另增真实接线，两个发布边界分别触发替换旧源的新全量和普通CI，避免继续等待已知缺陷来源的完整60分钟。
- D42三平台收集冻结：两模块路径触发/选择守卫2通过（1.26秒），实际96项收集成功（2.02秒），未重复已通过功能组。接口既有锚点582→589，另补5生产/2测试定位，共8个目标命名锚点有效；正式报告只在末尾追加CI修复记录，原6项审查计数保持。全部作者再次冻结，准备源/test+规格的基线提交及独立收集的普通提交。
- D42两次真实改动已依次推送：`874f55326b8ece6f198273a5c1bf442ea1fdc896`（2源码/测试+6规格/证据文档，tree95f1256c），确认第六全量49044763376/job150859411640实际启动后，再推 `687ae42632401465fe6478fbc2d22229c4a1106a`（3个MCP收集文件，tree23f18333），普通CI49044830278已创建。两树与冻结版本一致；主副本正常ff，11个原WIP逐字保全，无冲突。第五49043900959于00:17:04 UTC因接续修复取消，完整日志取得但无最终汇总；不把接续取消混同第四自然终态。旧4b普通终态与日志另补。
- 旧4b普通49043976816也于00:17:51 UTC接续取消，Windows150856842020完整日志已保存，无最终suite汇总。新普通49044830278/source687ae的Linux3.12/3.10主作业为150859646773/150859646927，Windows/Ubuntu/macOS终端为150859701412/150859701415/150859701434；独立全量来源874f553。观察者逐次保存已完成日志，失败按真实命名节点处理，不以早期专项成功代替整批CI。
- SUP-X03-02真实Windows补证：第五ae日志中gw0/gw1均有start，各4次heartbeat/active，共7个call与1个protocol样本；外置模块和Windows路径转换实际加载成功。没有teardown样本，不扩大结论。旧4b普通为顺序pytest，controller即实际观察者，采样最长8.28秒且节点不同，无>120秒持续节点或已命名失败，31%后接续取消；未确定旧普通35分钟取消的原因。只读日志验证不构成复审。

### 当前补充批次累计CI

新普通运行[49046755399](https://github.com/CareyChi/Box-Agent/actions/runs/49046755399)，来源00d2b30；独立Windows全量[49044763376](https://github.com/CareyChi/Box-Agent/actions/runs/49044763376)，来源874f553。下表保留上一普通[49044830278](https://github.com/CareyChi/Box-Agent/actions/runs/49044830278)的实际结果；新普通终态另补，完整日志在仓库外保存。

| 作业 | Job | 状态与结果 |
| --- | --- | --- |
| Linux Python 3.12主集/ACP | 150859646773 | failure；2失败、16985通过、497跳过、3警告，728.89秒；00:30:22 UTC完成，ACP未执行 |
| Linux Python 3.10主集/ACP | 150859646927 | failure；2失败、16982通过、500跳过、2警告，845.92秒；00:32:14 UTC完成，ACP未执行 |
| Ubuntu terminal | 150859701415 | success；2124通过、6跳过、44警告，594.87秒；00:28:16 UTC完成，无独立ACP段 |
| Windows terminal | 150859701412 | cancelled，00:43:42 UTC结束；未发出人工/API取消；00:44:37、00:45:33、00:46:26三次取日志均BlobNotFound，无最终计数或挂点证据，不计通过 |
| macOS terminal | 150859701434 | success；2121通过、9跳过、44警告，809.72秒；00:32:11 UTC完成，无独立ACP段 |
| 其他八个辅助作业 | 各平台ripgrep/render、console、teamwork/local-ci | 均success；日志已保存，构建类无pytest汇总不编造计数 |
| 第六Windows完整主集/ACP | 150859411640 | cancelled，01:22:06 UTC结束，job从00:17:06运行65分钟；公开Annotations确认超过1小时执行上限，日志API反复404，无最终主集/ACP计数 |

- 两版Linux失败均为`test_uv_xdist_heartbeats_are_visible_before_blocked_phase_finishes`的Windows-NUL模拟call/teardown两参数，在20秒界限未收到实际worker阶段。按原outer xdist四worker/loadfile精确复现2失败（42.69秒）；角色与fd探针确认内层controller继承外层`PYTEST_XDIST_WORKER`，被模拟模块误判并把stderr改为NUL，随后真worker也继承NUL。独立子pytest环境清除三项xdist身份变量，生产插件不变；原outer执行下native/NUL四项通过（6.57秒），保留20秒、释放阻塞前实际阶段/栈及故意失败exit1断言。此项为CI测试驱动修复，不追加审查轮次。
- 已先记录D43：按需全量改为普通CI上的附加作业，保留并发组、历史ref、原脚本/时限/失败判定；当前修复按普通推送发布，第六全量继续收齐未知失败，避免为了触发另一个模式制造无实质改动的提交。
- D43实现及测试驱动组合已冻结：ci.yml仅移除changes/test的基线互斥条件并更新输入说明；五场景守卫覆盖普通/标记push、普通/全量手动及PR负例，历史ref与诊断来源、原专项和并发组保留。新增结构守卫在旧工作流5失败（1.28秒），组合后按原outer xdist执行完整diagnostic/preflight为65通过（14.34秒）。不重复产品功能组，准备普通修复提交；当前第六真实Windows结果仍待采集。
- 普通修复已推送`00d2b30d0002b3f8cb42277f4da7a67ba40ade87`，parent687ae426，tree`a561b0249d8f569a1c9f199f9cb31dc3f532a896`；7文件108增/15删，远端树与冻结树一致。主副本及两隔离副本正常ff，七个冻结文件逐字保全，备份保留；发布时工作树clean。新普通49046755399已创建，第六全量发布后仍in_progress，未被取消。
- D43三个文件的文档引用定向核对完成，无现行契约/清单行号需改；正式补充报告中的7da固定证据行号保留。新普通初态pending且jobs为空，旧普通Windows仍运行；尝试寻找取消旧运行的现有能力，当前GitHub连接仅提供读取与重跑，没有取消接口，因此未发取消请求。继续采集自动终态，不以排队或取消代替通过。
- 第三、第四Windows全量在未正常汇总时仅留F/E，失败节点无法恢复；先补D44及X03验收，再派现有诊断作者实现controller即时、有界失败记录。只补既有观察通道，保留测试报告/调度/时限/退出码；当前两条CI不改动，新诊断冻结后随下一次实际修复发布。
- 00:44:31 UTC新普通49046755399已in_progress：Linux3.12/3.10 job150867414418/150867414422，Windows/Ubuntu/macOS terminal job150867481526/150867481540/150867481593，尚无失败终态。旧687 Windows于00:43:42自动结束cancelled，观察者未发取消操作，完整日志正在获取；第六49044763376继续运行。
- 新普通八个辅助作业均已success，完整日志已保存；Windows渲染57通过（29.45秒）、macOS渲染48通过/9跳过（53.88秒）。旧687 Windows最终三次日志请求均BlobNotFound，取证结束；只记录已确认取消，不补造该平台计数或原因。两Linux主集、三终端及第六全量尚无终态。
- D44诊断补强已冻结，只有既有plugin与测试两文件：controller即时输出failed setup/call/teardown的event=failure，原报告、时钟、调度、结果与退出码不变。新增报告回归修前8失败/4通过（1.87秒）；修后完整diagnostic/preflight在原outer xdist四worker/loadfile下80通过（19.06秒）。三种真实先失败后阻塞场景均在20秒内、尚无最终summary时收到准确唯一事件，释放后exit1；node300/worker64/单行summary1000边界及旧FD/有限时钟/历史入口同组通过。等第六全量真实终态收齐后与实际失败修复合并发布，不为此取消原采集。

新普通49046755399/source00d2b30的实际结果如下；不与上面的旧普通运行混合计数。

| 作业 | Job | 状态与结果 |
| --- | --- | --- |
| Linux Python 3.12主集/ACP | 150867414418 | success，00:55:24 UTC完成；主集16992通过/497跳过/4警告（666.40秒），ACP247通过/1跳过（9.96秒） |
| Linux Python 3.10主集/ACP | 150867414422 | success，00:58:30 UTC完成；主集16989通过/500跳过/2警告（849.27秒），ACP247通过/1跳过（10.49秒） |
| Ubuntu terminal | 150867481540 | success，00:55:39 UTC完成；2124通过/6跳过/44警告（681.95秒），无独立ACP段 |
| Windows terminal | 150867481526 | cancelled，01:19:00 UTC结束，job从00:44:00运行35分钟；01:19:55首次日志请求BlobNotFound，无最终计数，取证中 |
| macOS terminal | 150867481593 | success，00:58:28 UTC完成；2121通过/9跳过/44警告（828.29秒），无独立ACP段 |
| 八个辅助作业 | console、三平台ripgrep/render、teamwork/local-ci | 均success，日志已保存 |

- 普通49046755399整体为completed/cancelled；本轮没有接续源码推送或取消请求。Windows的具体取消原因、挂点和最终计数须由日志确定，不能仅凭35分钟时长定性；观察者有界重取日志。第六全量在01:17:56 UTC仍为in_progress且completed_at为空，即使超过配置时长也先保留实际API状态。
- 第六49044763376最终于01:22:06 UTC取消；随后公开job页面Annotations分别确认全量超过1小时、普通terminal超过30分钟的最大执行时间。两种原因由页面直接确认，仍没有具体测试节点、真实observer阶段或最终计数。两个run的artifact均为空；专用日志API多次BlobNotFound，通用GET路径明确不在允许范围，未继续试变体；浏览器页面要求登录，没有输入凭据或等待人工。旧687日志在终态后约38分钟的唯一延迟重取也404，已封存。
- 为解除这一取证阻塞，先记录D45：原Windows测试命令增加55/25分钟受控预算，job保留60/30分钟，输出常规文件落盘并实时转发，超时以124失败并清理拥有的进程树，为ACP/日志留收尾时间。完整原用例、断言、worker和正常退出码保留；这一步不宣称修复未知产品挂点，真实CI将检验新的取证路径。D44与监督器完成后统一发布。
- D45复用既有标准库Windows Job进程归属实现；监督器CLI为`--timeout-seconds N --log-file PATH -- COMMAND...`，与helper一起从触发SHA外置，当前bash脚本用位置参数识别自重执行，避免环境标志串入嵌套测试。失败或取消的测试步骤用always条件尝试上传日志，全量上传位于ACP补跑前，成功/未开始步骤不上传；现有GitHub连接已确认提供artifact ZIP下载能力，可作第二取证通道。代码与真实进程回归、工作流/选择器/历史入口接线分开实施，单文件单作者。
- D44/D45统一冻结：7个源码/工作流/测试文件，既有Windows Job helper未改，从触发SHA外置复制。原outer xdist四worker/loadfile的三个模块组合101通过（19.97秒）；完整汇总已持久，但工具会话中断后独立exit_code字段不可再取，如实未记录，不补造。最后仅加强有限输出capture完整性断言，两个背压节点复核2通过（9.26秒）、工具exit0，生产源码未再改。
- 两个真实背压节点均让父侧不读取stdout PIPE，直接验证监督器进程在8秒界限内以124退出；有限输出capture完整保留65536行、1179648原字节及phase=forwarding/最终124，持续输出不饿死计时。正常消费者另验0/7/23退出码、CJK/空格路径、原始非UTF-8字节和完整大输出；真实子孙的超时/取消/父先退出清理保留无关进程。上述本机进程证据不替代Windows/macOS原生执行，当前未知产品挂点仍待新CI定位。
- 统一修复已推送`9d4968237267d967a2141725248b7a5d20d67955`，parent00d2b30d，tree`c4be000fce61024f551f66c7271b84c18ccf8d93`，11文件896增/29删，远端树与冻结树一致。主副本及两隔离副本正常快进，11文件逐字保全，备份和stash保留；发布后工作树clean。新[CI49053065700](https://github.com/CareyChi/Box-Agent/actions/runs/49053065700)实际in_progress，Linux3.10/3.12为job150886444113/150886444433，第七Windows全量为150886444283；普通矩阵与附加全量同时创建，尚不计通过。

## 阶段二补充批次：D44–D47及Windows取证封存


完整开发、修复与历次 CI 证据已保存在 [dev-plan1-execution-record.md](dev-plan1-execution-record.md)。Windows 各轮基线与具体取证证据另见 [补充基线报告](review/dev-plan1-supplement-baseline.md)。补充批次的正式审查只有 [既有这一轮](review/dev-plan1-supplement-review.md)，后续 CI 修复不增加审查轮次。

- 原第七full的被测执行提交：`9d4968237267d967a2141725248b7a5d20d67955`，parent `00d2b30d0002b3f8cb42277f4da7a67ba40ade87`，tree `c4be000fce61024f551f66c7271b84c18ccf8d93`。
- 进度整理已独立推送`7cda90d2d700ec73316c5e96ca6c9726badda25e`，tree`e4bf4a4fd8db0ce7fe3a9532bb0563fcd93b4d91`，仅两份进度文档。docs/外2417个Git条目的路径、mode、类型与blob均与9d496823一致；新提交两次查询均无push工作流，原CI未被取消。主副本及两隔离副本正常快进，备份保留。
- D44/D45：7个执行/测试文件与4份文档一次推送，11文件896增/29删。所有冻结文件在远端树及本地正常快进后逐字一致，备份保留；未改既有Windows Job helper。
- 最小验证：原outer xdist四worker/loadfile组合101通过（19.97秒）；完整汇总已保存，工具会话中断后的独立exit_code字段未取得，不补造。最后加强capture完整性断言后，仅复核两个背压节点，2通过（9.26秒）、工具exit0。实际进程有界退出、完整原字节、正常0/7/23与真实子孙清理分别有证据。
- 新[CI49053065700](https://github.com/CareyChi/Box-Agent/actions/runs/49053065700)测试同一9d496823提交，同时运行普通矩阵与第七Windows全量。下表为最新已确认事实，未完作业不计通过。

| 作业 | Job | 最新已确认状态 |
| --- | --- | --- |
| Linux Python 3.10主集/ACP | 150886444113 | success，02:07:31 UTC完成；主集17025通过/500跳过/2警告（1074.86秒），ACP247通过/1跳过（13.22秒） |
| Linux Python 3.12主集/ACP | 150886444433 | success，02:05:46 UTC完成；主集17028通过/497跳过/3警告（971.27秒），ACP247通过/1跳过（13.59秒） |
| Windows terminal | 150886489976 | cancelled，02:24:12 UTC完成；公开Annotations确认超过30分钟执行上限；最后API仍将Verify标为in_progress、上传pending，终态日志三次404，无最终计数 |
| Ubuntu terminal | 150886490008 | success，02:00:41 UTC完成；2134通过/6跳过/44警告（667.93秒），无独立ACP段 |
| macOS terminal | 150886489985 | success，02:04:45 UTC完成；2131通过/9跳过/44警告（892.91秒），无独立ACP段 |
| 第七Windows完整主集/ACP | 150886444283 | cancelled，02:53:58 UTC完成；公开Annotations确认超过1小时上限；三次终态日志404，上传pending，无最终计数 |
| 八个辅助作业 | console、三平台ripgrep/render、teamwork/local-ci | 全部success，日志已保存 |

截至02:26:37 UTC，13个成功作业日志已保存，export按条件skipped且不计通过；普通Windows已取消，仅第七full仍运行，artifact为空。02:24:44、02:25:42、02:26:38 UTC三次终态日志返回BlobNotFound，尚无监督start/timeout/exit或具体FAILED/ERROR节点。公开[Annotations](https://github.com/CareyChi/Box-Agent/actions/runs/49053065700/job/150886489976)明确确认超过30分钟最大执行时间；页面日志要求登录，未登录。此前02:17:05 UTC唯一一次在途日志也404；该普通job取证已封存，具体测试或进程挂点仍未知。

D46已先记录：现有Windows测试run步骤增加55/25分钟runner独立计时，普通非Windows的30分钟有效上限保持；覆盖外层uv/Python启动与同步清理。原run正文及内部预算不变，外层可能先于内部124，上传窗口也须扣除job准备与收尾。只补取证执行边界，未确定当前产品或监督器阻塞位置；待最小验证后以普通CI推送，保留仍运行的第七full。

D46实现已冻结：唯一执行文件ci.yml只增加两个属性行；现有触发五场景与上传四态共9项通过（1.75秒），exit0。PyYAML解析及结构校验exit0，移除这两个属性后解析结构相等、删除两行后原字节相等，全部42段run逐字不变。actionlint不可用，未下载或声称通过；没有新增测试或重复产品/101项组合。四份root规格/进度文档与该文件一起普通推送，原6项审查计数不变。

### D46最新普通CI

已推送`447b1e5c9242726f593c5f50e55fab9135256acd`，parent7cda90d2，tree`1b068685cba73354cc435a43fbf2f973861312d2`，5文件27增/5删，其中ci.yml仅新增两行。远端树等于冻结树，主副本及两隔离副本正常快进，5文件逐字保全，备份保留。

新[普通CI49056493168](https://github.com/CareyChi/Box-Agent/actions/runs/49056493168)源447b1e5，最终为cancelled；windows-baseline按普通模式skipped。原第七full49053065700/job150886444283源9d496823也已超时cancelled，其旧workflow没有D46属性，两个来源分开取证。两次运行均未整体通过，成功作业分别记录。

| D46作业 | Job | 最新已确认状态 |
| --- | --- | --- |
| Linux Python 3.10主集与ACP | 150897728992 | success，02:46:31 UTC完成；主集17025通过/500跳过（1058.34秒），ACP247通过/1跳过（13.16秒） |
| Linux Python 3.12主集与ACP | 150897729304 | success，02:43:34 UTC完成；主集17028通过/497跳过（879.28秒），ACP247通过/1跳过（13.27秒） |
| Windows terminal | 150897793494 | cancelled，03:03:32 UTC完成；Annotations确认超过30分钟job上限；三次终态日志404，无artifact、具体节点或最终计数 |
| Ubuntu terminal | 150897793563 | success，02:41:52 UTC完成；2134通过/6跳过（784.66秒），无独立ACP段 |
| macOS terminal | 150897793464 | success，02:42:15 UTC完成；2131通过/9跳过（790.20秒），无独立ACP段 |
| 辅助作业 | 三平台ripgrep/render、console、teamwork/local-ci | success，完整日志已保存；其中Windows render57通过（29.56秒） |

02:47:11 UTC快照：D46的13个成功作业日志全部已保存，新普通仅Windows仍运行，artifact为空。两版Linux主集/ACP、Ubuntu/macOS终端及全部应执行辅助作业均已有本次447b1e5的真实成功证据，Windows尚未通过。

原第七full于02:53:58 UTC结束cancelled，公开[Annotations](https://github.com/CareyChi/Box-Agent/actions/runs/49053065700/job/150886444283)确认超过1小时上限；run49053065700也为cancelled。02:54:40快照artifact为空、日志上传pending；02:54:46首次终态日志BlobNotFound。没有监督start/timeout/exit、失败节点或最终计数，本轮使用9d的旧workflow，尚无D46外层步骤计时。

取证能力边界已核对：当前GitHub连接只有单job日志读取和artifact ZIP下载，没有workflow-run完整日志ZIP的专用工具；被拒绝的通用GET路径不再尝试。浏览器认证指导仅提供让用户选择方式或填入凭据的request接口，没有无需用户介入复用连接器授权的自动登录方式，现有页面未登录。未调用认证request或接管，浏览器活动已关闭；若日志API与artifact都无内容，本环境无法无人值守读取登录墙后的日志。

成功辅助作业包括console13通过（15.46秒）；ripgrep Ubuntu113通过（8.93秒）、Windows106通过/7跳过（17.42秒）、macOS112通过/1跳过（12.54秒）；render Windows57通过（28.08秒）、macOS48通过/9跳过（51.23秒）、Ubuntu48通过/9跳过（11.83秒）。构建作业没有pytest汇总，不编造计数。

上一普通00d2b30的Linux3.12主集16992通过/497跳过、ACP247/1，Linux3.10主集16989/500、ACP247/1，Ubuntu terminal2124/6、macOS2121/9及八辅助均已通过；Windows terminal与第六全量分别超过30/60分钟job上限取消，公开Annotations已确认。专用日志反复404、artifact为空，未取得具体节点或最终Windows计数。D45用55/25分钟命令预算保留原60/30分钟job上限、输出落盘及失败/取消上传，恢复取证；不能把这一机制当作未知产品挂点已经修好。

### H03取证封存与继续执行（D47）

D46 Windows job150897793494于03:03:32 UTC结束cancelled，[公开Annotations](https://github.com/CareyChi/Box-Agent/actions/runs/49056493168/job/150897793494)仅确认超过30m0s的job上限。03:04:05.6819836、03:04:57.5864962、03:05:53.5488749 UTC三次终态日志均404 BlobNotFound，截至03:05:51 artifact仍为空。API仍将测试步骤列为in_progress、上传pending；没有25分钟步骤超时、内部124、监督事件或具体失败节点的可读证据，不推断取消发生在哪一层。原第七full的三次终态日志02:54:46.9406463、02:55:38.6945938、02:56:34.7887528 UTC也均404，两次运行取证封存。

本次用户明确要求无法自行解决的卡点记入遗留事项并继续其他工作。H03已达到该条件：当前授权渠道无可读日志或产物，网页登录需要人工参与。后续继续已有同执行树Linux主集/ACP、Ubuntu/macOS终端和辅助成功证据的后端审查；Windows完整验证继续标为未通过。此处理仅用于本轮H03，不更改§1.8的一般标准、不减少Windows作业或断言、不把未知错误当作环境原因。后续每次真实推送仍观察ci，对可取得的具体失败先修复；若仍为同类无法取证的Windows取消，继续记录，不用盲目重跑阻塞其他已授权工作。

进度检查点已推`868e4529e6ee5d24a8afc7f0a4e95b43584b67d1`，parent447b1e5c、tree`502dfd4ee016603a8f02919f3508488d3aa54460`；只改4份文档（48增/9删）。docs/外2417个条目的路径、mode、类型和blob逐项相同，序列SHA256为`5d9d7737f24f8286087ff9e0a20c2442ad9035ca3a0dc2ace76bbbada89e58ed`。新提交两次push工作流查询均为空，主/两隔离副本正常快进，备份保留；2e固定该HEAD，未把未运行的新CI计作通过。

## 阶段二2e：集中修复与原生CI历史

### 2e修复跟踪

整批只读报告已经完成，以下均按D48先行契约修复，测试和CI验收后记录结果；不追加审查轮次。审查基线868e4529，集中修复已推11086d2c，原生CI验证进行中。

| 问题/接线 | 实施归属 | 状态与验证 | 提交 |
| --- | --- | --- | --- |
| 2E-CLI-01 | CLI命令与实际运行桥接 | 源码及定向完成；98通过/10.52秒、兼容51通过/65.74秒，均exit0；待集成与CI | `11086d2c` |
| 2E-DIR-01 | 目录事务与项目指令发布 | 源码及定向完成；24通过/3.04秒/exit0，含候选失败、取消窗口、实际输入/指令消费及既有增删root；待集成与CI | `11086d2c` |
| 2E-DIR-02 | CLI同ID待发状态交接 | 源码及定向完成；上述98项含附件/重试/队列/草稿交接，51项兼容组含真实PTY/跨ID清空 | `11086d2c` |
| 2E-DIR-03 | CLI最终writer恢复 | 源码及定向完成；上述98项含真实writer恢复及目录失效校验，最终兼容组通过 | `11086d2c` |
| 2E-GIT-01 | 共享只读Git服务与两入口 | 源码及定向完成；20项新回归在旧实现失败，修复后42个Git场景纳入98项通过；最后超时异常转换仅语法检查 | `11086d2c` |
| 2E-UTIL-01 | 剪贴板进程归属与收束 | 源码及定向完成；最终工具/归属组56通过/32 Windows跳过/7.48秒/exit0，含迟到写入/背压/重复取消/成功daemon | `11086d2c` |
| 2E-UTIL-02 | 能力诊断与CLI输入类型接线 | 源码及定向完成；input_mode服务和两CLI接线一致，纳入上述组 | `11086d2c` |
| 2E-UTIL-03 | PowerShell合法解析与编码 | 源码及原生修复完成；ac37295b的PowerShell完整29项随95项快速作业实际通过，完整Windows终端仍待验收 | `11086d2c`、`f835425b`、`ac37295b` |
| D49（验证接线，不增加问题数） | 既有Windows快速作业与选择守卫 | 接线完成；12项预检通过/2.07秒/exit0；源码冻结后真实workflow参数90项仅收集/2.03秒/exit0；原七节点/完整作业/41段其他run保持，ac37295b现有快速作业实际95通过 | `11086d2c` |

最小集成验证已完成：16个既有节点参数展开为17通过（9.77秒、exit0），覆盖架构/适配层、权限与profile隔离、指令编辑/取消、ACP重绑与真实stdio、上下文压缩及原生goal/plan/todo快照；与上述作者组不重复。新增terminal_git复用现有AST依赖检查器，无违规、exit0。最终Windows快速选择为原13项+PowerShell24项+utilities53项，共90项收集，属于收集证据。19个执行/测试文件在验证前后与作者冻结SHA逐项一致，没有新的集成失败，停止本机扩测。

契约位置同步完成：现行规范37个受影响已有锚点均通过唯一qualified symbol对齐，25处行号更新、4个新服务来源引用，未能定位数0。只改interfaces/data-model的位置引用；X16中346处固定41bf5f8/714f972历史引用保留，另追加2e后续记录，未进行5a提前审查。源码与测试均保持作者冻结内容；公开仓库新增文本扫描未命中真实凭据或执行机私有路径。

### 2e发布与新CI

集中修复已普通推送`11086d2cd07cb735fca5367062ee7eade7b5ef63`，parent`868e4529e6ee5d24a8afc7f0a4e95b43584b67d1`，tree`115bab185d0f55d74e27767729a03852204b7542`。共27路径（25改/2增）、1790增/96删，新增terminal_git及本轮报告；4次tree上传仅组装同一个提交。远端parent/tree核对一致，主/两隔离副本正常快进；27文件逐字等于冻结备份，19执行/测试文件与作者及集成清单相同，备份保留。

新[CI49062516713](https://github.com/CareyChi/Box-Agent/actions/runs/49062516713)源11086d2c已核实。baseline按普通条件跳过。Windows console-and-pipes job150917262672于03:39:20 UTC完成failure；完整日志确认原七selector与新增两完整模块均执行，17失败/73通过/1警告（32.30秒、exit1），合计90项。失败节点与trace已保存，不把此前收集结果当作实际通过。

本次CI修复只处理已取得的四组失败：1项既有命令日志断言与编码后传输不一致；9项using解析边界用例遇到动态shell审批或原生模块载入错误，须区分夹具合法性与产品解析；6项实际原生命令/非终止错误的隐式失败被返回0，须保留应为1的语义；1项后台取消找不到登记shell。全部失败保持原验收意图，不能通过跳过、放宽审批或降低清理断言消除。修复由工具组原作者负责，属于同一轮审查后的CI修复，不追加审查。

定向诊断已确认：退出状态六例为产品缺陷，ScriptBlock调用边界丢失内部末尾失败状态，不能仅在外层读取`$?`；后台取消例首次terminate已清理并删除登记，finally重复terminate属于夹具归属错误，需在成功收束后消耗该登记；日志例现有脱敏输出正确，需解码传输载荷后验证原命令，同时保持脱敏和预览断言。using组仍须分别验证原生脚本合法性与调用审批。以上为失败诊断，修复及新Windows执行结果尚未确认。

八份已成功辅助/元数据日志已保存。随后Ubuntu terminal job150917262745于03:50:40 UTC完成failure，1失败/2201通过/25跳过（721.34秒、exit1）；macOS terminal job150917262712为1失败/2198通过/28跳过（738.42秒、exit1）。两份完整日志确认同一节点`test_interactive_cli_delivers_explicit_skill_as_ordinary_reference`失败：预期一次运行实际为0，前置输出提示Skill集合不符。CLI原作者本机同节点复现1失败（2.26秒、exit1），确认原测试只向loaded_skills写对象，没有SKILL.md；新增完整legacy初始化经真实runtime绑定将loader标记force_reload，正常重扫后集合为空。将用原测试已有助手创建真实用户Skill，保留原断言、重载与权限路径，未改生产行为。CLI与Windows工具作者按文件分工并行，最多两个本机测试作者。快速作业使用-q，日志没有完整逐项PASSED名单，不据总数补造通过节点。所有可读具体失败须在进入下一批前修复。

CLI定向修复已完成，仅修改原test_cli_runtime夹具：用真实SKILL.md建立发现来源，并将fake generate_stream与原生(messages,tools)签名对齐；前一修正恢复Skill断言后暴露的签名失败也已保留记录。原断言、生产源码、共享reload/审批和能力上限保持。原节点及无头按需Skill、真实扩展reload、profile/child上限共5通过（2.45秒、exit0），diff检查exit0；测试槽2释放，停止扩测，待合并发布。

Linux3.12 job150917206993于03:53:21 UTC完成failure，主集2失败/17096通过/516跳过（893.20秒、exit1），未取得独立ACP汇总。两个失败分别为已定位的编码日志断言与显式Skill夹具节点，没有新增根因；完整日志和trace已保存，随上述两作者修复合并处理。

工具组CI修复已冻结：只改bash_tool及其日志/编码两个测试文件，按D50使用同一PowerShell进程的独立顶层pipeline，完整原文无改写，保留Host、目录、环境、线程、错误/退出及既有Job；真实一次性审批和直接原生对照都在回归中。最小组54通过/30平台跳过（5.48秒、exit0）：日志mock两变体通过、utilities52通过/1 Windows跳过，PowerShell29项均未在本机执行。原24项保留，新增完整流程三例、宿主环境一例、运行期流式输出一例；现有完整模块选择保持，理论Windows快作业95项，以实际CI为准。两作者已释放测试槽并停止扩测，生产只改共享Shell一个文件，CLI修复仅夹具；四个源码/测试文件和文档统一普通推送。

发布前位置同步只检查本次bash_tool变动：四个现行规范锚点均唯一对应，三处行号更新、一处不变，无未定位；只改interfaces.md，data-model及历史固定引用保持。未启动新的源码审查或补充产品测试。

#### f835425b实际CI与离线续作

CI修复已推`f835425b58e1cbf92fb9c88a5564a98a079bdef1`，parent11086d2c，tree`75dfe5b4f4e266de2a1f3171583d2b0400968e2e`。9文件（4源码/测试、5文档）共283增/77删；远端与冻结一致，主和两隔离副本在环境离线前已正常快进，九文件逐字保全、备份保留。

旧run49062516713已封存：8 success、5 failure、2 skipped、1 cancelled，13份完整作业日志与5份失败trace保存。两Linux主集分别17096通过/516跳过/2失败（3.12，893.20秒）、17093通过/519跳过/2失败（3.10，1101.64秒），均exit1且未取得独立ACP汇总，失败仅为已修的日志断言及显式Skill夹具。Windows terminal150917262730于04:02:56 UTC取消，唯一终态日志请求04:04:26.2346275 UTC返回404，artifact为空；取消原因未证实，不按并发配置或时间推断。旧run不再查询。

新[CI49064178123](https://github.com/CareyChi/Box-Agent/actions/runs/49064178123)已核实精确源f835425b。创建03:57:55 UTC，一度pending且无jobs；API无明确排队原因、pending_deployments为空。04:03:42 UTC已in_progress，未改工作流或请求审批。console job150923958897于04:04:35 UTC failure，实际2失败/93通过（51.08秒、exit1），95项均有结果。5个辅助/元数据作业success，完整日志已保存；baseline/render/export按条件skipped，不计通过。两Linux及三平台terminal当时仍运行，后续结果单独追加。

04:13:36 UTC，f835的Ubuntu terminal job150923958867完成success，完整日志汇总2202通过/30跳过/44警告（599.57秒），无FAILED/ERROR或D44失败事件。日志与metadata已取得并暂存工具会话，因环境offline尚未落盘；其他主矩阵当时仍运行。

两个原生失败都在新增边界：命名块先在未经包装的原生命令输出断言失败；PROFILE字符串相同而AllUsersAllHosts扩展属性丢失。同份对照还显示含方括号cwd退回PSHOME。按D51保留完整PROFILE、使用宿主明确cwd并保持DEVNULL的空外部输入，回归保留退出码、指定目录与process次数对照；这是同一轮审查后的CI修复，未追加审查。

执行环境随后由reconnecting转offline，工具作者的一次在途apply_patch返回exec-server transport closed，无成功写入回执，不能据此判定本地候选已完成。root此前未提交的规格和进度、本地候选状态均保留待恢复核对。远端GitHub/CI仍可用，按D52由固定f835原文制作云端候选并逐字回读，最终普通提交；本机未执行新增验证，以新CI实际结果验收。原始CI日志不上传公共仓库。

f835后续实际结果：Linux3.12 job150923878359于04:15:51 UTC success，主集17098通过/521跳过/4警告（736.84秒），独立ACP247通过/1跳过（10.20秒）；Linux3.10 job150923878541于04:16:29 UTC success，主集17095通过/524跳过/2警告（773.03秒），ACP247通过/1跳过（10.40秒）。macOS terminal150923958913于04:17:16 UTC success，2199通过/33跳过/44警告（799.92秒）。这些完整日志已取得并在工具会话缓存，因offline未落盘；Windows terminal当时仍在途，console的2项失败保持原记录。

后续边界修复已云端普通推送`ac37295b4f95815158d517c82fd142bab2039cfc`，parent f835425b、tree`1f537a42179cf1b416930f67ae2a0dbcb305fb07`。7个修改路径、61增/15删，无新增删除；冻结blob/mode与远端树相同，其余已比较844目录项及其子树SHA保持。无本机pytest/编译或原生执行，未访问或同步本地WIP；候选完成13处唯一替换的逆向原文一致与全文回读核验。H11仍待恢复核对。

新[CI49066034794](https://github.com/CareyChi/Box-Agent/actions/runs/49066034794)已核实精确源ac37295b；04:21:41 UTC为pending、jobs=0、artifact=0，尚无测试结果。旧f835届时仍只有Windows terminal在途，后续取消原因只按实际证据记录。

ac37295b的console-and-pipes job150929879668于04:26:14 UTC success，完整原生日志汇总95通过/1警告（43.05秒），无失败或跳过汇总项。原模块及新增边界均实际执行；完整日志已取得并暂存工具会话，offline未落盘。两Linux与三平台完整terminal仍在途，该快作业不能代替完整Windows验证。

旧f835已封存为9 success、1 failure（console2失败/93通过）、1 cancelled（Windows terminal）、3 skipped；唯一终态日志读取04:26:02.6089931 UTC返回404，artifact为空，取消原因未证实。6份日志先前落盘、4份新成功日志及handoff因offline仅在工具会话缓存；不再查询该旧run。

剩余阶段二的历史归属已另存不可变规划blob989c1c481316c2ecc706913a33831910fbc52d90：3a21、3b85、3c75、4a42、5a9路径，共153去重路径全部在ac树中存在，8个历史提交祖先关系已核对，无未匹配；fbab890排除ci.yml和test_windows_baseline_diagnostics两条归补充批次，其余13归3c。此为元数据规划，不提前开展审查，开审时使用最新已验收源码。

### ac37295b同源矩阵后续实测

同一[CI49066034794](https://github.com/CareyChi/Box-Agent/actions/runs/49066034794)的源码保持`ac37295b4f95815158d517c82fd142bab2039cfc`。随后取得四个作业的实际终态与完整日志：

| 作业 | 真实终态与汇总 |
| --- | --- |
| Ubuntu terminal，150929879682 | 04:35:16 UTC success；2202通过/30跳过/44警告（594.98秒） |
| Linux Python3.12，150929822457 | 04:37:11 UTC success；主集17098通过/521跳过/4警告（711.23秒），独立ACP247通过/1跳过（10.09秒） |
| macOS terminal，150929879662 | 04:39:07 UTC success；2199通过/33跳过/44警告（802.24秒） |
| Linux Python3.10，150929822531 | 04:41:48 UTC success；主集17095通过/524跳过/2警告（981.65秒），独立ACP247通过/1跳过（12.88秒） |

加上此前已记录的Windows快速作业与五个辅助作业，当前合计10 success、3个条件作业skipped。仅Windows terminal完整作业150929879629仍in_progress，Verify从04:25:32 UTC开始；run与完整Windows验证尚未确认通过，3a仍未开始。本轮已取得的完整日志均仅在工具会话store缓存，执行环境offline尚未落盘；H11保持。

### ac37295b的04:58:11.158 UTC快照与D47应用

04:58:11.158 UTC，源`ac37295b4f95815158d517c82fd142bab2039cfc`的[CI49066034794](https://github.com/CareyChi/Box-Agent/actions/runs/49066034794)仍为in_progress。Windows terminal完整作业150929879629仍为in_progress，conclusion=null、completed_at=null；Verify自04:25:32 UTC开始，此时已超过配置30分钟时间点。artifact=[]、终态日志尝试0，原因与最终用例计数未知；达到配置时间点不是取消或超时原因的证据，未虚构终态。

此前记录的10个成功作业均已取得完整日志，另3个条件作业skipped；原生focused95通过属于其中一个成功作业，不能代替完整Windows验证。目前没有已取得的可定位失败。本轮完整日志只在工具会话store缓存，执行环境offline尚未落盘；本机验证与同步缺口保持H11。

root据现行D47/H03执行有界推进：2e八项修复及已取得具体失败的同轮修复完成，Windows完整验证单列尚未验证，下一批3a待开启独立只读审查，不追加2e审查。observer继续原run取证，不停止、不重跑；若后续取得具体失败必须修复。该处置不新建决策号，不改变§1.8一般门禁、CI范围或断言，也不宣称run或Windows通过。

### ac37295b终态取证封存与2e验证边界

05:00:12.938 UTC首次取得终态：精确源`ac37295b4f95815158d517c82fd142bab2039cfc`的run49066034794为completed/cancelled；Windows terminal完整作业150929879629同为completed/cancelled，completed_at为05:00:01 UTC。整次run为10 success、1 cancelled、3个条件作业skipped。具体取消原因未经证实，不记为timeout或推送取消。

Windows完整作业的终态日志取证共三次，实际结果如下：

| 请求时间（UTC） | 结果 |
| --- | --- |
| 05:00:26.0545179 | 404 BlobNotFound |
| 05:01:27.6353737 | 404 BlobNotFound |
| 05:02:29.2979703 | 404 BlobNotFound |

05:02:29.419 UTC复核run/job仍为completed/cancelled，源SHA精确匹配ac37295b，最后artifact=[]。没有取得FAILED/ERROR节点、最终suite计数、退出码或可确认取消原因。此前10个成功作业的完整日志仅在observer会话store，环境offline尚未落盘；原生focused95及各平台实际计数保留前文，不能替代Windows完整验证。

该run现封存，不再查询、停止或重跑。root按既有D47/H03继续3a：2e八项修复及已取得可定位失败的同轮修复完成，Windows完整验证仍单列未验证；3a在本检查点待开启独立审查。之后真实CI取得具体失败必须修复。此为现行D47应用，不新增决策号，不改变一般§1.8、CI范围或断言，不宣称总体CI或Windows完整作业通过；H11继续保留本机验证与同步缺口。

## 阶段二3a：集中修复与真实CI历史

以下完整区段由进度草稿`11e536012a3592c2a000a28942016f5e73f9b805`移入，仅将其首个标题下移一级；正文保持原样。区段中的“当前”“在途”“待新CI”等是各次记录时的状态，最新状态见后续检查点及[当前进度](dev-plan1.md)，不能把旧快照当作最终结论。

### 3a审查与集中修复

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

上一修复源码`5b1a0ab445eebcd9883849fab37c001e084b95dc`的[CI49073869201](https://github.com/CareyChi/Box-Agent/actions/runs/49073869201)已于06:31:18.469 UTC封存：run为completed/cancelled，9 success、4 failure、2 skipped、1 cancelled。最终脱敏元数据`49df3320803ae9c38c9dcd011c1df6fe6ffb2acd`（15397字节）已全文回读；原`5a2aa165f3ddeafcf6bfd9f5247d5f74bfe410e1`保留为在途快照。13份成功/失败日志曾取得，保存的是摘要与取证事实，不承诺raw日志长期可恢复；原始日志不公开，旧run不再查询。

| 作业 | 真实结果与边界 |
| --- | --- |
| Windows focused，150953414661 | success，131通过/1警告，98.93秒；05:56:01 UTC完成 |
| Windows render，150953414675 | success，57通过，29.59秒；05:55:57 UTC完成 |
| Linux Python 3.12，150953341210 | failure，3失败/17138通过/521跳过/3警告，732.64秒，exit1；无已取得的独立ACP汇总 |
| Linux Python 3.10，150953341468 | failure，8失败/17130通过/524跳过/2警告，813.91秒，exit1；无已取得的独立ACP汇总 |
| Ubuntu terminal，150953414688 | failure，3失败/2235通过/30跳过/44警告，759.71秒，exit1 |
| macOS terminal，150953414742 | failure，3失败/2232通过/33跳过/44警告，836.59秒，exit1 |
| Windows terminal，150953414652 | completed/cancelled，06:28:15 UTC结束；终态日志三次404 BlobNotFound，artifact=[]；未取得该作业节点、最终计数、退出码或Annotations，具体取消原因未知 |
| 其余作业 | 其余7作业success；baseline与export两作业skipped，不计通过 |

旧Windows三次终态日志404的server UTC分别为06:28:51.5521563、06:29:44.5015523、06:31:02.8820175；没有据此取得最终测试内容或取消原因。四个已取得失败作业的计数、耗时、8个不同节点及两Linux缺少独立ACP汇总的事实保持，不将整次run的cancelled改写为这些作业通过。

四个失败作业合计17个失败实例，去重为8个节点；这属于原五项审查修复后的实际CI反馈，不是新增8项审查发现，不重新分级或增加审查轮次。

| CI失败组 | 精确FAILED节点 | 当前处理 |
| --- | --- | --- |
| 三个跨平台回调fixture | `tests/test_cli_permission_dialogs.py::test_interactive_turn_end_wires_plan_approval_chooser_and_applies_choice`；`tests/test_cli_runtime_permission_switch.py::test_permission_dialog_accept_all_edits_switches_mode_and_updates_footer`；`tests/test_cli_runtime_permission_switch.py::test_permission_dialog_mode_switch_failure_keeps_mode_and_shows_error` | 旧test double不接`_on_committed`而抛TypeError；两测试文件候选完成，原断言保持，未执行新候选 |
| 3.10的两个取消保存参数 | `tests/test_cli_settings.py::test_cancelled_save_keeps_later_writer_and_cancellation[different-bytes]`；`tests/test_cli_settings.py::test_cancelled_save_keeps_later_writer_and_cancellation[same-bytes]` | 外层取消的直接cause为None；按D54区分服务原对象与解释器Task外层，三测试文件候选完成，待新CI |
| 3.10的三个权限保存参数 | `tests/test_permission_rules_runtime.py::test_cancelled_rule_save_keeps_newer_settings_and_approval_writes[leaf]`；`tests/test_permission_rules_runtime.py::test_cancelled_rule_save_keeps_newer_settings_and_approval_writes[settings]`；`tests/test_permission_rules_runtime.py::test_cancelled_rule_save_keeps_newer_settings_and_approval_writes[both]` | 同一Task交付边界；原取消直接cause、全部可达冲突、后写及task.cancelled保证保持 |

回调fixture交接对象为`5c455c87f67dc6cc7a8276e1a6bbca7e3c49cdf5`：`tests/test_cli_permission_dialogs.py`候选`302f61023efc99f1ca859ad1b6ba0b48f5a34bec`，`tests/test_cli_runtime_permission_switch.py`候选`6d60277bd8bf4b150a39bcd12c7b67359ff61c16`；唯一替换可逆恢复5b原文，全文回读相等，原断言与pytest标记不变。本机未执行；这些对象现已随05864da提交，运行结果待新CI。

实际作业解释器为Python3.10.22与3.12.16。CPython3.10原生Task可新增外层CancelledError并以context连回服务原取消，3.12相应实现可直接转交原对象；这不等于生产代码丢弃诊断。D54先行澄清服务边界与解释器交付边界，接口对象`6fd30c4fa51604e98e57ba05442ec6319adf8a40`及决策对象`dd5c52efa65125445cc91c02e436e98ca097ed00`已全文回读。测试调整范围为`test_cli_settings.py`、`test_permission_rules_runtime.py`、`test_cli_experience_process.py`：捕获服务原对象，严格保留其直接cause断言，并要求首次Task交付沿cause/context完整可达原取消及全部诊断；保留取消状态、后写/版本/快照/receipt/input/次数断言，不skip、不加版本分支、不改产品代码。三份候选已完成，与前两份回调fixture组成最终五文件交接`a2b47a435fa97785912c22c78786ecfe2705dcf7`（12358 ASCII字节），固定5b原文，全部精确替换可逆且全文回读相等。7个既有测试节点、16个源码定义的参数实例只是文本清单，不是collect或通过结果；本机未执行。五测试及四文档已随05864da普通提交；上述7节点/16参数实例仍只是源码清单，不能把既有5b成功作业当作新测试版本通过。

原5b的131项focused及render成功仅属于旧源，四个可定位失败的修复已在05864da提交，须由新源真实CI验证。旧Windows最终取消已封存，原因未知；本次未手动取消或重跑旧CI，不按推送时序推断原因。H03不豁免新取得的可定位失败，本机未验证、未同步，不启动3b正式审查。

同轮CI修复已普通推送[05864da00d69a5a8dd30e0908d099ac55aeb4efe](https://github.com/CareyChi/Box-Agent/commit/05864da00d69a5a8dd30e0908d099ac55aeb4efe)，parent`5b1a0ab445eebcd9883849fab37c001e084b95dc`，tree`a91698480b47629e60398e3dbafdde21ccb1fd39`。GitHub实际190增/39删，9修改/0新增/0删除，恰为五测试及四文档；远端9个blob/mode与冻结一致，CAS expected parent、force:false成功。相关4棵树比较636条目，624条目及其中12个未改子树保持，差异仅9授权文件与3祖先目录；box_agent、.github、general_review及pyproject.toml对象与5b完全一致，产品源码、工作流和版本均未改变。

当前待验收源码为`05864da00d69a5a8dd30e0908d099ac55aeb4efe`，[CI49076366062](https://github.com/CareyChi/Box-Agent/actions/runs/49076366062)已核实精确源并处于in_progress、conclusion=null。在途脱敏元数据`ab4828ef15f4048d49e736ed38a2fc27ea70dd45`记录截至06:31:46.896 UTC的3 success、5 in_progress、4 skipped；这是阶段性快照，不是最终验收。

随后observer取得Ubuntu terminal150962610424的完整成功日志，已核实精确source05864da：06:38:47 UTC完成，2238通过/30跳过/44警告（597.06秒），无FAILED/ERROR或D44 failure。新源当前4 success、4 in_progress、4 conditional skipped；两个Linux主集、macOS与Windows完整terminal仍在途，Python3.10的五项取消cause链回归尚未取得最终确认。

| 新05864da作业 | 最新已确认结果 |
| --- | --- |
| Windows focused，150962610446 | success；131通过/1警告，112.35秒，06:30:50 UTC完成；这是新源实测 |
| changes，150962550142；teamwork/local-ci，150962610476 | success；与focused、Ubuntu terminal合计4个成功作业 |
| Linux3.10，150962550375；Linux3.12，150962550403 | in_progress；尚无本轮主集或独立ACP最终汇总 |
| Ubuntu terminal，150962610424 | success；2238通过/30跳过/44警告（597.06秒），06:38:47 UTC完成；完整日志已取得并核源 |
| macOS terminal，150962610418；Windows terminal，150962610426 | in_progress；尚无这两项本轮完整terminal最终结果 |
| render、ripgrep、export、windows-baseline | 条件skipped，共4个作业，不计通过 |

新源focused及Ubuntu terminal成功不替代两个Linux主集、macOS或Windows完整terminal；旧5b主矩阵结果不计入本次新源。最终CI验收仍待observer终态收据，若取得具体失败则交原作者同轮修复，不复审。本机同步/验证缺口H11保持，本次仅更新两份文档草稿，没有另一次提交。

### 05864da同源CI：06:47:47.297 UTC检查点

当前验收源为`05864da00d69a5a8dd30e0908d099ac55aeb4efe`，tree`a91698480b47629e60398e3dbafdde21ccb1fd39`；[CI49076366062](https://github.com/CareyChi/Box-Agent/actions/runs/49076366062)已核实精确源。observer检查点`a89a2e983cc04a24d6b80358de323620bd58fa45`（8696字符）已全文回读：截至06:47:47.297 UTC，run为in_progress、conclusion=null，7 success、4 conditional skipped、1 Windows完整作业在途，artifact=[]。

| 当前05864da作业/测试段 | 已取得的实际结果 | 作业完成时间（UTC） |
| --- | --- | --- |
| Windows focused，150962610446 | success；131通过/1警告，112.35秒 | 06:30:50 |
| Linux Python3.10主集，150962550375 | success；17138通过/524跳过/2警告，981.06秒 | 06:45:21 |
| 同一Python3.10作业的独立ACP段 | 247通过/1跳过，12.78秒 | 同上 |
| Linux Python3.12主集，150962550403 | success；17141通过/521跳过/4警告，924.62秒 | 06:44:25 |
| 同一Python3.12作业的独立ACP段 | 247通过/1跳过，13.46秒 | 同上 |
| Ubuntu terminal，150962610424 | success；2238通过/30跳过/44警告，597.06秒 | 06:38:47 |
| macOS terminal，150962610418 | success；2235通过/33跳过/44警告，802.85秒 | 06:42:29 |
| changes，150962550142 | success | 06:28:29 |
| teamwork/local-ci，150962610476 | success | 06:29:17 |
| Windows完整terminal，150962610426 | in_progress，conclusion=null、completed_at=null；06:28:32 UTC开始，最终测试结果尚未取得 | 未结束 |
| render、ripgrep、export、windows-baseline | 条件skipped，共4作业，不计通过 | 已跳过 |

两Linux主集与各自独立ACP分别记录，ACP段不另计作业；七个成功作业的完整日志均已取得并核实精确source05864da。旧5b的三个回调fixture错误及Python3.10五个取消cause链失败已在本次同范围实际运行中消除；不将旧源成功结果算作新源证据。Python3.12的四个warning为两项RequestsDependencyWarning依赖支持范围提示、两项tar解包弃用提示；日志未见ResourceWarning、unclosed、never awaited或未处理Task等已检查标记，不因此追加测试。

Windows完整terminal仍未取得最终结果，不能将focused或其他平台成功替代它，也不能将整次CI或本批验收标为通过。observer继续按原run取证；取得可定位失败仍由原作者同轮修复，不复审。原始日志只曾作为临时会话数据取得，脱敏元数据不承诺raw日志长期恢复；本机offline，未执行本机编译、pytest、原生进程或同步，H11保持。D08真实Office冒烟H04与Windows完整验证H03分别保留。


### 05864da终态封存与3a验收处置（D47/H03）

精确源`05864da00d69a5a8dd30e0908d099ac55aeb4efe`、tree`a91698480b47629e60398e3dbafdde21ccb1fd39`的[CI49076366062](https://github.com/CareyChi/Box-Agent/actions/runs/49076366062)已为completed/cancelled。最终脱敏元数据`67b7460e75dcefafca2d50ed2524bd1b11df1e36`（10097字符）于07:06:20.734 UTC封存并全文回读；总计7 success、4 conditional skipped、1 cancelled。前一检查点列出的两Linux主集及各自独立ACP、Ubuntu/macOS terminal、Windows focused与changes/teamwork均为同源05864da真实成功，计数和耗时保持，不混入旧5b结果。

Windows terminal150962610426于06:28:32 UTC开始、07:03:32 UTC结束为cancelled。其三次终态日志取证结果如下：

| 日志响应server UTC | 结果 |
| --- | --- |
| 07:04:13.3323514 | 404 BlobNotFound |
| 07:05:00.8748754 | 404 BlobNotFound |
| 07:06:01.5145086 | 404 BlobNotFound |

最后artifact=[]；未取得该作业FAILED/ERROR节点、最终suite计数、退出码、公开Annotations或可确认取消原因。没有据达到配置时长或推送时序推断原因；Windows完整验证和整次CI未通过。此run已封存，不再查询、停止或重跑。七个成功作业的完整核源日志曾取得，脱敏元数据不承诺raw日志长期恢复，原始日志不公开。

root按既有D47/H03完成3a本轮修复验收处置：原五项正式审查问题已在5b1a0ab修复，后续8个CI失败节点已由05864da在相同范围实际验证通过；Windows完整门禁继续单列未验证。该处置不新建审查轮次或决策号，不改变一般标准、CI范围或断言，不追加盲目诊断；之后取得具体失败仍必须修复。3b一次完整只读审查已启动，固定执行源码05864da、85路径按T02共享40/K01 24/E01 21唯一primary分组，目前尚无问题数；阶段三仍未开始。

H11再次确认：一次只读工作区检查仍在进程创建前失败，没有取得本机路径、HEAD/status或规则文件新证据，没有Git、文件修改或WIP操作，不再重试。本机验证与同步仍未执行，既有本地WIP保留；公开记录不包含本机路径或连接细节。本次仅更新并提交三份进度文档，不改变3b固定的执行源码或公开契约基线。
