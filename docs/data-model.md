# 数据与持久化

本文件规定用户目录、配置文件、会话与记忆的存放位置与兼容规则。路径解析以 `box_agent/user_paths.py` 为准，下文以 `<home>` 表示数据目录。

静态定位基线为 `714f972`。目录中的类/函数名与行号用于查找格式生产者或读取者；不把静态核对写成测试、CI 或真实宿主验证结果。

## 1. 数据目录

- `<home>` 为环境变量 `BOX_AGENT_HOME`，未设置时为 `~/.box-agent/`。`BOX_AGENT_HOME` 须为绝对路径的专用目录，不能是系统根或用户主目录的上级。
- 设置了 `BOX_AGENT_HOME` 时，状态路径必须位于其内（`state_path` 拒绝越界）；凭据输入路径例外，见 §6。
- 测试与联调写入时把 `BOX_AGENT_HOME` 指向临时目录，不写用户真实目录。

| 路径 | 内容 |
| --- | --- |
| `config/config.yaml` | 模型服务与运行配置（样例 `box_agent/config/config-example.yaml`） |
| `config/terminal-config.yaml` | 终端专用配置；`<home>` 就是 Office 的 Agent 目录时，终端写这里而不改写 Office 的 `config.yaml` |
| `config/mcp.json` | 用户级 MCP 服务配置（样例 `mcp-example.json`） |
| `config/auth.json`、`config/terminal-auth.json` | 登录凭据；共享 Office 登录时终端只写自己的绑定（§6） |
| `config/model-profiles.json`、`config/terminal-model-profiles.json` | 模型档案；终端导入的档案单独存放 |
| `settings.json` | 用户级共享设置文件；终端键见 §3.1 |
| `config/cli-settings.json` | 旧版终端用户设置，只读兼容；新写入使用 `settings.json` |
| `config/terminal-extensions.json` | 终端安装的插件包登记 |
| `config/workspaces.json`、`config/obsidian.json` | 工作区登记、Obsidian 集成配置 |
| `trusted-folders.json` | 终端已信任的目录（§3.6） |
| `config/*.md` | 用户覆盖的提示词模板（§2） |
| `sessions/` | 会话（§4）；`sessions/.trash/` 为回收的会话 |
| `recovered-sessions/`、`history-import-jobs/` | 恢复出的会话、历史导入任务 |
| `log/box-agent.log`、`log/sessions/`、`log/permissions_<pid>.log` | 程序日志、会话日志、交互终端的权限诊断日志（脱敏、轮转） |
| `memory/` | 记忆（§5） |
| `commands/` | 用户自定义任务命令；定义与冻结调用见 interfaces.md §16 |
| `agents/` | 用户主 Agent 与子代理类型定义，复用 AgentRegistry |
| `skills/` | 用户级 Skill；`plugins/skills/`、`connectors/skills/` 为插件与连接器带来的 Skill |
| `plugins/terminal-packages/` | 终端安装的插件包 |
| `skill-tools/`、`runtimes/node/` | Skill 依赖的工具与运行时 |
| `browsers/` | Playwright 浏览器缓存（`PLAYWRIGHT_BROWSERS_PATH` 可覆盖） |
| `workspace/` | 显式设置 `BOX_AGENT_HOME` 时，核心配置未指定工作区的默认目录 |
| `trash/` | 文件修改前的备份 |

未设置 `BOX_AGENT_HOME` 时，核心配置的默认工作区为 `./workspace`；终端 CLI 未传 `--workspace` 时使用当前目录。

项目级数据在工作区的 `.box-agent/` 下：`settings.json`（项目设置）、`settings.local.json`（当前项目的本机设置）、`agents/`（项目主 Agent 与子代理类型定义）、`commands/`（自定义任务命令）、`skills/`（项目 Skill）；工作区根 `.mcp.json` 为项目MCP配置。本机设置不是可执行配置的信任凭证。

路径入口为 `configured_box_agent_home/box_agent_home/state_path/default_memory_dir/default_workspace_dir`（`configured_box_agent_home`（`box_agent/user_paths.py:16`）、`box_agent_home`（`box_agent/user_paths.py:30`）、`state_path`（`box_agent/user_paths.py:39`）、`default_memory_dir`（`box_agent/user_paths.py:84`）、`default_workspace_dir`（`box_agent/user_paths.py:90`））。私有项目批准另存 `host-control/project-approvals.json`（§3.2）；Session 的资源、工具全文和检查点均属于各自会话目录，不成为新的全局工作区。

## 2. 配置查找

- 设置了 `BOX_AGENT_HOME`：只查 `<home>/config/`；只有三份内置提示词模板（`system_prompt.md`、`analysis_prompt.md`、`code_prompt.md`）可回落到包内资源，配置、凭据与 MCP 不回落。终端入口在 `<home>/config/` 下缺少 `config.yaml` 时从样例生成到该目录（样例中的 `memory_dir` 不设值，解析到 `<home>/memory`）；直接调用 `Config.load()` 的入口缺少 `config.yaml` 时报错。
- 未设置：依次查当前目录的 `box_agent/config/`（开发态）、`~/.box-agent/config/`、包内资源；都没有 `config.yaml` 时从样例生成。
- 终端的配置优先级：显式 `--config` → 同目录的 `terminal-config.yaml` → 上述查找。
- 终端设置的优先级：本次调用的显式参数 → 恢复的会话选择 → 项目本机设置 → 项目设置 → 新用户设置 → 旧用户设置 → 主 Agent 默认值 → 内置默认值。主 Agent 的默认值只作为缺省，不覆盖显式选择。
- 用户覆盖的提示词模板与包内模板的占位符不一致时仍然使用，并在 stderr 与 `doctor` 中报告一次。

查找与加载入口为 `Config.get_default_config_path`（`box_agent/config.py:860`）、`Config.load`（`box_agent/config.py:508`）、`Config.find_prompt_file`（`box_agent/config.py:809`）；终端共享登录配置选择为 `load_login_config`（`box_agent/terminal_auth.py:113`）。

## 3. 配置键

- 配置模型定义在 `box_agent/config.py`（Pydantic），样例在 `box_agent/config/config-example.yaml`。新增、改名或删除配置键按 AGENTS.md「契约变更同步」处理，并同步样例文件。
- 读取未知键不报错；已有用户配置中的键不得因升级而失效。
- 模型服务字段 `provider` 取 `anthropic` 或 `openai`，决定使用的客户端；`api_base` 原样使用，不自动补路径。
- 终端的 YAML 默认权限为 `tools.permission_mode`，取 `default`（常规审批）、`acceptEdits`（自动批准工作区内编辑）、`plan`（先批准计划）或 `full`（绕过审批）。启动优先级从低到高：YAML → Agent 声明 → §3.1 各层设置 → 恢复的会话 → `--permission-mode`。未指定时为 `default`。YAML 仅在用户目录 `<home>/config/` 下能启用 `full`，项目文件不能授权。会话内用 `/resume` 或 `/workspace` 切换时沿用当前受限模式；临时授权的 `full` 不跨会话传递，同一会话重开保留当前模式。该键不改变 ACP、SDK 的权限策略。

终端 `/config` → 高级设置使用当前 YAML 的原始键布局。主模型对应顶层键（界面搜索用 `llm.*`），Agent 参数优先保留已有 `agent.*` 或平铺键。按一次编辑更新对应字段，以原加载器校验、加锁检查旧内容后原子写回。不会把宿主、运行时覆盖或脱敏占位值写进原文件；同其他终端 YAML 写入一样，文件会重新序列化，一般注释和排版可能变化。密钥、认证文件及隐藏的复合字段只允许写入用户配置目录。配置浏览不会激活挂钩、加载新模型或连接 MCP。

### 3.1 共享设置文件与终端键

从低到高读取 `<home>/config/cli-settings.json`、`<home>/settings.json`、工作区 `.box-agent/settings.json`、工作区 `.box-agent/settings.local.json`。缺失文件为空层；文件必须为 UTF-8 JSON 对象。每层保留来源、路径与原始字段，已知字段值非法时报错，未知字段读取时保留但不作为终端设置执行。显式 `settings set` 只能写入下表已声明的键，未知键报错。模型服务商仍使用 YAML，L06 不新增服务商配置键。

当工作区的 .box-agent 目录就是用户设置目录（例如从用户主目录启动）时，同一份 settings.json 只计入用户层，不再作为项目配置重复校验。此时项目层为空，不能通过项目范围改写用户文件；独立的 settings.local.json 仍按本机层生效，不能授予 full。

| 键 | 类型与语义 |
| --- | --- |
| `agent` | 非空字符串；保留 `claudecode` → `clawcode` 别名 |
| `model` | 字符串或 null；空字符串是网关默认模型，null 表示该层不覆盖下层 |
| `model_profile_revision` | 非空字符串或 null；该层选择模型但未指定 revision 时清除下层 revision，不能混用另一模型的档案版本；该层 `model` 为 null 时忽略同层 revision 并继承下层完整模型选择 |
| `effort` | 非空字符串或 null；由选定模型校验。本机 Office 共享登录的托管档位使用 `low`、`medium`、`high`、`xhigh`、`max`；已有的 `level_1` 至 `level_5` 按对应名称恢复，不改写原设置文件。其他路由保留原值。 |
| `permission_mode` | `default`、`acceptEdits`、`plan`、`full`；项目与本机层不能保存 full，也不能经项目选择的 Agent 默认值间接启用 full |
| `auto_compact`、`verbose` | 布尔值 |
| `enable_enhanced_logging` | 布尔值，默认 `true`。交互终端与无头模式在本轮模型响应后额外记录 `usage/call`（§4）。关闭仅停止追加此事件，原有记录不变。 |
| `reduce_test_tasks` | 布尔值，默认 `false`。仅开启时给终端内置系统提示词追加开发后的精简测试指引。两个开关互不依赖，恢复会话时均读取当前设置，不取旧会话快照。 |
| `enable_todo` | 布尔值，默认 `false`。交互终端与无头调用均须显式开启才能注册 `todo_read` 和 `todo_write`。会话恢复使用当前设置。旧 YAML 的 `tools.enable_todo` 只限定可用范围，不能代替终端开关；ACP 与 SDK 仍由宿主配置控制。 |
| `enable_raccoon_auto_route` | 布尔值，默认 `false`。控制终端及无头模式能否选用小浣熊官方网关的 Raccoon 自动路由模型。恢复会话时以当前设置为准，不沿用历史开关。 |
| `enable_default_effort` | 布尔值，默认 `false`。只控制交互式档位选择器是否显示 `Provider default`，不改变 `effort` 或无头请求的默认行为。 |
| `summary_model` | 终端摘要来源：`session`（跟随主会话，默认）或 `local`（本地摘要）。未指定时不改写旧配置文件。与下面的内容策略、模型选择、压缩阈值分别保存。 |
| `compact_mode` | 终端上下文压缩策略：`normal`（Box-Agent 原有机制）、`hybrid`（混合）、`claude`（Claude Code 兼容）、`codex`（Codex 兼容，终端默认值）。各配置层与恢复的会话均未指定时才使用默认值，不回写旧文件。 |
| `conservative_compaction_reserve` | 布尔值，默认 false：终端按有效窗口 90% 触发。true 恢复原保守预算。恢复会话时读当前设置，旧实验开关不视为启用保守预留。 |
| `compact_threshold` | 大于0且不大于1的数字或 null；布尔值不作为数字 |
| `token_budget` | 正整数或 null；布尔值不作为整数 |
| `autocompactWindows` | 终端 `/autocompact` 写入的用户级映射，键为 `[provider, 去末尾斜杠的 api_base, 模型 ID]` 紧凑 UTF-8 JSON 的 SHA-256，值为正整数 token 数。网关空 ID 用目录声明的默认模型 ID。没有 `settings set` 写法，不从项目或会话继承，切换档位不修改其他模型。 |
| `execution_profile` | `fast`、`standard`、`deep` |
| `theme` | `auto`、`dark`、`light`、`plain` |
| `tui` | `fullscreen`（缺省）、`default`；终端渲染器（[ui.md](ui.md) §4.11） |
| `statusLine` | 对象 `{type:"command", command:非空字符串, padding?:非负整数}`；只从 `<home>/settings.json` 读取并执行，项目与本机层的同名键保留但不执行；通过 `/config` → 自定义状态行确认保存，不支持 `settings set`；首次从旧配置导入其他偏好时不复制此命令 |
| `editorMode` | `normal`、`vim` |
| `preferredNotifChannel` | `auto`、`terminal_bell`、`iterm2`、`kitty`、`ghostty`、`notifications_disabled` |

