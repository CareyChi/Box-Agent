# 已知缺陷

本文件记录已确认、尚未修复的缺陷，每条写明范围、发现日期、现象、期望行为与影响。修复后从本文件删除。

| 编号 | 范围 | 发现日期 | 现象 | 期望 | 影响 |
| --- | --- | --- | --- | --- | --- |
| B17 | 内置资源、Windows | 2026-12-12 | 以下文件用 `read_text()`/`open()` 读取 UTF-8 文本且未指定编码，Windows 默认 gbk 时抛 `UnicodeDecodeError`。它们由同步脚本从固定上游版本生成并有哈希校验，需改同步脚本或补丁后重新生成，不能直接改：`_vendor/mac_cua/cua_adapter/cua_adapter.py:488`、`cua_service.py:141,223`（`scripts/import_mac_cua.py` 与 `scripts/mac_cua_patches/`，仅 macOS 运行）；`skills/presentation-suite/skills/sn-ppt-entry/scripts/timing_helper.py:23,28`（`scripts/sync_presentation_suite.py`）；`skills/presentation-design/skills/sn-ppt-design-entry/scripts/pdf_figures.py:123,129` 与 `sn-ppt-dsl/tests/test_repair_069.py:73`（需 `scripts/update_ppt_design_provenance.py` 登记新版本） | 读取项目自带文本资源一律显式 `encoding="utf-8"` | Windows 上 PPT 设计包的 PDF 图表脚本与 `timing_helper.py` 加载失败；`test_repair_069.py` 7 个用例失败（不在 `tests/` 全量范围内） |
| B18 | 测试、Windows | 2026-12-12 | 以下用例在 Windows 开发环境以具体原因跳过，行为只在 CI 验证：无符号链接权限（WinError 1314）；缺 `openpyxl`、`numpy`、`docx`、`pptx`、`pypdf`、Playwright、Canvas；无 Git Bash 时的 POSIX Shell 用例；`mac_cua`、`pass_fds` 仅 macOS/POSIX；Python 沙箱覆盖在 Windows 上绕过包校验（`test_sub_agent_execution.py` 两个 `test_python_environment_*`）；FFmpeg 不支持 `-vsync`。`acp_eval` 测试须在不设置 `BOX_AGENT_HOME` 且 `PYTHONPATH=test_workspace/acp_eval/src` 下运行（`tests/fake_acp.py` 假定追踪目录在其父目录，设置后 `case_runner.py` 会移动它） | 依赖在 CI 与发布构建中可用；`acp_eval` 测试辅助不依赖 `BOX_AGENT_HOME` 是否设置 | Windows 本机全量测试存在上述跳过，不等于已验证 |
| B19 | 命令守卫、Windows | 2026-12-12 | 守卫按 POSIX 解析（内置 Git Bash）时，`$HOME/…` 与部分 POSIX 绝对可执行路径在 Windows 上不被识别为绝对路径，被判为“动态构造的 shell 可执行文件”，`tests/test_safety.py` 对应 28 个参数化用例在 Windows 上跳过 | 与 POSIX 平台一致：展开后的 HOME 可执行路径不触发额外审批 | 仅多出审批提示，不放宽安全判定 |
| B20 | 聊天引用、Windows | 2026-12-12 | 助手文本中用正斜杠写的 Windows 绝对路径（如 `C:/…/report.pdf`）不被识别为文件引用：根目录前缀正则按含反斜杠的 `str(root)` 构造 | 与反斜杠写法同样识别 | 此类路径的文件不会生成引用卡片 |
| B21 | 技能文件 | 2026-12-12 | `skills/document-skills/pdf/scripts/create_validation_image.py`、`fill_pdf_form_with_annotations.py` 仍以默认编码读写文件（同步生成的技能文件，不手改） | 随技能同步统一为显式 UTF-8 | 非 UTF-8 区域设置下可能读写乱码 |
| B22 | 终端、shell 模式 | 2026-12-12 | 用户取消 `!` 命令时部分输出不写入会话上下文（现有测试明确要求取消不记录）；`update_runtime_env` 删除宿主进程本来就有的环境变量时，前台 shell 命令仍继承该变量 | 与 Claude Code 的取消行为核对后再定 | 取消的命令输出不进上下文 |
| B23 | 终端、权限 | 2026-12-12 | 权限对话“1. Yes”写入目录级授权，与 ui.md 的语义有歧义；Markdown 链接渲染多输出一份 `(url)`；助手文本中的控制字符未清洗；恢复的完全权限会话不在 Shift+Tab 循环中 | 与 Claude Code 实际行为核对后改 ui.md 再实现 | 展示与授权范围与对齐目标可能有出入 |
| B24 | 内核 | 2026-12-12 | `kernel/loop.py` 的 `tool_policy_error` 用 `nonlocal` 在每次调用里改写计划门禁状态，依赖串行调用顺序，并行调度器下是否安全未验证 | 并行调度下门禁状态按调用隔离 | 并行批内切换权限模式的边缘情形 |
