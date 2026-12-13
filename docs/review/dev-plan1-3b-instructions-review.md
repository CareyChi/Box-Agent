# dev-plan1 3b 一次只读审查：E01 分组

审查对象：CareyChi/Box-Agent，固定提交 `05864da00d69a5a8dd30e0908d099ac55aeb4efe`，树 `a91698480b47629e60398e3dbafdde21ccb1fd39`。本文所有源码行号均绑定该提交。后续 `d0e5373555da3c49d7ec68650fdcefa916795dee` 仅包含进度、历史索引与 3a 报告，不改变本次执行代码和公开契约。

范围：E01 的 21 个 primary 路径，以及共享管理入口、输入准备、请求投影、文件工具、CLI/ACP/SDK 和子代理的实际消费链。审查者未参与该批实现。本报告是分组原始完整报告，由 3b 主审在三组全部结束后去重合并；报告中的修复与验证均为建议，未执行。

历史来源：3b 原父提交 `5bc130b5b0a956701c2a4fe36b1f1383e8c725af`；本批开发 `3b726f5852b9a90d79927031044d4472cc1b4dbb`；本批后续集成 `f04bbe410927e6150163dda711d1559495032673` 单独归因。机械索引 `61aff3e19d4bfc27f53a1ad39a0e0ba1654d23b7`、范围 `979128654010ac7de56183582af94873a5e0eb87`、完整差异账本 `c1e9ce5719076d1fe63bacb3e6c81c71183af364`、E01 历史归档 `226d8364fc1aa52fdf62aa8dc582a2f1e441be5e`。E01 归档的 24 个提交/路径对已全部阅读；当前文件与后续共享修复另行核对，未把历史补丁当作当前实现。

分级按 dev-core §1.8：本分组主报 8 项 P0–P2（P0 1、P1 3、P2 4），其中 7 项为 3b 新增行为/集成遗漏，1 项为当前仍存在的既有 B30 问题；另有 P3 建议 1 项。交叉发现的共享设置特殊文件读取、ACP grant 与其他管理事务取消由 T02/K01 主审合并，本文不重复计数。

## 必须修复

### E01-R01 — P1 — 指令写入在取消后遇到回滚 CAS 冲突，会把取消改成普通冲突异常

- **位置**：`box_agent/project_instructions.py:531–536`；调用方 `box_agent/session_control.py:77–87`；错误预期已写入 `tests/test_project_instruction_edits.py:251–275`。
- **归因**：3b 新增 `write_source` 的异常收束分支；当前仍存在。D54 已明确取消归属，不能因其他设置事务已修复就认定此入口已覆盖。
- **触发场景**：宿主发起指令写入，原子写入已经完成但工作线程尚未向协程交付结果；此时任务取消，第三方又替换同一指令文件。取消等待本次工作线程收束后进入 CAS 回滚，回滚发现后写版本而抛出 `SettingsConflictError`。
- **调用链证据**：CLI `/memory instructions set` 与 ACP `_project/instructions/write` 共用 `manage_project_instructions` → `ProjectInstructionRuntime.write_source` → `run_session_io(persist)`。后者保证 IO 收束再传播取消。当前 `except BaseException as error` 内捕获回滚冲突后直接 `raise ProjectInstructionConflict(...) from conflict`，覆盖了正在处理的 `CancelledError`。任务以普通异常结束，调用方取消归属和 `task.cancelled()` 语义错误。现有测试第 273 行明确期待 `ProjectInstructionConflict`，只能证明后写未被覆盖，不能证明取消契约正确。
- **影响**：用户取消/宿主关闭流程可被当作一次普通管理错误，造成上层错误处理、取消状态和清理流程与真实请求不一致。这是取消类型与任务状态错误；并不以 CPython 3.10 最外层异常对象或直接 cause 的差异作为缺陷。
- **修复建议**：在保留后写的前提下，取消仍作为主异常向原拥有者传播；把回滚冲突附在可检查且完整保留的 cause/context 诊断中。普通非取消冲突继续返回当前冲突类型。与 T02 权限管理及 K01 Hook 管理的同根因分支统一收束，但分别保留入口级验证。
- **建议验证（未执行）**：修改现有取消+后写用例，检查 `CancelledError`、任务取消状态、后写字节及可达冲突诊断；同时覆盖相同字节但不同文件身份的后写、普通 CAS 冲突、取消无冲突以及 CLI/ACP 管理入口。

### E01-R02 — P2 — 实际 ContextEngine 的第二次投影会向每条 system 消息重复追加项目块

