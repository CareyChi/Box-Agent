from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from prompt_toolkit import patch_stdout
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import __version__, cli, cli_input, cli_theme, cli_transcript
from box_agent.cli_commands import COMMANDS, CommandController
from box_agent.cli_output import MachineOutput, TextOutput
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_settings import CLISettings
from box_agent.events import SummarizationEvent
from box_agent.schema import Message
from box_agent.session_control import SessionService
from box_agent.tools.skill_scratch import SessionSkillScratch
from box_agent.utils import calculate_display_width


@pytest.fixture
def cli_fixture(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    home = tmp_path / "state"
    home.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    monkeypatch.setenv("BOX_AGENT_OBSIDIAN_CONFIG", str(home / "obsidian.json"))
    config = home / "config.yaml"
    config.write_text(yaml.safe_dump({
        "provider": "openai",
        "api_key": "fixture-key",
        "api_base": "https://example.com/v1",
        "model": "fixture-model",
        "context_window": 32768,
        "max_output_tokens": 2048,
        "agent": {"enable_memory": False, "enable_memory_extraction": False},
        "tools": {
            "enable_mcp": False,
            "enable_skills": False,
            "enable_sub_agent": False,
            "enable_bash": False,
            "enable_file_tools": False,
        },
    }), encoding="utf-8")
    monkeypatch.setattr(patch_stdout, "patch_stdout", lambda **kwargs: nullcontext())

    async def base_tools(*args, **kwargs):
        return [], None, None, None

    monkeypatch.setattr(cli, "initialize_base_tools", base_tools)
    scratch = SessionSkillScratch(workspace)
    monkeypatch.setattr(cli, "add_workspace_tools", lambda *args, **kwargs: scratch)
    return workspace, config, home


def test_welcome_box_lines_narrow_terminal_and_no_color(tmp_path):
    workspace = tmp_path / "demo-project"
    plain_theme = cli_theme.resolve_theme("plain", color=False)
    box = cli.format_welcome_box(workspace, theme=plain_theme, width=48)
    lines = box.splitlines()

    assert "\x1b" not in box
    assert lines[0].startswith("╭") and lines[0].endswith("╮")
    assert lines[-1].startswith("╰") and lines[-1].endswith("╯")
    assert all(calculate_display_width(line) == 48 for line in lines)
    assert "✻ Welcome to Box Agent!" in lines[1]
    assert "/help for help, /status for your current" in box
    assert "setup" in box
    assert f"cwd: {workspace}" in box or "cwd: " in box
    assert __version__ not in box

    wide_box = cli.format_welcome_box(workspace, theme=plain_theme, width=120)
    assert all(calculate_display_width(line) == 60 for line in wide_box.splitlines())

    narrow_box = cli.format_welcome_box(workspace, theme=plain_theme, width=36)
    assert all(calculate_display_width(line) == 36 for line in narrow_box.splitlines())

    dark_theme = cli_theme.resolve_theme("dark", env={"COLORTERM": "truecolor"}, color=True)
    colored_box = cli.format_welcome_box(workspace, theme=dark_theme, width=60)
    assert dark_theme.code("claude") in colored_box
    assert dark_theme.code("text", bold=True) in colored_box
    assert dark_theme.code("inactive") in colored_box
    assert all(calculate_display_width(line) == 60 for line in colored_box.splitlines())


def test_interactive_welcome_exit_and_empty_session(cli_fixture, monkeypatch, capsys):
    workspace, config, _ = cli_fixture
    session_id = "cli-welcome-exit-001"
    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace),
        "--session-id", session_id, "--no-verify-api", "--no-sandbox",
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
    assert "✻ Welcome to Box Agent!" in captured.out
    assert f"Resume this session with: box-agent --resume {session_id}" in captured.out
    assert "Session saved:" not in captured.out
    assert "Goodbye" not in captured.out


def test_fork_session_prints_new_session_id_on_exit(cli_fixture, monkeypatch, capsys):
    workspace, config, _ = cli_fixture
    original_id = "cli-origin-session"
    service = SessionService()
    opened = service.open_or_create(original_id, cwd=workspace, origin="cli", prepare_resume=False)
    opened.log.close()

    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace),
        "--resume", original_id, "--fork-session", "--no-verify-api", "--no-sandbox",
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
    resume_lines = [
        line for line in captured.out.splitlines()
        if "Resume this session with: box-agent --resume " in line
    ]
    assert len(resume_lines) == 1, captured.out
    assert original_id not in resume_lines[0]


