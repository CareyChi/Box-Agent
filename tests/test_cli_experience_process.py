from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml


@pytest.fixture
def terminal_process(tmp_path):
    requests = []
    behavior = {"tool_path": None, "plan": False, "tool": None}

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(payload)
            user = next((str(message.get("content", "")) for message in reversed(payload["messages"])
                         if message["role"] == "user"), "")
            if "server-error" in json.dumps(payload["messages"]):
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": {"message": "Fixture provider failure", "type": "server_error"}}).encode())
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            tool_name = "read_file" if behavior["tool_path"] else "plan_write" if behavior["plan"] else None
            tool_id = "permission-call" if behavior["tool_path"] else "plan-call"
            if behavior["tool"]:
                tool_name, tool_id = behavior["tool"]["name"], "fixture-call"
            if tool_name and not any(message.get("tool_call_id") == tool_id for message in payload["messages"]):
                arguments = ({"path": str(behavior["tool_path"])} if behavior["tool_path"] else {
                    "action": "set", "title": "Fixture plan", "steps": [{"title": "Inspect code"}],
                    "verification": ["Run the focused tests"],
                })
                if behavior["tool"]:
                    arguments = behavior["tool"]["arguments"]
                offered = {item["function"]["name"] for item in payload.get("tools", [])}
                if tool_name not in offered:
                    description = next(json.loads(message["content"]) for message in payload["messages"]
                                       if isinstance(message.get("content"), str)
                                       and message["content"].startswith('{"name": "' + tool_name + '"'))
                    tool_name, arguments = "call_tool", {
                        "tool_ref": description["tool_ref"], "arguments_json": json.dumps(arguments),
                    }
                initial = {"id": "fixture", "object": "chat.completion.chunk", "created": 1, "model": payload["model"],
                           "choices": [{"index": 0, "delta": {"content": "Preparing tool request\n"}, "finish_reason": None}]}
                self.wfile.write(("data: " + json.dumps(initial) + "\n\n").encode())
                self.wfile.flush()
                time.sleep(0.5)
                tool = {"id": "fixture", "object": "chat.completion.chunk", "created": 1, "model": payload["model"],
                        "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": tool_id,
                            "type": "function", "function": {"name": tool_name, "arguments": json.dumps(arguments)}}]}, "finish_reason": "tool_calls"}]}
                self.wfile.write(("data: " + json.dumps(tool) + "\n\ndata: [DONE]\n\n").encode())
                self.wfile.flush()
                return
            chunks = ["Hello ", "from fixture", "\n"]
            if "slow first" in user:
                chunks = ["Started slow turn\n"] + [hashlib.sha256(str(index).encode()).hexdigest() + "\n" for index in range(40)]
            try:
                for text in chunks:
                    value = {"id": "fixture", "object": "chat.completion.chunk", "created": 1,
                             "model": payload["model"], "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}
                    self.wfile.write(("data: " + json.dumps(value) + "\n\n").encode())
                    self.wfile.flush()
                    time.sleep(0.08)
                final = {"id": "fixture", "object": "chat.completion.chunk", "created": 1,
                         "model": payload["model"], "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 32, "completion_tokens": 5, "total_tokens": 37,
                                   "prompt_tokens_details": {"cached_tokens": 16}}}
                self.wfile.write(("data: " + json.dumps(final) + "\n\ndata: [DONE]\n\n").encode())
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = Path(__file__).resolve().parents[1]
    home = tmp_path / "state"
    home.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = home / "config.yaml"
    config.write_text(yaml.safe_dump({
        "provider": "openai", "api_key": "fixture-key",
        "api_base": f"http://127.0.0.1:{server.server_port}/v1", "model": "fixture-model",
        "context_window": 32768, "max_output_tokens": 2048,
        "retry": {"enabled": False},
        "agent": {"enable_memory": False, "enable_memory_extraction": False, "max_steps": 5},
        "tools": {"enable_mcp": False, "enable_skills": False, "enable_sub_agent": False,
                  "enable_bash": False, "enable_file_tools": False},
    }), encoding="utf-8")
    environment = {**os.environ, "BOX_AGENT_HOME": str(home), "HOME": str(tmp_path),
                   "USERPROFILE": str(tmp_path), "NO_COLOR": "1", "TERM": "xterm-256color",
                   "PYTHONPATH": str(root), "PYTHONUNBUFFERED": "1", "PROMPT_TOOLKIT_NO_CPR": "1"}
    base = [sys.executable, "-m", "box_agent.cli", "--config", str(config),
            "--workspace", str(workspace), "--no-verify-api", "--no-sandbox"]

    def run(*arguments, input=None, timeout=35):
        return subprocess.run([*base, *arguments], cwd=root, env=environment,
                              input=input, capture_output=True, text=True, timeout=timeout)

    yield {"run": run, "base": base, "env": environment, "cwd": root,
           "requests": requests, "workspace": workspace, "home": home,
           "behavior": behavior, "config": config}
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


