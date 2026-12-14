"""U34：Ctrl+B 只转交当前运行的前台命令，保留主输入。"""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent.agent_run import AgentRunHandle
from box_agent.cli_input import TerminalInput
from box_agent.cli_screen import TerminalDisplay
from box_agent.run_control import RunControl


async def test_background_request_is_never_queued_or_sent_after_cancel():
    control = RunControl()
    handle = AgentRunHandle(SimpleNamespace(), _control=control)
    move = Mock(return_value=True)
    with control.own_foreground_command(move):
        assert handle.request_background() is False
    handle._runner_task = asyncio.current_task()
    assert handle.request_background() is False
    with control.own_foreground_command(move):
        move.assert_not_called()
        assert handle.request_background() is True
        control.request_cancel()
        assert handle.request_background() is False
    move.assert_called_once_with()


@pytest.mark.parametrize("mode", ["default", "fullscreen"])
async def test_ctrl_b_preserves_queued_draft_and_uses_current_run(tmp_path, monkeypatch, mode):
    monkeypatch.setattr(type(sys.stdin), "isatty", lambda self: True)
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda self: True)
    monkeypatch.setenv("TERM", "xterm")
    output = DummyOutput()
    with create_pipe_input() as pipe:
        terminal = TerminalInput(
            workspace=tmp_path, history_path=tmp_path / "history", commands={},
            input=pipe, output=output, theme="plain", todo_panel_formatter=lambda items: [],
            display=TerminalDisplay(mode))
        session = SimpleNamespace(run_handle=Mock())
        terminal.configure_host(request_background=lambda: session.run_handle.request_background())
        with create_app_session(input=pipe, output=output), terminal.display.running():
            assert terminal.display.mode == mode
            pipe.send_text("ab\x02c\r")
            assert await asyncio.wait_for(terminal.read(), 3) == "acb"
            session.run_handle.request_background.assert_not_called()
            for moved in (True, False):
                session.run_handle = Mock()
                session.run_handle.request_background.return_value = moved
                pipe.send_text("ab\x02c\r")
                assert await asyncio.wait_for(terminal.read(busy=True), 3) == "abc"
                session.run_handle.request_background.assert_called_once_with()
