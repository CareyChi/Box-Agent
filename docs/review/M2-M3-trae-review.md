# M2 / M3 TRAE GUI 审查结果

- 审查对象：commit `e70e45bb`（M2 为 `f262ca71^..f262ca71`，M3 为 `d586444d^..d586444d`）
- 审查工作树：独立工作树（detached，只读快照）
- 审查工具：TRAE CN Agent 视图，模型 DeepSeek-V4.1-Flash，思考强度“极高”
- 分片：M2-A、M2-B、M2-C1、M2-C2、M2-D、M3-A、M3-B、M3-C（各节原文如下，仅链接改为仓库内相对路径）

---

**分片 M2-A**

## 必须修复

无。

已按“正确性、安全、接口契约、数据一致性”四类逐项核对 M2-A 的改动与调用方，未发现可确认触发的必修问题。下面“建议修复”中的第 1、2 条属于资源与状态时序风险，因未能在静态审查中确认真实运行时后果，未计入必修复。

## 建议修复

### 1. 无头运行也会创建并持续填充完整记录（内存随运行线性增长）

- 位置：`box_agent/cli.py:4584`（无条件 `transcript = cli_transcript.Transcript()`）、`box_agent/cli.py:4609`（传给 `run_agent`）、`box_agent/cli.py:2699-2705`（传给 `TerminalRenderer`）、`box_agent/cli_renderer.py:1777-1785`（除直接 `LLMOutputEvent` 外全部 `_record`）。
- 可触发场景：`box-agent -p "..."`、`--output-format json/stream-json` 等无头运行。`_run_configured_terminal` 的 `options` 恒为字典（`box_agent/cli.py:4566`、`4601`），因此 `terminal_settings` 总会加载（`box_agent/cli.py:2337-2341`），`TerminalRenderer` 总会带 `transcript` 创建；无头模式从不展示记录。
- 现状：`render()` 会记录 `ToolCallResult`（含完整工具输出）、每个流式 `ContentEvent`/`ThinkingEvent`，以及 `SubAgentEvent` 包裹的内部事件（`LLMOutputEvent` 只排除了未被包裹的直接事件），这些都常驻进程内存。
- 建议：仅在交互输入（`output is None` 且将进入 `_run_interactive_terminal`）时创建并传入 `Transcript`；或在 `render()` 中额外跳过 `SubAgentEvent(inner=LLMOutputEvent)`，并对连续流式片段做合并。

### 2. `close_active_view()` 的完成点早于终端恢复与渲染输出复位

- 位置：`box_agent/cli_transcript.py:291-298`（`_closed` 在 `view.run` 的 `finally` 置位）、`box_agent/cli_transcript.py:311-318`（`close_active_view` 只等待该事件）、`box_agent/cli_transcript.py:321-345`（`in_terminal()` 退出与 `renderer.set_output(None)` 都在其后）；调用点为 `box_agent/cli_permissions.py:460-461` 与 `box_agent/cli.py:4094`。
- 可触发场景：Ctrl+O 记录视图打开期间，Agent 发起权限请求或计划批准。
- 现状：视图应用退出后 `close_active_view()` 立即返回，`show_transcript` 尚未离开 `in_terminal()`、尚未把 `renderer._output` 复位；同时权限对话路径是先在 `box_agent/cli_input.py:2597`（`choose_permission`）执行 `pause()` 取消主 prompt，再在 `box_agent/cli_permissions.py:461` 关闭视图，即“取消被视图挂起的 prompt”发生在“关闭视图”之前，输入与终端的归属没有同步点。
- 建议：`show_transcript` 在完成 `in_terminal` 退出与 `set_output(None)` 后再置一个“完全关闭”事件，`close_active_view()` 等待该事件；或在 `pause()` 之前先关闭记录视图。

### 3. `/config` 的 `model` 行显示设置覆盖值，而不是生效模型

- 位置：`box_agent/cli_panels.py:93-106`（`setting_value(None) == "default"`、`config_rows` 只读 `settings`）、`box_agent/cli_commands.py:583-589`（同一面板 Status 标签用 `session.config.llm.model`）。
- 可触发场景：新会话的模型来自 `config.yaml`、未写入终端设置，且会话元数据没有模型（`settings.model is None`）时打开 `/config`。
- 现状：Config 行显示 `model  default`，Status 标签同时显示实际模型；`/model` 选择器也把实际模型标为 ✔，三处口径不一致。
- 建议：`config_rows` 接收生效模型（`session.config.llm.model`），仅在没有任何模型来源时才显示 `default`。

### 4. `/help` 文本仍提示 `Ctrl+O details`

- 位置：`box_agent/cli_commands.py:921`。
- 可触发场景：面板不可用（旧输入模式或非 TTY）时执行 `/help`。
- 现状：Ctrl+O 已按 `docs/ui.md` §3.1/§4.10 打开完整记录视图，`KEYBINDINGS` 与 `SHORTCUT_PANEL_ITEMS` 已改为 “Show detailed transcript”，但这行文案未同步。
- 建议：改为与 `KEYBINDINGS` 一致的“Ctrl+O transcript”。

## 结论

- 结论：本节无必须修复项，不构成打回；M2-A 范围内的输入、命令分发、会话控制接口与渲染改动已完成接线，未发现半成品。
- 检查过的状态与断点：
  - 输入：空闲 prompt、回合中 busy prompt、`pause()`（面板/权限对话/计划批准）、Ctrl+C 与 Esc 取消、dispatch 异常路径、粘贴占位符与 `_draft` 恢复、HistorySearch 开始/接受/取消、搜索中触发 pause。
  - 命令：`/help`、`/status`、`/config`、`/settings`、`/context`、`/cost`、`/usage`、`/model`（含目录请求失败与 `s` 仅本会话）、`/effort`、`/theme`、`/todos`、`/tasks`、`/resume`（含重命名与跨工作区）、`/rename`；有参与无参分支，以及面板不可用时的文本回退。
  - 会话控制：`SessionService.list/deleted/info/resolve/latest/rename/entries` 的调用方与返回结构，`rename` 接受 `str` 与 `SessionLog`，`CommandController.session_id` 与 `self.log` 的对应关系；ACP 未消费 `entries()`。
  - 渲染：交互主屏、记录视图打开/关闭、权限与计划批准前关闭视图、重启同一会话时记录不重复（`replay_history=False`）、无头 text/JSON/NDJSON 下 stdout 被重定向到 stderr（`box_agent/cli.py:4389-4390`），记录视图的 `sys.stdout.write` 仅交互路径可达。
  - 启动：保存 effort、命令行显式 effort、`model_reset` 三条路径；`SessionSwitch` 传递 `permission_mode`。
- 契约影响：新增 `SessionService.entries()`（仅 `cli_resume` 使用），`list/deleted/info/latest/rename` 签名与返回不变；`TerminalRenderer` 新增可选关键字参数，现有构造点均用关键字调用；`render()` 新增默认关闭的 `replayed` 关键字；`run_agent`/`_run_interactive_terminal`/`_run_configured_terminal` 的新增参数只在同一文件内传递；`model_options` 不变，新增 `gateway_model_options`/`uses_model_catalog`/`model_completion_ids` 为加法；`COMMANDS` 增加 `/todos`，ACP 只发布自定义 Skill 目录（`box_agent/acp/__init__.py:3652-3666`），不受影响，但 Skill 名称保留集随之包含 `/todos`（`box_agent/custom_commands.py:332`）。
- 决策编号：D96（记录视图）、D76（设置面板/`/context` 分类）、D77（`/help`、`/todos` 与无参 `/tasks`）、D78（`/resume` 文案）、D79（用量累计）、D80（未命名会话标题）、D81（自定义命令只列可见 Skill）、D82（`/effort` 默认档位）。以上已决定的做法未按问题计。D88 已将无参 `/tasks` 改为后台任务面板，但当前实现仍按 D77 打开 Todos 面板，且后台任务面板尚不存在；该路由属后续阶段，未计入本节。
- 未查到的部分：按公共要求未运行测试、构建或真实终端，全部结论为静态审查；`prompt_toolkit>=3.0.0` 未随仓库提供，`in_terminal()` 在取消路径上的运行时行为、以及 `box_agent/cli_input.py:1446-1454` 通过反射查找搜索工具栏父容器（找不到会 `AttributeError`）未实测；真实网关 `/model_catalog` 的响应字段与鉴权行为未验证；未读 M2-B/M2-C/M2-D/M3 的 patch、测试与文档，也未做 `docs/data-model.md` §6 的全量凭据审计（仅核对了新增目录请求的请求头与错误输出不落凭据）。

REVIEW-DONE

---

**分片 M2-B**

## 必须修复

1. `/resume` 选择器把“全量读取会话”当作硬依赖，单个坏日志使整个选择器不可用
- 位置：`box_agent/cli_resume.py:107-110`（`_read()` 调 `entries(workspace=None)`）；`box_agent/session_control.py:277-298`（`_entries` 只在 288-290 捕获 `FileNotFoundError`）；`box_agent/session_control.py:257`（`_entry` 调 `effective_events`）；`box_agent/session_history.py:24-47`。
- 可触发场景：会话根目录任一 `*/session.jsonl` 的中间行不是合法 JSON（写入中断、手工编辑、旧版本残留）→ `_snapshot` 抛 `JSONDecodeError`；或 `history/revise` 的 `restore_through_seq` 越界、与目标事件身份不符 → `effective_events` 抛 `ValueError`。两者都不在 `_entries` 的捕获范围内，`entries()` 整体失败，`choose_session` 在构造 `_Selector` 时抛出，`/resume` 只打印 `Error: ...`、选择器不出现；`workspace=None` 使其他工作区的坏文件同样生效，当前目录本可读取的会话也恢复不了。`docs/bugs.md` B34 已记录该现象并点名 `/resume` 选择器。
- 修复建议：在 `_entries` 的逐文件循环内按文件捕获 `(ValueError, OSError)` 并跳过，保留“无法读取的会话”诊断（B34 的期望口径）；`_read()` 至少不要把 `entries()` 的单条失败升级为整个选择器失败。

## 建议修复

1. 重命名失败会带异常终止选择器
- 位置：`box_agent/cli_resume.py:193-199`；`box_agent/session_control.py:492-496`（`rename`）、`:470-478`（`_opened` 按字符串 id 打开会话）、`:431-436`（`open` → `SessionLog.open`）；`box_agent/session_log.py:703-760`。
- 场景：重命名非当前会话时走 `SessionService.open` → `_acquire_writer_lock`；另一个 box-agent 进程正持有该会话（data-model §4 的单写入者约束）时抛 `SessionLogInUseError`（`session_log.py:158`）；该会话由更新的版本写入、或含未知必需事件时抛 `SessionLogIncompatible`（`session_log.py:150`、`:775-811`，`_snapshot` 不校验版本，所以这类会话能正常列出、直到重命名才失败）。异常从按键处理器穿出，选择器关闭，`/resume` 以 `Error: ...` 结束，已输入的筛选词与选中位置一起丢失。
- 修复建议：`accept` 内捕获并显示一行原因、停留列表（对齐 §5.6 面板失败口径）；或让重命名只写 `cli/metadata`，不以写入者身份打开其他会话。