@pytest.mark.parametrize("format", ["text", "json", "stream-json"])
def test_real_headless_stdout_and_default_agent(terminal_process, format):
    result = terminal_process["run"]("-p", "hello", "--output-format", format, input="")
    assert result.returncode == 0, result.stderr
    assert "\x1b" not in result.stdout
    if format == "text":
        assert result.stdout == "Hello from fixture\n"
    elif format == "json":
        payload = json.loads(result.stdout)
        assert payload["type"] == "result" and payload["exit_code"] == 0
        assert payload["final_content"].strip() == "Hello from fixture"
    else:
        lines = [json.loads(line) for line in result.stdout.splitlines()]
        assert lines[0]["type"] == "system" and lines[0]["agent"] == "hybrid"
        assert lines[-1]["type"] == "result" and lines[-1]["exit_code"] == 0
        assert any(line.get("event_type") == "ContentEvent" for line in lines)
    request = terminal_process["requests"][-1]
    assert any("Selected working profile" in str(message["content"]) for message in request["messages"])


def test_real_headless_original_and_piped_prompt(terminal_process):
    result = terminal_process["run"]("--agent", "original", "-p", "summarize", "--output-format", "json", input="piped material")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["final_content"].strip() == "Hello from fixture"
    request = terminal_process["requests"][-1]
    assert not any("Selected working profile" in str(message["content"]) for message in request["messages"])
    assert any("piped material\n\nsummarize" in str(message["content"]) for message in request["messages"])


def test_real_headless_provider_error_is_machine_readable(terminal_process):
    result = terminal_process["run"]("-p", "server-error", "--output-format", "stream-json", input="")
    assert result.returncode != 0
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    assert lines[0]["type"] == "system"
    assert lines[-1]["type"] == "result"
    assert lines[-1]["exit_code"] == result.returncode
    assert lines[-1]["status"] == "failed" or lines[-1]["status"] == "error"