终端（含无头）使用小浣熊 `model_catalog` 的 chat 模型 `params.context_window` 作为总窗口上限。未声明时只使用当前模型对应档案或配置的能力；其他模型不能复用同网关的原始模型声明，没有声明时按内置默认值回退。每轮开始前核对目录所属的登录与组织，变更时重新查询；查询失败后使用本地回退，不沿用上一账号的目录或在每次重绘时重复请求。自动值为模型上限和 400,000 的较小者；手动值从 100,000 起，每档增加 100,000，末档始终为模型上限（含不足一档的窗口）。上限改变时将旧设置向下约束至有效档位，不重写用户偏好。选择 auto 仅清除当前模型的设置。保持服务商真实上限、`token_budget` 和 `compact_threshold` 的约束；界面区分所选总窗口、可用输入与压缩缓冲。终端设置不改变 ACP 和 SDK 的模型声明。

写入范围为 `user`、`project`、`local`。用户范围只写新文件；首次写入合并旧用户字段和新用户字段，后者优先，原旧文件不修改或删除。所有更新保留目标文件未改动字段；同一路径的读取、合并和原子替换串行，避免并发写入丢字段。保存后才激活当前会话，事务以实际激活提交为边界：未提交的激活失败只恢复本次文件与metadata版本，后续写入已接管时保留较新内容并明确报告冲突。未激活的取消先等待本次IO完成并CAS回滚，原取消保持取消身份，冲突附为可检查原因或诊断；激活已提交后取消先完成实际状态、metadata和控制器视图的发布，不回滚已生效设置，最终取消归还原拥有者（D54）。

`settings_store.read_settings_layers` 返回每层的 `SettingsLayer(scope, path, values)`；`legacy_user` 是只读来源，三个可写范围由 `settings_store.settings_path` 定位。`settings_store.update_settings` 的回调接收当前原始对象；只有新用户文件尚不存在时才以旧用户字段作为初始对象，已存在的新文件保持独立覆盖层。`cli_settings` 负责终端字段验证、Agent 别名和模型/revision 配对；后续共享调用方可直接读写自己的命名空间，调用和回滚契约见 [interfaces.md](interfaces.md) §11。 原始四层继续全部返回；Hook的用户兼容后备只在对应命名空间消费时选择（§3.2），不改变未知字段保留或permissions合并，也不增加迁移标记（D53）。

`model null`写入前先完整准备最终继承模型及revision；准备失败零写入。实际同ID重开与设置回执、metadata及输入归属共同收尾，重开失败按本次版本恢复，不留下无效`model_reset_pending`或丢失草稿/附件，并保留可用或可恢复的原会话，不静默换ID（D54）。

`SettingsActivation`、`SettingsReopen`及其传递字段、`_layer_updates`预览和`_terminal_base_client`的最初YAML基线引用均为内部内存协调状态，不写入Session Log、机器输出或公开持久schema；文件和metadata版本归属仍使用既有回执/事件记录，不增加设置键或迁移标记。

会话选择和显式 CLI 参数仍在文件层之后合并，用户/项目文件中的 null 模型语义与既有版本一致。权限循环读取合并后的用户层；新增本机层不改变 ACP 已有权限模式枚举。共享文件层不依赖 CLI 或 ACP，后续权限规则与 hooks 复用其原始层及写入服务。

D58要求settings、批准存储与CAS前像只从已打开descriptor确认为regular的源读取；POSIX不得先阻塞打开FIFO，stat/open替换不能让读取或回滚阻塞。后写identity或特殊目标先判冲突并保留，不作为missing/空对象，不覆盖较新写入。原正常symlink语义与各消费者已有长度上限保持，普通regular settings不新增统一字节上限。共享薄文件帮助层`regular_files.open_regular_file`由settings/tools共同依赖，settings不依赖tools；文件类型约束不增加持久字段。

权限/Hook manage及指令write的回执交付后、候选复核期取消同样收束全部owned IO和未提交回滚；原CancelledError及所有清理诊断沿cause/context保留，继承D54跨Task外层包装语义。普通错误类型与后写CAS保护不变（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R03/E02/E04）。

### 3.2 权限规则、命令 Hook 与项目批准

共享 settings 中 permissions/hooks 是独立命名空间，不新增 provider YAML 键；`settings set` 继续只接受已声明终端键，命名空间由其各自宿主服务更新。原始文件层保留其他字段，解析与命名空间错误由对应服务报告。项目批准文件 version=1，entries 按工作区/kind/source/entryId/fingerprint 唯一记录；不保存规则外的密钥正文。原子写入、文件锁、取消归属及 CAS 回滚复用既有设置/Session Log 机制。规则与 Hook 快照属于会话，只有 host 显式变更发布，不根据磁盘内容自动扩大权限。权限、Hook 与 MCP 的显式 reload 共同读取当前批准文件并只发布当前组件的候选；读取错误或取消不部分发布，缺失文件表示无批准。普通 list、执行与同 ID 重开保持已有快照（D55）。

指令文件为 UTF-8 Markdown，来源/导入摘要由 ProjectInstructionRuntime 派生，不创建第二个记忆数据库。对话日志保留每次实际送入模型的有效指令与输入事实，磁盘指令变更不能重写已经接受的历史输入。

`permissions` 的值为 `{allow:string[],ask:string[],deny:string[],additionalDirectories:string[]}`；各键缺省为空数组，`additionalDirectories` 只读取本机层且需宿主批准（[interfaces.md](interfaces.md) §12.2），规则匹配与会话发布见 [interfaces.md](interfaces.md) §12。`hooks` 为事件名到 `{matcher?:string,hooks:[{type:"command",command:string,timeout?:number}]}` 数组的映射，事件、预算与退出语义见 [interfaces.md](interfaces.md) §13。它们与终端键保存在同一文件，互不丢弃未知字段。活动命名空间非法值不能被当作空配置继续执行或回退到旧用户值。

命令Hook按整个用户`hooks`命名空间选取兼容后备：新用户原始对象未声明`hooks`时使用legacy_user的hooks；新用户明确声明该键（包括空对象）后，用户Hook完全由新值提供。活动值非法仍报错，不向旧用户回退；project/local及同一来源中显式多条Hook继续按原顺序保留。四原始层返回、旧文件、未知raw字段及permissions既有追加去重语义保持；不按命令文本去重，不新增持久迁移标记（D53）。

批准文件的实际 JSON 为 `{version:1,entries:[...]}`，entry 字段是 `workspace,kind,scope,source_path,entry_id,fingerprint`，均为非空字符串；kind 为 `permission/hook/mcp/directory`（`directory` 项的 entry_id 与指纹由目录绝对路径决定），fingerprint 为 64 位小写十六进制 SHA-256，workspace/source_path 为规范路径。同一工作区、kind、scope、source_path、entry_id 的新批准替换旧指纹。它与管理响应中的 camelCase `sourcePath/entryId` 不同；不存执行输出、环境变量展开结果或认证正文（`ApprovalTarget.record`（`box_agent/project_approvals.py:30`）、`ProjectApprovalStore._records_from`（`box_agent/project_approvals.py:65`）、`ProjectApprovalStore.set_approved`（`box_agent/project_approvals.py:97`））。

`ProjectApprovalStore`的live批准记录另有仅内存owner token：每次合法live发布更新owner，`ApprovalChange`保存发布前记录及previous/published owner。回滚的磁盘CAS无论成功或失败，都在finally检查当前owner；仅仍由本回执拥有时恢复原记录与previous owner，后续合法发布必须保留。空tuple可被不同发布复用，不能仅凭`_records is published`判归属；同字节新inode、独立store后写与同store再次revoke为空集合均须保护。CAS冲突仍传播，取消诊断按D54/D58完整保留；token不写批准JSON、Session Log、设置或RPC，不改变公开调用签名（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-R03同轮实际验证修复）。

显式组件reload以严格新批准视图和本组件候选在同一边界发布；`refreshed`成功发布才更换原store的内存owner，失败/取消零发布、不取得owner。旧ApprovalChange在原store锁内先比较published_owner；已经失归属时报告SettingsConflictError且不执行任何磁盘rollback，保留新live/文件；仍拥有时才既有磁盘CAS加finally恢复自身owner。核验到收束与同store发布串行，调用方不得持同锁重入，不新增锁。reload可保持磁盘identity不变，故仅在finally保护live记录不能防止旧CAS撤回被新reload收养的文件；同identity、空tuple及四支取消诊断都须覆盖。其他组件和普通list/执行/同ID重开的冻结视图保持；load签名和四字段批准回执不变。fresh同步Hook的user/legacy选择不读批准文件，仅判断project/local有效批准时严格load；已绑定runtime不热读。上述状态仅在内存，无新公开字段、设置键、RPC、持久schema或全局事务框架（D62）。

共享文件层的来源与未知字段保留见 `SettingsLayer/read_settings_layers/update_settings`（`SettingsLayer`（`box_agent/settings_store.py:23`）、`read_settings_layers`（`box_agent/settings_store.py:78`）、`update_settings`（`box_agent/settings_store.py:194`））；终端字段和模型/revision配对在 `CLISettings/load_settings`（`CLISettings`（`box_agent/cli_settings.py:27`）、`load_settings`（`box_agent/cli_settings.py:118`）），权限/Hook各自的解析入口为 `PermissionRulesRuntime.load`、`CommandHookRuntime.load`（`PermissionRulesRuntime.load`（`box_agent/permission_rules.py:70`）、`CommandHookRuntime.load`（`box_agent/command_hooks.py:140`））。

D57的单次批准是当前调用独占continuation中的内存精确路径/操作集合；同一调用的多次原生批准可累计到实际重试结束，调用离开即释放，新的模型调用、嵌套调用及并行child不继承。不保存prompt级父目录或workspace_edit通配grant；approve_rule只按既有schema保存准确规则及指纹批准，approve_session与acceptEdits的明确会话范围不变（终端目录授权选项另写本机设置，见 interfaces §12.2）。批准文件version/entry字段不增加。

权限、命令Hook和已激活指令快照在ACP交出旧state前按session ID/workspace归属保留，失败或取消重开后的同ID重试继承，成功发布或明确关闭后才释放，不隐式读磁盘。输入准备任务与其IO同属会话，close先拒绝新工作并收束未接纳准备，已持久接纳事实保留；start预留/接纳/handle发布不能越过关闭边界。`SessionOptions.project_service_start_reason`是已声明的keyword-only内存可选字段，None沿原推导，显式仅startup/resume/reconfigure；它不改变Skill/Session Log恢复次数，不写Session Log、机器输出或公开持久schema（D59）。

D60的执行确认、`permission.requested`内部observer事件与可选通知接缝均为调用内内存协调，不新增模型参数、RPC或持久字段。runId只属于真实拥有事件的Run，无Run的生命周期/初始输入/空闲压缩可空；已有inputId与provider的parent/child身份保持。on_invoke是实际执行结果确认而非开始时刻或否决门，取消/耐久性控制信号不伪造执行确认。fresh同步Hook探测也按D53只选择并校验活动命名空间，不执行Hook（D61）。