2. Ctrl+R 历史搜索对全量历史反复扫描，没有上界
- 位置：`box_agent/cli_history_search.py:118-123`；`box_agent/cli_input.py:1189`（`FileHistory`，跨进程持久，未设条数上限）、`box_agent/cli_input.py:1441-1443`（`ConditionalContainer` 过滤器调用一次）、`box_agent/cli_input.py:1506-1509`（内容渲染再调用一次）。
- 场景：每输入一个字符（`_on_query_changed` → `_apply` → `_matches`）与每帧重绘（过滤器一次、`fragments()` 一次）都对 `history.get_strings()` 全量遍历并新建匹配列表；历史文件随每次提交（含多行粘贴）增长，按键与重绘成本随之线性上升。
- 修复建议：按“查询 → 匹配列表”缓存并在查询变化时失效，同时限制扫描条数（如最近 N 条）。匹配结果目前按需计算、不跨搜索持有，释放时机不需要额外处理。

3. 打开 `/resume` 时同步读取全部会话的全部消息文本
- 位置：`box_agent/cli_resume.py:107-110`；`box_agent/session_control.py:259-264`（`with_preview=True` 下对每条会话调用 `_messages` 取全部正文，只为最近 6 条预览与用户正文搜索词）。
- 场景：会话多或助手消息长时，`_Selector.__init__` 在主协程内同步完成全部磁盘读取与解析，期间事件循环停摆（运行中的 turn 与 Ctrl+O 也无法响应）。
- 修复建议：先取 `SessionInfo` 摘要渲染列表，预览在 Space 打开时按需读取；或把 `entries()` 放到线程执行。

4. Status 与 Usage 页的长行被截断而不是折行
- 位置：`box_agent/cli_panels.py:64-91`、`box_agent/cli_panels.py:161-174`（生成的行不带宽度）；`box_agent/cli_input.py:995`（文本页每行作为单个片段）；`box_agent/cli_permissions.py:302-303`（按内宽截断并加 `…`）。
- 场景：80 列终端内宽为 76，`Settings file: C:\Users\...\settings.json`、`Workspace: <深目录>`、`Session total: ...` 超过内宽时尾部被截掉；`/help`、`/todos` 都按内宽折行，`docs/dev-ui.md:29` 要求窄终端按宽度折行。
- 修复建议：给 `status_lines`、`usage_lines` 增加 `width` 参数并用 `wrap_lines` 折行。

5. Usage 把“未报告”显示为已报告的 0
- 位置：`box_agent/cli_panels.py:128-137`（`total` 初始为零值）、`box_agent/cli_panels.py:161-174`（`Session total` 无条件打印）。
- 场景：本进程内尚未收到任何 `LLMOutputEvent` 时，`/usage` 显示 `Session total: input 0 · output 0 · cache read not reported`，同一页的 `Last response` 却显示 `no response yet`；ui.md §5.5 要求 Usage 只用服务商实际报告的数据。
- 修复建议：首次 `add`/`add_total` 之前，累计行同样显示 `no response yet`。

6. 重命名后的内存搜索文本假设标题只有一行
- 位置：`box_agent/cli_resume.py:137`。
- 场景：标题取自 `_title`（`box_agent/session_control.py:177-180`，首条用户消息前 80 字符），多行粘贴的提示会生成含换行的标题；`search_text.split("\n")[1:]` 只丢掉旧标题的第一行，其余行残留在搜索文本中，重命名后仍能按旧标题片段筛出该会话（关闭并重开 `/resume` 后与新读取结果一致）。
- 修复建议：把标题与用户正文分开保存后重建搜索文本，或按旧标题的实际行数丢弃。

## 结论

- 已核查的状态与证据：
  - 会话读取：`/resume` 的标题、消息数、预览与搜索文本全部由 Session Log 派生（`SessionService.entries` → `_snapshot`/`effective_events`/`_messages`），标题取 `cli/metadata` 或首条用户消息（`session_control.py:177-180`），与 data-model §4.4 的元数据位置一致；选择器不另存消息副本，`_read()` 只在打开时读一次。
  - 会话写入：唯一路径是重命名（`session_control.py:492-496`）→ `record_metadata` → `cli/metadata` 追加；打开会话只截掉未写完的尾行（`session_log.py:826-829`），不改写已提交事件；`_apply_rename` 只改内存副本。
  - 转录：内容来自 `TerminalRenderer` 记录的事件（`cli_transcript.py:67-85`），不从会话日志读取；恢复会话的重放消息经 `_replay_resumed_session` 以 `replayed=True` 记录（`at=None`，视图只显示模型名）；工具结果记录时剥离图片载荷（`cli_transcript.py:78-85`）；视图关闭后 `held` 缓冲写回 `sys.stdout`，与 `patch_stdout(raw=True)` 的队列顺序一致（`cli_transcript.py:321-345`）。
  - 边界：空数据走 `TODO_EMPTY`、`No matching options`、无 Skill 时不生成 custom-commands 页；`columns >= 14` 时 `_panel_width()` 与面板内宽同为 `columns-4`，`format_shortcuts_panel` 按宽度降列；超长文本在 `/help`、`/todos` 走 `wrap_lines`，在选择器标题、筛选行、Status 页由 `render_bordered_box` 截断（截断的遗留见建议 4）。
  - 历史搜索：只读输入框当前绑定的 `History`，不匹配草稿；查询为空时 Enter 走提交路径；无匹配时 Enter 直接返回；Ctrl+C 与空查询 Backspace 恢复 `_draft` 与 `working_index`；匹配结果按需计算、不跨搜索持有。
  - 无头路径：本节五个模块只在交互终端路径被调用（`cli_panels.interactive_panels` 的 TTY/TERM 判断、`cli_commands.py:562` 的 `_panels_available` 门控与 `cli_commands.py:1351-1360` 的 `/resume` 入口），JSON/NDJSON 输出路径不经过这些模块。
- 未查明（仓库内无法确认，断点）：
  1. `search.stop_search()` 之后焦点是否归还输入缓冲（`cli_history_search.py:69-96`）。`prompt_toolkit` 源码不在仓库内；若未归还，Tab/Esc 的“接受并继续编辑”与 Enter 的提交会落在搜索缓冲上——`submit` 取的是 `event.current_buffer`（`cli_input.py:1683-1705`）。
  2. `in_terminal()` 挂起宿主应用期间 `host.is_running` 的取值（`cli_transcript.py:259`）。若挂起期间为 False，视图会在首帧被 `_sync` 关闭，Ctrl+O 表现为闪退。
  3. 再次 Ctrl+R 时搜索缓冲是否已被清空：若旧查询残留，首帧会显示旧查询且输入框不更新，直到用户再输入字符。
- 范围口径：`D76`（历史搜索行与 `/context` 图形符号按本项目拟定）、`D78`（`/resume` 的标题、搜索行、重命名行、空态、预览前缀按本项目拟定，空查询 Enter 提交现有内容）、`D79`（`/context` 图例占比基数取上限与已用中的较大值）中已决定的写法未计为问题；`docs/bugs.md` B34 与必须修复第 1 条为同一缺陷，此处只补充它对本节新增读取路径的影响面。

REVIEW-DONE

---

**分片 M2-C1**

# M2-C1 审查结果（tests/test_cli_selector.py、test_cli_transcript.py、test_cli_history_search.py）

## 必须修复

1. tests/test_cli_transcript.py:238-241 — 第二段助手消息的表头时间取错记录条目，跨秒时断言失败。
   - 现状：`expected` 的第二项用 `entries[12].at`，而 `entries[12]` 是 `StepStart(step=2)`；`TranscriptView._replay`（box_agent/cli_transcript.py:242-246）只在遇到该助手块首条 `ThinkingEvent`/`ContentEvent` 时写表头，第二块首条可显示记录是 `entries[13]`（`ThinkingEvent("step two")`），表头实际用 `entries[13].at`。
   - 触发场景：`entries[12]` 与 `entries[13]` 的 `time.time()` 落在不同整秒（两条记录间隔很短，但恰逢秒边界，或宿主负载使 `StepStart` 的渲染与下一条记录变慢）时，表头 `HH:MM:SS` 与期望值不同，`assert [line for _, line in headers] == expected` 失败。两个时间通常同秒，测试多数运行通过，因此该断言实际上没有锁定“表头属于哪一条记录”。
   - 修复建议：期望改用 `entries[13].at`；或按位置断言 `lines.index("step two") - 1` 的表头与 `entries[13].at` 的格式化值一致；若要彻底消除时间竞争，可让 `Transcript.record` 的时钟可注入，在测试里固定时间。

## 建议修复

1. tests/test_cli_selector.py:131,167,175,182,208,290,340,379,404-405,501,515,604-606,619 — 按键提示断言与实现常量同义反复。
   - `SELECTOR_KEY_HINT`、`PANEL_LIST_KEY_HINT`、`PANEL_TEXT_KEY_HINT`、`PANEL_TEXT_KEY_HINT_SINGLE`、`MODEL_KEY_HINT`、`EFFORT_KEY_HINT` 都从 `box_agent.cli_input` 导入后再断言，而 docs/ui.md:67-68、252 给出了这些提示的原文。常量若被改错（例如把 `Enter to confirm` 写成 `Enter to select`），这些用例仍会通过。
   - 建议：至少在每类提示的一处按 docs/ui.md 的原文写死断言，或单列一条对常量字面值的断言，其余用例再复用常量。
   - 相关：tests/test_cli_selector.py:171-183 的注释称“计划批准与模型选择器不显示按键提示”，但 docs/ui.md:252 要求模型选择器显示 `MODEL_KEY_HINT`；该处只断言通用 `SELECTOR_KEY_HINT` 不存在，而 `MODEL_KEY_HINT` 本就不含该子串，断言对模型选择器不可证伪。提示存在性在 :208 已覆盖，建议把这里的注释与断言改成“模型选择器显示 §5.5 的提示、不显示通用提示”。

2. tests/test_cli_selector.py:453-468 — 把“Space 在任意标签面板列表页确认”固化为契约，但规格与决策记录没有这一条。
   - docs/ui.md:68 只说标签页列表“操作同选择器”，docs/ui.md:65 的选择器只定义了“输入筛选”且未把 Space 设为确认键（同一文件 :470-478 的用例也断言选择器里 Space 是筛选字符）；docs/ui.md:247 仅在 Config 页明确“Enter 或 Space 修改”。实现因此在所有面板列表页都用 Space 确认、无法用空格筛选；docs/decisions.md 中没有对应决策。
   - 建议：先在 decisions.md 记录该决定（或把 Space 确认限定在 Config 页），再按最终口径写断言；若保留现状，也请让断言只针对需要 Space 的页面，并为“Space 选择器仍是筛选词”保留 :470-478 的用例。

3. tests/test_cli_history_search.py:271-306 — 缺“查询为空时 Enter 提交”的用例。
   - docs/ui.md:251 明文：“查询为空时 Enter 提交输入框现有内容”。现有用例在查询清空后还要再按一次 Backspace 退出搜索，然后在普通输入状态按 Enter（:299-300），没有覆盖“仍在搜索状态、查询为空时直接 Enter”。
   - 建议：补一条：有草稿时 Ctrl+R 后不输入查询直接 Enter，断言返回草稿原文且不进入 `no matching history` 分支。

