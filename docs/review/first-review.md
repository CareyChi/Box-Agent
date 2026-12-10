# 第一轮完整审查

日期：2026-12-10。

**结论：REQUEST_CHANGES。共确认 16 项问题：3 项 P1、13 项 P2。本文记录修复前的冻结版本；本会话的修复批次将在报告推送后开始。**

## 审查对象与流程

| 项目 | 固定值 |
| --- | --- |
| 原版比较基线 | `da029d484c86eb83d5af1f55f372170c4fb7df1c` |
| 已先推送的开发提交 | [`fbfaf46272a5631c31f3b7951eceec862bd8e720`](https://github.com/CareyChi/Box-Agent/commit/fbfaf46272a5631c31f3b7951eceec862bd8e720) |
| 对应本地冻结提交 | `7c809765fcbbc37af3067ce0e2f4e0507871cdba` |
| 两者相同的完整 tree | `b86cefba9f3ae421228ff995571e363a91a34086` |
| 产品目录 tree | `15d30670d32ae75008eb4182b9ba84f21ea526ad` |
| TPR | complete；见 development 下的 plan、decisions、acceptance 和功能对照文档 |
| 外部 `teamwork/local-ci` | missing；本次没有 PR，也没有部署外部审查服务 |
| 实际 GitHub Actions | 原生完整测试成功，四个终端矩阵任务失败；详见下表 |

本轮依据用户明确要求，在完整开发验收和首次推送后开展内部完整审查。三个独立审阅分区都读取了基线至冻结提交的完整相关差异，并以当前源码、真实子进程/PTY、原生 SessionLog 和本地 MCP fixture 核验。旧图谱基线 `1298dc225d95d37499ec754b564c8acf0d31d558` 仅作导航。

审阅期间产品、测试和 Git 源码保持冻结；没有发现一项便修复一项。三份完整审查全部结束，且本轮 CI 结果均已返回后，才汇总本文。本文先独立提交、推送，后续才开始整批修复。外部 preflight 状态缺失没有被写成成功，也没有用 fixture 声称真实账号或实体桌面已验证。

### 报告推送前收到的远端更新

推送前的 expected-SHA 校验发现远端新增 [`308f2636f6a45983780240937fdfc1e302e10825`](https://github.com/CareyChi/Box-Agent/commit/308f2636f6a45983780240937fdfc1e302e10825)，包含 C05–C09 对应的 CI/fixture 修正。该提交不是本轮审阅者产生的；其父提交为上述开发检查点，产品目录 tree 仍相同。主会话保留并集成该提交，将本文接续在它之后，没有强制覆盖远端。本文的源位置、发现和结果仍对应原冻结版本；这条额外提交的修正效果纳入后续验证，不回写成原版本已通过。

再次校验时收到其后继 [`bdb6320b52015f795333fe2916c2bc8388b72c92`](https://github.com/CareyChi/Box-Agent/commit/bdb6320b52015f795333fe2916c2bc8388b72c92)，修改输入交接及 PTY 同步。该提交也并非本会话的开发/审阅代理产生，已完整保留。它改变了产品代码，因此下一轮完整复审必须涵盖这些额外改动；本轮结论仍严格限定于表中已审查的冻结 SHA。

## 覆盖范围

| 分区 | 完整审阅范围 |
| --- | --- |
| 终端 | CLI 分派、命令、输入、渲染、JSON/NDJSON、队列/取消、权限、模型/Agent 设置、会话与扩展命令接入，以及对应测试和指南 |
| 运行时 | Agent profiles、设置优先级、上下文控制、会话生命周期、可选 compaction port、历史投影、Skill 恢复、工具曝光及对应测试/运行时/成本文档 |
| 兼容与扩展 | 默认 Office 登录、配置与鉴权路径、模型/effort 目录、MCP/CUA、插件/Skill 生命周期、依赖/打包、CI、README 和开发文档 |

全部 52 个变更路径均归入上述范围。交叉问题合并记录，未重复计数。各分区结束时均确认源码工作树干净。

## 问题索引

| ID | 等级 | 问题 | 修复归属 |
| --- | --- | --- | --- |
| T1 | P1 | 配置管理忽略显式 `--config`，读写另一份配置 | 终端 |
| T2 | P2 | 普通命令参数错误结束整个交互会话 | 终端 |
| T3 | P2 | 设置入口切换模型 profile 后残留旧 effort 元数据 | 终端 |
| T4 | P2 | 被拒绝的项目 full 设置已改变当前权限 | 终端 |
| R1 | P2 | 回收/永久清理后的 ID 无法经 CLI 重新创建 | 运行时＋终端接入 |
| R2 | P2 | 切换 Agent 丢失后加入的 MCP 工具 | 运行时＋动态工具接入 |
| R3 | P2 | 卸载已使用 Skill 后 rewind 失败 | 运行时 |
| C01 | P1 | CUA enable 覆盖外部宿主明确禁用状态 | 兼容 |
| C02 | P2 | 旧 Office 导入记录覆盖当前共享能力目录 | 模型 |
| C03 | P2 | Office 与原生状态目录重合时丢失自定义 provider | 模型 |
| C04 | P2 | 两个终端并发修改 MCP 配置发生成功写入丢失 | MCP |
| C05 | P1 | 四个终端 CI 环境缺少真实 ripgrep | CI |
| C06 | P2 | Windows checkout 换行转换使固定字节快照失败 | CI／测试 |
| C07 | P2 | Windows Office 发现 fixture 未隔离 USERPROFILE | 测试 |
| C08 | P2 | Windows 会话路径断言忽略原生大小写规范化 | 测试 |
| C09 | P2 | macOS CUA fixture 缺少原生权限检查命令 | 测试 |

以下行号均对应本轮冻结提交。

## 终端问题

### T1 — P1：配置子命令没有使用明确选中的文件

- 位置：`box_agent/cli.py:3540–3559`；旧 helper 在 `1436–1456` 固定选择默认配置，有效路径到 `3612–3614` 才解析。
- 触发：同时存在默认 YAML 和自定义 YAML，执行 `box-agent --config CUSTOM.yaml config --get model --json` 或对应 `--set model VALUE`。
- 实际证据：自定义文件值为 `fixture-model`、默认值为 `default-model`；get 返回后者，set 返回成功并改写默认文件，自定义文件仍保持原值。
- 影响：命令成功地改写了另一套 provider 设置。`setup`、`doctor` 的同类早分派以及交互 `/doctor` 也需要使用同一有效配置路径。
- 修复方向：分派前统一解析路径，并传入现有配置/诊断 helper；补充两份配置的读取、写入隔离测试。
- 新增性：本次新增 `--config` 和独立终端绑定后，旧 helper 没有适配新的选择契约。

### T2 — P2：普通输入错误使交互 CLI 退出

- 位置：`cli_commands.py:710–714`、`550–562`、`391–392`；主循环错误边界 `cli.py:3420–3421`。
- 真实 PTY 复现：空队列输入 `/queue remove 1` 得到 `pop from empty list` 并退出 1；未知设置键得到 `CLISettings.__init__() got an unexpected keyword argument 'unknown'` 并退出 1；`/settings set model null` 通过 nullable 设置校验后，因 `None.strip()` 退出 1。
- 影响：参数错误关闭整个交互环境。运行中队列命令使用同一索引路径，也会进入主循环清理；直接 PTY 证明的是空闲会话退出。
- 修复方向：分别校验 1-based 队列范围、合法设置键和清空模型的语义，使错误限定于当前命令。合法 nullable 操作需要完成重置，不能传给只接受模型 ID 的接口。
- 新增性：本次新增命令路径。不能用笼统吞掉全部程序异常代替参数处理。

### T3 — P2：profile 设置入口遗漏实际 effort 重置

- 位置：`cli_commands.py:395–396`，对照正常 `/model` 的 `535–538`；恢复应用位于 `cli.py:2508–2511`。
- 触发：会话有明确模型和 `effort=high`，再通过 `/settings set model_profile_revision REVISION` 切到同名模型、但无相应 effort 能力的 provider。
- 实际证据：原生 binding 正确清除 effort，运行时值为 null、可选值为空；controller 仍为 `high`，会话仅写入新 revision。按恢复路径再次应用旧值，报 `Effort 'high' is unavailable ... no declared effort controls`。
- 影响：当前状态与真实请求不一致，关闭后无法正常恢复该会话。
- 修复方向：与 `/model` 共用 receipt 同步，保存实际模型、revision 和重置后的 effort；验证切换、关闭、恢复的完整组合。
- 新增性：新增 settings 接入忽略 `set_model()` 的 `effort_reset`。

### T4 — P2：项目设置被拒绝后，当前会话已经获得 full

- 位置：`cli_commands.py:556–562`。
- 触发：默认权限会话执行 `/settings set permission_mode full --project`。
- 真实 PTY 证据：先显示 `Full access can only be saved in user settings`，随后 `/status` 返回 `permission_mode: full`，项目设置文件没有创建。
- 影响：运行时权限及会话 metadata 先改变，持久化校验随后失败。失败提示与实际权限不一致，恢复还可能沿用已写入的 full。此处用户直接输入是可信操作，不将其夸大为项目文件静默提权。
- 修复方向：先验证 scope 和完整待保存设置；保存失败时保持或恢复原权限、设置和会话记录。
- 新增性：新增即时应用和持久化顺序造成。

## 运行时问题

### R1 — P2：生命周期锁槽位阻止相同 ID 重建

- 位置：`session_control.py:173–183`，CLI 使用 `cli.py:2450–2454` 的 `SessionLog.open_or_create`。
- 触发：创建指定 ID，delete，再可选 purge，之后用相同 `--session-id` 建立新任务。
- 实际证据：真实文件系统中 `exists(id, include_deleted=True)` 为 false，调用实际创建入口却抛出 `SessionLogCorrupted: session directory exists without .../session.jsonl`。
- 根因及影响：回收有意保留正常位置 `.writer.lock` 和目录；原生创建入口把这个无日志目录当作损坏。固定 ID 自动化无法重用已清理 ID。现有测试直接调用 `SessionLog.create`，未覆盖 CLI 入口。
- 修复方向：协调终端创建和生命周期槽位，保留 writer 互斥、已有损坏目录保护，不删除持锁 inode、不覆盖其他数据；加入真实 CLI 重建测试。
- 新增性：原生损坏检查已有，新生命周期引入正常无日志锁槽位后未适配。

### R2 — P2：主 Agent 切换覆盖动态加入的工具

- 位置：`agent_profiles.py:428–429, 450–451`。
- 触发：`deferred_loading_enabled=false`，先应用 hybrid，再新增/启用/重连 MCP，最后切到同样不限制工具的 codex。
- 实际证据：真实 FastMCP stdio 的 echo 成功调用。接口 v1 在切换后失去有效 echo 工具；默认 v2 的 registration/catalog 也消失，`tool_search` 从 `matched_count=1` 变为 0。两者服务器状态仍为 connected。
- 根因及影响：`_profile_base_tools` 只在首次复制，后续切换清空活动集合并恢复过期副本。后加入的 CUA 工具也走相同覆盖路径；这里只对其做源码追踪，未声称实体桌面复现。
- 修复方向：让未过滤能力集合与原生新增、替换、禁用、删除同步，再应用 Agent 范围；验证受限策略切回完整策略时也不恢复已失效实例。
- 新增性：新增策略绑定缓存导致。

### R3 — P2：移除历史 Skill 后回退使用了不同恢复规则

- 位置：`session_control.py:347–348`；原生 `session_history.py:112–113` 构造严格 SkillRuntime。
- 触发：安装项目 Skill，使用它完成两轮，卸载，同 ID 恢复后执行 rewind 到相关回合。
- 实际证据：真实 managed session 在接口 v1、v2 均先恢复成功，active skills 为空且历史仍保留；rewind 随后抛出 `SkillDependencyError: Required Skill 'local-guide' is not found`。
- 影响：同一会话的正常恢复与回退规则不同，移除扩展后丧失部分回退能力。
- 修复方向：回退继承该会话明确采用的部分来源恢复策略，同时保持历史文本、工具配对、有效 metadata 校验；不默认放宽其他宿主，不吞掉任意 Skill 错误。
- 新增性：原生严格回退已有，新增终端卸载与部分恢复的组合未协调。

## 鉴权、模型与扩展问题

### C01 — P1：CUA enable 覆盖外部宿主禁用

- 位置：`terminal_mcp.py:243–245, 256–258`。
- 触发：宿主通过 `BOX_AGENT_CUA_RUNTIME_CONFIG` 提供 `mode=external, enabled=false` 及有效 driver/endpoint，再执行终端 enable。
- 实际证据：原生 `create_cua_service()` 初始保持 disabled；新命令执行后返回 success、available、ready，注册 `mcp__computer-use__echo`。探针使用真实本地 stdio fixture，未控制桌面。
- 根因及影响：终端无条件改写 service 和 settings 中的 enabled，激活了宿主明确禁用的外部服务，违背原生所有权边界及本次文档。
- 修复方向：将宿主允许条件与终端偏好分开，两者均允许才能启动；禁用的外部宿主不得进入 driver/MCP 连接路径。
- 新增性：原生服务遵循同一禁用输入，新命令绕过了它。

### C02 — P2：共享 Office 目录更新被旧导入覆盖

- 位置：`terminal_models.py:26, 62–64, 79–85`。
- 触发：默认共享登录导入能力记录后，Office 为同一 profile/model 发布更新。
- 实际证据：Office 从 context 128000 / `level_1` 更新为 32000 / `level_5` 后，选择器和真实 `set_model()` 仍选择旧导入 revision，context 为 128000、token limit 为 96000、effort 仍是 off/level_1。
- 根因及影响：terminal 导入记录永远在实时 Office 源之后覆盖选项，隐式匹配取末项。旧窗口可能让自动压缩预算超过新目录能力。
- 修复方向：一致定义共享源的新鲜度优先级；保留显式不可变 revision 选择和独立复制导入的凭据绑定，避免共享导入旧副本遮住当前目录。测试实际绑定、预算及 effort。
- 新增性：新增来源合并和匹配逻辑。

### C03 — P2：共用 Office 状态目录时隐藏合法自定义 provider

- 位置：`terminal_models.py:26–40`，尤其 36。
- 触发：受支持的 `BOX_AGENT_HOME=<home>/.office-raccoon/agent`，原生和 Office registry 为同一文件，并包含合法非 Raccoon profile。
- 实际证据：同文件的 `custom` OpenAI profile 仍在源目录中，却被 `_profiles()` 过滤；选择器最多显示无 profile 的当前模型占位，无法选择该 provider revision。
- 根因及影响：路径去重后，仅凭路径等于 office_registry 就把原生目录也按外部来源过滤、重绑 Office auth。用户原有自定义 provider 无法正常切换。
- 修复方向：区分原生 registry 角色和额外发现的 Office 来源；同路径仍保留原生合法记录和凭据绑定。
- 新增性：新增终端来源分类；原生 loader 不作这种过滤。

### C04 — P2：独立终端的 MCP 写入互相覆盖

- 位置：`terminal_mcp.py:156–176`；26 行仅有进程内 `asyncio.Lock`。
- 触发：两个终端进程同时为同一用户配置增加不同服务器。
- 实际证据：两个真实 Python 子进程在读后写前同步，分别添加 first/second，均 exit 0 且 success；最终 JSON 只有 second。fixture 禁用网络以单独证明持久化行为。
- 根因及影响：原子替换只防止半份 JSON，不能保护跨进程的读取、修改、写回事务。成功配置会丢失，enable/remove 以及 CUA 写入同一文件也需要一致约束。
- 修复方向：复用原生跨进程 writer lock 包围 fresh-read → mutate → atomic-write；网络 reconcile 不应持有文件锁，保留独立的 async 生命周期串行化。
- 新增性：新增终端配置管理路径。

## CI 与跨平台验证问题

### C05 — P1：终端矩阵没有提供真实 rg

- 位置：`.github/workflows/terminal-experience.yml:61–65`，只有另一 native-suite 在 91–92 行安装 rg。
- 证据：四个真实 OS job 均在 `test_teleport_runs_bounded_native_search_without_agent_calls` 报 `ripgrep is unavailable; install rg or configure BOX_AGENT_RG`。两个 Linux job 其余 872 项全部通过。
- 影响：新增跨平台验证全部失败，Linux 的后续构建步骤也未执行。
- 修复方向：为每个 OS 提供并验证实际 executable，遵循 PATH/BOX_AGENT_RG；不跳过或 mock 搜索断言。
- 新增性：新增 workflow 和真实搜索测试的环境契约不完整。

### C06 — P2：Windows CRLF 转换导致固定字节快照失败

- 位置：`tests/test_terminal_compatibility.py:29–32`，workflow checkout 在 57 行。
- 证据：Windows 五个原身份/prompt 文件的失败 SHA，均精确等于基线 Git LF 字节转为 CRLF 后的 SHA；五个文件在基线到开发版的 Git diff 完全为空。
- 影响：测试把 checkout 的格式转换当作源码身份变化；不是身份文件实际被修改的证据。
- 修复方向：固定验收 checkout 的字节格式，或明确检验 canonical Git bytes 并另验文本加载；保留原基线 hash 和原身份文件。
- 新增性：新增 Windows job 的字节快照契约不完整。

### C07 — P2：Windows Office 发现测试没有隔离 USERPROFILE

- 位置：`tests/test_terminal_auth.py:131–134`。
- 证据：fixture 只设置 HOME，临时 auth 位于 tmp_path；原生 Windows 路径正确使用 USERPROFILE，仍指向 runner 用户目录，结果为空列表。
- 影响：该 fixture 未测试期望的临时 Office 文件。它不能证明真实 Windows 登录发现损坏。
- 修复方向：隔离两个 home 变量及 fixture 需要封闭的发现输入，保留产品的 USERPROFILE 契约。
- 新增性：新增 fixture 缺陷。

### C08 — P2：Windows 路径断言未使用原生规范化

- 位置：`tests/test_cli_commands.py:299`。
- 证据：实际恢复 cwd 为 `c:\users\...`，期望为 `C:\Users\...`；原生 `session_log.py:296` 一直使用 `normcase(abspath(...))`。
- 影响：成功恢复同一路径之后，新的字符串断言错误失败。
- 修复方向：使用原生 canonical path 或等价路径比较，不改变持久化行为。
- 新增性：新增断言；规范化是原版行为。

### C09 — P2：macOS CUA fixture 缺少权限检查响应

- 位置：`tests/test_terminal_mcp.py:30–43`；原生 `plugins/cua/driver.py:62–72` 的 Darwin 分支。
- 证据：fixture 仅处理 status，其余调用进入 MCP stdio；Darwin 要求 `call check_permissions` 的 accessibility/screen-recording JSON。真实 macOS job 不就绪；有界本地 Darwin 分支复现同样得到 JSONDecodeError。
- 影响：fixture 无法证明原生就绪合约，即使生产代码正确拒绝就绪。
- 修复方向：补齐合成驱动的权限 JSON 命令及拒绝场景，保留生产环境权限检查。
- 新增性：新增平台 fixture 不完整；没有请求真实桌面权限。

## 本轮验证证据

### 已发布开发检查点的 GitHub Actions

[运行 48488668248](https://github.com/CareyChi/Box-Agent/actions/runs/48488668248) 对应本轮远端 SHA。

| Job | 实际结果 |
| --- | --- |
| native-suite / 148953833130 | **15,815 passed / 486 skipped，0 failed，604.77 秒**；独立 ACP **243 passed，8.67 秒** |
| Linux Python 3.10 / 148953833357 | 1 failed / 872 passed |
| Linux Python 3.12 / 148953833662 | 1 failed / 872 passed |
| macOS / 148953833393 | 2 failed / 871 passed |
| Windows / 148953833521 | 8 failed / 857 passed / 8 skipped |

原生完整套件在正常 GitHub runner 通过；它与本地环境跳过数量不同，不能把两次覆盖简单等同。日志确认 ipykernel/Jupyter/python-pptx 已安装，实际执行了原生 Jupyter 子进程用例。四矩阵失败已全部对应 C05–C09，没有通过替换原生固定 hash 或取消真实测试消除错误。

### 本地与直接复现

- 复用开发验收：完整测试 15,814 passed / 460 skipped / 27 个原版同名环境失败；Python 3.10 聚焦 873 passed；ACP 243 passed；固定源码 wheel/sdist 构建、独立非 editable 安装及仓库外 HTTP/SSE 探针通过。完整命令与产物 hash 见 [acceptance.md](../development/acceptance.md)。
- 运行时 reviewer 额外执行 profiles/settings/context/session/integration/host-options/kernel 七组聚焦测试，**140 passed，3.73 秒**；三条操作组合探针仍准确复现 R1–R3，说明现有通过测试没有覆盖这些组合。
- 终端 reviewer 用真实 CLI 子进程及 PTY 复现 T1、T2、T4，用原生 AgentSession/model binding 复现 T3。
- 兼容 reviewer 用本地 stdio 驱动和实际模型绑定验证 C01–C03，用两个独立进程验证 C04；逐一读取四矩阵日志并复现 CRLF hash 与 Darwin fixture 问题。
- 基线差异检查通过；原生固定 prompts、session prompts、client identity、provider 请求构造器、包身份没有变化；uv.lock 的 package/version 集合不变；文档相对链接与 142 行唯一功能索引通过核对。

临时复现脚本与完整日志留在审查工作区，不作为产品文件提交。以上每项均给出了可重复的输入/操作序列、观察结果和源位置；统一修复将把必要回归保存在正式测试中。

## 门禁处理与后续顺序

当前 workflow 的 native-suite 只运行 test.sh，未提供标准所要求的完整 compile/test/build preflight，也不因 `docs/review/**` 推送而检查新的报告 Head。此项单独作为门禁缺口记录，不重复计为产品 bug。

统一修复批次将使 GitHub job 实际执行 `general_review/ci/preflight.sh`，提供真实的 `teamwork/local-ci` 检查，并包含报告提交的触发路径。最终 main 晋升需要最后报告 Head 的真实检查通过；不伪造 commit status，不修改现有审查规范。

执行顺序：本文完整审查记录提交推送 → 各独占工作树整批修复 → 集成回归及修复记录 → 修复检查点提交推送 → 对新版本完整复审。未确认的初步猜想和纯风格意见没有列为已证实问题。

## 验证边界

本轮没有使用真实 Office 账号或付费模型，没有控制实体桌面、重启已安装 Office 宿主或构建原生可执行分发。GitHub Windows/macOS job 为真实平台执行，但当前仍失败；fixture 只证明相应协议/平台条件。后续报告继续分别记录源码、构建、安装、探针及真实设备边界。
