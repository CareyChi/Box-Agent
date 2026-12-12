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
def cli(tmp_path):
    requests = []
    calls = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(payload)
            if not payload.get("stream"):
                message, finish = {"role": "assistant", "content": "probe"}, "stop"
            else:
                results = [m for m in payload["messages"] if m["role"] == "tool"]
                if len(results) < len(calls):
                    name, arguments = calls[len(results)]
                    message = {"tool_calls": [{"index": 0, "id": f"call-{len(results)}", "type": "function",
                               "function": {"name": name, "arguments": json.dumps(arguments)}}]}
                    finish = "tool_calls"
                else:
                    message, finish = {"content": "done"}, "stop"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if payload.get("stream") else "application/json")
            self.end_headers()
            if payload.get("stream"):
                data = {"id": "fixture", "object": "chat.completion.chunk", "created": 1, "model": payload["model"],
                        "choices": [{"index": 0, "delta": message, "finish_reason": finish}]}
                self.wfile.write(("data: " + json.dumps(data) + "\n\ndata: [DONE]\n\n").encode())
            else:
                data = {"id": "fixture", "object": "chat.completion", "created": 1, "model": payload["model"],
                        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                        "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}}
                self.wfile.write(json.dumps(data).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    config = home / "config.yaml"
    config.write_text(yaml.safe_dump({
        "provider": "openai", "api_key": "fixture-key", "api_base": f"http://127.0.0.1:{server.server_port}/v1",
        "model": "fixture-model", "context_window": 262144, "max_output_tokens": 2048,
        "retry": {"enabled": False},
        "agent": {"enable_memory": False, "enable_memory_extraction": False, "max_steps": 15, "tool_interface_version": 1},
        "tools": {"enable_mcp": True, "mcp": {"deferred_loading_enabled": False}, "enable_skills": False, "enable_sub_agent": False,
                  "enable_bash": True, "enable_file_tools": True},
    }), encoding="utf-8")
    mcp_path = home / "mcp.json"
    mcp_path.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "BOX_AGENT_HOME": str(home), "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
           "BOX_AGENT_MCP_CONFIG_PATH": str(mcp_path), "NO_COLOR": "1", "PYTHONPATH": str(root),
           "PYTHONUNBUFFERED": "1", "PROMPT_TOOLKIT_NO_CPR": "1"}
    for key in ("BOX_AGENT_USER_MCP_CONFIG_PATH", "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH", "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH"):
        env.pop(key, None)

    def run(*args):
        requests.clear()
        return subprocess.run([sys.executable, "-m", "box_agent.cli", "--config", str(config),
            "--workspace", str(workspace), "--no-sandbox", "--session-id", "fixture-session", *args],
            cwd=workspace, env=env, input="", capture_output=True, text=True, encoding="utf-8", timeout=60)

    yield run, requests, calls, mcp_path
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_mcp_config_file_json_repeat_and_override(cli, tmp_path):
    run, requests, _, configured = cli
    def server(name):
        script = tmp_path / f"{name}.py"
        script.write_text("from mcp.server.fastmcp import FastMCP\n"
                          "server = FastMCP('fixture')\n@server.tool()\n"
                          f"def {name}() -> str:\n    return '{name}'\nserver.run()\n", encoding="utf-8")
        return {"command": sys.executable, "args": [str(script)]}
    configured.write_text(json.dumps({"mcpServers": {"same": server("old_tool")}}), encoding="utf-8")
    path = tmp_path / "extra.json"
    path.write_text(json.dumps({"mcpServers": {"same": server("new_tool")}}), encoding="utf-8")
    inline = json.dumps({"mcpServers": {"other": server("other_tool")}})
    result = run("-p", "hello", "--mcp-config", str(path), "--mcp-config", inline)
    assert result.returncode == 0, result.stderr
    names = {tool["function"]["name"] for req in requests for tool in req.get("tools", [])}
    assert "mcp__same__new_tool" in names, (names, result.stderr)
    assert "mcp__other__other_tool" in names
    assert "mcp__same__old_tool" not in names
    assert json.loads(configured.read_text(encoding="utf-8"))["mcpServers"]["same"]["args"] == [str(tmp_path / "old_tool.py")]


@pytest.mark.parametrize("value", ["missing.json", "{bad json"])
def test_invalid_mcp_config_exits_before_session(cli, value):
    run, requests, _, _ = cli
    result = run("-p", "hello", "--mcp-config", value)
    assert result.returncode == 1
    assert len(result.stderr.splitlines()) == 1
    assert not requests


def test_invalid_directory_exits_before_session(cli, tmp_path):
    run, requests, _, _ = cli
    result = run("--task", "hello", "--add-dir", str(tmp_path / "missing"))
    assert result.returncode == 1
    assert len(result.stderr.splitlines()) == 1
    assert not requests


def test_added_directory_file_and_bash_permissions(cli, tmp_path):
    run, requests, calls, _ = cli
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    second = tmp_path / "second"
    second.mkdir()
    (second / "input.txt").write_text("second-content", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (allowed / "input.txt").write_text("allowed-content", encoding="utf-8")
    (outside / "secret.txt").write_text("outside-content", encoding="utf-8")
    read_command = "Get-Content" if sys.platform == "win32" else "cat"
    shell_write = (f'Set-Content -LiteralPath "{allowed / "shell.txt"}" -Value shell-content'
                   if sys.platform == "win32" else f'echo shell-content > "{allowed / "shell.txt"}"')
    denied_shell_write = (f'Set-Content -LiteralPath "{outside / "shell-denied.txt"}" -Value denied'
                          if sys.platform == "win32" else f'echo denied > "{outside / "shell-denied.txt"}"')
    calls.extend([
        ("read_file", {"path": str(allowed / "input.txt")}),
        ("read_file", {"path": str(second / "input.txt")}),
        ("write_file", {"path": str(allowed / "written.txt"), "content": "written-content"}),
        ("bash", {"command": f'{read_command} "../allowed/input.txt"'}),
        ("bash", {"command": shell_write}),
        ("read_file", {"path": str(outside / "secret.txt")}),
        ("write_file", {"path": str(outside / "denied.txt"), "content": "denied"}),
        ("bash", {"command": f'{read_command} "{outside / "secret.txt"}"'}),
        ("bash", {"command": denied_shell_write}),
    ])
    result = run("--task", "hello", "--permission-mode", "acceptEdits", "--add-dir", str(allowed), "--add-dir", str(second))
    assert result.returncode == 0, result.stderr
    outputs = [m for m in requests[-1]["messages"] if m["role"] == "tool"]
    assert len(outputs) == 9
    assert "allowed-content" in outputs[0]["content"]
    assert "second-content" in outputs[1]["content"]
    assert (allowed / "written.txt").read_text(encoding="utf-8") == "written-content"
    assert "allowed-content" in outputs[3]["content"]
    assert "shell-content" in (allowed / "shell.txt").read_text(encoding="utf-8")
    assert "outside-content" not in outputs[5]["content"]
    assert not (outside / "denied.txt").exists()
    assert "outside-content" not in outputs[7]["content"]
    assert not (outside / "shell-denied.txt").exists()
    for output in outputs[5:]:
        assert "denied" in output["content"].lower()


@pytest.mark.asyncio
async def test_quiet_stdio_failure_retains_bounded_stderr(tmp_path, capsys):
    from box_agent.tools.mcp_loader import MCPServerConnection, quiet_mcp_output
    script = tmp_path / "failure.py"
    script.write_text("import sys\nsys.stderr.write('x' * 9000 + '\\nstartup reason\\n')\nsys.exit(1)\n", encoding="utf-8")
    connection = MCPServerConnection("failed", command=sys.executable, args=[str(script)])
    with quiet_mcp_output():
        assert not await connection.connect()
    assert "startup reason" in connection.last_error
    assert len(connection.last_error) < 8400
    assert "startup reason" not in capsys.readouterr().err


@pytest.mark.asyncio
async def test_verbose_stdio_failure_forwards_stderr(tmp_path, monkeypatch):
    from box_agent.tools import mcp_loader
    from box_agent.tools.mcp_loader import MCPServerConnection
    original = mcp_loader.stdio_client
    options = []
    def observe(*args, **kwargs):
        options.append(kwargs)
        return original(*args, **kwargs)
    monkeypatch.setattr(mcp_loader, "stdio_client", observe)
    script = tmp_path / "failure.py"
    script.write_text("import sys\nsys.stderr.write('verbose reason')\nsys.exit(1)\n", encoding="utf-8")
    connection = MCPServerConnection("failed", command=sys.executable, args=[str(script)])
    assert not await connection.connect()
    assert options == [{}]
    assert "verbose reason" not in connection.last_error


@pytest.mark.asyncio
async def test_managed_http_stderr_obeys_quiet_mode(capsys):
    import asyncio
    from types import SimpleNamespace
    from box_agent.tools.mcp_loader import ManagedHttpServerProcess, quiet_mcp_output
    async def drain(quiet):
        stream = asyncio.StreamReader()
        stream.feed_data(b"Listening on fixture\n")
        stream.feed_eof()
        process = ManagedHttpServerProcess("fixture", "unused", [], None)
        process.process = SimpleNamespace(stderr=stream)
        if quiet:
            with quiet_mcp_output():
                await process._drain_stderr()
        else:
            await process._drain_stderr()
        assert process._listening.is_set()
    await drain(True)
    assert "Listening on fixture" not in capsys.readouterr().err
    await drain(False)
    assert "Listening on fixture" in capsys.readouterr().err