4. tests/test_cli_transcript.py — §4.10 的若干明文行为未断言。
   - 底部固定行 `Showing detailed transcript · Ctrl+O to toggle`（docs/ui.md:202）没有断言；test_view_opens_at_bottom_and_follows_only_while_at_bottom（:289-318）只检查 `visible_lines()` 的正文，未覆盖视图布局的底部行。
   - 未覆盖：关闭视图后输入草稿不变（docs/ui.md:199）、运行中打开视图（同条）、子代理内部过程不展开（docs/ui.md:200）。test_show_transcript_holds_main_output_until_the_view_closes（:377-397）只覆盖空闲状态。
   - 建议：至少补底部行与“关闭后草稿不变”两条；运行中与子代理两条可用现有 `SubAgentEvent`、运行中渲染路径补测。

5. tests/test_cli_selector.py:116-153,323-388 — §3.1 选择器的部分行为未断言。
   - docs/ui.md:65 的“选中项为 `suggestion` 色”没有断言：`record_frames` 只拼接文本，丢弃了样式；选择器的 ↑/↓ 移动没有用例（只有 :390-435 的只读页用了 ↑/↓）；标签循环切换（在首标签再按 ← 应到末标签）没有断言；面板的数字键直选没有用例（只有 :134-135 的 choose 用例）。
   - 建议：用 `format_selector_fragments` 的片段样式断言选中项带 `class:suggestion`；补 ↑/↓、首尾回绕和面板数字键直选用例。

6. tests/test_cli_transcript.py:485-486 — `test_close_active_view_without_a_view_returns_immediately` 没有断言。
   - 只有一次 `asyncio.run(close_active_view())`，名称中的“returns immediately”也未被验证，除“不抛异常”外没有任何覆盖。
   - 建议：断言调用前后 `_active_view is None`，或把该场景并入相邻的权限对话用例后删除。

7. tests/test_cli_selector.py:126-131,141-150,205-214,400-405,595-598 — 固定 `await asyncio.sleep(0.1)` 后直接读 `frames[-1]`。
   - `frames` 由渲染回调填充，若应用首帧晚于 0.1s，读到的是上一段用例的帧或空列表；同文件的 `wait_for_frame` 已提供可靠等待。
   - 建议：这些位置统一改为 `wait_for_frame(frames, predicate)`，避免在慢机器上偶发失败。

## 结论

- 未运行任何测试、构建或终端程序（按公共要求禁止），以上结论均为对 `m2-c1.patch` 与当前工作区源码的静态对照；第 1 条跨秒失败的实际概率未实测。
- 已检查的状态与断点：
  - 三个测试文件的全部用例；无 skip/xfail；`test_close_keys_exit_the_view` 的参数化 4 个关闭键都会执行。
  - 依赖接口与 M2-A/M2-B 实现一致：`TerminalInput.choose/show_panel/choose_model/choose_effort`、`_history_search_fragments`、`_shortcuts_fragments`、`shell_mode`、`read/stop_reading`；`HistorySearch.fragments/active`；`Transcript/TranscriptView.visible_lines/_top/show_transcript/close_active_view/_active_view`；`TerminalRenderer._record/render_user_echo/render_shell_*/_emit_result_lines/_flush_mcp_group`；`run_permission_dialog/permission_dialog_options/apply_permission_decision`；`cli._replay_resumed_session/_open_transcript_view`。测试中的参数名、返回类型（`ModelSelection`、`(tab_index, value)`、`None`）与实现一致。
  - 取消路径：Ctrl+R 的 Ctrl+C 与空查询 Backspace 恢复草稿、无匹配 Enter 不提交；choose/show_panel/choose_model/choose_effort 的 Esc 返回值；记录视图 q/Esc/Ctrl+C/Ctrl+O 关闭；权限请求前先关闭视图（直接对话与经 TerminalPermissionNegotiator 两条路径）。
  - 出错路径：压缩摘要读取失败时保留条目、`summary` 为 None、错误行按 `  ⎿  Error: ...` 输出。
  - 用户文件/凭据/外部命令：测试的历史文件都在 `tmp_path`；shell 模式用例只回调 `on_shell_command`，不执行真实命令；没有凭据或工作区外路径，不涉及 docs/data-model.md §6 的对象。
  - 对外契约：这三组组件只服务交互终端，没有 ACP 消费方；完整记录只存在于内存 `Transcript`，不读写会话日志的持久化格式，未涉及会话文件覆盖路径。
- 未检查：ui.md §3.2/§3.3 的菜单、无头/非交互输出路径（不在本节 patch 与关注点内）；M2-C2/M2-D 中与本节重叠的断言；未在 Windows 终端与具体 prompt_toolkit 版本下验证实际执行结果。
- 其他观察（不作修复项）：测试大量依赖私有成员（`_history_search_fragments`、`_shortcuts_fragments`、`_top`、`_active_view`、`_replay_resumed_session`），实现重构会连带改动测试；这是测试与实现耦合度的说明，不属于规格违反。

REVIEW-DONE

---

**分片 M2-C2**

# M2-C2 审查结果（命令、恢复、面板、帮助、终端模型测试）

## 必须修复

1. tests/test_cli_commands.py 新增的 `_saved_settings` 读取旧版只读设置文件（m2-c2.patch:229-230，post-image 第 981-982 行），4 个保存用例直接 FileNotFoundError，3 个“未保存”断言失效。
   - 现状：`_saved_settings` 读 `tmp_path/state/config/cli-settings.json`。当前 `asaved_settings` 经 `_persist_settings` 调 `settings_store.update_settings(scope="user")`，写入 `box_agent_home()/settings.json`（box_agent/cli_settings.py:179-184、232-234；box_agent/settings_store.py:30-36、135-151）。旧文件 `config/cli-settings.json` 只在还没有 `settings.json` 时作为读取基线（settings_store.py:144-145），从不写入；docs/data-model.md:21 也写明它“只读兼容；新写入使用 `settings.json`”，对应 D28。
   - 触发场景（行号为 post-image）：`test_effort_command_uses_horizontal_selector_and_saves_default`（772、779）、`test_config_toggle_saves_user_settings_and_reopens_on_config`（1019）、`test_config_enum_opens_selector_and_escape_keeps_value`（1032）、`test_theme_selector_applies_and_saves_or_keeps_on_escape`（1072）在保存后调用 `_saved_settings`，目录 `state/config` 不存在，`read_text` 抛 `FileNotFoundError`，用例必失败。对应取消路径的 `802`、`1038`、`1078` 又用同一条旧路径断言“文件不存在”，该文件本就不会被创建，因此即使取消分支误写 `settings.json`，断言仍为真，等于没有覆盖“取消不保存”。
   - 修复建议：`_saved_settings` 改读 `tmp_path / "state" / "settings.json"`；三处取消断言改查同一路径。若要额外锁定兼容性，再单列一条“写入后旧版 `config/cli-settings.json` 不应被创建”。

2. tests/test_cli_commands.py 的 `/help` 文本输出断言把别名当作规范命令（m2-c2.patch:509，post-image 第 1261 行）。
   - 现状：`test_todos_and_tasks_keep_text_output_outside_interactive_terminals` 末尾断言 `assert "/todos" in help_output`。`/todos` 是 `/tasks` 的别名（box_agent/terminal_commands.py:42），`COMMANDS` 同时包含这两个键（99-103），而 `command_entries()` 明确过滤“别名目标仍在 commands 中”的键（116-123）；`/help` 文本分支只打印 `entry.name`（box_agent/cli_commands.py:918-920）。实际输出只有 `/tasks`，没有 `/todos`；docs/ui.md:321 也规定“联想与帮助使用规范名称”。
   - 触发场景：非交互环境下 `dispatch("/help")`，该断言必失败；同文件的 `test_help_shows_canonical_names_and_retains_explicit_aliases`（当前工作区 tests/test_cli_commands.py:277-286）断言 `/todos not in names`，两条用例不可能同时通过。
   - 修复建议：改为 `assert "/tasks" in help_output` 与 `assert "/todos" not in help_output`。另建议在 `test_cli_help.py` 的 commands 页用例里放一个含 `/tasks` 与 `/todos` 的映射，锁定 `command_entries` 的别名过滤，避免只靠整份 `COMMANDS` 的副作用。

## 建议修复

1. tests/test_terminal_models.py:768-778 — 非网关路由的末条断言与实现同义反复。
   - `assert model_completion_ids(session.config, session) == [row["id"] for row in model_options(session.config, session)]` 只是把 `model_completion_ids` 在非目录路由上的实现抄了一遍；真正有效的是前两行的 `uses_model_catalog` 为假与 `gateway.requests == []`。
   - 建议：断言具体结果（例如首个 id 为 `session.config.llm.model`，或与给定 provider 的本地模型清单逐项一致），保留“未请求目录”的强断言，避免函数被改成错误但同构的实现时仍通过。

2. tests/test_cli_commands.py:1321-1340 — `test_config_model_enters_the_model_selector` 只断言标题与面板重开。
   - `choose_model` 只记录 `title`，没有断言 `values`、`current`、`effort_options`、`current_effort`。传错选项顺序、漏掉当前项 `✔` 或传错当前索引时，用例仍通过。
   - 建议：记录完整调用元组，断言 `values == [("0", "first ✔")]`、`current == "0"`（或按桩数据的实际值），并断言第二次 `show_panel` 的 `initial` 仍为 1。

3. tests/test_cli_help.py:148-168 — 固定 `await asyncio.sleep(0.1)` 后直接读 `frames[-1]`。
   - 首帧晚于 0.1s 时 `frames` 为空（IndexError），或读到上一段的旧帧；同文件的 resume 用例已提供 `wait_until` 这种就绪等待。
   - 建议：改为 `await wait_until(lambda: "general" in frames[-1])` 一类谓词等待，切换标签与滚动后同样处理。

4. tests/test_cli_resume.py:142-192 — 未覆盖规格明文的空态与预览上限。
   - docs/ui.md:254 要求无结果时显示 `No matching options`；现有搜索用例只覆盖有匹配的情况。预览的“单条消息 200 字符截断”（`PREVIEW_TEXT_LIMIT`）也没有断言。
   - 建议：补一条输入不存在关键词的用例，断言空态文案、Enter 不返回会话；再补一条超长消息预览，断言截断后仍按 `user:`/`assistant:` 分行且不越出边框。

5. tests/test_cli_commands.py:1018-1082、1280-1318 — 取消路径的归属未覆盖。
   - `/effort` 两个用例只覆盖“保存默认”和“仅本会话”，没有 `choose_effort` 返回 `None` 的 Esc 取消；Config 的布尔/枚举用例也只覆盖选择成功，没有“Esc 关闭面板不撤销”（docs/ui.md:247）。
   - 建议：补 `/effort` Esc（断言 `settings.effort`、`session.reasoning_effort`、保存文件都不变）与 Config 面板 Esc（断言设置值与文件不变、不遗留运行中状态）两条。

6. tests/test_cli_help.py:123-140、74-90 — 窄终端与别名过滤的覆盖偏窄。
   - 窄终端用例只验证正文内容折行，没有覆盖 §3.1 要求的“面板标签名与按键提示按显示宽度折行”；commands 页用例用的是两项的自造映射，天然绕过了别名过滤，因此没能发现第 2 条必须修复。
   - 建议：补一个窄宽度下的真实 `show_panel`（断言标签行与 `PANEL_TEXT_KEY_HINT` 不超宽、不丢字）；commands 页用例加入 `/tasks` 与 `/todos` 的别名对。