- **位置**：`box_agent/context_input.py:256–266`，特别是第 260–264 行；请求路径第 411–425、520–545 行。
- **归因**：3b 新增项目指令历史投影；后续集成保留此逐消息实现。
- **触发场景**：有效项目指令非空，实际请求包含两条字符串型 system 消息。也可由一条普通字符串 system 加一条已有受管项目块的多段 system 触发。
- **调用链证据**：`DefaultContextEngine.aprepare_request` 先调用 `project_request_messages`，该辅助函数已把全局动态项目块规范为单份。随后 `prepare_request` 调用 `project_ordered_history(..., self.project_history)`，最终进入 `_project_visible`。该方法遍历每条字符串 system，逐条调用 `replace_project_instruction_block(content, prompt)`；对于没有受管块的第二条 system，替换函数会新增同一个块。因此请求和预算视图重新出现重复指令，而不是只在辅助函数层重复。下游 project_legacy_system（skill_context.py:45–55）仅投影第一条 system 的旧 Skill 后缀；默认 effective_system_prompt（第 36–42 行）不做项目块去重，connector/user 投影亦不消除此重复。
- **影响**：违反 interfaces §14 单块替换契约，并增加实际请求字节与预算占用。含多段内容的 system 消息还可能保留原块，同时在另一条字符串 system 上新增一份。单条 system 的常规快照不能覆盖此场景。
- **修复建议**：把“整组消息仅有一个受管块”的所有权规则用于真实历史/预算/压缩投影，保留消息位置、非项目内容与非 system 消息对象的身份。不要通过改变 `project_ordered_history` 的条数来规避，其位置映射使用严格配对。
- **建议验证（未执行）**：通过真实 `DefaultContextEngine.aprepare_request` 及其预算消费链断言块数为 1，覆盖两条字符串 system、多段 system、空指令删除、既有块替换、历史对象不被修改。现有 `tests/test_project_instructions.py:367–383` 仅验证辅助投影，不足以覆盖第二次消费。

### E01-R03 — P1 — 同步 SDK 接受普通文件输入，但跳过项目指令的异步目录激活

- **位置**：`box_agent/agent.py:1226–1256`；正确的异步准备位于第 1118–1128 行；运行入口第 1588 行。
- **归因**：3b 新增项目服务与异步准备后的同步兼容入口遗漏。
- **触发场景**：工作区 `nested/AGENTS.md` 含独有规则，`nested/data.txt` 是合法输入文件。无自定义命令、MCP 资源、UserPromptSubmit Hook 或图片；低层 SDK 用 `Agent.add_user_input` 传入普通文本与该文件的 `resource_link`，随后启动模型运行。
- **调用链证据**：同步 `add_user_input` 转给 `add_user_message`。它会拒绝命令、MCP 资源、需要异步的 Hook 和资源图片，但 `prepare_user_input` 仍可把普通文件规范为已验证 `context.files` 并接受该输入。`_prepare_project_input` 中逐文件的 `activate_authorized_path` 仅在异步准备路径调用。`run_events` 后续只做 `_ensure_project_services`；首次创建 runtime 时 refresh 的是固定来源，不会重放该已接受输入的 `context.files`。请求边界的 refresh 也只重扫已激活目录。
- **影响**：同一个合法文件输入，经异步 SDK/CLI/ACP 入口会激活局部规则，经同步 SDK 则被静默跳过，模型在缺少已提供文件对应规则的情况下运行。interfaces §9.1 已明确需要异步项目服务时同步入口必须拒绝。
- **修复建议**：在同步输入被接纳前明确要求该类输入使用异步入口，或在既有异步接纳流程中统一完成准备；不能先接受后再默默漏掉准备。保留纯文本兼容和已接受输入的幂等返回，不改变原输入事实。
- **建议验证（未执行）**：普通文本+文件的同步调用明确报异步入口要求且零接纳；异步调用的真实模型请求含 nested 指令；同 ID 重放保持已接受事实；CLI、ACP 与正常 SDK 异步准备行为一致。

### E01-R04 — P1 — 多个实际文件消费者未接入按访问激活，附件首次写入可直接越过“先交付规则再重试”

