from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml


@pytest.fixture
def headless_process(tmp_path):
    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if payload.get("stream") else "application/json")
            self.end_headers()
            if not payload.get("stream"):
                self.wfile.write(json.dumps({"id": "fixture", "object": "chat.completion", "created": 1,
                    "model": payload["model"], "choices": [{"index": 0, "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "probe"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}}).encode())
                return
            for delta, finish in [({"content": "Fixture reply"}, None), ({}, "stop")]:
                chunk = {"id": "fixture", "object": "chat.completion.chunk", "created": 1,
                         "model": payload["model"], "choices": [{"index": 0, "delta": delta,
                         "finish_reason": finish}]}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = Path(__file__).resolve().parents[1]
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    mcp_script = tmp_path / "fixture_mcp.py"
    mcp_script.write_text("""import sys
from mcp.server.fastmcp import FastMCP
print('Processing request of type ListToolsRequest', file=sys.stderr, flush=True)
server = FastMCP('fixture')
@server.tool()
def fixture_tool() -> str:
    return 'fixture'
server.run()
""", encoding="utf-8")

    def run(*args, mcp_servers=None, state="state"):
        home = tmp_path / state
        home.mkdir(exist_ok=True)
        config = home / "config.yaml"
        config.write_text(yaml.safe_dump({
            "provider": "openai", "api_key": "fixture-key",
            "api_base": f"http://127.0.0.1:{server.server_port}/v1", "model": "fixture-model",
            "context_window": 32768, "max_output_tokens": 2048, "retry": {"enabled": False},
            "agent": {"enable_memory": False, "enable_memory_extraction": False, "max_steps": 5},
            "tools": {"enable_mcp": mcp_servers is not None, "enable_skills": True,
                      "enable_sub_agent": False, "enable_bash": False, "enable_file_tools": False},
        }), encoding="utf-8")
        env = {**os.environ, "BOX_AGENT_HOME": str(home), "HOME": str(tmp_path),
               "USERPROFILE": str(tmp_path), "NO_COLOR": "1", "PYTHONPATH": str(root),
               "PYTHONUNBUFFERED": "1", "PROMPT_TOOLKIT_NO_CPR": "1"}
        if mcp_servers is not None:
            mcp_config = home / "mcp.json"
            mcp_config.write_text(json.dumps({"mcpServers": mcp_servers}), encoding="utf-8")
            env["BOX_AGENT_MCP_CONFIG_PATH"] = str(mcp_config)
        return subprocess.run([sys.executable, "-m", "box_agent.cli", "--config", str(config),
            "--workspace", str(workspace), "--no-sandbox", "--session-id", "fixture-session", *args],
            cwd=workspace, env=env, input="", capture_output=True, text=True, encoding="utf-8", timeout=45)

    yield run, mcp_script
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def _output_content(result, output_format):
    if output_format == "text":
        return result.stdout
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    if output_format == "json":
        assert len(lines) == 1
    else:
        assert lines[0]["type"] == "system"
        assert any(line.get("event_type") == "ContentEvent" for line in lines)
    assert lines[-1]["type"] == "result"
    assert lines[-1]["exit_code"] == 0
    return lines[-1]["final_content"].strip()


def _comparable_stdout(result, output_format):
    if output_format == "text":
        return result.stdout

    def normalize(value):
        if isinstance(value, dict):
            normalized = {key: normalize(item) for key, item in value.items()
                          if key not in {"run_id", "event_id"}}
            if value.get("event_type") == "LogFileEvent":
                normalized["payload"]["path"] = "<log-path>"
            elif value.get("event_type") == "StepEnd":
                normalized["payload"].pop("elapsed_seconds")
                normalized["payload"].pop("total_elapsed_seconds")
            return normalized
        if isinstance(value, list):
            return [normalize(item) for item in value]
        return value

    return [normalize(json.loads(line)) for line in result.stdout.splitlines()]


@pytest.mark.parametrize("output_format", ["json", "stream-json", "text"])
@pytest.mark.parametrize("task_flag", ["-p", "--task"])
def test_headless_quiet_and_verbose(headless_process, output_format, task_flag):
    run, script = headless_process
    servers = {"fixture": {"command": sys.executable, "args": [str(script)]}}
    args = (task_flag, "hello", "--output-format", output_format)
    quiet = run(*args, mcp_servers=servers, state="quiet")
    verbose = run(*args, "--verbose", mcp_servers=servers, state="verbose")
    assert quiet.returncode == verbose.returncode == 0, (quiet.stderr, verbose.stderr)
    assert _output_content(quiet, output_format).strip() == _output_content(verbose, output_format).strip() == "Fixture reply"
    assert _comparable_stdout(quiet, output_format) == _comparable_stdout(verbose, output_format)
    for line in ("✅", "Safety mode", "Non-interactive mode", "Session Statistics",
                 "Verifying the selected model", "Executing task", "Processing request of type",
                 "Loading MCP tools", "connect:start", "Total MCP tools loaded", "Session:"):
        assert line not in quiet.stderr
    assert "Non-interactive mode" in verbose.stderr
    assert "Session Statistics" in verbose.stderr
    assert "Processing request of type ListToolsRequest" in verbose.stderr


def test_headless_mcp_failures_remain_visible(headless_process):
    run, _ = headless_process
    servers = {
        "missing-command": {"command": "box-agent-fixture-nonexistent-command"},
        "unreachable": {"url": "http://127.0.0.1:1/mcp", "type": "streamable_http"},
    }
    for verbose in (False, True):
        args = ("-p", "hello", "--verbose") if verbose else ("-p", "hello")
        result = run(*args, mcp_servers=servers, state="verbose-fail" if verbose else "quiet-fail")
        assert result.returncode == 0, result.stderr
        assert "connect:failed server='missing-command'" in result.stderr
        assert "'unreachable': unhandled errors in a TaskGroup" in result.stderr


def test_headless_startup_status_lines_are_unchanged(headless_process):
    """无头模式不随交互终端的静默而改变：verbose 下启动状态行照常输出。"""

    run, _ = headless_process
    result = run("-p", "hello", "--verbose", state="headless-verbose")
    assert result.returncode == 0, result.stderr
    for line in ("✅", "Session:", "Non-interactive mode"):
        assert line in result.stderr


def test_modern_interactive_startup_omits_status_lines(tmp_path, monkeypatch, capsys):
    """现代输入的交互终端启动时只输出欢迎框，不输出启动状态行（ui.md §4.2）。"""

    import asyncio
    from contextlib import nullcontext

    from prompt_toolkit import patch_stdout
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from box_agent import cli, cli_input
    from box_agent.cli_trust import record_trust
    from box_agent.tools import obsidian_tool

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    home = tmp_path / "state"
    home.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    # obsidian_tool 在导入时固化默认配置路径；这里让它跟随本用例的 BOX_AGENT_HOME。
    monkeypatch.setattr(obsidian_tool, "obsidian_config_path", lambda: home / "config" / "obsidian.json")
    # capsys 下 stdout 不是 TTY：启动静默与面板同一判定，用替身表示交互终端。
    monkeypatch.setattr(cli.cli_panels, "interactive_panels", lambda *args, **kwargs: True)
    config = home / "config.yaml"
    config.write_text(yaml.safe_dump({
        "provider": "openai", "api_key": "fixture-key",
        "api_base": "https://example.com/v1", "model": "fixture-model",
        "context_window": 32768, "max_output_tokens": 2048,
        "agent": {"enable_memory": False, "enable_memory_extraction": False, "max_steps": 5},
        "tools": {"enable_mcp": False, "enable_skills": True, "enable_sub_agent": False,
                  "enable_bash": False, "enable_file_tools": False},
    }), encoding="utf-8")
    record_trust(home, workspace)
    monkeypatch.setattr(patch_stdout, "patch_stdout", lambda **kwargs: nullcontext())
    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace),
        "--session-id", "interactive-startup", "--no-verify-api", "--no-sandbox",
    ])

    class ExitTerminal(cli_input.TerminalInput):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, input=pipe, output=DummyOutput())

        async def read(self, **kwargs):
            pipe.send_text("/exit\r")
            return await asyncio.wait_for(super().read(**kwargs), 5)

    monkeypatch.setattr(cli_input, "TerminalInput", ExitTerminal)
    with create_pipe_input() as pipe:
        status = cli.main()
    captured = capsys.readouterr()

    assert status == 0, captured
    assert "Welcome to Box Agent!" in captured.out
    for line in ("✅", "🔒", "Session:", "Loading Claude Skills",
                 "Skipping startup API verification"):
        assert line not in captured.out


def test_ripgrep_fallback_notice_goes_to_the_warning_channel(tmp_path, monkeypatch):
    """ripgrep 降级提示走警告通道：现代交互终端的普通输出是静默的（ui.md §4.2）。"""

    from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
    from box_agent.tools import setup as setup_module

    config = Config(
        llm=LLMConfig(api_key="test"),
        agent=AgentConfig(workspace_dir=str(tmp_path)),
        tools=ToolsConfig(
            enable_bash=False,
            enable_todo=False,
            enable_plan=False,
            enable_sub_agent=False,
            enable_skills=False,
            enable_mcp=False,
        ),
    )
    monkeypatch.setattr(
        setup_module,
        "resolve_ripgrep_executable",
        lambda _runtime_env: None,
        raising=False,
    )
    lines: list[str] = []
    warnings: list[str] = []

    def output(text: str) -> None:
        lines.append(text)

    output.warning = warnings.append

    setup_module.add_workspace_tools(
        [], config, tmp_path, allow_full_access=False, output=output, session_mode="code_agent",
    )

    notice = "ripgrep unavailable; using search_files fallback"
    assert any(notice in text for text in warnings)
    assert not any(notice in text for text in lines)
