"""U26：输入框区域、暂存与展开、排队消息立即注入、菜单位置与信任对话版式。

覆盖 ui.md §3.1（Ctrl+S、长粘贴展开与输入区滚动、Ctrl+X Ctrl+S、Esc 取回排队消息）、
§3.2/§3.3（菜单显示在输入框上方）、§4.2（输入框、占位文字、排队消息）、§4.3（底栏与 `?` 面板）
与 §5.7（信任对话版式）。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import cli_trust
from box_agent.cli_commands import COMMANDS, CommandController
from box_agent.cli_input import (
    SEND_QUEUED_NOW,
    TerminalInput,
    _PlaceholderProcessor,
    format_footer_line,
    format_queued_messages,
    format_shortcuts_panel,
)
from box_agent.cli_settings import CLISettings
from box_agent.utils import calculate_display_width


class FixedSizeOutput(DummyOutput):
    """固定行列数的终端输出。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__()
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


async def wait_until(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("输入状态未在预期时间内更新")


def make_terminal(tmp_path, pipe, *, commands=None, columns: int = 80, **kwargs) -> TerminalInput:
    return TerminalInput(
        workspace=tmp_path,
        history_path=tmp_path / "history",
        commands=COMMANDS if commands is None else commands,
        theme="dark",
        input=pipe,
        output=FixedSizeOutput(columns),
        todo_panel_formatter=lambda items: [],
        **kwargs,
    )


def fragments_text(fragments: list[tuple[str, str]]) -> str:
    return "".join(text for _, text in fragments)


# ---------------------------------------------------------------------------
# §4.2 输入框：上下横线、提示符
# ---------------------------------------------------------------------------


def test_input_box_is_two_full_width_lines_with_prompt_symbol(tmp_path):
    with create_pipe_input() as pipe:
        terminal = make_terminal(tmp_path, pipe, commands={}, columns=60)
        assert terminal._prompt_fragments() == [("class:text", "❯ ")]
        assert terminal._top_border_fragments() == [("class:promptborder", "─" * 60)]
        assert terminal._bottom_border_fragments() == [("class:promptborder", "─" * 60)]

        terminal._set_shell_mode(True)
        assert terminal._prompt_fragments() == [("class:bashborder", "! ")]
        assert terminal._top_border_fragments() == [("class:bashborder", "─" * 60)]
        assert terminal._bottom_border_fragments() == [("class:bashborder", "─" * 60)]


def test_menus_are_rendered_above_the_input_box_without_side_borders(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={"/help": "Show help"})
        app = terminal.session.app
        frames = []

        def capture(app):
            screen = app.renderer._last_screen
            if screen is not None:
                frames.append(["".join(screen.data_buffer[y][x].char for x in range(80)).rstrip()
                               for y in range(screen.height)])

        app.after_render += capture
        pending = asyncio.create_task(terminal.read())
        pipe.send_text("/he")
        await wait_until(lambda: frames and any("Show help" in line for line in frames[-1]))
        lines = frames[-1]
        menu = lines.index("/help  Show help")
        assert lines[menu + 1:menu + 4] == ["─" * 80, "❯ /he", "─" * 80]
        assert not any("│" in line for line in lines)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "/help"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# §4.3 底栏与 `?` 面板
# ---------------------------------------------------------------------------


def test_footer_left_line_follows_the_mode_and_run_state(tmp_path):
    state = {"mode": "default"}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={}, permission_mode=lambda: state["mode"])
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:inactive", "⏸ manual mode on · ? for shortcuts"),
        ]

        state["mode"] = "acceptEdits"
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:autoaccept", "⏵⏵ accept edits on"),
            ("class:inactive", " (shift+tab to cycle)"),
        ]
        state["mode"] = "plan"
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:planmode", "⏸ plan mode on"),
            ("class:inactive", " (shift+tab to cycle)"),
        ]
        state["mode"] = "full"
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:error", "⏵⏵ bypass permissions on"),
            ("class:inactive", " (shift+tab to cycle)"),
        ]

        # 运行中：default 显示 `esc to interrupt`，其他模式在标签后追加
        terminal.set_busy(True)
        state["mode"] = "default"
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:inactive", "⏸ manual mode on · esc to interrupt"),
        ]
        state["mode"] = "plan"
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:planmode", "⏸ plan mode on"),
            ("class:inactive", " (shift+tab to cycle)"),
            ("class:inactive", " · esc to interrupt"),
        ]
        terminal.set_busy(False)

        # 配置了状态行时不显示 `? for shortcuts`
        state["mode"] = "default"
        terminal.configure_host(status_line=lambda: ["status line"])
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:inactive", "⏸ manual mode on"),
        ]

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_footer_transient_hints_replace_the_mode_label():
    assert format_footer_line("default", shell_mode=True) == [
        ("", "  "),
        ("class:bashborder", "! for shell mode"),
    ]
    assert format_footer_line("default", paste_collapsed=True) == [
        ("", "  "),
        ("class:inactive", "paste again to expand"),
    ]
    assert format_footer_line("default", exit_prompt="ctrl+c again to exit") == [
        ("", "  "),
        ("class:inactive", "ctrl+c again to exit"),
    ]