def test_real_local_commands_need_no_api_credentials(terminal_process, tmp_path):
    env = {**terminal_process["env"], "BOX_AGENT_HOME": str(tmp_path / "empty-state")}
    for arguments in (("agents", "list"), ("settings", "show"), ("sessions", "list"),
                      ("plugins", "list"), ("skills", "list")):
        result = subprocess.run([sys.executable, "-m", "box_agent.cli", *arguments],
            cwd=terminal_process["workspace"], env=env, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr
        json.loads(result.stdout)
    assert terminal_process["requests"] == []


def test_real_default_agent_save_without_key_and_save_with_task(terminal_process, tmp_path):
    empty = tmp_path / "empty-state"
    environment = {**terminal_process["env"], "BOX_AGENT_HOME": str(empty)}
    result = subprocess.run([sys.executable, "-m", "box_agent.cli", "--default-agent", "codex"],
                            cwd=terminal_process["workspace"], env=environment,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert json.loads((empty / "config" / "cli-settings.json").read_text())["agent"] == "codex"
    assert terminal_process["requests"] == []
    result = terminal_process["run"]("--default-agent", "original", "-p", "hello", "--output-format", "json", input="")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["completed"]
    assert json.loads((terminal_process["home"] / "config" / "cli-settings.json").read_text())["agent"] == "original"
    assert not any("Selected working profile" in str(message["content"])
                   for message in terminal_process["requests"][-1]["messages"])


def test_real_plan_approval_stops_then_resumes_with_explicit_decision(terminal_process):
    terminal_process["behavior"]["plan"] = True
    planned = terminal_process["run"]("--permission-mode", "plan", "-p", "plan the change",
                                       "--output-format", "json", input="")
    assert planned.returncode == 2, planned.stderr
    payload = json.loads(planned.stdout)
    assert payload["task_status"] == "waiting_for_user" and not payload["completed"]
    assert len(terminal_process["requests"]) == 1
    resumed = terminal_process["run"]("--resume", payload["session_id"], "--approve-plan", "-p", "execute approved plan",
                                       "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    assert json.loads(resumed.stdout)["completed"]
    assert len(terminal_process["requests"]) == 2


def test_real_session_recycle_management_works_without_credentials(terminal_process):
    result = terminal_process["run"]("-p", "persistent session marker", "--output-format", "json", input="")
    assert result.returncode == 0, result.stderr
    session_id = json.loads(result.stdout)["session_id"]
    terminal_process["config"].unlink()

    def command(*args):
        result = subprocess.run([sys.executable, "-m", "box_agent.cli", "--workspace", str(terminal_process["workspace"]),
                                 "sessions", *args], cwd=terminal_process["cwd"], env=terminal_process["env"],
                                capture_output=True, text=True, timeout=20)
        return result

    deleted = command("delete", session_id)
    assert deleted.returncode == 0, deleted.stderr
    assert json.loads(command("exists", session_id).stdout)["exists_including_deleted"]
    assert not json.loads(command("exists", session_id).stdout)["exists"]
    assert json.loads(command("trash").stdout)[0]["session_id"] == session_id
    assert command("restore", session_id).returncode == 0
    assert json.loads(command("exists", session_id).stdout)["exists"]
    assert command("delete", session_id).returncode == 0
    assert command("purge", session_id).returncode == 2
    assert json.loads(command("exists", session_id).stdout)["exists_including_deleted"]
    assert command("purge", session_id, "--yes").returncode == 0
    assert not json.loads(command("exists", session_id).stdout)["exists_including_deleted"]
    assert len(terminal_process["requests"]) == 1


def test_real_resume_prefix_preserves_history_and_unknown_resume_fails(terminal_process):
    missing_latest = terminal_process["run"]("--continue", "-p", "never sent", "--output-format", "json", input="")
    assert missing_latest.returncode == 1
    assert "No saved session" in json.loads(missing_latest.stdout)["error"]
    initial = terminal_process["run"]("--session-id", "prefix-recovery-12345", "-p", "retain-original-marker",
                                       "--output-format", "json", input="")
    assert initial.returncode == 0, initial.stderr
    resumed = terminal_process["run"]("--resume", "prefix-recovery", "-p", "next marker", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    assert json.loads(resumed.stdout)["session_id"] == "prefix-recovery-12345"
    assert "retain-original-marker" in json.dumps(terminal_process["requests"][-1]["messages"])
    continued = terminal_process["run"]("--continue", "-p", "latest session marker", "--output-format", "json", input="")
    assert continued.returncode == 0, continued.stderr
    assert json.loads(continued.stdout)["session_id"] == "prefix-recovery-12345"
    missing = terminal_process["run"]("--resume", "missing", "-p", "never sent", "--output-format", "json", input="")
    assert missing.returncode == 1
    assert "Unknown session" in json.loads(missing.stdout)["error"]
    assert len(terminal_process["requests"]) == 3


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY exercises workspace switches; services are cross-platform")
def test_real_pty_workspace_switch_reloads_project_and_restores_old_session(terminal_process, tmp_path):
    import pexpect
    from box_agent.session_log import SessionLog

    config = yaml.safe_load(terminal_process["config"].read_text())
    config["tools"]["enable_file_tools"] = True
    terminal_process["config"].write_text(yaml.safe_dump(config))
    destination = tmp_path / "other project"
    (destination / ".box-agent").mkdir(parents=True)
    (destination / ".box-agent" / "settings.json").write_text('{"agent":"codex","auto_compact":false}')
    child = pexpect.spawn(terminal_process["base"][0], terminal_process["base"][1:] + ["--agent", "original"],
                         cwd=terminal_process["cwd"], env=terminal_process["env"],
                         encoding="utf-8", timeout=30, dimensions=(36, 120))
    try:
        child.expect(r"╰─ (cli-[0-9a-f]+)")
        original_id = child.match.group(1)
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        child.send("original-workspace-only-marker\r")
        child.expect("Hello from fixture")
        time.sleep(0.3)
        child.send(f'/workspace "{destination}"\r')
        child.expect("codex · fixture-model")
        child.expect(r"╰─ (cli-[0-9a-f]+)")
        new_id = child.match.group(1)
        assert new_id != original_id
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        released = SessionLog.open(terminal_process["home"] / "sessions", session_id=original_id,
                                   cwd=terminal_process["workspace"])
        released.close()
        terminal_process["behavior"]["tool"] = {
            "name": "write_file", "arguments": {"path": "cwd-marker.txt", "content": "new workspace tool binding"},
        }
        child.send("new-workspace-only-marker\r")
        child.expect("Hello from fixture")
        assert (destination / "cwd-marker.txt").read_text() == "new workspace tool binding"
        assert not (terminal_process["workspace"] / "cwd-marker.txt").exists()
        assert "original-workspace-only-marker" not in json.dumps(terminal_process["requests"][-1]["messages"])
        assert str(destination) in json.dumps(terminal_process["requests"][-1]["messages"])
        time.sleep(0.3)
        terminal_process["behavior"]["tool"] = None
        child.send(f"/resume {original_id}\r")
        child.expect("original · fixture-model")
        child.expect("╰─ " + original_id)
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        child.send("restore-old-session-marker\r")
        child.expect("Hello from fixture")
        restored = json.dumps(terminal_process["requests"][-1]["messages"])
        assert "original-workspace-only-marker" in restored and "new-workspace-only-marker" not in restored
        time.sleep(0.3)
        child.send("/exit\r")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)


@pytest.mark.parametrize("command", ["/pr", "/issue"])
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives draft commands; dispatch tests cover all platforms")
def test_real_pty_draft_workflows_execute_file_tool(terminal_process, command):
    import pexpect

    config = yaml.safe_load(terminal_process["config"].read_text())
    config["tools"]["enable_file_tools"] = True
    terminal_process["config"].write_text(yaml.safe_dump(config))
    draft = terminal_process["workspace"] / (command[1:] + "-draft.md")
    terminal_process["behavior"]["tool"] = {
        "name": "write_file", "arguments": {"path": str(draft), "content": "# Draft title\n\nVerified fixture evidence.\n"},
    }
    child = pexpect.spawn(terminal_process["base"][0], terminal_process["base"][1:] + ["--agent", "original"],
                         cwd=terminal_process["cwd"], env=terminal_process["env"],
                         encoding="utf-8", timeout=25, dimensions=(36, 120))
    try:
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        child.send(command + " describe the parser change\r")
        child.expect("Hello from fixture")
        assert draft.read_text() == "# Draft title\n\nVerified fixture evidence.\n"
        submitted = json.dumps(terminal_process["requests"][0]["messages"])
        assert "Save the completed draft as a Markdown file" in submitted
        assert "describe the parser change" in submitted
        time.sleep(0.3)
        child.send("/debug-tool-call\r")
        child.expect('"call_id": "fixture-call"')
        child.expect('"status": "success"')
        child.send("/exit\r")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives plugin lifecycle; service tests cover Windows")
def test_real_plugin_package_install_activate_disable_enable_uninstall(terminal_process, tmp_path):
    import pexpect

    package = tmp_path / "echo-plugin"
    package.mkdir()
    marker = tmp_path / "plugin-lifecycle.log"
    (package / "box-plugin.json").write_text(json.dumps({
        "manifestVersion": 1, "name": "example.echo", "version": "1.0.0", "entrypoint": "plugin.py:descriptors",
    }))
    (package / "plugin.py").write_text('''from pathlib import Path
import os
from box_agent.plugins.builtins import SessionInitializerPort
from box_agent.plugins.descriptors import PluginDescriptor, PluginScope
from box_agent.tools.base import Tool, ToolResult

class EchoTool(Tool):
    name = "fixture_echo"
    description = "Fixture plugin capability"
    parameters = {"type": "object", "properties": {}}
    async def execute(self):
        return ToolResult(success=True, content="Fixture plugin executed")

class Initializer:
    def __init__(self, context):
        self.resources = context.dependencies["session.resources"]
    async def prepare(self):
        self.resources.tools.append(EchoTool())
        self.record("opened")
    def record(self, text):
        with Path(os.environ["FIXTURE_PLUGIN_LOG"]).open("a") as handle:
            handle.write(text + "\\n")

def descriptors():
    print("Fixture descriptor validation diagnostic")
    return (PluginDescriptor("example.echo", "1.0.0", (SessionInitializerPort,),
        context_factory=Initializer, scope=PluginScope.SESSION,
        dependencies=("session.resources", "session.hooks"),
        disposer=lambda instance: instance.record("closed")),)
''')
    environment = {**terminal_process["env"], "FIXTURE_PLUGIN_LOG": str(marker)}
    install = subprocess.run([sys.executable, "-m", "box_agent.cli", "--workspace", str(terminal_process["workspace"]),
                              "plugins", "install", os.path.relpath(package, terminal_process["workspace"])], cwd=terminal_process["cwd"], env=environment,
                             capture_output=True, text=True, timeout=25)
    assert install.returncode == 0, install.stderr
    assert json.loads(install.stdout)["plugin"]["enabled"]
    assert terminal_process["requests"] == []
    child = pexpect.spawn(terminal_process["base"][0], terminal_process["base"][1:] + ["--agent", "original"],
                         cwd=terminal_process["cwd"], env=environment,
                         encoding="utf-8", timeout=30, dimensions=(36, 120))
    try:
        child.expect(r"╰─ (cli-[0-9a-f]+)")
        session_id = child.match.group(1)
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        assert marker.read_text().splitlines() == ["opened"]
        child.send("/tools\r")
        child.expect('"name": "fixture_echo"')
        child.send("/plugins disable example.echo\r")
        child.expect("╰─ " + session_id)
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        assert marker.read_text().splitlines() == ["opened", "closed"]
        child.send("/plugins enable example.echo\r")
        child.expect("╰─ " + session_id)
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        assert marker.read_text().splitlines() == ["opened", "closed", "opened"]
        child.send("/plugins uninstall example.echo\r")
        child.expect("╰─ " + session_id)
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        assert marker.read_text().splitlines() == ["opened", "closed", "opened", "closed"]
        child.send("/exit\r")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
        assert terminal_process["requests"] == []
    finally:
        if child.isalive():
            child.close(force=True)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY exercises installed Skill selection and session reopening")
def test_real_project_skill_install_select_uninstall_and_resume(terminal_process):
    import io
    import pexpect

    workspace = terminal_process["workspace"]
    source = workspace / "skill source"
    source.mkdir()
    (source / "SKILL.md").write_text(
        "---\nname: fixture-guide\ndescription: Fixture implementation guidance\n---\n"
        "FOLLOW_FIXTURE_SKILL_INSTRUCTIONS\n", encoding="utf-8")
    (source / "reference.txt").write_text("Skill companion resource", encoding="utf-8")
    installed = terminal_process["run"]("skills", "install", "skill source", "--scope", "project")
    assert installed.returncode == 0, installed.stderr
    installation = Path(json.loads(installed.stdout)["path"])
    assert (installation / "reference.txt").read_text() == "Skill companion resource"
    shown = terminal_process["run"]("skills", "show", "fixture-guide", "--scope", "project")
    assert shown.returncode == 0, shown.stderr
    assert "FOLLOW_FIXTURE_SKILL_INSTRUCTIONS" in json.loads(shown.stdout)["content"]
    assert terminal_process["requests"] == []
    config = yaml.safe_load(terminal_process["config"].read_text())
    config["tools"]["enable_skills"] = True
    terminal_process["config"].write_text(yaml.safe_dump(config))
    child = pexpect.spawn(terminal_process["base"][0], terminal_process["base"][1:] + ["--agent", "original"],
                         cwd=terminal_process["cwd"], env=terminal_process["env"],
                         encoding="utf-8", timeout=25, dimensions=(36, 120))
    transcript = io.StringIO()
    child.logfile_read = transcript
    try:
        child.expect(r"╰─ (cli-[0-9a-f]+)")
        session_id = child.match.group(1)
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        child.send("/skills use fixture-guide follow installed guidance\r")
        child.expect("Hello from fixture")
        assert "FOLLOW_FIXTURE_SKILL_INSTRUCTIONS" in json.dumps(terminal_process["requests"][-1]["messages"])
        child.send("/skills uninstall fixture-guide --scope project\r")
        child.expect("╰─ " + session_id)
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        assert not installation.exists()
        assert (source / "SKILL.md").is_file()
        child.send("continue-after-skill-removal\r")
        child.expect("Hello from fixture")
        messages = json.dumps(terminal_process["requests"][-1]["messages"])
        assert "continue-after-skill-removal" in messages
        assert "FOLLOW_FIXTURE_SKILL_INSTRUCTIONS" in messages
        child.send("/exit\r")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    except Exception:
        print("PTY transcript:\n" + re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", transcript.getvalue())[-18000:])
        raise
    finally:
        if child.isalive():
            child.close(force=True)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY fixture; pipe input tests cover Windows key bindings")
def test_real_pty_picker_stream_queue_and_escape(terminal_process):
    import pexpect

    child = pexpect.spawn(terminal_process["base"][0], terminal_process["base"][1:] + ["--agent", "original"],
                         cwd=terminal_process["cwd"], env=terminal_process["env"],
                         encoding="utf-8", timeout=25, dimensions=(36, 120))
    transcript = []

    class Capture:
        def write(self, text):
            transcript.append(text)

        def flush(self):
            pass

    child.logfile_read = Capture()
    def submit(text):
        child.send(text + "\r")

    try:
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        submit("/model")
        child.expect("Model")
        child.send("\x1b")
        time.sleep(0.7)
        submit("hello")
        child.expect("Hello from fixture")
        time.sleep(0.3)
        submit("slow first")
        child.expect("Started slow turn")
        submit("queued second")
        child.expect("Queued message 1")
        child.send("\x1b")
        child.expect("Hello from fixture")
        time.sleep(0.3)
        submit("/exit")
        child.expect("Session saved:")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
        assert len(terminal_process["requests"]) == 3
        assert "cancelled" in "".join(transcript)
    except Exception:
        print("PTY transcript:\n" + re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", "".join(transcript))[-16000:])
        raise
    finally:
        if child.isalive():
            child.close(force=True)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY fixture; native grant semantics covered on all platforms")
def test_real_pty_permission_picker_retains_busy_draft(terminal_process, tmp_path):
    import pexpect
    import io

    config = yaml.safe_load(terminal_process["config"].read_text())
    config["tools"]["enable_file_tools"] = True
    terminal_process["config"].write_text(yaml.safe_dump(config))
    outside = tmp_path / "outside.txt"
    outside.write_text("permission fixture content")
    terminal_process["behavior"]["tool_path"] = outside
    child = pexpect.spawn(terminal_process["base"][0], terminal_process["base"][1:] + ["--agent", "original"],
                         cwd=terminal_process["cwd"], env=terminal_process["env"],
                         encoding="utf-8", timeout=20, dimensions=(36, 120))
    transcript = io.StringIO()
    child.logfile_read = transcript
    try:
        child.expect("Ctrl\\+J newline")
        child.expect_exact("❯")
        child.send("read requested outside file\r")
        child.expect("Preparing tool request")
        child.send("unfinished draft")
        child.expect("Permission required")
        child.send("\x1b[A\x1b[A\r")
        child.expect("Hello from fixture")
        child.expect("unfinished draft")
        child.send("\x15/exit\r")
        child.expect("Session saved:")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
        tool_messages = [message for message in terminal_process["requests"][-1]["messages"] if message["role"] == "tool"]
        assert any("permission fixture content" in str(message["content"]) for message in tool_messages)
    except Exception:
        print("PTY transcript:\n" + re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", transcript.getvalue())[-18000:])
        raise
    finally:
        if child.isalive():
            child.close(force=True)
