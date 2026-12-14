# X03 Windows x64 全量基线

- 日期：2026-12-14
- 基线提交：`8a5da488`
- 平台：Windows 11 x64，仓库 `.venv`，pytest 2 个 worker
- 环境：清除 `BOX_AGENT_*`；`TEMP`、`TMP`、`TMPDIR`、`BOX_AGENT_HOME` 指向临时目录；`UV_NO_SYNC=1`、`UV_OFFLINE=1`

## 结果

| 步骤 | 命令 | 通过 | 失败 | 跳过 | 耗时 |
| --- | --- | --- | --- | --- | --- |
| `tests/` | `bash general_review/ci/test.sh` | 17944 | 1 | 1323 | 2703 秒 |
| `acp_eval` | `PYTHONPATH=test_workspace/acp_eval/src uv run pytest test_workspace/acp_eval/tests -q -n auto --maxprocesses=2 --dist=load` | 240 | 2 | 6 | 37 秒 |

`tests/` 步骤失败后 `test.sh` 直接退出，`acp_eval` 步骤按同一环境单独运行。

## 失败项

| 用例 | 单独重跑 | 登记 |
| --- | --- | --- |
| `tests/test_python_pdf_key_paths.py::test_real_pdf_readback_recovers_after_outside_read_is_denied` | 失败 | [bugs.md](../bugs.md) B50 |
| `test_case_runner.py::test_post_write_validation_detects_corrupt_evidence[raw-mismatch-raw_stdout_protocol_mismatch]` | 本轮未重跑，现象与既有记录一致 | B52 |
| `test_case_runner.py::test_workspace_setup_stages_a_git_baseline_with_dirty_user_work` | 通过 | B53 |
