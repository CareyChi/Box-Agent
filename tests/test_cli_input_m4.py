"""W1：输入框接入 M4 的按键与组件接口（ui.md §3.1、§5.7）。

编辑器用本机 Python 脚本代替（不弹窗口），剪贴板用替身（不读真实剪贴板）。
"""

from __future__ import annotations

import asyncio
import base64
import sys
import threading
from types import SimpleNamespace

import pytest
from prompt_toolkit.application import Application
from prompt_toolkit.data_structures import Size
from prompt_toolkit.enums import EditingMode
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.key_binding.vi_state import InputMode
from prompt_toolkit.output import DummyOutput

from box_agent import cli, cli_clipboard, cli_input
from box_agent.api.input import UserInput
from box_agent.cli_clipboard import ClipboardUnavailable, PastedImages
from box_agent.cli_input import (
    KEYBINDINGS,
    SELECTOR_KEY_HINT,
    SHORTCUT_PANEL_ITEMS,
    LegacyCommandInput,
    PanelTab,
    TerminalInput,
    format_shortcuts_panel,
)


class FixedSizeOutput(DummyOutput):
    """固定列数的终端输出。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__()
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


class TtyStream:
    """交互终端替身的标准输出：记录写出的内容。"""

    def __init__(self) -> None:
        self.data = ""
        self.flushes = 0

    def isatty(self) -> bool:
        return True

    def write(self, data: str) -> None:
        self.data += data

    def flush(self) -> None:
        self.flushes += 1


class InteractiveOutput(FixedSizeOutput):
    """交互终端替身：控制序列写到 stdout。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__(columns)
        self.stdout = TtyStream()

    def write_raw(self, data: str) -> None:
        self.stdout.write(data)

    def flush(self) -> None:
        self.stdout.flush()


class RecordingOutput(FixedSizeOutput):
    """非交互输出：记录是否被写入。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__(columns)
        self.written: list[str] = []

    def write_raw(self, data: str) -> None:
        self.written.append(data)


def make_terminal(tmp_path, pipe, *, columns: int = 80, output=None, **kwargs) -> TerminalInput:
    kwargs.setdefault("commands", {})
    return TerminalInput(
        workspace=tmp_path,
        history_path=tmp_path / "history",
        theme="dark",
        input=pipe,
        output=output if output is not None else FixedSizeOutput(columns),
        todo_panel_formatter=lambda items: [],
        **kwargs,
    )


async def wait_until(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("输入状态未在预期时间内更新")


async def wait_for_frame(frames, predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if frames and predicate(frames[-1]):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("选择器状态未在预期时间内更新")


def fragments_text(fragments) -> str:
    return "".join(text for _, text in fragments)


def footer_text(terminal: TerminalInput) -> str:
    return fragments_text(terminal._footer_fragments())


def inner_lines(text: str) -> list[str]:
    """取选择器顶线下方的正文。"""

    top, *lines = text.splitlines()
    assert set(top) == {"▔"}
    return lines


def record_frames(monkeypatch) -> list[list[tuple[str, str]]]:
    """记录选择器每次渲染的片段；frames[-1] 是当前帧。"""

    frames: list[list[tuple[str, str]]] = []
    original = cli_input.format_selector_fragments

    def spy(*args, **kwargs):
        fragments = original(*args, **kwargs)
        frames.append(fragments)
        return fragments

    monkeypatch.setattr(cli_input, "format_selector_fragments", spy)
    return frames


def buffer_text(terminal: TerminalInput) -> str:
    return terminal.session.default_buffer.text


def fast_escape(terminal: TerminalInput) -> None:
    """让 Esc 前缀的按键序列立即定案，不等待默认的 0.5 秒。"""

    terminal.session.app.ttimeoutlen = 0.01
    terminal.session.app.timeoutlen = 0.01


def vim_input_mode(terminal: TerminalInput) -> InputMode:
    return terminal.session.app.vi_state.input_mode


APPEND_SCRIPT = r"""
import sys
from pathlib import Path