### 3.3 项目指令

指令来源、导入边界、大小限制与修订写入见 [interfaces.md](interfaces.md) §14。AGENTS.md 与 CLAUDE.md 是项目工作指令来源，和 §5 的原生记忆文件分别管理；固定提示词模板与客户端身份不变。

`InstructionSource` 的内容摘要、`InstructionImport(source_id,target_id,line)`、已激活目录、pin集合与合成prompt属于会话内不可变 `InstructionSnapshot`；不在用户目录另写指令索引数据库。宿主来源ID和revision/diagnostics字段见 interfaces §14，真实请求指令仍按本节及 §4.3 的日志要求记录（`InstructionSource`（`box_agent/project_instructions.py:106`）、`InstructionImport`（`box_agent/project_instructions.py:125`）、`InstructionSnapshot`（`box_agent/project_instructions.py:135`））。

D61将`InstructionSnapshot.active_directories`限制为最多1024个canonical唯一目录，与64个指令文件及512KiB总正文独立；超限返回`PROJECT_INSTRUCTION_DIRECTORY_LIMIT`，不发布候选、不改变live状态、旧快照或已生效目录，不静默驱逐。重开继承同一已接纳集合，缺失来源等派生目录记录按runtime所有权释放。该限制不新增持久schema或索引数据库，也不声称实测性能阈值（[05864审查](review/dev-plan1-3b-review-05864da.md) 3B-S01）。

历史/预算/压缩与请求投影共享整组system消息唯一受管项目块，保留消息位置映射、非项目内容和canonical history。授权访问后的局部激活覆盖JSONL、邮件、表格、明确目录的grep/glob及附件输出；首写发现新规则先交付/重试且零创建。重叠授权根合并合法祖先链而不越权，冗余根不能缩减指令。import构造/expanduser/resolve失败保留父来源、revision、line、target诊断及宿主修复入口，不能送模部分指令。管理输入及前像/最终读写按§3.1与interfaces§11.2拒绝特殊文件，既有64KiB+1读取上限保持。

### 3.4 MCP 项目来源

`.mcp.json` 沿用户 MCP 的 mcpServers 对象格式；`${VAR}` 保留原文，只在运行副本展开。scope 文件更新保留无关字段，项目批准沿 §3.2 的私有指纹记录。项目及显式 Session 来源只在会话目录生效，不写进全局 MCP 来源或借同名用户凭据。详细优先级、管理接口和普通资源界限见 interfaces.md §15。

### 3.5 自定义命令与类型快照

命令为用户/项目 commands 顶层 UTF-8 Markdown，五个前言字段及数量/大小限制见 interfaces.md §16；文件SHA-256为定义修订。Agent 类型继续使用现有 agents JSON/YAML/Markdown，不引入第二个格式；解析快照保留 extends 合并后的声明字段集合，用于区别省略和显式设置。类型能力、局部策略及一次性内存handoff见 [interfaces.md](interfaces.md) §17。

类型纯值字段为 `name,description,instructions,model,effort,permission_mode,tools,mcp_servers,skills,execution_profile,auto_compact,compact_threshold,declared_fields,extends_chain,sources,revision`；集合在 JSON 中为数组，sources每项为来源name/scope/path三元组，内建来源的path为空字符串；revision属于合并后的整个类型。`AgentTypeDefinition` 与 `AgentRegistry.resolve_type` 保留继承声明，不把null或默认standard误作显式覆盖（`AgentTypeDefinition`（`box_agent/agent_types.py:10`）、`AgentRegistry.resolve_type`（`box_agent/agent_profiles.py:179`））。命令调用快照的确切字段见 §4.3 与 interfaces §16.3。

### 3.6 目录信任记录

`<home>/trusted-folders.json` 为 `{"version": 1, "folders": ["<绝对路径>"]}`。信任的键是工作区所在 Git 仓库根，不在仓库中时为工作区目录；子目录继承。用户主目录不写入，对它的接受只在本进程内有效，会话重开不再询问。读取与更新持有同一文件锁；更新过程整体读改写，写入为原子替换；文件内容非法时报错，不按已信任处理。只有现代输入的交互终端读写它。

## 4. 会话

- 会话存放在 `sessions/<会话 ID 的 SHA-256>/session.jsonl`：首行为 `type: "session"` 的头记录，其后为按顺序追加的事件。Session Log（`box_agent/session_log.py`）是会话持久状态的唯一来源；终端的会话元数据随它保存，不另建消息数据库。
- 同一会话同一时刻只有一个写入者；关闭或交接时先停止写入者再释放归属。
- 回收、恢复、永久清理、分叉、非破坏回退与导出由 `session_control.py` 实现（[ui.md](ui.md) §5.4）。回退不删除已写入的事件。
- 上下文压缩先把工具结果的编辑写入 Session Log，再更新内存中的历史；被裁掉的用户原文归档保留，用户显式引用的资源在压缩后仍可取回。
- 超限的工具结果转存在会话目录，消息中保留引用。
- L05 的会话附加目录保存为 `cli/metadata` 事件中的 `extra_allowed_directories: string[]`，内容是规范化、去重后的绝对目录路径；旧会话缺失时按空集合读取。目录只属于当前 ID，同 ID 重开会在最终取得 writer 归属后重新读取、检查存在性并合并本次显式 `--add-dir`，不能用启动前旧快照覆盖期间已保存的新值；新会话、工作区切换与分叉的新 ID 不继承。提交前失败不发布新权限；已开始的写入按既有取消收束语义完成，目录权限、输入根和项目指令根/快照一致发布。磁盘 I/O 故障沿 Session Log 原有不可继续状态处理。该字段不进入用户或项目设置，待发输入仍只在同进程同ID重开时交接；调用与错误契约见 [interfaces.md](interfaces.md) §10。

- 自定义命令与MCP资源沿原输入事实做增量记录：原请求指纹与冻结展开、定义修订、引用来源、文本或附件哈希分别保存，旧schemaVersion=1输入仍可读。内部受管资源事实由宿主准备服务生成，不能从用户context接收授权标记。
- MCP二进制附件存会话owned sidecar，按内容摘要命名，引用先持久化再接纳；恢复校验哈希且不重读远端；fork复制被引用的owned附件并归新Session，原输入指纹不变、不授予旧Session目录访问。没有原生SessionLog的直接Agent使用自有临时store并在close释放，不承诺跨进程恢复；SessionStorePort不要求path，其他合法存储沿此临时归属，不从其推断磁盘目录。单输入界限与精确只读授权见 interfaces.md §15.3。
- 冻结命令的schemaVersion=1字段与MCP资源事实的各content形状分别见interfaces.md §16.3、§15.4，避免用变化定义或远端数据重解释旧输入。
- 子代理handoff仍是同实例、最多32项的一次性内存状态，保存解析类型和实际capability/specifier/model纯值快照；不是可跨重启的会话恢复格式。


### 4.1 本地代码检查点与恢复事实

交互CLI启用的回合检查点为Session拥有的增量sidecar，SessionLog仍是会话历史的唯一真相；ACP宿主提供的change_checkpoint目录与版本1元数据、版本2file_changes回执保持原义。未启用、旧会话或fork继承的历史不伪造代码快照。

manifest记录版本、session/turn/workspace、历史revision、受管相对路径、before完整快照引用/摘要、末次after摘要、连续性和不可用原因，状态见interfaces§18。保留最多100个未过期回合/512MiB正文，单文件前后均不超过50MiB，每回合最多2048条路径、每类原因/提示最多32条；open捕获重开为interrupted-capture不可用，捕获容量超限为capture-limit不可用；引用计数清理不能删除仍被有效记录使用的正文。恢复journal保存operation ID、历史目标、文件计划及逐步提交/补偿状态；以磁盘文件和已flush的SessionLog事实判断是否完成，不能把已持久成功的history/revise当作未提交回滚。 code重试复用已完成操作ID；后续both补做用独立journal ID关联整个原code操作组，分别判定code事实与新history/revise提交，不接受部分操作组或不连续的文件计划。

code-only恢复保留原会话回合，持久记录真实runtime恢复事实并失效相关读缓存；同operation的重试不重复追加。both在文件恢复后持久提交history/revise再发布live，无法安全补偿时保留recovery_required与必要快照供诊断。同ID重开可恢复状态，fork不借父代码检查点。细则、覆盖边界与取消语义见interfaces§18。

K02新建活动存储位于原日志目录的 `code-checkpoints/generations/<generation>/`，其下为 `manifest.json`、`blobs/<sha256>`、`journals/<operation-id>.json` 与 `captures/<checkpoint-id>/before/<relative-path>`；captures只复用原before快照机制，回合收束后清理。`log_identity` 是持久SessionLog header的五字段对象 `{version,id,createdAt,cwd,recoverySource}`，缺省recoverySource明确为null，其他值保留header原值；generation为该对象按key排序、无分隔空白、ensure_ascii=false编码的UTF-8 JSON之SHA-256小写摘要。普通追加、revision或同ID重开不改变此身份，重建的recoverySource使新世代拥有独立命名空间。manifest/journal/blob原子替换并fsync文件；POSIX还fsync父目录，Windows不调用目录fsync。

| 记录 | 实际字段 |
| --- | --- |
| manifest | `version:1,session_id,workspace,log_identity,checkpoints` |
| checkpoint | `id,turn,start_seq,history_revision,state,files,reasons,warnings,restore_operation`；可选`last_conflict:{code,paths}` |
| files中的相对路径条目 | `path,before_sha256,before_blob,before_size,before_mode,after_sha256,after_size,writes,pending,pending_before` |
| journal | `version,operation_id,session_id,workspace,log_identity,state,mode,checkpoint_ids,target_turn,revision,source_operations,previous_checkpoints,files,conflicts,warnings` |
| 恢复文件计划的补充字段 | `original_identity,rollback_mode,rollback_blob,prepared_identity,applied`；按进度增`intent,compensation_intent,compensated,compensated_identity,already_satisfied,required_identity,identity_rebased_by` |

新建文件的before摘要和blob为null，空文件使用真实空字节摘要，两者不混同。journal状态为restoring/restored/aborted/recovery_required；文件身份为`[dev,ino,size,mtime_ns]`，prepared_identity和intent在文件替换前持久化。source_operations关联已完成code组，previous_checkpoints保留补偿时所需的旧状态和操作归属。最多100个未过期回合；过期项保留轻量诊断并清空文件引用，restoring/recovery_required的证据优先保留，共享blob按引用回收。

没有新增SessionLog事件类型。code恢复沿既有`user/message`类别保存显式`source="runtime",name="file_restore"`，它是系统运行事实，不是新用户提交；both沿`history/revise`。两者携带`code_checkpoint_restore:{operation_id,mode,paths}`，paths为相对路径数组；both的revision_id须等于operation_id。成功判定要求正确事件类别、source/name、mode及匹配revision，普通用户消息或其他事件中的同名字段不能充当已提交证据。

格式生产与恢复入口：`FileCheckpointStore._save`（`box_agent/file_checkpoints.py:347`）、`FileCheckpointStore._save_journal`（`box_agent/file_checkpoints.py:356`）、`FileCheckpointStore.prepare_restore`（`box_agent/file_checkpoints.py:645`）、`FileCheckpointStore._result`（`box_agent/file_checkpoints.py:753`）、`FileCheckpointStore._recover`（`box_agent/file_checkpoints.py:875`）；已提交事实由 `is_code_restore_fact`（`box_agent/session_history.py:55`）与 `SessionLog.has_committed_code_restore`（`box_agent/session_log.py:526`）识别。对外状态、错误码和服务签名见 [interfaces.md](interfaces.md) §18.4。

