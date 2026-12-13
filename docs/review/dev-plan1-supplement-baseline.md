# 补充批次：测试基线与参考登记证据

本文件记录 X03、X10 的执行证据，不是阶段审查。日期：2026-12-13。

## 1. 基线与环境

- 仓库基线：`955c9bf184ee51a080709ff2cc69dbfa99c69dcb`（`main`）。
- 执行平台：Linux x86_64，Python 3.12.16。
- 依赖：`uv sync --extra dev --frozen`，按现有锁文件成功安装 90 个包；未修改锁文件、版本号或系统依赖。
- 测试入口：`bash general_review/ci/test.sh`；主套件使用原脚本的四个 xdist worker，随后运行 ACP 离线评测。该入口没有真实模型请求。
- 主套件结果：退出码 1；`44 failed, 16304 passed, 505 skipped, 47 warnings in 675.43s (0:11:15)`。本轮运行包含原脚本的 PTY 用例，没有使用 `--skip-pty`。
- 原脚本因主套件失败在 `set -e` 处停止。随后独立执行原脚本的 ACP 离线段：`PYTHONPATH="test_workspace/acp_eval/src${PYTHONPATH:+:$PYTHONPATH}" uv run pytest test_workspace/acp_eval/tests -q --tb=short -n auto --maxprocesses=2 --dist=load --durations=20`；退出码 0，`247 passed, 1 skipped in 15.80s`。
- 完成状态：Linux 基线采集完成，不能把本次主套件标为通过。没有修改产品、测试断言或跳过条件。

X03 的原验收要求是 Windows x64 全量基线。本次 Linux 测试与已有 Windows 终端专项分别记录，不能替代全量；按D27可由Windows Actions采集原始脚本的完整结果，D08本机Office冒烟仍独立保留。

### 1.1 44 项失败分类

| 分组 | 用例数 | 可重现证据与判定 | 处理 |
| --- | --- | --- | --- |
| 真实 Jupyter/ZeroMQ 内核 | 12 | `Kernel died before replying to kernel_info`；stderr 同时有 `Unexpected error discovering local network interfaces: [Errno 1] Operation not permitted` 与 `Operation not permitted (src/ip_resolver.cpp:542)`。独立的 `socket.socket(AF_NETLINK, SOCK_DGRAM)` 最小程序也返回 `PermissionError(1, 'Operation not permitted')`。 | 当前执行沙箱的网络接口能力限制；不修改产品、不关闭沙箱、不扩大 skip。 |
| 渲染进程控制通道 | 14 | supervisor 在 `render_runtime.py` 建立 `AF_UNIX` 的 `control.sock` 时被拒绝；返回码 1、stderr `PermissionError: [Errno 1] Operation not permitted`，随后引发未生成 worker 标记或清理退出码不符。独立的 `AF_UNIX` socket/bind 最小程序同样返回 EPERM。 | 当前执行沙箱的 Unix socket 限制；不把未启动的 worker 当作产品清理失败，不放宽门禁。 |
| PPT 设计错误响应解析 | 18 | 两个模块的 `json.loads(result.stderr)` 报 `JSONDecodeError: Extra data: line 2 column 1`。原命令使用 `--tb=short`，没有保留 `stderr` 字符串实际内容与返回码，因此不能确定附加文本来自哪里。 | 原全量中的失败保留。单独复现未重现，根因未定，不能宣称修复或归因于环境；后续完整 CI 需继续观察。 |

PPT 组的最小复现证据：

1. `uv run --no-sync pytest -q --tb=short --showlocals tests/test_pptx_design_plan.py tests/test_pptx_design_recovery.py`：`57 passed, 3 skipped in 87.28s`。
2. `uv run --no-sync pytest -q --tb=short --showlocals -n 2 tests/test_pptx_design_plan.py::test_two_failed_design_attempts_cannot_be_replaced_by_a_third`：`1 passed in 3.87s`。
3. 为核对全套收集阶段是否导致额外输出，仅收集全套并选该单例：`uv run --no-sync pytest tests/ -q --tb=short --showlocals -k test_two_failed_design_attempts_cannot_be_replaced_by_a_third`：`1 passed, 5 skipped, 16848 deselected in 10.27s`。

上述复现没有再次运行全量，也没有重写失败记录。后续 CI 结果与本次基线应分开记录。

### 1.2 失败用例目录

