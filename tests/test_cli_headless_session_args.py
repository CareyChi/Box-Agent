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

from box_agent.agent_profiles import AgentProfile, BUILTIN_PROFILES, apply_agent_profile, restore_current_policy
from box_agent.session_control import SessionService
from tests.test_agent_profiles_cli import session_at


@pytest.fixture
def cli(tmp_path):
    requests = []
    tool_calls = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(payload)
            if payload.get("stream"):
                if tool_calls:
                    message = {"tool_calls": [{"index": 0, "id": f"call-{len(requests)}", "type": "function",
                               "function": {"name": "read_file", "arguments": json.dumps({"path": "input.txt"})}}]}
                    finish = "tool_calls"
                else:
                    message, finish = {"content": "done"}, "stop"
                data = {"id": "fixture", "object": "chat.completion.chunk", "created": 1, "model": payload["model"],
                        "choices": [{"index": 0, "delta": message, "finish_reason": finish}]}
                body = ("data: " + json.dumps(data) + "\n\ndata: [DONE]\n\n").encode()
                content_type = "text/event-stream"
            else:
                data = {"id": "fixture", "object": "chat.completion", "created": 1, "model": payload["model"],
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": "probe"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}}
                body = json.dumps(data).encode()
                content_type = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "input.txt").write_text("fixture", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    config = home / "config.yaml"
    config.write_text(yaml.safe_dump({
        "provider": "openai", "api_key": "fixture-key", "api_base": f"http://127.0.0.1:{server.server_port}/v1",
        "model": "fixture-model", "context_window": 262144, "max_output_tokens": 2048,
        "retry": {"enabled": False},
        "agent": {"enable_memory": False, "enable_memory_extraction": False, "max_steps": 15, "tool_interface_version": 1},
        "tools": {"enable_mcp": False, "enable_skills": False, "enable_sub_agent": False,
                  "enable_bash": False, "enable_file_tools": True},
    }), encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "BOX_AGENT_HOME": str(home), "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
           "NO_COLOR": "1", "PYTHONPATH": str(root), "PYTHONUNBUFFERED": "1", "PROMPT_TOOLKIT_NO_CPR": "1"}
    for key in ("BOX_AGENT_MCP_CONFIG_PATH", "BOX_AGENT_USER_MCP_CONFIG_PATH", "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH", "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH"):
        env.pop(key, None)

    def run(*args):
        requests.clear()
        return subprocess.run([sys.executable, "-m", "box_agent.cli", "--config", str(config),
            "--workspace", str(workspace), "--no-sandbox", "--no-verify-api", *args],
            cwd=workspace, env=env, input="", capture_output=True, text=True, encoding="utf-8", timeout=60)

    yield run, requests, tool_calls, home
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_max_turns_limits_tool_loop(cli):
    run, requests, calls, _ = cli
    calls.append(True)
    result = run("-p", "Read input", "--max-turns", "1", "--output-format", "json")
    assert result.returncode == 1, result.stderr
    assert json.loads(result.stdout)["stop_reason"] == "max_steps"
    assert any(message["role"] == "tool" for request in requests for message in request["messages"])


@pytest.mark.parametrize("value", ["0", "abc", "-1"])
def test_invalid_max_turns(cli, value):
    run, requests, _, _ = cli
    result = run("-p", "hello", "--max-turns", value)
    assert result.returncode == 1
    assert len(result.stderr.splitlines()) == 1
    assert not requests


def test_appended_instructions_follow_profile_and_leave_system_unchanged(cli):
    run, requests, _, _ = cli
    baseline = run("-p", "hello", "--agent", "codex")
    assert baseline.returncode == 0, baseline.stderr
    original = requests[-1]["messages"]
    appended = run("-p", "hello", "--agent", "codex", "--append-system-prompt", "XYZ")
    assert appended.returncode == 0, appended.stderr
    changed = requests[-1]["messages"]
    assert [m for m in changed if m["role"] == "system"] == [m for m in original if m["role"] == "system"]
    profile = next(m["content"] for m in changed if "## Selected working profile" in str(m.get("content")))
    before = next(m["content"] for m in original if "## Selected working profile" in str(m.get("content")))
    assert profile == before + "\n\nXYZ"
    assert [m for m in changed if m.get("content") != profile] == [m for m in original if m.get("content") != before]


async def test_appended_instructions_survive_profile_switch_and_restore(tmp_path):
    session = session_at(tmp_path)
    session._profile_additional_instructions = "XYZ"
    await apply_agent_profile(session, AgentProfile("reader", instructions="Read first"))
    assert session.agent.messages[-1].content.endswith("Read first\n\nXYZ")
    await apply_agent_profile(session, BUILTIN_PROFILES["original"])
    assert session.agent.messages[-1].content.endswith("## Additional instructions\n\nXYZ")
    session.agent.clear_history()
    await restore_current_policy(session)
    assert session.agent.messages[-1].content.endswith("## Additional instructions\n\nXYZ")


@pytest.mark.parametrize("resume", [("--resume", "par"), ("--continue",)])
def test_resume_fork_preserves_source_and_history(cli, resume):
    run, requests, _, home = cli
    original = run("-p", "first history", "--session-id", "parent", "--output-format", "json")
    assert original.returncode == 0, original.stderr
    sessions = SessionService(home / "sessions")
    source = sessions.info("parent").path
    before = source.read_bytes()
    forked = run("-p", "second message", *resume, "--fork-session", "--output-format", "json")
    assert forked.returncode == 0, forked.stderr
    new_id = json.loads(forked.stdout)["session_id"]
    assert new_id != "parent"
    assert source.read_bytes() == before
    child = sessions.info(new_id).path
    assert "first history" in child.read_text(encoding="utf-8")
    assert any("first history" in str(m.get("content")) for m in requests[-1]["messages"])


def test_fork_requires_resume(cli):
    run, requests, _, _ = cli
    result = run("-p", "hello", "--fork-session")
    assert result.returncode == 1
    assert len(result.stderr.splitlines()) == 1
    assert not requests