D68迁移：当前generation目录不存在时，未重建日志可以采用原 `code-checkpoints/` 根下session/workspace一致、身份缺省或相同的旧manifest；采用后仍在旧根运行，不搬移快照。仅无recoverySource且manifest尚未绑定身份的迁移过程允许无身份journal，已补同一身份的journal也可接续；先逐个保存journal的log_identity，最后保存manifest的log_identity。中断重开可继续迁移，不在全部顶层归属核验完成前采用row或恢复journal。已绑定manifest下的无身份journal、任何不匹配的manifest/journal，以及重建日志遇到的旧根均不得借用；把该完整活动根重命名为同级 `<原目录名>.isolated-<uuid>` 保留证据，再建立当前generation目录。既有其他generation保持原样，不参与当前世代恢复。

隔离目录和其他世代属于诊断证据，不参与当前活动存储的恢复、引用GC和配额；当前世代仍受100个未过期回合、512MiB正文、单文件50MiB、每回合2048路径的原限制。保留证据不会耗尽新世代的捕获额度，也不自动删除旧证据或新增全局配置。prepare/commit取消先等待实际工作收束，再交付同一原取消；原取消与后到I/O错误的cause/context诊断全部保持可达，没有取消时保留普通错误类型。会话用户来源属于当前有效用户事实的宿主投影，conversation/both激活及提交后取消收束时同步，不能保留撤回分支的工具环境正文。

D70来源投影沿SessionLog.history_messages的有效原始事实，保留source=user的同回合补充与旧块状文本，排除runtime、工具和local_reply；命令使用originalInput。MCP成功展开前在既有context.input_context中保留schemaVersion=1与userRequest，已有对象和值不覆盖；不改变输入ID、冻结指纹或重放正文。旧MCP没有可证明原文时不加入来源投影，对话重放仍保持。历史无独立标识的source=user合成文本不能靠位置或内容猜测剔除。成功激活回调同步来源；已提交但激活未走到回调时在同一配置门内补一次，回调自身失败不重试，code-only及未提交/日志失败路径保持。

### 4.2 资源卸载

T04复用原SessionLog非破坏surface与ToolResultStorage，不增建全文存储。仅有出处且可恢复的完整read_file正文可替换为短占位；原全文仍可取回，系统/用户/指令pin与工具配对保持。持久成功后才发布live并失效旧资源覆盖标记。节约指标使用同一估算器，不能混合API usage与本地估算口径；SummarizationEvent及compaction/end可带resource_shedding四项诊断（tokens_before/after/saved/transformed），只在实际持久变换后报告成功。细则见interfaces§19。

单节点卸载沿 `SessionLog.replace_surface_message` 新增原事件类型的 surface 派生记录：`surfaceOp:{op:"replace",start:原seq,end:原seq}`、`sourceEventSeqs:[原seq]`，data保留消息及可用images/contextUsage，增加 `surfaceDerived:true` 与 `edit:{reason:"resource_shedding"}`；原 `tool/result` 的执行result不复制成第二次执行事实。候选正文和指标均在成功提交后才对外发布（`SessionLog.replace_surface_message`（`box_agent/session_log.py:1381`）、`SessionLog._surface_edit_args`（`box_agent/session_log.py:1392`）、`_run_agent_loop_impl.commit_compaction`（`box_agent/kernel/loop.py:1411`））。

整段交接策略的运行时摘要锚点（`source=runtime`、`compaction_node=summary_head`）可带 `summary_references`：按时间排序的 `[工具名, 文件路径或 null, 原工具调用消息序号或 null]` 数组，最多十项。该字段只用于重建定位索引，不作为授权、成功证明或独立请求参数。缺省或旧记录表示无可继承索引，不反向解析摘要文本。具体策略见[上下文交接策略](compaction-strategies.md)。

部分压缩（回退菜单的两项摘要动作）用同一 `replace` 操作替换任意连续区间：`start`、`end` 为区间首尾原seq，`sourceEventSeqs` 为被替换区间，区间之后节点的seq不变；对应 `compaction/end` 的 `cutSeq` 为 `null`。回退、恢复与导出按同一规则读取。

D69：候选临时减少摘要输入不等于完成资源变换。摘要cut后按最终surface真实替换集合生成resource_shedding；prefix-only没有完成诊断，混合候选只计实际suffix。全文已外置的无日志入口按最终live替换计数，不要求不存在的surface seq。

### 4.3 日志外壳、事件与输入事实目录

以下是原生 SessionLog 格式目录，不替代 ACP/CLI 的传输 DTO。日志使用 UTF-8 JSONL，`version=1`；header 为 `{type:"session",version,id,createdAt,cwd,parentSession?,origin?,delegationDepth?}`，createdAt为毫秒时间戳。事件外壳为 `{type,seq,time,data,ignorable?,surfaceOp?,sourceEventSeqs?}`，seq从0递增，time为毫秒时间戳。未知且非ignorable事件阻断读取，显式ignorable扩展可被旧读取者跳过；读取未知普通字段与必需特性标记是两种机制（`SessionLog.create`（`box_agent/session_log.py:656`）、`SessionLog.append`（`box_agent/session_log.py:893`）、`SessionLog._open`（`box_agent/session_log.py:734`））。

| 原生事件目录 | data字段或引用结构 | 生产/读取入口 |
| --- | --- | --- |
| `turn/start`、`turn/end` | start含turn；end含turn/reason，未真正派发的header可附undispatchedHeaderSeq | `Agent.run_events`（`box_agent/agent.py:1556`）、`SessionLog.append`（`box_agent/session_log.py:893`） |
| `usage/call` | 启用增强日志后，终端在本轮每次模型响应结束、执行后续工具前追加，`ignorable=true`。数据为 `schemaVersion:1`、`turn_id`、`call_id`、`call_kind`（`main` 主请求、`context_summary` 同轮压缩摘要）、单次 `input_tokens`（总输入）、`cached_input_tokens`（命中输入）、`cache_creation_input_tokens`（缓存写入）、`output_tokens`。缓存包含在总输入中；未知为 null，明确上报的 0 保留。按轮次、类型分组，按请求 ID 去重；主请求命中率只对有命中数和正输入的记录求命中总和 / 输入总和，不叠加助手消息或轮末汇总。不含异步记忆、子代理及轮外请求，不影响重放。 | `box_agent/cli_turn_metrics.py` |
| `cli/turn-metrics` | 交互终端在 turn/end 后追加，`ignorable=true`。assistant_seq 指向原助手消息；中断等没有成功行时为空。record 只含 verb、duration（整秒）、at（原 HH:MM）、speed（整数 tok/s 或空）、cached/prompt（本轮可计算命中率的缓存读取/输入合计）。仅用于显示，按有效历史恢复，不进入请求或上下文。 | `box_agent/cli_turn_metrics.py` |
| `turn/binding`、`history/revise` | binding含turn_id/prompt_fingerprint/input_fingerprint；revision含revision_id/previous_revision_id/restore_through_seq/target_turn_id/turn_id/prompt_fingerprint，可增reason及§4.1恢复事实 | `BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`）、`revision_request`（`box_agent/session_history.py:66`）、`rewind_revision`（`box_agent/session_history.py:179`） |
| `step/start`、`step/end` | turn/step；原生StepEnd事件中的执行计时不复制到这两个持久事件 | `Agent.run_events`（`box_agent/agent.py:1556`） |
| `user/message` | Message字段直接位于data，显式保存source；可附input_facts、images、surface派生元数据及§4.1恢复事实 | `SessionLog.append_unlogged_messages`（`box_agent/session_log.py:1162`）、`SessionLog._append_surface_message`（`box_agent/session_log.py:1339`） |
| `assistant/message`、`tool/result` | turn/step/message；assistant可附modelRound/contextUsage，tool可附真实result或恢复时的error，images和surface元数据沿各自节点保存 | `SessionLog.append_unlogged_messages`（`box_agent/session_log.py:1162`）、`SessionLog._append_message_event`（`box_agent/session_log.py:1013`） |
| `assistant/chunk` | 旧流式记录的兼容事件，当前规范消息保存使用assistant/message；不把旧分块当新一轮响应 | `KNOWN_EVENT_TYPES`（`box_agent/session_log.py:110`）、`SessionLog.replay`（`box_agent/session_log.py:1522`） |
| `tool/call` | turn/step/callId/name/arguments，可选tool_id/server_name | `ToolMessageCommitter.record_call`（`box_agent/kernel/tool_messages.py:33`） |
| `input/contract`、`tools/contract` | 分别为schemaVersion:1及工具接口version；必要特性标记不设ignorable | `SessionLog._append_message_event`（`box_agent/session_log.py:1013`）、`SessionLog.bind_tool_interface_version`（`box_agent/session_log.py:493`） |
| `input/adopted` | id/fingerprint/files，表示实际请求已接纳的文件版本，不是仅解析成功 | `DefaultContextEngine._prepare_request`（`box_agent/context_input.py:525`） |
| `request/header` | turn/step/header，可增replacesHeaderSeq指同日志同turn/step的被替代准备头；兼容无seq Store用replacesPreviousHeader:true指紧邻同turn/step请求头；header含config(provider/model及可选maxOutputTokens)、system、tools。排除被替代与未发送记录后，最终system对应本次实际送模投影，不能用旧canonical指令或被替代准备头替代 | `_run_agent_loop_impl`（`box_agent/kernel/loop.py:688`）、`SubAgentTool._run_batch_files_impl`（`box_agent/tools/sub_agent_tool.py:1299`） |
| `request/context` | turn/step/provider/model及可选headerSeq/tokenLimit/reactiveRetry/autoMemoryContext/skillReferences/imageContext/inputContext；imageContext.requestSize 可附 body_headroom_bytes（扣除参数预留后的剩余字节）和 near_body_limit（达到有效请求预算的 80%，只作诊断）；有原生seq返回时新内核headerSeq指原准备头，无seq时省略，后续header修订复用该请求context；独立图片上下文记录也可只含imageContext | `_run_agent_loop_impl`（`box_agent/kernel/loop.py:688`）、`DefaultContextEngine`（`box_agent/context_input.py:97`） |
| `goal/change`、`plan/write`、`todo/write`、`skill/change` | 分别以goal、plan、todos、skills保存该组件的原生对象；Skill引用正文沿会话skill-references快照恢复 | `Agent`（`box_agent/agent.py:468`）、`PlanWriteTool.execute`（`box_agent/tools/plan_tool.py:286`）、`TodoWriteTool.execute`（`box_agent/tools/todo_tool.py:683`）、`SkillRuntime`（`box_agent/skill_runtime.py:28`） |
| `compaction/start`、`compaction/summary`、`compaction/end` | 当前start/end使用format:2与turn/step；start含estimatedBefore/tokenLimit；end含mode、切点/摘要范围及估算、重试/降级信息，可带resource_shedding。summary为兼容摘要记录，不等同新用户输入 | `_run_agent_loop_impl`（`box_agent/kernel/loop.py:688`）、`compact_session`（`box_agent/context_control.py:112`）、`KNOWN_EVENT_TYPES`（`box_agent/session_log.py:110`） |
| `surface/reset`、`session/end-seed` | 前者含reason，重置活动投影而不删除原事件；后者是恢复边界保留标记 | `SessionLog.reset_surface`（`box_agent/session_log.py:1501`）、`SessionLog.prepare_resume`（`box_agent/session_log.py:1764`） |
| `subagent/descriptor` | version:1/mode:"one-shot"/provider:"local"，可含label和delegation；delegation持有本次实际类型/能力/模型快照，父引用不替代child日志 | `SubAgentTool._create_child_session_log`（`box_agent/tools/sub_agent_tool.py:323`） |

