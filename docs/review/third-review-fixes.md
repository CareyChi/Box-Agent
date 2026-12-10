# 第三轮修复记录

日期：2026-12-10。

本文对应 [第三轮完整审查](third-review.md) 的 5 项 P2。终端、扩展与 CI 修复已集成并冻结源码，分区回归、Python 3.10 定向整合和独立安装已通过。第四轮独立审查尚未开始，原审查报告保持修复前事实。

## 发布顺序与边界

| 检查点 | 对应值 |
| --- | --- |
| 原版基线 | `da029d484c86eb83d5af1f55f372170c4fb7df1c` |
| 第三轮被审 Head | [`c4c9d0e0eb7d4231d5496b97ed083faf41029718`](https://github.com/CareyChi/Box-Agent/commit/c4c9d0e0eb7d4231d5496b97ed083faf41029718) |
| 第三轮完整报告推送 | [`6b210f03c5ee70a62841e3ac87d2409f44e81d2a`](https://github.com/CareyChi/Box-Agent/commit/6b210f03c5ee70a62841e3ac87d2409f44e81d2a) |
| 报告的本地对应提交 | `79b626fc2a07e184f8ee078c6d53c93399792543` |
| 报告的完整 tree | `24e7330a0cad71b106a438373d3f7f1388cffab0` |
| 报告产品 tree | `ab1731d777bffbb0ef76cbb9eb9fcc05aadd890f` |
| 报告 Head 的工作流 | [运行 48510130644](https://github.com/CareyChi/Box-Agent/actions/runs/48510130644) 整体失败：Linux 3.10 安装 rg 失败、测试未执行；native 与另三个终端 job 成功，详见 CI3-01 |
| 本批修复源码 | `6dc95e1f29de48157ad7d58e3377fc9cea73455a` |
| 修复源码完整 tree | `49094b95054d52f0b7f406947e14501f7f53a1bf` |
| 修复产品 tree | `7ffa15a562b053d20b68ed7374ae84dd97e84c80` |

三个分区的完整第三轮报告先汇总、提交推送，之后才分派本批修复。终端组独占 CLI 入口和测试，兼容组独占扩展服务和对应测试；需要共同消费的服务回执先明确接口，再顺序交接。主会话负责集成、验收及发布，没有让两个工作树同时改同一产品文件。

本批产品修改限于 Box-Agent 的 `cli.py`、`cli_commands.py` 和 `terminal_extensions.py`，继续使用原生会话、插件装配和请求传输；身份、固定系统提示与原生 API 序列化文件未改。对应安装后的身份和协议检查记录在后文。

报告推送后出现的 CI3-01 由独立 CI owner 处理，只占用 workflow 与其依赖安装脚本。它是该检查点的交付验收事件，不回写已经发布的第三轮报告，也不计为第六项源代码审查 finding。

## 五项映射与验收条件

| ID | 问题边界 | 修复归属 | 必须观察的行为 |
| --- | --- | --- | --- |
| T3-01 | 无效 headless 模型选择被拒绝前已保存新 Agent | 终端启动 | 本地无效 revision 等校验不写新 Agent 策略或 metadata、零 provider 请求；API 验证与任务请求分别记录，随后普通恢复仍沿用原选择 |
| T3-02 | Hook YAML 保存失败，但未保存 Hook 已参与当前执行 | 终端 Hook 命令 | 实际保存错误后 YAML 和原活动 Hook 保持；下一次原生工具结果不带未保存 Hook 的变换 |
| T3-03 | 配置 Hook reload 覆盖仍启用插件的 Hook | 终端 Hook 组合 | reload/add/remove 管理配置来源时保留 native plugin 贡献；实际 Tool/Hook 输出、插件状态与资源生命周期一致 |
| C3-01 | Skill 卸载删掉安装副本后保存 registry 失败 | 扩展 Skill 生命周期 | 文件与登记状态在失败后可恢复或一致重试；正常写入恢复后的卸载/重装不追加重复记录，原 source 保留 |
| C3-02 | 插件已提交后清理旧目录失败，重开回执未返回 | 扩展服务与 CLI 回执接入 | 保留已提交 registry 事实，宿主能重开同 ID 并继续任务；update/uninstall 分别核对 disposer 一次、工具变化和后续真实请求 |

这些条件针对第三轮的新触发。T3-01 不把正常原生 `session/end-seed` 追加等同于策略变更；验证应比较原策略/metadata、旧日志前缀和后续实际请求。C3-02 不把成功提交后的清理异常当作 registry 保存失败回滚，原 C2-02 的保存拒绝路径仍须保持可用旧会话。

## 实现与直接回归

主会话与两组作者已确认以下实现边界，决策依据见 [decisions.md](../development/decisions.md) 的 D27–D30。方案与已交付证据分别记录，不以确认方案代替实际通过。

| 范围 | 确认的实施方案 |
| --- | --- |
| T3-01 | 先 prepare 模型/effort 与原生权限，再可选 API 验证；临时绑定不提交新 CLI 策略/metadata，通过后再持久化；保留原生日志生命周期及显式 default-agent 保存语义 |
| T3-02/T3-03 | 空闲检查、候选 Hook 导入成功、YAML 保存成功后，通过原生同 ID 重开重新组合配置与插件 Hook；不另建终端 Hook 来源登记 |
| C3-01 | 跨进程锁内将安装副本 rename 到同文件系统、原生扫描根外的自有 sibling 隔离目录；保存失败还原，成功后清理；缺失副本旧登记可正常卸载，安装按 scope/name/workspace 阻止重复 |
| C3-02 | 保持 save-first 和正常 disposer；提交后旧目录清理失败仍返回已提交事实和重开回执，附显式 cleanup_errors，宿主沿原有显示/重开路径继续 |

服务回执的增量字段为 `committed: true` 和 `cleanup_errors: [{path, error}]`；无错为空数组，原 `restart_required`、`session_closed`、`effective` 保留。扩展提交 `5a93672eb05673a01a24370666ff2ef4f22b0d12` 已实现并验证这些字段，根树集成为 `6d539ba7c1534152670bdabe448daff5af2f32a3`。CLI 沿已有 JSON 展示和重开回执路径消费，不新增单独补偿分支。

终端提交为 `a2a46d0e3071086ccc72fb4275092ceacf61a290`，根树集成为 `80e2e1a7c4cea241b74662958d7b3807e383ad9b`。两组产品修改集成后的 `box_agent` tree 为 `7ffa15a562b053d20b68ed7374ae84dd97e84c80`，CI helper 集成后仍保持该产品 tree；以下作者结果不相加为一次全库运行。

### T3-01 — 启动拒绝不保存尚未生效的策略

启动先完成模型/revision、effort、原生权限候选及启用时的 API 验证，再保存本次权限、Agent、execution 和 CLI metadata。验证期间只临时绑定候选，不在失败后删写原生日志来补偿已经追加的策略。

四种实际拒绝覆盖未知 revision、明确非法 effort、原生 REPL 沙箱条件不满足和 localhost API 返回 401。拒绝前后的有效 messages 与 metadata 完全相同，旧 events 前缀保留，没有新的 CLI 策略或 metadata，随后普通 resume 仍使用原 Agent。前三种本地拒绝均为零 HTTP；401 只有 API 验证请求，没有正式任务请求。正常 `session/end-seed` 生命周期追加保留。

另有相反边界：任务实际开始后失败，已选择策略及该任务记录保留；显式 `--default-agent` 按既有契约先保存用户默认值，随后启动被拒绝不会撤销这一独立保存。

### T3-02 — Hook 保存失败继续使用原活动集合

Hook 命令先检查空闲状态并加载候选，YAML 保存成功后才通过原生同 ID 重开生效。以实际 `config.yaml.tmp` 目录阻止写入，`/hooks add` 报错后原 YAML 和当前 config/Agent/resources 引用保持；同会话的下一次原生 `read_file` 结果没有未保存 Hook 的变换或执行标记，之后 resume 仍保留历史。

reload 的保存失败也在源模块重新导入之前结束，原模块全局行为保持。该证据同时检查持久化、活动对象与下一次实际工具执行，不以文件未变单独推断 Hook 未运行。

### T3-03 — 同 ID 重开组合配置与插件 Hook

配置 Hook 的 reload/add/remove 经原生装配器重新组合仍启用插件的贡献。真实 PTY 按空 YAML reload、add、修改配置 Hook 源模块并 reload、remove、普通 resume 的顺序继续执行；六轮实际工具结果均包含 plugin Hook，配置 Hook 按对应源版本增减，插件 registry 字节不变，原历史完整进入最后一次请求。

本次链路的六个原生实例各打开和关闭一次，旧实例由 runtime 正常执行一次 disposer。忙时 SSE 事件闸另证明 `/hooks` 先排队，当前任务结束前不保存、不 dispose，任务完成后才重开。这里的正常实例关闭与第三轮报告中 reload 未重开却丢失 Hook 的故障分别记录。

终端完整九模块回归为 **293 passed / 0 failed / 0 skipped，278.23 秒**，包括 **56 个真实 HTTP/PTY 用例**；报告 25 个 forkpty DeprecationWarning。

```bash
PYTHONPATH=. python -m pytest -q \
  tests/test_cli_settings.py tests/test_cli_config.py tests/test_cli_commands.py \
  tests/test_cli_input.py tests/test_cli_runtime.py tests/test_cli_session_trace.py \
  tests/test_cli_output.py tests/test_cli_renderer.py tests/test_cli_experience_process.py
```

该命令在终端作者的冻结提交工作树、既有解释器执行；后续统一源码结果另记。

### C3-01 — 卸载保存失败还原安装，恢复写入后可重试

user/project Skill 在既有跨进程锁内先移动到同一文件系统、原生扫描根外的自有隔离目录。registry 写入失败时还原原安装路径，活动引用、历史和原登记保持；存储恢复后正常重试成功。新安装按 scope/name/workspace 排除重复登记，已缺失副本和重复旧记录可以在本作用域干净卸载，其他作用域不变。

原触发的修复期望探针实际得到：失败后 `registry_bytes_unchanged=true`、`record_count=1`、安装目录仍存在、原 source 仍存在；存储恢复后重试成功，重装后仅一条记录，随后正常卸载为零条。提交后的隔离目录清理失败返回诊断，残留不被原生 discovery 加载；其他 rename 错误继续报告。

### C3-02 — 清理失败仍重开已提交的新状态

插件继续先保存，再关闭旧 session/runtime 并完成 disposer。旧目录 `rmtree` 的 OSError 被记录在已提交 receipt 的 cleanup_errors 中，CLI 仍以同 ID 重开。update 的新 registry 指向 v2，卸载的 registry 不含该插件；残留旧目录不被加载，不把已提交状态回滚为旧版本。

native 服务及真实 PTY 分别验证 update/uninstall 的清理失败。两种路径都能重开并完成后续两轮，新增 HTTP 分别为 3 次和 2 次；update 的实际工具消息含 `2.0.0:pty-after-cleanup|hook-2.0.0`。旧 v1 disposer 各执行一次，update 的新 v2 在最终退出时另执行一次，不把两个不同实例误计为重复 dispose。source 字节和旧 journal 前缀保留，后续任务正常追加历史。

原审查脚本保留不动；本批独立期望副本的 Skill、plugin update、plugin uninstall 三次探针均 exit 0，分别证明上述修复后行为。完整扩展/原生插件组合 **152 passed，3 warnings，20.33 秒**；较早的两个 owned 测试文件 31 项结果已在其中，不重复相加。

```bash
PYTHONPATH=. python -m pytest \
  tests/test_terminal_extensions.py tests/test_terminal_extensions_process.py \
  tests/test_plugin_runtime_lifecycle.py tests/test_plugin_host.py \
  tests/test_plugin_host_context.py tests/test_skill_plugin_composition.py \
  -q -ra --disable-warnings --maxfail=2
```

该命令在扩展作者的冻结提交工作树、既有锁定解释器执行。POSIX PTY 在 Windows 跳过，没有把 Linux 单点错误注入描述为真实 Windows 文件锁。分区证据与整合后的完整 preflight、本批独立安装分别记录。

## CI3-01 — 报告 Head 的 rg 安装失败

第三轮报告 Head `6b210f03c5ee70a62841e3ac87d2409f44e81d2a` 的运行 `48510130644` 中，Linux Python 3.10 job `149025968548` 执行 `sudo apt-get update && sudo apt-get install -y ripgrep` 时，以 `E: Unable to locate package ripgrep` 和 exit 100 结束。日志标记镜像为 Ubuntu 26.04；这次 apt update 输出只列出 Microsoft feed。该 job 未运行测试，不能写成产品测试失败，也不能仅凭这份日志断定所有 Ubuntu runner 或 apt 源都损坏。

同一次运行已结束，整体结果为 **failure**。native `teamwork/local-ci` 为 **15,939 passed / 486 skipped / 0 failed，881.21 秒**，随后 ACP **243 passed，12.14 秒**，四阶段和 wheel/sdist 构建均成功；Linux 3.12、macOS、Windows 三个终端 job 成功，详细计数见 [acceptance.md](../development/acceptance.md)。这不改变第三轮被审 `c4c9d0e` 已取得完整成功门禁的事实，也不能将有一个失败 job 的 `6b210f0` 写成全部通过。

主会话已确认固定此前成功 runner 的 ripgrep 15.1.0，使用 [官方发布元数据](https://api.github.com/repos/BurntSushi/ripgrep/releases/tags/15.1.0) 中的 Linux x86_64-musl asset `307306614`，SHA-256 `1c9297be4a084eea7ecaedf93eb03d058d6faae29bbc57ecdaf5063921491599`。共享 CI-only helper 下载、校验后安装到 RUNNER_TEMP，写 GITHUB_PATH 并运行 rg --version；终端 Linux、native preflight 与现有 main 版本矩阵三处复用。Mac/Windows 安装、runner 和原 preflight/test 脚本与选择范围保持，未减少真实搜索断言。

独立 CI owner 已交付 `ea48d83c04a77378235d017553e9f0364f44ba54`：新增 `general_review/ci/install-ripgrep.sh`，仅替换 `terminal-experience.yml` 的 terminal/native-suite 和 `tests.yml` 的 test 三个 Linux 安装步骤。实际隔离 RUNNER_TEMP 下载与 digest 校验成功，执行得到 ripgrep 15.1.0 与可用 PCRE2；没有改装共享环境。

使用该 binary 的 PATH 和 `BOX_AGENT_TEST_REQUIRE_RG=1`，Python 3.10.22 的 `tests/test_ripgrep_tool.py` 为 **108 passed / 0 skipped，8.66 秒**，`tests/test_preflight.py` 为 **12 passed，1.30 秒**。YAML 解析与结构比较确认除三处 run 外其余字段保持，bash 语法与 diff 检查通过，原 preflight/test 脚本未改。该提交集成为根树 `6dc95e1f29de48157ad7d58e3377fc9cea73455a`，纳入本批统一冻结；本地安装证据不能替代新 Head 的整轮远端门禁。原失败 job 不重跑覆盖，D31 单独记录这项交付决策。

## 集成、构建与后续顺序

本批统一冻结源码为 `6dc95e1f29de48157ad7d58e3377fc9cea73455a`。主会话确认前置 Python 3.10 compileall 成功，随后定向整合 **197 passed / 0 failed / 0 skipped，70.10 秒**，完整命令 exit 0；JUnit 记录 197 项、0 errors/failures/skips。覆盖完整 CLI commands/config、扩展两模块、模型、Agent profile 与原生身份兼容，再加入七个新启动/Hook 真实进程用例。它与作者分区集合部分重叠，不重复累加。

在冻结仓库根目录，使用 Python 3.10 解释器依次执行：

```bash
PYTHONPATH=. python -m compileall -q box_agent
PYTHONPATH=. python -m pytest -q --tb=short \
  tests/test_cli_commands.py tests/test_cli_config.py \
  tests/test_terminal_extensions.py tests/test_terminal_extensions_process.py \
  tests/test_terminal_models.py tests/test_agent_profiles_cli.py \
  tests/test_terminal_compatibility.py \
  tests/test_cli_experience_process.py::test_real_rejected_startup_keeps_prior_agent_policy_and_metadata \
  tests/test_cli_experience_process.py::test_real_started_task_failure_retains_its_selected_agent_policy \
  tests/test_cli_experience_process.py::test_real_hook_save_failure_leaves_native_file_results_unchanged \
  tests/test_cli_experience_process.py::test_real_hook_reload_add_remove_keep_plugin_execution_and_session_history \
  --junitxml=third-repair-python310.xml
```

同一源码的新 Git archive→wheel/sdist→独立非 editable 安装通过。前一批 `2f78449` 的 997/243 与包 hash 保留其原来源，不用于证明本批新修改。

新安装使用 Python 3.12.16，78 个依赖兼容性检查通过，仓库外 16 个 CLI 进程探针均 exit 0。两轮原生 loopback HTTP/SSE 任务完成，管理命令没有 provider 请求；默认 hybrid、四个内置 Agent、Office 模板、显式配置隔离、purge 后同 ID 新历史、JSON 和原生 body/headers 全部通过。五份固定身份/提示文件、五个入口和版本 1.0.7 保持。

全部 1,342 个 tracked `box_agent` 文件（1,009 个 Skill 文件、466 个 Python 文件）在 Git blob、snapshot、wheel、sdist 和安装目录的路径集合及字节一致，只忽略安装生成的 bytecode。两种分发包均没有 Git/虚拟环境/bytecode 杂项。完整大小、SHA-256 与 canonical 清单摘要见 [acceptance.md](../development/acceptance.md)。此次交付是 Python wheel/sdist，不包含真实 Office 账户、付费模型、物理桌面或 native executable runtime 构建验证。

本地整合针对这次启动、Hook、扩展和模型/身份交叉边界，没有重复完整 native/ACP 或将旧 ACP 结果改写为本批结果。本批源码、验证记录与文档下一步整批提交推送；准确 Head 仍须执行包含完整 native 和 ACP 的原生 preflight，成功后才启动第四轮完整只读审查。完整新报告先推送，若有问题再按批修复；最终 main 晋升仍等待最后报告 Head 的真实成功检查。
