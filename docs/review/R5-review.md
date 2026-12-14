# R5 最终审查

审查对象：上次阶段审查（M4）之后的全部改动（相对提交 `429c5cc2` 的工作区改动与新增文件）。审查者为 TRAE GUI 的 DeepSeek-V4.1-Flash（思考强度“极高”），只读、未参与编写，分五节：F1 全屏渲染、F2 输入框与渲染器、F3 主循环与面板、B1 后端与对外契约、H1 权限判定（难点）。全部为源码推演，审查中未运行测试。经用户指定，本轮不以 CI 门禁通过为前提。

结论：**要求修改**。

## 必须修复

| 编号 | 问题 | 位置 | 触发场景 | 处理 |
| --- | --- | --- | --- | --- |
| H1-1 | 含 `~`、`$HOME` 操作数的多段命令按单段判读写角色，写被降为读，绕过受保护根（host-control、内置 Skill、设置与 MCP 配置）的硬拒绝，变成可批准的读请求 | `box_agent/tools/permissions.py`（路径提取与 `_MUTATING_SHELL_COMMAND_RE`）、`box_agent/tools/bash_tool.py` | `mkdir -p ~/.box-agent/host-control/x && cp a b` | 修复 |
| F1-1 | 会话区拖选把显示列号当字符下标，含宽字符的行复制出错误文本，行尾宽字符选不中 | `box_agent/cli_screen.py`（`TranscriptControl.mouse_handler`、`_caret_at`、`_highlight`、`_selected_text`） | 在 `中文测试` 一行拖选第二个字 | 修复 |
| B1-1 | 删除被其他定义 `extends` 引用的 Agent 后，`AgentRegistry.list()` 抛错，`/agents` 整体不可用 | `box_agent/agent_profiles.py`（`delete`） | 新建 `b` 继承 `a`，再删除 `a` | 修复 |
| F3-1 | 无头运行与不使用面板的交互终端不再有任何重试提示（原由建议级上调：违反 [interfaces.md](../interfaces.md) 对 stderr 警告的约定） | `box_agent/cli.py`（`on_retry`） | `box-agent -p` 遇到可重试的模型错误 | 修复 |

## 建议修复

| 编号 | 问题 | 位置 | 处理 |
| --- | --- | --- | --- |
| H1-S1 | `~\` 在 POSIX 方言下也被当作家目录展开 | `tools/permissions.py` | 修复 |
| H1-S2 | PowerShell 静态写方法判定不覆盖 `$null =` 前缀与变量首参 | `tools/permissions.py` | 修复 |
| H1-S3 | 读取请求标题 `Read` 未写进 ui.md §4.8 | `docs/ui.md` | 已补文档 |
| H1-S4 | 规则写入回滚失败时原错误被覆盖 | `permission_rules.py` | 修复 |
| F1-S1 | 折行缓存保留同一条目的旧版本，流式长文本内存平方增长 | `cli_screen.py` | 修复 |
| F1-S2 | `/tui default` 切换后已有对话不出现在主屏 | `cli_screen.py`、`cli_commands.py` | 修复（ui.md §4.11 已补） |
| F1-S3 | 未收尾的 OSC 序列使后续输出滞留且缓冲无上界 | `cli_screen.py` | 修复 |
| F2-S1 | 权限拒绝记录写在渲染路径，子代理内被拒调用不进 `Recently blocked` | `cli_renderer.py`、`cli_rules_panel.py` | 修复 |
| F3-S2 | 设置面板任一标签打开前都扫描全部会话日志 | `cli_commands.py` | 修复 |
| F3-S3 | 目录授权选项写“always … from this project”，实际只在本会话有效 | `cli_permissions.py`、`tools/permissions.py` | 按文案持久化，U35 完成 |
| F3-S4 | 矮终端下权限对话整段丢掉命令或路径且无省略提示 | `cli_permissions.py` | 修复 |
| F3-S5 | `/copy` 剪贴板成功后因临时文件写入失败整体报错 | `terminal_utilities.py` | 修复 |
| F3-S6 | 回退菜单在所选提示已不在当前上下文时不显示两项摘要动作 | `cli_rewind.py` | 保留行为，ui.md §5.7 已补 |
| B1-S1 | `PermissionGatewayPort.negotiate` 类型仍标 `bool` | `kernel/ports.py` | 修复 |
| B1-S2 | 部分压缩的 surface 形态未写进 data-model.md | `docs/data-model.md` | 已补文档 |

## 既有问题

| 编号 | 问题 | 处理 |
| --- | --- | --- |
| H1-E1 | `%USERPROFILE%` 与 `cmd /c` 载荷里的路径不识别，写工作区外不询问 | 登记 B47，本批修复 |
| H1-E2 | 不在可变命令表的写命令（`truncate`、`mkdir`、`Export-Csv` 等）按读判定 | 随 H1-1 修复 |
| F3-E1 | `/hooks` 详情缺 ui.md §5.6 要求的 `Delete` | 登记 B48，本批修复 |
| F3-E2 | 信任记录读改写无锁，并发首次信任丢条目 | 登记 B49，本批修复 |
| B1-E1 | `_box_agent_guard_task` 只读不写的死分支 | 随本批删除 |

## 验证证据

审查为静态核对。修复后按任务单运行对应测试，批次结束运行全量测试与真实冒烟测试。

## 复审与难点审查（第二轮）

审查者与方式同上，分三节：必须修复项复审、权限判定、并发与信任范围。F1-1、F3-1 确认已修复。仍须修复：

| 编号 | 问题 | 来源 |
| --- | --- | --- |
| R2-1 | PowerShell 别名与 cmd 内建写命令未按写判定，可改写受保护配置 | 多为既有 |
| R2-2 | 非 POSIX 下 `$env:NAME`、`%NAME%` 不展开，受保护目标被当作工作区路径 | 既有 |
| R2-3 | `cd`、`pushd` 目标含变量时不展开，相对写入按工作区判定 | 既有 |
| R2-4 | `cmd /c` 载荷只在命令开头识别 | 既有 |
| R3-1 | `plan_write clear` 无计划也完成计划门禁并弹批准 | 既有 |
| R1-1 | 删除项目层父定义时漏查被遮蔽的用户层子定义，仍可使 `/agents` 不可用 | 本次修复残留 |
| T-1 | 连接与超时错误统一改为友好文案，丢失原文与超时分类，3 个既有用例失败 | 本批改动引入（全量测试发现） |

结论：**要求修改**。建议项随返修一并处理。

## 返修复审（第三轮）

R2-1～R2-4、R3-1、R1-1、T-1 均已修复，修复未引入新的必须修复项。结论：**通过**。遗留的命令守卫边界情形记为 [bugs.md](../bugs.md) B51。