D75（5A-IFACE-02）的最终记忆撤销只追加同类型header修订：`replacesHeaderSeq`指同SessionLog、同turn/step的原准备头seq，完整header保留config/tools并替换system；context的`headerSeq`继续指原准备头，修订复用该context。读取时先排除被替代头，再应用同turn的`undispatchedHeaderSeq`；修订门后取消时该标记指修订头，两条记录均不能算作已发送。无修订的旧日志沿原语义；崩溃且缺少发送回执仍为未知，不推断成功。原始事件API保留全部物理记录，canonical history和已有JSONL字节前缀保持；child独立seq域，现有完整前缀fork及原样export保留关系。仅单调移除分支在provider前追加/flush修订，失败或取消零调用；可选preload在之后最终claim才选择，`stage_ignorable`不替代主日志门。append历史上允许返回None的最小Store继续受支持，不把返回dict的类型标注变成新拒绝门；无seq时用replacesPreviousHeader:true指有序记录中紧邻的同turn/step准备头，不生成假seq。读取优先使用整数replacesHeaderSeq，缺省时才使用这一相邻替代标记，不跨不同请求；无新字段的旧日志保持，旧读取器可接受普通字段但不自动理解修订。具体顺序、消费者与兼容边界见interfaces §9.5。

`Message.input_facts` 的当前输入格式仍为schemaVersion=1，以下增量字段可以共存；旧输入缺省字段不从新的文件或远端资源推测补写。

| 字段 | 持久含义 | 源码位置 |
| --- | --- | --- |
| `schemaVersion,id,fingerprint,blocks,context,workspace,policy,resourceImages` | 基础接纳事实；id为原input_id或生成ID，fingerprint始终代表原始UserInput的blocks/context；blocks是本次有效输入，workspace为规范路径；policy和resourceImages缺省空对象 | `prepare_user_input`（`box_agent/input_preparation.py:113`）、`aprepare_user_input`（`box_agent/input_preparation.py:66`） |
| `blocks[]` | text为type/text；持久图像为type/mimeType/sha256/imageIndex，不把原base64再放入此字段；resource_link保留经过校验的资源描述。命令与MCP展开只改本次有效blocks，不改原始指纹 | `prepare_user_input`（`box_agent/input_preparation.py:113`）、`freeze_mcp_resources`（`box_agent/mcp_input_resources.py:261`） |
| `context.files[]` | name/path/uri/size/version:{algorithm:"sha256",digest}，可有title/mimeType；这组路径由文件输入准备器生成，不从用户自填context接收 | `normalize_file_inputs`（`box_agent/input_resources.py:14`） |
| `commandInvocation` | schemaVersion/name/source:{scope,path}/revision/originalFingerprint/originalInput/expandedInput/model/allowedTools；保存命令定义和原始/展开输入，区别null继承与[]无工具；完整规则见interfaces§16.3 | `CommandInvocation.snapshot`（`box_agent/custom_commands.py:110`） |
| `mcpResources[]` | server/uri/contents；text内容为type/text/mimeType/size/sha256，image为type/mimeType/sha256/imageIndex，blob为type/contentRef/sha256/size/mimeType。contentRef固定为resources/&lt;sha256&gt;，正文按当前会话归属保存，fork复制并重绑文件URI | `freeze_mcp_resources`（`box_agent/mcp_input_resources.py:261`）、`PreparedResourceBatch.add`（`box_agent/mcp_input_resources.py:155`）、`SessionResourceStore`（`box_agent/mcp_input_resources.py:78`） |
| `images, image_result, image_tool` | images引用既有SessionImageStore元数据；后两项保存附件工具的实际文字/结果，不把重新解析当作已执行 | `Agent._prepare_input_attachments`（`box_agent/agent.py:1185`）、`Agent.add_user_message`（`box_agent/agent.py:1221`） |
| `kind, policy` | 补充输入可用kind:"user_supplement"；policy由宿主准备路径附turn_hints、local_reply、goal_objective等实际策略，不能借UserInput.context授权 | `submit_user_input`（`box_agent/injections.py:133`）、`Agent.add_user_message`（`box_agent/agent.py:1221`）、`AgentService.start`（`box_agent/agent_service.py:45`） |

原始输入身份先去重，再冻结命令和资源，最后接纳并持久化；冻结快照不改宿主输入ID，接受记录查询有效历史而不只查当前模型上下文，压缩保留、reset/历史修订按原时间线撤销。已接受重放不再次读取定义或远端。保存路径和运行顺序见 interfaces §15.3–16.3。动态项目指令的有效system保存在实际请求记录中，未写回已接受用户输入。

### 4.4 可忽略扩展与恢复元数据

| 扩展 | 字段与边界 | 源码位置 |
| --- | --- | --- |
| `cli/metadata` | 组件提交的增量对象；title、终端选择与extra_allowed_directories等同名键按后写合并，不覆盖整份旧metadata | `SessionService.record_metadata`（`box_agent/session_control.py:375`）、`_metadata`（`box_agent/session_control.py:127`） |
| `input/context` | turn_id及当次通过校验的输入上下文；与Message.input_facts的冻结事实分别保存 | `BoxACPAgent._prompt`（`box_agent/acp/__init__.py:3710`） |
| `connectors/discovery-contract` | version:1，标记原生连接器发现契约 | `bind_discovery_mode`（`box_agent/tools/connector_discovery.py:105`） |
| `memory/system-snapshot`、`memory/session-preload`、`memory/desktop-attempt` | 前两项见§5.8；桌面attempt为turn_key/timestamp，记录尝试归属，不含凭据 | `MemoryHistory`（`box_agent/memory.py:3118`）、`DesktopMemoryRuntime._prepare_attempt`（`box_agent/desktop_memory/runtime.py:205`） |
| `mcp-app/snapshot`、`mcp-app/interaction` | 原工具卡片快照与交互收据；interaction含version/toolCallId/interactionId/signature/name/arguments/status及对应结果/错误；历史修订不撤销已发生的远端副作用或去重事实 | `McpAppsACP.capture`（`box_agent/acp/mcp_apps.py:346`）、`McpAppsACP._execute`（`box_agent/acp/mcp_apps.py:698`） |
| `completion.paused`、`completion.closed`、`completion.check` | 均带turn_id；paused为version/checks/repairs/failures，closed只关闭既有任务状态，check为passed/checks/issues；具体能力checkpoint由对应工具持有 | `CompletionContext.record`（`box_agent/tools/completion_checks.py:24`）、`CompletionChecks.suspend`（`box_agent/tools/completion_checks.py:105`）、`CompletionChecks.close_pending`（`box_agent/tools/completion_checks.py:134`）、`CompletionChecks.check`（`box_agent/tools/completion_checks.py:180`） |
| `chat/reference`、`chat/reference_deleted` | 前者含root与已保留依赖闭包paths，后者含实际删除的paths；用于聊天产物引用与删除保护，不是文件检查点 | `ChatReferences._append`（`box_agent/tools/chat_references.py:459`） |

assistant消息可附 `contextUsage:{version,route,history,tools,requestOnly,contextTokens,outputTokens,sha256,inputTokens?,localInputTokens?,localReplyTokens?}`，它是请求计量恢复证据，不是新增provider usage字段；按摘要校验后恢复，未知或不一致记录不伪造已验证测量。图片引用、modelRound与surface派生标记由原SessionLog消息层保存，普通 `Message.model_dump` 不能代替完整事件外壳（`_context_usage_metadata`（`box_agent/session_log.py:200`）、`_restore_context_usage`（`box_agent/session_log.py:225`）、`SessionLog._append_message_event`（`box_agent/session_log.py:1013`））。

## 5. 记忆

### 5.1 后端与目录归属

本节由 X02 建立格式目录，源码位置已按本文 X16 基线重新核对。后端由 `agent.memory_backend_type` 选择；以下本地文件表适用于 `MemoryManager`，不能套用于远端服务或桌面宿主的存储。

- `local` 使用 `agent.memory_dir`（默认 `<home>/memory`）。身份 `memory_tenant_id=default`、`memory_user_id=default` 保留该目录；其他身份使用其下 `identities/<摘要>/`，摘要是 `[tenant_id, user_id]` 的 JSON UTF-8 内容的 SHA-256。空身份值归一为 `default`。源码：`memory_identity`（`box_agent/memory.py:3627`）、`scoped_memory_dir`（`box_agent/memory.py:3632`）。
- `memsense`、`generic`、`mem0`、`memu` 使用远端记忆，同时构造同身份的本地管理器承载纠错记录；远端模式不启用本地自动提取与维护。后两项目前复用通用 HTTP 映射，没有独立原生协议适配。源码：`uses_local_memory`（`box_agent/memory.py:3640`）、`create_memory_backend`（`box_agent/memory.py:3645`）、`ExternalMemoryBackend`（`box_agent/memory.py:3685`）、`prepare_memory`（`box_agent/session_assembly.py:101`）。
- `desktop` 由桌面宿主管理数据、身份与授权，不构造可写本地管理器，`corrections=None`；不能回落为其他后端。源码：`create_memory_backend`（`box_agent/memory.py:3645`）、`DesktopMemoryBackend`（`box_agent/desktop_memory/backend.py:76`）。
- 测试把 `BOX_AGENT_HOME` 与记忆目录指向临时目录，不读取真实记忆或凭据；身份隔离已有用例 `test_local_default_reuses_existing_storage_and_other_identities_are_isolated`（`tests/test_memory_backends.py:130`）。

### 5.2 本地文件目录

下表均相对于当前身份的记忆目录，文本采用 UTF-8。

| 文件 | 格式、用途与更新时机 | 源码位置 |
| --- | --- | --- |
| `MEMORY.md` | 普通 Markdown 核心正文，无 `ctx` 元数据头；读取时去首尾空白，覆盖写入时加末尾换行；随路由摘要用于召回 | `MemoryManager.memory_file`（`box_agent/memory.py:706`）、`MemoryManager.read_core`（`box_agent/memory.py:761`）、`MemoryManager.recall`（`box_agent/memory.py:1584`） |
| `.memory.lock` | 本地记忆协作事务锁，复用 SessionLog 的平台文件锁机制；同目录实例/线程共享可回收的重入锁，外层事务取得一次进程锁，嵌套事务沿用。锁文件不保存核心正文或候选内容 | `_MemoryTransaction`（`box_agent/memory.py:588`）、`_memory_transaction`（`box_agent/memory.py:599`）、`MemoryManager.context_transaction`（`box_agent/memory.py:668`）；事务边界见 §5.7 |
| `memory_summary.md` | 自动生成的 Markdown 路由索引；含检索指引、最多 12 个主题及每主题最多 16 个词，不含完整经验正文。主题写入与读取摘要时刷新；无内容时首次不创建，已有文件则写“无可搜索记忆”摘要 | `_MEMORY_SUMMARY_FILENAME`（`box_agent/memory.py:320`）、`MemoryManager._write_context_entries`（`box_agent/memory.py:921`）、`MemoryManager.read_memory_summary`（`box_agent/memory.py:956`） |
| `v2/state.json` | 首次建立 v2 时创建的切换标记，已有文件不重写；字段见下方 JSON | `MemoryManager._ensure_v2_state`（`box_agent/memory.py:1051`） |
| `v2/experiences/<topic>.md` | 当前可写经验分片，使用 §5.3 的 `ContextEntry` 记录；默认主题为 `general`，`corrections` 为纠错专用主题 | `MemoryManager.__init__`（`box_agent/memory.py:635`）、`MemoryManager.write_context`（`box_agent/memory.py:824`）、`MemoryManager.write_correction`（`box_agent/memory.py:1101`） |
| `v2/experiences/_index.json` | 主题 slug 到索引记录的 JSON 对象；每项为 `count`（记录数）、`last_updated`（最大的 `last_used`）、`hits_total`、`terms`（排序后最多 120 个词）。记录数包含非活动纠错，词表跳过非活动或无验证的纠错；主题保存时更新，主题集合不符或缺 `terms` 时重建 | `TopicStore.ensure_index`（`box_agent/memory.py:403`）、`TopicStore._write_index`（`box_agent/memory.py:506`）、`TopicStore._index_record`（`box_agent/memory.py:547`） |
| `context/<topic>.md`、`CONTEXT.md` | v2 之前的主题分片与单文件格式；保留原文件。`memory_search` 仅在 v2 无命中时回退；`memory_read/read_context` 直接合并 v2 与旧正文，提取及追加去重也使用该兼容读取。不自动迁移，不参与当前维护或提升 | `MemoryManager.__init__`（`box_agent/memory.py:635`）、`MemoryManager._read_legacy_context_entries`（`box_agent/memory.py:908`）、`MemoryManager.read_context`（`box_agent/memory.py:816`）、`MemoryManager.search`（`box_agent/memory.py:1333`） |
| `CONTEXT.archive.md` | 与经验相同的 `ctx` 记录格式；保存衰减条目与语义冲突中的淘汰条目，不自动注入，也不参与普通搜索 | `MemoryManager.archive_file`（`box_agent/memory.py:745`）、`MemoryMaintainer._decay_transaction`（`box_agent/memory_maintainer.py:195`）、`MemoryMaintainer_Conflict._resolve_conflicts._apply_conflict_results`（`box_agent/memory_maintainer.py:724`） |
| `trash/YYYY-MM-DD/context-archive-HHMMSS.md` | 过期归档条目的软删除快照，保留记录元数据 | `MemoryMaintainer._cleanup_archive_transaction`（`box_agent/memory_maintainer.py:226`） |
| `trash/YYYY-MM-DD/compact/<topic>.<时间戳>.md` | LLM 压缩覆盖前的各主题 Markdown 原文；时间戳中的冒号替换为连字符 | `MemoryMaintainer_Compact._compact`（`box_agent/memory_maintainer.py:387`）、`MemoryMaintainer_Compact._compact._commit_compaction`（`box_agent/memory_maintainer.py:450`） |
| `.maintainer_last_run` | 一行 UTC `YYYY-MM-DDTHH:MM:SS`，用于维护间隔判断；各阶段分别容错，因此存在该标记不表示每个阶段均成功 | `_now_iso_stamp`（`box_agent/memory_maintainer.py:79`）、`MemoryMaintainer._last_run_marker`（`box_agent/memory_maintainer.py:100`）、`MemoryMaintainer.run_if_due`（`box_agent/memory_maintainer.py:115`） |
| `.openclaw_imported` | 单行 `no-content` 或 `done`，阻止重复导入。显式设置 `BOX_AGENT_HOME` 时不读取全局 OpenClaw 文件，也不创建此标记 | `MemoryManager._openclaw_imported_marker`（`box_agent/memory.py:1630`）、`MemoryManager.import_openclaw`（`box_agent/memory.py:1661`） |

