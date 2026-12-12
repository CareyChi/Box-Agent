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
def encoding_cli(tmp_path):
    messages = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages.extend(message["content"] for message in payload["messages"] if message["role"] == "user")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if payload.get("stream") else "application/json")
            self.end_headers()
            if not payload.get("stream"):
                response = {"id": "fixture", "object": "chat.completion", "created": 1,
                            "model": payload["model"], "choices": [{"index": 0, "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "完成✅"}}],
                            "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}}
                self.wfile.write(json.dumps(response).encode())
                return
            for delta, finish in [({"content": "完成✅"}, None), ({}, "stop")]:
                chunk = {"id": "fixture", "object": "chat.completion.chunk", "created": 1,
                         "model": payload["model"], "choices": [{"index": 0, "delta": delta,
                         "finish_reason": finish}]}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "state"
    home.mkdir()
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "BOX_AGENT_HOME": str(home), "HOME": str(tmp_path),
           "USERPROFILE": str(tmp_path), "NO_COLOR": "1", "PYTHONPATH": str(root),
           "PYTHONIOENCODING": "gbk", "PYTHONUTF8": "0", "PYTHONUNBUFFERED": "1",
           "PROMPT_TOOLKIT_NO_CPR": "1", "BOX_AGENT_SESSION_TRACE_ENABLED": "1",
           "BOX_AGENT_SESSION_TRACE_DIR": str(home / "log" / "sessions")}

    def run(*args, input_bytes=None):
        return subprocess.run([sys.executable, "-m", "box_agent.cli", *args], cwd=workspace,
                              env=env, input=input_bytes, stdin=subprocess.DEVNULL if input_bytes is None else None, capture_output=True, timeout=45)

    def configure():
        config = home / "fixture.yaml"
        config.write_text(yaml.safe_dump({
            "provider": "openai", "api_key": "fixture-key",
            "api_base": f"http://127.0.0.1:{server.server_port}/v1", "model": "fixture-model",
            "context_window": 32768, "max_output_tokens": 2048, "retry": {"enabled": False},
            "agent": {"enable_memory": False, "enable_memory_extraction": False, "max_steps": 5},
            "tools": {"enable_mcp": False, "enable_skills": True, "enable_sub_agent": False,
                      "enable_bash": False, "enable_file_tools": False},
        }), encoding="utf-8")
        return ("--config", str(config), "--workspace", str(workspace), "--no-sandbox",
                "--session-id", "fixture-session")

    yield run, configure, messages, home
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_missing_config_uses_utf8_on_gbk_pipes(encoding_cli):
    run, _, _, _ = encoding_cli
    result = run("config", "--list")
    stdout = result.stdout.decode("utf-8")
    stderr = result.stderr.decode("utf-8")
    assert result.returncode == 1
    assert "❌" in stdout + stderr
    assert "No config.yaml found" in stdout + stderr
    assert "UnicodeEncodeError" not in stdout + stderr


def test_terminal_keeps_encoding_and_replaces_unencodable_characters(encoding_cli):
    # 在子进程中模拟 GBK 终端，不依赖测试进程的实际控制台。
    code = (
        "import io, sys; "
        "sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='gbk', errors='strict', write_through=True); "
        "sys.stdout.isatty = lambda: True; "
        "sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='gbk', errors='strict', write_through=True); "
        "sys.stderr.isatty = lambda: True; "
        "from box_agent.cli import main; "
        "sys.argv = ['box-agent', 'config', '--list']; sys.exit(main())"
    )
    # 直接启动 Python，避免 CLI 的参数解析截获 -c。
    root = Path(__file__).resolve().parents[1]
    home = encoding_cli[3]
    env = {**os.environ, "BOX_AGENT_HOME": str(home), "HOME": str(home.parent),
           "USERPROFILE": str(home.parent), "PYTHONPATH": str(root), "PYTHONIOENCODING": "gbk"}
    result = subprocess.run([sys.executable, "-c", code], cwd=home.parent / "workspace", env=env,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=45)
    assert result.returncode == 1
    output = (result.stdout + result.stderr).decode("gbk")
    assert "No config.yaml found" in output
    assert "?" in output
    assert "UnicodeEncodeError" not in output


def test_chinese_prompt_reaches_model_and_trace(encoding_cli):
    run, configure, messages, home = encoding_cli
    prompt = "计算10+24等于多少"
    result = run(*configure(), "-p", prompt)
    assert result.returncode == 0, result.stderr.decode("utf-8")
    assert result.stdout.decode("utf-8").strip() == "完成✅"
    assert prompt in messages
    trace = home / "log" / "sessions" / "fixture-session.jsonl"
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert [record["data"]["content"] for record in records if record["event"] == "turn.input"] == [prompt]


def test_verbose_redirected_stderr_keeps_unicode(encoding_cli):
    run, configure, _, _ = encoding_cli
    result = run(*configure(), "-p", "hello", "--verbose")
    assert result.returncode == 0, result.stderr.decode("utf-8")
    stderr = result.stderr.decode("utf-8")
    assert "✅" in stderr
    assert r"\u2705" not in stderr
    assert "UnicodeEncodeError" not in stderr


def test_utf8_piped_input(encoding_cli):
    run, configure, messages, _ = encoding_cli
    result = run(*configure(), "-p", input_bytes="中文输入".encode("utf-8"))
    assert result.returncode == 0, result.stderr.decode("utf-8")
    assert "中文输入" in messages


@pytest.mark.parametrize("stream", [False, True])
def test_invalid_utf8_piped_input(encoding_cli, stream):
    run, configure, _, _ = encoding_cli
    args = ("-p", "--input-format", "stream-json", "--output-format", "stream-json") if stream else ("-p",)
    result = run(*configure(), *args, input_bytes=b"\xff\n")
    assert result.returncode == 1
    assert len(result.stderr.decode("utf-8").splitlines()) == 1
