#!/usr/bin/env python3
"""确定合并后的 CI 中需要运行的专项任务。"""

import re
import subprocess
import sys

SCOPES = {'terminal': ['box_agent/**', 'tests/test_cli*.py', 'tests/test_terminal_*.py', 'tests/test_settings_*.py', 'tests/test_agent_profiles_cli.py', 'tests/test_context_control.py', 'tests/test_session_control.py', 'tests/test_runtime_integration.py', 'tests/test_agent_run_options.py', 'tests/test_kernel_compatibility.py', 'tests/test_user_paths.py', 'pyproject.toml', 'uv.lock', 'general_review/ci/**', '.gitattributes'], 'windows_acp': ['box_agent/acp/__init__.py', 'box_agent/tools/bash_tool.py', 'box_agent/tools/jupyter_tool.py', 'tests/desktop_runtime_fixture.py', 'tests/test_acp_stdio.py', 'tests/test_bash_tool.py', 'tests/test_desktop_runtime_fixture.py', 'tests/test_jupyter_runtime_python.py'], 'code_search': ['box_agent/tools/ripgrep_tool.py', 'tests/test_ripgrep_tool.py', 'box_agent/session_assembly.py', 'box_agent/tools/bash_tool.py', 'box_agent/config/code_prompt.md', 'tests/test_session_adapter_assembly.py', 'tests/test_bash_tool.py'], 'ppt_platform': ['box_agent/skills/presentation-suite/**', 'box_agent/skills/presentation-design/skills/sn-ppt-design-tools/**', 'scripts/presentation_suite_overlays/**', 'scripts/sync_presentation_suite.py', 'tests/test_presentation_*.py', 'tests/test_ppt_design_tools.py'], 'ppt_design': ['box_agent/skills/presentation-design/**', 'scripts/build_runtime.py', 'scripts/build_win_runtime.py', 'scripts/verify_ppt_design_runtime.py', 'tests/test_build_win_runtime.py', 'tests/test_runtime_resource_layout.py']}


SCOPES["windows_acp"].extend([
    "box_agent/terminal_utilities.py", "box_agent/tools/bash_windows_job.py",
    "tests/test_terminal_shell_encoding.py", "tests/test_terminal_utilities.py",
    "box_agent/command_hooks.py", "box_agent/cli_settings.py",
    "box_agent/cli_commands.py", "box_agent/cli.py", "box_agent/agent_profiles.py",
    "box_agent/permission_rules.py", "box_agent/project_approvals.py",
    "tests/test_command_hooks.py", "tests/test_project_services.py",
    "tests/test_cli_settings.py", "tests/test_cli_commands.py",
    "tests/test_settings_cli_process.py", "tests/test_cli_experience_process.py",
    "tests/test_permission_rules_runtime.py",
    "box_agent/agent.py",
    "box_agent/agent_service.py",
    "box_agent/agent_session.py",
    "box_agent/cli_permissions.py",
    "box_agent/context_input.py",
    "box_agent/kernel/context_engine.py",
    "box_agent/kernel/hook_types.py",
    "box_agent/kernel/loop.py",
    "box_agent/project_instructions.py",
    "box_agent/project_mcp.py",
    "box_agent/regular_files.py",
    "box_agent/run_control.py",
    "box_agent/runtime.py",
    "box_agent/session_assembly.py",
    "box_agent/session_context.py",
    "box_agent/settings_store.py",
    "box_agent/tools/engine/engine.py",
    "box_agent/tools/engine/execution.py",
    "box_agent/tools/delegated_budget.py",
    "box_agent/tools/file/email_tool.py",
    "box_agent/tools/file/jsonl_tool.py",
    "box_agent/tools/file/read_tool.py",
    "box_agent/tools/file/validate_table_tool.py",
    "box_agent/tools/file_tools.py",
    "box_agent/tools/permissions.py",
    "box_agent/tools/python_shell_inspection.py",
    "box_agent/tools/ripgrep_tool.py",
    "box_agent/tools/safety.py",
    "box_agent/tools/sub_agent_tool.py",
    "box_agent/tools/workspace_edit_diff.py",
    "tests/test_acp_project_lifecycle.py",
    "tests/test_acp_request_state.py",
    "tests/test_command_hook_notifications.py",
    "tests/test_control_paths.py",
    "tests/test_context_input.py",
    "tests/test_delegated_budget.py",
    "tests/test_email_tool.py",
    "tests/test_invocation_permission_receipts.py",
    "tests/test_managed_soffice_permissions.py",
    "tests/test_native_permission_receipts.py",
    "tests/test_permission_negotiation.py",
    "tests/test_project_instruction_edits.py",
    "tests/test_project_instructions.py",
    "tests/test_project_mcp.py",
    "tests/test_project_services_process.py",
    "tests/test_run_api.py",
    "tests/test_run_lifetime.py",
    "tests/test_safety.py",
    "tests/test_settings_store.py",
    "tests/test_shell_path_arguments.py",
    "tests/test_special_file_io.py",
    "tests/test_permission_rules_manage.py",
    "box_agent/tools/staged_file_write_tool.py",
    "tests/test_project_instruction_review.py",
    "tests/test_project_instruction_tools.py",
    "tests/test_file_change_receipts.py",
    "box_agent/file_checkpoints.py",
    "box_agent/session_control.py",
    "tests/test_file_checkpoints.py",
    "tests/test_file_checkpoints_recovery.py",
    "tests/test_checkpoint_session.py",
    "tests/test_resource_shedding.py",
    "box_agent/mcp_input_resources.py",
    "tests/test_mcp_input_resources.py",
    "box_agent/session_history.py",
    "tests/test_checkpoint_session_restore.py",
])


