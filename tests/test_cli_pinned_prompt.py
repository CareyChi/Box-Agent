"""全屏会话窗口：按视口定位轮次，单行置顶并回跳至原始消息。"""

import asyncio

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.utils import get_cwidth

from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_screen import ScreenTranscript, TranscriptControl
from box_agent.cli_theme import resolve_theme
from box_agent.cli_transcript import Transcript
from tests.test_cli_screen import (
    JUMP_HINT, RecordingOutput, _frame, _lines, _make_input, _mouse, _rows, _until,
)


def test_message_margins_cover_welcome_multiline_adjacent_and_streamed_output():
    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    renderer = TerminalRenderer(theme="plain", output=stream)
    stream.add_user_message(lambda w: "welcome")
    renderer.render_user_echo("用户\n第二行", replayed=True)
    stream.write("ans")
    stream.write("wer\n\n")
    renderer.render_user_echo("next")
    renderer.render_user_echo("again")
    stream.add_block("result", "result\ndetails")
    assert _rows(control, 30, 12) == [
        "welcome", " ", "❯ 用户", "  第二行", " ", "answer", " ", "❯ next", " ", "❯ again", " ", "result",
    ]


def test_command_echo_is_a_user_bar_with_context_attached_and_no_phantom_clear_row():
    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    renderer = TerminalRenderer(theme="plain", output=stream)
    renderer.render_command_echo("/version")
    stream.write("v1\n")
    renderer.render_command_echo("/context")
    stream.write("  ⎿  Context usage\n")
    assert _rows(control, 36, 6) == ["❯ /version", " ", "v1", " ", "❯ /context", "  ⎿  Context usage"]
    stream.clear()
    renderer.render_command_echo("/clear")
    assert _rows(control, 36, 10) == ["❯ /clear"] + [" "] * 9


def test_command_echo_keeps_sensitive_values_out_of_screen_and_transcript():
    transcript = Transcript()
    stream = ScreenTranscript()
    renderer = TerminalRenderer(theme="plain", output=stream, transcript=transcript)
    for value in ("/login --token sensitive-value", "/mcp add x sensitive-value",
                  "/settings set api_key sensitive-value", "/unknown --token sensitive-value"):
        renderer.render_command_echo(value)
    assert "sensitive-value" not in "\n".join(_rows(TranscriptControl(stream), 50, 20))
    assert len(transcript.entries) == 4
    assert all("sensitive-value" not in entry.payload for entry in transcript.entries)


def test_pinned_user_belongs_to_top_visible_turn_and_click_reveals_original():
    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    renderer = TerminalRenderer(theme="plain", output=stream)
    stream.write("welcome\n")
    renderer.render_user_echo("先前\r\n第一条", replayed=True)
    stream.write(_lines(5))
    renderer.render_user_echo("现在")
    stream.write(_lines(12))

    def view():
        return _rows(control, 40, 9)

    assert view()[0] == "❯ 现在"
    control.scroll_home()
    control.scroll_lines(3)
    assert view()[:3] == ["  第一条", " ", "line0"]  # 多行原文尚未完全移出。
    control.scroll_lines(2)
    assert view()[:8] == ["❯ 先前 第一条", "line1", "line2", "line3", "line4", " ", "❯ 现在", " "]
    assert view()[-1].strip() == JUMP_HINT
    renderer.render_user_echo("最新")
    assert view()[0] == "❯ 先前 第一条"
    assert control.unseen_messages == 1

    for kind in (MouseEventType.MOUSE_DOWN, MouseEventType.MOUSE_UP):
        control.mouse_handler(_mouse(kind, 30, 0))
    assert view()[:4] == ["❯ 先前", "  第一条", " ", "line0"]
    assert not control.following
    assert control.unseen_messages == 1
    control.scroll_end()
    assert view()[-1] == "❯ 最新"
    assert control.following


def test_jump_after_viewport_grows_keeps_the_message_at_the_very_top():
    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    stream.write("before\n")
    renderer = TerminalRenderer(theme="plain", output=stream)
    renderer.render_user_echo("question")
    stream.write(_lines(8))
    _rows(control, 30, 4)
    control.scroll_lines(-1)
    assert _rows(control, 30, 15)[0] == "❯ question"
    control.mouse_handler(_mouse(MouseEventType.MOUSE_DOWN, 0, 0))
    assert _rows(control, 30, 15)[:3] == ["❯ question", " ", "line0"]