| 文件 | 数量 | 用例（参数化计入数量） |
| --- | --- | --- |
| `tests/test_file_change_receipts.py` | 1 | `test_python_can_call_a_nested_sdk_writer_without_popen_patches[True]` |
| `tests/test_sub_agent_execution.py` | 1 | `test_parallel_child_python_preserves_local_state_and_cleans_only_children` |
| `tests/test_python_environment.py` | 3 | `test_real_selected_python_executes_and_retains_variables_without_host`；`test_child_kernel_receives_refreshed_host_environment[False/True]` |
| `tests/test_jupyter_runtime_python.py` | 2 | `test_sandbox_kernel_survives_its_own_python_interrupt`；`test_execute_code_runs_with_runtime_env_python` |
| `tests/test_jupyter_output.py` | 1 | `test_real_kernel_large_print_is_recoverable_and_next_call_keeps_state` |
| `tests/test_jupyter_kernel_tree_cancellation.py` | 2 | `test_stopping_real_kernel_stops_its_child_and_preserves_peer[False/True]` |
| `tests/test_jupyter_artifact_root_guard.py` | 1 | `test_execute_code_blocks_parent_writes_and_allows_cwd_writes` |
| `tests/test_kernel_stop_acp.py` | 1 | `test_kernel_stop_reaps_process_and_both_same_directory_sessions_continue` |
| `tests/test_presentation_render_lifecycle.py` | 12 | `test_supervised_worker_returns_output_and_releases_its_slot`；`test_timeout_reaps_registered_detached_browser_and_preserves_unrelated_process`；`test_guard_cleans_browser_when_supervisor_is_killed`；`test_supervisor_reaps_browser_even_when_guard_alone_is_killed[False/True]`；`test_retry_waits_until_previous_worker_exits`；`test_content_or_cleanup_failure_never_retries[ValueError/RenderCleanupError]`；`test_failure_keeps_diagnostics_written_before_timeout`；`test_primary_error_is_captured_before_cleanup_can_hang[context/browser/driver]` |
| `tests/test_presentation_windows_runtime.py` | 2 | `test_cli_preserves_receipt_and_diagnostics_with_windows_text_streams[LF/CRLF]` |
| `tests/test_pptx_design_plan.py` | 5 | `test_two_failed_design_attempts_cannot_be_replaced_by_a_third`；`test_local_correction_needs_only_its_bound_packet[False/True]`；`test_unparseable_first_response_requires_a_fully_read_complete_correction[False/True]` |
| `tests/test_pptx_design_recovery.py` | 13 | `test_theme_patch_cannot_change_page_count_or_colors`；`test_failed_correction_keeps_valid_accepted_plan_without_neutral_fallback[unread/missing_pages]`；`test_profile_correction_preserves_other_choices_and_revalidates`（`full_read/local/json_patch/still_invalid` × `visual_profile/profile_id`，8 项）；`test_unknown_designer_fields_request_and_accept_full_replacement`；`test_unknown_slide_field_is_corrected_on_the_affected_page` |

## 2. 已有 GitHub Actions 证据

