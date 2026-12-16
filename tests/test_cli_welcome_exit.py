from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from contextlib import nullcontext, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from prompt_toolkit import patch_stdout
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.utils import get_cwidth

from box_agent import __version__, cli, cli_input, cli_theme, cli_transcript
from box_agent.cli_commands import COMMANDS, CommandController
from box_agent.cli_output import MachineOutput, TextOutput
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_screen import ScreenTranscript, TranscriptControl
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


def test_welcome_area_lines_narrow_terminal_and_no_color():
    workspace = Path("/demo-project")
    plain_theme = cli_theme.resolve_theme("plain", color=False)
    area = cli.format_welcome_area(workspace, model="fixture-model", provider="openai",
                                   theme=plain_theme, width=80)
    lines = area.splitlines()

    assert "\x1b" not in area
    assert lines == [
        f" ▛▀▀▀▜   Box Agent v{__version__}",
        " ▌:/ ▐   fixture-model default · openai",
        f" ▙▄▄▄▟   {workspace}",
    ]
    assert cli.format_welcome_area(workspace, model="fixture-model", provider="openai",
                                   theme=plain_theme, width=120) == area

    narrow = cli.format_welcome_area(workspace, model="a-very-long-model-identifier",
                                     provider="anthropic", theme=plain_theme, width=18)
    narrow_lines = narrow.splitlines()
    assert narrow_lines == [
        " ▛▀▀▀▜   Box Agen…",
        " ▌:/ ▐   a-very-l…",
        f" ▙▄▄▄▟   {str(workspace)[:8]}…",
    ]
    assert all(calculate_display_width(line) == 18 for line in narrow_lines)

    tiny = cli.format_welcome_area(workspace, model="m", provider="openai", theme=plain_theme, width=6)
    assert tiny.splitlines() == [" ▛▀▀▀…", " ▌:/ …", " ▙▄▄▄…"]
    assert all(calculate_display_width(line) == 6 for line in tiny.splitlines())

    for theme_name in ("dark", "light"):
        theme = cli_theme.resolve_theme(theme_name, env={"COLORTERM": "truecolor"}, color=True)
        colored = cli.format_welcome_area(workspace, model="fixture-model", provider="openai",
                                          theme=theme, width=80)
        assert theme.code("claude") in colored
        assert theme.code("inactive") in colored
        # `Box Agent` 粗体、默认前景色：只有粗体序列，没有前景色序列。
        assert "\033[1mBox Agent\033[0m" in colored
        assert all(calculate_display_width(line) <= 80 for line in colored.splitlines())


@pytest.mark.parametrize("color", [False, True])
def test_fullscreen_welcome_truncates_to_viewport_without_wrapping_on_resize(monkeypatch, color):
    # 60 列的 Windows 终端可能只有 59 列可绘制。徽标与路径前段共占 56 列。
    monkeypatch.setenv("COLUMNS", "60")
    stem = str(Path("D:/项目/" + "x" * 39))
    workspace = Path(stem + "界e\u0301" + "y" * 61)
    theme = cli_theme.resolve_theme("dark", env={"COLORTERM": "truecolor"}, color=color)
    session = SimpleNamespace(
        agent=SimpleNamespace(_cli_renderer=SimpleNamespace(theme=theme)),
        config=SimpleNamespace(llm=SimpleNamespace(model="model", provider="openai")),
    )
    stream = ScreenTranscript()
    with redirect_stdout(stream):
        asyncio.run(cli._print_terminal_header(session, None, workspace, "session"))

    control = TranscriptControl(stream)
    for columns, expected_path in (
        (59, stem + "界…"),
        (60, stem + "界e\u0301…"),
        (119, stem + "界e\u0301" + "y" * 59 + "…"),
        (120, str(workspace)),
        (58, stem + "…"),  # 宽字符放不下时不能拆开。
    ):
        content = control.create_content(columns, 8)
        rows = ["".join(text for _, text in content.get_line(i)) for i in range(content.line_count)]
        visible = [row for row in rows if row.strip()]
        assert visible == [
            f" ▛▀▀▀▜   Box Agent v{__version__}",
            " ▌:/ ▐   model default · openai",
            f" ▙▄▄▄▟   {expected_path}",
        ]
        assert all(get_cwidth(row) <= columns for row in visible)