def test_no_phantom_prompt_for_welcome_trimmed_or_cleared_input_and_one_row():
    stream = ScreenTranscript(max_lines=6)
    control = TranscriptControl(stream)
    stream.add_user_message(lambda w: "welcome")
    stream.write(_lines(4))
    assert _rows(control, 20, 3) == ["line1", "line2", "line3"]
    renderer = TerminalRenderer(theme="plain", output=stream)
    renderer.render_user_echo("user")
    stream.write(_lines(4))
    assert _rows(control, 20, 3) == ["❯ user", "line2", "line3"]
    assert _rows(control, 20, 1) == ["line3"]
    stream.write("tail\n")
    assert _rows(control, 20, 3) == ["line2", "line3", "tail"]
    renderer.render_user_echo("another")
    stream.clear()
    stream.write(_lines(4))
    assert _rows(control, 20, 2) == ["line2", "line3"]


def test_first_row_of_next_turn_does_not_hide_the_previous_tail():
    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    renderer = TerminalRenderer(theme="plain", output=stream)
    renderer.render_user_echo("earlier")
    stream.write("tail\n\n")
    renderer.render_user_echo("next")
    stream.write("answer\n")
    assert _rows(control, 30, 5) == ["tail", " ", "❯ next", " ", "answer"]


def test_prompt_clips_to_cells_while_body_keeps_its_copy_coordinates():
    stream = ScreenTranscript()
    copied = []
    control = TranscriptControl(stream, copy=copied.append)
    renderer = TerminalRenderer(theme="plain", output=stream)
    renderer.render_user_echo("文e\u0301字第二部分\n后续")
    stream.write("甲\n乙\n丙\n丁\n")
    for width in range(1, 16):
        rows = _rows(control, width, 3)
        assert len(rows) == 3
        assert get_cwidth(rows[0]) <= width
        if width >= 5:
            assert rows[0].endswith("...")
    assert _rows(control, 9, 3) == ["❯ 文e\u0301...", "丙", "丁"]
    for kind, y in [(MouseEventType.MOUSE_DOWN, 1), (MouseEventType.MOUSE_MOVE, 2),
                    (MouseEventType.MOUSE_UP, 2)]:
        control.mouse_handler(_mouse(kind, 1, y))
    assert copied == ["丙\n丁"]
    assert _rows(control, 40, 3)[0] == "❯ 文e\u0301字第二部分 后续"


@pytest.mark.parametrize("name", ["dark", "light", "plain"])
def test_pinned_prompt_reuses_user_row_in_each_theme(name):
    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    theme = resolve_theme(name, env={"COLORTERM": "truecolor"}, color=True)
    renderer = TerminalRenderer(theme=theme, output=stream)
    renderer.render_user_echo("question")
    original = control.create_content(20, 4).get_line(0)
    stream.write(_lines(4))
    assert control.create_content(20, 4).get_line(0) == original


def test_pipe_mouse_hover_then_jump_keeps_draft_and_does_not_duplicate(tmp_path, monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    monkeypatch.delenv("BOX_AGENT_DISABLE_MOUSE", raising=False)
    output = RecordingOutput(18, 50)
    theme = resolve_theme("dark", env={"COLORTERM": "truecolor"}, color=True)
    renderer = TerminalRenderer(theme=theme)

    async def exercise():
        app = terminal.session.app

        def first_style():
            return app.renderer._last_screen.data_buffer[0][0].style

        with terminal.display.running():
            renderer.render_user_echo("提问\n第二行")
            print(_lines(40), end="")
            pending = asyncio.create_task(terminal.read(busy=True))
            pipe.send_text("草稿")
            await _until(lambda: "❯ 草稿" in _frame(app))
            assert _frame(app)[0].startswith("❯ 提问 第二行")
            assert theme.hex("userMessageBackground") in first_style()
            pipe.send_text("\x1b[<35;40;1M")
            await _until(lambda: theme.hex("userMessageHoverBackground") in first_style())
            pipe.send_text("\x1b[<35;4;2M")
            await _until(lambda: theme.hex("userMessageBackground") in first_style())
            pipe.send_text("\x1b[<0;40;1M\x1b[<0;40;1m")
            await _until(lambda: _frame(app)[3].startswith("line0"))
            rows = _frame(app)
            assert rows[0].startswith("❯ 提问") and "第二行" not in rows[0]
            assert rows[1].startswith("  第二行")
            assert not rows[2].strip(" │┃")
            assert any(JUMP_HINT in row for row in rows)
            pipe.send_text("\r")
            assert await asyncio.wait_for(pending, 3) == "草稿"

    with create_pipe_input() as pipe:
        terminal = _make_input(tmp_path, monkeypatch, pipe, output)
        asyncio.run(exercise())