`v2/state.json` 的字段和值如下（时间为虚构示例）：

```json
{
  "schema_version": 2,
  "cutover_at": "2026-01-01T00:00:00",
  "legacy_context_policy": "explicit_search_fallback_only",
  "legacy_promotion_policy": "disabled"
}
```

`topic` 转小写，空白与文件名不安全字符折叠为 `-`，去掉首尾连字符，最长 64 字符，空结果为 `general`；保留中文等非 ASCII 字符。合法前导下划线不是保留域：已经接受的 `_*.md` 与普通主题同样参加枚举、读取、追加合并、搜索路由及索引；内部 `_index.json` 仅按精确文件类型排除，不能扩大为全部下划线文件。一次全量主题写入会删除已无记录的合法主题文件；定向写入只修改涉及主题。兼容读取既有已接受名称，不通过事后拒绝或重命名代替正文保全（D75、5A-DATA-02）。源码：`_TOPIC_SLUG_FORBIDDEN_RE`（`box_agent/memory.py:315`）、`_slugify_topic`（`box_agent/memory.py:325`）、`TopicStore.write_all`（`box_agent/memory.py:415`）、`TopicStore.write_topics`（`box_agent/memory.py:439`）。

### 5.3 经验与纠错记录

每条记录为一行 `<!-- ctx key=value ... -->`，后接可跨行的正文，记录之间空一行。正文首尾空白在解析时去掉，`content` 不放在头部。普通新记录的示例：

```markdown
<!-- ctx id=ctx_20260101_000000_a1b2c3 created=2026-01-01T00:00:00 last_used=2026-01-01T00:00:00 hits=0 source=tool confidence=1.00 topic=project -->
- Example 项目的验证命令为 pytest。
```

| 字段 | 持久化含义与缺省 | 源码位置 |
| --- | --- | --- |
| `id` | `ctx_<UTC年月日_时分秒>_<6位随机十六进制>`；缺失时生成 | `ContextEntry.id`（`box_agent/memory.py:82`）、`_new_entry_id`（`box_agent/memory.py:120`）、`_parse_context_text`（`box_agent/memory.py:238`） |
| `content` | 元数据头之后的正文块；空正文不形成记录 | `ContextEntry.content`（`box_agent/memory.py:83`）、`_parse_context_text`（`box_agent/memory.py:238`） |
| `created` | 创建 UTC 时间，秒精度、无时区后缀；缺失时为当前时间 | `ContextEntry.created`（`box_agent/memory.py:84`）、`_now_iso`（`box_agent/memory.py:115`）、`_parse_context_text`（`box_agent/memory.py:238`） |
| `last_used` | 最近使用时间；缺失时取 `created`，两者均缺时取当前时间 | `ContextEntry.last_used`（`box_agent/memory.py:85`）、`_parse_context_text`（`box_agent/memory.py:238`） |
| `hits` | 整数，默认 0；显式 v2 搜索命中与模糊重复追加都会增加，维护合并会求和，因此不能视为纯搜索次数 | `ContextEntry.hits`（`box_agent/memory.py:86`）、`MemoryManager.append_context`（`box_agent/memory.py:845`）、`MemoryManager.search`（`box_agent/memory.py:1333`）、`MemoryMaintainer._dedup_transaction`（`box_agent/memory_maintainer.py:260`） |
| `source` | 来源字符串；普通新写入为 `tool`，自动提取为 `extractor`，旧格式为 `legacy`，压缩为 `compact`；纠错可用其草稿来源或 `explicit`。不限定为注释中的四项枚举 | `ContextEntry.source`（`box_agent/memory.py:87`）、`_new_entry`（`box_agent/memory.py:135`）、`MemoryManager.write_correction`（`box_agent/memory.py:1101`）、`MemoryExtractor._apply_updates`（`box_agent/memory.py:3026`）、`MemoryMaintainer_Compact._compact._commit_compaction`（`box_agent/memory_maintainer.py:450`） |
| `confidence` | 浮点数，默认 1.0；写头部时格式化为两位小数 | `ContextEntry.confidence`（`box_agent/memory.py:88`）、`_format_entry_header`（`box_agent/memory.py:178`）、`_parse_context_text`（`box_agent/memory.py:238`） |
| `topic` | 主题 slug，默认 `general`；用于将记录分组写入主题文件 | `ContextEntry.topic`（`box_agent/memory.py:89`）、`TopicStore.write_all`（`box_agent/memory.py:415`） |
| `session_id`、`turn_id`、`trigger` | 可选来源关联，空值不写；解析也兼容旧 `sessionId`、`turnId`；自动提取记录本次会话、可见回合与触发类型 | `ContextEntry.session_id`（`box_agent/memory.py:90`）、`_format_entry_header`（`box_agent/memory.py:178`）、`_parse_context_text`（`box_agent/memory.py:238`）、`MemoryExtractor._apply_updates`（`box_agent/memory.py:3026`） |
| `core_status` | 默认 `none` 且不写头部；`rejected` 表示永久拒绝提升 | `ContextEntry.core_status`（`box_agent/memory.py:97`）、`_format_entry_header`（`box_agent/memory.py:178`）、`MemoryManager.consume_core_proposal`（`box_agent/memory.py:1981`） |
| `last_proposed` | 最近提出提升的 UTC 时间，未提出为空且不写；用于冷却窗口 | `ContextEntry.last_proposed`（`box_agent/memory.py:98`）、`MemoryManager.mark_proposed`（`box_agent/memory.py:1965`） |
| `entry_type` | 空值为普通经验，`correction` 为纠错；空值不写 | `ContextEntry.entry_type`（`box_agent/memory.py:100`）、`_format_entry_header`（`box_agent/memory.py:178`） |
| `status` | 纠错生命周期 `draft`、`active`、`superseded`、`deleted`；普通记录为空。软删除与被替代记录仍在文件中 | `ContextEntry.status`（`box_agent/memory.py:101`）、`MemoryManager.write_correction`（`box_agent/memory.py:1101`）、`MemoryManager.supersede_correction`（`box_agent/memory.py:1220`） |
| `error_fingerprint` | 纠错的错误指纹；纠错写入时必填 | `ContextEntry.error_fingerprint`（`box_agent/memory.py:102`）、`MemoryManager.write_correction`（`box_agent/memory.py:1101`） |
| `subject_kind`、`subject_name`、`subject_version` | 纠错适用对象；类型用于区分 Skill、工具、路径模式、环境或流程，名称必填；版本升级可把旧版本活动记录标为 `superseded` | `ContextEntry.subject_kind`（`box_agent/memory.py:103`）、`MemoryManager.write_correction`（`box_agent/memory.py:1101`）、`MemoryManager.supersede_by_subject_upgrade`（`box_agent/memory.py:1241`） |
| `lesson`、`symptom` | 纠错教训与症状的头部摘要；教训必填，完整可检索文本另写在正文 `lesson/symptom/error/scope` 各行 | `ContextEntry.lesson`（`box_agent/memory.py:106`）、`_correction_content`（`box_agent/memory.py:164`）、`MemoryManager.write_correction`（`box_agent/memory.py:1101`） |
| `verification` | 成功执行证据；旧条目可为空，激活纠错时必填；默认搜索仅包括 `active` 且证据非空的纠错 | `ContextEntry.verification`（`box_agent/memory.py:108`）、`_is_inactive_correction`（`box_agent/memory.py:157`）、`MemoryManager.write_correction`（`box_agent/memory.py:1101`） |

可选头部字符串使用空白分隔的 `key=value`；写入时空白替换为下划线，通常最多 256 字符，`verification` 最多 512 字符。未声明字段当前解析时忽略；无任何 `ctx` 头的旧文件按非空行生成 `source=legacy` 的记录。存在头部时只解析头部后的记录块；无效 `hits` 或 `confidence` 会记录警告并为该正文生成缺省 legacy 记录。这些是当前读取行为，不表示原元数据已被无损保留。源码：`_header_value`（`box_agent/memory.py:126`）、`_format_entry_header`（`box_agent/memory.py:178`）、`_parse_context_text`（`box_agent/memory.py:238`）。

### 5.4 写入、召回与旧格式兼容

