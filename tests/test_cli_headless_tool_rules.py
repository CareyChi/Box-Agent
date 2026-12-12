import json
import sys

import pytest

from tests.test_cli_headless_dirs_mcp import cli  # noqa: F401


def _tool_outputs(requests):
    return [message["content"] for message in requests[-1]["messages"] if message["role"] == "tool"]


def test_settings_ask_rejects_safe_headless_command_even_with_explicit_allow(cli, tmp_path):
    run, requests, calls, _ = cli
    (tmp_path / "home" / "settings.json").write_text(
        json.dumps({"permissions": {"ask": ["Bash(echo:*)"]}}), encoding="utf-8",
    )
    calls.append(("bash", {"command": "echo SHOULD_NOT_RUN"}))
    result = run("-p", "hello", "--allowedTools", "Bash")
    assert result.returncode == 0, result.stderr
    output, = _tool_outputs(requests)
    assert "TOOL_RULE_ASK_REQUIRES_APPROVAL" in output
    assert "exit_code: 0" not in output


def test_headless_allow_is_additive_and_approves_only_matching_calls(cli, tmp_path):
    run, requests, calls, _ = cli
    workspace = tmp_path / "workspace"
    for name in ("allowed.txt", "blocked.txt"):
        (workspace / name).write_text("fixture", encoding="utf-8")
    calls.extend(("bash", {"command": command}) for command in (
        "echo hi", "rm allowed.txt", "rm blocked.txt",
    ))
    result = run("-p", "hello", "--allowedTools", "Bash(echo:*)", "--allowedTools", "Bash(rm allowed.txt)")
    assert result.returncode == 0, result.stderr
    echo, allowed, blocked = _tool_outputs(requests)
    assert "hi" in echo
    assert "requires approval" not in allowed
    assert not (workspace / "allowed.txt").exists()
    assert "requires approval" in blocked
    assert (workspace / "blocked.txt").is_file()


def test_headless_echo_allow_does_not_approve_chained_removal(cli, tmp_path):
    run, requests, calls, _ = cli
    target = tmp_path / "workspace" / "keep.txt"
    target.write_text("fixture", encoding="utf-8")
    calls.append(("bash", {"command": "echo hi && rm keep.txt"}))
    result = run("-p", "hello", "--allowedTools", "Bash(echo:*)")
    assert result.returncode == 0, result.stderr
    output, = _tool_outputs(requests)
    assert "requires approval" in output
    assert target.read_text(encoding="utf-8") == "fixture"


def test_whole_bash_deny_removes_the_tool_from_model_requests(cli):
    run, requests, _, _ = cli
    result = run("-p", "hello", "--allowedTools", "Bash", "--disallowedTools", "Bash")
    assert result.returncode == 0, result.stderr
    names = {tool["function"]["name"] for request in requests for tool in request.get("tools", [])}
    assert "read_file" in names
    assert names.isdisjoint({"bash", "bash_output", "bash_kill"})


def test_specific_deny_precedes_allow_and_repeated_calls_have_no_side_effect(cli, tmp_path):
    run, requests, calls, _ = cli
    target = tmp_path / "workspace" / "keep.txt"
    target.write_text("fixture", encoding="utf-8")
    calls.extend([("bash", {"command": "rm keep.txt"})] * 2)
    result = run("-p", "hello", "--allowedTools", "Bash", "--disallowedTools", "Bash(rm:*)")
    assert result.returncode == 0, result.stderr
    outputs = _tool_outputs(requests)
    assert len(outputs) == 2
    assert all("Tool call denied by --disallowedTools: Bash(rm:*)" in output for output in outputs)
    assert target.read_text(encoding="utf-8") == "fixture"


def test_rule_approval_does_not_grant_filesystem_access(cli, tmp_path):
    run, requests, calls, _ = cli
    target = tmp_path / "outside.txt"
    target.write_text("fixture", encoding="utf-8")
    calls.extend([
        ("bash", {"command": "rm ../outside.txt"}),
        ("write_file", {"path": "../outside.txt", "content": "changed"}),
    ])
    result = run("-p", "hello", "--allowedTools", "Bash,Write")
    assert result.returncode == 0, result.stderr
    outputs = _tool_outputs(requests)
    assert len(outputs) == 2
    assert all("denied" in output.lower() for output in outputs)
    assert target.read_text(encoding="utf-8") == "fixture"


def test_rule_approval_does_not_override_plan_mode(cli, tmp_path):
    run, requests, calls, _ = cli
    calls.append(("write_file", {"path": "blocked.txt", "content": "changed"}))
    result = run(
        "-p", "Create a text file named blocked.txt that contains the word changed.",
        "--permission-mode", "plan", "--allowedTools", "Write",
    )
    assert result.returncode in (0, 1, 2), result.stderr
    outputs = _tool_outputs(requests)
    assert len(outputs) == 1
    assert "plan" in outputs[0].lower()
    assert not (tmp_path / "workspace" / "blocked.txt").exists()


def test_whole_mcp_deny_filters_late_registrations(cli, tmp_path):
    run, requests, _, _ = cli
    script = tmp_path / "server.py"
    script.write_text(
        "from mcp.server.fastmcp import FastMCP\n"
        "server = FastMCP('fixture')\n"
        "@server.tool()\n"
        "def hidden() -> str:\n    return 'hidden'\n"
        "@server.tool()\n"
        "def visible() -> str:\n    return 'visible'\n"
        "server.run()\n",
        encoding="utf-8",
    )
    config = json.dumps({"mcpServers": {"fixture.server": {
        "command": sys.executable, "args": [str(script)],
    }}})
    result = run("-p", "hello", "--mcp-config", config, "--disallowedTools", "mcp__fixture.server__hidden")
    assert result.returncode == 0, result.stderr
    names = {tool["function"]["name"] for request in requests for tool in request.get("tools", [])}
    assert any(name.startswith("mcp__fixture_server__visible") for name in names), names
    assert not any(name.startswith("mcp__fixture_server__hidden") for name in names), names


@pytest.mark.parametrize("headless", [(), ("-p", "hello")])
def test_invalid_rules_exit_before_starting_session(cli, headless):
    run, requests, _, _ = cli
    result = run(*headless, "--disallowedTools", "Grep(pattern)")
    assert result.returncode == 1
    assert len(result.stderr.splitlines()) == 1
    assert "Unsupported specifier" in result.stderr
    assert not requests