SCOPES["terminal"].extend([
    "tests/test_permission_rules_*.py", "tests/test_tool_rules.py", "tests/test_control_paths.py",
    "tests/test_command_hook*.py", "tests/test_project_instruction*.py", "tests/test_project_services*.py",
    "tests/test_custom_commands.py", "tests/test_custom_command_process.py", "tests/test_command_entrypoints.py", "tests/test_invocation_capabilities.py",
    "tests/test_agent_types.py", "tests/test_invocation_model_policy.py", "tests/test_sub_agent_types.py",
    "tests/test_project_mcp*.py", "tests/test_mcp_configuration*.py", "tests/test_mcp_input_resources.py",
    "tests/test_file_checkpoints*.py", "tests/test_checkpoint*.py", "tests/test_file_change_receipts.py",
    "tests/test_resource_shedding.py", "tests/test_bash_output_polling.py",
    "tests/test_memory_promotion_consistency.py", "tests/test_acp_memory_proposal.py",
    "tests/test_mcp_app_followup.py", "tests/test_acp_mcp_app_followup.py",
    "tests/test_ci_command_supervisor.py",
])


def matches(pattern: str, path: str) -> bool:
    expression = ""
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if index + 1 < len(pattern) and pattern[index + 1] == "*":
                expression += ".*"
                index += 1
            else:
                expression += "[^/]*"
        elif char == "?":
            expression += "[^/]"
        else:
            expression += re.escape(char)
        index += 1
    return re.fullmatch(expression, path) is not None


def main() -> None:
    event, before, head, pr_base = sys.argv[1:]
    all_scopes = event == "workflow_dispatch" or not before or before == "0" * 40
    paths = []
    if not all_scopes:
        base = pr_base if event == "pull_request" else before
        paths = subprocess.check_output(
            ["git", "diff", "--name-only", base, head], text=True, encoding="utf-8"
        ).splitlines()
    workflow_change = any(
        path == ".github/workflows/ci.yml" or path.startswith("general_review/ci/")
        for path in paths
    )
    for scope, patterns in SCOPES.items():
        enabled = (
            all_scopes
            or any(matches(pattern, path) for pattern in patterns for path in paths)
            or (workflow_change and scope != "ppt_design")
        )
        print(f"{scope}={str(enabled).lower()}")


if __name__ == "__main__":
    main()
