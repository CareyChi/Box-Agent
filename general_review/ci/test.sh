#!/usr/bin/env bash

set -euo pipefail

# Distribute offline cases individually so the largest test module does not
# serialize the gate. Keep the main suite's file grouping unchanged.
run_acp_tests() {
  local inherited_path="${PYTHONPATH:-}"
  # Windows 的原生监督进程传回分号分隔的盘符路径，先还原为 Git Bash 路径列表。
  if [[ "$OSTYPE" == msys* && -n "$inherited_path" ]]; then
    inherited_path="$(cygpath -up "$inherited_path")"
  fi
  PYTHONPATH="test_workspace/acp_eval/src${inherited_path:+:$inherited_path}" \
    uv run pytest test_workspace/acp_eval/tests -q --tb=short \
      -n auto --maxprocesses=2 --dist=load --durations=20
}

# The default CI suite includes these offline contracts. This switch is the
# focused local/CI gate; it never invokes the real-model ACP benchmark.
main_pytest=(pytest)
shard=""
skip_pty_args=()
if [[ "${1:-}" == "--skip-pty" ]]; then
  skip_pty_args=(
    --ignore=tests/test_cli_experience_process.py
    --ignore=tests/test_cli_reopen_state.py
    --ignore=tests/test_terminal_extensions_process.py
    --ignore=tests/test_terminal_startup_mcp.py
  )
  if (( $# > 1 )); then
    shard="$2"
    main_pytest=(python -m pytest -p general_review.ci.pytest_shard --ci-shard="main-$shard")
  fi
fi

if [[ "${1:-}" == "--context-cache-only" ]]; then
  uv run pytest -q --tb=short \
    tests/test_context_cache_eval.py \
    tests/test_table_quality_eval.py tests/test_table_execution_gate.py tests/test_skill_recovery_gate.py \
    tests/test_compaction_budget_convergence.py \
    tests/test_stable_request_prefix.py tests/test_stable_tool_exposure.py \
    tests/test_skill_append_only_context.py tests/test_compaction_resource_retention.py tests/test_openai_cache_usage.py \
    tests/test_stable_acp_protocol.py tests/test_tool_call_routing.py \
    tests/test_tool_interface_sessions.py tests/test_stable_session_adapters.py
  run_acp_tests
  exit 0
fi

uv run "${main_pytest[@]}" tests/ -q --tb=short \
  box_agent/skills/document-skills/pptx/tests/test_native_delegation_status.py::test_revised_header_is_one_current_request_in_its_own_session \
  -n auto --maxprocesses=4 --dist=loadfile --durations=20 \
  --deselect tests/test_mcp.py::test_connection_timeout_on_unreachable_server \
  "${skip_pty_args[@]}"

# 每个 Python 版本的离线 ACP 只跑一次；本地与 Windows 基线仍执行完整套件。
if [[ "$shard" != "1" ]]; then
  run_acp_tests
fi