- **位置**：`box_agent/tools/file/email_tool.py:40–53,89–111,171–194`；`box_agent/tools/file/jsonl_tool.py:326–349`；`box_agent/tools/file/validate_table_tool.py:447–455`；`box_agent/tools/ripgrep_tool.py:614–635,1030–1049`。接线差异见 `box_agent/tools/file/read_tool.py:207–270,404–409` 与 `box_agent/tools/setup.py:848–924`。
- **归因**：3b E01 集成遗漏。工具本身多为既有工具，但新契约要求的目录激活只加到了部分 execute 路径。
- **触发场景**：工作区局部目录含尚未激活的 AGENTS/CLAUDE，先通过 `query_jsonl`、`read_email`、`validate_table` 或以该目录为明确搜索路径的 `grep/glob` 访问文件；另一个更直接的场景是从根目录 EML 提取附件到该局部目录中的新文件。
- **调用链证据**：`ReadTool.execute` 在完成授权后 await `instruction_access`，但其同步 `_validate_readable_file` 不承担激活；Jsonl/Email/Table 复用的是后者并自行读取文件，因此没有进入新增钩子。`GlobTool/GrepTool` 验证搜索路径后直接启动搜索。`ExtractEmailAttachmentTool._execute` 对输出路径做 workspace/权限检查后直接 mkdir 与 `open("xb")`，未对授权实际目标调用 `instruction_access(..., for_write=True)`。标准工具注册表会实际注册这些工具，父类 invoke 和共享执行器没有补做项目指令激活。
- **影响**：读/搜索后的下一模型请求缺少刚访问目录的局部规则；附件提取还会在模型尚未收到规则时创建文件，无法满足 interfaces §14 的首次写入前交付与重试要求。不能以正常 `read_file` 测试通过推断这些消费者已覆盖。
- **修复建议**：把授权后的异步访问接缝接入实际原生消费者，在真实读取/搜索和写入之前使用其已解析且已授权的目标；写入必须使用 first-write/retry 语义。外部 full/单次授权仍不能扩展项目指令根。避免仅在一个父类同步校验函数里增加无法 await 的标记。
- **建议验证（未执行）**：分别驱动 JSONL、邮件、表格与明确目录搜索的真实工具入口并检查后续请求；附件第一次写入返回项目指令变更且目标不存在，交付规则后重试才落盘；覆盖拒绝权限、无效规则、允许外部单文件和显式附加根。此项不要求解析任意 Bash/Jupyter 程序内部访问的全部路径。

### E01-R05 — P2 — 嵌套附加根导致工作区中间目录的规则被漏掉

- **位置**：`box_agent/project_instructions.py:446–458`，特别是第 450 行；可达配置见 `box_agent/terminal_directories.py:11–29`。
- **归因**：3b 新增动态目录选择策略。
- **触发场景**：workspace 为 `/work`，显式附加目录含 `/work/a/b`，`/work/a/AGENTS.md` 有正文。首次合法访问 `/work/a/b/data.txt`。
- **调用链证据**：规范化目录函数允许合法的工作区内嵌套附加根；runtime 的 allowed_roots 同时含 workspace 和该额外根。`activate_authorized_path` 选包含目标的最深根，然后只由目标父目录向该根回溯。这里仅加入 `/work/a/b`；固定来源只覆盖用户、工作区祖先及工作区，不会覆盖 `/work/a`，故该中间层永远未激活。没有额外根时同一次访问反而会加载该规则。
- **影响**：增加一个冗余授权根会减少生效指令，破坏由浅到深的分层顺序；首次写入也可能无法发现被跳过中间层的规则。
- **修复建议**：合并所有适用且已授权根形成的必要目录链，或选择能保留完整合法祖先链的遍历起点；外部附加根仍不得向其未授权父目录越界。不要简单丢弃所有嵌套附加根，目录服务还有其他真实消费者。
- **建议验证（未执行）**：工作区内冗余嵌套根、两个互相嵌套的外部根、工作区与外部父根交叠、根顺序交换，以及首次写入交付重试；相同授权集合的局部指令结果应一致。

### E01-R06 — P2 — 无法展开的 import 用户目录直接抛异常，初始错误失去宿主修复入口