@pytest.mark.parametrize("fullscreen", [True, False])
@pytest.mark.parametrize("notice", [True, False])
def test_welcome_keeps_one_blank_row_before_notices_and_prompts(fullscreen, notice):
    from io import StringIO

    class ClassicTTY(StringIO):
        def isatty(self):
            return True

    stream = ScreenTranscript() if fullscreen else ClassicTTY()
    renderer = TerminalRenderer(theme="plain", color=False)
    session = SimpleNamespace(
        agent=SimpleNamespace(_cli_renderer=renderer),
        config=SimpleNamespace(llm=SimpleNamespace(model="model", provider="openai")),
    )
    workspace = Path("project")
    with redirect_stdout(stream):
        asyncio.run(cli._print_terminal_header(session, None, workspace, "session", width=80))
        if notice:
            renderer.render_startup_line("session reopened")
        renderer.render_command_echo("/new")

    if fullscreen:
        page = TranscriptControl(stream).create_content(80, 10)
        lines = ["".join(text for _, text in page.get_line(i)).rstrip() for i in range(page.line_count)]
    else:
        lines = stream.getvalue().splitlines()
    expected = [f" ▙▄▄▄▟   {workspace}", ""]
    if notice:
        expected += ["session reopened", ""]
    expected += ["❯ /new"]
    assert lines[2:2 + len(expected)] == expected


def test_retry_indicator_line_counts_down_and_expires():
    now = [100.0]
    indicator = cli._RetryIndicator(clock=lambda: now[0])

    assert indicator.fragments(80) == []

    async def schedule():
        indicator.schedule(RuntimeError("Connection error\n  details"), 1, 4, 2.5)

    asyncio.run(schedule())
    assert indicator.fragments(80) == [
        ("class:claude", "✻"), ("", " "),
        ("class:text", "Connection error details · retrying in 3s · attempt 1/4"),
    ]

    now[0] += 1.0
    assert indicator.fragments(80) == [
        ("class:claude", "✻"), ("", " "),
        ("class:text", "Connection error details · retrying in 2s · attempt 1/4"),
    ]

    # 窄终端：失败原因以 `…` 截断，重试信息保持完整。
    narrow = indicator.fragments(40)
    assert narrow[-1][1] == "Connec… · retrying in 2s · attempt 1/4"
    assert calculate_display_width("✻ " + narrow[-1][1]) == 40

    now[0] += 1.5
    assert indicator.fragments(80) == []


def test_interactive_welcome_exit_and_empty_session(cli_fixture, monkeypatch, capsys):
    workspace, config, _ = cli_fixture
    # 此处核对完整路径，避免临时目录的长度决定是否截断。
    monkeypatch.setenv("COLUMNS", str(calculate_display_width(f" ▙▄▄▄▟   {workspace}")))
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
    assert "Box Agent" in captured.out
    assert "fixture-model default · openai" in captured.out
    assert str(workspace) in captured.out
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
    assert "Box Agent v" not in proc.stdout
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


def test_nested_config_changes_and_theme_refresh_the_same_welcome_line(cli_fixture, monkeypatch):
    workspace, config, _ = cli_fixture
    header = ScreenTranscript()
    original_header = cli._print_terminal_header
    inputs = iter(["/status", "/cost", "/usage", "/theme plain", "/exit"])
    changes = iter([("from-status", "low"), ("from-cost", "medium"), ("from-usage", "high")])
    seen = []

    async def show_header(*args, **kwargs):
        with redirect_stdout(header):
            return await original_header(*args, **kwargs)

    async def change_in_panel(controller, key):
        assert key == "model"
        controller.session.config.llm.model, controller.session.reasoning_effort = next(changes)
        controller.renderer.set_theme("dark", color=True)

    class InspectTerminal(cli_input.TerminalInput):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, input=pipe, output=DummyOutput())

        async def show_panel(self, title, tabs, *, initial=0):
            # 进入设置修改模型再退出，让真实面板返回本轮命令结果。
            return None if initial == 1 else (1, "model")

        async def read(self, **kwargs):
            seen.append(header._entries[0].display_text(100).splitlines()[1])
            return next(inputs)

    monkeypatch.setattr(cli, "_print_terminal_header", show_header)
    monkeypatch.setattr(cli_input, "TerminalInput", InspectTerminal)
    monkeypatch.setattr(CommandController, "_panels_available", lambda self: True)
    monkeypatch.setattr(CommandController, "_change_config", change_in_panel)
    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace), "--no-verify-api", "--no-sandbox",
    ])
    with create_pipe_input() as pipe:
        assert cli.main() == 0
    assert len(header._entries) == 1
    for row, name, effort in zip(seen[1:4], ("status", "cost", "usage"), ("low", "medium", "high")):
        assert f"from-{name}" in row and effort in row and "\x1b[" in row
    assert seen[-1] == " ▌:/ ▐   from-usage high · openai"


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
    assert "❯ first question" in out
    assert "● first answer" in out
    assert "runtime note" not in out
    assert "❯ second" in out
    assert "  line" in out
    assert renderer.activity == "ready"
    assert " · done " not in out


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


