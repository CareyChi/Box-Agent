"""全屏会话区：折行、滚动条与鼠标捕获。"""

import asyncio
from contextlib import contextmanager

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.application.current import set_app
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.mouse_events import MouseEventType

from box_agent.cli_screen import Screen, ScreenTranscript
from tests.test_cli_screen import (
    JUMP_HINT, RecordingOutput, _frame, _lines, _make_input, _mouse, _until,
)


@contextmanager
def _window(transcript, *, height=8, width=32, copy=None):
    output = RecordingOutput(height + 2, width)
    screen = Screen(output, transcript, copy=copy)
    bottom = Window(FormattedTextControl("input", focusable=True), height=1)
    with create_pipe_input() as pipe:
        app = Application(layout=Layout(screen.frame(bottom)), input=pipe,
                          output=screen.output, full_screen=True)
        with set_app(app):
            def render():
                app.layout.update_parents_relations()
                app.renderer.render(app, app.layout)
                app.after_render.fire()
                return _frame(app)[:-2]

            def mouse(kind, x, y):
                return app.renderer.mouse_handlers.mouse_handlers[y][x](_mouse(kind, x, y))

            yield render, mouse, output, screen._control


def test_bar_appears_only_on_visual_overflow_and_shares_no_text_cells():
    transcript = ScreenTranscript()
    transcript.write("abcdefghij\n\x1b[35m中文中文中\x1b[0m\n")
    block = transcript.add_block("short", "a\nb\nc")
    with _window(transcript, width=10, height=3) as (render, mouse, output, control):
        assert render() == ["abcdefghij", "中文中文中", "short"]
        transcript.toggle_block(block)
        assert render() == ["a        │", "b        │", "c        ┃"]
        cells = get_app().renderer._last_screen.data_buffer
        assert cells[2][9].style == "class:claude"
        assert cells[0][9].style == "class:subtle"
        mouse(MouseEventType.MOUSE_DOWN, 9, 0)
        mouse(MouseEventType.MOUSE_UP, 9, 0)
        assert render()[:2] == ["abcdefghi┃", "j        │"]
        output.rows = 5 + 2
        assert render() == ["abcdefghij", "中文中文中", "a", "b", "c"]
        assert control.following
        output.rows = 3 + 2
        transcript.toggle_block(block)
        assert render() == ["abcdefghij", "中文中文中", "short"]
        transcript.write("tail\n")
        assert render()[0] == "中       │"
        transcript.clear()
        assert render() == ["", "", ""]


def test_soft_wrapped_rows_drag_grip_and_text_selection_are_independent():
    transcript = ScreenTranscript()
    transcript.write("".join(chr(97 + i) * 10 for i in range(24)))
    copied = []
    with _window(transcript, width=11, copy=copied.append) as (render, mouse, _, control):
        rows = render()
        assert [row[-1] for row in rows] == list("│││││┃┃┃")
        assert rows[-1].startswith("x" * 10)
        mouse(MouseEventType.MOUSE_DOWN, 10, 6)
        mouse(MouseEventType.MOUSE_MOVE, 3, 3)
        rows = render()
        assert rows[0] == "g" * 10 + "│"
        assert [row[-1] for row in rows] == list("││┃┃┃│││")
        mouse(MouseEventType.MOUSE_UP, 5, 0)
        assert render()[0] == "a" * 10 + "┃"
        assert not control.following and not copied
        mouse(MouseEventType.MOUSE_DOWN, 1, 0)
        mouse(MouseEventType.MOUSE_MOVE, 10, 1)
        mouse(MouseEventType.MOUSE_UP, 10, 1)
        assert copied == ["a" * 9 + "b" * 10]
        mouse(MouseEventType.SCROLL_DOWN, 10, 0)
        assert render()[0].startswith("d" * 10)
        mouse(MouseEventType.MOUSE_DOWN, 10, 7)
        mouse(MouseEventType.MOUSE_UP, 10, 7)
        assert control.following and render()[-1].endswith("┃")