- 核心追加去重按去空白、忽略大小写后的整行判定。普通经验追加先排除核心与现有经验中的相同行，再按 token Jaccard 相似度合并；命中时保留原记录与主题，只更新 `hits/last_used`。源码：`MemoryManager.append_core_dedup`（`box_agent/memory.py:782`）、`MemoryManager.append_context`（`box_agent/memory.py:845`）。
- `write_context` 只覆盖指定主题，会重建其记录元数据；`apply_context_operations` 的 `replace/drop` 必须唯一匹配完整正文，替换保留原元数据并更新 `last_used`，若新正文已存在则删除重复记录；`add` 按整行去重。通用操作不能修改纠错记录或向保留的 `corrections` 主题追加。源码：`MemoryManager.write_context`（`box_agent/memory.py:824`）、`MemoryManager.apply_context_operations`（`box_agent/memory.py:1824`）。
- 默认召回为核心正文加轻量路由摘要，不自动装入全部主题正文。显式搜索先按索引路由 v2 主题，未命中时扩大到全部 v2，仍未命中才读旧主题或 `CONTEXT.md`；旧搜索不更新计数。自动匹配只提供弱提示，不增加 `hits`。源码：`MemoryManager.search`（`box_agent/memory.py:1333`）、`MemoryManager.auto_match_context`（`box_agent/memory.py:1411`）、`MemoryManager.recall`（`box_agent/memory.py:1584`）。
- 显式 `memory_read` 的 `read_context()` 读取不使用搜索回退条件：它合并当前 v2 与旧主题/`CONTEXT.md` 的普通正文，排除纠错记录。自动提取和普通追加的去重参考也经该入口读取，因此可见旧正文不表示它已迁移到 v2。源码：`MemoryReadTool.execute`（`box_agent/tools/memory_tool.py:332`）、`MemoryManager.read_context`（`box_agent/memory.py:816`）、`MemoryManager.append_context`（`box_agent/memory.py:845`）、`MemoryExtractor._extract`（`box_agent/memory.py:2924`）。
- v2 是新增存储层，不是全量迁移；旧文件保持原文。若可写的 v2 主题文件本身还是逐行旧格式，解析后经正常保存会写成带头部格式；`context_file` 兼容属性现在指向 `v2/experiences/general.md`。源码：`MemoryManager.__init__`（`box_agent/memory.py:635`）、`MemoryManager.context_file`（`box_agent/memory.py:731`）、`parse_context_file`（`box_agent/memory.py:226`）、`write_context_file`（`box_agent/memory.py:299`）；兼容用例：`test_legacy_file_upgrades_on_first_write`（`tests/test_memory_context_entries.py:113`）、`test_legacy_context_file_is_preserved_for_search_fallback`（`tests/test_memory_context_entries.py:276`）。
- 核心写入与主题读改写共用按规范记忆目录协调的事务，同目录实例/线程共享重入锁，正常协作进程通过 `.memory.lock` 排他。该协作锁不把多份 Markdown 的普通写入变成崩溃安全的跨文件原子提交，也不隔离绕过产品API的外部直接编辑。源码：`MemoryManager.context_transaction`（`box_agent/memory.py:668`）、`TopicStore.write_all`（`box_agent/memory.py:415`）；E02锁边界见 §5.7。

### 5.5 自动提取

触发类型为 `pre_summarize`、`step_interval`、`loop_end`：周期触发受步数与冷却限制，压缩前受冷却限制，回合结束只在高信号输入时执行；周期提取不重叠排队，生命周期触发等待已在进行的提取。请求或验证失败最多重试相同输入一次；最终失败进入 30 秒退避，持久化失败不重放写入。源码：`MemoryExtractor`（`box_agent/memory.py:2836`）、`MemoryExtractor.maybe_extract`（`box_agent/memory.py:2871`）、`MemoryExtractor._extract`（`box_agent/memory.py:2924`）。

模型响应先整体验证为包含以下任意操作数组的 JSON 对象，验证通过才写盘：

| 字段 | 输入形式与写入结果 | 源码位置 |
| --- | --- | --- |
| `core_additions` | 字符串，或含字符串 `text` 的对象；按行去重追加到 `MEMORY.md` | `MemoryExtractor._parse_updates`（`box_agent/memory.py:3003`）、`MemoryExtractor._apply_updates`（`box_agent/memory.py:3026`） |
| `additions` | 字符串按 `general` 处理；对象使用 `text` 与可选 `topic`；来源写为 `extractor`，关联本次 `session_id/turn_id/trigger` | `MemoryExtractor._apply_updates`（`box_agent/memory.py:3026`） |
| `merges` | 含字符串 `old/new` 的对象；转换为普通经验的唯一完整正文替换 | `MemoryExtractor._parse_updates`（`box_agent/memory.py:3003`）、`MemoryExtractor._apply_updates`（`box_agent/memory.py:3026`） |

自动提取的主题词表为 `user_profile`、`preferences`、`project`、`feedback`、`general`，未识别主题归入 `general`。这只限制自动提取，普通主题存储仍接受规范化后的自定义主题。源码：`_EXTRACTION_TOPICS`（`box_agent/memory.py:2230`）、`_normalize_extraction_topic`（`box_agent/memory.py:2233`）。

### 5.6 定期维护

维护按“衰减 → 归档清理 → 去重 → 语义冲突处理 → 压缩”执行，默认相隔至少 24 小时。各阶段失败写日志后继续，完成调度后记录维护时间。文件与 CPU 密集阶段在线程中运行；本地普通记录参与维护，纠错记录排除于以下通用转换。源码：`MemoryMaintainer._due`（`box_agent/memory_maintainer.py:103`）、`MemoryMaintainer.run_if_due`（`box_agent/memory_maintainer.py:115`）。

| 阶段 | 当前处理规则 | 源码位置 |
| --- | --- | --- |
| 衰减 | 仅把 `hits == 0` 且 `last_used` 早于 `now - memory_decay_days` 的普通 v2 条目移到归档；有过命中的记录不会仅因时间变老而衰减 | `MemoryMaintainer._decay_transaction`（`box_agent/memory_maintainer.py:195`） |
| 归档清理 | 归档中的普通记录早于 `now - (memory_decay_days + memory_archive_days)` 时写入日期 trash 快照后从归档移除；不是按“进入归档的日期”计时 | `MemoryMaintainer._cleanup_archive_transaction`（`box_agent/memory_maintainer.py:226`） |
| 去重 | Jaccard 达阈值时优先保留命中多、创建早的记录；合并 `hits` 总和、最早 `created`、最近 `last_used` 与最大 `confidence` | `MemoryMaintainer._dedup_transaction`（`box_agent/memory_maintainer.py:260`） |
| 语义冲突 | 有 LLM 且开关启用时，按主题相似度聚类后请求选择胜者与淘汰者；淘汰者归档。应用前核对参与记录仍存在且正文未变，否则保留现状 | `MemoryMaintainer_Conflict._resolve_conflicts`（`box_agent/memory_maintainer.py:646`）、`MemoryMaintainer_Conflict._resolve_conflicts._apply_conflict_results`（`box_agent/memory_maintainer.py:724`） |
| 压缩 | 普通记录数或估算 token 超过阈值且有 LLM 时执行；无效结果不写。应用前核对快照，备份各主题后写回；保留并发新增与全部纠错。合并记录使用新 ID、`source=compact`、聚合计数/时间/置信度；来源同主题则保留该主题，否则归 `general`；任何来源已拒绝提升则保留拒绝标记 | `MemoryMaintainer_Compact._compact`（`box_agent/memory_maintainer.py:387`）、`MemoryMaintainer_Compact._compact._commit_compaction`（`box_agent/memory_maintainer.py:450`） |

### 5.7 核心记忆提升

E02事务边界：核心 `write/append/dedup`、上下文写入与初始化索引按规范化记忆目录协调；同目录共享可回收的 `RLock`，外层事务通过 `.memory.lock` 复用既有 SessionLog 平台文件锁，重入只取得一次进程锁。批准复核和后续写入共用事务，另一正常会话不能在两者之间插入写入。外层等待进程锁最多 10 秒，超时明确抛出 `MemoryTransactionBusyError(TimeoutError)`；宿主错误与通知见 [interfaces.md](interfaces.md) §8.3。等待模型或宿主批准时不持锁，`read_core` 保留普通读取路径。CLI与ACP的计划 apply/reject 使用 `run_session_io` 等待已启动线程收束后再传播取消；取消不表示已回滚写入。该锁覆盖同目录正常CLI/ACP进程的协作写入，不宣称隔离绕过产品API的外部文件编辑或提供跨文件崩溃原子性。源码：`MemoryManager.__init__`（`box_agent/memory.py:635`）、`MemoryManager.context_transaction`（`box_agent/memory.py:668`）；真实第二进程用例：`test_process_writer_finishes_before_promotion_revalidates`（`tests/test_memory_promotion_consistency.py:325`）。

候选仅来自普通 v2 记录，要求 `hits >= memory_promotion_hit_threshold`、未永久拒绝、已过提议冷却、来源不是 `core`；主题必须为 `user_profile/preferences`，正文最多 360 字符与 2 个非空行，并排除密集任务历史摘要。阈值不大于 0 时不产生候选。源码：`MemoryManager.list_promotion_candidates`（`box_agent/memory.py:1918`）、`_CORE_PROMOTION_MAX_CHARS`（`box_agent/memory.py:2372`）、`_is_core_promotion_worthy`（`box_agent/memory.py:2426`）。

- 提议前更新候选的 `last_proposed`。候选载荷为 `entry_id/content/hits/confidence`，可带 `MemoryPromotionPlan`（`current_core/new_core/consumed_entry_ids/rationale/candidate_revisions`）；计划生成失败时回落逐条提议。修订为候选 ID 与 SHA-256 的不可变条目对；字段与编码见 [interfaces.md](interfaces.md) §8.3。`hits/last_used/last_proposed` 不进入修订，内容、身份、来源、可信度及永久拒绝等持久语义字段进入修订。源码：`_run_agent_loop_impl._build_proposal_event`（`box_agent/kernel/loop.py:951`）、`_run_agent_loop_impl._build_proposal_event_with_plan`（`box_agent/kernel/loop.py:984`）、`MemoryPromotionCandidate`（`box_agent/events.py:388`）。
- 逐条 `pin` 把正文去重追加到核心并移除该 v2 条目；`reject` 保留条目并写 `core_status=rejected`；`skip` 不改内容，使用已写的提议时间进行冷却。返回 `pinned/rejected/skipped` 计数。源码：`MemoryManager.consume_core_proposal`（`box_agent/memory.py:1981`）。
- 整体计划只允许消费本次候选 ID，规划时对重复 ID 去重，`new_core` 非空且不能缩短现有核心超过一半。计划在等待模型前保存核心和候选快照，摘要沿用该快照，不在模型返回后刷新为新候选。提交在同一记忆事务内先复核核心及全部所选候选，全部匹配才覆盖核心并删除对应条目。核心追加、候选修改/删除或缺少修订均拒绝旧计划，零内容写入并要求重新生成，不静默合并后应用。无关新条目及独立访问计数/时间变化保留；拒绝计划只复核候选，也不能给已变更候选写永久拒绝标记。源码：`MemoryManager.plan_promotion`（`box_agent/memory.py:2047`）、`MemoryManager._validate_promotion_plan`（`box_agent/memory.py:2175`）、`MemoryManager.apply_promotion_plan`（`box_agent/memory.py:2195`）、`MemoryManager.reject_promotion_plan`（`box_agent/memory.py:2211`）。
- CLI 和 ACP 经各自提案协商器消费相同计划或逐条决定；ACP 宿主不支持反向提案请求时跳过，不能视为批准。源码：`CLIMemoryProposalNegotiator.negotiate`（`box_agent/cli_memory_proposal.py:110`）、`_MemoryProposalNegotiator.negotiate`（`box_agent/acp/__init__.py:7709`）。线上的请求字段见 [interfaces.md](interfaces.md)。

### 5.8 外部与桌面记忆格式