def test_fullscreen_context_and_clear_keep_only_welcome_and_one_command(cli_fixture, monkeypatch):
    """真实命令控制器和全屏记录，禁用网络与模型调用。"""
    workspace, config, _ = cli_fixture
    inputs = iter(["/context", "/new", "/clear", "/exit"])
    seen = []
    transcript_snapshots = []
    dispatch = CommandController.dispatch

    async def inspected_dispatch(controller, text):
        transcript_snapshots.append([entry.payload for entry in controller.renderer.transcript.entries])
        return await dispatch(controller, text)

    class InspectTerminal(cli_input.TerminalInput):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, input=pipe, output=DummyOutput())

        async def read(self, **kwargs):
            assert isinstance(sys.stdout, ScreenTranscript)
            seen.append("\n".join(entry.display_text(110) for entry in sys.stdout._entries))
            return next(inputs)

    monkeypatch.setattr(cli, "_trust_dialog_available", lambda: False)
    monkeypatch.setattr(type(sys.stdin), "isatty", lambda self: True)
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda self: True)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(cli_input, "TerminalInput", InspectTerminal)
    monkeypatch.setattr(CommandController, "dispatch", inspected_dispatch)
    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace), "--no-verify-api", "--no-sandbox",
    ])
    with create_pipe_input() as pipe:
        assert cli.main() == 0
    assert "Context usage" in seen[1] and "Estimated tokens by category" in seen[1]
    for snapshot, command in zip(seen[2:], ("/new", "/clear")):
        assert snapshot.count("Box Agent") == 1 and "fixture-model" in snapshot
        assert "Cleared" not in snapshot and "Context usage" not in snapshot
        assert snapshot.splitlines()[3:] == ["", "❯ " + command]
    assert transcript_snapshots[-1] == ["/new"]


def test_new_conversation_resets_footer_usage_and_keeps_account(cli_fixture, monkeypatch):
    from box_agent import terminal_balance
    from box_agent.events import LLMOutputEvent
    from box_agent.terminal_directories import session_directories

    workspace, config, _ = cli_fixture
    shared = workspace.parent / "shared"
    shared.mkdir()
    requests = []
    snapshots = []
    inputs = iter(["/clear", "/new", "/context", "/exit"])
    original = CommandController.dispatch

    async def balance(session, scope):
        return 891

    async def spent(session, scope, session_id):
        requests.append(session_id)
        return 75 if session_id == "old-session" else 0

    async def dispatch(controller, text):
        assert session_directories(controller.session) == ((str(shared),) if text == "/clear" else ())
        assert controller.settings.permission_mode == "acceptEdits"
        if text == "/clear":
            controller.renderer.render(LLMOutputEvent(1, "", usage={
                "prompt_tokens": 100, "cached_tokens": 97, "completion_tokens": 5, "total_tokens": 105,
            }))
        snapshots.append((controller.session_id, controller.terminal._session_metrics(),
                          controller.usage.total.input_tokens, controller.terminal._office_points()))
        return await original(controller, text)

    class Terminal(cli_input.TerminalInput):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, input=pipe, output=DummyOutput())

        async def read(self, **kwargs):
            async def refreshed():
                while self._session_metrics()[0] == "—" or self._office_points() == "—":
                    await asyncio.sleep(0)

            await asyncio.wait_for(refreshed(), 3)
            return next(inputs)

    monkeypatch.setattr(terminal_balance, "terminal_models", SimpleNamespace(
        uses_local_office_login=lambda session: True, _client=lambda session: session,
        _catalog_scope=lambda client: 123,
    ))
    monkeypatch.setattr(terminal_balance, "_fetch", balance)
    monkeypatch.setattr(terminal_balance, "_fetch_consumed", spent)
    monkeypatch.setattr(CommandController, "dispatch", dispatch)
    monkeypatch.setattr(cli_input, "TerminalInput", Terminal)
    monkeypatch.setattr(sys, "argv", [
        "box-agent", "--config", str(config), "--workspace", str(workspace),
        "--session-id", "old-session", "--no-verify-api", "--no-sandbox",
        "--permission-mode", "acceptEdits", "--add-dir", str(shared),
    ])
    with create_pipe_input() as pipe:
        assert cli.main() == 0
    assert len(set(requests)) == 3
    assert requests == [row[0] for row in snapshots]
    assert [row[1:] for row in snapshots] == [
        (("75", 97), 100, "891"), (("0", None), 0, "891"), (("0", None), 0, "891"),
    ]
