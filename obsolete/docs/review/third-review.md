# 第三轮完整审查

Verdict: REQUEST_CHANGES

Reviewed SHA: `c4c9d0e0eb7d4231d5496b97ed083faf41029718`

Preflight: success

TPR: complete

日期：2026-12-10。

**结论：REQUEST_CHANGES。三个分区已完成原版基线至精确 Head 的全部分配差异，共确认 5 项新 P2：终端 3 项、扩展 2 项。前两轮原始触发均已复验关闭，新问题发生在启动事务、Hook 组合及扩展失败阶段；不将不同触发合并计数。整轮报告提交推送前未实施本轮修复。**

## 冻结对象与执行顺序

| 对象 | 固定值 |
| --- | --- |
| 原版基线 | `da029d484c86eb83d5af1f55f372170c4fb7df1c` |
| 第二轮完整报告 | [`8e4992c99332a43e2d6a8f1c8758e345745598dd`](https://github.com/CareyChi/Box-Agent/commit/8e4992c99332a43e2d6a8f1c8758e345745598dd) |
| 已发布第二批修复／本轮 Reviewed Head | [`c4c9d0e0eb7d4231d5496b97ed083faf41029718`](https://github.com/CareyChi/Box-Agent/commit/c4c9d0e0eb7d4231d5496b97ed083faf41029718) |
| 本地对应提交 | `81a6573d50ee64dadcceac8b4e9be1f59f6eacc4` |
| 完整 tree | `84deff51c4bba245e2354542bcb0367714fc2d7c` |
| 产品目录 `box_agent` tree | `ab1731d777bffbb0ef76cbb9eb9fcc05aadd890f` |
| 精确 Head 的完整门禁 | `teamwork/local-ci`，job `149008100723`，success |
| GitHub Actions | [运行 48504874980](https://github.com/CareyChi/Box-Agent/actions/runs/48504874980) |

第二轮完整报告先发布，随后完成整批修复及本地集成、独立安装，再单独推送修复检查点。主会话实际核验上述 Head 的完整 preflight 和四个平台 job 成功后，才分派本轮只读审查。范围包括首次开发、保留的外部输入交接与 CI 修改及两轮修复，没有只审最后一批补丁。

各审查树始终固定在上述 Head；新增探针、日志和分区报告保存在独立验收目录，未改产品、测试和原报告。三份完整报告归档后才汇总本文，待本文提交推送后再分派修复。本文提交形成的新 Head 仍需自己的真实检查结果，不能继承被审 Head 的 success。

## TPR、覆盖与归属

| 项目 | 本轮核查 |
| --- | --- |
| Task | Box 原生运行时、身份与协议保持；主 Agent、上下文、终端、Office 默认登录、模型/effort、MCP/CUA 和扩展按参考目标改善 |
| Proof | 准确 Head 的四阶段 preflight、平台矩阵、同产品树的独立安装、各分区实际测试及原触发/新组合探针分别记录 |
| Risk | 会话持久化、权限来源、凭据身份、插件资源归属及提交/清理边界有直接核查；账号、桌面和平台限制保持明确 |
| Ownership | 终端负责启动及命令组合；共享能力模块保持原生 session/provider 契约；kernel 可选端口不包含终端 Agent 专用策略 |

实际 base→Head 差异为 **64 个路径**，与分区清单集合完全相同，没有遗漏、重复或额外路径：23 个产品文件、19 个测试、16 个文档、2 个 README，另有 `.gitattributes`、workflow、`pyproject.toml`、`uv.lock`。

| 分区 | 路径数 | 完整覆盖 |
| --- | ---: | --- |
| 运行时与会话 | 19 | `agent.py`、`agent_profiles.py`、`context_control.py`、`core.py`、三个 kernel compaction/context 文件、`session_control.py`、`session_history.py`、`skill_runtime.py`；六组对应测试与 architecture/runtime/benchmarks 文档 |
| 终端 | 15 | `cli.py`、`cli_commands.py`、`cli_input.py`、`cli_output.py`、`cli_renderer.py`、`cli_settings.py`；六个新增/修改 CLI 测试文件、CLI 指南和两个 README；另追踪既有 runtime/trace/renderer 测试及实际调用上下文 |
| 兼容、扩展与交付 | 30 | `auth.py`、`config.py`、配置模板、四个 terminal capability 模块；七个对应测试；全部相关开发和既有 review/fixes 文档、依赖/lock、换行属性与 workflow |

三组按 `AGENTS.md` 和仓库审查标准读取完整差异及必要原生调用链。图谱仍是 `1298dc225d95d37499ec754b564c8acf0d31d558` 的旧索引，只用于导航；结论来自冻结源码、运行证据与实际 source audit。三组结束时工作树均干净，差异格式检查通过。交叉 Hook/插件问题按责任入口去重，没有因多组读取同一调用链重复登记。

## 问题索引

| ID | 等级 | 问题 | 与旧问题的关系 |
| --- | --- | --- | --- |
| T3-01 | P2 | 无效 headless 模型选择被拒绝前，已把新 Agent 写入原会话，后续普通恢复继续生效 | TR2-03 的无效 revision 已正确拒绝；TR2-05 的交互原触发已关闭；这是 startup 的持久化顺序 |
| T3-02 | P2 | Hook YAML 保存失败后，未保存 Hook 仍实际改写后续工具结果 | 新 Hook 命令事务边界 |
| T3-03 | P2 | hooks reload 覆盖仍启用插件的 Hook，但插件工具继续执行 | 新配置 Hook 与插件 Hook 组合边界 |
| C3-01 | P2 | Skill 卸载先删除安装副本，再保存 registry；失败后重试失效、重装产生重复记录 | 正常 Skill 卸载/恢复已通过，新增写入失败路径 |
| C3-02 | P2 | 插件 update/uninstall 已提交后，清理异常使重开回执丢失，终端持有已关闭会话 | C2-02 的保存失败原触发已关闭；本项发生在成功提交与 dispose 之后 |

## 终端分区

### T3-01 — P2：无效启动仍持久化新 Agent，污染后续恢复选择

- **最小位置**：`box_agent/cli.py:2530–2547`。启动先调用 `apply_agent_profile`，之后才由 `prepare_model_selection` 校验 model/revision/effort。共享 `agent_profiles.py:559–573` 按正常语义持久化策略与快照；责任在 CLI 调用顺序。
- **复现**：真实 CLI 以 original 和固定 session ID 完成一轮；随后 `--resume ID --agent rejected-startup-agent --model-profile does-not-exist-revision -p must-not-run-invalid-selection`。进程报告 revision unavailable、exit 1；再以不指定 Agent 的普通 `--resume` 执行任务。
- **证据**：失败进程开启正常 API 验证，前后 HTTP 计数差为 0，但原生日志从 16 个事件增至 19 个，metadata 的 Agent 从 original 变为自定义完整快照。新增一个正常 `session/end-seed`、一个 runtime Agent `user/message` 和一个 `cli/metadata`。普通恢复后日志为 29 个事件，实际 provider 请求带有该新指令。累计 HTTP 为 1→1→2；原历史前缀保留，失败任务没有进入消息。
- **准确范围**：自定义快照声明 deep，但已有会话的实际 execution 选择优先，全程仍是 standard；没有观察到 deep 激活、旧历史丢失或 system 替换。初始与最后的成功任务各使用本地 fixture 的一次任务请求，不声称真实远端账号验证。
- **影响**：明确失败、任务尚未开始的启动改变了会话的 Agent 事实，后续普通恢复执行失败命令留下的工作指令。
- **建议**：先完整准备并验证本次启动候选，再提交 Agent、模型、权限与执行策略事实；不要重写原历史，也不要把正常任务已经开始后的错误全部回滚。
- **证据来源与旧项关系**：独立三阶段 startup probe、对应日志快照和 HTTP 计数均实际执行。TR2-03 的拒绝行为与 TR2-05 的交互事务已复验通过，本项另列 headless startup 入口。Pre-existing：否。

### T3-02 — P2：Hook 保存失败仍改变当前工具执行

- **最小位置**：`box_agent/cli_commands.py:924–927`；写入 helper 为同文件 `244–249`。`_hooks` 先改变 session config、`agent._hooks` 和 `plugin_session.resources.hooks`，最后才保存 YAML；该 helper 不在 `terminal_extensions.py`。
- **复现**：在隔离配置目录创建 `config.yaml.tmp` 目录，真实 PTY 执行 `/hooks add review_hook_marker.MarkerHook`，实际文件写入抛出 `IsADirectoryError`。没有 monkeypatch 写入函数或修改产品。
- **证据**：错误返回和后续任务完成时，原 YAML 字节及 hash 相同。错误当刻 HTTP 为 0、Hook 标记不存在；继续任务后原生 `read_file` 读取真实 fixture 文件，provider 工具消息同时含 `NATIVE_READ_AFTER_REJECTED_HOOK_SAVE` 和新 Hook 的 `UNSAVED_HOOK_TRANSFORM_8a92`。任务产生两次本地 HTTP，`on_agent_start` 标记也已写出，终端正常退出。
- **影响**：提示保存失败、磁盘配置保持旧值，但当前会话真实采用未保存 Hook，后续工具输出已经被改变；不是只有内存状态差异。
- **建议**：候选导入验证完成后，持久化成功再更新配置与活动 Hook 集合；回归错误后的实际工具请求，保持 session/resources 一致。
- **证据来源**：真实 PTY、原生 read_file、配置快照和 HTTP 请求记录；属于实际目录写入错误，不与本轮扩展 probe 的单点异常注入混同。Pre-existing：否。

### T3-03 — P2：hooks reload 丢失启用插件贡献的 Hook

- **最小位置**：`box_agent/cli_commands.py:921–926`，输入来自 `902` 行。`configured` 只有 YAML Hook，`load_hooks(configured)` 却替换整个 agent/resource Hook 集合，遗漏 native plugin initializer 的贡献。
- **复现**：真实安装 example.echo 插件，其原生 initializer 同时注册工具与 EchoHook；YAML 不声明额外 Hook。先执行工具任务，再 `/hooks reload`，然后 `/clear` 清掉已完成回合，使下一任务再次调用同一工具。
- **证据**：reload 输出 `Loaded 0 lifecycle hooks`。reload 前发送给 provider 的工具结果为 `1.0.0:before-reload|hook-1.0.0`，之后为 `1.0.0:after-reload`；两次任务各有两次真实 HTTP。registry 字节不变、插件仍 enabled，退出前没有执行 disposer，插件工具仍实际运行。
- **影响**：正常重载命令静默移除仍启用插件的部分行为，插件状态与其活动 Hook 不一致。
- **建议**：区分配置管理的 Hook 与插件贡献，更新前者时保留后者，或按原生资源装配同 ID 重开。add/remove 共用该代码路径，但本轮直接实证的是 reload；后续回归应分别覆盖三种入口。
- **归属与旧项关系**：终端 Hook 组合问题，未与兼容分区的注册表/卸载故障重复编号。Pre-existing：否。

## 兼容与扩展分区

### C3-01 — P2：Skill 卸载保存失败后，安装副本与 registry 分离

- **最小位置**：`box_agent/terminal_extensions.py:481–487`；重装关联路径为 `467–476`。卸载先 `shutil.rmtree(target)`，再保存 registry。
- **复现**：通过真实 `ExtensionRegistry.manage_skill` 安装合法 review-guide。仅在 `terminal_extensions.write_json` 边界注入存储不可用 OSError，执行 uninstall；恢复正常写入后重试、从原 source 重装、再次卸载。
- **证据**：首次错误后 registry 原字节不变、仍有一条安装记录，但安装目录已不存在。原始用户 source 和 SKILL.md 保留。正常写入恢复后，重试因删除不存在的目录而抛 FileNotFoundError；重装追加第二条同名记录；再卸载一次仍剩一条悬空记录，目录不存在。
- **影响**：一次保存失败损坏安装管理状态，标准重试无法收束，重装使重复记录增加。确认删除的是安装副本，不是用户原始 source，也没有声称原始文件不可逆丢失。
- **建议**：协调文件状态与 registry 提交，使失败时能恢复原安装或恢复写入后能干净重试，并防止重装增加重复记录；不要忽略所有删除异常来掩盖不一致。
- **注入及证据边界**：仅替换保存函数，没有修改删除、SkillLoader 或原 registry；探针 exit 0 表示故障按预期复现。正常卸载与旧 R3 恢复路径继续通过，此项为新的失败边界。Pre-existing：否。

### C3-02 — P2：插件提交后的清理异常丢失必要的会话重开回执

- **最小位置**：`box_agent/terminal_extensions.py:364–378`：371 行关闭 session，374 行删除旧目录，377–378 行才返回重开回执；CLI 消费点为 `box_agent/cli_commands.py:956–959`。
- **复现**：真实启用 example.echo v1 插件并完成任务，分别执行 update 到 v2 和 uninstall。仅对精确旧安装路径的 `shutil.rmtree` 注入删除不可用 OSError，其他目录操作正常。
- **证据**：registry 已成功提交，旧 session/runtime 已关闭，旧版 disposer 执行一次；删除旧目录才失败，控制流未返回 restart receipt。CLI 因而不执行同 ID 重开，后续两条普通输入均报 `agent session is closed`，新增 provider 请求为 0。服务层独立 probe 提前报 `session is not available for input`，是相同生命周期状态的不同入口。

| 动作 | 提交后的 registry | 旧 session/runtime | disposer | 旧目录 | 后续两条输入 |
| --- | --- | --- | ---: | --- | --- |
| uninstall | `plugins=[]` | 已关闭 | 1 次 | 保留 | 两次错误，0 次新增请求 |
| update | 仅 v2.0.0，新的安装路径存在 | 已关闭 | 1 次 | 保留 | 两次错误，0 次新增请求 |

- **影响**：动作已经提交，旧目录清理错误却让终端留在失效 session；用户继续输入无法执行任务。
- **建议**：传递“已提交”和清理失败的准确状态，保证关闭后的 session 仍能由 CLI 重开；不能把提交事实当作保存失败回滚，也不能让清理异常永久吞掉重开信号。
- **与 C2-02 的区别**：C2-02 在 registry 保存失败时提前关闭旧会话，该原触发本轮已经通过；C3-02 发生在保存成功与 dispose 之后。两个真实 PTY 故障场景均完成，`2 passed` 表示断言确认了失败行为，不是业务修复通过。此次在 Linux 单点注入删除失败，没有声称制造真实 Windows 文件锁。Pre-existing：否。

## 前两轮原触发的复验

### 第二轮十项

| 旧 ID | 本轮判定 | 直接依据 |
| --- | --- | --- |
| TR2-01 | Closed | clear 前后及同 ID 恢复的 Agent/deep 六项标记全保留；两个 clear 入口的旧用户回合移除、固定 system 相同 |
| TR2-02 | Closed | setup 的写入、banner 和实际请求均为选定模型，相邻未选配置不变；explicit/default/Office sidecar 三组 PTY 通过 |
| TR2-03 | 原触发 Closed；T3-01 另列 | 合法独立 revision 实际切换，未知 revision exit 1 且零请求；四组原生路由包含真正不同的 Anthropic provider |
| TR2-04 | Closed | 原 gpt-5/high→gpt-4o 命令无需 workaround 即完成；支持的继承值保留，不支持值清除，显式非法 effort 仍拒绝 |
| TR2-05 | 交互原触发 Closed；startup 另列 | 实际 native REPL 拒绝后模型/effort、Agent/权限、delegate、controller、消息/日志及文件均保持；成功复合切换和恢复也通过 |
| TR2-06 | Closed | 缺参返回 usage 后仍有 prompt，后续任务实际获得 provider 回答；错误阶段零请求 |
| RR1 | Closed | manual/auto fallback 当轮及物理关闭重开请求都保留 custom/deep；必要策略进入预算和 plan，原 system 不变 |
| RR2 | Closed | 32,042/0.25 与 69,017/0.85 两组在 80,000 硬预算下各一次主请求、零摘要并 END_TURN；真实超限仍阻止请求 |
| C2-01 | Closed | 未改动的合法 catalog probe 实际绑定 office-shared:new，窗口 32,000、有效预算 19,200、保存偏好 40,000、请求 level_5，只有一个选中项；原 key/provider/源文件保留 |
| C2-02 | 保存失败原触发 Closed；C3-02 另列 | registry 不变、原插件 enabled、session/runtime 未关闭，真实 continuation completed；成功提交后的清理错误是新阶段 |

C2-01 的原 singleton level_5 fixture 不满足既有 normalization，澄清保持在 [second-review-fixes.md](second-review-fixes.md)。本轮独立运行合法 level_1+level_5 原 probe，没有更改旧报告或原生规则。

### 首轮十六项

| 旧项 | 本轮判定与边界 |
| --- | --- |
| T1 | 原触发 Closed：CLI/交互配置读写、setup、doctor 均使用选中路径；相邻配置保持 |
| T2 | 原触发 Closed：空闲/运行中的非法 queue、未知 settings、六组 model-null 与 pending 恢复通过；不误取消活动任务 |
| T3 | 原触发 Closed：PTY 只换 revision 后保存实际 effort，恢复请求无旧 high；保存拒绝不改绑定/metadata |
| T4 | 原触发 Closed：项目 full 与保存失败不改变权限/metadata；明确用户 full 下合法项目更新仍可执行 |
| R1 | Closed：purge 后同 ID 返回 resumed=False，新的请求/导出无旧历史；writer、损坏目录及回收占用约束保持 |
| R2 | Closed：真实 stdio MCP v1/v2 在 hybrid→codex 后仍连接、注册并成功调用；v1 direct 与 v2 catalog/search 按各自契约检查 |
| R3 | Closed：已使用 Skill 卸载、物理关闭恢复、rewind 和继续任务通过；原生严格恢复默认保持 |
| C01 | Closed：宿主禁止的 enable/start/probe 保持拒绝，不启动 driver 或改启用偏好 |
| C02 | 原触发及同目录补充条件 Closed：当前共享目录、预算/effort、显式 pin 和复制路由均核对 |
| C03 | Closed：同目录 native key、其他 provider 与显式原 revision 绑定保留 |
| C04 | Closed：MCP/MCP 和 CUA-disable/MCP 两个子进程交错更新保持，持久化锁不包网络 await |
| C05 | Closed：四平台实际安装和验证 rg，搜索断言继续执行 |
| C06 | Closed：五个保护资源 LF、原内容与期望 hash 保留，当前 Windows job 通过 |
| C07 | Closed：HOME/USERPROFILE 同时隔离，当前 auth 聚焦及 Windows job 通过 |
| C08 | Closed：平台等价路径比较与原生 canonicalization 保持，Windows job 通过 |
| C09 | Closed：原生权限 granted/denied fixture 与 macOS job 通过，生产权限逻辑不变 |

这些关闭判断针对原始触发，不把它们延伸为所有相关操作组合都正确；本轮五项正是完整复审新增的独立边界。

## 验证证据

### 准确 Head 的完整 preflight 与平台矩阵

[运行 48504874980](https://github.com/CareyChi/Box-Agent/actions/runs/48504874980) 的全部五个 job 成功。`teamwork/local-ci` 实际执行原脚本，G1.1 锁定依赖、G1.2 编译、G1.3 原生及 ACP 测试、G1.4 wheel/sdist 构建均完成。

| Job | 实际结果 |
| --- | --- |
| `teamwork/local-ci` / `149008100723` | **15,939 passed / 486 skipped / 0 failed，868.32 秒**；独立 ACP **243 passed，12.19 秒**；安装、编译、构建均成功 |
| Linux Python 3.10 / `149008100801` | **997 passed，213.08 秒** |
| Linux Python 3.12 / `149008100894` | **997 passed，174.60 秒**；wheel/sdist 构建成功 |
| macOS Python 3.12 / `149008100284` | **995 passed / 2 skipped，285.76 秒** |
| Windows Python 3.12 / `149008100771` | **970 passed / 27 skipped，168.63 秒** |

macOS 两项跳过要求 sandbox 不可用，而真实 runner 可用，故拒绝条件不适用。Windows 的 27 项为 24 项 POSIX PTY 和 3 项 shebang fixture；不计为 Windows 已执行的交互证据。原生 486 项 skip 保留。该结果不是审查者又跑了一遍全库，也不是另一个 Head 的成功。

### 分区实际执行

| 检查 | 本轮结果 |
| --- | --- |
| 运行时/会话/身份八模块 | **196 passed，11.92 秒** |
| 原生 compaction/commit/replay/plan/budget/retention 七模块 | **83 passed，5.05 秒** |
| 终端九模块，含全部 49 个真实 HTTP/PTY 进程用例 | **280 passed / 0 failed / 0 skipped，306.12 秒** |
| 鉴权/模型/MCP/扩展/真实扩展进程/身份/路径七模块 | **109 passed / 0 failed / 0 skipped，24.08 秒** |
| 插件 update/uninstall 清理失败的新增 PTY probe | **2 passed，9.10 秒**；断言证明两种当前故障，不计为业务验收通过 |

测试显式使用各自冻结源码 PYTHONPATH 和既有锁定环境，未同步修改共享依赖。终端与运行时为保持只读禁用了缓存写入；因此的 cache_dir warning，以及现有多线程 forkpty DeprecationWarning 均保留，没有导致测试失败。这些选择集合与 CI 有重叠，不相加作为一次全仓总数。

各分区的实际文件选择如下；`python` 为既有锁定验证环境，工作目录与 PYTHONPATH 指向该分区冻结树，JUnit/临时目录和 stdout 另写独立验收位置：

```bash
python -m pytest -q --tb=short -p no:cacheprovider \
  tests/test_agent_profiles_cli.py tests/test_context_control.py \
  tests/test_session_control.py tests/test_runtime_integration.py \
  tests/test_agent_run_options.py tests/test_kernel_compatibility.py \
  tests/test_system_prompt_contract.py tests/test_stable_request_prefix.py

python -m pytest -q --tb=short -p no:cacheprovider \
  tests/test_context_engine_contract.py tests/test_compaction_commit.py \
  tests/test_compaction_crash_replay.py tests/test_session_log_compaction_plan.py \
  tests/test_compaction_budget_convergence.py tests/test_context_compaction_retention.py \
  tests/test_compaction_resource_retention.py

python -m pytest -q -p no:cacheprovider \
  tests/test_cli_settings.py tests/test_cli_config.py tests/test_cli_commands.py \
  tests/test_cli_input.py tests/test_cli_runtime.py tests/test_cli_session_trace.py \
  tests/test_cli_output.py tests/test_cli_renderer.py tests/test_cli_experience_process.py

python -m pytest -q --tb=short \
  tests/test_terminal_auth.py tests/test_terminal_models.py tests/test_terminal_mcp.py \
  tests/test_terminal_extensions.py tests/test_terminal_extensions_process.py \
  tests/test_terminal_compatibility.py tests/test_user_paths.py
```

运行时独立复验了五个旧触发，并补充真实会话的 alpha/deep→beta/fast→正常 summary→original/standard→fallback→关闭重开链路。下一次实际请求保留当前撤销说明，没有恢复过期策略；固定 system、原日志前缀与 tool call/result 配对正确。终端完成七个独立/重放探针，包括默认 API 验证开启的三阶段启动、实际 YAML 写入错误后的 read_file、真实插件 Hook reload，以及全部 TR2 原触发。兼容分区重新执行合法 shared catalog 与原保存失败 probe，再验证 Skill 保存失败及插件提交后清理失败。

**探针自身修正与产品结论分开记录。** 运行时最初误要求 v1 存在 v2 catalog，又在多策略重开 probe 中将原生 `session/end-seed` 误当作整个日志应完全相同的违例。两处仅修正本轮 probe 的断言，分别按 v1 direct target 与旧日志前缀/策略事件/真实请求验证，重新执行成功；原失败日志保留。终端旧 unknown-revision probe 的 `requests[-1]` 是前一个 setup 的残留请求，零请求结论依据本轮请求前后计数，未据该旧字段误判。兼容 probe 在编写时修正了服务/PTY 入口的不同异常文案，最终两条入口的失效状态均实际确认。没有为使 probe 通过而修改产品或旧报告。

### 身份、安装与测量边界

运行时直接对照 base、Head 和工作树的五个固定 identity/prompt 文件，字节完全相同；原生 provider serializer 与包身份继续保持。可选端口的原 SDK/ACP 缺省行为、严格 Skill 恢复和持久化契约通过。相对文档链接、142 项 feature-parity 连续编号和 lock 的 package/version 集合亦核查通过。

本轮离线 benchmark 重测仍为 25,604→9,655，摘要输入/输出为 26,561/29；四次后续任务完整交换估算为 102,730 对 65,524，保留 101,932 字节固定前缀及 15/15 要求，`provider_cache_hits=null`。第一次继续因含摘要成本更贵，不能将合成测量当作真实账单或普遍缓存收益，具体口径见 [benchmarks.md](../development/benchmarks.md)。

本次 Head 与冻结构建源 `2f78449` 的产品 tree 相同。兼容审查读取独立验收回执并重新确认 tree 一致：1,342 个产品文件（含 1,009 个 Skill、466 个 Python 文件）在 Git、archive、wheel、sdist、安装目录的路径及字节相同；16 个安装进程、78 包依赖检查、两次本地任务 HTTP 和管理零请求均有原始证据。wheel SHA-256 为 `87ff7d14fa3bf3211387e57ac8e6e9338e1efb54454cfed210c65ed3ff450771`，sdist 为 `4a7106eed8496ca1c16fadf4ca6285c31f3411c1b141dd1b270e454735ac6328`。审查者没有重新构建或安装，具体来源见 [acceptance.md](../development/acceptance.md)。

新增故障探针使用真实 SessionLog、原生 Tool/Hook、隔离配置和本地 HTTP/PTY；没有真实 Office 账号/刷新、付费模型、外部 MCP 服务、物理桌面或已安装 Office 宿主重启验证。安装和 CI 成功不能覆盖本轮已确认的新失败边界。

## 非阻塞建议与后续顺序

无独立 P3。未证实猜想、风格意见或仅因原生行为与偏好不同的事项不计为 finding。

三组完整审阅已结束，先提交推送本报告及进度/验收更新，再统一修复这五项；每个完整修复批次另行提交推送，等待新 Head 的真实完整门禁后，再做下一轮完整审查。仍有未关闭 P2，本轮不晋升 main；最终报告 Head 也必须取得自己的实际成功检查。
