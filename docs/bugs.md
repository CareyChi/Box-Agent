# 已知缺陷

本文件记录已确认、尚未修复的缺陷，每条写明范围、发现日期、现象、期望行为与影响。修复后从本文件删除。

| 编号 | 范围 | 发现日期 | 现象 | 期望 | 影响 |
| --- | --- | --- | --- | --- | --- |
| B17 | 内置资源、Windows | 2026-12-12 | 以下文件用 `read_text()`/`open()` 读取 UTF-8 文本且未指定编码，Windows 默认 gbk 时抛 `UnicodeDecodeError`。它们由同步脚本从固定上游版本生成并有哈希校验，需改同步脚本或补丁后重新生成，不能直接改：`_vendor/mac_cua/cua_adapter/cua_adapter.py:488`、`cua_service.py:141,223`（`scripts/import_mac_cua.py` 与 `scripts/mac_cua_patches/`，仅 macOS 运行）；`skills/presentation-suite/skills/sn-ppt-entry/scripts/timing_helper.py:23,28`（`scripts/sync_presentation_suite.py`）；`skills/presentation-design/skills/sn-ppt-design-entry/scripts/pdf_figures.py:123,129` 与 `sn-ppt-dsl/tests/test_repair_069.py:73`（需 `scripts/update_ppt_design_provenance.py` 登记新版本） | 读取项目自带文本资源一律显式 `encoding="utf-8"` | Windows 上 PPT 设计包的 PDF 图表脚本与 `timing_helper.py` 加载失败；`test_repair_069.py` 7 个用例失败（不在 `tests/` 全量范围内） |
| B18 | 测试、Windows | 2026-12-12 | 以下用例在 Windows 开发环境以具体原因跳过，行为只在 CI 验证：无符号链接权限（WinError 1314）；缺 `openpyxl`、`numpy`、`docx`、`pptx`、`pypdf`、Playwright、Canvas；无 Git Bash 时的 POSIX Shell 用例；`mac_cua`、`pass_fds` 仅 macOS/POSIX；Python 沙箱覆盖在 Windows 上绕过包校验（`test_sub_agent_execution.py` 两个 `test_python_environment_*`）；FFmpeg 不支持 `-vsync`。`acp_eval` 测试须在不设置 `BOX_AGENT_HOME` 且 `PYTHONPATH=test_workspace/acp_eval/src` 下运行（`tests/fake_acp.py` 假定追踪目录在其父目录，设置后 `case_runner.py` 会移动它） | 依赖在 CI 与发布构建中可用；`acp_eval` 测试辅助不依赖 `BOX_AGENT_HOME` 是否设置 | Windows 本机全量测试存在上述跳过，不等于已验证 |
| B19 | 命令守卫、Windows | 2026-12-12 | 守卫按 POSIX 解析（内置 Git Bash）时，`$HOME/…` 与部分 POSIX 绝对可执行路径在 Windows 上不被识别为绝对路径，被判为“动态构造的 shell 可执行文件”，`tests/test_safety.py` 对应 28 个参数化用例在 Windows 上跳过 | 与 POSIX 平台一致：展开后的 HOME 可执行路径不触发额外审批 | 仅多出审批提示，不放宽安全判定 |
| B20 | 聊天引用、Windows | 2026-12-12 | 助手文本中用正斜杠写的 Windows 绝对路径（如 `C:/…/report.pdf`）不被识别为文件引用：根目录前缀正则按含反斜杠的 `str(root)` 构造 | 与反斜杠写法同样识别 | 此类路径的文件不会生成引用卡片 |
