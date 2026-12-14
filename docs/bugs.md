# 已知缺陷

本文件记录已确认、尚未修复的缺陷，每条写明范围、发现日期、现象、期望行为与影响。修复后从本文件删除。

| 编号 | 范围 | 发现日期 | 现象 | 期望 | 影响 |
| --- | --- | --- | --- | --- | --- |
| B18 | 测试、Windows | 2026-12-12 | 以下用例在 Windows 开发环境以具体原因跳过，行为只在 CI 验证：无符号链接权限（WinError 1314）；缺 `openpyxl`、`numpy`、`docx`、`pptx`、`pypdf`、Playwright、Canvas；无 Git Bash 时的 POSIX Shell 用例；`mac_cua`、`pass_fds` 仅 macOS/POSIX；Python 沙箱覆盖在 Windows 上绕过包校验（`test_sub_agent_execution.py` 两个 `test_python_environment_*`）；FFmpeg 不支持 `-vsync`。`acp_eval` 测试须在不设置 `BOX_AGENT_HOME` 且 `PYTHONPATH=test_workspace/acp_eval/src` 下运行（`tests/fake_acp.py` 假定追踪目录在其父目录，设置后 `case_runner.py` 会移动它） | 依赖在 CI 与发布构建中可用；`acp_eval` 测试辅助不依赖 `BOX_AGENT_HOME` 是否设置 | Windows 本机全量测试存在上述跳过，不等于已验证 |
| B22 | 终端、shell 模式 | 2026-12-12 | 用户取消 `!` 命令时部分输出不写入会话上下文（现有测试明确要求取消不记录）；`update_runtime_env` 删除宿主进程本来就有的环境变量时，前台 shell 命令仍继承该变量 | 与 Claude Code 的取消行为核对后再定 | 取消的命令输出不进上下文 |
| B25 | 权限、shell | 2026-12-13 | 默认权限模式下 shell 命令写工作区内文件不触发审批：`echo hi > out.txt` 与 `Set-Content out.txt hi` 直接执行（`permissions.py:527-529` 工作区内路径放行，`permissions.py:1036-1043` 裸相对文件名不进路径检查，`safety.py:423-436` 危险命令表不含写重定向与 `Set-Content` 等）。审批语义不要求对齐 Claude Code（directives R12），按现有设计保留；`ui.md` §3 已改为只把编辑确认限定在文件工具。冒烟测试 I3 发现 | 无需修改代码；若今后要收紧 shell 写入，先在 ui.md 定判定边界 | 无（设计内行为） |
| B27 | doctor | 2026-12-13 | 首次运行 `box-agent doctor` 时浏览器探针显示 `unknown (timed out)`，同一命令单独运行 3 秒返回 0；原因未查明（子进程读线程异常不会导致超时） | 超时只在探针确实超过 10 秒时出现 | doctor 对浏览器的判定可能偶发为未知 |
| B36 | 项目指令 | 2026-12-13 | 会话目录的上级目录里有内容为 `@AGENTS.md` 的 `CLAUDE.md` 时，该导入被判为超出允许范围（`project_instructions.py:146,244`，`Instruction target is outside its allowed roots`），ACP `session/prompt` 返回 `-32603 Internal error`；交互终端与无头模式的表现未实测 | 上级目录指令文件内的导入可以解析；解析不了时给出可读提示，不让整个请求失败 | 在此类仓库的子目录中无法对话；仓库根放有这两个本机文件时，`desktop_runtime_fixture` 等 27 个用例失败 |
| B37 | 测试、Windows | 2026-12-13 | 远程后端代码在 Windows 本机失败：`test_mcp_input_resources.py` 超长参数用例 4 个 ERROR（用例 ID 超过环境变量长度上限）；`test_data_analysis_workflow_skill.py` 因 Skill 加载器输出反斜杠路径匹配为空（`tools/skill_loader.py` `_process_skill_paths`）；`test_windows_baseline_diagnostics.py` 6 个（原因未定位） | Windows 上全量测试通过 | 本机全量门禁有 11 个固定失败；另有 4 个依赖本机环境（无打包 Git Bash、系统代码页 cp936）的失败 |
| B50 | 测试、Windows | 2026-12-14 | `tests/test_python_pdf_key_paths.py::test_real_pdf_readback_recovers_after_outside_read_is_denied` 用 bash heredoc，本机没有内置 Git Bash 时由 PowerShell 执行而解析失败；基线 429c5cc2 同样失败 | 本机全量测试通过 | Windows 上固定红一个用例 |
| B51 | 命令守卫 | 2026-12-14 | `-开关:值` 写法（如 `Add-Content -Path:C:\…`）的目标不被记录；有权限引擎时仍由绝对路径扫描拒绝 | 代码审查确认，未运行复现 | 仅“显式非 full 且无权限引擎”的兼容分支漏判 |
| B52 | 测试、Windows | 2026-12-14 | `test_workspace/acp_eval/tests/test_case_runner.py::test_post_write_validation_detects_corrupt_evidence[raw-mismatch-raw_stdout_protocol_mismatch]` 期望 `corrupt`、实际 `complete`；基线 429c5cc2 同样失败 | 本机全量测试 `acp_eval` 段 | Windows 上固定红一个用例 |
| B53 | 测试、Windows | 2026-12-14 | `test_workspace/acp_eval/tests/test_case_runner.py::test_workspace_setup_stages_a_git_baseline_with_dirty_user_work` 在并行全量运行中缺少 `?? NOTES.md`；单独重跑通过 | 本机全量测试 `acp_eval` 段 | 偶发失败，原因未定位 |