path = Path(sys.argv[1])
path.write_text(path.read_text(encoding="utf-8") + " edited\n", encoding="utf-8")
"""

FAIL_SCRIPT = "import sys\nsys.exit(3)\n"


def use_editor(monkeypatch, tmp_path, body: str) -> None:
    """把编辑器换成本机 Python 脚本。"""

    script = tmp_path / "editor.py"
    script.write_text(body, encoding="utf-8")
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setenv("EDITOR", f'"{sys.executable}" "{script}"')


def fake_clipboard(monkeypatch, result) -> list[threading.Thread]:
    """剪贴板替身：返回固定结果（或抛出给定异常），并记录调用所在的线程。"""

    threads: list[threading.Thread] = []

    def read_clipboard_image():
        threads.append(threading.current_thread())
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(cli_clipboard, "read_clipboard_image", read_clipboard_image)
    return threads


# ---------------------------------------------------------------------------
# 外部编辑器：Ctrl+G、Ctrl+X Ctrl+E
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sequence", ["\x07", "\x18\x05"])
def test_editor_replaces_the_input_without_submitting(tmp_path, monkeypatch, sequence):
    use_editor(monkeypatch, tmp_path, APPEND_SCRIPT)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("draft")
        await wait_until(lambda: buffer_text(terminal) == "draft")
        pipe.send_text(sequence)
        await wait_until(lambda: buffer_text(terminal) == "draft edited")
        assert not pending.done()
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "draft edited"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_editor_failure_keeps_the_input_and_shows_one_line(tmp_path, monkeypatch):
    use_editor(monkeypatch, tmp_path, FAIL_SCRIPT)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("draft")
        await wait_until(lambda: buffer_text(terminal) == "draft")
        pipe.send_text("\x07")
        await wait_until(lambda: "Editor exited with code 3" in footer_text(terminal))
        assert buffer_text(terminal) == "draft"
        assert not pending.done()
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "draft"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 图片粘贴：Alt+V、Ctrl+V
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sequence", ["\x1bv", "\x16"])
def test_paste_inserts_the_placeholder_at_the_cursor_and_submits_the_image(
    tmp_path, monkeypatch, sequence
):
    image = b"\x89PNG fake image bytes"
    threads = fake_clipboard(monkeypatch, image)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        assert isinstance(terminal.pasted_images, PastedImages)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("look\x1b[D")
        await wait_until(lambda: terminal.session.default_buffer.cursor_position == 3)
        pipe.send_text(sequence)
        await wait_until(lambda: buffer_text(terminal) == "loo[Image #1]k")
        assert threads and all(thread is not threading.main_thread() for thread in threads)
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)
        assert isinstance(result, UserInput)
        assert result.user_text == "loo[Image #1]k"
        assert [block["type"] for block in result.blocks] == ["text", "image"]
        assert result.blocks[1]["mimeType"] == "image/png"
        assert result.blocks[1]["data"] == base64.b64encode(image).decode("ascii")

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_paste_without_an_image_shows_the_notice(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, None)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x1bv")
        await wait_until(lambda: "No image found in clipboard" in footer_text(terminal))
        assert buffer_text(terminal) == ""
        assert not pending.done()
        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_paste_reports_an_unavailable_clipboard(tmp_path, monkeypatch):
    fake_clipboard(
        monkeypatch,
        ClipboardUnavailable("Reading clipboard images on Linux requires wl-paste or xclip"),
    )

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x16")
        await wait_until(
            lambda: "Reading clipboard images on Linux requires wl-paste or xclip"
            in footer_text(terminal)
        )
        assert buffer_text(terminal) == ""
        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_removing_the_placeholder_submits_plain_text(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("keep ")
        await wait_until(lambda: buffer_text(terminal) == "keep ")
        pipe.send_text("\x16")
        await wait_until(lambda: buffer_text(terminal) == "keep [Image #1]")
        pipe.send_text("\x7f" * len("[Image #1]"))
        await wait_until(lambda: buffer_text(terminal) == "keep ")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "keep "

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_more_than_twenty_images_is_reported_and_keeps_the_draft(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        for count in range(1, 22):
            pipe.send_text("\x16")
            await wait_until(lambda: buffer_text(terminal).count("[Image #") == count)
        draft = buffer_text(terminal)
        pipe.send_text("\r")
        await wait_until(lambda: "Too many pasted images (max 20)" in footer_text(terminal))
        assert not pending.done()
        assert buffer_text(terminal) == draft
        pipe.send_text("\x7f" * len("[Image #21]"))
        await wait_until(lambda: buffer_text(terminal).count("[Image #") == 20)
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)
        assert isinstance(result, UserInput)
        assert len(result.blocks) == 21

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_input_queued_during_a_run_carries_the_image(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        pipe.send_text("queued \x16")
        await wait_until(lambda: buffer_text(terminal) == "queued [Image #1]")
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)
        assert isinstance(result, UserInput)
        assert result.user_text == "queued [Image #1]"
        assert [block["type"] for block in result.blocks] == ["text", "image"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# vim 模式
# ---------------------------------------------------------------------------


def test_vim_mode_starts_each_round_in_insert_and_labels_the_footer(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        assert terminal.session.editing_mode == EditingMode.VI
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        assert vim_input_mode(terminal) == InputMode.INSERT
        assert footer_text(terminal).strip().startswith("-- INSERT --")
        fast_escape(terminal)
        pipe.send_text("hello")
        await wait_until(lambda: buffer_text(terminal) == "hello")
        pipe.send_text("\x1b")
        await wait_until(lambda: vim_input_mode(terminal) == InputMode.NAVIGATION)
        assert "-- INSERT --" not in footer_text(terminal)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "hello"

        # 新一轮输入从 INSERT 开始
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        assert vim_input_mode(terminal) == InputMode.INSERT
        assert footer_text(terminal).strip().startswith("-- INSERT --")
        pipe.send_text("second\r")
        assert await asyncio.wait_for(pending, 2) == "second"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_vim_insert_escape_only_returns_to_normal(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        pipe.send_text("draft")
        await wait_until(lambda: buffer_text(terminal) == "draft")
        pipe.send_text("\x1b")
        await wait_until(lambda: vim_input_mode(terminal) == InputMode.NAVIGATION)
        assert not pending.done()
        assert buffer_text(terminal) == "draft"
        assert terminal._last_escape == 0.0
        # NORMAL 中的 Esc 按现有行为：运行中中断
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) == "/stop"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_vim_double_escape_only_applies_in_normal(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("draft")
        await wait_until(lambda: buffer_text(terminal) == "draft")
        pipe.send_text("\x1b\x1b")
        await wait_until(lambda: vim_input_mode(terminal) == InputMode.NAVIGATION)
        await asyncio.sleep(0.1)
        assert buffer_text(terminal) == "draft"
        assert not pending.done()
        # NORMAL 中 Esc Esc：清空输入；空输入时打开 /rewind
        pipe.send_text("\x1b\x1b")
        await wait_until(lambda: buffer_text(terminal) == "")
        assert not pending.done()
        pipe.send_text("\x1b\x1b")
        assert await asyncio.wait_for(pending, 2) == "/rewind"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_vim_insert_alt_v_pastes_the_image(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("look\x1bv")
        await wait_until(lambda: buffer_text(terminal) == "look[Image #1]")
        assert vim_input_mode(terminal) == InputMode.INSERT
        assert not pending.done()
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)
        assert isinstance(result, UserInput)
        assert result.user_text == "look[Image #1]"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_vim_insert_alt_p_opens_the_model_selector(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("draft")
        await wait_until(lambda: buffer_text(terminal) == "draft")
        pipe.send_text("\x1bp")
        assert await asyncio.wait_for(pending, 2) == "/model"
        assert terminal._draft == "draft"
        assert vim_input_mode(terminal) == InputMode.INSERT

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_vim_insert_alt_enter_inserts_a_newline(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("ab\x1b\rcd")
        await wait_until(lambda: buffer_text(terminal) == "ab\ncd")
        assert vim_input_mode(terminal) == InputMode.INSERT
        assert not pending.done()
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "ab\ncd"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_vim_normal_uses_vi_keys_and_enter_submits_in_both_modes(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("hello")
        await wait_until(lambda: buffer_text(terminal) == "hello")
        pipe.send_text("\x1b")
        await wait_until(lambda: vim_input_mode(terminal) == InputMode.NAVIGATION)
        pipe.send_text("0x")
        await wait_until(lambda: buffer_text(terminal) == "ello")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "ello"

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("second\r")
        assert await asyncio.wait_for(pending, 2) == "second"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_set_editor_mode_normal_takes_effect_immediately(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("abc")
        await wait_until(lambda: buffer_text(terminal) == "abc")
        pipe.send_text("\x1b")
        await wait_until(lambda: vim_input_mode(terminal) == InputMode.NAVIGATION)
        terminal.set_editor_mode("normal")
        assert terminal.session.editing_mode == EditingMode.EMACS
        assert "-- INSERT --" not in footer_text(terminal)
        # 默认键位下 x 是普通字符；vim NORMAL 下它会删除字符
        pipe.send_text("x")
        await wait_until(lambda: buffer_text(terminal) == "abxc")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "abxc"
        with pytest.raises(ValueError):
            terminal.set_editor_mode("emacs")

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_menu_and_selector_keys_are_unchanged_in_vim_mode(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={"/model": "Choose model"})
        terminal.set_editor_mode("vim")
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/mod")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "/model"

        pending = asyncio.create_task(terminal.choose("Pick", [("a", "Alpha"), ("b", "Beta")]))
        await wait_for_frame(frames, lambda frame: "❯ 1. Alpha" in fragments_text(frame))
        pipe.send_text("\x1b[B")
        await wait_for_frame(frames, lambda frame: "❯ 2. Beta" in fragments_text(frame))
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "b"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# Ctrl+Z 与 Ctrl+_
# ---------------------------------------------------------------------------


def test_ctrl_z_suspends_only_on_macos_and_linux(tmp_path, monkeypatch):
    suspended: list[bool] = []
    monkeypatch.setattr(Application, "suspend_to_background", lambda self: suspended.append(True))

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("draft\x1a")
        await wait_until(lambda: buffer_text(terminal) == "draft")
        await asyncio.sleep(0.1)
        assert suspended == ([] if sys.platform == "win32" else [True])
        assert not pending.done()
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "draft"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


@pytest.mark.parametrize("mode", ["normal", "vim"])
def test_ctrl_underscore_undoes_the_last_edit(tmp_path, mode):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode(mode)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("abc")
        await wait_until(lambda: buffer_text(terminal) == "abc")
        pipe.send_text("\x1f")
        await wait_until(lambda: buffer_text(terminal) == "ab")
        pipe.send_text("kept\r")
        assert await asyncio.wait_for(pending, 2) == "abkept"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 快捷键面板
# ---------------------------------------------------------------------------


def test_shortcut_panel_and_keybindings_list_the_new_keys():
    panel = fragments_text(format_shortcuts_panel(100))
    for item in ("ctrl+g to edit in $EDITOR", "alt+v to paste images", "ctrl+shift+_ to undo"):
        assert item in SHORTCUT_PANEL_ITEMS
        assert item in panel
    assert {"Ctrl+G", "Alt+V", "Ctrl+_"} <= set(KEYBINDINGS)


# ---------------------------------------------------------------------------
# choose 的说明行与按键提示
# ---------------------------------------------------------------------------


def test_choose_renders_description_lines_and_replaces_the_key_hint(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, columns=40)
        pending = asyncio.create_task(terminal.choose(
            "Rewind",
            [("current", "(current)"), ("0", "first prompt")],
            current="current",
            description=[
                "Restore the code and/or conversation to the point before…",
                "│ first prompt",
            ],
            hint="↑/↓ to navigate · enter to continue · esc to cancel",
            numbered=False,
        ))
        await wait_for_frame(frames, lambda frame: "Rewind" in fragments_text(frame))
        frame = fragments_text(frames[-1])
        lines = [line.strip() for line in inner_lines(frame)]
        assert lines[0] == "Rewind"
        # 说明行在标题下方、按宽度折行，且不在选项里
        assert lines[1] == "Restore the code and/or conversation to"
        assert lines[2] == "the point before…"
        assert lines[3] == "│ first prompt"
        assert lines[4:6] == ["❯ (current)", "first prompt"]
        assert lines[6].startswith("↑/↓ to navigate")
        assert "esc to cancel" in " ".join(lines[6:])
        assert "Enter to confirm" not in frame
        assert ("class:inactive", "Restore the code and/or conversation to ") in frames[-1]
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "current"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_choose_splits_a_string_description_into_lines(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.choose(
            "Do you trust the files in this folder?",
            [("yes", "Yes, I trust this folder")],
            description="/work/project\nBox Agent may read, edit, and execute files here.",
        ))
        await wait_for_frame(frames, lambda frame: "trust" in fragments_text(frame))
        lines = [line.strip() for line in inner_lines(fragments_text(frames[-1]))]
        assert lines[1:3] == ["/work/project", "Box Agent may read, edit, and execute files here."]
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "yes"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_choose_without_hint_keeps_the_selector_key_hint(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.choose("Pick", [("a", "Alpha")]))
        await wait_for_frame(frames, lambda frame: "Alpha" in fragments_text(frame))
        assert SELECTOR_KEY_HINT in fragments_text(frames[-1])
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# show_panel 的按键提示、附加按键与 last_panel_key
# ---------------------------------------------------------------------------


def test_show_panel_extra_key_returns_the_current_item_and_records_the_key(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        tab = PanelTab("Tasks", values=[("a", "Alpha"), ("b", "Beta")])
        pending = asyncio.create_task(terminal.show_panel(
            "Background", [tab], hint="↑/↓ to navigate · x to stop · enter to view · esc to close",
            extra_keys=("x",),
        ))
        await wait_for_frame(frames, lambda frame: "❯ 1. Alpha" in fragments_text(frame))
        frame = fragments_text(frames[-1])
        assert "x to stop" in frame
        assert "Enter to confirm" not in frame
        pipe.send_text("\x1b[B")
        await wait_for_frame(frames, lambda frame: "❯ 2. Beta" in fragments_text(frame))
        pipe.send_text("x")
        assert await asyncio.wait_for(pending, 2) == (0, "b")
        assert terminal.last_panel_key == "x"

        pending = asyncio.create_task(terminal.show_panel("Background", [tab], extra_keys=("x",)))
        await wait_for_frame(frames, lambda frame: "❯ 1. Alpha" in fragments_text(frame))
        assert SELECTOR_KEY_HINT in fragments_text(frames[-1])
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == (0, "a")
        assert terminal.last_panel_key is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_show_panel_left_is_available_as_an_extra_key_in_a_single_tab_panel(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        tab = PanelTab("Details", lines=["Status:   running"])
        pending = asyncio.create_task(terminal.show_panel(
            "npm run dev", [tab], hint="← to go back · x to stop", extra_keys=("left", "x"),
        ))
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[D")
        assert await asyncio.wait_for(pending, 2) == (0, "")
        assert terminal.last_panel_key == "left"

        pending = asyncio.create_task(terminal.show_panel(
            "npm run dev", [tab], hint="← to go back · x to stop", extra_keys=("left", "x"),
        ))
        await asyncio.sleep(0.05)
        pipe.send_text("x")
        assert await asyncio.wait_for(pending, 2) == (0, "")
        assert terminal.last_panel_key == "x"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_show_panel_multi_tab_keeps_keys_outside_extra_keys(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        tabs = [
            PanelTab("One", values=[("a", "Alpha")]),
            PanelTab("Two", values=[("b", "Beta")]),
        ]
        pending = asyncio.create_task(terminal.show_panel("Panel", tabs, 0, extra_keys=("x",)))
        await wait_for_frame(frames, lambda frame: "❯ 1. Alpha" in fragments_text(frame))
        pipe.send_text("\x1b[D")
        await wait_for_frame(frames, lambda frame: "❯ 1. Beta" in fragments_text(frame))
        pipe.send_text("x")
        assert await asyncio.wait_for(pending, 2) == (1, "b")
        assert terminal.last_panel_key == "x"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# on_activity、write_sequence 与兼容输入
# ---------------------------------------------------------------------------


def test_on_activity_fires_once_per_keypress(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        assert terminal.on_activity is None
        presses: list[bool] = []
        terminal.on_activity = lambda: presses.append(True)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("ab")
        await wait_until(lambda: len(presses) == 2)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "ab"
        assert len(presses) == 3

        pending = asyncio.create_task(terminal.choose("Pick", [("a", "Alpha")]))
        await asyncio.sleep(0.05)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "a"
        assert len(presses) == 4

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_write_sequence_writes_only_to_an_interactive_terminal(tmp_path):
    with create_pipe_input() as pipe:
        interactive = make_terminal(tmp_path, pipe, output=InteractiveOutput())
        stream = interactive.session.output.stdout
        flushes = stream.flushes
        interactive.write_sequence("\x1b]0;✳ Box Agent\x07")
        assert stream.data == "\x1b]0;✳ Box Agent\x07"
        assert stream.flushes == flushes + 1

        plain = make_terminal(tmp_path, pipe, output=RecordingOutput())
        plain.write_sequence("\x07")
        assert plain.session.output.written == []


def test_legacy_input_accepts_the_new_choose_arguments():
    async def prompt_async(*args, **kwargs):
        return "a"

    legacy = LegacyCommandInput(SimpleNamespace(prompt_async=prompt_async))
    result = asyncio.run(legacy.choose(
        "Title", [("a", "Alpha")], description=["line"], hint="hint",
    ))
    assert result == "a"

# ---------------------------------------------------------------------------
# 图片残留：删掉占位后发送纯文本，图片不再随下一条消息发出
# ---------------------------------------------------------------------------


def test_sending_plain_text_after_the_placeholder_is_deleted_drops_the_image(
    tmp_path, monkeypatch
):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x16")
        await wait_until(lambda: buffer_text(terminal) == "[Image #1]")
        pipe.send_text("\x7f" * len("[Image #1]"))
        await wait_until(lambda: buffer_text(terminal) == "")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == ""

        # 同号占位再次出现时不再带图
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("[Image #1]")
        await wait_until(lambda: buffer_text(terminal) == "[Image #1]")
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)
        assert result == "[Image #1]"
        assert not isinstance(result, UserInput)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_the_slash_menu_path_also_checks_the_image_limit(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={"/model": "Choose model"})
        placeholders = [terminal.pasted_images.add(b"png") for _ in range(22)]
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/model" + "".join(placeholders))
        await wait_until(lambda: buffer_text(terminal).startswith("/model[Image #1]"))
        # 光标回到命令名之后，斜杠菜单重新打开
        pipe.send_text("\x01")
        await wait_until(lambda: terminal.session.default_buffer.cursor_position == 0)
        pipe.send_text("\x06" * 6)
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\r")
        await wait_until(lambda: "Too many pasted images (max 20)" in footer_text(terminal))
        assert not pending.done()
        assert "[Image #2]" in buffer_text(terminal)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_the_slash_menu_keeps_a_placeholder_right_after_the_command(tmp_path):
    """占位紧挨命令名时回车执行：占位完整保留，图片随消息提交。"""

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={"/model": "Choose model"})
        terminal.pasted_images.add(b"png")
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/model[Image #1]")
        await wait_until(lambda: buffer_text(terminal) == "/model[Image #1]")
        # 光标回到命令名之后，斜杠菜单重新打开
        pipe.send_text("\x01")
        await wait_until(lambda: terminal.session.default_buffer.cursor_position == 0)
        pipe.send_text("\x06" * 6)
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)

        assert isinstance(result, UserInput)
        assert result.user_text == "/model[Image #1]"
        assert [block["type"] for block in result.blocks] == ["text", "image"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_the_slash_menu_keeps_a_pasted_text_placeholder_right_after_the_command(tmp_path):
    """长文本占位紧挨命令名时回车执行：占位完整保留，粘贴的正文随输入提交。"""

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={"/model": "Choose model"})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        body = "\n".join(f"line {index}" for index in range(13))
        pipe.send_text(f"\x1b[200~{body}\x1b[201~")
        await wait_until(lambda: buffer_text(terminal) == "[Pasted text #1 +12 lines]")
        # 回到行首输入命令名，光标停在命令名之后，斜杠菜单打开
        pipe.send_text("\x01/model")
        await wait_until(lambda: buffer_text(terminal) == "/model[Pasted text #1 +12 lines]")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)

        assert result == f"/model{body}"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))



# ---------------------------------------------------------------------------
# 草稿与排队消息的图片随文本一起搬运
# ---------------------------------------------------------------------------


def test_the_draft_carries_its_images_to_the_new_terminal(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe, other_pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("look \x16")
        await wait_until(lambda: buffer_text(terminal) == "look [Image #1]")
        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

        draft = terminal.take_draft()
        assert draft == "look [Image #1]"

        other = make_terminal(tmp_path, other_pipe)
        other.restore_draft(draft)
        pending = asyncio.create_task(other.read())
        await asyncio.sleep(0.05)
        other_pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)
        assert isinstance(result, UserInput)
        assert result.user_text == "look [Image #1]"
        assert [block["type"] for block in result.blocks] == ["text", "image"]

    with create_pipe_input() as pipe, create_pipe_input() as other_pipe:
        asyncio.run(exercise(pipe, other_pipe))


def test_a_popped_queued_message_keeps_its_images(tmp_path):
    image_block = {"type": "image",
                   "data": base64.b64encode(b"png").decode("ascii"),
                   "mimeType": "image/png"}
    queued = [cli_clipboard.PastedText("queued [Image #1]", [image_block])]

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path, pipe,
            pop_queued_message=lambda: queued.pop() if queued else None,
        )
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[A")
        await wait_until(lambda: buffer_text(terminal) == "queued [Image #1]")
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)
        assert isinstance(result, UserInput)
        assert result.user_text == "queued [Image #1]"
        assert [block["type"] for block in result.blocks] == ["text", "image"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# vim 模式下的粘贴图片按键
# ---------------------------------------------------------------------------


def test_ctrl_v_pastes_the_image_in_vim_insert(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("look\x16")
        await wait_until(lambda: buffer_text(terminal) == "look[Image #1]")
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)
        assert isinstance(result, UserInput)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_ctrl_v_keeps_the_vi_behavior_in_vim_normal(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("look")
        await wait_until(lambda: buffer_text(terminal) == "look")
        pipe.send_text("\x1b")
        await wait_until(lambda: vim_input_mode(terminal) == InputMode.NAVIGATION)
        pipe.send_text("\x16")
        await asyncio.sleep(0.1)
        # NORMAL 下 Ctrl+V 交给 vi 键位，不插入占位
        assert buffer_text(terminal) == "look"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_ctrl_v_does_not_paste_while_a_menu_is_open(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={"/model": "Choose model"})
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\x16")
        await asyncio.sleep(0.1)
        assert buffer_text(terminal) == "/"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_alt_v_pastes_the_image_in_vim_normal(tmp_path, monkeypatch):
    fake_clipboard(monkeypatch, b"png")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("look")
        await wait_until(lambda: buffer_text(terminal) == "look")
        pipe.send_text("\x1b")
        await wait_until(lambda: vim_input_mode(terminal) == InputMode.NAVIGATION)
        pipe.send_text("\x1bv")
        await wait_until(lambda: "[Image #1]" in buffer_text(terminal))

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# show_panel 文本页的 Enter、Space
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", ["\r", " "])
def test_show_panel_text_page_closes_on_enter_and_space(tmp_path, key):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        tab = PanelTab("Details", lines=["Status:   running"])
        pending = asyncio.create_task(terminal.show_panel(
            "npm run dev", [tab],
            hint="← to go back · x to stop · enter/space to close · esc to close",
            extra_keys=("left", "x"), close_on_enter=True,
        ))
        await asyncio.sleep(0.05)
        pipe.send_text(key)
        assert await asyncio.wait_for(pending, 2) is None
        assert terminal.last_panel_key is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_show_panel_text_page_keeps_enter_and_space_inert_by_default(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        tab = PanelTab("Details", lines=["Status:   running"])
        pending = asyncio.create_task(terminal.show_panel("npm run dev", [tab]))
        await asyncio.sleep(0.05)
        pipe.send_text("\r")
        await asyncio.sleep(0.1)
        assert not pending.done()
        pipe.send_text(" ")
        await asyncio.sleep(0.1)
        assert not pending.done()
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))

def test_ctrl_g_edits_the_input_in_vim_normal(tmp_path, monkeypatch):
    use_editor(monkeypatch, tmp_path, APPEND_SCRIPT)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        terminal.set_editor_mode("vim")
        fast_escape(terminal)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("draft")
        await wait_until(lambda: buffer_text(terminal) == "draft")
        pipe.send_text("\x1b")
        await wait_until(lambda: vim_input_mode(terminal) == InputMode.NAVIGATION)
        pipe.send_text("\x07")
        await wait_until(lambda: buffer_text(terminal) == "draft edited")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "draft edited"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))

def test_a_popped_queued_message_with_a_file_link_keeps_its_image(tmp_path):
    link_block = {"type": "resource_link", "uri": "file:///tmp/a.py", "name": "a.py"}
    image_block = {"type": "image",
                   "data": base64.b64encode(b"png").decode("ascii"),
                   "mimeType": "image/png"}
    queued = [cli_clipboard.PastedText(
        "queued @a.py [Image #1]", [link_block, image_block])]

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path, pipe,
            pop_queued_message=lambda: queued.pop() if queued else None,
        )
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[A")
        await wait_until(lambda: buffer_text(terminal) == "queued @a.py [Image #1]")
        pipe.send_text("\r")
        result = await asyncio.wait_for(pending, 2)
        assert isinstance(result, UserInput)
        assert [block["type"] for block in result.blocks] == ["text", "image"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 内置命令只带图片占位：占位不是命令参数
# ---------------------------------------------------------------------------


def image_input(text: str, images: int = 1) -> cli._ImageInput:
    """带图片块的提交文本：图片块按占位顺序排列。"""

    block = {"type": "image",
             "data": base64.b64encode(b"png").decode("ascii"),
             "mimeType": "image/png"}
    return cli._ImageInput(text, [dict(block) for _ in range(images)])


def test_a_builtin_command_with_only_a_placeholder_takes_no_arguments():
    assert cli._builtin_command_image_placeholders(
        image_input("/model [Image #1]")) == ("[Image #1]",)


def test_two_placeholders_keep_their_original_order():
    assert cli._builtin_command_image_placeholders(
        image_input("/model [Image #2] [Image #1]", images=2)) == ("[Image #2]", "[Image #1]")


def test_arguments_with_text_keep_the_command_unchanged():
    assert cli._builtin_command_image_placeholders(
        image_input("/model gpt-5 [Image #1]")) is None


def test_a_custom_command_keeps_its_placeholder():
    assert cli._builtin_command_image_placeholders(
        image_input("/deploy [Image #1]")) is None


def test_steer_keeps_its_placeholder():
    assert cli._builtin_command_image_placeholders(
        image_input("/steer [Image #1]")) is None


def test_text_without_images_is_unchanged():
    assert cli._builtin_command_image_placeholders("/model [Image #1]") is None