## 结论

- 结论：不通过。`tests/test_cli_commands.py` 的 M2-C2 新增用例有两处可静态确认的失败/失效：保存类断言读旧版只读设置文件，`/help` 断言要求列出别名；其余 `test_cli_resume.py`、`test_cli_panels.py`、`test_cli_help.py`、`test_terminal_models.py` 的接口与当前实现一致，未发现必失败断言，但存在上述覆盖与断言强度问题。
- 已检查的状态与断点：
  - 五个测试文件的全部新增用例，无 skip/xfail；逐条核对了参数化（`/status`、`/info`、`/config`、`/settings`、`/usage`、`/cost`）与 Esc/取消分支。
  - 依赖接口与实现一致：`TerminalInput.show_panel/choose/choose_model/choose_effort/set_theme/columns/pause`、`format_selector_fragments`、`PANEL_TEXT_KEY_HINT`；`CommandController.dispatch/_settings_panel/_change_config/_status_lines/_todos_panel/_help_panel/_custom_commands/sync_todos/todo_snapshot/choices/remember`；`cli_panels` 的 `status_lines/config_rows/usage_lines/context_cells/context_view/theme_choices/interactive_panels`；`cli_help` 的 `help_tabs/general_lines/commands_lines/custom_command_lines/todo_lines/todos_tab/wrap_lines`；`SessionService.entries/info/rename` 与 `SessionLog.create/append/close`；`terminal_models.gateway_model_options/model_completion_ids/uses_model_catalog/prepare_model_selection/set_effort`；`terminal_commands.COMMANDS/COMMAND_ALIASES/command_entries`；`settings_store.settings_path/legacy_settings_path/update_settings`。
  - 取消与出错路径：`/theme` 与 Config 枚举的 Esc、`/effort` 的仅本会话分支、`/model` 目录 503/业务码/无 chat/条目缺字段四种失败、`/help` 与 `/resume` 的 Esc 关闭、todos/tasks 非交互文本输出；失败路径均未打开选择器、未留下目录缓存。
  - 用户文件与凭据：网关夹具只把虚构 token 写入 `tmp_path`，并断言错误文本不含 `fixture-access-token`；没有读取真实凭据、日志或工作区外路径，未触发外部命令，符合 docs/data-model.md §6 的测试侧要求。
  - 对外契约：`COMMANDS` 帮助目录与 ACP 共享，第 2 条正是帮助展示口径的问题；其余用例只触碰交互终端组件，未改动 ACP 侧。
- 未检查：按公共要求未运行任何测试、构建或终端程序，以上失败均为对 patch 与当前源码执行路径的静态推导，未实测 Windows 终端下的时序；未读取 M2-A/M2-B 的 patch，只按当前工作区源码核对接口；ACP 消费方未展开检查。
- 决策与口径：设置路径按 D28（`settings.json` 新写入、旧文件只读）判断；`/tasks` 无参数打开 Todos 面板是 D77 的决定，D88 与 docs/ui.md:259 已改为后台任务面板，但实现尚未切换，故不计为本次缺陷，4b 落地时 `test_tasks_without_arguments_opens_the_same_todos_panel` 需同步改写。
- 其他观察（不作修复项）：M2-C2 patch 的 `_PanelTerminal` 与 `/effort` 用例的 `SimpleNamespace` 没有 `input_mode`，而当前工作区 `_panels_available` 会读取该属性；当前测试文件已由 M3-C 补上 `input_mode="modern"`。这是 M3-C 接线引入的接口变化，不是 M2-C2 基线的问题，但若按当前源码单独回放该 patch，会先触发 `AttributeError`。测试还依赖 `controller._todos`、`_permission_negotiator`、`session._terminal_model_catalog`、`original._client` 等私有成员，实现重构会连带改测试，属于耦合度说明而非规格违反。

REVIEW-DONE

---

**分片 M2-D**

# M2-D 审查结果（其余测试与文档）

## 必须修复

1. tests/test_cli_slash_menu.py 新增的两个用例要求菜单列出 `/todos`，与规范名过滤冲突（m2-d.patch:594-622）
   - 现状：`test_todos_command_follows_help_in_the_slash_menu` 断言 `names[:2] == ["/help", "/todos"]`（patch:602），`test_todos_is_listed_when_filtered_by_its_prefix` 断言 `"/todos" in names`（patch:618）。当前命令目录里 `/todos` 是 `/tasks` 的别名：`CommandSpec("/tasks", ..., ("/todos",))`（box_agent/terminal_commands.py:42），`COMMAND_ALIASES`/`COMMANDS` 同时包含两者（99-103），`command_entries()` 过滤“目标仍在 commands 中”的别名（116-122），`_slash_menu_items` 直接使用它（box_agent/cli_input.py:398-402）。因此菜单项只有 `/tasks`，不会出现 `/todos`；`/` 下过滤别名后的前两项是 `/help`、`/status`（terminal_commands.py:17-18），不是 `/help`、`/todos`。
   - 触发场景：运行这两个 pipe-input 用例；第一个在 `names[:2]` 断言失败，第二个在 `"/todos" in names` 失败（`expected_matches("to")` 本身会算出 `/tasks`）。实际输入 `/to` 时会出现 `/tokens`、`/tasks`、`/tools` 等规范名，仍没有 `/todos`。
   - 修复建议：改为断言 `"/tasks"` 且 `"/todos" not in names`；再补一条输入完整别名 `todos` 的用例，断言匹配结果为 `["/tasks"]`（当前工作区 tests/test_cli_slash_menu.py:510-538 已这样改）。若产品意图是让 `/todos` 成为独立规范命令，则需改 `COMMAND_SPECS` 并同步 `/help` 与文档，而不是只改测试。
   - 备注：当前工作区已修正这两个用例；patch 快照仍是旧版本。

2. tests/test_cli_experience_process.py 新增断言读取旧版只读设置文件，用例会 FileNotFoundError（m2-d.patch:256）
   - 现状：用例先执行 `settings set effort high`（patch:244），再断言 `home/config/cli-settings.json` 的 effort 为 high（patch:256）。`settings set` 经 `save_settings` → `_persist_settings` → `settings_store.update_settings(scope="user")` 写入 `settings_path(..., scope="user")`，即 `<BOX_AGENT_HOME>/settings.json`（box_agent/cli_settings.py:172-184；box_agent/settings_store.py:30-36、135-151）。`config/cli-settings.json` 只作为旧文件读取基线（settings_store.py:39-40、144-145），从不在保存时写入；docs/data-model.md:21 也写明它“只读兼容；新写入使用 settings.json”（§3.1）。
   - 触发场景：`test_real_unchanged_model_does_not_hide_an_invalid_configured_effort` 的两个参数化分支；保存成功后该旧路径不存在，`read_text` 抛 FileNotFoundError；即使夹具预置该文件，也读不到新写入的 high。
   - 修复建议：改读 `<home>/settings.json`（当前工作区 tests/test_cli_experience_process.py:630 已这样改），或让 `settings set` 返回实际落盘路径后断言该路径。
   - 备注：当前工作区已修正；patch 快照仍是旧版本。

3. docs/dev-ui.md U24 引用了错误的缺陷编号 B33（m2-d.patch:58）
   - 现状：patch 的 U24 行写“（修 bugs.md B33）”。同一 patch 的 docs/bugs.md 只新增 B32、B34（patch:13-14），基线最后一条是 B31，表内没有 B33；docs/dev-plan1-execution-record.md:161-162 记载 B33 是 D42 的 MCP 观测时间/相同时间流缺陷，并在修复后移出未修表，与 U24 的“模型列表取自网关目录”无关。因此该引用要么指向不存在的条目，要么把另一个缺陷的编号借给了模型目录问题，任务追溯断裂。
   - 触发场景：按 U24 的引用查 bugs.md 的 B33，查不到；查到的历史 B33 是 MCP 时间问题，无法据此确认模型目录缺陷的来源、状态与修复。
   - 修复建议：删除“（修 bugs.md B33）”（当前工作区 docs/dev-ui.md:84 已删除），或为模型目录缺陷登记独立且未被占用的编号，再在 bugs.md 补上对应条目；不要把 B33 复用到另一问题。
   - 备注：当前工作区已修正该引用；patch 快照仍是旧版本。

## 建议修复

1. docs/ui.md 中 Ctrl+O 的三处旧措辞未同步到 §4.10（docs/ui.md:150、166、173）
   - §3.1 已把 Ctrl+O 定义为“打开完整记录视图（§4.10）；视图内再按关闭”（ui.md:56），§4.10 也明确是备用屏幕的全屏视图（ui.md:199-203）；但 §4.4 仍写“Ctrl+O 展开时以 inactive 斜体显示全文”，§4.6 写“Ctrl+O 展开全部”，MCP 折叠行写“Ctrl+O 展开”。这些句子可被读成主屏内原地展开，与新的全屏视图语义不一致，后续实现/验收容易按旧行为检查。
   - 建议：统一改为“Ctrl+O 打开完整记录视图（§4.10），视图内全部展开”一类表述，或明确指向 §4.10；主屏保留的 `(ctrl+o to expand)` 文案可不动，但文档应说明它打开的是视图。

2. tests/test_cli_reopen_state.py 的新用例绕过了真实的待发状态交接（tests/test_cli_reopen_state.py:137-139、158-160、185-189）
   - 三个用例把 `CommandController.take_pending_input` 替换为返回空 `PendingTerminalState` 的 lambda；同一 patch 已给 `start_terminal` 夹具补上 `restore_draft`/`take_draft`（tests/test_cli_startup_attach.py:60-65），注释“夹具里的终端替身没有草稿接口”已不成立。这样 §5.4 要求的“同会话重开保留队列/附件/草稿/重试缓存，显式恢复其他会话或切换工作区时清空并显示数量”（docs/ui.md:239）在这些新用例中没有被验证，交接逻辑回归不会被发现。
   - 建议：删除该 monkeypatch，或注入非空 queued/attachments/draft 后断言同会话重开保留、切换到其他会话清空并输出数量；至少保留一条走真实 `take_pending_input`/`restore_draft` 的用例。

3. D30/D79 的“切回原会话沿用原累计”没有覆盖 A→B→A（tests/test_cli_reopen_state.py:184-198）
   - 现有用例只验证同 ID 重开沿用（`controllers[1].usage is controllers[0].usage`）和切到另一会话重置；没有验证切回第一个会话后累计值仍在，也没有在重开后继续产生用量并断言总量增加。身份断言只能证明对象复用，不能证明累计值在重开后仍正确归属。
   - 建议：补 A→B→A 用例，断言回到 A 时 `usage is`/累计值等于离开前；再在重开后调用一次 `usage_reported`，断言 total 增加而 last 按 main/subagent 规则更新。

