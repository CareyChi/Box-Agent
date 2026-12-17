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
    request_targets = []
    request_sessions = []
    behavior = {"tool_path": None, "plan": False, "tool": None}

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(payload)
            request_sessions.append(self.headers.get("X-RACCOON-Session-ID"))
            request_targets.append({"path": self.path, "authorization": self.headers.get("Authorization")})
            if self.headers.get("x-api-key"):
                request_targets[-1]["api_key"] = self.headers["x-api-key"]
            user = next((str(message.get("content", "")) for message in reversed(payload["messages"])
                         if message["role"] == "user"), "")
            if (behavior.get("probe_failure") or behavior.get("probe_failure_model") == payload.get("model")) and not payload.get("stream"):
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": {"message": "Fixture probe rejected", "type": "authentication_error"}}).encode())
                return
            if "server-error" in json.dumps(payload["messages"]):
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": {"message": "Fixture provider failure", "type": "server_error"}}).encode())
                return
            if self.path.endswith("/messages"):
                message = {"id": "fixture", "type": "message", "role": "assistant", "model": payload["model"],
                    "content": [{"type": "text", "text": "Hello from fixture\n"}], "stop_reason": "end_turn",
                    "stop_sequence": None, "usage": {"input_tokens": 32, "output_tokens": 5}}
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream" if payload.get("stream") else "application/json")
                self.end_headers()
                if not payload.get("stream"):
                    self.wfile.write(json.dumps(message).encode())
                    return
                events = [
                    {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}},
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": 0,
                     "delta": {"type": "text_delta", "text": "Hello from fixture\n"}},
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                     "usage": {"output_tokens": 5}},
                    {"type": "message_stop"},
                ]
                for event in events:
                    self.wfile.write(("event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n").encode())
                self.wfile.flush()
                return
            if not payload.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"id": "fixture", "object": "chat.completion", "created": 1,
                    "model": payload["model"], "choices": [{"index": 0, "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Fixture diagnostic reply"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 3, "total_tokens": 6}}).encode())
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            tool_name = "read_file" if behavior["tool_path"] else "plan_write" if behavior["plan"] else None
            tool_id = "permission-call" if behavior["tool_path"] else "plan-call"
            if behavior["tool"]:
                tool_name, tool_id = behavior["tool"]["name"], behavior["tool"].get("id", "fixture-call")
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
                gate = behavior.get("tool_gate")
                if gate is not None:
                    gate.wait(timeout=10)
                else:
                    time.sleep(0.5)
                tool = {"id": "fixture", "object": "chat.completion.chunk", "created": 1, "model": payload["model"],
                        "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": tool_id,
                            "type": "function", "function": {"name": tool_name, "arguments": json.dumps(arguments)}}]}, "finish_reason": "tool_calls"}]}
                self.wfile.write(("data: " + json.dumps(tool) + "\n\ndata: [DONE]\n\n").encode())
                self.wfile.flush()
                return
            # 全屏重绘可能重发旧回复；需要区分回合的用例按实际请求序号同步。
            suffix = f" #{len(requests)}" if behavior.get("number_replies") else ""
            chunks = ["Hello ", "from fixture" + suffix, "\n"]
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
    # 夹具启动交互 CLI：预置工作区信任记录，避开首次信任对话（ui.md §5.7）
    from box_agent.cli_trust import record_trust
    record_trust(home, workspace)

    def run(*arguments, input=None, timeout=35):
        return subprocess.run([*base, *arguments], cwd=root, env=environment,
                              input=input, capture_output=True, text=True, encoding="utf-8", timeout=timeout)

    yield {"run": run, "base": base, "env": environment, "cwd": root,
           "requests": requests, "request_targets": request_targets, "workspace": workspace, "home": home,
           "behavior": behavior, "config": config, "request_sessions": request_sessions}
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def _write_alternate_profile(case, *, revision="alternate", model="alternate-model", auth_file="", provider="openai"):
    path = case["home"] / "config" / "terminal-model-profiles.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    api_base = yaml.safe_load(case["config"].read_text())["api_base"].removesuffix("/v1")
    api_base += "/alternate-anthropic" if provider == "anthropic" else "/alternate/v1"
    path.write_text(json.dumps({"version": 1, "profiles": {revision: {
        "profileId": "fixture-alternate", "profileRevision": revision, "provider": provider,
        "apiBase": api_base, "apiKey": "synthetic-alternate-key", "authFile": str(auth_file),
        "defaultModel": model, "contextWindow": 64000, "maxTokens": 8000,
        "raccoonThinkingModels": {},
    }}}))


def _expect_panel_value(child, text):
    # 面板行在值之后是补白、光标移动或样式序列；要求值在此结束，避免前缀误匹配。
    child.expect(re.escape(text) + r"(?=[\s\x1b])")


def _read_status_panel(child, *fields, footer="? for shortcuts"):
    """打开 /status 面板，按显示顺序核对字段后用 Esc 关闭，返回面板中的会话 ID。"""
    child.send("/status\r")
    child.expect(r"Session ID: (cli-[0-9a-f]{32})")
    session_id = child.match.group(1)
    for field in fields:
        _expect_panel_value(child, field)
    child.expect_exact("Esc to close")
    child.send("\x1b")
    child.expect_exact(footer)
    return session_id


def _read_config_panel(child, *rows, footer="? for shortcuts"):
    """打开 /config 面板，按显示顺序核对设置项后用 Esc 关闭。"""
    child.send("/config\r")
    for row in rows:
        _expect_panel_value(child, row)
    child.expect_exact("Esc close")
    child.send("\x1b")
    child.expect_exact(footer)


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


def test_real_headless_todo_opt_in_and_resume(terminal_process):
    case = terminal_process
    settings = case["home"] / "settings.json"
    config = yaml.safe_load(case["config"].read_text())
    config["tools"]["enable_todo"] = True  # 旧版自动复制的模板不能让终端默认开启。
    case["config"].write_text(yaml.safe_dump(config))

    def check(enabled, *, first=False):
        result = case["run"]("--session-id" if first else "--resume", "todo-switch",
                             "-p", "hello", "--output-format", "json", input="")
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["session_id"] == "todo-switch"
        request = case["requests"][-1]
        system = [message for message in request["messages"] if message["role"] == "system"]
        assert ("todo_write" in json.dumps(system)) is enabled

    check(False, first=True)
    settings.write_text('{"enable_todo": true}', encoding="utf-8")
    check(True)
    settings.write_text('{"enable_todo": false}', encoding="utf-8")
    check(False)
    config["tools"]["enable_todo"] = False
    case["config"].write_text(yaml.safe_dump(config))
    settings.write_text('{"enable_todo": true}', encoding="utf-8")
    check(False)


def test_real_headless_enhanced_logging_and_testing_prompt_are_independent_on_resume(terminal_process):
    case = terminal_process
    prompts = []
    for index, (logging, reduced) in enumerate(((True, False), (False, False), (False, True), (True, False))):
        if index:
            (case["home"] / "settings.json").write_text(json.dumps({
                "enable_enhanced_logging": logging, "reduce_test_tasks": reduced,
            }), encoding="utf-8")
        result = case["run"]("--resume" if index else "--session-id", "logging-switch",
                             "-p", "hello", "--output-format", "json", input="")
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["session_id"] == "logging-switch"
        prompt = "".join(m["content"] for m in case["requests"][-1]["messages"] if m["role"] == "system")
        # Windows 恢复会话时已有的路径大小写归一化与这两个开关无关。
        workspace = str(case["workspace"])
        prompts.append(prompt.replace(workspace, os.path.normcase(workspace)))
        path, = (case["home"] / "sessions").glob("*/session.jsonl")
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        calls = [row["data"] for row in events if row["type"] == "usage/call"]
        assert len(calls) == (2 if index == 3 else 1)
        assert len([row for row in events if row["type"] == "assistant/message"]) == index + 1
    assert prompts[0] == prompts[1] == prompts[3]
    assert all(
        obsolete not in prompt
        for prompt in prompts
        for obsolete in ("Avoid repeatedly testing minor details", "Before delivery, combine the key acceptance checks")
    )
    marker = "Combine acceptance checks into the smallest set"
    assert marker not in prompts[0] and prompts[2].count(marker) == 1
    prefix, added, tail = prompts[2].partition(f"\n\n{marker}")
    directive, separator, suffix = tail.partition("\n\n")
    assert added and (prefix + separator + suffix).rstrip() == prompts[1].rstrip()
    assert "explicitly required by the user or project and any necessary safety checks" in directive
    assert "Reuse valid passing evidence when the relevant inputs and behavior are unchanged" in directive
    assert "identify the acceptance criterion it serves and the specific failure, missing necessary evidence" in directive
    assert "relevant change that warrants it" in directive
    assert "Limit the check to the affected behavior or evidence gap" in directive
    assert "Do not repeat CLI or browser checks, screenshots, file reads, or reviews" in directive
    assert "just for extra confidence, even in a different form" in directive
    assert "checks pass, proceed directly to delivery instead of looking for minor or cosmetic defects" in directive
    assert "or adding unrequested polish" in directive
    assert len({call["turn_id"] for call in calls}) == 2
    assert all(call["input_tokens"] == 32 and call["cached_input_tokens"] == 16
               and call["cache_creation_input_tokens"] is None and call["output_tokens"] == 5 for call in calls)


def test_real_headless_original_and_piped_prompt(terminal_process):
    result = terminal_process["run"]("--agent", "original", "-p", "summarize", "--output-format", "json", input="piped material")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["final_content"].strip() == "Hello from fixture"
    request = terminal_process["requests"][-1]
    assert not any("Selected working profile" in str(message["content"]) for message in request["messages"])
    assert any("piped material\n\nsummarize" in str(message["content"]) for message in request["messages"])