- **位置**：`box_agent/project_instructions.py:320–324`；初始装配 `box_agent/session_assembly.py:552–555`；低层 Agent 懒装配 `box_agent/agent.py:1047–1051`。
- **归因**：3b 新增 import 处理缺少与其他路径错误一致的诊断转换。
- **触发场景**：某个可管理的 AGENTS/CLAUDE 含独立行 `@~nonexistent_review_user/rules.md`，运行平台无法解析该用户目录。确定性测试也可让实际路径展开返回仍以波浪号开头的结果。
- **调用链证据**：loader 的 resolve 路径错误在第 233–237 行被转成来源诊断，但 import 在第 320 行先无保护地调用 `Path(...).expanduser()`。CPython 在无法确定主目录时会抛 `RuntimeError`，见 [CPython 3.12.16 pathlib 的 expanduser](https://github.com/python/cpython/blob/v3.12.16/Lib/pathlib.py#L1398)。该异常逃出 `_load/_build/refresh`，初始会话装配在 await refresh 时失败，未形成可供 list/read/write 修复的带诊断 snapshot。
- **影响**：一个错误 import 不只是阻止不完整模型请求，还破坏 interfaces §14 明确保留的初始查看/修复入口。真实 POSIX 未知用户是可构造触发条件；未声称已经运行 Windows 复现。
- **修复建议**：对 import 路径构造、展开与解析统一生成带父来源、修订、行号和目标的结构化路径诊断，保留父文件编辑能力；模型请求仍因无效 snapshot 被阻断。不得把无法展开的路径静默当作缺失或忽略。
- **建议验证（未执行）**：真实未知用户路径或确定性 expanduser 替身；会话仍可建立，list/read 可定位父来源与行号，write 修复父正文后下一请求恢复；错误期间不提交部分 prompt。

### E01-R07 — P0 — 无 PermissionEngine 的原生附件提取工具漏掉宿主控制文件写保护

- **位置**：`box_agent/tools/file/email_tool.py:171–194`；构造与注册 `box_agent/tools/file/read_tool.py:171–193`、`box_agent/tools/setup.py:741–767,850–856`；应复用的检查 `box_agent/tools/control_paths.py:11–38`。
- **归因**：T02 新增宿主控制文件保护对现有真实文件写消费者的集成遗漏；本分组主报并已向 T02 主审移交去重信息。与 Jupyter 路径别名问题为不同根因。
- **触发场景**：SDK 使用支持的 `ExtractEmailAttachmentTool(workspace_dir=str(home), allow_full_access=False, permission_engine=None)`，其中隔离的用户数据根同时是 workspace，`settings.json` 尚不存在。workspace 内合法 EML 含一个 JSON 附件，模型调用提取工具把该附件写到 `settings.json`。也可以通过 `add_workspace_tools(..., allow_full_access=False, permission_engine=None)` 的标准注册获得同样实例；这里没有设置 full。
- **调用链证据**：
  1. ReadTool 构造函数默认允许 `permission_engine=None`，且只是把 workspace 规范为路径，不禁止它指向用户根。工具注册函数的同名参数也明确可省略，并原样传给附件提取工具。
  2. 输出路径在第 171–179 行仅校验 workspace、设备名和内置 Skill；第 180–182 行只在特定 `FileWriteInvocationContext` 存在时校验委派范围。普通 invoke 的 context 可以为 None。
  3. 第 183–189 行权限检查受 `if self._perm` 条件控制；没有引擎时直接跳过。第 192–194 行 mkdir 后以独占新建模式写入，不会覆盖已有文件，但会创建缺失的受保护配置。
  4. `Tool.invoke`（`box_agent/tools/base.py:247–265`）只有参数校验与分派；附件 override 在第 147–150 行直接调用 `_execute`。共享 `invoke_tool_once` 的规则、能力和引用检查（`box_agent/tools/engine/execution.py:131–240`）没有替这些工具执行 `control_write_error`。在未设置额外拒绝规则与能力门的合法 SDK 实例中，该写入链完整可达。
  5. `control_paths.host_control_paths` 明确包含用户新 settings、legacy settings、host-control 与 MCP 配置；其他原生 Write/Append/Edit 在无 PermissionEngine 时仍会按非 full 状态调用该 guard。用户层 permissions 在 `box_agent/permission_rules.py:82–97` 加载时不需要项目指纹批准，因此下次新会话会把新创建的用户配置作为宿主授权来源。
- **影响**：受限模型文件工具可以创建影响后续授权的宿主控制文件，跨过 D33 的控制文件写边界。这里只需“尚不存在”的首次配置状态，不依赖覆盖已有文件、符号链接、大小写别名或任意原生代码执行。
- **修复建议**：在所有受限原生附件输出路径上使用共享 host-control 检查，并遵循既有 full 例外语义；保护不能依赖可选 PermissionEngine，也不能仅依赖委派上下文。与 E01-R04 的规则激活分别保证，两者的目的与触发条件不同。
- **建议验证（未执行）**：临时用户根等于 workspace、非 full、无 PermissionEngine、目标不存在；通过 `invoke` 和标准工具注册链断言 settings/legacy/host-control/MCP 目标均拒绝且无目录/文件副作用，普通附件输出仍可写。增加有 PermissionEngine 与既有 full 行为的回归，避免改变授权产品语义。

## 建议修复

### E01-R09 — P3 — 已访问目录和缺失来源目录表没有规模上限，长期会话会持续增加每次刷新工作量

- **位置**：`box_agent/project_instructions.py:372,395–397,454–459`、第 228–230、333–349 行。
- **归因**：3b 新增的会话累计目录状态。
- **具体构造与证据**：依次访问 N 个不同且没有 AGENTS/CLAUDE 的合法子目录，每次都向 `_active_directories` 添加目录；每次 refresh 遍历全部 active directories，且缺失的两个种子也先进入 sources。64 个文件的计数只对实际存在的普通文件增长，import target 计数也不覆盖这些种子，因此 N 不受这两个限制约束。后续每次请求的扫描和来源 revision 序列化随 N 增长；顺序新增 N 个目录时重复扫描次数为累积增长。这是代码路径推导，未测量真实耗时或内存。
- **建议**：按照 dev-core §1.4 明确目录发现/负来源目录表的有界策略和会话释放语义。应先确定可公开解释的目录数量/资源上限或压缩存储策略，再实现可诊断的超限行为；不能静默驱逐已经生效的指令，也不能把“64 个指令文件”擅自改解释成“64 个目录”。当前没有足够性能门限依据判定某个具体使用规模必然失败，所以本条仅列 P3，不伪造基准结果。

## 既有问题

### E01-R08 — P2 — B30 仍可经真实文件工具误判并替换特殊文件，另有不可取消的 FIFO 读取路径

- **位置**：`box_agent/tools/workspace_edit_diff.py:52–58,100–127`；`box_agent/tools/file_tools.py:1242–1265,1665–1666,1814–1824`；`box_agent/tools/file/read_tool.py:404–413`；`box_agent/cli_commands.py:1253–1263`。备份旁证 `box_agent/tools/safety.py:1278–1280`，收据旁证 `box_agent/tools/file_change_receipts.py:386–424`；既有记录为 `docs/bugs.md:21`。
- **归因**：B30 的特殊目标语义和 Append/Edit 无类型读取是既有问题，当前仍实际可达；E01 在 ReadTool 校验与打开之间新增 await，使该竞态可以在正常协作调度窗口稳定安排；CLI instructions set 是本批新增消费者。按本轮授权一并修复，不因“既有”推到后续阶段。
- **触发 A：已有 FIFO 被显示为创建并替换**。在 POSIX workspace 放置 FIFO，使用启用 workspace 编辑确认的 WriteTool 向同路径提交普通文本。 `read_workspace_edit_before` 对非普通文件返回 None，`_confirm_workspace_edit` 将其标为 `operation=create` 并展示空文件到新内容的 diff。批准后，`abefore_write` 将非普通文件的读取错误变成 UNKNOWN；`backup_file` 跳过非普通目标；`os.link` 对已存在目标失败后执行 `os.replace`，FIFO 被普通文件替换。目标原先存在且是特殊文件的事实既未阻断，也未出现在批准内容中。
- **触发 B：Append/Edit 在确认之前阻塞事件循环**。合法 workspace FIFO 无对端写者，调用 append_file 或 edit_file。路径/权限与 E01 指令发现不读取该 FIFO 本体，也不拒绝该类型；随后同步 `read_bytes()` 在事件循环中等待打开/读取。workspace 编辑确认发生在读取之后，取消检查无法取得执行机会。即使调用方在协程外包 async timeout，也不能中断已经阻塞的事件循环。
- **触发 C：ReadTool 校验后的替换竞态**。起始目标是合法普通文本文件，在第 407–408 行等待指令激活时由另一参与者替换为 FIFO；之后第 413 行普通阻塞 open 没有基于描述符复核类型。最初就是 FIFO 的 read_file 会被 `is_file` 拒绝，这不能覆盖校验后到打开前的窗口。diff helper 的 stat/read_bytes 分离亦存在同类外部进程竞态。
- **触发 D：宿主 /memory instructions set 的输入 FIFO**。CLI 命令接受 FILE 参数，第 1258 行先普通阻塞 open 再读 64 KiB+1；这个字节上限不能限制 FIFO 的打开或等待读取。虽然 IO 放在线程里，`run_session_io` 为保证归属会等待工作线程收束，因此该输入可使取消一直等待。
- **影响**：特殊文件身份可被错误批准后丢失；读取或取消流程可能一直停住。这里没有声称一般大 JSON 文件违反某个不存在的大小契约，也没有把 POSIX FIFO 测试等同于 Windows 设备测试。
- **修复建议**：对模型文件编辑统一拒绝不支持的非普通目标，或在契约与批准内容中明确表达支持的特殊替换语义；最小修复优先拒绝。读取应在实际打开后的描述符上确认普通文件身份，并采用可避免 FIFO 阻塞的打开策略；读取字节上限与取消收束分别落实。不要仅修复可选收据哈希，因为它已使用 NONBLOCK/fstat，阻塞及错误替换发生在其他实际消费者。CLI 指令输入同样应明确只接受可有界读取的普通文本文件。
- **建议验证（未执行）**：在隔离子进程中构造 FIFO，并用外部监督期限验证 Write/Append/Edit/Read/CLI 输入的明确拒绝及退出；构造校验/await 后替换目标的窗口。确认拒绝前无替换与备份伪成功；保留普通文件确认、原子写入、用户拒绝和取消回归。Windows 分支需按其实际设备/文件 API 验证，不能无条件复用 POSIX mkfifo。
- **共享叶去重**：E01 写入取消后的 `SettingsWrite.rollback` 还会调用 `settings_store.py:107–127` 的 `_snapshot`，它在 CAS 身份比较前普通 open/read；若后写把指令文件换为 FIFO，同样无法完成取消收束。本证据已交给 T02/shared，合并进其设置特殊源读取条目，本文不另加编号或计数。

## 验证证据

### 审查方法与验证边界

- 阅读了 dev-core §1.1–1.8、architecture 的分层与依赖规范、interfaces §9/§12–14、data-model §3.2/§3.3、decisions D30–D33/D53/D54、ui §4.8/§6.1 及适用的现有 B30 记录。
- 已核对全部 21 primary 的历史改动、固定提交当前全文及实际调用链。源码和归档由 GitHub 的不可变提交/Blob 读取；没有使用工作区执行结果推断通过。
- 本轮为一次完整只读审查：没有运行 pytest、构建、CLI/ACP 进程、D08 冒烟、D10 之外的任何模型 CLI 或 Windows 测试；没有修改源码/测试，没有创建 tree/commit/ref，没有操作 CI。只允许保存本审查报告 blob。
- AGENTS/私有 directives 的缺失按既有 H02 记录；执行环境离线与既有 CI/平台验证限制保持。本文不把缺失执行证据改成通过，不把历史验证当作当前修复结果。
- 全部建议验证仅描述后续集中修复的最低证据需求；不能把它们列入“已通过”或现有测试数量。

### 21 个 primary 路径逐项覆盖

| 路径 | 固定提交 blob | 本轮覆盖 |
| --- | --- | --- |
| `box_agent/acp/project_context.py` | `e55962a8089eb4b73d036a22de24075164e71e40` | 全文与历史迁移；ACP 兼容导出到共享层，没有独立指令实现。 |
| `box_agent/project_context.py` | `7265f19d65952f895f81506c677bd9eb11cf5597` | 全文与历史；受管块边界、标记转义、替换/删除与旧 prompt 组装兼容。 |
| `box_agent/project_instructions.py` | `efc99e00b624b9ade2af4299a7468b0ab2a21074` | 全文、两批历史及后续集成；分层/import/诊断/CAS/激活/候选锁/快照/投影。R01、R05、R06、R09。 |
| `box_agent/tools/instruction_access.py` | `a42850c2c5c8051d8eeb702b74c5447733e1e975` | 全文；运行时绑定、授权目标激活、首次写重试错误。R04 涉调用方漏接。 |
| `tests/test_project_instruction_edits.py` | `9ab54ff10e5747c81345f9afc2100900ade1a17c` | 全文及新增/f04 差异；缺失/修订/大小/编码/并发/符号链接/取消。R01 现有错误异常预期。 |
| `tests/test_project_instructions.py` | `11be0a1ad0815d291ddaec6f7c8f4d1f6d1457b1` | 全文；顺序/import/cycle/边界/激活/pin/父子及 helper 投影；区分 helper 与真实消费者覆盖。 |
| `box_agent/agent.py` | `9520c8cb84f1af877dc672aa272d681c16abf3d2` | 当前全文及历史改动；懒项目服务、异步/同步输入、已接受事实、运行与子提示绑定。R03。 |
| `box_agent/composition.py` | `4d611e7cac39ee7e41f1c2a2890d1e26a741ba89` | 全文与历史；KernelServices、hook/service 绑定及共享循环接线，未发现 E01 独立层级反向依赖。 |
| `box_agent/context_input.py` | `75cb3545faa25054c66b4d364a0db95815bbd7b0` | 全文、原批与 f04 差异；真实 prepare、budget、history、compaction 投影和对象身份。R02。 |
| `box_agent/context_resources.py` | `e89fa266aee8100ff3959e384da3b4a246eec728` | 全文与历史；已激活/已知指令资源 pin、shed 前再分类及公开资源结果。 |
| `box_agent/tools/file/read_tool.py` | `54b0e44ef5a14dbd65a5cdb6a97aca189869dd5d` | 全文与历史；路径/权限/格式检查、E01 激活时点、分页/碎片与错误。R04、R08。 |
| `box_agent/tools/file_tools.py` | `d830327627654d6f30a3c429637d9fa6f9244cc9` | 全文及历史；搜索、write/staged、append/edit、授权、指令重试、确认与 receipts。R08。 |
| `box_agent/tools/setup.py` | `2be92fbe68c9a7ddcc4524655bdf8c1aa017bfd7` | 全文及历史；工具注册、权限引擎可选参数、会话工作区与调用方接线。R04、R07。 |
| `tests/test_sub_agent_prompt_projection.py` | `6bc67a53868ef3c89f73043bcba25b5a541f243d` | 全文及 f04 差异；CLI/ACP/Python 父与子实际 prompt/header 投影验证范围。 |
| `tests/fixtures/request_footprint.json` | `042a5202c4b9a14f635d40b1cf357c67d17bf943` | 全文与历史差异；acp_code_agent_chat 请求长度/摘要变化，未重新测量。 |
| `tests/fixtures/session_prompts/acp_code_agent.md` | `d39c976dd28bd832f26e682130453aa56c1c1530` | 全文及历史四行空项目占位删除；ACP 完整工具 prompt。 |
| `tests/fixtures/session_prompts/acp_code_agent_minimal_tools.md` | `4c5b5a83d56d133e0a30a7be2cd39a71842650ee` | 全文及历史四行空项目占位删除；最少工具 prompt。 |
| `tests/fixtures/session_prompts/acp_code_agent_no_file_tools.md` | `591f8d1b94c07c6a2ac73ddbb474fbd63d1e4739` | 全文及历史四行空项目占位删除；无文件工具 prompt。 |
| `tests/fixtures/session_prompts/cli_code_agent.md` | `0ca812547f7bc16efa023099f9d19af876724b90` | 全文及历史四行空项目占位删除；CLI prompt。 |
| `tests/fixtures/session_prompts/python_code_agent.md` | `4647d2667c7bc4b365d083711d4728b8055ba5fe` | 全文及历史四行空项目占位删除；Python SDK prompt。 |
| `tests/fixtures/session_prompts/sub_agent_from_acp_code_agent.md` | `ce4d1ae9778ff00711ce8bdebf550f22b0d7d2b5` | 全文及历史四行空项目占位删除；子代理 prompt。 |

### 跨读范围与链路结论

| 链路 | 已核对的当前文件/接缝 | 审查结论 |
| --- | --- | --- |
| 共享管理与空闲门 | session_control.py 的 project_service_snapshot、manage_project_instructions/session_configuration_change；agent_session.py 的输入/活动状态；session_log.py 的 run_session_io | list/read/write 经同一宿主服务；write 在空闲配置事务内；取消缺陷见 R01，没有把冲突当成功 |
| CLI 与 ACP 消费 | cli_commands.py 的 /memory instructions；cli_settings.py 的 SessionSwitch；acp/__init__.py 的 _project/instructions 路由、错误映射和权限协商 | 两侧调用共享管理服务；CLI 输入文件特殊类型见 R08；ACP grant 交叉证据由 T02 主报 |
| 用户输入事实 | api/input.py、input_preparation.py、input_resources.py、agent.py 的 _prepare_project_input/aadd_user_message/accepted_input | 异步路径从已验证 context.files 激活；输入事实深复制与幂等路径核对；同步遗漏见 R03 |
| 请求/预算/压缩 | context_input.py、kernel/context_types.py、project_context.py、project_instructions.py，以及 skill_context.py/connector_context.py/input_context.py 的投影函数 | 全局 helper 的替换/空块删除有效；真实二次消费重复见 R02；位置映射与普通消息身份须保留 |
| 子代理与实际调度 | tools/sub_agent_tool.py 的 general/batch_files 准备与子日志 header；tools/engine/scheduler.py 的串并行任务；composition.py 的稳定 services/hook bus | 子请求投影与 header 来源已查；serial invoke 创建子任务，故未把子请求 ContextVar 变化误报为父下一调用污染 |
| 同 ID 重开与目录更新 | session_assembly.py:519–572、cli_settings.py、session_control.py、terminal_directories.py | 继承快照会 rebind，保留活动目录并重新绑定允许根；2eDIR 的持锁候选/同步 publish 已核对，不重报已解决事务问题；重叠根新问题见 R05 |
| 模型文件读取/写入 | file_tools.py、file/read_tool.py、file/jsonl_tool.py、file/email_tool.py、file/validate_table_tool.py、ripgrep_tool.py、instruction_access.py | 授权先于现有钩子的路径已查；遗漏消费者见 R04，host-control 见 R07，特殊文件见 R08 |
| 共享执行与控制写保护 | tools/base.py、tools/engine/engine.py、tools/engine/execution.py、tools/permissions.py、tools/control_paths.py | invoke 的规则/能力/引用检查不能替代遗漏的文件激活或 host-control guard；未对任意外部原生代码作不成立的沙箱保证 |
| CAS、备份及变更收据 | settings_store.py、tools/workspace_edit_diff.py、tools/file_change_receipts.py、tools/safety.py 的相关函数 | 原子写/版本身份/后写保全路径已查；R01 与 R08 独立说明取消与特殊文件问题；普通收据 NONBLOCK 修复不覆盖前置读取 |
| 相关现有测试 | tests/test_email_tool.py、test_context_input.py、test_project_services.py、test_project_services_process.py | 阅读了与上述接线及取消/管理相关的测试；未运行，未把现有用例存在当作实际通过 |

### 已核实而未重复报告的事项

1. 指令 loader 正常路径区分稳定来源 ID、真实路径、missing、readonly 和 revision=null；超 64 KiB 来源有只读诊断，常规读取使用 NONBLOCK/NOFOLLOW 与 fstat 身份校验。导入环、深度、UTF-8、单文件/总量与真实根检查均已检查。R06 是路径展开前独立异常洞，不是把这些既有检查全部判为无效。
2. 固定祖先发现不会自动授权其目录；full 或单次批准的外部文件访问不会新增指令根。宿主 instructions.write 是显式 host 管理入口；单凭用户来源能导入并由宿主编辑用户根内文件，不构成模型写保护绕过，因此未将该假设评级。
3. 2eDIR 在既有指令锁内准备候选并持锁到 publish，未临时污染 live roots；D53 的旧用户 Hook 后备，以及 D54 已修复入口的解释器取消 cause/context 差异，没有重复登记。
4. 多消息 `project_request_messages` helper 的单份规则与空块移除已查；R02 专指实际 DefaultContextEngine 第二次逐消息投影，不能通过只调用 helper 的测试关闭。
5. 子代理 general/batch_files 使用项目快照的实际请求与日志来源已查。由于 serial scheduler 为工具调用创建新 Task，不把子任务局部请求 ContextVar 改变推断为父后续串行调用一定受污染。
6. T02 跨读已确认 shared GrantStore 的 workspace_edit 粗粒度缓存确有消费方；正常 ACP 装配关闭内置 confirm_workspace_edits，因此本报告不宣称其每次默认文件写都会经过 approve_rule 的 workspace_edit 分支。精确可达场景与主问题由 T02 主审记录。
7. 六份 session prompt 历史补丁删除空项目的旧固定占位段，符合 D32 不追加空块；request_footprint 的本批集成更新与提示变化对应。没有重新生成快照或测量请求，实际门禁状态仍需后续验证。

## 结论

**要求修改。** E01 的 21 primary 与所需跨模块消费链已完成一次完整静态审查，当前存在上列已确认的新增/暴露 P0–P2。完成三组整批审查后应集中处理本报告及 T02/K01 报告的去重结果；修复后以必要测试与 CI 验证，不再拆分为多轮审查。

本分组交付为 8 个必须修复主报（P0 1、P1 3、P2 4；含 1 个既有 B30 条目）及 1 个 P3 建议。共享取消问题可在总报告按三种管理入口合并为一个根因，SettingsWrite FIFO 叶由 T02/shared 主报；这些去重不得删除各实际入口的触发条件与回归要求。当前没有需要另等人答复的取证事项。