def test_offscreen_height_cache_handles_streaming_and_eviction():
    transcript = ScreenTranscript(max_lines=20)
    measured = []
    transcript.add_user_message(lambda width: measured.append(width) or "header", source_chars=6)
    transcript.write(_lines(18))
    with _window(transcript) as (render, mouse, _, control):
        render()
        for _ in range(5):
            transcript.write("x")
            render()
        assert measured == [31]
        control.scroll_home()
        assert render()[0].startswith("header")
        transcript.write("\nnew\n")
        assert render()[0].startswith("line0")
        mouse(MouseEventType.MOUSE_DOWN, 31, 0)
        mouse(MouseEventType.MOUSE_UP, 31, 7)
        assert render()[-1].startswith("new")


def test_lost_release_or_resize_during_drag_does_not_trap_next_click():
    transcript = ScreenTranscript()
    transcript.write(_lines(24))
    copied = []
    with _window(transcript, copy=copied.append) as (render, mouse, output, control):
        render()
        mouse(MouseEventType.MOUSE_DOWN, 31, 7)
        mouse(MouseEventType.MOUSE_MOVE, 12, 0)
        assert render()[0].startswith("line0 ")
        # 在终端外松开，下一次操作已经是新的文字拖选。
        mouse(MouseEventType.MOUSE_DOWN, 0, 1)
        mouse(MouseEventType.MOUSE_MOVE, 4, 1)
        mouse(MouseEventType.MOUSE_UP, 4, 1)
        assert copied == ["line1"]
        mouse(MouseEventType.MOUSE_DOWN, 31, 0)
        output.rows = 26
        assert render()[-1] == "line23" and control.following
        mouse(MouseEventType.MOUSE_DOWN, 0, 2)
        mouse(MouseEventType.MOUSE_MOVE, 4, 2)
        mouse(MouseEventType.MOUSE_UP, 4, 2)
        assert copied == ["line1", "line2"]


def test_sgr_drag_crosses_body_and_input_then_releases_and_follows(tmp_path, monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    monkeypatch.delenv("BOX_AGENT_DISABLE_MOUSE", raising=False)
    output = RecordingOutput(18, 50)

    async def exercise():
        app = terminal.session.app
        with terminal.display.running():
            print(_lines(120), end="")
            pending = asyncio.create_task(terminal.read())
            pipe.send_text("draft")
            await _until(lambda: "❯ draft" in _frame(app))
            rows = _frame(app)
            bottom = max(y + 1 for y, line in enumerate(rows) if line.endswith("┃"))
            pipe.send_text(f"\x1b[<0;50;{bottom}M\x1b[<32;12;1M")
            await _until(lambda: _frame(app)[0].startswith("line0 "))
            assert any(JUMP_HINT in row for row in _frame(app))
            print("appended")
            pipe.send_text("\x1b[<0;7;1m\x1b[<65;50;1M")
            await _until(lambda: _frame(app)[0].startswith("line3 "))
            pipe.send_text("\x1b[<0;50;1M\x1b[<32;10;18M\x1b[<0;10;18m")
            await _until(lambda: any(row.startswith("appended") for row in _frame(app)))
            assert not any(JUMP_HINT in row for row in _frame(app))
            pipe.send_text("\x1b[5~")
            await _until(lambda: any(JUMP_HINT in row for row in _frame(app)))
            pipe.send_text("\x1b[6~")
            await _until(lambda: any(row.startswith("appended") for row in _frame(app)))
            print("newest")
            await _until(lambda: any(row.startswith("newest") for row in _frame(app)))
            pipe.send_text("\r")
            assert await asyncio.wait_for(pending, 3) == "draft"

    with create_pipe_input() as pipe:
        terminal = _make_input(tmp_path, monkeypatch, pipe, output)
        asyncio.run(exercise())