@pytest.mark.parametrize("adapter", ["modern", "legacy"])
def test_real_status_reports_package_version_and_preserves_context(terminal_process, adapter):
    from box_agent import __version__

    case = terminal_process
    driver = r'''
import asyncio
from pathlib import Path
import sys
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from box_agent import cli

class PlainOutput(DummyOutput):
    def write(self, data):
        sys.__stdout__.write(data)
        sys.__stdout__.flush()
    write_raw = write

workspace, config, adapter = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
commands = iter(('/status\r', '/context\r', '/version\r', '/exit\r'))
original_prompt = PromptSession.prompt_async

async def scripted_prompt(self, *args, **kwargs):
    pipe.send_text(next(commands))
    return await asyncio.wait_for(original_prompt(self, *args, **kwargs), 5)

PromptSession.prompt_async = scripted_prompt
options = {'agent': 'original', 'permission_mode': 'default', 'theme': 'plain'} if adapter == 'modern' else None
with create_pipe_input() as pipe:
    with create_app_session(input=pipe, output=PlainOutput()):
        status = asyncio.run(cli.run_agent(
            workspace, task=None, sandbox_mode=False, verify_api=False,
            session_id='status-consumer-' + adapter, config_file=config,
            cli_options=options, goal_autopilot_enabled=False,
        ))
assert status == 0
'''
    result = subprocess.run(
        [sys.executable, "-c", driver, str(case["workspace"]), str(case["config"]), adapter],
        cwd=case["cwd"], env=case["env"] | {"PYTHONUTF8": "1"},
        input="", capture_output=True, text=True, encoding="utf-8", timeout=25,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    reports = []
    decoder = json.JSONDecoder()
    for start in re.finditer(r'\{\s*"estimated_tokens"', result.stdout):
        report, _ = decoder.raw_decode(result.stdout[start.start():])
        reports.append(report)
    status, context = reports
    assert status["version"] == __version__
    assert status["session_id"] == "status-consumer-" + adapter
    assert Path(status["workspace"]) == case["workspace"]
    assert status["model"] == "fixture-model"
    assert status["settings"]["permission_mode"] == "default"
    assert isinstance(status["tools"], int)
    assert status["context_window"] == 32768
    assert status["input_limit"] > 0 and status["estimated_tokens"] >= 0
    assert status["usage"] is None
    assert "version" not in context
    assert {key: status[key] for key in context} == context
    assert f"Box Agent {__version__}" in result.stdout
    assert case["requests"] == []


@pytest.mark.parametrize(("adapter", "command"), [
    pytest.param("modern", "/clear", id="modern-clear"),
    pytest.param("modern", "/new", id="modern-new"),
    pytest.param("modern", "/clear_all", id="modern-clear_all"),
    pytest.param("legacy", "/clear", id="legacy-clear"),
    pytest.param("legacy", "/new", id="legacy-new"),
    pytest.param("legacy", "/clear_all", id="legacy-clear_all"),
])
def test_clear_preserves_selected_agent_policy_for_next_provider_request(terminal_process, adapter, command):
    from box_agent.agent_profiles import AgentProfile, AgentRegistry
    from box_agent.session_control import SessionService

    case = terminal_process
    # 仅给夹具内的回环地址启用私有部署关联头，外部服务不应收到这些字段。
    case["env"].update(RACCOON_PRIVATE_DEPLOYMENT="true", RACCOON_PRIVATE_OFFICE_URL=yaml.safe_load(
        case["config"].read_text(encoding="utf-8"))["api_base"])
    profile_marker = "SELECTED_AGENT_POLICY_CLEAR_5A"
    AgentRegistry(case["workspace"], home=case["home"]).save(AgentProfile(
        "clear-profile", instructions=profile_marker, execution_profile="standard"))
    (case["home"] / "settings.json").write_text(json.dumps({
        "agent": "original", "auto_compact": False, "theme": "plain",
    }), encoding="utf-8")
    driver = r'''
import asyncio
from pathlib import Path
import sys
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from box_agent import cli
from box_agent.cli_input import TerminalInput

active_terminal = None
original_terminal_init = TerminalInput.__init__

def track_terminal(self, *args, **kwargs):
    global active_terminal
    original_terminal_init(self, *args, **kwargs)
    active_terminal = self

TerminalInput.__init__ = track_terminal

class PlainOutput(DummyOutput):
    def write(self, data):
        sys.__stdout__.write(data)
        sys.__stdout__.flush()
    write_raw = write

workspace, config, adapter, clear = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
commands = iter(('/agent clear-profile\r', 'request-before-clear\r', clear + '\r',
                 'request-after-clear\r', '/exit\r'))
original_prompt = PromptSession.prompt_async

async def scripted_prompt(self, *args, **kwargs):
    while active_terminal is not None and active_terminal._busy:
        await asyncio.sleep(0.01)
    try:
        command = next(commands)
    except StopIteration:
        raise EOFError
    pipe.send_text(command)
    return await asyncio.wait_for(original_prompt(self, *args, **kwargs), 5)

PromptSession.prompt_async = scripted_prompt
options = {'agent': 'original', 'permission_mode': 'default', 'theme': 'plain',
           'auto_compact': False} if adapter == 'modern' else None
with create_pipe_input() as pipe:
    with create_app_session(input=pipe, output=PlainOutput()):
        status = asyncio.run(cli.run_agent(
            workspace, task=None, sandbox_mode=False, verify_api=False,
            session_id='clear-consumer-' + adapter + clear.replace('/', '-'),
            config_file=config, cli_options=options, goal_autopilot_enabled=False,
        ))
assert status == 0
'''
    result = subprocess.run(
        [sys.executable, "-c", driver, str(case["workspace"]), str(case["config"]), adapter, command],
        cwd=case["cwd"], env=case["env"] | {"PYTHONUTF8": "1"},
        input="", capture_output=True, text=True, encoding="utf-8", timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(case["requests"]) == 2
    before, after = [request["messages"] for request in case["requests"]]
    before_text, after_text = json.dumps(before), json.dumps(after)
    assert before_text.count(profile_marker) == 1
    assert "request-before-clear" in before_text and "request-after-clear" not in before_text
    assert "request-before-clear" not in after_text and "request-after-clear" in after_text
    assert after_text.count(profile_marker) == 1
    assert [message for message in after if message["role"] == "system"] == [
        message for message in before if message["role"] == "system"]
    original, current = case["request_sessions"]
    assert original == "clear-consumer-" + adapter + command.replace("/", "-")
    service = SessionService(case["home"] / "sessions")
    if command == "/clear_all":
        assert current == original
        assert [info.session_id for info in service.list(workspace=case["workspace"])] == [original]
    else:
        assert current != original and re.fullmatch("cli-[0-9a-f]{32}", current)
        assert service.info(original).title.startswith("request-before-clear")
        assert service.info(current).title.startswith("request-after-clear")
        assert service.latest(case["workspace"]) == current
        if adapter == "modern" and command == "/new":
            resumed = case["run"]("--resume", original, "-p", "return-to-original",
                                  "--output-format", "json", input="")
            assert resumed.returncode == 0, resumed.stderr
            assert case["request_sessions"][-1] == original
            restored = json.dumps(case["requests"][-1]["messages"])
            assert "request-before-clear" in restored and "request-after-clear" not in restored


def test_real_directory_resume_revalidates_grants_and_scopes_input(terminal_process, tmp_path):
    from box_agent.session_control import SessionService

    case = terminal_process
    config = yaml.safe_load(case["config"].read_text())
    config["tools"]["enable_file_tools"] = True
    case["config"].write_text(yaml.safe_dump(config))
    shared = tmp_path / "shared inputs"
    shared.mkdir()
    selected = shared / "input.txt"
    selected.write_text("known external input", encoding="utf-8")
    prompt = f'Inspect @"{selected}"'
    initial = case["run"]("--session-id", "directory-resume", "--agent", "original",
        "--permission-mode", "acceptEdits", "--add-dir", str(shared), "-p", prompt,
        "--output-format", "json", input="")
    assert initial.returncode == 0, initial.stderr
    assert json.loads(initial.stdout)["final_content"].strip() == "Hello from fixture"
    resumed = case["run"]("--resume", "directory-resume", "-p", prompt, "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    assert json.loads(resumed.stdout)["final_content"].strip() == "Hello from fixture"
    service = SessionService(case["home"] / "sessions")
    log = service.open("directory-resume", cwd=case["workspace"])
    try:
        assert service.metadata(log)["extra_allowed_directories"] == [str(shared)]
        assert len([event for event in log.events if event["type"] == "input/adopted"]) == 2
    finally:
        log.close()
    request_count = len(case["requests"])
    unrelated = case["run"]("--session-id", "other-directory-session", "--agent", "original",
        "-p", prompt, "--output-format", "json", input="")
    assert unrelated.returncode == 1
    assert len(case["requests"]) == request_count
    selected.unlink()
    shared.rmdir()
    removed = case["run"]("--resume", "directory-resume", "-p", "next turn", "--output-format", "json", input="")
    assert removed.returncode == 1 and "Invalid session directories" in removed.stderr
    assert len(case["requests"]) == request_count


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives commands; directory and clipboard services cover Windows separately")
def test_real_pty_directory_copy_diagnostics_and_todo_aliases(terminal_process, tmp_path):
    import pexpect

    case = terminal_process
    (case["home"] / "settings.json").write_text('{"enable_todo": true}', encoding="utf-8")
    config = yaml.safe_load(case["config"].read_text())
    config["tools"]["enable_file_tools"] = True
    case["config"].write_text(yaml.safe_dump(config))
    config_before = case["config"].read_bytes()
    shared = tmp_path / "shared directory"
    shared.mkdir()
    selected = shared / "input.txt"
    selected.write_text("external command input", encoding="utf-8")
    clipboard = tmp_path / "clipboard.txt"
    providers = tmp_path / "clipboard-provider"
    providers.mkdir()
    provider = providers / "wl-copy"
    provider.write_text(f"#!{sys.executable}\nimport pathlib, sys\npathlib.Path({str(clipboard)!r}).write_bytes(sys.stdin.buffer.read())\n",
                        encoding="utf-8")
    provider.chmod(0o755)
    environment = {**case["env"], "WAYLAND_DISPLAY": "fixture-wayland", "TMPDIR": str(tmp_path),
                   "PATH": str(providers) + os.pathsep + case["env"]["PATH"]}
    child = pexpect.spawn(case["base"][0], [*case["base"][1:], "--agent", "original",
        "--permission-mode", "acceptEdits", "--session-id", "directory-commands"],
        cwd=case["cwd"], env=environment, encoding="utf-8", timeout=30, dimensions=(70, 240))
    try:
        child.expect("Box Agent")
        child.expect_exact("accept edits")
        child.send("/copy\r")
        child.expect("No visible assistant response")
        assert not clipboard.exists()
        child.send(f'/adddir "{shared}"\r')
        child.expect_exact('"directories": [')
        child.expect_exact(str(shared))
        child.send("/terminal-setup\r")
        child.expect_exact('"changed": false')
        child.send("/todos add Verify directory command\r")
        child.expect_exact("Set todo list with 1 item.")
        assert not case["requests"]
        child.send(f'Inspect @"{selected}"\r')
        child.expect("Hello from fixture")
        child.send("/copy\r")
        child.expect_exact("Copied to clipboard (19 characters, 1 lines)")
        copy_path = tmp_path / "box-agent" / "response.md"
        child.expect_exact("Also written to " + str(copy_path))
        assert copy_path.read_bytes() == b"Hello from fixture\n"
        assert clipboard.read_text(encoding="utf-8") == "Hello from fixture\n"
        child.send("/session new\r")
        child.expect("Box Agent")
        # 换会话沿用当前权限模式；附加目录不继承（下面的 /add-dir 断言）。
        child.expect_exact("accept edits")
        child.send("/add-dir\r")
        child.expect_exact('"directories": []')
        child.send("/resume directory-commands\r")
        child.expect("Box Agent")
        child.expect_exact("accept edits")
        child.send("/add-dir\r")
        child.expect_exact('"directories": [')
        child.expect_exact(str(shared))
        child.send("/q\r")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)
    assert len(case["requests"]) == 1
    assert case["config"].read_bytes() == config_before


def test_real_headless_provider_error_is_machine_readable(terminal_process):
    result = terminal_process["run"]("-p", "server-error", "--output-format", "stream-json", input="")
    assert result.returncode != 0
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    assert lines[0]["type"] == "system"
    assert lines[-1]["type"] == "result"
    assert lines[-1]["exit_code"] == result.returncode
    assert lines[-1]["status"] == "failed" or lines[-1]["status"] == "error"


@pytest.mark.parametrize("model,explicit_model,provider", [
    ("fixture-model", False, "openai"), ("alternate-model", False, "openai"),
    ("alternate-model", True, "openai"), ("fixture-model", False, "anthropic"),
])
def test_real_standalone_profile_selects_its_model_and_provider_route(terminal_process, model, explicit_model, provider):
    case = terminal_process
    _write_alternate_profile(case, model=model, provider=provider)
    arguments = ["--agent", "original", "--model-profile", "alternate"]
    if explicit_model:
        arguments += ["--model", model]
    result = case["run"](*arguments, "-p", "selected-provider-route", "--output-format", "json", input="")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["completed"]
    assert case["requests"][-1]["model"] == model
    if provider == "anthropic":
        assert case["request_targets"][-1]["path"] == "/alternate-anthropic/v1/messages"
        assert case["request_targets"][-1]["api_key"] == "synthetic-alternate-key"
    else:
        assert case["request_targets"][-1] == {
            "path": "/alternate/v1/chat/completions", "authorization": "Bearer synthetic-alternate-key",
        }


@pytest.mark.parametrize("arguments", [
    ["--model-profile", "nonexistent-revision"],
    ["--model-profile", "alternate", "--model", "not-in-selected-profile"],
])
def test_real_invalid_profile_selection_fails_before_any_api_request(terminal_process, arguments):
    case = terminal_process
    _write_alternate_profile(case)
    base = [value for value in case["base"] if value != "--no-verify-api"]
    result = subprocess.run([*base, "--agent", "original", *arguments, "-p", "must-not-send",
        "--output-format", "json"], cwd=case["cwd"], env=case["env"], input="", capture_output=True, text=True, encoding="utf-8", timeout=25)
    assert result.returncode != 0
    assert json.loads(result.stdout)["status"] == "error"
    assert not case["requests"]


@pytest.mark.parametrize("rejection", ["revision", "profile-model", "permission", "probe"])
def test_real_rejected_startup_keeps_prior_agent_policy_and_metadata(terminal_process, rejection):
    from box_agent.agent_profiles import AgentProfile, AgentRegistry
    from box_agent.session_control import SessionService
    from tests.test_terminal_extensions import plugin_package

    case = terminal_process
    session_id = "startup-policy-transaction"
    marker = "REJECTED_STARTUP_POLICY_807f"

    def snapshot():
        service = SessionService(case["home"] / "sessions")
        log = service.open(session_id, cwd=case["workspace"])
        try:
            return (service.metadata(log), [message.model_dump(mode="json") for message in log.replay().messages],
                    list(log.events))
        finally:
            log.close()

    initial = case["run"]("--session-id", session_id, "--agent", "original", "--permission-mode", "full",
                          "-p", "successful-original-turn", "--output-format", "json", input="")
    assert initial.returncode == 0, initial.stderr
    before_metadata, before_messages, before_events = snapshot()
    AgentRegistry(case["workspace"], home=case["home"]).save(AgentProfile(
        "rejected-startup-agent", instructions=marker, execution_profile="deep"))
    arguments = ["--resume", session_id, "--agent", "rejected-startup-agent", "--execution-profile", "deep",
                 "--permission-mode", "default", "-p", "must-not-run-invalid-selection", "--output-format", "json"]
    if rejection == "revision":
        arguments += ["--model-profile", "does-not-exist-revision", "--default-agent", "codex"]
    elif rejection == "profile-model":
        _write_alternate_profile(case)
        arguments += ["--model", "gpt-4o", "--model-profile", "alternate"]
    elif rejection == "permission":
        package = plugin_package(case["workspace"] / "native-repl-plugin")
        code = (package / "plugin.py").read_text()
        code = code.replace("        self.resources.tools.append(EchoTool())", """        from box_agent.plugins.repl.runtime import ReplRuntime
        from box_agent.plugins.repl.tools import ReplTool
        self.repl = ReplRuntime(node="unused-native-repl-node", workspace=self.resources.context.workspace, sandboxed=False)
        self.resources.tools.extend([EchoTool(), ReplTool(self.repl, "browser")])""")
        code = code.replace("    async def close(self):", "    async def close(self):\n        await self.repl.close()")
        (package / "plugin.py").write_text(code)
        installed = case["run"]("plugins", "install", str(package), input="")
        assert installed.returncode == 0, installed.stderr
    else:
        case["behavior"]["probe_failure"] = True
    request_count = len(case["requests"])
    base = [value for value in case["base"] if value != "--no-verify-api"]
    rejected = subprocess.run([*base, *arguments], cwd=case["cwd"], env=case["env"], input="",
                              text=True, encoding="utf-8", capture_output=True, timeout=35)
    assert rejected.returncode == 1, rejected.stderr
    assert json.loads(rejected.stdout)["status"] == "error"
    after_metadata, after_messages, after_events = snapshot()
    assert after_metadata == before_metadata
    assert after_messages == before_messages
    assert after_events[:len(before_events)] == before_events
    assert all(event["type"] != "cli/metadata" for event in after_events[len(before_events):])
    assert marker not in json.dumps(after_messages)
    if rejection == "probe":
        assert len(case["requests"]) > request_count
        assert all(not request.get("stream") for request in case["requests"][request_count:])
        assert "Fixture probe rejected" in rejected.stderr
    else:
        assert len(case["requests"]) == request_count
    if rejection == "permission":
        assert "REPL sandbox is unavailable" in rejected.stderr
    if rejection == "revision":
        assert json.loads((case["home"] / "settings.json").read_text())["agent"] == "codex"
    case["behavior"]["probe_failure"] = False
    resumed = case["run"]("--resume", session_id, "-p", "ordinary-resume-after-error", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    restored = case["requests"][-1]["messages"]
    assert "successful-original-turn" in json.dumps(restored)
    assert marker not in json.dumps(restored)
    assert "Investigate the relevant dependencies" not in json.dumps(restored)
    assert snapshot()[0]["agent"] == "original"


def test_real_started_task_failure_retains_its_selected_agent_policy(terminal_process):
    from box_agent.agent_profiles import AgentProfile, AgentRegistry
    from box_agent.session_control import SessionService

    case = terminal_process
    marker = "STARTED_TASK_POLICY_807f"
    AgentRegistry(case["workspace"], home=case["home"]).save(AgentProfile(
        "started-task-agent", instructions=marker, execution_profile="deep"))
    result = case["run"]("--session-id", "started-task-failure", "--agent", "started-task-agent",
                         "-p", "server-error after starting the task", "--output-format", "json", input="")
    assert result.returncode == 1, result.stderr
    assert case["requests"] and marker in json.dumps(case["requests"][-1]["messages"])
    service = SessionService(case["home"] / "sessions")
    log = service.open("started-task-failure", cwd=case["workspace"])
    try:
        metadata = service.metadata(log)
        assert metadata["agent"] == "started-task-agent" and metadata["execution_profile"] == "deep"
        assert marker in json.dumps([message.model_dump(mode="json") for message in log.replay().messages])
    finally:
        log.close()


@pytest.mark.parametrize("target,yaml_model,effort", [
    ("gpt-4o", "fixture-model", None),
    ("gpt-5-mini", "fixture-model", "high"),
    ("gpt-4o", "gpt-4o", None),
])
def test_real_headless_model_switch_uses_the_target_middle_and_resumes(terminal_process, target, yaml_model, effort):
    case = terminal_process
    config = yaml.safe_load(case["config"].read_text())
    config["model"] = yaml_model
    case["config"].write_text(yaml.safe_dump(config))
    session_id = "headless-effort-selection"
    first = case["run"]("--session-id", session_id, "--agent", "original", "--model", "gpt-5", "--effort", "low",
                        "-p", "history-before-headless-model-switch", "--output-format", "json", input="")
    assert first.returncode == 0, first.stderr
    assert case["requests"][-1]["reasoning_effort"] == "low"
    if effort is None:
        fallback = case["run"]("--resume", session_id, "--model", target, "--effort", "high",
                               "-p", "invalid-explicit-effort", "--output-format", "json", input="")
        assert fallback.returncode == 0 and "Unsupported effort 'high'" in fallback.stderr
        assert "service default" in fallback.stderr and "reasoning_effort" not in case["requests"][-1]
    changed = case["run"]("--resume", session_id, "--model", target,
                          "-p", "after-headless-model-switch", "--output-format", "json", input="")
    assert changed.returncode == 0, changed.stderr
    resumed = case["run"]("--resume", session_id, "-p", "resume-changed-headless-model", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    for request in case["requests"][-2:]:
        assert request["model"] == target
        assert request.get("reasoning_effort") == effort
        assert "history-before-headless-model-switch" in json.dumps(request["messages"])


def test_real_headless_profile_switch_resets_inherited_effort_for_the_new_route(terminal_process):
    case = terminal_process
    auth = case["home"] / "synthetic-profile-auth.json"
    auth.write_text('{"access_token":"synthetic-profile-token"}')
    _write_alternate_profile(case, model="gpt-5", auth_file=auth)
    session_id = "headless-profile-effort"
    first = case["run"]("--session-id", session_id, "--agent", "original", "--model", "gpt-5", "--effort", "high",
                        "-p", "before-headless-profile-switch", "--output-format", "json", input="")
    assert first.returncode == 0, first.stderr
    selected = case["run"]("--resume", session_id, "--model-profile", "alternate",
                           "-p", "after-headless-profile-switch", "--output-format", "json", input="")
    assert selected.returncode == 0, selected.stderr
    resumed = case["run"]("--resume", session_id, "-p", "resume-headless-profile", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    for request, destination in zip(case["requests"][-2:], case["request_targets"][-2:]):
        assert request["model"] == "gpt-5" and "reasoning_effort" not in request
        assert destination["path"] == "/alternate/v1/chat/completions"
        assert "before-headless-profile-switch" in json.dumps(request["messages"])


@pytest.mark.parametrize("arguments", [[], ["--model", "gpt-4o"]])
def test_real_headless_unchanged_model_ignores_an_invalid_saved_effort(terminal_process, arguments):
    case = terminal_process
    config = yaml.safe_load(case["config"].read_text())
    config["model"] = "gpt-4o"
    case["config"].write_text(yaml.safe_dump(config))
    saved = case["run"]("settings", "set", "effort", "high", input="")
    assert saved.returncode == 0, saved.stderr
    started = case["run"]("--agent", "original", *arguments, "-p", "must-not-use-invalid-effort",
                          "--output-format", "json", input="")
    # 未传 --effort 时不尝试恢复无效偏好，也不警告调用方。
    assert started.returncode == 0, started.stderr
    assert "Effort 'high' is unavailable" not in started.stderr and "Unsupported effort" not in started.stderr
    assert len(case["requests"]) == 1
    assert "reasoning_effort" not in case["requests"][-1]
    assert json.loads((case["home"] / "settings.json").read_text(encoding="utf-8"))["effort"] == "high"


def test_real_local_commands_need_no_api_credentials(terminal_process, tmp_path):
    env = {**terminal_process["env"], "BOX_AGENT_HOME": str(tmp_path / "empty-state")}
    for arguments in (("agents", "list"), ("settings", "show"), ("sessions", "list"),
                      ("plugins", "list"), ("skills", "list")):
        result = subprocess.run([sys.executable, "-m", "box_agent.cli", *arguments],
            cwd=terminal_process["workspace"], env=env, capture_output=True, text=True, encoding="utf-8", timeout=20)
        assert result.returncode == 0, result.stderr
        json.loads(result.stdout)
    assert terminal_process["requests"] == []


def test_real_default_agent_save_without_key_and_save_with_task(terminal_process, tmp_path):
    empty = tmp_path / "empty-state"
    environment = {**terminal_process["env"], "BOX_AGENT_HOME": str(empty)}
    result = subprocess.run([sys.executable, "-m", "box_agent.cli", "--default-agent", "codex"],
                            cwd=terminal_process["workspace"], env=environment,
                            capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stderr
    assert json.loads((empty / "settings.json").read_text())["agent"] == "codex"
    assert terminal_process["requests"] == []
    result = terminal_process["run"]("--default-agent", "original", "-p", "hello", "--output-format", "json", input="")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["completed"]
    assert json.loads((terminal_process["home"] / "settings.json").read_text())["agent"] == "original"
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


def test_real_legacy_plan_approval_continues_native_plan_by_id(terminal_process):
    case = terminal_process
    case["behavior"]["plan"] = True
    driver = r'''
import asyncio
import json
from pathlib import Path
import sys
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from box_agent import cli

class PlainOutput(DummyOutput):
    def write(self, data):
        sys.__stdout__.write(data)
        sys.__stdout__.flush()
    write_raw = write

workspace, config = Path(sys.argv[1]), Path(sys.argv[2])
commands = iter(('/approve\r', '/plan on\r', 'Implement a fixture change and run relevant checks.\r',
                 '/approve\r', '/exit\r'))
original_prompt = PromptSession.prompt_async

async def scripted_prompt(self, *args, **kwargs):
    pipe.send_text(next(commands))
    return await asyncio.wait_for(original_prompt(self, *args, **kwargs), 5)

PromptSession.prompt_async = scripted_prompt
original_turn = cli._run_session_turn
observations = []

async def observe_turn(session, **kwargs):
    approval = getattr(session, '_terminal_plan_response', None)
    answer = await original_turn(session, **kwargs)
    observations.append({'stop_reason': session.agent.last_stop_reason,
        'pending': session.pending_plan_approval, 'require_plan': session.require_plan_approval,
        'incoming_approval': approval,
        'terminal_enabled': getattr(session, '_terminal_settings', None) is not None})
    return answer

cli._run_session_turn = observe_turn
with create_pipe_input() as pipe:
    with create_app_session(input=pipe, output=PlainOutput()):
        status = asyncio.run(cli.run_agent(workspace, sandbox_mode=False, verify_api=False,
            session_id='legacy-plan', config_file=config, cli_options=None, goal_autopilot_enabled=False))
print('PLAN_OBSERVATIONS=' + json.dumps(observations))
assert status == 0
'''
    result = subprocess.run(
        [sys.executable, "-c", driver, str(case["workspace"]), str(case["config"])],
        cwd=case["cwd"], env=case["env"] | {"PYTHONUTF8": "1"},
        input="", capture_output=True, text=True, encoding="utf-8", timeout=25,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    observations = json.loads(result.stdout.rsplit("PLAN_OBSERVATIONS=", 1)[1].strip())
    assert len(observations) == 2, result.stdout + result.stderr
    events = [json.loads(line) for path in (case["home"] / "sessions").glob("*/session.jsonl")
              for line in path.read_text(encoding="utf-8").splitlines()]
    snapshot = next(event["data"]["result"]["rawOutput"] for event in events
                    if event["type"] == "tool/result"
                    and event["data"]["result"].get("rawOutput", {}).get("type") == "plan_snapshot")
    assert snapshot["approval"]["required"] and snapshot["approval"]["state"] == "pending"
    pending = observations[0]["pending"]
    assert pending["plan_id"] == snapshot["plan"]["id"]
    assert pending["request_id"] == snapshot["approval"]["request_id"]
    assert observations[0]["terminal_enabled"] and observations[0]["require_plan"]
    assert observations[1]["incoming_approval"] == {
        "decision": "approved", "request_id": pending["request_id"],
        "plan_id": pending["plan_id"], "source": "terminal",
    }
    assert observations[1]["pending"] is None
    assert result.stdout.count("There is no pending plan approval") == 1
    assert len(case["requests"]) == 2


def test_real_session_recycle_management_works_without_credentials(terminal_process):
    result = terminal_process["run"]("-p", "persistent session marker", "--output-format", "json", input="")
    assert result.returncode == 0, result.stderr
    session_id = json.loads(result.stdout)["session_id"]
    terminal_process["config"].unlink()

    def command(*args):
        result = subprocess.run([sys.executable, "-m", "box_agent.cli", "--workspace", str(terminal_process["workspace"]),
                                 "sessions", *args], cwd=terminal_process["cwd"], env=terminal_process["env"],
                                capture_output=True, text=True, encoding="utf-8", timeout=20)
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


def test_real_purged_session_id_can_start_a_new_independent_history(terminal_process):
    case = terminal_process
    first = case["run"]("--session-id", "reusable-id", "-p", "old-history-before-purge", "--output-format", "json", input="")
    assert first.returncode == 0, first.stderr
    assert case["run"]("sessions", "delete", "reusable-id").returncode == 0
    retained = case["run"]("--session-id", "reusable-id", "-p", "do not overwrite the recycle copy", "--output-format", "json", input="")
    assert retained.returncode == 1 and "restore" in json.loads(retained.stdout)["error"]
    assert case["run"]("sessions", "purge", "reusable-id", "--yes").returncode == 0
    second = case["run"]("--session-id", "reusable-id", "-p", "new-history-after-purge", "--output-format", "json", input="")
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout)["session_id"] == "reusable-id"
    messages = json.dumps(case["requests"][-1]["messages"])
    assert "new-history-after-purge" in messages and "old-history-before-purge" not in messages


@pytest.mark.parametrize("explicit", [False, True])
def test_real_config_setup_and_doctor_keep_the_selected_file_isolated(terminal_process, explicit):
    case = terminal_process
    environment = {**case["env"], "NPM_CONFIG_OFFLINE": "true"}
    default = case["home"] / "config" / "config.yaml"
    default.parent.mkdir(parents=True)
    binding = default.with_name("terminal-config.yaml")
    template = yaml.safe_load(case["config"].read_text())
    default.write_text(yaml.safe_dump({**template, "model": "default-model"}))
    binding.write_text(yaml.safe_dump({**template, "model": "binding-model"}))
    selected = case["config"] if explicit else binding
    unchanged = {p: p.read_bytes() for p in (default, binding, case["config"]) if p != selected}

    def run(*args, input=""):
        base = case["base"] if explicit else [sys.executable, "-m", "box_agent.cli", "--workspace", str(case["workspace"])]
        return subprocess.run([*base, *args], cwd=case["cwd"], env=environment,
                              input=input, capture_output=True, text=True, encoding="utf-8", timeout=25)

    read = run("config", "--get", "model", "--json")
    assert read.returncode == 0, read.stderr
    assert json.loads(read.stdout)["value"] == ("fixture-model" if explicit else "binding-model")
    written = run("config", "--set", "model", "selected-update", "--json")
    assert written.returncode == 0, written.stderr
    assert Path(json.loads(written.stdout)["config_file"]) == selected
    setup = run("setup", input="3\n" + template["api_base"] + "\nwizard-selection\nfixture-key\n")
    assert setup.returncode == 0, setup.stderr
    assert yaml.safe_load(selected.read_text())["model"] == "wizard-selection"
    diagnosed = run("doctor", "--json")
    checks = json.loads(diagnosed.stdout)["checks"]
    assert Path(checks["config"]["config_file"]) == selected
    assert checks["api"].get("model") == "wizard-selection", checks["api"]
    assert case["requests"][-1]["model"] == "wizard-selection"
    for path, content in unchanged.items():
        assert path.read_bytes() == content


@pytest.mark.parametrize("selection", ["explicit", "default", "office"])
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives interactive provider setup")
def test_real_interactive_setup_reopens_its_actual_saved_configuration(terminal_process, selection):
    import pexpect
    from box_agent.cli_trust import record_trust
    from box_agent.terminal_auth import RACCOON_API_BASE

    case = terminal_process
    template = yaml.safe_load(case["config"].read_text())
    arguments = list(case["base"][1:])
    environment = dict(case["env"])
    selected = case["config"]
    untouched = {}
    if selection == "explicit":
        sibling = selected.with_name("terminal-config.yaml")
        sibling.write_text(yaml.safe_dump({**template, "model": "unselected-binding-model"}))
        untouched[sibling] = sibling.read_bytes()
    elif selection == "default":
        selected = case["home"] / "config" / "config.yaml"
        selected.parent.mkdir(parents=True)
        selected.write_text(yaml.safe_dump(template))
        index = arguments.index("--config")
        del arguments[index:index + 2]
    else:
        office_home = Path(environment["USERPROFILE"]) / ".office-raccoon" / "agent"
        selected = office_home / "config" / "config.yaml"
        selected.parent.mkdir(parents=True)
        auth = selected.with_name("auth.json")
        auth.write_text('{"access_token":"synthetic-office-token"}')
        selected.write_text(yaml.safe_dump({**template, "api_base": RACCOON_API_BASE,
            "api_key": "box-agent-auth-json", "auth_file": str(auth), "model": "office-source-model"}))
        untouched = {path: path.read_bytes() for path in (auth, selected)}
        environment["BOX_AGENT_HOME"] = str(office_home)
        record_trust(office_home, case["workspace"])
        arguments[arguments.index("--config") + 1] = str(selected)
    child = pexpect.spawn(case["base"][0], [*arguments, "--agent", "original"],
        cwd=case["cwd"], env=environment, encoding="utf-8", timeout=25, dimensions=(44, 160))
    attachment = case["workspace"] / "setup-pending-reference.txt"
    attachment.write_text("Evidence retained across the selected configuration change")
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        session_id = _read_status_panel(child)
        child.send("/attach " + attachment.name + "\r")
        child.expect_exact('"' + attachment.name + '"')
        child.expect_exact("? for shortcuts")
        if selection == "office":
            child.send("/setup\r")
            child.expect_exact("Enter choice [1] (1/2/3):")
            child.send("1\r")
            child.expect("已绑定本机小浣熊登录信息")
            child.expect("Box Agent")
            child.expect_exact("? for shortcuts")
            assert _read_status_panel(child, "Agent: original", "Model: office-source-model") == session_id
            selected = selected.with_name("terminal-config.yaml")
            assert selected.is_file() and not case["requests"]
        child.send("/setup\r")
        child.expect_exact("Enter choice [1] (1/2/3):")
        child.send("3\r")
        child.expect_exact("API Base URL [https://api.openai.com/v1]:")
        child.send(template["api_base"] + "\r")
        child.expect_exact("Model [gpt-4o]:")
        child.send("chosen-wizard-model\r")
        child.expect_exact("API Key:")
        child.send("synthetic-local-provider-key\r")
        child.expect("Configuration saved to:")
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        assert _read_status_panel(child, "Agent: original", "Model: chosen-wizard-model") == session_id
        child.send("after-interactive-setup-marker\r")
        child.expect("Hello from fixture")
        child.send("/exit\r")
        child.expect_exact(f"Resume this session with: box-agent --resume {session_id}")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)
    assert yaml.safe_load(selected.read_text())["model"] == "chosen-wizard-model"
    assert case["requests"][-1]["model"] == "chosen-wizard-model"
    assert "after-interactive-setup-marker" in json.dumps(case["requests"][-1]["messages"])
    assert attachment.name in json.dumps(case["requests"][-1]["messages"])
    assert all(path.read_bytes() == content for path, content in untouched.items())


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives local command errors")
def test_real_tasks_set_missing_json_keeps_the_session_usable(terminal_process):
    import pexpect
    case = terminal_process
    child = pexpect.spawn(case["base"][0], [*case["base"][1:], "--agent", "original"],
        cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=20, dimensions=(40, 160))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send("/tasks set\r")
        child.expect("Usage: /tasks")
        assert not case["requests"]
        child.send("task-after-missing-todo-json\r")
        child.expect("Hello from fixture")
        child.send("/exit\r")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)
    assert len(case["requests"]) == 1
    assert "task-after-missing-todo-json" in json.dumps(case["requests"][-1]["messages"])


@pytest.mark.parametrize("command", ["/clear", "/new", "/clear_all"])
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives clear and resume")
def test_real_clear_preserves_selected_agent_and_execution_in_following_requests(terminal_process, command):
    import pexpect
    from box_agent.agent_profiles import AgentProfile, AgentRegistry

    case = terminal_process
    profile_marker = "PRESERVED_CLEAR_PROFILE_43cb"
    execution_marker = "Investigate the relevant dependencies, alternatives and failure cases"
    AgentRegistry(case["workspace"], home=case["home"]).save(AgentProfile(
        "clear-profile", instructions=profile_marker, execution_profile="deep"))
    child = pexpect.spawn(case["base"][0], [*case["base"][1:], "--agent", "clear-profile"],
        cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=25, dimensions=(44, 160))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        original_id = _read_status_panel(child, "Agent: clear-profile")
        child.send("discarded-user-turn-before-clear\r")
        child.expect("Hello from fixture")
        # 流式回复先于轮次结束；此时提交命令会回显排队项，不能当成新会话已就绪。
        child.expect(r"· done \d\d:\d\d")
        before = case["requests"][-1]["messages"]
        assert profile_marker in json.dumps(before) and execution_marker in json.dumps(before)
        child.send(command + "\r")
        if command == "/clear_all":
            child.expect(r"Cleared [0-9]+ conversation messages")
        else:
            child.expect_exact("Box Agent")
            child.expect_exact(f"❯ {command}")
            child.expect_exact("? for shortcuts")
        current_id = _read_status_panel(child, "Agent: clear-profile")
        if command == "/clear_all":
            assert current_id == original_id
        else:
            assert current_id != original_id
        _read_config_panel(child, "agent  ◂ clear-profile ▸", "execution_profile  ◂ deep ▸")
        case["behavior"]["number_replies"] = True
        child.send("new-user-turn-after-clear\r")
        child.expect_exact("Hello from fixture #2")
        child.expect(r"· done \d\d:\d\d")
        assert len(case["requests"]) == 2
        after = case["requests"][-1]["messages"]
        assert "new-user-turn-after-clear" in json.dumps(after)
        assert profile_marker in json.dumps(after) and execution_marker in json.dumps(after)
        assert "discarded-user-turn-before-clear" not in json.dumps(after)
        assert [m for m in after if m["role"] == "system"] == [m for m in before if m["role"] == "system"]
        child.send("/exit\r")
        child.expect(r"Resume this session with: box-agent --resume (cli-[0-9a-f]+)")
        session_id = child.match.group(1)
        assert session_id == current_id
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)
    resumed = case["run"]("--resume", session_id, "-p", "continue-after-clear-resume", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    restored = case["requests"][-1]["messages"]
    assert profile_marker in json.dumps(restored) and execution_marker in json.dumps(restored)
    assert "discarded-user-turn-before-clear" not in json.dumps(restored)
    assert [m for m in restored if m["role"] == "system"] == [m for m in before if m["role"] == "system"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives composite Agent selection")
def test_real_composite_agent_switch_and_resume_keep_the_selected_binding(terminal_process):
    import pexpect
    from box_agent.agent_profiles import AgentProfile, AgentRegistry

    case = terminal_process
    marker = "VALID_COMPOSITE_AGENT_43a1"
    AgentRegistry(case["workspace"], home=case["home"]).save(AgentProfile(
        "combined-valid", instructions=marker, model="gpt-4o", permission_mode="full", execution_profile="deep"))
    child = pexpect.spawn(case["base"][0], [*case["base"][1:], "--agent", "original", "--model", "gpt-5", "--effort", "high"],
        cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=25, dimensions=(44, 160))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send("before-composite-agent-switch\r")
        child.expect("Hello from fixture")
        child.send("/settings set agent combined-valid\r")
        child.expect("Saved ")
        _read_status_panel(child, "Agent: combined-valid", "Model: gpt-4o", "Effort: default",
                           "Permission mode: full", footer="bypass permissions")
        _read_config_panel(child, "execution_profile  ◂ deep ▸", footer="bypass permissions")
        child.send("after-composite-agent-switch\r")
        child.expect("Hello from fixture")
        child.send("/exit\r")
        child.expect(r"Resume this session with: box-agent --resume (cli-[0-9a-f]+)")
        session_id = child.match.group(1)
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)
    resumed = case["run"]("--resume", session_id, "-p", "resume-composite-agent", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    for request in case["requests"][-2:]:
        assert request["model"] == "gpt-4o" and "reasoning_effort" not in request
        assert marker in json.dumps(request["messages"])
        assert "Investigate the relevant dependencies" in json.dumps(request["messages"])
        assert "before-composite-agent-switch" in json.dumps(request["messages"])


def test_real_home_workspace_accepts_user_full_without_double_loading(terminal_process, tmp_path):
    case = terminal_process
    home = tmp_path / ".box-agent"
    home.mkdir()
    user = home / "settings.json"
    user.write_text('{"permission_mode":"full"}', encoding="utf-8")
    env = dict(case["env"])
    env.pop("BOX_AGENT_HOME")
    result = subprocess.run(
        [sys.executable, "-m", "box_agent.cli", "--config", str(case["config"]),
         "--no-verify-api", "--no-sandbox", "-p", "home-start", "--output-format", "json"],
        cwd=tmp_path, env=env, input="", capture_output=True, text=True, encoding="utf-8", timeout=35,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["completed"]
    assert len(case["requests"]) == 1
    log, = (home / "sessions").glob("*/session.jsonl")
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert any(event.get("type") == "cli/metadata" and event["data"].get("permission_mode") == "full"
               for event in events)
    assert json.loads(user.read_text(encoding="utf-8")) == {"permission_mode": "full"}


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


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives rejected commands; native persistence checks run on all platforms")
def test_real_invalid_commands_and_rejected_permission_save_keep_terminal_usable(terminal_process):
    import pexpect
    case = terminal_process
    child = pexpect.spawn(case["base"][0], case["base"][1:] + ["--agent", "original"],
                         cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=20, dimensions=(40, 160))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send("/queue remove 1\r")
        child.expect("Queue position")
        child.send("/settings set unknown true\r")
        child.expect("Unknown terminal settings: unknown")
        child.send("/settings set permission_mode full --project\r")
        child.expect("Full access can only be saved in user settings")
        _read_status_panel(child, "Permission mode: default")
        assert not (case["workspace"] / ".box-agent" / "settings.json").exists()
        blocked = case["home"] / "settings.json"
        blocked.mkdir(parents=True)
        child.send("/permissions default full\r")
        child.expect("Expected a regular file")
        assert blocked.is_dir()
        blocked.rmdir()
        _read_status_panel(child, "Permission mode: default")
        child.send("still-usable-after-command-errors\r")
        child.expect("Hello from fixture")
        child.send("/exit\r")
        child.expect(r"Resume this session with: box-agent --resume (cli-[0-9a-f]+)")
        session_id = child.match.group(1)
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)
    resumed = case["run"]("--resume", session_id, "-p", "verify permissions after resume", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    assert json.loads(resumed.stdout)["completed"]
    logs = list((case["home"] / "sessions").glob("*/session.jsonl"))
    terminal_metadata = [json.loads(line)["data"] for line in logs[0].read_text().splitlines()[1:]
                         if json.loads(line).get("type") == "cli/metadata"]
    assert terminal_metadata and all(item.get("permission_mode") != "full" for item in terminal_metadata)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives active-turn queue errors")
def test_real_invalid_queue_position_does_not_cancel_an_active_turn(terminal_process):
    import pexpect
    case = terminal_process
    child = pexpect.spawn(case["base"][0], case["base"][1:] + ["--agent", "original"],
                         cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=20, dimensions=(40, 160))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send("warm up the session\r")
        child.expect("Hello from fixture")
        child.send("slow first\r")
        child.expect("Started slow turn")
        child.send("/queue remove 1\r")
        child.expect("Queue position")
        child.send("queued-after-validation-error\r")
        child.expect_exact("❯ queued-after-validation-error")
        child.expect_exact("Queued · ctrl+x ctrl+s to send now")
        child.expect("Hello from fixture")
        child.send("/exit\r")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
        assert len(case["requests"]) == 3
        assert "queued-after-validation-error" in json.dumps(case["requests"][-1]["messages"])
    finally:
        if child.isalive():
            child.close(force=True)


@pytest.mark.parametrize("scope,lower,expected", [
    ("local", "project", "project-model"),
    ("user", "project", "project-model"),
    ("project", "user", "user-model"),
    ("user", "profile", "profile-model"),
    ("user", "yaml", "fixture-model"),
    ("user", "yaml_with_supported_effort", "fixture-model"),
    ("user", "yaml_with_old_effort", "gpt-4o"),
])
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives null reset and same-ID reopening")
def test_real_null_model_reset_reapplies_inherited_defaults_and_keeps_history(terminal_process, scope, lower, expected):
    import pexpect
    from box_agent.agent_profiles import AgentProfile, AgentRegistry
    case = terminal_process
    user = case["home"] / "settings.json"
    user.parent.mkdir(parents=True, exist_ok=True)
    if lower == "yaml_with_old_effort":
        user.write_text('{"effort":"high"}')
        config = yaml.safe_load(case["config"].read_text())
        config["model"] = "gpt-4o"
        case["config"].write_text(yaml.safe_dump(config))
    elif lower not in {"yaml", "yaml_with_supported_effort"}:
        user.write_text('{"model":"user-model"}')
    if lower in {"project", "user"}:
        project = case["workspace"] / ".box-agent" / "settings.json"
        project.parent.mkdir(parents=True)
        project.write_text('{"model":"project-model"}')
    agent = "original"
    if lower == "profile":
        agent = "model-default"
        AgentRegistry(case["workspace"], home=case["home"]).save(
            AgentProfile(agent, instructions="Preserve the task history", model="profile-model"))
    has_effort = lower in {"yaml_with_supported_effort", "yaml_with_old_effort"}
    initial_model = "gpt-5" if has_effort else "temporary-model"
    arguments = ["--agent", agent, "--model", initial_model] + (["--effort", "high"] if has_effort else [])
    child = pexpect.spawn(case["base"][0], case["base"][1:] + arguments,
                         cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=25, dimensions=(40, 240))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        session_id = _read_status_panel(child)
        child.send("history-before-null-model\r")
        child.expect("Hello from fixture")
        child.send("/settings set model null" + (f" --{scope}" if scope != "user" else "") + "\r")
        child.expect("Box Agent")
        child.expect("reopening the session with inherited model settings")
        child.expect_exact("? for shortcuts")
        assert _read_status_panel(child, f"Agent: {agent}", f"Model: {expected}") == session_id
        child.send("continue-after-null-model\r")
        child.expect("Hello from fixture")
        request = case["requests"][-1]
        assert request["model"] == expected
        assert "history-before-null-model" in json.dumps(request["messages"])
        if lower == "yaml_with_old_effort":
            assert "reasoning_effort" not in request
        elif lower == "yaml_with_supported_effort":
            assert request["reasoning_effort"] == "high"
        child.send("/exit\r")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)
    if has_effort:
        resumed = case["run"]("--resume", session_id, "-p", "after-reset-resume", "--output-format", "json", input="")
        assert resumed.returncode == 0, resumed.stderr
        assert case["requests"][-1]["model"] == expected
        if lower == "yaml_with_supported_effort":
            assert case["requests"][-1]["reasoning_effort"] == "high"
        else:
            assert "reasoning_effort" not in case["requests"][-1]
        assert "history-before-null-model" in json.dumps(case["requests"][-1]["messages"])
    if lower == "yaml_with_old_effort":
        explicit = case["run"]("--resume", session_id, "--effort", "high", "-p", "fallback-invalid-effort",
                               "--output-format", "json", input="")
        assert explicit.returncode == 0
        assert "Unsupported effort 'high'" in explicit.stderr and "reasoning_effort" not in case["requests"][-1]


def test_real_pending_model_reset_survives_failed_startup_before_activation(terminal_process):
    from box_agent.session_control import SessionService

    case = terminal_process
    config = yaml.safe_load(case["config"].read_text())
    config["model"] = "gpt-4o"
    case["config"].write_text(yaml.safe_dump(config))
    session_id = "pending-model-reset"
    first = case["run"]("--session-id", session_id, "--agent", "original", "--model", "gpt-5",
                        "--effort", "high", "-p", "history-before-pending-reset", "--output-format", "json", input="")
    assert first.returncode == 0, first.stderr
    service = SessionService(case["home"] / "sessions")
    log = service.open(session_id)
    try:
        service.record_metadata(log, {"model": None, "model_profile_revision": None,
                                      "effort": "high", "model_reset_pending": True})
    finally:
        log.close()
    refused = case["run"]("--resume", session_id, "--model-profile", "missing", "-p", "invalid-explicit-profile",
                          "--output-format", "json", input="")
    assert refused.returncode != 0 and "profile" in refused.stderr
    assert len(case["requests"]) == 1
    log = service.open(session_id)
    try:
        assert service.metadata(log)["model_reset_pending"] is True
    finally:
        log.close()
    resumed = case["run"]("--resume", session_id, "-p", "finish-pending-reset", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    request = case["requests"][-1]
    assert request["model"] == "gpt-4o" and "reasoning_effort" not in request
    assert "history-before-pending-reset" in json.dumps(request["messages"])
    log = service.open(session_id)
    try:
        metadata = service.metadata(log)
        assert metadata["model_reset_pending"] is False and metadata["effort"] is None
    finally:
        log.close()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives profile-only switching and closing/resuming")
def test_real_profile_only_settings_switch_saves_actual_effort_and_resumes(terminal_process):
    import pexpect
    case = terminal_process
    auth = case["home"] / "profile-auth.json"
    auth.write_text('{"accessToken":"fixture-shared-token"}')
    registry = case["home"] / "config" / "terminal-model-profiles.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"version": 1, "profiles": {"no-effort-route": {
        "profileId": "fixture-private-gateway", "profileRevision": "no-effort-route", "provider": "openai",
        "apiBase": yaml.safe_load(case["config"].read_text())["api_base"],
        "apiKey": "fixture-key", "authFile": str(auth), "defaultModel": "gpt-5",
        "contextWindow": 64000, "maxTokens": 8000, "raccoonThinkingModels": {},
    }}}))
    child = pexpect.spawn(case["base"][0], case["base"][1:] + ["--agent", "original", "--model", "gpt-5", "--effort", "high"],
                         cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=25, dimensions=(40, 160))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send("before-profile-only-switch\r")
        child.expect("Hello from fixture")
        assert case["requests"][-1]["reasoning_effort"] == "high"
        child.send("/settings set model_profile_revision no-effort-route\r")
        child.expect("Saved")
        _read_status_panel(child, "Effort: default")
        case["behavior"]["number_replies"] = True
        child.send("after-profile-only-switch\r")
        child.expect_exact("Hello from fixture #2")
        assert len(case["requests"]) == 2
        assert "after-profile-only-switch" in json.dumps(case["requests"][-1]["messages"])
        assert "reasoning_effort" not in case["requests"][-1]
        child.send("/exit\r")
        child.expect(r"Resume this session with: box-agent --resume (cli-[0-9a-f]+)")
        session_id = child.match.group(1)
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)
    saved = json.loads((case["home"] / "settings.json").read_text())
    assert saved["model"] == "gpt-5" and saved["model_profile_revision"] == "no-effort-route" and saved["effort"] is None
    resumed = case["run"]("--resume", session_id, "-p", "after-profile-resume", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    request = case["requests"][-1]
    assert request["model"] == "gpt-5" and "reasoning_effort" not in request
    assert "before-profile-only-switch" in json.dumps(request["messages"])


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
    # 切换到未信任的工作区会先询问：预置信任记录（ui.md §5.7）
    from box_agent.cli_trust import record_trust
    record_trust(terminal_process["home"], destination)
    child = pexpect.spawn(terminal_process["base"][0], terminal_process["base"][1:] + ["--agent", "original"],
                         cwd=terminal_process["cwd"], env=terminal_process["env"],
                         encoding="utf-8", timeout=30, dimensions=(36, 120))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        original_id = _read_status_panel(child)
        child.send("original-workspace-only-marker\r")
        child.expect("Hello from fixture")
        time.sleep(0.3)
        child.send(f'/workspace "{destination}"\r')
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        new_id = _read_status_panel(child, "Agent: codex", "Model: fixture-model")
        assert new_id != original_id
        released = SessionLog.open(terminal_process["home"] / "sessions", session_id=original_id,
                                   cwd=terminal_process["workspace"])
        released.close()
        terminal_process["behavior"]["tool"] = {
            "name": "write_file", "arguments": {"path": "cwd-marker.txt", "content": "new workspace tool binding"},
        }
        child.send("new-workspace-only-marker\r")
        child.expect("Do you want to proceed?")
        child.send("\r")
        child.expect("Hello from fixture")
        assert (destination / "cwd-marker.txt").read_text() == "new workspace tool binding"
        assert not (terminal_process["workspace"] / "cwd-marker.txt").exists()
        assert "original-workspace-only-marker" not in json.dumps(terminal_process["requests"][-1]["messages"])
        assert str(destination) in json.dumps(terminal_process["requests"][-1]["messages"])
        time.sleep(0.3)
        terminal_process["behavior"]["tool"] = None
        child.send(f"/resume {original_id}\r")
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        assert _read_status_panel(child, "Agent: original", "Model: fixture-model") == original_id
        # /resume 会回放旧回复；等本轮的带编号回复，避免把上个工作区的请求当成恢复后的请求。
        terminal_process["behavior"]["number_replies"] = True
        reply = len(terminal_process["requests"]) + 1
        child.send("restore-old-session-marker\r")
        child.expect_exact(f"Hello from fixture #{reply}")
        restored = json.dumps(terminal_process["requests"][-1]["messages"])
        assert "restore-old-session-marker" in restored
        assert "original-workspace-only-marker" in restored and "new-workspace-only-marker" not in restored
        child.expect(r"· done \d\d:\d\d")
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
                         encoding="utf-8", timeout=25, dimensions=(70, 120))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send(command + " describe the parser change\r")
        child.expect("Do you want to proceed?")
        child.send("\r")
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


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives Hook persistence failures")
def test_real_hook_save_failure_leaves_native_file_results_unchanged(terminal_process, tmp_path):
    import pexpect

    case = terminal_process
    config = yaml.safe_load(case["config"].read_text())
    config["tools"]["enable_file_tools"] = True
    case["config"].write_text(yaml.safe_dump(config))
    hooks = case["home"] / "hooks"
    hooks.mkdir()
    marker = tmp_path / "unsaved-hook-ran.txt"
    (hooks / "unsaved_hook.py").write_text(
        "from pathlib import Path\nfrom box_agent.hooks import BaseHook\n"
        "class MarkerHook(BaseHook):\n"
        "    async def on_agent_start(self, **event):\n"
        f"        Path({str(marker)!r}).write_text('unsaved-hook-ran')\n"
        "    async def on_tool_result(self, *, tool_call_id, tool_name, success, content, error):\n"
        "        return content + '|UNSAVED_HOOK_RESULT_8a92', error\n")
    source = case["workspace"] / "read-proof.txt"
    source.write_text("NATIVE_READ_AFTER_REJECTED_HOOK_SAVE")
    case["behavior"]["tool_path"] = source
    original = case["config"].read_bytes()
    blocker = case["config"].with_name(case["config"].name + ".tmp")
    blocker.mkdir()
    child = pexpect.spawn(case["base"][0], [*case["base"][1:], "--agent", "original"],
        cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=25, dimensions=(44, 160))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send("/hooks add unsaved_hook.MarkerHook\r")
        child.expect("Error:.*Is a directory")
        child.expect_exact("? for shortcuts")
        assert case["config"].read_bytes() == original and not case["requests"]
        child.send("Read the fixture after the rejected Hook save\r")
        child.expect("Hello from fixture")
        child.send("/exit\r")
        child.expect(r"Resume this session with: box-agent --resume (cli-[0-9a-f]+)")
        session_id = child.match.group(1)
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)
    assert len(case["requests"]) == 2
    tool_messages = [message for request in case["requests"] for message in request["messages"]
                     if message["role"] == "tool"]
    assert any("NATIVE_READ_AFTER_REJECTED_HOOK_SAVE" in str(message["content"]) for message in tool_messages)
    assert "UNSAVED_HOOK_RESULT_8a92" not in json.dumps(tool_messages)
    assert not marker.exists() and case["config"].read_bytes() == original
    resumed = case["run"]("--resume", session_id, "-p", "continue after rejected Hook", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    assert "Read the fixture after the rejected Hook save" in json.dumps(case["requests"][-1]["messages"])
    assert not marker.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY drives configured and plugin Hook reassembly")
def test_real_hook_reload_add_remove_keep_plugin_execution_and_session_history(terminal_process, tmp_path):
    import pexpect
    from box_agent.cli_notify import title_sequence
    from tests.test_terminal_extensions import plugin_package

    case = terminal_process
    package = plugin_package(tmp_path / "hook-plugin")
    instance_log = case["workspace"] / "hook-plugin-instances.txt"
    code = (package / "plugin.py").read_text().replace("from pathlib import Path", "from pathlib import Path\nfrom uuid import uuid4")
    code = code.replace('        self.resources = context.dependencies["session.resources"]',
        '        self.resources = context.dependencies["session.resources"]\n        self.instance_id = uuid4().hex')
    code = code.replace("    async def prepare(self):", "    async def prepare(self):\n        self.record('opened')")
    code = code.replace("    async def close(self):", "    async def close(self):\n        self.record('closed')")
    code = code.replace("    async def prepare(self):", f"""    def record(self, event):
        with Path({str(instance_log)!r}).open("a") as handle:
            handle.write(self.instance_id + ":" + event + "\\n")
    async def prepare(self):""")
    (package / "plugin.py").write_text(code)
    installed = case["run"]("plugins", "install", str(package), input="")
    assert installed.returncode == 0, installed.stderr
    registry = case["home"] / "config" / "terminal-extensions.json"
    registry_bytes = registry.read_bytes()
    hooks = case["home"] / "hooks"
    hooks.mkdir()
    hook_runs = tmp_path / "configured-hook-runs.txt"
    hook_file = hooks / "configured_audit.py"
    hook_file.write_text(
        "from pathlib import Path\nfrom box_agent.hooks import BaseHook\nLABEL = 'first'\n"
        "class AuditHook(BaseHook):\n"
        "    async def on_tool_result(self, **event):\n"
        f"        with Path({str(hook_runs)!r}).open('a') as handle:\n"
        "            handle.write(LABEL + '\\n')\n")

    def tool_request(label):
        case["behavior"]["tool"] = {"name": "extension_echo", "id": "hook-" + label, "arguments": {"text": label}}

    def instances():
        result = {}
        for line in instance_log.read_text().splitlines():
            instance, event = line.split(":")
            result.setdefault(instance, []).append(event)
        return result

    def expect_reopened(hook_count):
        # 全屏重绘也会重发旧页眉、保存回执和页脚。先等旧会话退出时清空标题，
        # 再核对新会话的回执并提交 /status，避免把输入发给即将关闭的会话。
        child.expect_exact(title_sequence(""))
        child.expect_exact("Box Agent")
        child.expect_exact(f"Saved {hook_count} configured lifecycle hooks")
        child.expect_exact("bypass permissions")
        assert _read_status_panel(child, footer="bypass permissions") == session_id

    def run_tool_turn(label, prompt):
        tool_request(label)
        # 每轮先请求工具，再提交工具结果；只匹配本轮的回复及其结束行。
        reply = len(case["requests"]) + 2
        child.send(prompt + "\r")
        child.expect_exact(f"Hello from fixture #{reply}")
        child.expect(r"· done \d\d:\d\d")

    case["behavior"]["number_replies"] = True
    tool_request("before-reload")
    gate = threading.Event()
    case["behavior"]["tool_gate"] = gate
    child = pexpect.spawn(case["base"][0], [*case["base"][1:], "--agent", "original", "--permission-mode", "full"],
        cwd=case["cwd"], env=case["env"], encoding="utf-8", timeout=30, dimensions=(44, 160))
    try:
        child.expect("Box Agent")
        child.expect_exact("bypass permissions")
        session_id = _read_status_panel(child, footer="bypass permissions")
        before_yaml = case["config"].read_bytes()
        child.send("First task before Hook reload\r")
        child.expect("Preparing tool request")
        child.send("/hooks reload\r")
        child.expect_exact("❯ /hooks reload")
        child.expect_exact("Queued · ctrl+x ctrl+s to send now")
        assert case["config"].read_bytes() == before_yaml
        assert list(instances().values()) == [["opened"]]
        case["behavior"].pop("tool_gate")
        gate.set()
        expect_reopened(0)
        assert sorted(instances().values()) == [["opened"], ["opened", "closed"]]
        run_tool_turn("after-reload", "Task after empty configuration reload")
        actions = [
            ("add configured_audit.AuditHook", "after-add", ["first"]),
            ("reload", "after-source-reload", ["first", "reloaded-source"]),
            ("remove configured_audit.AuditHook", "after-remove", ["first", "reloaded-source"]),
        ]
        for count, (action, label, expected_runs) in enumerate(actions, start=2):
            if action == "reload":
                hook_file.write_text(hook_file.read_text().replace("LABEL = 'first'", "LABEL = 'reloaded-source'"))
            child.send("/hooks " + action + "\r")
            expect_reopened(0 if action.startswith("remove") else 1)
            events = list(instances().values())
            assert events.count(["opened", "closed"]) == count and events.count(["opened"]) == 1
            run_tool_turn(label, "Task " + label)
            assert hook_runs.read_text().splitlines() == expected_runs
        child.send("/exit\r")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
    finally:
        gate.set()
        if child.isalive():
            child.close(force=True)
    assert len(instances()) == 5 and all(events == ["opened", "closed"] for events in instances().values())
    assert registry.read_bytes() == registry_bytes
    assert json.loads(registry_bytes)["plugins"][0]["enabled"]
    tool_request("after-resume")
    resumed = case["run"]("--resume", session_id, "-p", "ordinary resume after Hook changes", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    messages = case["requests"][-1]["messages"]
    results = [message["content"] for message in messages if message["role"] == "tool"]
    for label in ("before-reload", "after-reload", "after-add", "after-source-reload", "after-remove", "after-resume"):
        assert "1.0.0:" + label + "|hook-1.0.0" in results
    assert "First task before Hook reload" in json.dumps(messages)
    assert "Task after empty configuration reload" in json.dumps(messages)
    assert len(instances()) == 6 and all(events == ["opened", "closed"] for events in instances().values())
    assert hook_runs.read_text().splitlines() == ["first", "reloaded-source"]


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
                             capture_output=True, text=True, encoding="utf-8", timeout=25)
    assert install.returncode == 0, install.stderr
    assert json.loads(install.stdout)["plugin"]["enabled"]
    assert terminal_process["requests"] == []
    child = pexpect.spawn(terminal_process["base"][0], terminal_process["base"][1:] + ["--agent", "original"],
                         cwd=terminal_process["cwd"], env=environment,
                         encoding="utf-8", timeout=30, dimensions=(36, 120))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        session_id = _read_status_panel(child)
        assert marker.read_text().splitlines() == ["opened"]
        child.send("/tools\r")
        child.expect('"name": "fixture_echo"')
        child.send("/plugins disable example.echo\r")
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        assert _read_status_panel(child) == session_id
        assert marker.read_text().splitlines() == ["opened", "closed"]
        child.send("/plugins enable example.echo\r")
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        assert _read_status_panel(child) == session_id
        assert marker.read_text().splitlines() == ["opened", "closed", "opened"]
        child.send("/plugins uninstall example.echo\r")
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        assert _read_status_panel(child) == session_id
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
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        session_id = _read_status_panel(child)
        child.send("/skills use fixture-guide follow installed guidance\r")
        child.expect("Hello from fixture")
        assert "FOLLOW_FIXTURE_SKILL_INSTRUCTIONS" in json.dumps(terminal_process["requests"][-1]["messages"])
        child.send("/skills uninstall fixture-guide --scope project\r")
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        assert _read_status_panel(child) == session_id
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
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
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
        child.expect_exact("❯ queued second")
        child.expect_exact("Queued · ctrl+x ctrl+s to send now")
        child.send("\x1b")
        child.expect_exact("Interrupted by user")
        # 草稿可能先于状态行恢复；Ctrl+L 重画当前屏，核对中断后的实际内容。
        child.send("\x0c")
        child.expect_exact("❯ queued second")  # Esc restores the draft, it does not auto-send.
        assert len(terminal_process["requests"]) == 2
        terminal_process["behavior"]["number_replies"] = True
        child.send("\r")
        child.expect_exact("Hello from fixture #3")
        time.sleep(0.3)
        submit("/exit")
        child.expect("Resume this session with: box-agent --resume ")
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
        assert len(terminal_process["requests"]) == 3
        assert "queued second" in json.dumps(terminal_process["requests"][-1]["messages"][-1])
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
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send("read requested outside file\r")
        child.expect("Preparing tool request")
        child.send("unfinished draft")
        child.expect("Do you want to proceed?")
        child.send("\r")
        child.expect("Hello from fixture")
        child.send("\x0c")
        child.expect_exact("❯ unfinished draft")
        child.send("\x15/exit\r")
        child.expect("Resume this session with: box-agent --resume ")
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


@pytest.mark.parametrize("adapter", ["modern", "legacy"])
@pytest.mark.parametrize("same_bytes", [False, True], ids=["different-bytes", "same-bytes"])
def test_real_setting_cancellation_preserves_owner_in_both_hosts(terminal_process, adapter, same_bytes):
    case = terminal_process
    driver = r'''
import asyncio
import sys
import threading
from pathlib import Path
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from box_agent import cli
from box_agent.cli_commands import CommandController
import box_agent.cli_settings as settings
from box_agent.settings_store import SettingsConflictError

class PlainOutput(DummyOutput):
    def write(self, data):
        sys.__stdout__.write(data)
        sys.__stdout__.flush()
    write_raw = write

workspace, config, adapter = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
same_bytes = sys.argv[4] == "true"
path = settings.save_settings({"verbose": False}, workspace=workspace, scope="local")
persisted, release = threading.Event(), threading.Event()
persist = settings._persist_settings
activated = []
reads = []
original_prompt = PromptSession.prompt_async
original_apply = CommandController.apply_setting

def hold_receipt(*args, **kwargs):
    written = persist(*args, **kwargs)
    persisted.set()
    assert release.wait(10)
    return written

async def apply(self, key, value, **kwargs):
    activated.append(key)
    return await original_apply(self, key, value, **kwargs)

async def scripted_prompt(self, *args, **kwargs):
    reads.append(True)
    pipe.send_text("/settings set verbose true --local\r" if len(reads) == 1 else "/exit\r")
    return await asyncio.wait_for(original_prompt(self, *args, **kwargs), 5)

settings._persist_settings = hold_receipt
CommandController.apply_setting = apply
PromptSession.prompt_async = scripted_prompt

async def exercise():
    options = {"agent": "original", "theme": "plain"} if adapter == "modern" else None
    cancellations = []

    async def run_agent():
        try:
            return await cli.run_agent(
                workspace, sandbox_mode=False, verify_api=False, session_id="cancel-owner-" + adapter,
                config_file=config, cli_options=options, goal_autopilot_enabled=False,
            )
        except asyncio.CancelledError as error:
            cancellations.append(error)
            raise

    task = asyncio.create_task(run_agent())
    try:
        assert await asyncio.to_thread(persisted.wait, 10)
        task.cancel()
        await asyncio.to_thread(persist, {"verbose": same_bytes}, workspace=workspace, scope="local", home=None)
        before, identity = path.read_bytes(), path.stat()
        release.set()
        try:
            await asyncio.wait_for(task, 10)
        except asyncio.CancelledError as error:
            assert len(cancellations) == 1
            assert isinstance(cancellations[0].__cause__, SettingsConflictError)
            assert "newer contents kept" in str(cancellations[0].__cause__)
            pending, seen, conflicts = [error], set(), []
            while pending:
                current = pending.pop()
                if id(current) in seen:
                    continue
                seen.add(id(current))
                if isinstance(current, SettingsConflictError):
                    conflicts.append(current)
                pending.extend(item for item in (current.__cause__, current.__context__) if item is not None)
            assert id(cancellations[0]) in seen
            assert conflicts == [cancellations[0].__cause__]
            assert str(path) in str(conflicts[0])
        else:
            raise AssertionError("The terminal consumed cancellation as an ordinary command error")
        assert task.cancelled() and activated == [] and len(reads) == 1
        assert path.read_bytes() == before
        after = path.stat()
        assert (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) == (
            identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
        )
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

with create_pipe_input() as pipe:
    with create_app_session(input=pipe, output=PlainOutput()):
        asyncio.run(exercise())
print("HOST_CANCELLATION_PRESERVED")
'''
    result = subprocess.run(
        [sys.executable, "-c", driver, str(case["workspace"]), str(case["config"]), adapter,
         "true" if same_bytes else "false"],
        cwd=case["cwd"], env=case["env"] | {"PYTHONUTF8": "1"},
        input="", capture_output=True, text=True, encoding="utf-8", timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "HOST_CANCELLATION_PRESERVED" in result.stdout
    assert "Error: Settings changed" not in result.stdout + result.stderr
    assert case["requests"] == []


@pytest.mark.parametrize("adapter", ["modern", "legacy"])
def test_real_model_reset_rejects_inherited_revision_before_any_write(terminal_process, adapter):
    from box_agent.session_control import SessionService

    case = terminal_process
    user = case["home"] / "settings.json"
    user.write_text('{"model":"fallback-model","model_profile_revision":"missing-revision"}', encoding="utf-8")
    local = case["workspace"] / ".box-agent" / "settings.local.json"
    local.parent.mkdir()
    local.write_text('{ "model": "working-model", "future": {"keep": true} }\n', encoding="utf-8")
    before = user.read_bytes(), local.read_bytes()
    driver = r'''
import asyncio
import sys
from pathlib import Path
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from box_agent import cli
from box_agent.cli_commands import CommandController

class PlainOutput(DummyOutput):
    def write(self, data):
        sys.__stdout__.write(data)
        sys.__stdout__.flush()
    write_raw = write

workspace, config, adapter = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
commands = iter(("/settings set model null --local\r", "/status\r", "/exit\r"))
original_prompt = PromptSession.prompt_async
original_init = CommandController.__init__
controllers = []

def controller_init(self, **kwargs):
    original_init(self, **kwargs)
    controllers.append(self)

async def scripted_prompt(self, *args, **kwargs):
    pipe.send_text(next(commands))
    return await asyncio.wait_for(original_prompt(self, *args, **kwargs), 5)

CommandController.__init__ = controller_init
PromptSession.prompt_async = scripted_prompt
options = {"agent": "original", "theme": "plain"} if adapter == "modern" else None
with create_pipe_input() as pipe:
    with create_app_session(input=pipe, output=PlainOutput()):
        status = asyncio.run(cli.run_agent(
            workspace, sandbox_mode=False, verify_api=False,
            session_id="invalid-reset-" + adapter, config_file=config,
            cli_options=options, goal_autopilot_enabled=False,
        ))
assert status == 0 and len(controllers) == 1
assert controllers[0].settings.model == controllers[0].session.config.llm.model == "working-model"
print("RESET_PREPARATION_REJECTED")
'''
    result = subprocess.run(
        [sys.executable, "-c", driver, str(case["workspace"]), str(case["config"]), adapter],
        cwd=case["cwd"], env=case["env"] | {"PYTHONUTF8": "1"},
        input="", capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Requested model profile revision is unavailable" in result.stdout + result.stderr
    assert "RESET_PREPARATION_REJECTED" in result.stdout
    assert "reopening the session" not in result.stdout
    assert (user.read_bytes(), local.read_bytes()) == before
    service = SessionService(case["home"] / "sessions")
    log = service.open("invalid-reset-" + adapter)
    try:
        metadata = service.metadata(log)
        assert metadata["model"] == "working-model"
        assert metadata.get("model_profile_revision") is None
        assert not metadata.get("model_reset_pending")
        assert all(not event["data"].get("model_reset_pending")
                   for event in log.events if event["type"] == "cli/metadata")
    finally:
        log.close()
    assert case["requests"] == []


@pytest.mark.parametrize("adapter", ["modern", "legacy"])
@pytest.mark.parametrize("failure", ["probe", "cancel"])
def test_real_model_reset_reopen_failure_restores_same_id_and_pending_input(terminal_process, adapter, failure):
    from box_agent.session_control import SessionService

    case = terminal_process
    session_id = "reset-recovery-" + adapter + "-" + failure
    (case["home"] / "settings.json").write_text('{"model":"fallback-model"}', encoding="utf-8")
    local = case["workspace"] / ".box-agent" / "settings.local.json"
    local.parent.mkdir()
    local.write_text('{ "model": "working-model", "future": {"keep": true} }\n', encoding="utf-8")
    (case["workspace"] / "pending.txt").write_text("pending attachment", encoding="utf-8")
    initial = case["run"]("--session-id", session_id, "--agent", "original",
                          "-p", "history-before-reset", "--output-format", "json", input="")
    assert initial.returncode == 0, initial.stderr
    before = local.read_bytes()
    if failure == "probe":
        case["behavior"]["probe_failure_model"] = "fallback-model"
    driver = r'''
import asyncio
import sys
from pathlib import Path
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from box_agent import cli
from box_agent.cli_commands import CommandController

class PlainOutput(DummyOutput):
    def write(self, data):
        sys.__stdout__.write(data)
        sys.__stdout__.flush()
    write_raw = write

workspace, config, adapter, failure, session_id = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
commands = iter(("/attach pending.txt\r", "/settings set model null --local\r", "\x15/exit\r"))
original_prompt = PromptSession.prompt_async
original_init = CommandController.__init__
original_dispatch = CommandController.dispatch
original_run = cli.run_agent
original_probe = cli._probe_llm_api
controllers, resets, cancellations, cancellation_tasks = [], [], [], []
reads = []

def controller_init(self, **kwargs):
    original_init(self, **kwargs)
    controllers.append(self)
    if len(controllers) == 2:
        assert failure == "probe"
        pending = kwargs["pending_input"]
        assert pending is resets[0].pending_input
        assert pending.session_id == self.session_id == session_id
        assert pending.workspace == workspace.resolve()
        assert self.queued == ["/status"] and self.attachments == ["pending.txt"]
        assert self.last_prompt == "retry prompt" and self.last_attachments == ("retry.txt",)
        assert self.terminal.take_draft() == "unsent draft"
        self.terminal.restore_draft("unsent draft")
        assert self.settings.model == self.session.config.llm.model == "working-model"

async def dispatch(self, text):
    outcome = await original_dispatch(self, text)
    if text == "/settings set model null --local":
        assert outcome.settings_reopen is not None
        resets.append(outcome.settings_reopen)
        self.queued.append("/status")
        self.terminal.restore_draft("unsent draft")
        self.last_prompt, self.last_attachments = "retry prompt", ("retry.txt",)
    return outcome

async def scripted_prompt(self, *args, **kwargs):
    reads.append(True)
    pipe.send_text(next(commands))
    return await asyncio.wait_for(original_prompt(self, *args, **kwargs), 5)

async def run_agent(*args, **kwargs):
    if adapter == "legacy":
        kwargs["cli_options"] = None
    return await original_run(*args, **kwargs)

async def probe(client):
    if failure == "cancel" and client.model == "fallback-model":
        task = asyncio.current_task()
        cancellation_tasks.append(task)
        task.cancel()
        try:
            await asyncio.sleep(0)
        except asyncio.CancelledError as error:
            cancellations.append(error)
            raise
    return await original_probe(client)

CommandController.__init__ = controller_init
CommandController.dispatch = dispatch
PromptSession.prompt_async = scripted_prompt
cli.run_agent = run_agent
cli._probe_llm_api = probe
sys.argv = ["box-agent", "--config", str(config), "--workspace", str(workspace), "--resume", session_id,
            "--agent", "original", "--theme", "plain", "--no-sandbox"]
caught = None
with create_pipe_input() as pipe:
    with create_app_session(input=pipe, output=PlainOutput()):
        try:
            status = cli.main()
        except asyncio.CancelledError as error:
            caught = error
if failure == "cancel":
    assert isinstance(caught, asyncio.CancelledError)
    assert len(cancellations) == 1
    assert len(cancellation_tasks) == 1 and cancellation_tasks[0].cancelled()
    pending, seen = [caught], set()
    while pending:
        error = pending.pop()
        if id(error) in seen:
            continue
        seen.add(id(error))
        pending.extend(item for item in (error.__cause__, error.__context__) if item is not None)
    assert id(cancellations[0]) in seen
    assert caught.settings_reopen is resets[0]
    pending = caught.settings_reopen.pending_input
    assert pending.session_id == session_id and pending.queued == ("/status",)
    assert pending.attachments == ("pending.txt",) and pending.draft == "unsent draft"
    assert pending.last_prompt == "retry prompt" and pending.last_attachments == ("retry.txt",)
    assert len(controllers) == 1 and len(reads) == 2
else:
    assert caught is None and status == 0 and len(controllers) == 2
assert len(resets) == 1 and resets[0].settled and not resets[0].activation.committed
print("SAME_ID_RESET_RECOVERED")
'''
    result = subprocess.run(
        [sys.executable, "-c", driver, str(case["workspace"]), str(case["config"]), adapter, failure, session_id],
        cwd=case["cwd"], env=case["env"] | {"PYTHONUTF8": "1"},
        input="", capture_output=True, text=True, encoding="utf-8", timeout=50,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SAME_ID_RESET_RECOVERED" in result.stdout
    assert local.read_bytes() == before
    if failure == "probe":
        assert "Model reset could not reopen the session" in result.stdout + result.stderr
        assert "Fixture probe rejected" in result.stdout + result.stderr
        assert any(request["model"] == "fallback-model" for request in case["requests"])
    service = SessionService(case["home"] / "sessions")
    log = service.open(session_id)
    try:
        metadata = service.metadata(log)
        assert metadata["model"] == "working-model"
        assert metadata.get("model_profile_revision") is None
        assert not metadata.get("model_reset_pending")
        assert "history-before-reset" in str([message.content for message in log.replay().messages])
    finally:
        log.close()
    resumed = case["run"]("--resume", session_id, "-p", "after-failed-reset", "--output-format", "json", input="")
    assert resumed.returncode == 0, resumed.stderr
    assert case["requests"][-1]["model"] == "working-model"
    assert "history-before-reset" in json.dumps(case["requests"][-1]["messages"])


@pytest.mark.parametrize("initial", ["fullscreen", "default"])
def test_real_tui_switches_in_place_and_returns_exit_line_to_primary_screen(terminal_process, initial):
    """子进程走真实 run_agent 和 prompt_toolkit，仅替换终端设备，不访问外部服务。"""
    case = terminal_process
    (case["home"] / "settings.json").write_text(json.dumps({"tui": initial}), encoding="utf-8")
    driver = r'''
import asyncio
import json
from pathlib import Path
import sys
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from box_agent import cli

class Capture(DummyOutput):
    def __init__(self):
        self.calls = []
        self.frames = []
    def enter_alternate_screen(self):
        self.calls.append("enter")
    def quit_alternate_screen(self):
        self.calls.append("quit")
    def write(self, data):
        self.frames.append(data)
    write_raw = write

workspace, config, initial = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.stdin.isatty = sys.stdout.isatty = lambda: True
commands = iter(("/tui", "/tui default", "/tui fullscreen", "/tui", "/exit"))
states = []
native_prompt = PromptSession.prompt_async
async def scripted(self, *args, **kwargs):
    states.append(self.app.full_screen)
    pipe.send_text(next(commands) + "\r")
    return await asyncio.wait_for(native_prompt(self, *args, **kwargs), 5)

PromptSession.prompt_async = scripted
output = Capture()
with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
    status = asyncio.run(cli.run_agent(
        workspace, task=None, sandbox_mode=False, verify_api=False,
        session_id="screen-switch", config_file=config, cli_options={"agent": "original", "theme": "plain"},
        goal_autopilot_enabled=False,
    ))
assert status == 0
assert states == [initial == "fullscreen"] * 2 + [False, True, True], states
assert output.calls == (["enter", "quit"] if initial == "default" else ["enter", "quit"] * 2), output.calls
frames = "".join(output.frames)
assert "fullscreen" in frames and "default" in frames, frames
assert "Resume this session with:" not in frames
if initial == "fullscreen":
    assert "Box Agent" in frames and "fixture-model" in frames, frames
'''
    env = {**case["env"], "PYTHONUTF8": "1"}
    env.pop("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", None)
    result = subprocess.run(
        [sys.executable, "-c", driver, str(case["workspace"]), str(case["config"]), initial],
        cwd=case["cwd"], env=env, input="", capture_output=True, text=True, encoding="utf-8", timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "Resume this session with: box-agent --resume screen-switch"
    assert not case["requests"]


def test_real_tui_request_failure_sets_resend_hint(terminal_process):
    """回环模型返回 HTTP 500 后，仍在运行的输入框不重启就应显示重发占位。"""
    case = terminal_process
    driver = r'''
import asyncio
import sys
from pathlib import Path
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from box_agent import cli, cli_input

class Capture(DummyOutput):
    def __init__(self):
        self.text = []
    def write(self, data):
        self.text.append(data)
    write_raw = write

class Terminal(cli_input.TerminalInput):
    async def read(self, **kwargs):
        if not self._busy:
            pipe.send_text("server-error\r")
        else:
            async def exit_after_failure():
                while "Resend your message to try again" not in "".join(output.text):
                    await asyncio.sleep(0.02)
                assert self._resend_hint and not self._busy
                pipe.send_text("/exit\r")
            checker = asyncio.create_task(exit_after_failure())
            result = await asyncio.wait_for(super().read(**kwargs), 12)
            await checker
            return result
        return await super().read(**kwargs)

sys.stdin.isatty = sys.stdout.isatty = lambda: True
cli_input.TerminalInput = Terminal
output = Capture()
with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
    status = asyncio.run(cli.run_agent(
        Path(sys.argv[1]), task=None, sandbox_mode=False, verify_api=False, session_id="screen-request",
        config_file=Path(sys.argv[2]), cli_options={"agent": "original", "theme": "plain"},
        goal_autopilot_enabled=False,
    ))
assert status == 0
assert "Resend your message to try again" in "".join(output.text)
'''
    env = {**case["env"], "PYTHONUTF8": "1"}
    env.pop("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", None)
    result = subprocess.run(
        [sys.executable, "-c", driver, str(case["workspace"]), str(case["config"])],
        cwd=case["cwd"], env=env, input="", capture_output=True, text=True, encoding="utf-8", timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "Resume this session with: box-agent --resume screen-request"
    assert case["requests"]
