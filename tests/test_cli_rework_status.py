"""通过 /status 的实际终端帧检查设置文件，而非只检查未裁剪的面板数据。"""

import asyncio
import sys
from types import SimpleNamespace

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent.cli_commands import CommandController, CommandOutcome
from box_agent.cli_input import PANEL_TEXT_KEY_HINT, TerminalInput
from box_agent.cli_screen import TerminalDisplay
from box_agent.cli_settings import CLISettings


@pytest.mark.parametrize("columns,rows,mode,configured", [
    (120, 40, "default", False),
    (120, 40, "fullscreen", True),
    (60, 40, "default", True),
    (60, 15, "fullscreen", True),
])
async def test_status_settings_files_in_terminal(tmp_path, monkeypatch, columns, rows, mode, configured):
    home = tmp_path / "用户"
    workspace = tmp_path / ("工作区" * 5)
    workspace.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(type(sys.stdin), "isatty", lambda self: True)
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda self: True)
    monkeypatch.setattr("box_agent.terminal_mcp.mcp_status", lambda config: [])
    files = [home / "config" / "cli-settings.json", home / "settings.json",
             workspace / ".box-agent" / "settings.json", workspace / ".box-agent" / "settings.local.json"]
    if configured:
        for path in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"private_key": "fixture-secret"}', encoding="utf-8")

    frames = asyncio.Queue()

    def capture(app):
        screen = app.renderer.last_rendered_screen
        if screen is not None:
            frames.put_nowait([
                "".join(screen.data_buffer[y][x].char for x in range(columns)).rstrip()
                for y in range(screen.height)
            ])

    async def next_frame(previous=None):
        while True:
            frame = await asyncio.wait_for(frames.get(), 3)
            if frame != previous:
                return frame

    output = DummyOutput()
    output.stdout = sys.stdout
    monkeypatch.setattr(output, "get_size", lambda: Size(rows=rows, columns=columns))
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        terminal = TerminalInput(
            workspace=workspace, history_path=home / "history", commands={}, theme="plain",
            input=pipe, output=output, display=TerminalDisplay(mode), todo_panel_formatter=lambda _: [],
        )
        track = terminal._track_activity

        def observe(app):
            app.after_render += capture
            return track(app)

        monkeypatch.setattr(terminal, "_track_activity", observe)
        session = SimpleNamespace(agent=SimpleNamespace(tools={}),
                                  config=SimpleNamespace(llm=SimpleNamespace(model="sample", provider="openai")))
        controller = CommandController(
            session=session, workspace=workspace, session_id="status-test", settings=CLISettings(),
            config_path=home / "config.yaml", terminal=terminal, renderer=None,
        )
        with terminal.display.running():
            assert terminal.display.mode == mode
            pending = asyncio.create_task(controller.dispatch("/status"))
            try:
                first = await next_frame()
                assert "Version:" in "".join(first) and PANEL_TEXT_KEY_HINT in first
                frame = first
                if rows == 15:
                    pipe.send_text("\x1b[B")
                    frame = await next_frame(first)
                    assert "Version:" not in "".join(frame) and "Session ID: status-test" in frame
                    pipe.send_text("\x1b[A")
                    assert await next_frame(frame) == first
                    pipe.send_text("\x1b[B" * 50)
                    frame = await next_frame(first)
                    assert str(files[-1]) in "".join(frame)
                elif configured:
                    text = "".join(frame)
                    assert "MCP servers: none" in text
                    assert "".join(f"Settings file: {path}" for path in files) in text
                else:
                    assert "Settings files: none" in frame
                assert "private_key" not in "".join(frame) and "fixture-secret" not in "".join(frame)
                assert "…" not in "".join(frame)
            finally:
                pipe.send_text("\x1b")
                assert await asyncio.wait_for(pending, 3) == CommandOutcome()