def test_shortcuts_panel_has_three_columns_and_wraps_inside_a_column():
    panel = format_shortcuts_panel(100)
    text = fragments_text(panel)
    lines = text.split("\n")
    assert lines[0].startswith("! for shell mode")
    assert "esc twice to clear input" in lines[0]
    assert "ctrl+shift+_ to undo" in lines[0]
    # 第二列最后一项在列内折行
    assert "backslash (\\) then enter to add a line" not in text
    assert "backslash (\\) then enter to" in text
    assert "add a line" in text
    for line in lines:
        assert calculate_display_width(line) <= 100
    assert {style for style, _ in panel} <= {"class:inactive", ""}


# ---------------------------------------------------------------------------
# §3.1 Ctrl+S 暂存
# ---------------------------------------------------------------------------


def test_ctrl_s_stashes_the_draft_and_restores_it_when_empty(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("draft text here")
        await wait_until(lambda: terminal.session.default_buffer.text == "draft text here")

        pipe.send_text("\x13")
        await wait_until(lambda: terminal.session.default_buffer.text == "")
        stashed = terminal._stash_fragments()
        assert fragments_text(stashed).endswith("draft stashed")
        assert calculate_display_width(fragments_text(stashed)) == 80
        assert stashed[-1][0] == "class:inactive"

        # 输入为空时再按 Ctrl+S 立即放回
        pipe.send_text("\x13")
        await wait_until(lambda: terminal.session.default_buffer.text == "draft text here")
        assert terminal._stash_fragments() == []

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_stashed_draft_returns_after_the_next_submission(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("stashed draft")
        await wait_until(lambda: terminal.session.default_buffer.text == "stashed draft")
        pipe.send_text("\x13")
        await wait_until(lambda: terminal.session.default_buffer.text == "")
        pipe.send_text("second\r")
        assert await asyncio.wait_for(pending, 2) == "second"

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        assert terminal.session.default_buffer.text == "stashed draft"
        assert terminal._stash_fragments() == []

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# §3.1 长粘贴折叠、再次粘贴展开与输入区滚动
# ---------------------------------------------------------------------------


def test_long_paste_collapses_then_expands_and_scrolls(tmp_path, monkeypatch):
    monkeypatch.setenv("VISUAL", "notepad")
    monkeypatch.delenv("EDITOR", raising=False)
    body = "\n".join(f"paste line {index}" for index in range(1, 31))

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text(f"\x1b[200~{body}\x1b[201~")
        await wait_until(lambda: terminal.session.default_buffer.text == "[Pasted text #1 +29 lines]")
        # 折叠后底栏提示可再次粘贴展开
        assert "paste again to expand" in fragments_text(terminal._footer_fragments())

        # 紧接着再次粘贴同一内容：占位展开为全文
        pipe.send_text(f"\x1b[200~{body}\x1b[201~")
        await wait_until(lambda: terminal.session.default_buffer.text == body)
        assert "paste again to expand" not in fragments_text(terminal._footer_fragments())

        # 超过输入区高度：上边框显示 `↑ N more`，其上方右对齐显示编辑器提示
        await asyncio.sleep(0.3)
        info = terminal._buffer_window.render_info
        assert info is not None
        hidden = 30 - info.window_height
        assert hidden > 0
        border = fragments_text(terminal._top_border_fragments())
        assert border.startswith("─── ↑ ")
        assert f"↑ {hidden} more" in border
        assert calculate_display_width(border) == 80
        hint = terminal._editor_hint_fragments()
        assert fragments_text(hint).endswith("ctrl+g to edit in Notepad")
        assert calculate_display_width(fragments_text(hint)) == 80

        # 展开后的全文按原文提交
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == body

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# §4.2 占位文字与排队消息
# ---------------------------------------------------------------------------


def test_placeholders_only_cover_queued_and_resend_states(tmp_path):
    queued = []

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={}, queued_messages=lambda: list(queued))
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        assert terminal._placeholder_fragments() == []
        assert isinstance(terminal._buffer_window.content.input_processors[-1], _PlaceholderProcessor)

        terminal.set_resend_hint(True)
        assert terminal._placeholder_fragments() == [("class:inactive", "Resend your message to try again")]

        queued.append("queued two")
        assert terminal._placeholder_fragments() == [("class:text", "Press up to edit queued messages")]

        pipe.send_text("typed")
        await wait_until(lambda: terminal.session.default_buffer.text == "typed")
        assert terminal._placeholder_fragments() == []

        queued.clear()
        pipe.send_text("\x15")
        await wait_until(lambda: terminal.session.default_buffer.text == "")
        assert terminal._placeholder_fragments() == [("class:inactive", "Resend your message to try again")]

        # 下一次提交自动清除重发占位
        pipe.send_text("retry\r")
        assert await asyncio.wait_for(pending, 2) == "retry"
        assert terminal._resend_hint is False

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_queued_messages_show_first_line_and_the_send_now_hint():
    fragments = format_queued_messages(["first queued", "second\nsecond line", "three\rfour", "five\r\nsix"], 80)
    assert fragments_text(fragments).split("\n") == [
        "❯ first queued",
        "❯ second",
        "❯ three",
        "❯ five",
        "  ⎿  Queued · ctrl+x ctrl+s to send now",
    ]
    assert {style for style, _ in fragments} == {"class:inactive", ""}


# ---------------------------------------------------------------------------
# §3.1 Ctrl+X Ctrl+S 与 Esc
# ---------------------------------------------------------------------------


def test_ctrl_x_ctrl_s_hands_the_queue_to_the_host(tmp_path):
    queued = ["queued follow up"]

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path,
            pipe,
            commands={},
            queued_messages=lambda: list(queued),
            pop_queued_message=lambda: queued.pop() if queued else None,
        )
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        pipe.send_text("draft in input")
        await wait_until(lambda: terminal.session.default_buffer.text == "draft in input")

        pipe.send_text("\x18\x13")
        assert await asyncio.wait_for(pending, 2) == SEND_QUEUED_NOW
        assert terminal.session.default_buffer.text == ""
        # 输入层不取出排队消息：由宿主注入当前运行
        assert queued == ["queued follow up"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_escape_during_a_run_returns_queued_messages_to_the_input(tmp_path):
    queued = ["first queued", "second queued"]

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path,
            pipe,
            commands={},
            queued_messages=lambda: list(queued),
            pop_queued_message=lambda: queued.pop() if queued else None,
        )
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        pipe.send_text("draft")
        await wait_until(lambda: terminal.session.default_buffer.text == "draft")

        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) == "/stop"
        assert queued == []

        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        assert terminal.session.default_buffer.text == "first queued\nsecond queued\ndraft"

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_during_run_queues_without_a_hint_and_send_now_injects(tmp_path, capsys):
    sent: list[object] = []
    echoed: list[str] = []

    class _RunHandle:
        async def send(self, command) -> None:
            sent.append(command)

        async def cancel(self) -> None:
            return None

    controller = CommandController(
        session=SimpleNamespace(
            agent=SimpleNamespace(workspace_dir=str(tmp_path), _input_allowed_directories=()),
            run_handle=_RunHandle(),
            permission_mode="default",
            _terminal_started_with_full_permissions=False,
        ),
        workspace=tmp_path,
        settings=CLISettings(permission_mode="default"),
        terminal=SimpleNamespace(),
        renderer=SimpleNamespace(render_user_echo=lambda text: echoed.append(text)),
        config_path=tmp_path / "config.yaml",
        session_id="test-session",
    )

    asyncio.run(controller.during_run("queued follow up"))
    assert controller.queued == ["queued follow up"]
    assert "Queued message" not in capsys.readouterr().out

    asyncio.run(controller.during_run(SEND_QUEUED_NOW))
    assert controller.queued == []
    assert echoed == ["queued follow up"]
    assert len(sent) == 1

    queued_command = "/login --token private-argument"
    asyncio.run(controller.during_run(queued_command))
    assert "private-argument" not in fragments_text(format_queued_messages(controller.queued, 80))
    asyncio.run(controller.during_run("/queue"))
    assert "private-argument" not in capsys.readouterr().out
    assert controller.queued == [queued_command]
    asyncio.run(controller.during_run(SEND_QUEUED_NOW))
    assert echoed[-1] == "/login"


