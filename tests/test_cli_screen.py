"""U28：全屏会话区组件 box_agent/cli_screen.py。"""

from __future__ import annotations

import sys
import threading

import pytest
from prompt_toolkit.application import Application
from prompt_toolkit.application.current import create_app_session, set_app
from prompt_toolkit.data_structures import Point, Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import DummyOutput

from box_agent.cli_screen import Screen, ScreenTranscript, TranscriptControl

JUMP_HINT = "Jump to bottom (ctrl+end)"


class RecordingOutput(DummyOutput):
    """记录进出备用屏与鼠标开关调用、固定尺寸的输出。"""

    def __init__(self, rows: int = 24, columns: int = 80) -> None:
        self.rows = rows
        self.columns = columns
        self.calls: list[str] = []
        self.written: list[str] = []

    def get_size(self) -> Size:
        return Size(rows=self.rows, columns=self.columns)

    def write(self, data: str) -> None:
        self.written.append(data)

    def write_raw(self, data: str) -> None:
        self.written.append(data)

    def enter_alternate_screen(self) -> None:
        self.calls.append("enter")

    def quit_alternate_screen(self) -> None:
        self.calls.append("quit")

    def enable_mouse_support(self) -> None:
        self.calls.append("mouse_on")

    def disable_mouse_support(self) -> None:
        self.calls.append("mouse_off")


def _entry_texts(transcript: ScreenTranscript) -> list[str]:
    return [entry.text for entry in transcript._entries]


def _rows(control: TranscriptControl, width: int = 80, height: int = 10) -> list[str]:
    content = control.create_content(width=width, height=height)
    return ["".join(text for _, text in content.get_line(i)) for i in range(content.line_count)]


def _render(transcript: ScreenTranscript, width: int = 80, height: int = 10) -> list[str]:
    return [row.rstrip() for row in _rows(TranscriptControl(transcript), width, height)]


def _styles(control: TranscriptControl, row: int, width: int = 40, height: int = 4) -> list[str]:
    content = control.create_content(width=width, height=height)
    return [style for style, _ in content.get_line(row)]


def _mouse(event_type: MouseEventType, x: int, y: int) -> MouseEvent:
    return MouseEvent(
        position=Point(x=x, y=y),
        event_type=event_type,
        button=MouseButton.LEFT,
        modifiers=frozenset(),
    )


def _lines(count: int) -> str:
    return "".join(f"line{index}\n" for index in range(count))


# ---- 缓冲区 ----


def test_buffer_bounds_total_characters_including_blocks_and_streaming_rows():
    transcript = ScreenTranscript(max_chars=12)
    transcript.write("old\n")
    block = transcript.add_block("abc", "12345")
    transcript.write("xy")
    assert _entry_texts(transcript) == ["abc", "xy"]
    transcript.update_block(block, "abc", "12345678")
    transcript.toggle_block(block)
    assert _entry_texts(transcript) == ["xy"]
    transcript.write("abcdefghijklmn")
    assert _entry_texts(transcript) == ["cdefghijklmn"]
    transcript.write("\rAB")
    assert _entry_texts(transcript) == ["ABefghijklmn"]
    transcript.clear()
    transcript.write("123456789012\n")
    assert _entry_texts(transcript) == ["123456789012"]


def test_streaming_wrap_cache_retains_only_latest_entry_version():
    transcript = ScreenTranscript()
    control = TranscriptControl(transcript)
    for index in range(48):
        transcript.write("a")
        assert _rows(control)[0] == "a" * (index + 1)
        assert len(control._wrap_cache) == 1


def test_unterminated_osc_overflow_does_not_swallow_future_messages():
    transcript = ScreenTranscript()
    transcript.write("prefix\x1b]0;")
    transcript.write("x" * 8192)
    transcript.write("\nnext message\n")
    assert not transcript._held
    first, second = _entry_texts(transcript)
    assert first.endswith("x" * 8192)
    assert second == "next message"


def test_write_keeps_partial_line_across_writes():
    transcript = ScreenTranscript()
    assert transcript.write("ab") == 2
    assert transcript.write("cd") == 2
    assert _entry_texts(transcript) == ["abcd"]
    transcript.write("ef\n")
    transcript.write("gh\n")
    assert _entry_texts(transcript) == ["abcdef", "gh"]


def test_carriage_return_overwrites_from_line_start():
    transcript = ScreenTranscript()
    transcript.write("abcdef\rxy\n")
    transcript.write("12345\r\n")
    transcript.write("old\rnew text\n")
    assert _entry_texts(transcript) == ["xycdef", "12345", "new text"]