@pytest.mark.parametrize("extra_args, mode", [
    (["-p", "hello"], "text"),
    (["-p", "hello", "--output-format", "json"], "json"),
    (["-p", "hello", "--output-format", "stream-json"], "stream-json"),
])
def test_headless_outputs_omit_welcome_and_exit_lines(tmp_path, extra_args, mode):
    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if payload.get("stream") else "application/json")
            self.end_headers()
            if not payload.get("stream"):
                self.wfile.write(json.dumps({
                    "id": "fixture", "object": "chat.completion", "created": 1,
                    "model": payload["model"],
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": "headless reply"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
                }).encode())
                return
            for delta, finish in [({"content": "headless reply"}, None), ({}, "stop")]:
                chunk = {
                    "id": "fixture", "object": "chat.completion.chunk", "created": 1,
                    "model": payload["model"],
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
                }
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        home = tmp_path / "state"
        home.mkdir()
        config = home / "config.yaml"
        config.write_text(yaml.safe_dump({
            "provider": "openai",
            "api_key": "fixture-key",
            "api_base": f"http://127.0.0.1:{server.server_port}/v1",
            "model": "fixture-model",
            "context_window": 32768,
            "max_output_tokens": 2048,
            "retry": {"enabled": False},
            "agent": {"enable_memory": False, "enable_memory_extraction": False, "max_steps": 5},
            "tools": {
                "enable_mcp": False,
                "enable_skills": False,
                "enable_sub_agent": False,
                "enable_bash": False,
                "enable_file_tools": False,
            },
        }), encoding="utf-8")
        root = Path(__file__).resolve().parents[1]
        env = {
            **os.environ,
            "BOX_AGENT_HOME": str(home),
            "BOX_AGENT_OBSIDIAN_CONFIG": str(home / "obsidian.json"),
            "HOME": str(tmp_path),
            "USERPROFILE": str(tmp_path),
            "NO_COLOR": "1",
            "PYTHONPATH": str(root),
            "PYTHONUNBUFFERED": "1",
            "PROMPT_TOOLKIT_NO_CPR": "1",
        }
        proc = subprocess.run(
            [
                sys.executable, "-m", "box_agent.cli",
                "--config", str(config),
                "--workspace", str(workspace),
                "--no-verify-api", "--no-sandbox",
                "--session-id", "headless-welcome-exit",
                *extra_args,
            ],
            cwd=workspace,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert proc.returncode == 0, proc.stderr
    assert "Welcome to Box Agent!" not in proc.stdout
    assert "Resume this session with:" not in proc.stdout
    if mode == "text":
        assert proc.stdout.strip() == "headless reply"
    elif mode == "json":
        payload = json.loads(proc.stdout)
        assert payload["type"] == "result"
        assert payload["final_content"] == "headless reply"
    else:
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        assert events[0]["type"] == "system"
        assert events[-1]["type"] == "result"


def test_theme_command_updates_renderer_and_input_immediately(cli_fixture, monkeypatch, capsys):
    workspace, config, _ = cli_fixture
    captured_state: dict[str, object] = {}
    inputs = iter(["/theme light", "/theme plain", "/exit"])

    class InspectTerminal(cli_input.TerminalInput):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, input=pipe, output=DummyOutput())
            self.applied_themes: list[str] = []
            captured_state["terminal"] = self

        def set_theme(self, theme: str) -> None:
            self.applied_themes.append(theme)
            super().set_theme(theme)

        async def read(self, **kwargs):
            return next(inputs)

    original_renderer_init = TerminalRenderer.__init__

    def capture_renderer(self, *args, **kwargs):
        original_renderer_init(self, *args, **kwargs)
        captured_state["renderer"] = self

    monkeypatch.setattr(TerminalRenderer, "__init__", capture_renderer)
    monkeypatch.setattr(cli_input, "TerminalInput", InspectTerminal)
    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace),
        "--theme", "dark", "--no-verify-api", "--no-sandbox",
    ])

    with create_pipe_input() as pipe:
        status = cli.main()
    capsys.readouterr()

    assert status == 0
    renderer = captured_state["renderer"]
    terminal = captured_state["terminal"]
    assert isinstance(renderer, TerminalRenderer)
    assert renderer.theme.name == "plain"
    assert renderer.color is False
    assert terminal.applied_themes == ["light", "plain"]
    assert terminal._permission_mode is not None
    assert terminal._cycle_permission_mode is not None
    assert terminal._context_info is not None
    assert terminal._queued_messages is not None
    assert terminal._pop_queued_message is not None
    assert terminal._tasks_provider is not None
    assert terminal._indicator is not None