4. `/resume` 到另一会话的新用例只断言 permission_mode，未断言恢复后的历史显示（tests/test_cli_reopen_state.py:146-165）
   - `cli.py:4613-4617` 在任意 `SessionSwitch` 上设 `replay_history = False`，切到不同会话时还把 `transcript` 换成空对象；`_replay_resumed_session` 只在 `cli.py:2854-2855` 由该标志控制。这样进程内 `/resume` 的目标会话既不在主屏重放，也不会进入 Ctrl+O 视图的记录，与 ui.md:200“含恢复会话时重放的消息”存在冲突风险。
   - 建议：确认这是否为预期；若不是，切换不同会话时应保留历史重放，并在该用例中断言目标会话的用户/助手消息出现在输出或 transcript 中。该问题属于 cli.py/SessionSwitch 的行为，不在本节 patch 的文件范围，建议交 M2-A/M2-B 的 owner 复核。

5. tests/test_cli_slash_menu.py 的 `expected_matches` 与实现同构，断言强度不足（m2-d.patch:556-582）
   - 该 helper 从 `COMMANDS` 的说明文本反推别名，再按与 `SlashMenu._filter` 相同的“前缀优先、包含其次、忽略分隔符”规则重算期望；它和实现共享同一份命令数据与别名约定，`names == expected_matches("to")` 只能证明两者同构，不能独立证明菜单符合 ui.md §3.2。本次 `/todos` 误判正是靠后面的显式成员断言才发现，而不是靠这行等式。
   - 建议：用 `command_entries(COMMANDS)` 生成期望，或直接断言固定的名称与顺序列表；同时保留“输入别名 `todos` 显示 `/tasks`”这类面向规格的显式断言，避免实现和 helper 一起错时仍通过。

## 结论

- 结论：不通过。按 patch 基线 f262ca71 的版本，以上 3 项必须修复：slash 菜单两个用例会失败、experience_process 新断言会 FileNotFoundError、U24 的 B33 引用无法追溯；当前工作区已分别出现对应修正（tests/test_cli_slash_menu.py:510-538、tests/test_cli_experience_process.py:630、docs/dev-ui.md:84），说明这些问题在后续已处理，但 patch 版本本身不满足验收。
- 已检查的状态与断点：
  - 文档：docs/ui.md §3.1、§4.3、§4.4、§4.6、§4.9、§4.10、§5.1–§5.5；docs/dev-ui.md U10–U17、U24；docs/decisions.md D26–D33；docs/bugs.md 新增 B32/B34 与删除 B28。D26–D33 在 patch 基线与已有 D25 连续，无重复；U10–U17/U24 与已有 U01–U09 无重复；B32/B34 与 B01–B31 无重复（B33 仅在 U24 中被错误引用）。当前工作区把同一组决策重编号为 D76–D82 与 D96，属于后续插入 D26–D54 的结果，不是本节 patch 的冲突。
  - 测试与源码接口：`SessionService.entries/list/_snapshot/_entry/info/search/latest`（box_agent/session_control.py:205-314）；`CommandController.take_pending_input`、`PendingTerminalState`、`usage`；`_apply_startup_effort`、`_session_usage_accumulator`、`_replay_resumed_session`、SessionSwitch 现代/legacy 分支（box_agent/cli.py:2596-2674、2854-2855、3456-3460、4099-4116、4613-4630）；`UsageAccumulator/usage_lines`；`context_breakdown/configure_context`；`TranscriptView.visible_lines/close_active_view`；`command_entries/_slash_menu_items/SlashMenu._filter`；`settings_store.settings_path/legacy_settings_path/update_settings`。
  - 状态归属：新会话、同会话重开、切换到其他会话、切换工作区、`/permissions` 后权限模式沿用、用量累加（main/subagent）、会话日志缺少 assistant message 字段、55 个会话下 entries 不限条数与 list 50 条上限、context 自动压缩开/关/超触发线/超上限、shell 模式下 Ctrl+O 打开/关闭记录视图、交互与无头 effort 回落。
  - 对外契约与数据：本节改动只涉及测试与文档，未改变 CLI/ACP 的接口字段；ACP 侧未发现 `SessionService.entries/list` 的消费方；测试使用临时 home/workspace，不读取真实凭据、日志或工作区外路径，未引入外部命令执行，docs/data-model.md §6 未受影响。
- 未检查：按公共要求未运行 pytest、构建或真实终端，以上失败均为对 patch 与当前源码执行路径的静态推导；未读取 M2-A/M2-B/M2-C 的 patch，只按当前工作区源码核对接口；patch 与当前工作区存在版本差（`/todos` 菜单、settings 路径、U24 引用已在后续变化），本报告按 patch 基线语义审查，未把后续 D88 等产品决策算作缺陷；docs/ui-checklist.md 是更早基线（714f972）的对照表，仍把 Ctrl+O 记为展开/折叠，不在本节范围，未列为问题；legacy 输入分支（cli.py:3456-3460）未设置 `switch.permission_mode`，但当前 `run_agent` 只由 cli.main 以非 None 的 cli_options 调用，该分支不可达，未列为必须修复。

REVIEW-DONE

---

**分片 M3-A**

# M3-A 审查结果（box_agent/cli_statusline.py、tests/test_cli_statusline.py、box_agent/cli_rules_panel.py）

## 必须修复