def test_keeps_sgr_and_drops_other_control_sequences():
    transcript = ScreenTranscript()
    transcript.write("\x1b[2J\x1b[H\x1b[K\x1b[31mred\x1b[0m\x1b[1A\x1b[5C plain\n")
    transcript.write("tail\x1b")
    transcript.write("[32mgreen\x1b[0m\n")
    assert _entry_texts(transcript) == [
        "\x1b[31mred\x1b[0m plain",
        "tail\x1b[32mgreen\x1b[0m",
    ]
    control = TranscriptControl(transcript)
    assert "".join(text for _, text in control.create_content(40, 4).get_line(0)) == "red plain"
    assert any("ansired" in style for style in _styles(control, 0))
    assert "".join(text for _, text in control.create_content(40, 4).get_line(1)) == "tailgreen"
    assert any("ansigreen" in style for style in _styles(control, 1))


def test_style_continues_on_next_line_until_reset():
    transcript = ScreenTranscript()
    transcript.write("\x1b[31mone\ntwo\x1b[0m\nthree\n")
    control = TranscriptControl(transcript)
    assert any("ansired" in style for style in _styles(control, 1))
    assert _styles(control, 2) == [""]


def test_max_lines_drops_oldest_lines():
    transcript = ScreenTranscript(max_lines=3)
    transcript.write(_lines(6))
    assert _entry_texts(transcript) == ["line3", "line4", "line5"]


def test_file_like_surface():
    transcript = ScreenTranscript()
    assert transcript.isatty() is True
    assert transcript.encoding == "utf-8"
    assert transcript.flush() is None
    assert not hasattr(transcript, "fileno")


def test_on_change_called_for_every_mutation():
    transcript = ScreenTranscript()
    calls: list[int] = []
    transcript.on_change = lambda: calls.append(1)
    transcript.write("a\n")
    block = transcript.add_block("collapsed")
    transcript.update_block(block, "collapsed2")
    transcript.toggle_block(block)
    transcript.set_all_expanded(False)
    transcript.begin_message()
    transcript.clear()
    assert len(calls) == 7
    assert _entry_texts(transcript) == []


