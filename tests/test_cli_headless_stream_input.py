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

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(payload)
            if payload.get("stream"):
                data = {"id": "fixture", "object": "chat.completion.chunk", "created": 1,
                        "model": payload["model"], "choices": [{"index": 0,
                        "delta": {"content": "done"}, "finish_reason": "stop"}]}
                body = ("data: " + json.dumps(data) + "\n\ndata: [DONE]\n\n").encode()
                content_type = "text/event-stream"
            else:
                data = {"id": "fixture", "object": "chat.completion", "created": 1,
                        "model": payload["model"], "choices": [{"index": 0,
                        "message": {"role": "assistant", "content": "probe"}, "finish_reason": "stop"}],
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

    def run(input_text, *args):
        return subprocess.run([sys.executable, "-m", "box_agent.cli", "--config", str(config),
            "--workspace", str(workspace), "--no-sandbox", "--no-verify-api", *args],
            cwd=workspace, env=env, input=input_text, capture_output=True, text=True, encoding="utf-8", timeout=60)

    yield run, requests
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def user_line(content):
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}})


STREAM_ARGS = ("-p", "--input-format", "stream-json", "--output-format", "stream-json")


def test_two_turns_share_session_and_accept_content_formats(cli):
    run, requests = cli
    lines = [user_line("first input"), user_line([{"type": "text", "text": "second"},
                                                 {"type": "text", "text": "message"}])]
    result = run("\n".join(lines) + "\n", *STREAM_ARGS)
    assert result.returncode == 0, result.stderr
    output = [json.loads(line) for line in result.stdout.splitlines()]
    assert [item["type"] for item in output].count("system") == 1
    assert output[0]["subtype"] == "init"
    results = [item for item in output if item["type"] == "result"]
    assert len(results) == 2
    assert all(item["session_id"] == output[0]["session_id"] for item in results)
    assert len([item for item in output if item["type"] == "event"]) >= 2
    assert len(requests) == 2
    assert any("first input" in str(message.get("content")) for message in requests[1]["messages"])
    assert any("second\nmessage" in str(message.get("content")) for message in requests[1]["messages"])


@pytest.mark.parametrize("invalid", [
    "not json",
    json.dumps({"type": "assistant", "message": {"role": "user", "content": "wrong"}}),
    json.dumps({"type": "user", "message": {"role": "user"}}),
    user_line([{"type": "image", "source": "fixture"}]),
])
def test_invalid_line_stops_after_completed_turn(cli, invalid):
    run, requests = cli
    result = run("\n".join([user_line("first input"), invalid, user_line("never sent")]) + "\n", *STREAM_ARGS)
    assert result.returncode == 1
    output = [json.loads(line) for line in result.stdout.splitlines()]
    assert [item["type"] for item in output].count("result") == 1
    assert output[-1]["type"] == "error"
    assert len(requests) == 1


@pytest.mark.parametrize("data", ["", "\n  \n"])
def test_empty_stdin(cli, data):
    run, requests = cli
    result = run(data, *STREAM_ARGS)
    assert result.returncode == 1
    assert result.stderr.strip() == "--print needs a prompt or piped input"
    output = [json.loads(line) for line in result.stdout.splitlines()]
    assert [item["type"] for item in output] == ["system", "error", "result"]
    assert not requests


@pytest.mark.parametrize("args", [
    ("-p", "--input-format", "stream-json", "--output-format", "text"),
    ("--input-format", "stream-json", "--output-format", "stream-json"),
    ("-p", "prompt", "--input-format", "stream-json", "--output-format", "stream-json"),
])
def test_incompatible_arguments_fail_before_session(cli, args):
    run, requests = cli
    result = run(user_line("unused") + "\n", *args)
    assert result.returncode == 1
    assert len(result.stderr.splitlines()) == 1
    assert not result.stdout
    assert not requests
