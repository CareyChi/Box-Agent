# 第一轮修复记录

日期：2026-12-10。

本文记录 [第一轮完整审查](first-review.md) 的 16 项问题对应的整批修复、直接证据和验证边界。原报告保持修复前的冻结事实。本文是修复实现与验收记录，不是第二轮审查结论。

16 项修复已集成，产品源码已经冻结；分区回归、Python 3.10 集成、独立 ACP 和安装验收通过。新完整 preflight 由本检查点推送触发，第二轮完整审查尚未开始。

## 发布与源码边界

| 检查点 | 对应值 |
| --- | --- |
| 首次完整开发推送 | [`fbfaf46272a5631c31f3b7951eceec862bd8e720`](https://github.com/CareyChi/Box-Agent/commit/fbfaf46272a5631c31f3b7951eceec862bd8e720) |
| 首轮完整报告推送 | [`b459d4de64233df857a926fbb50535922d2cbf0f`](https://github.com/CareyChi/Box-Agent/commit/b459d4de64233df857a926fbb50535922d2cbf0f) |
| 报告的本地对应提交 | `f925852349d39c4c6e38a0220b4e42ae969e028e` |
| 报告的完整 tree | `2694cba4df7859ff7de7a594c91d689c850ab00b` |
| 本轮修复源码冻结提交 | `f2cb7d3d680c7fa4aab12d7be1078c21bf3a7ce0` |
| 修复源码完整 tree | `2971913c58149fc3ae90c1c67a6e39329c67b091` |
| 修复产品目录 `box_agent` tree | `264102ba1dce20467b764ce2b4ce3dcc93c86fe7` |
| 本轮独立安装 | wheel/sdist 构建、78 个包依赖检查、16 项仓库外进程验收通过 |
| 本轮修复检查点发布 | 本地验收完成；本文随修复批次提交推送，远端 SHA 与实际 CI 结果由下一轮报告记录 |

首轮所有分区审阅结束、完整报告发布后，才开始本批修复。报告发布前收到的远端 `308f2636f6a45983780240937fdfc1e302e10825` 和 `bdb6320b52015f795333fe2916c2bc8388b72c92` 已保留，没有覆盖其 CI/fixture 与输入交接修改。后者的产品变化不在首轮审查冻结 SHA 内，下一轮完整复审会一并覆盖。

## 修复归属

| 范围 | 已集成提交 | 状态 |
| --- | --- | --- |
| T1–T4、R1 CLI 接入 | `47dc319b06199e51913266ce86753caf1622369e`，集成为 `f2cb7d3` | 最终源码与受影响真实进程回归通过 |
| R1–R3 运行时 | `1eaf9151ffeda35cf4fdeac4eae2cfa7a9093636` | 已集成并完成分区回归 |
| R2 v2 已冻结工具目标 | `908976b4f03e3e2229757a39acb88da4541ca9ce` | 已集成并完成分区回归 |
| C02–C03 与模型绑定事务入口 | `829b9ff9b2d94ca981d7dad23ad5b8f00c165e9f` | 已集成并完成分区回归 |
| C01、C04 与动态工具同步调用 | `a489877e6f89beddcb049c01bbd07a037dc56880` | 已集成并完成分区回归 |
| C05–C09 的既有 CI/fixture 修正 | 远端 `308f263`，本地对应 `cbb81ea2fbe2532936d8e3fe55a1c166660f411f` | 已保留；后继 `bdb6320` 的五个 CI job 成功 |
| 原报告单列的完整 preflight 门禁 | `f0ef5adcd00672992e6f33737d507ec1e72fe318` | 工作流已更新；新 Head 实际运行仍待推送 |

## 终端：T1–T4

### T1 — 显式配置选择贯穿管理与诊断

配置路径在早期分派前统一解析，显式 `--config` 高于独立终端绑定与原默认发现。`config` 读写、`setup`、命令行 `doctor` 和交互 `/doctor` 使用同一个有效路径，避免成功改写另一份 provider 配置。

`tests/test_cli_config.py`、`tests/test_cli_commands.py` 与真实 CLI 子进程回归覆盖多份 YAML 共存时的读取与写入隔离。最终 wheel 的仓库外 get/set/reget 探针通过：只修改指定文件，默认与终端绑定文件 hash 不变，管理命令不发模型请求。

### T2 — 普通参数错误留在当前命令，模型继承重置有明确语义

队列删除先校验 1-based 范围，未知设置键在候选构造前返回命令错误。合法的 `model: null` 移除该作用域覆盖，再解析项目、用户、Agent、provider 配置，通过同一会话 ID 重开应用继承结果；不将 `None` 传给模型 ID 接口，也不通过吞掉任意异常维持会话。

`tests/test_cli_commands.py` 与真实进程回归覆盖空闲和运行中的队列错误、未知键后的继续输入、继承模型及同 ID 恢复。最终 null/pending 选择集 7 项通过：只有显式 model-null 重置按新模型能力保留受支持的 session-only effort，或清除不支持的旧值；用户明确传入的不支持 effort 继续报错。

### T3 — 保存实际模型、revision 和 effort，恢复使用同一组合

模型及 provider profile 切换共用原生 `set_model` 的实际 receipt；持久化记录采用生效模型、实际 revision 和重置后的 effort。新增可选 `before_bind` 在原生能力验证后、活动绑定改变前保存最终候选；保存失败时保留原绑定、预算与会话事实。

`tests/test_terminal_models.py` 验证 receipt、effort reset 和保存回调拒绝时不改变活动模型；终端回归覆盖 `/settings`、同名模型不同 provider、关闭恢复及显式 model-null。显式 null 以同一 metadata record 原子记录继承的 model/revision、原 effort 与 pending；启动失败后仍可恢复，成功绑定并完成可选 API 验证后，再以同一 record 写实际设置和 pending=false。该标记不用于忽略显式 CLI effort。

### T4 — 被拒绝或保存失败的设置不改变当前权限

设置入口先校验键、作用域及完整候选，再持久化并激活。项目级 full 在触碰运行时之前拒绝；写入失败同样不改变权限、controller 设置或会话 metadata。原生激活拒绝已保存候选时，`saved_settings` 恢复原设置文件的精确字节。

`tests/test_cli_settings.py`、`tests/test_cli_commands.py` 及真实进程/PTY 回归针对项目 full 拒绝、持久化失败和原生活动切换失败，验证失败前后的文件、权限和会话事实。本修复纠正失败提示与实际状态不一致，不扩大项目设置的授权范围。

## 运行时：R1–R3

### R1 — purge 后可以用同一 ID 创建全新会话

终端创建改用 `SessionService.open_or_create` 协调生命周期槽位。ID 仍在回收区时明确要求先 restore 或 purge；purge 后，只在正常位置和回收位置均仅剩原生 writer-lock 标记时允许新建。保留原锁 inode，持有回收位置锁，再由原生创建获取正常 writer；新日志返回 `resumed=False`。

`tests/test_session_control.py` 的真实文件系统回归验证新历史为空、锁占用拒绝、损坏目录拒绝和原生资源边界。终端真实进程及独立 wheel 安装均已通过 `--session-id` → delete → purge → 同 ID 新任务；安装探针确认第二次请求和导出不包含旧历史，管理命令没有发起 provider 请求。仍在回收的旧会话不会隐式恢复或被覆盖；正常的无日志损坏目录不会因此被当成可复用槽位。

### R2 — Agent 切换使用当前能力集合，撤销后不恢复失效工具

动态 MCP 和原生 CUA 工具先更新完整工具表，再投影当前 Agent 限制。eager MCP 的新增、重连替换、禁用和删除同步隐藏与可见实例；原生 app 工具按类型同步当前全集。受限 Agent 中的新工具继续隐藏，切回允许策略只恢复当前仍存在的能力。

工具名称或实例变化时，v2 同时重建原有 direct 工具映射，避免模型请求继续执行旧冻结目标；没有变化时保留已有映射。deferred MCP 保持原生按需发现，不把远端全集提前装进请求。

`tests/test_agent_profiles_cli.py`、`tests/test_runtime_integration.py` 和 `tests/test_terminal_mcp.py` 验证真实本地 stdio MCP 在 v1/v2 的新增、调用、替换、撤销与 Agent 来回切换。v2 回归按原生流程确认搜索结果已交付，再验证 callable target；原生 app fixture 走真实 `NativeCuaTool` 和 adapter，但不操作实体桌面。无 profile 路径也单独回归。

### R3 — 卸载 Skill 后的 rewind 沿用该会话恢复策略

历史修订验证读取当前 `SkillRuntime.allow_partial_restore`，使终端扩展会话在卸载旧 Skill 后的重新打开、rewind 和继续执行使用同一恢复规则。已经持久化的 Skill 指令、保留回合消息和 tool call/result 仍是历史；不重新授予已卸载能力。

`tests/test_runtime_integration.py` 使用项目 Skill、完成回合、卸载、物理关闭并重开日志、rewind，然后继续执行原生工具，核对保留消息与工具配对。对照用例验证原生、SDK、ACP 默认严格策略仍拒绝缺失必要 Skill，且失败前不写入 revision。本轮没有把任意 Skill 错误降级为可忽略。

## 鉴权、模型与扩展：C01–C04

### C01 — 外部宿主禁用优先于终端 CUA 启用

外部 `BOX_AGENT_CUA_RUNTIME_CONFIG` 明确 `enabled: false` 时，终端 enable、start、probe 返回 `host_allowed: false`，保留宿主禁用和存储偏好，不联系或启动 driver。终端偏好不能覆盖宿主所有权；disable 只清理自身拥有的运行资源。

`tests/test_terminal_mcp.py` 以真实本地 stdio fixture 验证宿主禁用不进入连接路径，并覆盖允许启用、停止和工具撤销。原生 app 的禁用/恢复通过 fake driver 与原生 adapter 验证，不代表系统权限已授予或实体桌面已联调。

### C02 — 共享 Office 能力使用当前目录，显式 revision 保持原选择

共享凭据绑定在选择器和隐式模型匹配中优先使用当前 Office 目录，旧终端导入快照不再覆盖同一路由的新能力。来源内部按创建信息和登记顺序选择当前 revision；显式 revision 仍可选原不可变记录。独立复制登录使用独立凭据与导入能力，不被合并成共享登录。

`tests/test_terminal_models.py` 覆盖目录更新后的实际绑定、上下文预算与 effort，以及显式旧 revision 和独立复制路由。测试使用临时目录和原生模型绑定，没有读取真实 Office 凭据，也不声称远端模型已经接受这些能力声明。

### C03 — Office 与 Box 共用目录时保留原生 provider

同一 registry 路径兼具原生与 Office 角色时，以原生目录语义保留全部合法 provider 及其凭据绑定。只有额外发现的 Office 来源才按小浣熊 endpoint 过滤并重绑共享凭据，避免同路径去重导致自定义 provider 消失。

`tests/test_terminal_models.py` 验证 `BOX_AGENT_HOME` 与 Office 状态目录重合时，自定义 OpenAI provider 的 revision 和原凭据仍可选择。修复不改写 Office 源目录，也不将其他 provider 的凭据复制到共享登录。

### C04 — MCP 与 CUA 配置的跨进程更新不丢失

原生跨进程 writer lock 包住 fresh-read → mutate → atomic-write，MCP 增删、启停和 CUA 用户 disable 记录使用同一文件事务。文件锁在网络连接、就绪探测和 reconcile 的 await 之前释放；进程内 async 锁仍负责本终端连接生命周期顺序。

`tests/test_terminal_mcp.py` 使用两个独立 Python 进程并发写入同一配置，包含 MCP 同时添加与 CUA disable 交错，验证双方成功变更都保留。此测试证明本地持久化事务；另一终端已有连接的实时刷新仍由它自身的生命周期控制，不宣称跨进程共享活动 runtime。

## CI 与平台 fixture：C05–C09

### C05 — 每个平台安装并验证真实 ripgrep

保留远端 CI 修复：Linux 安装 ripgrep、macOS 使用 Homebrew、Windows 使用 Chocolatey 并更新 PATH；各 job 执行 `rg --version`，真实 bounded search 断言继续执行。

后继 `bdb6320` 的四个平台矩阵全部通过，详见下节的独立运行链接。该结果属于 incoming Head；本轮新修复 Head 的 CI 仍需在推送后完成，没有以 mock 搜索或取消断言替代真实依赖。

### C06 — 固定身份文件使用 LF checkout，保留原 hash

保留 `.gitattributes` 对原固定 prompt/identity 文件的 LF 约束，原五个快照期望值不变，文件内容也没有为 Windows 重写。Windows CI 在 `bdb6320` 上通过这些固定字节检查。

它解决 checkout 换行转换导致的假失败，未改变运行时身份或增加运行时 hash 门禁。本轮冻结 wheel 的五个固定身份/提示文件已重新逐字节核对，产物 hash 单独记录在修复验收节。

### C07 — Office 发现 fixture 同时隔离两个 home 变量

Office 文件发现及缺失登录 fixture 同时设置临时 `HOME` 与 `USERPROFILE`。真实 Windows 产品继续按 `%USERPROFILE%` 解析，不为了适配测试改用其他目录。

`tests/test_terminal_auth.py` 在 incoming Windows job 中通过，后续兼容分区也覆盖临时鉴权目录。所有凭据均为合成数据，结果不表示访问或刷新过用户实际账号。

### C08 — 恢复路径使用平台路径等价比较

恢复后的 cwd 断言使用 `Path` 等价比较，保留原生 `normcase(abspath(...))` 持久化行为。合法的 Windows 大小写规范化不再被当成恢复到错误工作区。

`tests/test_cli_commands.py` 的恢复场景在 incoming Windows job 通过；终端修复继续保留该断言。测试没有删除工作区一致性检查或修改已有日志路径。

### C09 — CUA fixture 实现 macOS 权限协议

合成驱动响应原生 `call check_permissions` 的 accessibility/screen-recording JSON，并按平台核对 `os_permissions`；修复回归补充权限被拒绝的分支，生产权限检查保持原样。

incoming macOS job 通过允许路径，`tests/test_terminal_mcp.py` 的修复分区覆盖允许与拒绝结果。fixture 的就绪状态只证明驱动协议和平台分支，不能证明真实屏幕录制权限或实体桌面可用。

## 验证结果与门禁

回归命令、各分区通过数与耗时、集成及安装记录见 [首轮修复验收](../development/acceptance.md#首轮修复验收)。分区结果为兼容 643 项、运行时和原生 ACP 相关 255 项、最新工具曝光 59 项，以及无 profile 路径 3 项。终端九模块完整运行 256 项通过；末次 null-reset 收束后，终端分区重跑八模块 227 项和受影响的 7 项真实进程用例（23 deselected），其余分区进程证据沿用未受影响的完整运行。

最终冻结源码随后完成 Python 3.10 的整个 CI 选择集合：**944 passed / 0 failed / 0 skipped，210.61 秒**，包含全部 30 项真实进程用例，包编译也通过。独立 ACP harness 为 **243 passed / 0 failed / 0 skipped，12.46 秒**。冻结 Git archive 的 wheel/sdist 构建、78 个包依赖检查和 16 项仓库外安装探针全部通过。各次测试集合可能重叠，不相加冒充一次全仓原生运行。

[GitHub Actions 运行 48491128510](https://github.com/CareyChi/Box-Agent/actions/runs/48491128510) 的五个 job 全部成功，但其 SHA 是 `bdb6320b52015f795333fe2916c2bc8388b72c92`，不包含本轮新的产品修复和完整 preflight workflow。它作为所保留外部提交的实际证据单独记录，不作为修复批次通过门禁的结论。

原报告单列的检查缺口由 `f0ef5ad` 修正：native job 以 `teamwork/local-ci` 名称实际执行原 `general_review/ci/preflight.sh`，依次完成锁定依赖安装、编译、原生与 ACP 测试、包构建。报告路径 `docs/review/**` 及 CI 脚本修改触发新的精确 Head 检查，保留各平台实际依赖及 skip 原因。没有伪造外部 status，也没有修改原审查标准、上游监控或原主分支 CI。

## 后续顺序与未验证边界

本批源码已冻结，集成和安装验收完成。下一步提交推送完整修复检查点，由该次推送触发新 preflight；第二轮完整审查涵盖本批修复与保留的外部产品修改，并在完整报告记录该 Head 的真实检查结果。仍按先提交完整报告、再按需整批修复的顺序执行，最终 `main` 晋升等待最后报告 Head 的完整检查成功。

本轮没有使用真实 Office 账号或付费模型，没有操作实体 macOS/Windows 桌面，没有重启已安装 Office 宿主或构建原生可执行分发。源码、fixture、安装、CI 和正式复审分别给出证据，不互相替代。