def test_concurrent_writes_keep_every_line():
    transcript = ScreenTranscript()

    def worker(tag: str) -> None:
        for index in range(100):
            transcript.write(f"{tag}{index}\n")

    threads = [threading.Thread(target=worker, args=(tag,)) for tag in "abcd"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    expected = [f"{tag}{index}" for tag in "abcd" for index in range(100)]
    assert sorted(_entry_texts(transcript)) == sorted(expected)


# ---- 折行 ----


def test_wraps_by_display_width_including_cjk():
    transcript = ScreenTranscript()
    transcript.write("中文测试中文测试中文\n")
    transcript.write("abcdefg\n")
    assert _render(transcript, width=10, height=5)[:3] == ["中文测试中", "文测试中文", "abcdefg"]


def test_short_content_sits_at_top_with_blank_below():
    transcript = ScreenTranscript()
    transcript.write("one\ntwo\n")
    assert _render(transcript, width=20, height=5) == ["one", "two", "", "", ""]


def test_partial_line_updates_after_render():
    transcript = ScreenTranscript()
    transcript.write("abc")
    control = TranscriptControl(transcript)
    assert _rows(control, 20, 3)[0] == "abc"
    transcript.write("def")
    assert _rows(control, 20, 3)[0] == "abcdef"
    transcript.write("\n")
    assert _rows(control, 20, 3)[0] == "abcdef"


# ---- 跟随与滚动 ----


def test_follows_bottom_and_freezes_when_scrolled_up():
    transcript = ScreenTranscript()
    transcript.write(_lines(20))
    control = TranscriptControl(transcript)
    assert _rows(control, 30, 5) == [f"line{index}" for index in range(15, 20)]
    assert control.following is True

    control.scroll_lines(-3)
    assert control.following is False
    rows = _rows(control, 30, 5)
    assert rows[:4] == ["line12", "line13", "line14", "line15"]
    assert rows[4] == " " * ((30 - len(JUMP_HINT)) // 2) + JUMP_HINT

    transcript.write("line20\n")
    assert _rows(control, 30, 5)[:4] == ["line12", "line13", "line14", "line15"]

    control.scroll_lines(2)
    assert control.following is False
    assert _rows(control, 30, 5)[0] == "line14"
    # 提示行占最后一行：最后一行内容位于倒数第二行时仍算离开底部，再滚一行才到底。
    control.scroll_lines(1)
    assert control.following is False
    assert _rows(control, 30, 5)[:4] == ["line15", "line16", "line17", "line18"]
    control.scroll_lines(1)
    assert control.following is True
    assert _rows(control, 30, 5) == [f"line{index}" for index in range(16, 21)]


def test_scroll_home_page_end_and_wheel():
    transcript = ScreenTranscript()
    transcript.write(_lines(20))
    control = TranscriptControl(transcript)
    control.create_content(width=20, height=5)

    control.scroll_page(-1)
    assert _rows(control, 20, 5)[0] == "line13"
    control.scroll_page(1)
    assert _rows(control, 20, 5)[0] == "line15"
    control.scroll_home()
    assert control.following is False
    assert _rows(control, 20, 5)[0] == "line0"
    control.scroll_end()
    assert control.following is True

    control.mouse_handler(_mouse(MouseEventType.SCROLL_UP, 0, 0))
    assert control.following is False
    assert _rows(control, 20, 5)[0] == "line12"
    control.mouse_handler(_mouse(MouseEventType.SCROLL_DOWN, 0, 0))
    assert control.following is True


def test_hint_line_shows_new_message_count_and_click_returns_to_bottom():
    transcript = ScreenTranscript()
    transcript.write(_lines(10))
    control = TranscriptControl(transcript)
    control.create_content(width=40, height=5)
    control.scroll_home()
    assert control.following is False
    assert control.unseen_messages == 0

    transcript.begin_message()
    transcript.begin_message()
    assert control.unseen_messages == 2
    hint = "2 new messages (ctrl+end)"
    assert _rows(control, 40, 5)[4] == " " * ((40 - len(hint)) // 2) + hint

    control.mouse_handler(_mouse(MouseEventType.MOUSE_DOWN, 0, 4))
    assert control.following is True
    assert control.unseen_messages == 0
    assert _rows(control, 40, 5) == [f"line{index}" for index in range(5, 10)]


# ---- 内容块 ----


def test_blocks_update_in_place_and_toggle():
    transcript = ScreenTranscript()
    transcript.write("before\n")
    block = transcript.add_block("collapsed", "line1\nline2")
    transcript.write("after\n")
    control = TranscriptControl(transcript)
    assert _rows(control, 40, 6)[:3] == ["before", "collapsed", "after"]

    transcript.update_block(block, "collapsed2", "x1\nx2")
    assert _rows(control, 40, 6)[:3] == ["before", "collapsed2", "after"]

    transcript.toggle_block(block)
    assert _rows(control, 40, 6)[:4] == ["before", "x1", "x2", "after"]

    transcript.set_all_expanded(False)
    assert _rows(control, 40, 6)[:3] == ["before", "collapsed2", "after"]
    transcript.set_all_expanded(True)
    assert _rows(control, 40, 6)[:4] == ["before", "x1", "x2", "after"]

    control.mouse_handler(_mouse(MouseEventType.MOUSE_DOWN, 1, 1))
    control.mouse_handler(_mouse(MouseEventType.MOUSE_UP, 1, 1))
    assert _rows(control, 40, 6)[:4] == ["before", "x1", "x2", "after"]
    control.mouse_handler(_mouse(MouseEventType.MOUSE_DOWN, 1, 1))
    control.mouse_handler(_mouse(MouseEventType.MOUSE_UP, 1, 1))
    assert _rows(control, 40, 6)[:3] == ["before", "collapsed2", "after"]


def test_only_double_clicks_within_one_result_toggle_and_drag_still_copies(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("box_agent.cli_screen.monotonic", lambda: now[0])
    transcript = ScreenTranscript()
    transcript.add_block("first", "first\nA")
    transcript.add_block("second", "second\nB\nC")
    copied = []
    control = TranscriptControl(transcript, copy=copied.append)

    def click(row, drag=False):
        control.mouse_handler(_mouse(MouseEventType.MOUSE_DOWN, 0, row))
        if drag:
            control.mouse_handler(_mouse(MouseEventType.MOUSE_MOVE, 2, row))
        control.mouse_handler(_mouse(MouseEventType.MOUSE_UP, 2 if drag else 0, row))
        return _rows(control)[:4]

    _rows(control)
    click(0)
    assert click(1)[:2] == ["first", "second"]
    now[0] += 1
    assert click(1)[:3] == ["first", "second", " "]
    click(1, drag=True)
    assert copied == ["sec"]
    assert click(1)[:3] == ["first", "second", " "]
    assert click(1) == ["first", "second", "B", "C"]
    click(3)
    assert click(3) == ["first", "second", " ", " "]


def test_block_without_expanded_text_stays_collapsed():
    transcript = ScreenTranscript()
    block = transcript.add_block("only collapsed")
    transcript.toggle_block(block)
    assert _render(transcript, width=40, height=3)[0] == "only collapsed"


# ---- 拖选复制 ----


@pytest.mark.parametrize("x1,x2,expected", [
    (2, 3, "文"), (3, 5, "文🦊"), (5, 6, "🦊e\u0301"), (7, 4, "🦊e\u0301尾"),
])
def test_drag_columns_copy_exactly_the_highlighted_wide_characters(x1, x2, expected):
    transcript = ScreenTranscript()
    transcript.write("中\x1b[32m文🦊\x1b[0me\u0301尾\n")
    copied = []
    control = TranscriptControl(transcript, copy=copied.append)
    control.create_content(12, 3)
    control.mouse_handler(_mouse(MouseEventType.MOUSE_DOWN, x1, 0))
    control.mouse_handler(_mouse(MouseEventType.MOUSE_MOVE, x2, 0))
    row = control.create_content(12, 3).get_line(0)
    assert "".join(text for style, text in row if "reverse" in style) == expected
    control.mouse_handler(_mouse(MouseEventType.MOUSE_UP, x2, 0))
    assert copied == [expected]


def test_drag_selection_copies_plain_text_without_soft_wrap_breaks():
    transcript = ScreenTranscript()
    transcript.write("\x1b[31m0123456789\x1b[0m\n")
    transcript.write("abc\n")
    copied: list[str] = []
    control = TranscriptControl(transcript, copy=copied.append)
    control.create_content(width=6, height=5)

    control.mouse_handler(_mouse(MouseEventType.MOUSE_DOWN, 0, 0))
    control.mouse_handler(_mouse(MouseEventType.MOUSE_MOVE, 1, 2))
    assert all("reverse" in style for style, _ in control.create_content(6, 5).get_line(0))
    assert all("reverse" in style for style, _ in control.create_content(6, 5).get_line(1))
    assert ["reverse" in style for style, _ in control.create_content(6, 5).get_line(2)] == [True, False]
    control.mouse_handler(_mouse(MouseEventType.MOUSE_UP, 1, 2))
    assert copied == ["0123456789\nab"]


def test_click_without_drag_copies_nothing():
    transcript = ScreenTranscript()
    transcript.write("abc\n")
    copied: list[str] = []
    control = TranscriptControl(transcript, copy=copied.append)
    control.create_content(width=20, height=3)
    control.mouse_handler(_mouse(MouseEventType.MOUSE_DOWN, 1, 0))
    control.mouse_handler(_mouse(MouseEventType.MOUSE_UP, 1, 0))
    assert copied == []


# ---- 备用屏与包装 output ----


def test_alternate_screen_enter_leave_and_wrapped_output():
    output = RecordingOutput()
    screen = Screen(output, ScreenTranscript())

    screen.output.enter_alternate_screen()
    screen.output.quit_alternate_screen()
    screen.leave()
    assert output.calls == []

    screen.enter()
    screen.enter()
    assert output.calls == ["enter"]
    screen.leave()
    screen.leave()
    assert output.calls == ["enter", "quit"]

    screen.output.write("data")
    assert output.written == ["data"]
    assert screen.output.get_size() == Size(rows=24, columns=80)


def test_suspended_leaves_and_reenters_with_mouse():
    output = RecordingOutput()
    screen = Screen(output, ScreenTranscript())
    screen.enter()
    with screen.suspended():
        assert output.calls == ["enter", "mouse_off", "quit"]
    assert output.calls == ["enter", "mouse_off", "quit", "enter", "mouse_on"]


def test_suspended_without_mouse_keeps_mouse_untouched():
    output = RecordingOutput()
    screen = Screen(output, ScreenTranscript(), mouse=False)
    screen.enter()
    with screen.suspended():
        assert output.calls == ["enter", "quit"]
    assert output.calls == ["enter", "quit", "enter"]


# ---- 整屏布局 ----


def _render_frame(bottom: Window) -> tuple[list[str], RecordingOutput]:
    transcript = ScreenTranscript()
    transcript.write("hello\nworld\n")
    output = RecordingOutput(rows=12, columns=40)
    screen = Screen(output, transcript)
    with create_pipe_input() as pipe:
        with create_app_session(input=pipe):
            app = Application(
                layout=Layout(screen.frame(bottom)),
                output=screen.output,
                full_screen=True,
            )
            with set_app(app):
                app.renderer.render(app, app.layout)
            data_buffer = app.renderer._last_screen.data_buffer
    rows = []
    for y in range(12):
        row = data_buffer.get(y, {})
        rows.append("".join(row[x].char for x in sorted(row) if row[x].char).rstrip())
    return rows, output


def test_bottom_container_with_exact_height_is_not_stretched():
    bottom = Window(FormattedTextControl("INPUT\nLINE2", focusable=True), height=2)
    rows, output = _render_frame(bottom)
    assert rows == ["hello", "world", "", "", "", "", "", "", "", "", "INPUT", "LINE2"]
    assert output.calls == []


def test_bottom_container_keeps_preferred_height():
    bottom = Window(FormattedTextControl("one\ntwo\nthree", focusable=True))
    rows, output = _render_frame(bottom)
    assert rows == ["hello", "world", "", "", "", "", "", "", "", "one", "two", "three"]
    assert output.calls == []


# ---- 按键 ----


def test_key_bindings_cover_scrolling_keys():
    screen = Screen(RecordingOutput(), ScreenTranscript())
    keys = {getattr(binding.keys[0], "value", binding.keys[0]) for binding in screen.key_bindings().bindings}
    assert keys == {"pageup", "pagedown", "c-home", "c-end", "c-l"}


# ---- 重定向 ----


def test_redirected_restores_streams_and_mirrors_without_application(capsys):
    transcript = ScreenTranscript()
    screen = Screen(RecordingOutput(), transcript)
    saved = (sys.stdout, sys.stderr)
    with screen.redirected():
        assert sys.stdout is transcript
        assert sys.stderr is transcript
        print("hello")
        screen.output.enter_alternate_screen()
        print("buffered")
        screen.output.quit_alternate_screen()
        print("direct")
    assert (sys.stdout, sys.stderr) == saved
    assert _entry_texts(transcript) == ["hello", "buffered", "direct"]
    assert capsys.readouterr().out == "hello\ndirect\n"


def test_redirected_restores_streams_on_error():
    transcript = ScreenTranscript()
    screen = Screen(RecordingOutput(), transcript)
    saved = (sys.stdout, sys.stderr)
    with pytest.raises(RuntimeError):
        with screen.redirected():
            raise RuntimeError("boom")
    assert (sys.stdout, sys.stderr) == saved
    assert transcript._mirror is None


def test_public_screen_copy_and_dynamic_user_row_width():
    copied = []
    transcript = ScreenTranscript()
    screen = Screen(RecordingOutput(), transcript, copy=copied.append)
    transcript.add_user_message(lambda width: f"❯ width={width}")
    control = screen.frame(Window()).get_children()[0].content
    assert _rows(control, 80, 5)[0] == "❯ width=80"
    assert _rows(control, 20, 5)[0] == "❯ width=20"
    control.mouse_handler(_mouse(MouseEventType.MOUSE_DOWN, 2, 0))
    control.mouse_handler(_mouse(MouseEventType.MOUSE_MOVE, 6, 0))
    control.mouse_handler(_mouse(MouseEventType.MOUSE_UP, 6, 0))
    assert copied == ["width"]


def _make_input(tmp_path, monkeypatch, pipe, output, *, tty=True, mode="fullscreen", **kwargs):
    from box_agent.cli_input import TerminalInput
    from box_agent.cli_screen import TerminalDisplay

    monkeypatch.setattr(type(sys.stdin), "isatty", lambda self: tty)
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda self: tty)
    return TerminalInput(
        workspace=tmp_path, history_path=tmp_path / "history",
        commands={"/help": "Show help", "/status": "Show status"},
        input=pipe, output=output, theme="plain",
        todo_panel_formatter=lambda entries: [], display=TerminalDisplay(mode), **kwargs,
    )


async def _until(predicate):
    import asyncio

    async def wait():
        while not predicate():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), 4)


def _frame(app):
    screen = app.renderer._last_screen
    if screen is None:
        return []
    return ["".join(screen.data_buffer[y][x].char for x in range(app.output.get_size().columns)).rstrip()
            for y in range(screen.height)]


@pytest.mark.parametrize("mode,tty,term,disabled", [
    ("default", True, "xterm", "0"),
    ("fullscreen", True, "dumb", "0"),
    ("fullscreen", True, "xterm", "1"),
    ("fullscreen", False, "xterm", "0"),
])
def test_classic_input_does_not_enter_alternate_screen(tmp_path, monkeypatch, mode, tty, term, disabled):
    import asyncio

    monkeypatch.setenv("TERM", term)
    monkeypatch.setenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", disabled)
    output = RecordingOutput()
    with create_pipe_input() as pipe:
        terminal = _make_input(tmp_path, monkeypatch, pipe, output, tty=tty, mode=mode)
        with create_app_session(input=pipe, output=output), terminal.display.running():
            assert terminal.display.mode == "default"
            pipe.send_text("classic\r")
            assert asyncio.run(terminal.read()) == "classic"
    assert output.calls == []


@pytest.mark.parametrize("mode,draft", [
    ("fullscreen", "草稿"),
    ("fullscreen", "第一行\n字"),
    ("default", ""),
])
def test_down_past_newest_history_restores_unsent_input(tmp_path, monkeypatch, mode, draft):
    """回看命令和普通历史，既不覆盖草稿，也不把草稿当成历史或前缀。"""
    import asyncio

    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    output = RecordingOutput(18, 60)

    async def exercise():
        with terminal.display.running():
            assert terminal.display.mode == mode
            buffer = terminal.session.default_buffer
            buffer.history.append_string("older")
            buffer.history.append_string("/help")
            pending = asyncio.create_task(terminal.read())
            await _until(lambda: buffer.working_index == 2)
            if draft:
                pipe.send_text(draft + ("\x1b[A" if "\n" in draft else "\x1b[D"))
                await _until(lambda: buffer.text == draft and buffer.cursor_position == 1)
            pipe.send_text("\x1b[A")
            await _until(lambda: buffer.text == "/help")
            assert not terminal._menu.open
            pipe.send_text("\x1b[A")
            await _until(lambda: buffer.text == "older")
            pipe.send_text("\x1b[B")
            await _until(lambda: buffer.text == "/help")
            pipe.send_text(" edited\x1b[B")
            await _until(lambda: buffer.text == draft)
            assert buffer.cursor_position == (1 if draft else 0)
            assert buffer.history.get_strings() == ["older", "/help"]
            pipe.send_text("X\x1b[A\x1b[B\r")
            assert await asyncio.wait_for(pending, 3) == draft[:1] + "X" + draft[1:]

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        terminal = _make_input(tmp_path, monkeypatch, pipe, output, mode=mode, pop_queued_message=lambda: None)
        asyncio.run(exercise())


@pytest.mark.parametrize("submitted", ["", "hello", "/status"])
def test_fullscreen_submit_never_flushes_a_collapsed_transcript(tmp_path, monkeypatch, submitted):
    """捕获真实输入的每次 flush，包括 Application 退出时 after_render 之前的收尾帧。"""
    import asyncio

    frames = []
    events = []

    class CapturedOutput(RecordingOutput):
        app = None

        def flush(self):
            if self.app and self.app.renderer.last_rendered_screen is not None:
                frames.append(_frame(self.app))

        def erase_down(self):
            if self.app and self.app.is_done:
                events.append("erase")

        def cursor_goto(self, row=0, column=0):
            if self.app and self.app.is_done:
                events.append("cursor")

    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    output = CapturedOutput(18, 60)

    async def exercise():
        with terminal.display.running():
            app = output.app = terminal.session.app
            print("conversation")
            pending = asyncio.create_task(terminal.read())
            if submitted:
                pipe.send_text(submitted)
                await _until(lambda: any(row.startswith("❯ " + submitted) for row in _frame(app)))
            else:
                await _until(lambda: "conversation" in _frame(app))
            pipe.send_text("\r")
            assert await asyncio.wait_for(pending, 3) == submitted
            assert frames
            assert all(frame[0] == "conversation" for frame in frames), frames[-1][:5]
            assert not events
            # 下次读入仍使用同一备用屏，正文与输入区各归原位。
            print("next")
            pending = asyncio.create_task(terminal.read())
            await _until(lambda: _frame(app)[:2] == ["conversation", "next"])
            assert _frame(app)[-4] == "─" * 60
            # 同一批键中预读的下次提交也不能闪过压缩帧。
            frames.clear()
            pipe.send_text("again\rthird\r")
            assert await asyncio.wait_for(pending, 3) == "again"
            assert await asyncio.wait_for(terminal.read(), 3) == "third"
            assert all(frame[:2] == ["conversation", "next"] for frame in frames)
            assert not events
        assert output.calls.count("enter") == output.calls.count("quit") == 1

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        terminal = _make_input(tmp_path, monkeypatch, pipe, output)
        asyncio.run(exercise())


@pytest.mark.parametrize("draft,expected,reverse", [
    ("a中b文z", "中b文", False),
    ("a中b\n文z", "中b\n文", True),
])
def test_right_click_copies_only_input_selection(tmp_path, monkeypatch, draft, expected, reverse):
    import asyncio
    from box_agent import terminal_utilities

    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    monkeypatch.delenv("BOX_AGENT_DISABLE_MOUSE", raising=False)
    output = RecordingOutput(18, 50)
    copied = []

    async def copy(text):
        copied.append(text)
        return {"copied": True, "characters": len(text)}

    monkeypatch.setattr(terminal_utilities, "copy_text", copy)

    async def exercise():
        app = terminal.session.app
        buffer = terminal.session.default_buffer
        with terminal.display.running():
            pending = asyncio.create_task(terminal.read(busy=True))
            pipe.send_text(f"\x1b[200~{draft}\x1b[201~")
            await _until(lambda: any("文z" in line for line in _frame(app)))
            rows = _frame(app)
            first = next(i for i, row in enumerate(rows, 1) if "❯ a中" in row)
            last = next(i for i, row in enumerate(rows, 1) if "文z" in row)
            # 从“中”之前拖到“文”之后，第二例反向跨行拖选。鼠标坐标按显示列计。
            start, end = f"4;{first}", f"{9 if first == last else 5};{last}"
            if reverse:
                start, end = end, start
            pipe.send_text(f"\x1b[<0;{start}M\x1b[<32;{end}M\x1b[<0;{end}m")
            await _until(lambda: buffer.selection_state is not None)
            assert buffer.document.selection_range() == (1, len(draft) - 1)
            assert not copied
            before = buffer.document
            pipe.send_text(f"\x1b[<2;{start}M\x1b[<2;{start}m")
            await _until(lambda: any(f"Copied {len(expected)} characters" in line for line in _frame(app)))
            assert copied == [expected]
            assert buffer.document == before
            pipe.send_text("\r")
            assert await asyncio.wait_for(pending, 3) == draft

    with create_pipe_input() as pipe:
        terminal = _make_input(tmp_path, monkeypatch, pipe, output)
        asyncio.run(exercise())


def test_fullscreen_prompt_selector_and_editor_share_a_single_screen(tmp_path, monkeypatch, capsys):
    import asyncio
    from box_agent import cli_editor, terminal_utilities

    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    monkeypatch.delenv("BOX_AGENT_DISABLE_MOUSE", raising=False)
    output = RecordingOutput(18, 50)
    dialogs = []
    copied = []
    original = Application.run_async

    async def capture(app, *args, **kwargs):
        if app is not terminal.session.app:
            dialogs.append(app)
        return await original(app, *args, **kwargs)

    async def editor(text):
        assert output.calls[-1] == "quit"
        assert text == "草稿"
        return "edited\n中文"

    async def copy(text):
        copied.append(text)
        return {"copied": True, "characters": len(text)}

    monkeypatch.setattr(Application, "run_async", capture)
    monkeypatch.setattr(cli_editor, "edit_text", editor)
    monkeypatch.setattr(terminal_utilities, "copy_text", copy)

    async def exercise():
        app = terminal.session.app
        with terminal.display.running():
            print("message")
            print("中😄文")
            pending = asyncio.create_task(terminal.read(busy=True))
            pipe.send_text("草稿")
            await _until(lambda: "❯ 草稿" in _frame(app))
            rows = _frame(app)
            assert rows[0] == "message"
            assert rows[-4:] == ["─" * 50, "❯ 草稿", "─" * 50, "  ⏸ manual mode · esc to interrupt"]
            assert rows[-8:-4] == ["", "working", "❯ queued", "  ⎿  Queued · ctrl+x ctrl+s to send now"]
            choice = asyncio.create_task(terminal.choose("Pick", [("one", "First"), ("two", "Second")]))
            await _until(lambda: dialogs and any("First" in line for line in _frame(dialogs[0])))
            rows = _frame(dialogs[0])
            assert rows[0] == "message"
            assert any("Second" in line for line in rows[-5:])
            assert not any("草稿" in line for line in rows)
            assert output.calls.count("enter") == 1 and "quit" not in output.calls
            pipe.send_text("2")
            assert await asyncio.wait_for(choice, 3) == "two"
            await _until(lambda: "❯ 草稿" in _frame(app))
            pipe.send_text("\x07")
            await _until(lambda: "❯ edited" in _frame(app))
            assert output.calls.count("enter") == 2 and output.calls.count("quit") == 1
            # 真实鼠标报告：首行第 1 到第 4 个字符。
            pipe.send_text("\x1b[<0;1;1M\x1b[<32;4;1M\x1b[<0;4;1m")
            await _until(lambda: any("Copied 4 characters" in line for line in _frame(app)))
            assert copied == ["mess"]
            assert ("Copied 4 characters").rjust(50) in _frame(app)
            # Window 已转换过鼠标坐标，宽字符不能二次折算。
            pipe.send_text("\x1b[<0;3;2M\x1b[<32;6;2M\x1b[<0;6;2m")
            await _until(lambda: len(copied) == 2)
            assert copied == ["mess", "😄文"]
            pipe.send_text("\r")
            assert await asyncio.wait_for(pending, 3) == "edited\n中文"
        assert output.calls.count("quit") == 2
        assert output.calls.count("mouse_on") and "mouse_off" in output.calls
        assert capsys.readouterr().out == ""

    with create_pipe_input() as pipe:
        terminal = _make_input(tmp_path, monkeypatch, pipe, output,
                               queued_messages=lambda: ["queued\nhidden"],
                               indicator=lambda: [("class:inactive", "working")])
        asyncio.run(exercise())


def test_switch_to_default_flushes_only_current_contents_to_primary_once(tmp_path, monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    output = RecordingOutput(15, 48)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        terminal = _make_input(tmp_path, monkeypatch, pipe, output)
        app = terminal.session.app
        renderer, erase_when_done = app.renderer, app.erase_when_done
        with terminal.display.running():
            print("first message")
            block = sys.stdout.add_block("pending", "details")
            sys.stdout.update_block(block, "finished", "new details")
            sys.stdout.toggle_block(block)
            terminal.display.switch("default")
            assert app.renderer is renderer
            assert app.erase_when_done == erase_when_done
            assert output.calls[-1] == "quit"
            assert "".join(output.written).splitlines() == ["first message", "new details"]
            terminal.display.switch("fullscreen")
            print("next")
            terminal.display.switch("default")
            assert "".join(output.written).splitlines() == ["first message", "new details", "next"]


def test_fullscreen_mouse_disabled_and_exit_restores_native_output(tmp_path, monkeypatch, capsys):
    import asyncio

    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setenv("BOX_AGENT_DISABLE_MOUSE", "1")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    output = RecordingOutput(15, 48)
    with create_pipe_input() as pipe:
        terminal = _make_input(tmp_path, monkeypatch, pipe, output)
        with pytest.raises(RuntimeError, match="aborted"):
            with terminal.display.running():
                print("not sent to primary scrollback")
                pipe.send_text("question\r")
                assert asyncio.run(terminal.read()) == "question"
                raise RuntimeError("aborted")
    print("restored")
    assert output.calls == ["enter", "quit"]
    assert capsys.readouterr().out == "restored\n"


def test_fullscreen_transcript_preserves_background_updates_and_prompt(tmp_path, monkeypatch):
    import asyncio
    from box_agent import cli, cli_transcript
    from box_agent.cli_renderer import TerminalRenderer
    from box_agent.events import ContentEvent

    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    output = RecordingOutput(18, 60)
    transcript = cli_transcript.Transcript()
    renderer = TerminalRenderer(theme="plain", transcript=transcript)

    async def exercise():
        app = terminal.session.app
        with terminal.display.running():
            renderer.render_user_echo("original")
            pending = asyncio.create_task(terminal.read(busy=True))
            pipe.send_text("保持输入")
            await _until(lambda: "❯ 保持输入" in _frame(app))
            pipe.send_text("\x0f")
            await _until(lambda: cli_transcript._active_view is not None)
            renderer.render(ContentEvent("live output\n"))
            await _until(lambda: "● live output" in cli_transcript._active_view.visible_lines())
            assert renderer._screen() is sys.stdout
            pipe.send_text("q")
            await _until(lambda: cli_transcript._active_view is None and "● live output" in _frame(app))
            assert "❯ original" in _frame(app)
            assert "❯ 保持输入" in _frame(app)
            assert output.calls.count("enter") == 1 and "quit" not in output.calls
            pipe.send_text("\r")
            assert await asyncio.wait_for(pending, 3) == "保持输入"
        assert output.calls.count("quit") == 1

    with create_pipe_input() as pipe:
        terminal = _make_input(tmp_path, monkeypatch, pipe, output,
                               toggle_details=lambda: cli._open_transcript_view(renderer, terminal))
        asyncio.run(exercise())


def test_tool_preview_receives_real_double_clicks_and_survives_ctrl_o(tmp_path, monkeypatch):
    import asyncio
    from box_agent import cli, cli_transcript
    from box_agent.cli_renderer import TerminalRenderer
    from box_agent.events import ToolCallResult, ToolCallStart

    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("BOX_AGENT_DISABLE_ALTERNATE_SCREEN", raising=False)
    monkeypatch.delenv("BOX_AGENT_DISABLE_MOUSE", raising=False)
    output = RecordingOutput(18, 60)
    renderer = TerminalRenderer(theme="plain", transcript=cli_transcript.Transcript())

    def double_click(row):
        pipe.send_text(f"\x1b[<0;7;{row}M\x1b[<0;7;{row}m" * 2)

    async def exercise():
        app = terminal.session.app
        with terminal.display.running():
            for key in ("A", "B"):
                renderer.render(ToolCallStart(key, "web_search", {"query": key}))
                renderer.render(ToolCallResult(key, "web_search", True, f"item-{key}\ndetail-{key}"))
            pending = asyncio.create_task(terminal.read())
            pipe.send_text("草稿")
            await _until(lambda: "❯ 草稿" in _frame(app))
            assert _frame(app)[:4] == [
                "● Web Search(A)", "  ⎿  item-A…", "● Web Search(B)", "  ⎿  item-B…",
            ]
            double_click(2)
            await _until(lambda: "     detail-A" in _frame(app))
            assert "  ⎿  item-B…" in _frame(app)
            pipe.send_text("\x0f")
            await _until(lambda: cli_transcript._active_view is not None and
                         "     detail-B" in cli_transcript._active_view.visible_lines())
            pipe.send_text("q")
            await _until(lambda: cli_transcript._active_view is None and "     detail-A" in _frame(app))
            assert "  ⎿  item-B…" in _frame(app)
            double_click(3)
            await _until(lambda: "  ⎿  item-A…" in _frame(app))
            assert "     detail-A" not in _frame(app)
            pipe.send_text("\r")
            assert await asyncio.wait_for(pending, 3) == "草稿"

    with create_pipe_input() as pipe:
        terminal = _make_input(tmp_path, monkeypatch, pipe, output,
                               toggle_details=lambda: cli._open_transcript_view(renderer, terminal))
        asyncio.run(exercise())
