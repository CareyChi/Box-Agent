# Original-source validation

## Source and environment

All results in this document use the unmodified Box-Agent revision `da029d484c86eb83d5af1f55f372170c4fb7df1c`, in a separate detached worktree. They do not include the terminal development changes. Validation ran on Linux with Python 3.12.16 and the repository's locked dependencies.

## Results

| Check | Result | Boundary |
| --- | --- | --- |
| CLI, authentication, effort, models, sessions, compaction and stable prompts | 633 passed in 22.58 seconds | Focused native compatibility baseline |
| Full `tests/` suite | 15,653 passed; 460 skipped; 27 failed in 490.68 seconds | Original source; failures retained for comparison |
| Offline ACP evaluation harness | 243 passed in 12.51 seconds | Local fake server; no model account calls |
| Wheel and source distribution | Both built successfully | Build only; not an installed-runtime or account test |

The full suite used all dependency extras and the same worker count and timeout-test exclusion as the repository's CI test script:

```bash
PYTHONPATH=. python -m pytest tests/ -q --tb=short \
  -n auto --maxprocesses=4 --dist=loadfile --durations=15 \
  --deselect tests/test_mcp.py::test_connection_timeout_on_unreachable_server \
  --junitxml=baseline-full.xml
```

The separate ACP harness used `PYTHONPATH=.:test_workspace/acp_eval/src python -m pytest test_workspace/acp_eval/tests -q --tb=short -n auto --maxprocesses=2 --dist=load`. It exercises the repository's offline multi-turn capture and cancellation contracts.

## Full-suite failures

Thirteen failures involve real Jupyter kernels. Their output includes `Operation not permitted (src/ip_resolver.cpp:542)` and kernels exiting before `kernel_info`. Fourteen failures involve presentation worker lifecycle or subprocess output. Their output includes `PermissionError: [Errno 1] Operation not permitted`, with secondary assertions about missing worker output or premature process exit. These observations establish that the failures already occur on the original revision in this environment; they do not establish that every related implementation is correct.

The implementation acceptance run will compare failure identities with this baseline. A passing focused suite must not be reported as a passing whole-repository suite. No product behavior or test is disabled to hide these results.

### Kernel-related failure identities

- `test_file_change_receipts.py::test_python_can_call_a_nested_sdk_writer_without_popen_patches[True]`
- `test_sub_agent_execution.py::test_parallel_child_python_preserves_local_state_and_cleans_only_children`
- `test_python_environment.py::test_real_selected_python_executes_and_retains_variables_without_host`
- `test_python_environment.py::test_child_kernel_receives_refreshed_host_environment[False]`
- `test_python_environment.py::test_child_kernel_receives_refreshed_host_environment[True]`
- `test_jupyter_runtime_python.py::test_sandbox_kernel_survives_its_own_python_interrupt`
- `test_jupyter_runtime_python.py::test_kernel_uses_host_packages_when_shared_fallback_is_incompatible`
- `test_jupyter_runtime_python.py::test_execute_code_runs_with_runtime_env_python`
- `test_jupyter_output.py::test_real_kernel_large_print_is_recoverable_and_next_call_keeps_state`
- `test_jupyter_kernel_tree_cancellation.py::test_stopping_real_kernel_stops_its_child_and_preserves_peer[False]`
- `test_jupyter_kernel_tree_cancellation.py::test_stopping_real_kernel_stops_its_child_and_preserves_peer[True]`
- `test_jupyter_artifact_root_guard.py::test_execute_code_blocks_parent_writes_and_allows_cwd_writes`
- `test_kernel_stop_acp.py::test_kernel_stop_reaps_process_and_both_same_directory_sessions_continue`

### Presentation-related failure identities

- `test_presentation_render_lifecycle.py::test_supervised_worker_returns_output_and_releases_its_slot`
- `test_presentation_render_lifecycle.py::test_timeout_reaps_registered_detached_browser_and_preserves_unrelated_process`
- `test_presentation_render_lifecycle.py::test_guard_cleans_browser_when_supervisor_is_killed`
- `test_presentation_render_lifecycle.py::test_supervisor_reaps_browser_even_when_guard_alone_is_killed[False]`
- `test_presentation_render_lifecycle.py::test_supervisor_reaps_browser_even_when_guard_alone_is_killed[True]`
- `test_presentation_render_lifecycle.py::test_retry_waits_until_previous_worker_exits`
- `test_presentation_render_lifecycle.py::test_content_or_cleanup_failure_never_retries[ValueError('content error')]`
- `test_presentation_render_lifecycle.py::test_content_or_cleanup_failure_never_retries[RenderCleanupError('cleanup failed')]`
- `test_presentation_render_lifecycle.py::test_failure_keeps_diagnostics_written_before_timeout`
- `test_presentation_render_lifecycle.py::test_primary_error_is_captured_before_cleanup_can_hang[context]`
- `test_presentation_render_lifecycle.py::test_primary_error_is_captured_before_cleanup_can_hang[browser]`
- `test_presentation_render_lifecycle.py::test_primary_error_is_captured_before_cleanup_can_hang[driver]`
- `test_presentation_windows_runtime.py::test_cli_preserves_receipt_and_diagnostics_with_windows_text_streams[\\n]`
- `test_presentation_windows_runtime.py::test_cli_preserves_receipt_and_diagnostics_with_windows_text_streams[\\r\\n]`
