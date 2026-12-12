from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml


@pytest.fixture
def headless(tmp_path):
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
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "state"
    home.mkdir()
    config = home / "config.yaml"
    config.write_text(yaml.safe_dump({
        "provider": "openai", "api_key": "fixture-key",
        "api_base": f"http://127.0.0.1:{server.server_port}/v1", "model": "fixture-model",
        "context_window": 32768, "max_output_tokens": 2048, "retry": {"enabled": False},
        "agent": {"enable_memory": False, "enable_memory_extraction": False, "max_steps": 5},
        "tools": {"enable_mcp": False, "enable_skills": True, "enable_sub_agent": False,
                  "enable_bash": False, "enable_file_tools": False},
    }), encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "BOX_AGENT_HOME": str(home), "HOME": str(tmp_path),
           "USERPROFILE": str(tmp_path), "NO_COLOR": "1", "PYTHONPATH": str(root),
           "PYTHONUNBUFFERED": "1", "PROMPT_TOOLKIT_NO_CPR": "1"}

    def start(*args, stdin=subprocess.PIPE):
        return subprocess.Popen([sys.executable, "-m", "box_agent.cli", "--config", str(config),
            "--workspace", str(workspace), "--no-sandbox", "--session-id", "fixture-session", *args],
            cwd=workspace, env=env, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")

    yield start, messages
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def _result(process, messages, expected):
    stdout, stderr = process.communicate(timeout=30)
    assert process.returncode == 0, stderr
    assert stdout.strip() == "Fixture reply"
    assert expected in messages
    return stderr


@pytest.mark.parametrize("verbose", [False, True])
def test_open_stdin_without_data_times_out(headless, verbose):
    start, messages = headless
    started = time.monotonic()
    process = start("-p", "text", *(["--verbose"] if verbose else []))
    try:
        process.wait(timeout=20)
        elapsed = time.monotonic() - started
        stderr = _result(process, messages, "text")
        assert 3 <= elapsed < 20
        line = "No stdin data received within 3 seconds; continuing with TEXT."
        if verbose:
            assert stderr.splitlines().count(line) == 1
        else:
            assert stderr == ""
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdin and not process.stdin.closed:
            process.stdin.close()


def test_devnull_with_text(headless):
    start, messages = headless
    process = start("-p", "text", stdin=subprocess.DEVNULL)
    assert _result(process, messages, "text") == ""


def test_piped_data_precedes_text(headless):
    start, messages = headless
    process = start("-p", "text")
    process.stdin.write("pipe\n\n")
    process.stdin.close()
    process.stdin = None
    assert _result(process, messages, "pipe\n\ntext") == ""


def test_piped_data_without_text(headless):
    start, messages = headless
    process = start("-p")
    process.stdin.write("pipe input")
    process.stdin.close()
    process.stdin = None
    assert _result(process, messages, "pipe input") == ""


def test_first_chunk_then_read_to_eof(headless):
    start, messages = headless
    process = start("-p", "text")
    try:
        time.sleep(1.5)
        process.stdin.write("first ")
        process.stdin.flush()
        time.sleep(3.5)
        process.stdin.write("second")
        process.stdin.close()
        process.stdin = None
        assert _result(process, messages, "first second\n\ntext") == ""
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def test_open_pipe_over_limit_exits(headless):
    start, _ = headless
    process = start("-p")
    def write():
        try:
            for _ in range(257):
                process.stdin.write("x" * 65536)
                process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    try:
        process.wait(timeout=30)
        assert process.returncode == 1
        assert "16 MiB" in process.stderr.read()
    finally:
        if process.poll() is None:
            process.kill()
        writer.join(timeout=5)
        process.stdin.close()


def test_stringio_stdin(monkeypatch):
    import io
    from box_agent.cli import _read_print_stdin
    monkeypatch.setattr(sys, "stdin", io.StringIO("中文\r\ninput"))
    assert _read_print_stdin(False, False) == "中文\ninput"
