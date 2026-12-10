# 第四轮审查修复记录

第四轮完整报告已发布为 [`eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e`](https://github.com/CareyChi/Box-Agent/commit/eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e)，parent 为 `5d260c9b9d453919ebd0e7fc88e55882aae5fc37`，本地对应 `755bfd1292395eba8f9b1a154aa010271186427e`，完整 tree 为 `fe282585330e6b73cb7d1bf98593dee520053b92`。本批四项修复在完整报告推送并核验远端 ref 后开始；原 [fourth-review.md](fourth-review.md) 保留原始结论。

终端负责 R4-01/T4-01，扩展负责 C4-01，文档负责 D4-01；各自独占文件，公共交接契约由主会话协调。两组代码已统一冻结为 `c7c323f78303d7da4b3f83602cc7ab174f135eaa`，完整 tree `c8bddba5da72257989ddd7454b747b268b436737`，产品 tree `538286ae5dd7750863265a8ee699372f387cad86`。最低 Python 版本整合、新构建、非 editable 安装和仓库外进程验收均已完成；本记录区分各自实际证据，不代替下一轮独立审查。

## 问题与修复映射

| ID | 原问题 | 本批状态 |
| --- | --- | --- |
| R4-01 | 初次 eager MCP 只更新活动工具，后续 Agent 切换从旧基表丢失工具 | 已实现；真实 CLI/HTTP/stdio、无 profile、原动态管理回归及统一 Python 3.10 通过 |
| T4-01 | 同 ID 重开遗失已接受队列与待发附件 | 已实现；真实队列/草稿/附件/retry、目标边界及统一 Python 3.10 通过 |
| C4-01 | registry 已提交后 native disposer 普通异常阻断关闭及重开回执 | 已实现；服务、原触发真实 PTY 后续任务及统一 Python 3.10 通过 |
| D4-01 | 文档误称 ACP 默认严格恢复 | 当前 runtime 文档已按既有装配修正，源代码和历史报告未改；证据见下文 |

## R4-01：初始 MCP 同步当前完整目录

终端提交 `bf3c175a650115cce792d7c231d2fe3db2fb9d3c` 已集成为本批冻结提交 `c7c323f78303d7da4b3f83602cc7ab174f135eaa`，把三个 CLI 加载入口接到 `_complete_cli_mcp_loading`：有初始任务时完成 await，eager 模式读取 loader 的当前完整工具集，再使用既有 `sync_profile_mcp_tools` 同步 profile 基表和当前投影。无 profile 的原路径沿用公开接口的原生 fallback，deferred 模式继续使用 catalog。

后续回合 `mcp_task=None` 直接无操作，不把“没有新的后台加载结果”当成“撤销全部 MCP”。完整集合真正为空时仍保留同步接口的撤销语义。对应 D33，公开契约见 [runtime.md](../development/runtime.md)。

新回归直接运行生产 CLI/HTTP/stdio，不复制旧 probe 内的旧注册语句。六个 PTY 场景分别为 v1/v2 eager、v1/v2 deferred、v1/v2 初始受限后切 codex：前四组在 before-switch、after-switch、following-turn 三次真实服务调用均成功；受限两组首轮不调用 MCP，切换后两个回合各成功一次。另有 v1/v2 两个无头入口，以及两个无 profile 的真实 `AgentSession`/stdio 场景。十项新检查与原 `terminal_mcp` 的 23 项动态管理回归共同通过 **33 项，48.41 秒**，保留过滤、禁用/删除、重连和跨进程语义。

## T4-01：同一逻辑会话交接尚未消费的输入

同一终端提交采用进程内 `PendingTerminalState`，绑定来源 SessionLog ID 与解析后的 workspace。同 ID/workspace 重开，包括更换配置来源，交接 FIFO 队列、原始附件路径、草稿、last_prompt 和 last_attachments。交接前收口正在读 stdin 的 task：已提交内容只入队一次，未提交内容保留为草稿；新 controller 采用输入时仍经过 `prepare_input` 和原生校验。

明确 new/fork、恢复另一 ID 或跨 workspace 时清除旧目标暂存，并显示队列/附件数量及 draft/retry 清理提示。不会将暂存输入伪造为已完成历史，也不复制 writer。对应 D32，使用行为见 [CLI_GUIDE.md](../CLI_GUIDE.md)。

`test_cli_reopen_state.py` 九项包括六个真实 PTY 和三个目标作用域检查。Hook reload/add/remove 三组都实际完成原任务、已接受的第二/第三条任务、续写提交的草稿及最后插件工具任务，顺序和次数精确；每组七次 HTTP、两个原生实例各打开/关闭一次，实际结果分别保持 plugin Hook 和该配置下的 configured Hook。附件重开后列表仍在；删除原文件后 retry 按当前路径校验拒绝、零额外请求，重建文件后 retry 成功。custom/deep、auto=false、threshold=.77、budget=20,000、原 system 和历史保持。

真实 new/workspace 场景验证清空提示及资源不跨目标；通用 ID/workspace 判断由三个作用域检查覆盖，未冒称每个 fork/resume 命令另运行独立 PTY。现有 setup 三条路径另核对更换配置文件后待发附件仍被保留。pipe-input 测试覆盖输入已提交与 prompt 清理同时发生的交界。

### 终端作者执行记录

三个不重叠的 Python 3.12.16 选择集合计 **111 个不同用例通过**：输入/命令/重开三模块 61 项（37.79 秒），MCP 两模块 33 项（48.41 秒），相关真实进程选择集 17 项（83.69 秒），均无 failures/errors/skips。Python 3.10.22 另复验其中五项（4.30 秒），不把它加为五个新的独立用例。

所有命令 cwd 与 PYTHONPATH 为 `/workspace/scratch/d4bbcf5abbcf/box-repair-fourth-terminal`。解释器 3.12.16 为 `/workspace/scratch/d4bbcf5abbcf/box-validation-venv/bin/python`，3.10.22 为 `/workspace/scratch/d4bbcf5abbcf/box-python310/bin/python`。以下列出实际 pytest 选择；每组还传独立 `--basetemp` 与 `--junitxml`，完整参数在 `repair-fourth-terminal/evidence-manifest.json`，最终原输出为 input-final.log、mcp-final.log、cli-related.log 和 py310.log。

```text
Python 3.12.16:
  -m pytest -q tests/test_cli_input.py tests/test_cli_commands.py tests/test_cli_reopen_state.py
  -m pytest -q tests/test_terminal_startup_mcp.py tests/test_terminal_mcp.py -x
  -m pytest -q tests/test_cli_experience_process.py -k 'interactive_setup or hook or invalid_queue or picker_stream_queue or permission_picker or null_model_reset or workspace_switch or plugin_package or project_skill'
Python 3.10.22:
  -m pytest -q tests/test_cli_input.py tests/test_terminal_startup_mcp.py -k 'reopen or startup_sync_without'
```

初次新测试的错误前提保留原日志：input-first.log 为 55 passed/6 failed，错误计入了 runtime 日期/策略消息，并要求未被发现的 v2 plan_write，随后按 `Message.source` 与可用原生 read_file 事件闸修正；mcp-first.log 的 adapter 错选日期消息，且默认 hosted bootstrap 用合成 fixture 凭据得到 401，之后明确禁用该 fixture 的 hosted-search/web-extract，最终请求均走本地协议；mcp-second.log 为 8 passed/1 failed，无 profile fixture 的 workspace 超出其 BOX_AGENT_HOME，调整合法路径后完成终态复跑。这些是新 fixture/断言的前提修正，没有改旧审查 probe、缩小生产校验或把初次失败算作产品通过。

提交前只移除一个未使用测试 import 和多余空行，行为代码与测试断言没有在最终运行后变更。旧三份 probe SHA、最终八个文件 SHA-256、每场景实际 JSON 与日志都保留在上述 manifest。此作者验收达到源码和真实进程边界，尚不等于安装包、真实 Office、付费 API、物理桌面或完整 CI。

## C4-01：已提交后完成原生关闭并返回真实状态

扩展提交 `792eebd6b071f8ef328d00f318c3a0f55af5362d` 已集成为 `7dc97c6e51e62c0ecfe4fdcf2c5c28e7734b0ce3`，实现服务层对普通 `PluginCleanupError` 的精确处理。嵌套聚合递归确认只包含普通 `Exception`，然后记录 session_close 或 runtime_close 阶段诊断，再调用同阶段 native close 一次完成剩余 bookkeeping；重试异常继续传播，取消、包含取消的聚合、其他 BaseException 和未聚合异常不被吞掉。原生 Host 保持 disposer 一次，host 继续负责原 SessionLog writer。

顶层 receipt 保留 `committed/restart_required/session_closed/effective/cleanup_errors`，`session_closed` 读取实际状态。数组内原生清理错误为 `{stage, error}`，旧目录清理错误仍为 `{path, error}`；两者可同时存在，原始聚合诊断保留。保存仍先于关闭，不把已提交操作回滚为未提交。

新增 update 回归在修复前按原触发失败：native `PluginCleanupError` 在 committed receipt 前退出，**1 failed，2.27 秒**。修复后服务模块 **40 passed，4.12 秒**（原 28 项及新增 12 项）；真实进程模块 **5 passed，27.62 秒**，五条 forkpty DeprecationWarning；Python 3.10.22 同两模块 **45 passed，32.44 秒**。40/5/45 是同组跨解释器结果，不累加。

服务检查覆盖五种操作、session/process 两侧 disposer 错误、实际第二 writer 拒绝、取消和嵌套取消、未聚合普通错误，以及 C3 目录清理同时失败。独立 native 探针确认 session/plugin session/runtime 实际 closed，运行时 session 与 Host live records 清空；原 writer 仍由 host 持有，释放后同 ID 的 v2 Tool/Hook 工作，v1/v2 各 dispose 一次。

独立正向 PTY 从第四轮原脚本复制，保留无条件抛 OSError 的原插件，仅改变修复后的预期：**2 passed，13.89 秒**。uninstall 后同一进程两任务完成、增加两次 HTTP；update 后两任务完成、增加三次 HTTP，实际结果为 `2.0.0:post-disposer-proof|hook-2.0.0`。旧 disposer 恰一次，旧快照已清理，registry 反映已提交结果；原 source 字节、同 ID 及历史前缀保留。两种场景均 `/exit` 正常结束，再由新进程 resume 成功。这是同缺陷的补强证据，不当作额外独立功能场景计数。

上述 source/原生资源/真实 POSIX PTY 验证由扩展作者执行，没有安装 wheel、使用真实 Office 账号或操作物理桌面。原第四轮报告与探针未改。对应决策 D34，当前指南见 [extensions.md](../development/extensions.md)。

### 扩展作者执行记录

以下 cwd 和 PYTHONPATH 均为 `/workspace/scratch/d4bbcf5abbcf/box-repair-fourth-extensions`。Python 3.12.16 解释器为 `/workspace/scratch/d4bbcf5abbcf/box-validation-venv/bin/python`，Python 3.10.22 为 `/workspace/scratch/d4bbcf5abbcf/box-python310/bin/python`。每行均为实际独立执行，统一带 `PYTHONPATH` 后调用相应解释器。

```text
Python 3.12.16:
  -m pytest -q tests/test_terminal_extensions.py --tb=short
  -m pytest -q tests/test_terminal_extensions_process.py --tb=short
Python 3.10.22:
  -m pytest -q tests/test_terminal_extensions.py tests/test_terminal_extensions_process.py --tb=short
Python 3.12.16，独立 native probe:
  /workspace/scratch/d4bbcf5abbcf/repair-fourth-extensions-evidence/probe_close_handoff.py
Python 3.12.16，原触发 PTY:
  -m pytest -q -s /workspace/scratch/d4bbcf5abbcf/repair-fourth-extensions-evidence/test_original_disposer_trigger.py --tb=short
```

准确命令、修复前 red regression、最终提交和每项结果保存在 `repair-fourth-extensions-evidence/handoff.json`；同目录保留 service/process/Python 3.10/original-trigger 日志、close-handoff.log 和两份真实终端 transcript。

## D4-01：准确记录宿主的 Skill 恢复策略

[runtime.md](../development/runtime.md) 现在明确把 `allow_partial_restore=False` 对应为严格恢复，把 `True` 对应为允许部分恢复。直接 `SkillRuntime` 构造器默认及普通 Python host 的原生装配为 False；原生 ACP assembler 从原版起就是 True；增强终端扩展会话显式为 True。`revise_agent_history` 使用当前 runtime 的实际属性进行候选验证，不重设宿主默认值。

此次校正移除“原生、SDK 和 ACP 的默认值均为 False”的宽泛描述。严格恢复仍在缺失必要 Skill 时拒绝，并在写入 revision 前完成验证；部分恢复保留原日志及 tool call/result 历史，也不重新授予已卸载 Skill。原 ACP 装配行为、Box 身份与请求内容均未修改。

直接证据来自第四轮已冻结的 `review-fourth-runtime/host-restore-policy.json`：真实 `AgentSession.open` 的 `host_profile=python` 得到 `allow_partial_restore=false`，`host_profile=acp` 得到 `true`，两者各自 `provider_requests=0`。文档作者只读核对 `skill_runtime.py`、`session_assembly.py`、`terminal_extensions.py` 和 `session_history.py` 的当前实际装配，并复用该证据，没有重跑 probe。对应决策为 [decisions.md](../development/decisions.md) 的 D35。

## 统一冻结源的 Python 3.10 验收

主会话在 `c7c323f78303d7da4b3f83602cc7ab174f135eaa` 完成 Python 3.10.22 的 `compileall`，exit 0；随后九模块定向整合为 **162 passed / 0 failed / 0 skipped，111.50 秒**，命令 exit 0。选择覆盖当前输入/命令/重开、真实初始 MCP、扩展/扩展进程、模型、Agent profile 和 native 身份兼容，与作者选择集有重叠，不累计为另一组唯一用例。

工作目录为 `/workspace/scratch/d4bbcf5abbcf/Box-Agent`，准确测试命令为：

```bash
PYTHONPATH=/workspace/scratch/d4bbcf5abbcf/Box-Agent \
/workspace/scratch/d4bbcf5abbcf/box-python310/bin/python -m pytest -q \
  tests/test_cli_input.py tests/test_cli_commands.py tests/test_cli_reopen_state.py \
  tests/test_terminal_startup_mcp.py tests/test_terminal_extensions.py \
  tests/test_terminal_extensions_process.py tests/test_terminal_models.py \
  tests/test_agent_profiles_cli.py tests/test_terminal_compatibility.py \
  --tb=short --junitxml=/workspace/scratch/d4bbcf5abbcf/fourth-repair-python310.xml
```

原 stdout/JUnit 为 `fourth-repair-python310.log` 和 `.xml`。本批本地没有重跑完整 native/ACP；发布后新准确 Head 的完整 preflight 才是下一次完整审查的门禁。

## 独立构建与安装

独立包 owner 从同一 `c7c323f78303d7da4b3f83602cc7ab174f135eaa` 的 Git archive 新建构建和安装目录，不复用第三批产物。全部步骤首次成功，没有失败或重跑。Python 3.12.16 的全新非 editable 环境安装 wheel，78 个依赖通过兼容性检查；仓库外 16 个 CLI 进程探针均 exit 0。

| 新产物 | 字节 | 成员数 | SHA-256 |
| --- | ---: | ---: | --- |
| `box_agent-1.0.7-py3-none-any.whl` | 125,146,365 | 1,348 | `6005db7950c0b5b6c35ceb8265a7fa465ac4be87a80b0c2fbc6e44e5792a5084` |
| `box_agent-1.0.7.tar.gz` | 126,335,169 | 2,166 | `9b1a268401c6050a03afcd8062fceb3798653595eaefcf20304543e119723bff` |

全部 **1,342 个 tracked `box_agent` 文件**（1,009 个 Skill 文件、466 个 Python 文件，共 208,816,689 字节）在 Git blobs、archive snapshot、wheel、sdist 和安装目录之间路径集合及逐字节一致。只排除安装生成的 bytecode；分发包未夹带 Git、虚拟环境或缓存杂项。

canonical manifest 摘要为 `4bc2e542e39cf13528d9cbd508e0d5ac0921b52a877493f7d4f046dba9e62cc4`，口径是 `json.dumps(records, sort_keys=True, separators=(',', ':')).encode()`、无末尾换行。250,335 字节的格式化 JSON 文件本身 SHA-256 为 `cf084b1ad5e49568e085cfa944bc3a255355628183015dff20a3e05aa0e780e0`；二者是不同序列化的摘要，均单独记录。

安装后的两次实际任务通过原生 loopback HTTP/SSE，管理命令零请求。进程检查涵盖 import/help、四个 Agent、默认 hybrid、settings/sessions、显式 config 读写隔离、无头 JSON、删除/purge 后同 ID 新历史及导出；原身份五文件、五个 entry points、1.0.7 版本、Office 默认模板和真实 native body/headers 断言通过。清理后的第二次任务没有旧历史。

完整证据位于 `package-repair-final-czor2pxr` 的 acceptance.json/md、all-package-files.json、all-package-files-manifest.json、manifest-hash-details.json 和 case-private/result.json。主会话独立读取 source/build inputs、全文件清单与安装回执后接受结果。新增 R4/T4/C4 的复杂交互来自前述源码进程证据；安装层证明相同产品文件和上述 16 项已安装 CLI 行为，不把它描述为重跑了所有交互场景。

本批没有改变 AGENTS、pyproject、uv.lock 或 MANIFEST 构建输入。Box 原生 LLM serializer、固定身份/提示、会话格式与既有历史均按原约束保留。该验收达到 Python wheel/sdist 构建、安装和本地进程层；未构建 native executable runtime，未使用真实 Office 账户/远端 refresh、付费模型、物理 CUA，也没有 Windows/macOS 实机终端或用户 Office 宿主重启记录。

## 发布与后续完整审查

第四轮报告 `eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e` 自身的 [运行 48521703400](https://github.com/CareyChi/Box-Agent/actions/runs/48521703400) 已结束，全部五个 job success；native 15,963 passed / 486 skipped，810.13 秒，ACP 243 passed，11.99 秒。四个平台 job 的具体计数见 [acceptance.md](../development/acceptance.md)。这次成功只属于报告保留的前一产品树，不是本批修复的 CI。

本批统一验收与修复记录已完成，随后整批提交推送，再取得新准确 Head 的完整 native/ACP preflight 与平台矩阵，之后进行第五轮完整只读审查。本记录不宣布四项问题已由独立审查关闭，不提供尚未发生的推送、CI 或 main 晋升结果。第四轮报告 Head 的运行结果属于其自己的检查点，不能用于批准本批新产品树。