def test_question_mark_does_not_map_to_help_and_user_echoes(cli_fixture, monkeypatch, capsys):
    workspace, config, _ = cli_fixture
    turns: list[object] = []
    inputs = iter(["?", "/exit"])

    class ScriptedTerminal(cli_input.TerminalInput):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, input=pipe, output=DummyOutput())

        async def read(self, **kwargs):
            return next(inputs)

    async def fake_turn(session, *, user_message, **kwargs):
        turns.append(user_message)
        return "ok"

    monkeypatch.setattr(cli, "_run_session_turn", fake_turn)
    monkeypatch.setattr(cli_input, "TerminalInput", ScriptedTerminal)
    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace),
        "--no-verify-api", "--no-sandbox",
    ])

    with create_pipe_input() as pipe:
        status = cli.main()
    captured = capsys.readouterr()

    assert status == 0, captured
    assert turns == ["?"]
    assert "Box Agent commands" not in captured.out
    assert "> ?" in captured.out


def test_replay_resumed_session_echoes_user_messages(capsys):
    renderer = TerminalRenderer(color=False)
    agent = SimpleNamespace(messages=[
        Message(role="system", content="sys"),
        Message(role="user", content="first question"),
        Message(role="assistant", content="first answer"),
        Message(role="user", content="runtime note", source="runtime"),
        Message(role="user", content=[{"type": "text", "text": "second\nline"}]),
    ])
    cli._replay_resumed_session(agent, renderer)
    out = capsys.readouterr().out
    assert "> first question" in out
    assert "● first answer" in out
    assert "runtime note" not in out
    assert "> second" in out
    assert "  line" in out
    assert renderer.activity == "ready"


def test_compaction_summary_expansion_and_todo_snapshot(tmp_path, capsys):
    summary_file = tmp_path / "summary.txt"
    summary_file.write_text("line one\nline two", encoding="utf-8")

    renderer = TerminalRenderer(
        color=False,
        transcript=cli_transcript.Transcript(),
        compaction_summary=lambda event: cli._read_compaction_summary(session, event),
    )
    event = SummarizationEvent(
        estimated_tokens=2000, api_tokens=2000, token_limit=4000,
        estimated_after=500, mode="summary", summary_path=str(summary_file),
    )
    session = SimpleNamespace(agent=SimpleNamespace(messages=[]))
    renderer.render(event)
    assert renderer.transcript.entries[-1].summary == "line one\nline two"

    # Also verify kernel summary_path ("shared") reading summary_body from compaction anchor
    anchor = Message(role="user", content="wrapped", compaction_node="summary_head", summary_body="anchor summary text")
    renderer2 = TerminalRenderer(
        color=False,
        transcript=cli_transcript.Transcript(),
        compaction_summary=lambda event: cli._read_compaction_summary(
            SimpleNamespace(agent=SimpleNamespace(messages=[anchor])), event),
    )
    renderer2.render(SummarizationEvent(
        estimated_tokens=2000, api_tokens=2000, token_limit=4000,
        estimated_after=500, mode="summary", summary_path="shared",
    ))
    assert renderer2.transcript.entries[-1].summary == "anchor summary text"

    # Verify CommandController synchronous todo snapshot and panel formatting
    controller = CommandController(
        session=SimpleNamespace(agent=SimpleNamespace(session_log=None, messages=[], api_total_tokens=0, token_limit=1000)),
        workspace=tmp_path,
        settings=CLISettings(),
        terminal=SimpleNamespace(columns=lambda: 80),
        renderer=renderer,
        config_path=tmp_path / "config.yaml",
        session_id="cli-todo-test",
    )
    controller._record_todos({"items": [
        {"task": "Write tests", "status": "in_progress"},
        {"task": "Ship fix", "status": "completed"},
    ]})
    assert len(controller.todo_snapshot()) == 2
    panel = controller.todo_panel_lines()
    assert panel == ["☐ Write tests", "☒ Ship fix"]


def test_output_stream_input_done_attribute():
    import io
    assert TextOutput(io.StringIO()).stream_input_done is False
    assert MachineOutput("json", io.StringIO()).stream_input_done is False