# ---------------------------------------------------------------------------
# §5.7 信任对话版式
# ---------------------------------------------------------------------------


def test_trust_dialog_layout_follows_ui_spec():
    fragments = cli_trust.trust_dialog_fragments("/work/project", 0, 60)
    text = fragments_text(fragments)
    lines = text.split("\n")

    assert lines[0] == "─" * 60
    assert lines[1] == " Accessing workspace:"
    assert lines[2:5] == ["", " /work/project", ""]
    assert lines[-1] == " enter to confirm · esc to cancel"
    # 内容缩进一格、无外框、段落之间空一行
    assert all(line == "" or line.startswith(" ") for line in lines[1:])
    assert all(calculate_display_width(line) <= 60 for line in lines)
    assert lines.count("") == 5
    assert not any(mark in text for mark in ("╭", "│", "╰"))
    # 选项不编号，初始选中 `No, exit`
    assert " ❯ No, exit" in lines
    assert "   Yes, I trust this folder" in lines
    assert "1." not in text
    assert ("class:suggestion", "❯ No, exit") in fragments


def test_trust_dialog_confirms_with_enter_and_cancels_with_escape(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})

        pending = asyncio.create_task(cli_trust.trust_dialog(terminal, tmp_path))
        await asyncio.sleep(0.05)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) is False

        pending = asyncio.create_task(cli_trust.trust_dialog(terminal, tmp_path))
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[B\r")
        assert await asyncio.wait_for(pending, 2) is True

        pending = asyncio.create_task(cli_trust.trust_dialog(terminal, tmp_path))
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is False

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