基线之前最近的代码提交为 `b61f269f98f80ee21355933ec650183b21865614`。其 [ci 运行 49010215094](https://github.com/CareyChi/Box-Agent/actions/runs/49010215094) 已成功；基线 HEAD 仅更新 C07 完成记录，按现有路径过滤不触发 CI。

| 作业 | 结果 | 可核实输出 |
| --- | --- | --- |
| [Linux Python 3.12 主套件](https://github.com/CareyChi/Box-Agent/actions/runs/49010215094/job/150747299837) | 成功 | `16349 passed, 491 skipped, 4 warnings in 779.06s`；ACP 离线评测 `247 passed, 1 skipped in 13.17s`。该作业使用 `--skip-pty`。 |
| [Windows Python 3.12 终端专项](https://github.com/CareyChi/Box-Agent/actions/runs/49010215094/job/150747409463) | 成功 | `1263 passed, 45 skipped in 466.55s`，覆盖工作流列出的终端、共享会话、鉴权和提示词契约；不是 Windows 全量测试。 |
| [Windows ACP console-and-pipes](https://github.com/CareyChi/Box-Agent/actions/runs/49010215094/job/150747409369) | 成功 | Windows 控制台中断、工具退出、宿主关闭专项。 |
| Linux Python 3.10、Linux/macOS 终端、三平台 ripgrep 与 render、构建预检 | 成功 | 运行作业列表可核验；Windows PPT export 按路径过滤跳过。 |

## 3. X10 参考登记核对

只读取固定提交及许可证，没有更新参考基线，也未操作 Box-Agent 上游。完整 SHA 由对应 GitHub 提交接口返回，许可证读取固定 SHA 下的 `LICENSE`。随后在被忽略的 `reference/claw-code`、`reference/codex`、`reference/minimax-code` 建立对应 SHA 的浅检出（`--depth=1`，detached HEAD）；各自 `rev-parse HEAD` 与下表一致，三个 `LICENSE` 均在本地可读，`git check-ignore` 确认均不会入库。未向任何参考仓库写入远程。

| 参考仓库 | 已登记提交的完整 SHA | 固定提交许可证 | 本轮核对结果 |
| --- | --- | --- | --- |
| [CareyChi/claw-code](https://github.com/CareyChi/claw-code/commit/45e18d33340ea5ee70644b9df695d6ccf2199979) | `45e18d33340ea5ee70644b9df695d6ccf2199979` | [MIT](https://github.com/CareyChi/claw-code/blob/45e18d33340ea5ee70644b9df695d6ccf2199979/LICENSE) | 提交与许可证存在，和任务表一致。 |
| [openai/codex](https://github.com/openai/codex/commit/3ce49efb2151da65cd03d45b6ba46441b7edcfcd) | `3ce49efb2151da65cd03d45b6ba46441b7edcfcd` | [Apache-2.0](https://github.com/openai/codex/blob/3ce49efb2151da65cd03d45b6ba46441b7edcfcd/LICENSE) | 提交与许可证存在，和任务表一致。 |
| [MiniMax-AI/minimax-code](https://github.com/MiniMax-AI/minimax-code/commit/eccd4e06eef3dac11878fecdc33c034ef215b9f3) | `eccd4e06eef3dac11878fecdc33c034ef215b9f3` | [MIT](https://github.com/MiniMax-AI/minimax-code/blob/eccd4e06eef3dac11878fecdc33c034ef215b9f3/LICENSE) | 已明确任务表简称所指仓库；提交与许可证一致。 |

本轮独立工作副本中的三个参考目录已就位；用户本机原有的 `reference/` 与已登记的 Windows `claw` 构建产物仍不可访问。本轮未声称 `claw` 已启动到 Windows 输入界面。X10 的该验收缺口保留到 `dev-plan1.md` 遗留事项。遵守 D10，未启动 Claude Code，未安装 Rust 或编译参考项目。

## 4. 验证边界

- Windows x64 全量基线：未执行；缺少对应本机环境。
- D08 真实 Office 冒烟：未执行；不能访问用户本机只读 Office 凭据。
- 未发起付费模型、生产 MCP 市场或 Computer Use 请求。
- 本轮源码基线已采集且存在 §1 的 44 项失败；ACP 离线评测通过。所列历史 CI 的成功不替代本轮失败记录。

## 5. Windows 全量第一次执行

- 提交：`4ee9c6df2658a088aa385de7c346f657a70e787a`，仅新增基线入口与规格，产品源码保持补充批次基线。运行：[49018431715](https://github.com/CareyChi/Box-Agent/actions/runs/49018431715)，job `150774006244`。
- 平台：Windows 2022 x64、Python 3.12；锁定依赖与ripgrep安装通过。原样执行 `bash general_review/ci/test.sh`，没有缩减用例或放宽退出码。
- 作业从2026-12-12 19:49:06 UTC至20:49:19 UTC；主测试从19:49:49开始，20:26已到99%。20:27:13出现 `test_shift_tab_during_active_run_cycles_permission_mode_and_updates_footer` 中driver与fake_turn两个 `Task exception was never retrieved` / `TimeoutError`，随后没有测试进度，20:49达到60分钟作业上限取消。
- GitHub记录为 `completed/cancelled`；主步骤 cancelled，ACP补充步骤 skipped。没有最终通过/失败/跳过数或完整失败清单，不能把进度99%视为通过，也不能凭进度中的F符号推算失败用例。
- 当前动作：保留完整日志，检查驱动失败后应用/任务是否回收，以及并发负载是否暴露产品错误；不直接延长时限、不新增skip。相同用例在后续bf82a82的普通Windows终端作业通过，这只说明需继续定位全量执行条件，不证明根因已消失。

### 5.1 测试驱动清理修复

`tests/test_cli_runtime_permission_switch.py` 的驱动任务先被create_task，只有CLI正常返回后才await；驱动提前失败时没有共同监督或finally回收。隔离旧副本中受控抛出driver错误，旧测试先耗尽外层5秒再报无消息TimeoutError（pytest 7.03秒），原错误另报未取走任务异常，证实异常归属缺陷。

最小修复用共同监督管理应用与driver，finally释放mock回合、关闭pipe并cancel/gather所捕获任务；三个原用例复用，保留原2/3/5秒界限与成功行为断言。增加实际终端驱动失败分支，验证原错误传播、回合释放及prompt_task清理。隔离副本4通过（1.56秒），主副本4通过（1.54秒）。修复已独立推送 `5bc130b5b0a956701c2a4fe36b1f1383e8c725af`，仅改该测试文件。新Windows全量运行[49025569336](https://github.com/CareyChi/Box-Agent/actions/runs/49025569336)（job150797181747）在20:59:40 UTC启动，继续原60分钟上限与原脚本，普通作业按基线模式跳过。本机没有重现22分钟永久停滞，不能将其唯一归因于此；新运行完成前仍不算全量通过。


## 6. Windows 全量第二次执行

- 基线 `5bc130b5b0a956701c2a4fe36b1f1383e8c725af`，运行 [49025569336](https://github.com/CareyChi/Box-Agent/actions/runs/49025569336)，job `150797181747`；20:59:40 UTC启动，21:59:48 UTC因原60分钟上限取消。
- 最后带百分比的输出为21:40:31.527 UTC的99%，随后约19分16.9秒无新进度。取消时冲出13个缓冲标记，不能据此确认未完成用例。日志中9个F只是进度标记，没有最终失败清单或统计；主步骤cancelled，ACP补跑skipped。
- 本轮没有重现第一轮driver/fake_turn的未处理任务异常或TimeoutError；驱动清理修复未解决整段停滞，也没有证据证明剩余阻塞仍由同一用例引起。原始日志保存于仓库外，不提交公开仓库。
- 现有quiet xdist输出不能区分用例call、fixture teardown或worker关闭阶段。按D27先加只在windows-baseline启用的dump-only线程栈及有界node/phase心跳；保留全量选择、4worker、60分钟和原退出码。诊断实现、最小验证及第三次采集结果随后补记，当前仍不能标为Windows全量通过。

### 6.1 定位能力接线与验证

仅windows-baseline启用独立pytest诊断插件与faulthandler_timeout=120，PYTHONPATH保留仓库根使实际uv入口及ACP前缀均可加载。worker报告实际setup/call/teardown；controller保留最多8个活跃项，单node最多300字符，无worker信息时明确unknown；sessionfinish/unconfigure/pytest-return仍有诊断，不改变测试判定。

精确命令 `uv run pytest tests/test_windows_baseline_diagnostics.py tests/test_preflight.py -q --tb=short`：30通过（6.12秒）。两个真实xdist临时进程分别阻塞call及teardown；在释放文件尚不存在、子进程仍存活时，父stdout PIPE已读到worker实际阶段心跳及wait_for_release线程栈。释放后原故意失败仍为exit1/1failed，pytest-return可见；覆盖ACP的PYTHONPATH前缀、超长node、活跃数量上限及缺worker_id崩溃报告。这里只证明定位能力，第三次Windows全量结果待采集。

诊断已独立推送 `c37e6843f2b58b579cd191669329a25fcdeed697`，运行 [49032622175](https://github.com/CareyChi/Box-Agent/actions/runs/49032622175)、job `150819970582` 已启动；全部日常作业按基线模式跳过，后续普通开发CI使用独立并发组。此记录不预判采集结果。

## 7. Windows 全量第三次执行

- 运行 [49032622175](https://github.com/CareyChi/Box-Agent/actions/runs/49032622175)，job `150819970582`，基线 `c37e6843f2b58b579cd191669329a25fcdeed697`，结论failure。主集10失败、14324通过、1022跳过、4警告、1错误，2084.75秒，退出3（pytest INTERNALERROR）；不是完整成功基线。
- 已确认内部错误：`tests/test_settings_store.py` 对共享 `time.monotonic` 设置有限序列替身，诊断插件 `pytest_runtest_protocol → monitor.finish → time.monotonic` 也消耗该替身，发生 `StopIteration`；随后runtestloop清理再次触发，xdist控制端产生后续内部错误。诊断观察者不得干扰产品测试的时钟。修复应隔离观察者自身时钟，不降低设置测试断言。
- 其余10个测试失败尚无完整正常失败汇总，不将它们统一归因于诊断插件。先修已确证错误，保留原选择、worker数、超时及退出码；修复与重采结果随后补记。
- ACP失败后补跑244通过、4跳过，22.97秒；该段成功独立记录，不能替代主集。完整原日志保存在仓库外。

### 7.1 诊断时钟隔离修复

观察者在插件导入时保存真实monotonic函数引用，8个时间记录点统一使用该引用，不改产品时钟或设置测试，不吞异常。新增实际启用插件并用两个xdist worker执行的pytest子进程回归，分别验证成功与故意失败：测试的有限时钟只由测试自身消费，故意失败仍退出1。新回归修前2失败（3.09秒）；修后启用插件与120秒dump-only执行原settings_store、diagnostics、preflight，66通过（10.75秒）。

作者核对完整原日志：内部错误链之后没有主集正常FAILED/ERROR节点清单，后方short summary属于ACP补跑。其余10失败仍不作推测，待第四次完整采集；本修复不宣称解决前两轮停滞。

修复已推送 `f07cb2a1a8e05c64d9e0f46e72af6aa513e4aec5`；第四次基线运行 [49038162581](https://github.com/CareyChi/Box-Agent/actions/runs/49038162581)、job `150837870850` 已启动，执行当前累计代码。结果待采集。

## 8. Windows 全量第四次执行

- 运行 [49038162581](https://github.com/CareyChi/Box-Agent/actions/runs/49038162581)，job `150837870850`，来源 `f07cb2a`；从2026-12-12 23:06:20 UTC到2026-12-13 00:06:32 UTC自然结束为cancelled，新推送发生在取得终态之后。主集最后99%，无最终通过/失败/跳过汇总，也无ACP命令执行证据。
- 进度流含15个F与4个E标记，没有命名失败清单；不能给这些标记臆造节点，也不能沿用第三轮10项失败。未再出现有限monotonic替身的内部错误。
- gw0持续处于 `tests/test_mcp_app_followup.py::test_new_result_shape_is_delivered_without_overwriting_state_and_can_be_selected`：23:21:10首次采样已运行20.88秒，00:05:10仍为同一节点（2661.06秒）；gw1已finished。内置120秒dump的实际worker栈位于pytest call、pytest-asyncio及Windows Proactor轮询，不是teardown或线程退出清理。controller的setup-reported仅是最后收到的报告，不代表实时phase。
- 完整日志已保存到仓库外 `x03-windows-baseline-49038162581.log`，SHA256为 `562c01ce864d0d5fffc81aca211e968849a324bfd061175fc0c2bf373dd68714`；详细时间线与结构化标记另存。真实Windows未记录观察对象的时间戳值，后面的同时间机制由独立最小复现证明，不能反向当成日志直接证据。

### 8.1 历史基线和worker诊断修复

补充批次唯一一轮审查确认历史ref缺少新插件以及Windows execnet把fd 2置NUL两项缺陷。`ae261da56c8d1c9b8991a0ac84a9e876e6f2a81d` 先把触发SHA的独立诊断模块置于被测树外，再检出所选ref；worker在capture前保存真实stderr。原测试脚本、worker、时限及失败状态保持。历史实际入口、NUL拓扑和有限时钟验证见[审查处理记录](dev-plan1-supplement-review.md) §6.2。

第五采集 [49043900959](https://github.com/CareyChi/Box-Agent/actions/runs/49043900959)，job `150856521580`，来源ae261da，2026-12-13 00:07:33 UTC启动。随后普通修复4b1d194进入独立并发组，未取消第五次。该来源仍包含下节已证实的MCP观察缺陷，修复后将用新源码重采，接续取消须与自然终态分别记录。

### 8.2 MCP App相同时间观察丢失修复（D42）

原生产模块和对应测试在f07cb2a、ae261da、4b1d194三版各自blob相同。直接执行实际长期等待的原测试函数，普通时钟通过；仅让合法观察使用同一个started_at=123.0时，外层0.25秒界限稳定捕获最终等待阻塞。新结果已在候选/latest，但被旧确认值的 `>=` 时间比较跳过。此为确定可复现的边界缺陷，不宣称已读到真实Windows中的相等时间值。

先补D42/接口与任务验收，随后使用内部稳定到达序号，统一按 `(started_at,arrival_sequence)` 比较。严格旧请求、同内容去重、路径重选、独立请求聚合与原回执保持；确认/重选不重编号，不增wire字段，不靠sleep或改时钟精度。受影响测试驱动有界，保留原断言，生产wait仍按原取消/回合生命周期管理。

形状流与重分类两个同时间回归修前2失败（2.63秒）；修后原跟进模块及ACP消费共96通过（50.34秒，54+42），含有界容量、旧请求、隐私、stop/cancel与真实ACP并发/断线恢复。B33从未修缺陷表移除；真实Windows及完整失败列表仍由后续CI补证，不以本地96项代替全量。

## 9. D42发布后的重采

`874f55326b8ece6f198273a5c1bf442ea1fdc896` 将D42源码/原测试与先行规格一并推送，实际启动第六全量 [49044763376](https://github.com/CareyChi/Box-Agent/actions/runs/49044763376)，job `150859411640`；随后 `687ae42632401465fe6478fbc2d22229c4a1106a` 仅加入两MCP模块的三平台收集与选择守卫，普通 [49044830278](https://github.com/CareyChi/Box-Agent/actions/runs/49044830278) 使用独立并发组。

第五旧来源ae261da仍含已证实的观察缺陷，因这次真实源码修复的接续推送于2026-12-13 00:17:04 UTC取消；旧普通4b1d194运行49043976816于00:17:51取消。两份完整Windows日志已保存，均无最终suite汇总；取消不记通过，也不与第四自然终态混淆。新两条运行的结果由dev-plan1继续记录；此段只确认已启动，尚无完整成功结论。

第五日志补齐真实诊断证据：gw0/gw1都输出start，各有4条heartbeat和active；8个worker活动样本为7个call、1个protocol，能与controller setup-reported区分。外置模块及Windows路径转换已实际成功加载；没有teardown样本，因此只确认取得的阶段。该轮最大采样10.50秒、2个无名F、48%后取消，无完整汇总。旧普通为顺序pytest，实际观察者为controller，四个不同采样最大8.28秒，没有持续>120秒节点或命名失败；之后仍有31%进度，不能把最后setup采样认作取消时的节点。

### 9.1 普通矩阵的嵌套xdist诊断测试修复

普通49044830278两版Linux主集都在Windows-NUL模拟的call/teardown参数失败，分别为2失败/16985通过/497跳过（Python3.12，728.89秒）、2失败/16982通过/500跳过（Python3.10，845.92秒）；均未执行ACP段。两节点都在等待20秒后缺少实际worker阶段，不能据这些Linux模拟栈推断第六真实Windows的当前挂点。

按主集原outer xdist四worker/loadfile执行方式复现2失败（42.69秒）。临时角色与fd探针确认：独立子pytest继承外层三个xdist身份环境变量，内层controller误入仅为worker准备的Windows fd2=NUL模拟，两个真正worker继而保存了NUL。测试创建独立进程时清除这三个身份变量后，原native/NUL的call/teardown四项通过（6.57秒），完整diagnostic与preflight在相同outer方式60通过（13.00秒）。20秒预算、释放阻塞前真实阶段/栈及原故意失败exit1断言保持；生产诊断插件未改。

后续发布按D43让显式Windows全量附加到普通矩阵，同一次提交可取得两种证据；保持原normal/baseline并发组、历史被测树与诊断来源分离、原脚本和失败判定。本次普通修复不会替换仍在收集失败的第六基线。

D43工作流只删除两处互斥条件并修改输入说明，五场景守卫验证普通/标记push、普通/全量dispatch和PR负例，原六专项及历史ref隔离保持。与嵌套驱动三行修复合并后的完整diagnostic/preflight，在原outer xdist四worker/loadfile下65通过（14.34秒）；这是工作流及驱动验证，完整平台结果另外记录。

### 9.2 被中断运行的即时失败证据（D44）

第三、第四全量的最终汇总没有正常产生，现有F/E进度标记无法恢复具体失败。D44先补规格，再让既有诊断controller收到失败setup/call/teardown报告时立即经独立fd写入一条event=failure；xdist worker不重复发布，串行terminal由controller发布。node沿用300字符上限，worker64、单行summary1000，保留失败消息；不改变报告、时钟、调度、退出码及原启用范围。

新增报告回归在原实现8失败/4通过（1.87秒）；最终原outer xdist四worker/loadfile下diagnostic/preflight共80通过（19.06秒）。三种真实uv/xdist场景在前一节点失败、后一节点仍阻塞且尚无最终summary时，20秒内已能从父pipe读取准确唯一的node/phase/worker/摘要；释放后保留exit1。该集合包含原FD、有限时钟、历史入口与失败码回归，组间不累计。当前第六采集使用旧提交，不会自动获得新日志；修复冻结后待其真实终态再发布。

## 10. 第六全量与普通Windows终态、受控取证（D45）

| 运行/来源 | Windows job | 已确认终态 | 直接证据 |
| --- | --- | --- | --- |
| 第六49044763376/874f553 | 150859411640 | 00:17:06→01:22:06 UTC，cancelled | [公开作业页](https://github.com/CareyChi/Box-Agent/actions/runs/49044763376/job/150859411640)的Annotations确认超出1小时最大执行时间 |
| 普通49046755399/00d2b30 | 150867481526 | 00:44:00→01:19:00 UTC，cancelled | [公开作业页](https://github.com/CareyChi/Box-Agent/actions/runs/49046755399/job/150867481526)的Annotations确认超出30分钟最大执行时间 |

两份日志API多次返回BlobNotFound，artifact列表为空；通用GET日志路径不在连接允许范围，没有继续试变体。两页正文要求登录，未输入凭据或请求人工接管。旧687 Windows在取消约38分钟后的唯一延迟重取仍404。最终证据清单与全部成功job日志保存在仓库外，未生成不存在的Windows日志。因此第六及本次普通Windows的具体FAILED/ERROR节点、真实observer阶段/跨度与最终计数均未知，不能沿用第四的15F/4E或以运行时长推断测试原因。

普通00d2b30的两个Linux主集/ACP和Ubuntu/macOS终端及辅助作业均通过，精确数据见dev-plan1。D44即时报告虽已本地80项通过，但没有包含在本次来源中，也不等于解决了未知Windows挂点。

先补D45，再将原Windows命令置于标准库监督器：输出常规文件落盘并实时转发，原完整范围/参数/worker/正常退出码保留；全量/terminal命令预算55/25分钟，原job仍60/30分钟，为进程树清理、ACP与日志收尾预留时间。监督超时返回124失败，不当作完整通过。监督器与所需既有Windows Job helper从触发SHA外置提供，保持历史ref能力。失败或取消的测试步骤用always条件尝试上传日志产物，全量在ACP补跑前上传，作为现有ZIP下载能力可用的后备取证通道；成功/未开始步骤不上传。此改动用于恢复可观察的受控失败路径；效果与具体产品原因仍需新CI证据。

### 10.1 D44/D45统一冻结与最小验证

七个源码/工作流/测试文件已冻结，既有Windows Job helper原字节未改。监督器通过专有Job或POSIX进程组清理所属子孙，不扫描其他进程；Windows暂停创建并归属后才恢复。实际可处理的结束原因与退出码写入capture，外部强制终止不能保证尾部标记；正常command结束后的输出排空也有原预算界限，console背压超时标明phase=forwarding。

三个模块按原outer xdist四worker/loadfile组合执行，完整汇总为101通过、19.97秒。日志已持久保存；工具会话中断后无法取得独立exit_code字段，该字段保持未记录。最后只加强有限输出capture数量断言，再复核两个真实背压节点：2通过、9.26秒，工具exit0；生产源码未再改变。两节点均让父侧不读stdout PIPE，并直接断言监督器进程在8秒界限内返回124；有限场景capture精确保留65536行、1179648原字节及最终124，持续输出场景验证计时不被饿死。

同组保留D44三种先失败后阻塞报告、原FD/有限时钟/历史主集与ACP入口；另验证正常0/7/23、CJK/空格路径、非UTF-8原字节、完整大输出及真实子孙三种清理路径且无关进程存活。各组重叠不累计。本机POSIX结果不替代Windows/macOS原生执行，最终冻结文件将一次标记推送，同时触发普通矩阵与第七全量；未定位的Windows产品挂点仍保持未知。

## 11. D44/D45的真实CI与外层步骤计时（D46）

执行源9d496823的[运行49053065700](https://github.com/CareyChi/Box-Agent/actions/runs/49053065700)同时创建普通矩阵与第七Windows全量。两版Linux主集/ACP、Ubuntu/macOS terminal与辅助作业共13个作业success，完整计数在dev-plan1；export条件跳过，不计通过。文档整理7cda90d没有生成新CI，docs/外2417条目与被测源相同，没有取消此运行。

普通Windows job150886489976于02:24:12 UTC结束cancelled，[公开Annotations](https://github.com/CareyChi/Box-Agent/actions/runs/49053065700/job/150886489976)确认超过30分钟最大执行时间。02:24:38快照仍将Verify步骤标作in_progress、日志上传pending，artifact为空；02:24:44、02:25:42、02:26:38三次终态日志均为BlobNotFound，页面正文要求登录且未登录。没有监督start/timeout/exit事件链、具体失败节点或最终suite计数，不能据API步骤时间确定监督器的实际起点或哪处阻塞。第七full job150886444283仍运行，继续采集。

D45预算在监督器写入start后建立，外层uv/Python启动在此前；进程创建、同步WinAPI、普通文件IO及外层退出不由内部轮询统一中断。官方步骤超时在run执行前建立取消计时，故先记录D46，再仅增加现有full55分钟、terminal的Windows25分钟步骤属性，非Windows有效job限仍30。保留内部3300/1500秒、原run/选择/worker、失败上传与ACP补跑；给job结束前执行取证步骤提供机会，不承诺必得产物。外层取消可能先于内部124，且准备与收尾占用名义五分钟差额；runner主源的信号宽限不构成固定完成SLA，也不能当作当前挂点证据。

最小实现已冻结：ci.yml只新增两行，现有五种触发与四种artifact outcome共9项通过（1.75秒）、exit0；PyYAML解析和结构核对exit0，删除两属性后结构相等、删除两行后原字节相等，42段run逐字保留。没有新增测试、没有重跑产品或101项组合；actionlint不可用且未安装，不声称其通过。后续以普通推送测试这项实际配置改动，当前第七全量继续留存。

第七full job150886444283最终于02:53:58 UTC结束cancelled，整个49053065700亦为cancelled；[公开Annotations](https://github.com/CareyChi/Box-Agent/actions/runs/49053065700/job/150886444283)确认超过1小时最大执行时间。02:54:40快照仍将full测试步骤标为in_progress、上传pending，artifact为空；02:54:46首次终态日志返回BlobNotFound。尚无本轮监督事件链、失败节点或suite汇总，不能用旧轮15F/4E等代替。本轮仍是9d496823的D45执行配置，没有D46步骤外层计时；新普通447b1e5的Windows另行采集。

## 12. D46终态与取证封存

447b1e5的[普通CI49056493168](https://github.com/CareyChi/Box-Agent/actions/runs/49056493168)有13个成功作业及完整日志：Linux3.12主集17028通过/497跳过、ACP247/1；Linux3.10主集17025/500、ACP247/1；Ubuntu terminal2134/6、macOS2131/9，全部应执行辅助作业成功。Windows terminal job150897793494于03:03:32 UTC终态cancelled，[Annotations](https://github.com/CareyChi/Box-Agent/actions/runs/49056493168/job/150897793494)只确认超过30m0s的job上限；没有25分钟步骤超时或内部124的原始证据。

03:04:05.6819836、03:04:57.5864962、03:05:53.5488749 UTC三次终态日志均为404 BlobNotFound；03:05:51 artifact仍为零，API测试步骤仍in_progress、上传pending。第七full的三次终态读取02:54:46.9406463、02:55:38.6945938、02:56:34.7887528也均404，零artifact。没有当前FAILED/ERROR节点、监督器阶段或Windows最终测试计数，不推断挂点，不复用第四轮15F/4E。

当前授权连接提供单job日志与已有artifact ZIP下载，但没有完整run日志ZIP接口；网页日志需要登录，现有浏览器认证能力需要人工选择或输入，没有无人值守复用连接器身份的方式。没有请求登录或接管。两个run取证封存，具体Windows问题仍未定位。按D47将证据缺口保留为H03，继续其他已具备对应平台证据的后端工作；不更改Windows完整测试或其失败状态，不将工作流整体标为通过。