1. [cli_statusline.py:120-121](../../box_agent/cli_statusline.py#L120-L121) — effort 为模型默认时仍发送 `{"level": "default"}`，违反 interfaces.md §20「模型默认时省略 `effort`」。
   - 现状：`build_status_line_payload` 只判断 `if effort:`，不做哨兵值归一化。唯一调用方在 [cli.py:3788-3795](../../box_agent/cli.py#L3788-L3795) 传入 `controller.settings.effort`，而 `CLISettings.effort` 接受任意非空字符串 [cli_settings.py:62-65](../../box_agent/cli_settings.py#L62-L65)。
   - 触发场景：`/effort default`（[cli_commands.py:1028-1031](../../box_agent/cli_commands.py#L1028-L1031) 选到 `default` 后 `remember(effort="default")`）、`/settings` Config 页选 `Provider default`（[cli_commands.py:635-643](../../box_agent/cli_commands.py#L635-L643) → `apply_setting` → `remember`），或 `settings set effort default` 写入用户设置后启动（[cli.py:3668-3672](../../box_agent/cli.py#L3668-L3672) 调 `_apply_startup_effort`，其中 `default` 视为成功并保留原值 [cli.py:3682-3686](../../box_agent/cli.py#L3682-L3686)）。此后任一刷新（会话开始、助手消息、压缩、权限切换）都会让状态行命令在 stdin 收到 `"effort": {"level": "default"}`。`set_effort` 只把 `"default"` 当模型默认处理 [terminal_models.py:517-520](../../box_agent/terminal_models.py#L517-L520)，并不会把 settings 归为 None。
   - 影响：消费方无法区分「模型默认」与一个叫 default 的具体档位，与 §20 的字段约定冲突；且该值可以持久化到用户设置，不是一次性偏差。
   - 修复建议：在 payload 内把 `None`、空串与 `"default"` 统一视为省略（或在调用方传 `None`），并补一条 `effort="default"` 的断言。

2. [cli_rules_panel.py:166](../../box_agent/cli_rules_panel.py#L166) — `/permissions` 详情把项目/本机 ask、deny 规则显示为 `pending approval`，与列表页及实际生效状态矛盾。
   - 现状：`PermissionRulesRuntime._candidate` 只对 project/local 的 allow 记录批准状态 [permission_rules.py:95-97](../../box_agent/permission_rules.py#L95-L97)，ask/deny 的 `approved` 恒为 False、`active` 为 True；同文件 `_permission_pending` 只在 `decision == "allow"` 时算待批准 [cli_rules_panel.py:50-61](../../box_agent/cli_rules_panel.py#L50-L61)，列表页因此不显示标记；但 `_permission_detail_lines` 只看 `entry["approved"]`，于是 Ask/Deny 页的详情显示 `Approval: pending approval`。
   - 触发场景：项目 `.box-agent/settings.json` 配 `"permissions": {"deny": ["Bash(rm:*)"]}`（或 ask），打开 `/permissions` → Deny/Ask 页 → Enter 进入详情。
   - 影响：详情声称一条正在生效的 deny/ask 规则待批准，而该详情又没有可批准的动作（`_rule_actions` 对非 allow 返回空 [cli_rules_panel.py:185-193](../../box_agent/cli_rules_panel.py#L185-L193)），用户会误判规则未生效。
   - 修复建议：按 `decision`/`active` 分支输出（allow 未批准才写 `pending approval`，ask/deny 写 `not required` 或同等说明），并补一条项目 deny 规则的详情断言（面板用例在 M3-B 的 tests/test_cli_rules_panels.py，本条只指源码缺陷）。

## 建议修复

1. [cli_rules_panel.py:77](../../box_agent/cli_rules_panel.py#L77)、[98-105](../../box_agent/cli_rules_panel.py#L98-L105)、[172-181](../../box_agent/cli_rules_panel.py#L172-L181) — 多行命令 Hook 与诊断文本未清理换行就进入单行列表与边框行。
   - 现状：`CommandHookRuntime._entries` 只拒绝空命令与 `\0` [command_hooks.py:105-106](../../box_agent/command_hooks.py#L105-L106)，命令可以含 `\n`；`_hook_entry_label` 只按 60 列截断，`_hook_detail_lines` 的 `Command:` 行和 `_hook_diagnostics` 的 `stderr` 都原样拼接。`format_selector_fragments` 把每个选项、每行文本作为单一片段渲染 [cli_input.py:995](../../box_agent/cli_input.py#L995)、[1012-1017](../../box_agent/cli_input.py#L1012-L1017)，而仓库其他单行输出处（`format_queued_messages`、`format_task_list`）都显式把换行替换为空格 [cli_input.py:894-896](../../box_agent/cli_input.py#L894-L896)、[916](../../box_agent/cli_input.py#L916)。
   - 建议：进入面板前把标签、详情行与诊断行中的 `\n`/`\r` 统一替换为空格；完整命令在详情页仍可整段显示。

2. [cli_statusline.py:164](../../box_agent/cli_statusline.py#L164) — POSIX 上未按 Bash 工具的方式使用登录 shell。
   - 现状：Bash 工具在 `_use_login_shell` 为真时用 `[shell, "-l", "-c", ...]` [bash_tool.py:1227-1233](../../box_agent/tools/bash_tool.py#L1227-L1233)，而 `_shell_arguments` 直接 `[shell, "-c", command]`；`_init_shell_process(..., None, None, None)` 使 `_use_login_shell` 保持 True [bash_tool.py:1031-1032](../../box_agent/tools/bash_tool.py#L1031-L1032)。
   - 影响：只在登录 profile 中加入 PATH 的命令（nvm、asdf、conda 等）在 `!` 模式可用，在状态行里找不到可执行文件；按 ui.md §5.6 这类失败是静默清空，用户难以察觉原因。
   - 建议：按 `runner._use_login_shell` 复用 `-l` 与 Bash 工具一致，或在 interfaces.md §20 明确状态行不加载登录 profile。

3. [cli_statusline.py:364-366](../../box_agent/cli_statusline.py#L364-L366)（`_reap` 见 [206-223](../../box_agent/cli_statusline.py#L206-L223)）— 回收阶段的异常会跳过 `_apply`，状态行保留上一次内容并留下未取回的任务异常。
   - 现状：`finally` 里 `await _settle(_reap(launch))`，只有 `_reap` 自己吞 `TimeoutError`；Windows 路径 `BashTool._terminate_process_tree` → `WindowsCommandJob.terminate()`，进程枚举失败会抛 `OSError` [bash_windows_job.py:97-99](../../box_agent/tools/bash_windows_job.py#L97-L99)、[181](../../box_agent/tools/bash_windows_job.py#L181)。异常从 `finally` 抛出后 `_apply` 不执行，`_start` 只注册了 `_tasks.discard`，没有取回异常 [cli_statusline.py:330-334](../../box_agent/cli_statusline.py#L330-L334)。
   - 影响：一次回收失败后显示内容停在旧值，与 §5.6「超时/非 0/无输出清空」的状态归属不一致；事件循环关闭时还可能出现 “Task exception was never retrieved”。
   - 建议：把 `_apply` 放进 `finally`（或用 `except Exception` 包住回收调用），并在 `_start` 的 done 回调中取回异常。

4. [cli_statusline.py:95](../../box_agent/cli_statusline.py#L95)、[111](../../box_agent/cli_statusline.py#L111) 与 [cli.py:3788-3795](../../box_agent/cli.py#L3788-L3795) — `workspace.project_dir` 恒等于 `current_dir`。
   - 现状：`build_status_line_payload` 有 `project_dir` 参数，但唯一调用方不传，永远回落到 workspace；interfaces.md §20 把「工作区、项目根」列为两个字段。
   - 建议：由调用方按实际项目根（例如仓库根，与 data-model.md §3.6 的信任键口径一致）传入；若产品上不区分，请在 §20 写明两者相同，避免消费方据此定位项目配置。

5. [cli_statusline.py:36](../../box_agent/cli_statusline.py#L36) 与 [cli_input.py:826-843](../../box_agent/cli_input.py#L826-L843) — 输出只按 64KiB 截断，不限制显示行数。
   - 现状：`OUTPUT_LIMIT` 是字节上限，`clean_status_line_output` 返回全部行，`format_status_line` 只按宽度截断每行，容器为 `Window(..., dont_extend_height=True)` [cli_input.py:1459-1462](../../box_agent/cli_input.py#L1459-L1462)。
   - 触发场景：用户把 statusLine 配成 `seq 20000` 一类命令，64KiB 以内仍有上万行，布局高度远超终端行数。
   - 建议：显示前限制行数（保留前 N 行并加省略标记），或在文档规定状态行最多行数。

6. [cli_rules_panel.py:116-119](../../box_agent/cli_rules_panel.py#L116-L119)、[146-147](../../box_agent/cli_rules_panel.py#L146-L147) — 配置诊断被做成可选中项，列表页按键提示却是 Enter to confirm；选中后只是 `continue` 重开面板，没有任何反馈。
   - 建议：诊断按只读页首文本处理（与无条目时的 `lines` 分支一致），或在选中诊断时给出可读提示。

7. [tests/test_cli_statusline.py](../../tests/test_cli_statusline.py) — 覆盖缺口与弱断言：
   - [106-131](../../tests/test_cli_statusline.py#L106-L131) 只在 user 层同时存在的情况下写 project/local/legacy，未分别覆盖「只有 local 层」与「只有 legacy_user 层」时 `load_status_line_config` 返回 None；data-model.md §3.1 的「项目与本机层的同名键保留但不执行」目前只有 project 一层被单独验证。
   - [157-195](../../tests/test_cli_statusline.py#L157-L195) 未覆盖 `effort="default"`（见必须修复 1）；[172](../../tests/test_cli_statusline.py#L172) 把 `project_dir == current_dir` 固化为期望，掩盖了建议 4 的差异。
   - [524-539](../../tests/test_cli_statusline.py#L524-L539) 的 Controller 桩忽略 `name`，`key="agent"` 的用例实际仍只改 `permission_mode`；没有用例验证「改其他设置且模式不变时不刷新」，也没有验证包装后的 `apply_setting` 仍接受 `activation` 关键字（真实签名见 [cli_commands.py:785-786](../../box_agent/cli_commands.py#L785-L786)）。
   - ui.md §5.6「配置了状态行时不显示 `? for shortcuts`」没有用例；实现在 `format_footer_line` 的 `status_line_configured` [cli_input.py:789-805](../../box_agent/cli_input.py#L789-L805)。

## 结论

- 未运行任何测试、构建或终端程序（按公共要求禁止）；以上均为对 `m3-a.patch` 与当前工作区源码的静态对照。必须修复 2 的可触发性由配置格式与运行时状态推导，未实机打开面板；建议 3 的 Windows `OSError` 分支与建议 5 的真实布局表现未实测。
- 已检查的状态与断点：
  - 状态行：未配置（返回 None，不安装刷新回调）、已配置但无输出（`_lines` 为空、容器隐藏、footer 保留配置态）、成功多行/ANSI/padding、非 0、无输出、超时、被新触发取消（`_generation` 守卫，旧结果不落屏）、`close()` 取消并等待回收、权限模式切换（`/permissions` 面板、Shift+Tab、`/agent`、计划批准都经 `apply_setting`）、会话开始与 `/compact` 触发 [cli.py:3858-3859](../../box_agent/cli.py#L3858-L3859)、[3935-3936](../../box_agent/cli.py#L3935-L3936)。
  - 字段：`session_id`、`cwd`、`version`、`model.id/display_name`、`workspace.current_dir/project_dir/added_dirs`、`context_window.*`、`effort.level` 与 interfaces.md §20 逐项对照；`context` 来自 `context_status` [context_control.py:94-110](../../box_agent/context_control.py#L94-L110)，`context_window` 优先、缺省回落 `input_limit`，无估算时两个占比为 null；`model` 取 `session.config.llm.model`，`set_model` 成功时同步该值 [terminal_models.py:413-422](../../box_agent/terminal_models.py#L413-L422)；`added_dirs` 来自会话附加目录。
  - 规则面板：数据全部来自 `manage_session_rules` 的 `list()` 快照 [permission_rules.py:100-103](../../box_agent/permission_rules.py#L100-L103)、[command_hooks.py:145-151](../../box_agent/command_hooks.py#L145-L151)，字段与详情/标签一致；Mode/Allow/Ask/Deny、Hooks 单页与 `Python hooks` 组、`No rules`/`No hooks configured`/`pending approval` 文本与 §5.6 一致；Approve/Revoke 先重新 list 取当前指纹再走 `manage_session_rules`，与 `/permissions rules`、`/hooks commands` 同一路径 [cli_commands.py:1472-1489](../../box_agent/cli_commands.py#L1472-L1489)；面板自身不拼接、不写入任何规则文件路径，写盘只在 approvals store，失败由 runtime 回滚 [permission_rules.py:143-157](../../box_agent/permission_rules.py#L143-L157)、[command_hooks.py:165-192](../../box_agent/command_hooks.py#L165-L192)，没有覆盖、误删或越界写入用户设置文件的路径。
  - 取消/出错：`show_panel` 的 Esc 与 Ctrl+C 都返回 None，逐层返回、第一层关闭；动作异常由 `except Exception` 捕获并 `print("Error: ...")` 后重开面板，不吞 CancelledError。
  - 对外契约：statusLine 只在现代输入的 `_run_interactive_terminal` 接线，兼容循环、无头与 ACP 不引用 `cli_statusline`；面板经 `_panels_available()`（`input_mode == "modern"`）进入 [cli_commands.py:562-565](../../box_agent/cli_commands.py#L562-L565)，非交互保持文本输出。
  - 用户文件/凭据：状态行只读 `<home>/settings.json`，stdin 不含凭据；面板只显示规则与 Hook 配置文本；测试写入的 `Path.home()` 由 conftest 的 `_isolated_user_state` 每个用例重定向到临时目录 [conftest.py:45-51](../../tests/conftest.py#L45-L51)，不会触碰真实用户设置。
- 未检查/未能确认：`controller.context_info()` 的缓存键 [cli_commands.py:542-547](../../box_agent/cli_commands.py#L542-L547) 是否在助手消息写入历史的同一时刻更新——若刷新触发早于消息入栈，一次刷新可能沿用上一轮估算，需要运行时确认；Windows Job 回收失败的实际概率；真实终端下多行状态行与多行 Hook 命令的渲染结果（未启动终端）。
- 其他观察（不作修复项）：`cli_input.format_status_line` 属于 M2-A，本节的测试覆盖它；`/permissions`、`/hooks` 面板的用例在 M3-B 的 tests/test_cli_rules_panels.py，本节未评审该文件的断言质量。`clean_status_line_output` 只保留 SGR、丢弃 OSC/CSI/DCS 等控制序列，与 §20「原样显示」存在字面差异，但属于终端注入防护且 ui.md §5.6 只要求支持 ANSI 颜色，不作为问题；`COLUMNS`/`LINES` 仅在传入 `size` 回调时设置，生产调用方始终传入 [cli.py:3797](../../box_agent/cli.py#L3797)，不单独报告。

REVIEW-DONE

---

**分片 M3-B**

# M3-B 审查结果（box_agent/cli_mcp_panel.py、cli_memory_panel.py、cli_agents_panel.py、tests/test_cli_manage_panels.py、tests/test_cli_rules_panels.py）

## 必须修复

1. box_agent/cli_memory_panel.py:113-133（重点 116、124-125）— `Edit` 的正文副本以文本模式写入、以通用换行读回，CRLF 来源在“什么都没改”时也会被写回，Windows 上还会插入空行。
   - 现状：第 116 行 `os.fdopen(handle, "w", encoding="utf-8")` 使用默认 `newline=None`，Windows 上把 `\n` 写成 `\r\n`，源文件里的 `\r\n` 于是变成 `\r\r\n`；第 124 行 `path.read_text(encoding="utf-8")` 走通用换行，把 `\r\r\n` 读成 `\n\n`、把 `\r\n` 读成 `\n`。因此第 125 行 `edited == content` 对 CRLF 来源永远为假，即使用户没有改动，也会执行第 127 行的写回；`project_instructions.write_source` 直接 `content.encode("utf-8")` 落盘（box_agent/project_instructions.py:486），不会纠正行尾。结果是：Windows 上写回带空行的正文，其他平台把 CRLF 静默改成 LF。
   - 触发场景：工作区 `AGENTS.md` 为 Windows 默认 CRLF 行尾 → `/memory` → 选中该来源 → `Edit` → 在记事本里直接关闭（不保存）→ 文件被写回；Windows 上每行之间多出空行，其他平台上行尾由 CRLF 变成 LF。
   - 修复建议：副本写入与读回都关闭换行翻译（`os.fdopen(handle, "w", encoding="utf-8", newline="")`，读回用 `open(path, encoding="utf-8", newline="").read()`），或直接按 `content.encode("utf-8")` / `path.read_bytes()` 做字节比较与回写；补一条“CRLF 来源不改动时写回原字节、不触发 write”的测试。

2. box_agent/cli_agents_panel.py:97 — `tools: []` 显示为 `Tools: all`，与该 Agent 的实际执行权限相反。
   - 现状：`entry.tools` 为空元组时走 `else 'all'`，把 `None`（继承全部）和 `()`（显式空列表）混为一谈。`AgentProfile` 接受 `tools: []`（box_agent/agent_profiles.py:61-64 只校验元素，不禁止空列表）；执行路径 `_profile_allows` 在 `tools is not None` 时用空集合求交，除 `tool_search`/`call_tool` 外全部拒绝（agent_profiles.py:266-269），`profile_run_options` 也因 `tools is None and mcp_servers is None` 不成立而安装 `_ProfileRunHook`（agent_profiles.py:356-359）。
   - 触发场景：在用户或项目 Agent 定义里写 `"tools": []`（如 `{"name": "locked", "tools": []}`）→ `/agents` → 选中 `locked` → 详情显示 `Tools: all`，实际该 Agent 没有任何工具权限。
   - 修复建议：改为 `"all" if entry.tools is None else (", ".join(entry.tools) or "none")`，并补一条 `tools: []` 的详情断言。

3. box_agent/cli_memory_panel.py:88-96 — `View` 丢弃 `read` 返回的 `diagnostics`，超过 64 KiB 或非法 UTF-8 的来源显示为 `(empty)`，把非空文件呈现为空。
   - 现状：`project_instructions._load` 对超过 `MAX_INSTRUCTION_FILE_BYTES` 的来源返回 `content=None`、`revision=None`、`editable=False`，并记 `PROJECT_INSTRUCTION_SIZE_LIMIT`（project_instructions.py:294-299）；非法 UTF-8 返回 `content=""` 并记 `PROJECT_INSTRUCTION_ENCODING`（:307-311）；`read_source` 把这些诊断放在响应的 `diagnostics` 里（:474-480）。面板只取 `content`，空串落到 `[EMPTY_BODY]`。
   - 触发场景：工作区放一个 65537 字节的 `AGENTS.md`（或含非法 UTF-8 字节的 `AGENTS.md`）→ `/memory` → 选中（显示 `read-only`）→ `View` → 正文只有 `(empty)`，用户看不到“超出 64 KiB / 编码非法”以及 interfaces.md:629 要求的“read 明确报告大小和上限”报告；指令图超过 512 KiB 时同样如此。
   - 修复建议：`View` 先列 `result["diagnostics"]` 的 `message`（至少对 `SIZE_LIMIT`/`ENCODING`/`TOTAL_LIMIT` 明确提示大小与上限），仅在无正文且无诊断时显示 `(empty)`；来源列表也可附一条诊断摘要。

## 建议修复

1. box_agent/cli_mcp_panel.py:146-153、163-171 — 面板把所有状态行硬编码为 `user`/`project`，丢弃服务返回的归属，导致非这两种来源的 `Enable`/`Disable` 必然失败。
   - 现状：用户段直接 `scope="user"`，忽略 `mcp_status` 返回的 `owner`（terminal_mcp.py 的 `mcp_status` 会带出 `system`/`connector` 归属）；项目段把 `project_mcp.list()` 的每一行都标成 `"project"`，而该列表还包含 `--mcp-config` 注入的 session 来源（project_mcp.py:209-223 把 `explicit_sources` 的 scope 设为 `"session"`、`approved=True`，project_mcp.py:246-248 的返回行里没有 scope 字段）。
   - 触发场景 A：`box-agent --mcp-config extra.json` 启动 → `/mcp` → 该服务器出现在 `Project` 组且带 `Disable`；执行后 `ProjectMCPRuntime.manage` 因 `current.scope != "project"` 抛出 `SettingsConflictError("MCP configuration changed; reload before approving it")`（project_mcp.py:447-449），面板只显示这条与该操作无关的错误；详情里的 `Transport` 也因 `manage_mcp(..., "list", scope="project")` 只读 `.mcp.json` 而显示 `unknown`。
   - 触发场景 B：宿主设置 `BOX_AGENT_SYSTEM_MCP_CONFIG_PATH`/`BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH` 时（box_agent/tools/mcp_sources.py 支持的 Officev3 模式），`mcp_status` 会连同 `owner` 为 `system`/`connector` 的服务器一起返回；面板把它们列进 `User` 组并给出 `Disable`/`Enable`，`manage_mcp` 用户路径以 `definition.owner != "user"` 拒绝并报 “This MCP server is managed by its host”（terminal_mcp.py:213）。
   - 修复建议：按归属过滤/分组——用户组只收 `owner == "user"`，项目组只收 `scope == "project"`；session 来源与宿主管理的服务器不提供 `Enable`/`Disable`（或单列且只保留可用的 `Reconnect`/`View tools`）。若必须区分 session 来源，应先把 `scope` 加进 `project_mcp.list()` 的契约，而不是依赖 `sourcePath` 前缀。

2. box_agent/cli_mcp_panel.py:212（配合 :203）— 详情循环刷新列表的 `collect_entries` 不在 `try` 内，服务错误会让面板直接退出。
   - 现状：列表层的 `collect_entries` 包在 `SERVICE_ERRORS` 里（:188-192），但 `_open_server` 每轮重新采集（:212）没有；`mcp_panel` 调用 `_open_server` 也没有兜底（:203）。`manage_mcp` 的 `list`/`status` 会重新读 `.mcp.json` 与用户 mcp 配置，解析失败会抛 `ValueError`。
   - 触发场景：详情页打开时，在编辑器里把 `.mcp.json`（或用户 mcp 配置）保存成非法 JSON，然后在详情页执行任一动作（包括关闭 `View tools` 后回到详情）→ 下一轮 `collect_entries` 抛出 `ValueError`，异常穿过 `_open_server`/`mcp_panel` 到命令分发，面板关闭并在主屏打印 `Error: ...`，与 ui.md:263 “失败时显示一行错误原因并停留在面板”不符。
   - 修复建议：把 :212 的采集纳入同样的 `SERVICE_ERRORS` 处理（置 `notice = f"Error: {error}"` 后继续展示详情，或退回列表），或在 `mcp_panel` 的 `_open_server` 调用处兜底。

3. box_agent/cli_mcp_panel.py:240-242 — 动作结果只看 `success`，忽略 `connected`/`reason`，全局关闭 MCP 时提示 “Reconnected”。
   - 现状：`manage_mcp` 的用户 `reconnect`/`enable` 在 `config.tools.enable_mcp` 为假时返回 `{"success": True, "connected": False, "reason": "MCP is disabled in configuration"}`（terminal_mcp.py 用户分支），面板把它当成功，返回 `Reconnected`/`Enabled`。
   - 触发场景：用户配置 `tools.enable_mcp: false` → `/mcp` → 选中任一服务器 → `Reconnect` → 面板显示 `Reconnected`，实际没有建立连接；`Enable` 同理。
   - 修复建议：`connected is False` 时把 `reason` 作为一行错误提示；`enable` 还可结合返回的 `servers` 判断是否真的启用。

4. box_agent/cli_memory_panel.py:144-151 — 正文页 Esc 回到来源列表而不是详情，跳过了“返回上一层”。
   - 现状：`_memory_detail` 在 `View` 后直接 `return`，`memory_panel` 下一次循环重新显示来源列表；MCP 面板的 `View tools` 关闭后回到详情（cli_mcp_panel.py:223-226），两处行为不一致。
   - 触发场景：`/memory` → 选中来源 → `View` → Esc：按 ui.md:263 应回到该来源的详情页，实际回到来源列表。
   - 修复建议：`_memory_detail` 在 `View`/`Edit` 返回后重新 `show_panel` 详情，或 `memory_panel` 在正文页返回时重进详情。

5. tests/test_cli_manage_panels.py:134、171、250、268 与 tests/test_cli_rules_panels.py:404 — 标题/空态断言使用实现常量，与 ui.md §5.6 原文同义反复。
   - 现状：`MCP_TITLE`、`NO_SERVERS`、`AGENTS_TITLE`、`NO_AGENTS`、`NO_MEMORY` 都从实现导入后再断言；ui.md:265、269 给出了 `/mcp`、`/memory` 的字面值（`MCP servers`、`No MCP servers configured`、`No memory files`）。常量若被改错（例如 `MCP_TITLE` 改成 `MCP`、`NO_SERVERS` 改成 `No servers`），这些用例仍然通过。
   - 触发场景：修改 `cli_mcp_panel.MCP_TITLE` 或 `NO_SERVERS` 的字面值，`test_mcp_panel_groups_user_and_project_servers`、`test_mcp_panel_shows_the_empty_state` 不会失败。
   - 修复建议：每类面板至少保留一条按 ui.md 原文写死的断言（标题与空态各一处），其余用例再复用常量。

6. 测试覆盖缺口（tests/test_cli_manage_panels.py、tests/test_cli_rules_panels.py）：
   - `View tools` 仅已连接的规格行为（ui.md:265）只测了 connected，没有 failed/disabled 时不出现该动作的用例；
   - `Disable`（用户/项目）没有用例，`Reconnect` 只测了用户作用域；
   - memory `Edit` 没有编辑器非 0 退出、CRLF 来源往返、超大/不可读来源 `View` 的用例；`test_memory_edit_reports_a_revision_conflict_without_overwriting`（test_cli_rules_panels.py:447-467）只断言尝试写入的内容，没有断言源文件未被改写；
   - 详情页刷新失败（建议 2）没有用例；
   - tests/test_cli_manage_panels.py:33-53 的 `_FakeTerminal` 用同一个 `results` 队列驱动 `choose` 和 `show_panel`，`len(panel_calls)` 一类断言依赖调用顺序而非行为，建议分开队列或按标题/内容断言。

## 结论

- 未运行测试、构建、开发服务器或监听端口的程序（按公共要求禁止）；以上结论均为对 `m3-b.patch` 与当前工作区源码的静态对照；CRLF 往返一条依据 Python 文本模式/通用换行语义推定，未在真实 Windows 终端复核。
- 已检查的状态与断点：
  - 三个面板的列表、详情、动作、空态、失败提示与 Esc 返回路径；`mcp_panel`/`_open_server` 的循环结构；`_run_action` 的三种动作与 `manage_mcp` 的用户/项目分支。
  - 动作路径一致性：`/mcp` 的 enable/disable/reconnect（用户与项目）都走 `terminal_mcp.manage_mcp`；`/agents` 的 `Use in this session` 走 `dispatch("/agent <名称>")`、`Set as default` 走 `asave_settings({"agent": ...})`，与 `/agents default` 使用同一保存服务；`/memory` 的 read/write 走 `manage_project_instructions`，写回带 `expected_revision`，与 `/memory instructions` 相同。
  - 空闲/审批/指纹：MCP 动作由 `manage_mcp` 的 `_idle`/`manage_session_mcp_project` 检查，项目 `enable` 先 reload 再按当前指纹 approve；memory 写由 `session_configuration_change` 加 `write_source(expected_revision)` 检查；面板本身没有绕过这些检查的写入路径（MCP 面板不直接写配置，记忆面板只经服务写）。
  - 设置写入：`Set as default` 只写 `agent` 键，经 `cli_settings.asave_settings` 的 `update_settings` 合并与 `CLISettings` 校验，保留设置文件其他字段，符合 docs/data-model.md §3.1 的“保留未改动字段”。
  - 凭据：MCP 详情的 `error` 来自 `mcp_status` 的 `_redact_error`（env/headers/URL userinfo）或 `project_mcp` 的 `redact`（env/headers/`${VAR}` 展开，URL query 清空）；面板不显示 `config` 原文，`transport` 只取 type/transport；未发现令牌可能进入界面、日志或错误信息。记忆面板只显示用户自己的指令正文。
  - 记忆文件：`View` 只读；`Edit` 用 `VISUAL`/`EDITOR`（Windows 记事本、其他系统 `vi`）打开系统临时目录的副本，退出后删除；写回带 `expected_revision`，冲突由 `write_source` 拒绝；目标路径由 `project_instructions` 的根目录与符号链接检查约束，面板不拼接任意路径；面板没有删除入口（D85 也未要求）。
  - 取消路径：`show_panel`/`choose` 的 Esc 返回 None；`_edit_source` 的 `finally` 删除临时文件；`asyncio.CancelledError` 不被 `except Exception` 吞掉（但编辑器运行中被取消时 `unlink` 可能因文件仍被占用而抛错，未计入修复项）。
  - 测试：两个文件无 skip/xfail；fake 与真实签名一致（`manage_mcp`、`manage_project_instructions`、`manage_session_rules`、`AgentProfile`、`PanelTab`、`show_panel` 返回 `(tab_index, value)`）；已覆盖分组、状态词、空态、详情字段、动作、失败提示与 Esc。
- 未检查：`docs/interfaces.md §20` 是状态行命令，不描述这三个面板的契约，面板口径按 ui.md §5.6 以及直接调用的 interfaces §14/§15 服务契约对照；ACP 侧不消费面板（`session/mcp`、项目指令走既有服务方法，本 patch 未改服务签名）；未实机运行 `--mcp-config` 与宿主 MCP 来源两种模式；M3-A 的 `/permissions`、`/hooks` 实现细节不在本节范围（只审了本节包含的测试断言）。
- 其他观察（不作修复项）：`docs/decisions.md D85` 已限定管理面板只提供后端已有操作、不含删除；本节实现没有增加新的后端操作或删除入口，与 D85 一致。
REVIEW-DONE

---

**分片 M3-C**

# M3-C 审查结果（面板接线与 M3 相关测试）

范围：`m3-c.patch`（`d586444d^..d586444d`），涉及 `box_agent/cli.py`、`cli_input.py`、`cli_commands.py`、`cli_renderer.py`、`tests/test_cli_commands.py`。
对照：`docs/ui.md` §5.6、`docs/interfaces.md` §20、`docs/decisions.md` D83–D86。

## 必须修复

无。以下四处逐项核对过，未发现可确认触发的正确性、安全、接口契约或数据一致性问题：

- 路由：`/memory`、`/permissions`、`/mcp`、`/agents`、`/hooks` 在 `_panels_available()`（`cli_commands.py:562-565`，即 `interactive_panels()` 且 `input_mode == "modern"`）成立时进面板，否则落到原来的文本/选择器路径；五条分支都在各自子命令分支之前，带参数写法（`/mcp status`、`/agents list`、`/permissions rules …`、`/hooks list|commands …`、`/memory instructions …`、`/memory review`）仍走原路径，与 §5.6「非交互与兼容输入环境保持文本输出，带子命令参数的写法行为不变」一致。
- 返回值契约：`agents_panel` 返回 `CommandOutcome`（其 `Use in this session` 动作会 `dispatch("/agent …")`），`_agents` 用 `return await agents_panel(self)` 透传；其余四个面板实现为 `-> None`，调用处丢弃并由路由返回 `CommandOutcome()`（`handled=True`），与主循环 `elif outcome.handled: continue`（`cli.py:3946-3947`）匹配，不会误入 `/memory`、`/clear` 等后续分支。
- 输入状态归还：五个面板都只经 `TerminalInput.choose` / `show_panel` 进入，二者都在 `pause()`（`cli_input.py:2050-2060`）内，`_ready`/`_pause_depth` 由 `finally` 归还；取消（Esc → `None`）与面板内异常都会退出 `async with self.pause()`，`_pause_depth` 回到 0 后下一轮 `read()` 重新建 prompt（`cli_input.py:1980-2013`）。
- 出错路径：面板内 `ValueError/OSError/RuntimeError` 由 `_run_interactive_terminal` 的 `except (ValueError, KeyError, OSError, RuntimeError)`（`cli.py:4121-4122`）打印后继续循环；`KeyboardInterrupt/EOFError` 走 `break`。面板打开只发生在空闲分发，`during_run`（`cli_commands.py:1285-1303`）不会派发这五个命令，因此不存在「运行中开面板」遗留 `run_handle`/`activity` 状态。

## 建议修复

1. 状态行数据在会话状态被清空或模型/effort 变更后不刷新，会短暂显示旧值。`box_agent/cli.py:3934-3936` 只对 `/compact` 补了触发；`/clear`、`/clear_all`（`cli.py:3948-3956`）会清空 `agent.messages`、`/model`、`/agents` 的 `Use in this session`、`/context` 设置变化都改变 `statusLine` stdin 里的 `context_window.*`、`model.*`、`effort.level`（`docs/interfaces.md` §20），但下一次刷新要等助手消息或压缩。§5.6 只列出「会话开始、每条助手消息、压缩完成、权限模式切换」四个时机，因此不算违约；从数据一致性看建议在同一处对 `/clear`、`/clear_all` 与 `CommandOutcome` 中包含设置变更的分支一并 `status_line.trigger()`（`controller.context_info()` 的缓存键含消息数，触发后能拿到新值）。

2. 本节改动的主体（状态行接线）没有任何测试。`_create_status_line`（`cli.py:3767-3803`）、`_terminal_scope`（`cli.py:3806-3818`）、`/compact` 的触发（`cli.py:3934-3936`）、`renderer.status_refresh` 的赋值与清空（`cli.py:3801`、`3817`；`cli_renderer.py:729`、`1839-1840`、`1901-1902`、`1928-1929`）在本节测试中零覆盖；U19 验收项「非交互不运行」（`docs/dev-ui.md:78`）在接线层也没有用例。新增的用例（`tests/test_cli_commands.py:1822-1890`）只覆盖五条路由与文本回落。建议补一条用临时 user settings.json 的用例：无 `statusLine` 时 `renderer.status_refresh is None` 且 `terminal._status_line is None`；配置合法时两者被设值；作用域正常退出与抛异常两种路径下 `status_refresh` 被清空且 runner 已 `close()`；非法配置只打印错误、不建 runner。

3. 一条用例的断言弱于名称。`tests/test_cli_commands.py:1873-1881`（`test_management_commands_keep_text_output_with_the_compatible_input_loop`）名为「保持文本输出」，实际只断言 `calls == []`：`/mcp`、`/hooks`、`/agents` 的 `capsys` 输出与 `result.handled` 都未断言，`/permissions`、`/memory` 在该路径不产生输出也无断言。这与 `panels=False` 用例（`1853-1870`）口径不一致，建议按同一口径补断言，避免将来兼容输入路径静默变成非文本输出仍通过。

4. `_create_status_line` 的建立与首次触发位于作用域之外（`cli.py:3855-3859`），而回收在 `_terminal_scope` 内（`3816-3818`）。两者之间是同步接线（`configure_host`、`TerminalPermissionNegotiator`、`set_memory_proposal_negotiator`），当前不会产生挂起点，因此我未能构造出可触发场景；但这些语句一旦抛出，runner 的 300ms 定时器与 `renderer.status_refresh` 不会被回收，`_terminal_scope` 的文档「任何退出路径都回收状态行命令」也就不成立。建议把创建也放进 `_terminal_scope`（或在其外层加 try/finally），让归属与文档一致。

## 结论

本节范围内的改动未发现必须修复的问题；上面四条均为建议项，不阻塞。

检查过的状态与断点：

- 路由与回落：五条分支的前置条件、`args`/`tail` 判定（`split_command` 已 `strip`，`/mcp` 用 `not tail`、其余用 `not args`，空参数下等价）、面板返回值语义、`_panels_available()` 与 `LegacyCommandInput.input_mode == "legacy"` 的互斥。
- 输入状态：`pause()` 的 `_pause_depth`/`_ready` 配对（含嵌套 `show_panel`）、`stop_reading` 取消 prompt 后 `read()` 在 `_pause_depth > 0` 时不重抛并回到 `_ready.wait()`、`_draft` 只经 `take_draft`/`restore_draft` 移动；面板路径下主循环处于 `await dispatch`，不会与 prompt 争 stdin。
- 状态行生命周期：创建 → `trigger()` → `async with _terminal_scope` → `close()`；正常 `break`、`SessionSwitch`、轮内 `return 0`、外部异常四条出口都经过作用域；`install_permission_mode_trigger` 包装 `controller.apply_setting`，`_set_permission_mode`/`cycle_permission_mode`/面板 `_switch_permission_mode`/`_select_agent` 都在包装内（按 `settings.permission_mode` 前后比较），`/compact` 手动压缩确认不产生渲染器事件（`context_control.compact_session` 无 `_render_event`/`SummarizationEvent`），故补触发是必要的。
- 渲染器触发点：`ContentEvent` 非流式且 `not replayed`、`LLMOutputEvent`、`SummarizationEvent` 三处；`replayed=True` 的重放不触发；`cli_transcript` 的完整记录视图自建 `TerminalRenderer`（`cli_transcript.py:226`），`status_refresh` 为 `None`，不会误跑状态行命令。
- 无头与 M2 兼容：`CommandController` 只在现代输入（`cli.py:3845`）与兼容输入（`cli.py:3126`）两处构造，无头/stream-json 路径不经过 `dispatch` 的面板分支；`TerminalRenderer.status_refresh` 在无头保持 `None`，三处调用均为 `is not None` 守卫；`_create_status_line` 只在 `_run_interactive_terminal` 调用。`format_footer_line` 新增参数为关键字参数、`TerminalInput.__init__`/`configure_host` 新参数追加在末尾且 `configure_host` 只覆盖显式传入项，`footer_container` 新增的 `bool(self._footer_fragments())` 只在「配置了状态行且无上下文警告」时隐藏空行，默认模式输出不变；`format_status_line` 的 padding/多行/ANSI/截断由 `tests/test_cli_statusline.py:343-371` 覆盖。
- 用户文件/凭据/外部命令：状态行只读用户层 `settings.json`（`load_status_line_config` → `settings_path(scope="user")`），与 D84 一致；stdin 字段不含凭据，stdout/stderr 均走管道，不进入 CLI 输出或日志。

没查到或未验证的部分：

- 未审 `cli_statusline.py`、`cli_mcp_panel.py`、`cli_rules_panel.py`、`cli_memory_panel.py`、`cli_agents_panel.py` 的内部实现（属 M3-A / M3-B 范围），只在接线所需处读了签名、返回值与 `pause()` 用法。
- 未运行任何测试、构建或伪终端实测，以上结论来自静态阅读；`_panels_available()` 依赖的 `interactive_panels()`（`sys.stdout.isatty()`）在 `patch_stdout` 代理下的真实返回值无法在仓库内确认（仓库不含 prompt_toolkit 源码），因此「stdout 被重定向的现代终端是否仍会开面板」未实测——该机制由 M2 引入，本节未改动。
- 未验证状态行命令在真实 shell（Git Bash/PowerShell）下的结束与回收时序，以及 `close()` 在退出时可能等待进程树结束的耗时（属 M3-A 的 `_spawn`/`_reap`）。
- `_panels_available()` 对 `/permissions` 的回落仍使用 `TerminalInput.choose`（重定向的现代终端下不是文本输出）；该行为在 M2 已存在，本节沿用并在 `tests/test_cli_commands.py:1863-1865` 固化，未按新问题计入。

REVIEW-DONE