| 后端/数据 | 格式与边界 | 源码位置 |
| --- | --- | --- |
| 通用 HTTP 记忆 | 按 `recall/read/search/save` 映射操作；本项目不定义其远端磁盘布局。只启用已配置操作，`mem0/memu` 同此映射 | `ExternalMemoryBackend`（`box_agent/memory.py:3685`）、`MemoryHttpOperation`（`box_agent/config.py:213`） |
| MemSense 核心文件 | 资源为 `memory://user.md` 与 `memory://memory.md`；显式修改工具只接受短路径 `user.md/memory.md`。存储条目为 `<mem time="YYYY-MM-DD HH:MM:SS" priority="整数">正文</mem>`，新条目的时间来自本地带时区时钟的格式化值，默认优先级 1。模型写入使用无属性完整 `<mem>正文</mem>`；工具继承未变条目的属性，`priority < 1` 的条目不可修改/删除，含受保护条目的文件不可完整重写 | `MemsenseMemoryBackend._CORE_PATHS`（`box_agent/memory.py:3853`）、`MemsenseMemoryBackend._validate_core_tool_path`（`box_agent/memory.py:3915`）、`MemsenseMemoryBackend._parse_core_entries`（`box_agent/memory.py:3953`）、`MemsenseMemoryBackend._render_core_entries`（`box_agent/memory.py:3993`） |
| MemSense 读取版本 | 返回含 `path/content/exists/revision`；已存在内容的版本须为 `sha256:<UTF-8正文摘要>`。显式读取同一路径后才可修改，已有文件写入携带 `base_revision`；冲突或结果无法确认时撤销读记录，要求重新读取 | `MemsenseMemoryBackend._core_file_record`（`box_agent/memory.py:3927`）、`MemsenseMemoryBackend._update_core_memory`（`box_agent/memory.py:4051`） |
| 日期记忆 | `memory://date-memory/YYYY-MM-DD.md`，按 UTC 日期选择；预载只使用摘要正文并去掉开头 YAML 前言，实际远端落盘由服务端负责。桌面显式读取返回 `path/date/content/exists/truncated`，正文最多 4000 字符 | `MemsenseMemoryBackend._date_paths`（`box_agent/memory.py:4108`）、`MemsenseMemoryBackend._format_context`（`box_agent/memory.py:4131`）、`DesktopMemoryBackend.read_memory`（`box_agent/desktop_memory/backend.py:338`） |
| 桌面私有启动文件 | 宿主提供的 UTF-8 JSON 必须恰有 `protocol/base_url/token/control_token/identity_epoch/profile_id`；`protocol=2`，地址限定本机回环 `/memory/v2`，两个令牌不同且必须保持私有。路径、文件权限与身份在传输边界校验，不记录进公共元数据 | `_read_private_posix_file`（`box_agent/desktop_memory/transport.py:107`）、`_read_bootstrap`（`box_agent/desktop_memory/transport.py:140`）、`_consume_native_environment`（`box_agent/desktop_memory/launch.py:17`） |
| 桌面核心读取与写入 | 复用核心条目格式；缺失文件版本为 `absent`，存在时为 `sha256:…`。读取额外带 `read_id`；修改须匹配当前回合绑定、已提供给模型的读取证明和原版本，经宿主 `core/mutate` 写入 | `DesktopMemoryBackend._record`（`box_agent/desktop_memory/backend.py:327`）、`DesktopMemoryBackend.read_core_memory`（`box_agent/desktop_memory/backend.py:359`）、`DesktopMemoryBackend._update_core_memory`（`box_agent/desktop_memory/backend.py:383`） |

自动注入快照仍由 Session Log（§4）持久化，不另建一套记忆消息数据库：

- 本地与通用映射后端的 `memory/system-snapshot` 数据为 `day/scope/block`；日期使用执行环境本地日期，`scope` 为后端/身份配置生成的命名空间摘要；确认空结果也可保存，读取失败的 `None` 不当作空结果。源码：`MemoryHistory`（`box_agent/memory.py:3118`）、`MemoryHistory.finish_system_refresh`（`box_agent/memory.py:3165`）。
- MemSense 与桌面后端的 `memory/session-preload` 数据为 `backend/session_id/scope/block`；冻结第一次已派发模型请求使用的快照（包括空快照），恢复时沿用该会话记录。旧会话已有派发迹象却无可确认快照时冻结为空，避免换入较新正文。源码：`SessionMemoryHistory`（`box_agent/memory.py:3245`）、`SessionMemoryHistory._read_snapshot`（`box_agent/memory.py:3275`）、`SessionMemoryHistory.claim_snapshot`（`box_agent/memory.py:3381`）。
- 旧版运行时消息使用 `source=runtime`、`name=memsense_memory:<命名空间摘要>`（其他后端增加后端前缀，桌面还含内容摘要），读取时按身份筛选；这些是背景快照，不是新的用户输入事实。源码：`is_memory_history_message`（`box_agent/memory.py:3107`）、`MemoryHistory.set_scope`（`box_agent/memory.py:3182`）、`MemoryHistory.message`（`box_agent/memory.py:3193`）。

### 5.9 配置键目录

下表为 `AgentConfig` 字段（运行时 `config.agent.<键>`，YAML 使用同名顶层键），列出源码默认值；并非新增设置。

| 键 | 默认值与用途 | 源码位置 |
| --- | --- | --- |
| `enable_memory`、`memory_dir` | `true`；默认数据目录下的 `memory`，路径受 §1 约束 | `AgentConfig.enable_memory`（`box_agent/config.py:329`） |
| `memory_backend_type` | `local`；可选 `local/memsense/generic/mem0/memu/desktop` | `AgentConfig.memory_backend_type`（`box_agent/config.py:332`） |
| `memory_tenant_id`、`memory_user_id` | 各为 `default`，空值也归此值 | `AgentConfig.memory_tenant_id`（`box_agent/config.py:333`）、`AgentConfig.normalize_memory_identity`（`box_agent/config.py:360`） |
| `enable_memory_extraction` | `true`，启用本地自动提取 | `AgentConfig.enable_memory_extraction`（`box_agent/config.py:339`） |
| `memory_extraction_cooldown`、`memory_extraction_step_interval` | 300 秒、10 步；触发差异见 §5.5 | `AgentConfig.memory_extraction_cooldown`（`box_agent/config.py:340`） |
| `memory_maintainer_enabled`、`memory_maintainer_interval_hours` | `true`、24 小时 | `AgentConfig.memory_maintainer_enabled`（`box_agent/config.py:343`） |
| `memory_decay_days`、`memory_archive_days` | 30、90 天；具体判断见 §5.6 | `AgentConfig.memory_decay_days`（`box_agent/config.py:345`） |
| `memory_dedup_jaccard` | 0.85；模糊追加与维护去重阈值 | `AgentConfig.memory_dedup_jaccard`（`box_agent/config.py:347`） |
| `memory_compaction_enabled` | `true`；同时需要可用 LLM | `AgentConfig.memory_compaction_enabled`（`box_agent/config.py:348`） |
| `memory_context_max_entries`、`memory_context_max_tokens` | 50、8000；普通记录超过任一阈值时尝试维护压缩 | `AgentConfig.memory_context_max_entries`（`box_agent/config.py:349`） |
| `memory_conflict_resolution_enabled` | `true`；同时需要可用 LLM | `AgentConfig.memory_conflict_resolution_enabled`（`box_agent/config.py:351`） |
| `memory_conflict_cluster_threshold`、`memory_conflict_max_clusters_per_run` | 0.3、5；冲突聚类阈值与单次聚类数上限 | `AgentConfig.memory_conflict_cluster_threshold`（`box_agent/config.py:352`） |
| `memory_promotion_proposal_enabled`、`memory_promotion_hit_threshold`、`memory_promotion_cooldown_days` | `true`、5、14 天 | `AgentConfig.memory_promotion_proposal_enabled`（`box_agent/config.py:354`） |
| `memory_external.base_url/headers` | 空地址、空映射；连接头可能含凭据，不写日志或公开示例 | `ExternalMemoryConfig`（`box_agent/config.py:232`） |
| `memory_external.timeout_seconds/max_retries` | 5 秒（大于 0、最多 60）、1 次（0–3） | `ExternalMemoryConfig.timeout_seconds`（`box_agent/config.py:237`） |
| `memory_external.context_max_chars/date_memory_load_days` | 16000 字符、0 天（0–31；仅 MemSense 日期预载） | `ExternalMemoryConfig.context_max_chars`（`box_agent/config.py:239`） |
| `memory_external.save_queue_limit/shutdown_timeout_seconds` | 128 项、20 秒（大于 0、最多 60） | `ExternalMemoryConfig.save_queue_limit`（`box_agent/config.py:242`） |
| `memory_external.recall/read/search/save` | 默认各为空；单项映射含 `path`、`method`（GET/POST，默认 POST）、`request`、`response_path`、`success_path`、`success_value`，路径必须以单个 `/` 开头 | `MemoryHttpOperation`（`box_agent/config.py:213`）、`ExternalMemoryConfig.recall`（`box_agent/config.py:245`） |
| `memory_desktop.bootstrap_file/identity_epoch/preload_verify_key` | 默认空字符串；分别最长 4096/64/64 字符，私有字段；验证密钥不参加配置序列化 | `DesktopMemoryConfig`（`box_agent/config.py:258`） |

另有 `officev3.permissions.memory.openclaw_import`（默认 `true`）控制 OpenClaw 导入权限，见 `MemoryPermissions`（`box_agent/config.py:430`）；显式 `BOX_AGENT_HOME` 的隔离规则仍按 §5.2 执行。

现有格式与生命周期用例包括 `test_new_format_roundtrip`（`tests/test_memory_context_entries.py:44`）（记录往返）、`test_legacy_context_file_is_preserved_for_search_fallback`（`tests/test_memory_context_entries.py:276`）（旧文件保留）、`test_topic_store_writes_sidecar_index`（`tests/test_memory_context_entries.py:288`）（主题索引）、`test_invalid_extraction_never_partially_writes_memory`（`tests/test_memory_extractor.py:541`）（先验证后写入）、`test_decay_preserves_metadata_through_archive`（`tests/test_memory_maintainer.py:225`）（归档保留元数据）、`test_compact_preserves_concurrent_append_and_search_hit`（`tests/test_memory_maintainer.py:567`）（压缩保留并发写入）、`test_metadata_round_trips_through_file`（`tests/test_memory_promotion.py:248`）（提升状态持久化）、`test_correction_header_roundtrip`（`tests/test_correction_memory.py:74`）（纠错字段往返）与 `test_memsense_full_rewrite_preserves_unchanged_entry_metadata`（`tests/test_memory_backends.py:1262`）（远端属性保留）。这些是源码索引；本节整理不代表已执行对应测试。

## 6. 凭据

- 凭据文件只存放令牌、刷新令牌与身份字段；内容不得出现在日志、追踪、错误信息、状态回执与命令输出中，状态只报告是否存在、过期时间与能否刷新。
- 默认登录使用本机 Office 的登录文件：Windows 为 `%USERPROFILE%\.office-raccoon\agent\config\auth.json`，其他平台为主目录下的对应路径。终端直接引用该文件，不复制令牌、不要求 API 密钥。
- 刷新沿用原生的刷新请求与原子写入。退出共享的 Office 登录只解除终端绑定、写入终端自己的空绑定，保留 Office 的登录文件；显式导入（`login --office-auth`）把支持的字段复制到终端自己的凭据文件，不改动来源。
- 凭据输入路径在认证边界解析：显式指定的外部凭据文件在 `BOX_AGENT_HOME` 之外也可读取与刷新；其他状态路径仍受 §1 约束。
- 终端导入的模型档案把内嵌的 API 密钥替换为托管占位符，只绑定凭据文件路径，不复制其他服务商的凭据。

来源定位：`default_office_auth_file`（`box_agent/auth.py:37`）、`resolve_auth_file_path`（`box_agent/auth.py:94`）、`refresh_hosted_auth_token_if_needed`（`box_agent/auth.py:354`）；终端绑定与退出为 `login_office_default`（`box_agent/terminal_auth.py:197`）、`login`（`box_agent/terminal_auth.py:240`）、`logout`（`box_agent/terminal_auth.py:305`），档案导入为 `_import_profiles`（`box_agent/terminal_auth.py:126`）。这些定位只说明读取、刷新与归属边界，文档示例不包含实际令牌或账户资料。

## 7. 兼容与迁移

- 新代码必须能读取旧版本写下的配置、会话与记忆文件；格式变更采用增量字段，读取时忽略未知字段。
- 需要改写旧格式时在首次写入时就地升级（如记忆文件的旧行格式），不做批量迁移，不提供降级。
- 格式变更按 AGENTS.md「契约变更同步」处理，并补充读取旧格式的测试。
