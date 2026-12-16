"""输入框、按键、长粘贴折叠、底栏与上方区域的 pipe-input 测试（U04）。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent.cli_commands import COMMANDS, CommandController
from box_agent.cli_input import (
    SHORTCUT_PANEL_ITEMS,
    TerminalInput,
    format_footer_line,
    format_queued_messages,
    format_shortcuts_panel,
    format_task_list,
)
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_settings import CLISettings
from box_agent.utils import calculate_display_width


class FixedSizeOutput(DummyOutput):
    """固定列数的终端输出，用于窄终端与边框宽度断言。"""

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


def make_terminal(
    tmp_path,
    pipe,
    *,
    commands=None,
    columns: int = 80,
    theme: str = "dark",
    todo_panel_formatter=lambda items: [],
    **kwargs,
) -> TerminalInput:
    return TerminalInput(
        workspace=tmp_path,
        history_path=tmp_path / "history",
        commands=COMMANDS if commands is None else commands,
        theme=theme,
        input=pipe,
        output=FixedSizeOutput(columns),
        todo_panel_formatter=todo_panel_formatter,
        **kwargs,
    )


def fragments_text(fragments: list[tuple[str, str]]) -> str:
    return "".join(text for _, text in fragments)


# ---------------------------------------------------------------------------
# 换行与提交按键
# ---------------------------------------------------------------------------


def test_enter_submits_and_backslash_enter_inserts_newline(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("line1\\\rline2\r")
        assert await asyncio.wait_for(pending, 2) == "line1\nline2"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


@pytest.mark.parametrize(
    "sequence",
    [
        "\n",              # Ctrl+J
        "\x1b\r",          # Alt+Enter
        "\x1b[13;2u",      # Shift+Enter (CSI u)
        "\x1b[27;2;13~",   # Shift+Enter (modifyOtherKeys)
    ],
)
def test_newline_shortcuts_insert_newline(tmp_path, sequence):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text(f"first{sequence}second\r")
        assert await asyncio.wait_for(pending, 2) == "first\nsecond"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 长粘贴折叠与提交展开
# ---------------------------------------------------------------------------


def test_long_paste_over_3_lines_collapses_and_expands_on_submit(tmp_path):
    body = "line1\nline2\nline3\nline4\nline5"

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text(f"prefix \x1b[200~{body}\x1b[201~ suffix")
        await wait_until(lambda: "[Pasted text #1 +4 lines]" in terminal.session.default_buffer.text)
        assert terminal.session.default_buffer.text == "prefix [Pasted text #1 +4 lines] suffix"
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == f"prefix {body} suffix"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_long_single_line_paste_over_800_chars_collapses_and_expands(tmp_path):
    body = "x" * 850

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text(f"\x1b[200~{body}\x1b[201~")
        await wait_until(lambda: terminal.session.default_buffer.text == "[Pasted text #1 +1 lines]")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == body

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_multiple_pastes_increment_index_and_short_paste_inserts_verbatim(tmp_path):
    short = "a\nb\nc"
    first = "1\n2\n3\n4"
    second = "5\n6\n7\n8\n9"

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text(f"\x1b[200~{short}\x1b[201~")
        await wait_until(lambda: terminal.session.default_buffer.text == short)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == short

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text(f"\x1b[200~{first}\x1b[201~ and \x1b[200~{second}\x1b[201~")
        await wait_until(lambda: "[Pasted text #2 +4 lines]" in terminal.session.default_buffer.text)
        assert terminal.session.default_buffer.text == "[Pasted text #1 +3 lines] and [Pasted text #2 +4 lines]"
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == f"{first} and {second}"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# ↑/↓ 历史、多行光标与排队消息取回，Ctrl+R 反向搜索
# ---------------------------------------------------------------------------


def test_up_pops_last_queued_message_when_input_empty(tmp_path):
    queued = ["first queued", "last queued"]

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path,
            pipe,
            commands={},
            queued_messages=lambda: list(queued),
            pop_queued_message=lambda: queued.pop() if queued else None,
        )
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[A")
        await wait_until(lambda: terminal.session.default_buffer.text == "last queued")
        assert queued == ["first queued"]
        pipe.send_text(" edited\r")
        assert await asyncio.wait_for(pending, 2) == "last queued edited"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_plain_input_never_suggests_history_but_arrows_still_recall_it(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        buffer = terminal.session.default_buffer
        prefix = "执行 SVG"
        previous = prefix + " 动画的历史任务"
        buffer.history.append_string(previous)
        pending = asyncio.create_task(terminal.read())
        await wait_until(lambda: buffer.working_index == 1)
        pipe.send_text(prefix)
        await wait_until(lambda: buffer.text == prefix)
        if buffer.auto_suggest is not None:
            assert await buffer.auto_suggest.get_suggestion_async(buffer, buffer.document) is None
        assert buffer.suggestion is None
        pipe.send_text("\x1b[C\t!")
        await wait_until(lambda: buffer.text.endswith("!"))
        assert buffer.text == prefix + "!"
        pipe.send_text("\x1b[A")
        await wait_until(lambda: buffer.text == previous)
        pipe.send_text("\x1b[B\r")
        assert await asyncio.wait_for(pending, 2) == prefix + "!"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_up_down_multiline_moves_lines_then_history(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("older entry\r")
        assert await asyncio.wait_for(pending, 2) == "older entry"

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("top\nbottom")
        await wait_until(lambda: terminal.session.default_buffer.text == "top\nbottom")
        assert terminal.session.default_buffer.document.cursor_position_row == 1
        pipe.send_text("\x1b[A")
        await wait_until(lambda: terminal.session.default_buffer.document.cursor_position_row == 0)
        assert terminal.session.default_buffer.text == "top\nbottom"
        pipe.send_text("\x1b[B")
        await wait_until(lambda: terminal.session.default_buffer.document.cursor_position_row == 1)
        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_ctrl_r_reverse_searches_input_history(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        for entry in ("alpha build", "beta deploy"):
            pending = asyncio.create_task(terminal.read())
            await asyncio.sleep(0.05)
            pipe.send_text(entry + "\r")
            assert await asyncio.wait_for(pending, 2) == entry

        # Ctrl+R 输入查询后按 Enter：接受当前匹配并提交
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x12alpha")
        await wait_until(lambda: terminal.session.default_buffer.text == "alpha build")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "alpha build"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# Esc 与 Esc Esc
# ---------------------------------------------------------------------------


def test_single_escape_keeps_input_and_double_escape_clears_to_history(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("box_agent.cli_input.monotonic", lambda: clock[0])

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        # Resolve pipe escape prefixes independently of the user double-press clock.
        terminal.session.app.ttimeoutlen = 0.01
        terminal.session.app.timeoutlen = 0.01
        pending = asyncio.create_task(terminal.read())
        try:
            await wait_until(lambda: terminal.session.app.is_running)
            pipe.send_text("unsent draft")
            await wait_until(lambda: terminal.session.default_buffer.text == "unsent draft")

            pipe.send_text("\x1b")
            await wait_until(lambda: terminal._last_escape == clock[0])
            assert terminal.session.default_buffer.text == "unsent draft"

            clock[0] += 0.1
            pipe.send_text("\x1b")
            await wait_until(lambda: terminal.session.default_buffer.text == "")

            pipe.send_text("\x1b[A")
            await wait_until(lambda: terminal.session.default_buffer.text == "unsent draft")
            pipe.send_text("\r")
            assert await asyncio.wait_for(pending, 2) == "unsent draft"
        finally:
            await terminal.stop_reading()
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_double_escape_on_empty_input_opens_rewind(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b\x1b")
        assert await asyncio.wait_for(pending, 2) == "/rewind"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# Ctrl+C 与 Ctrl+D 双按退出提示
# ---------------------------------------------------------------------------


def test_ctrl_c_idle_clears_input_or_prompts_then_exits(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        # 非空时清空输入
        pipe.send_text("hello")
        await wait_until(lambda: terminal.session.default_buffer.text == "hello")
        pipe.send_text("\x03")
        await wait_until(lambda: terminal.session.default_buffer.text == "")
        assert not pending.done()

        # 空输入首次 Ctrl+C 显示提示，不退出
        pipe.send_text("\x03")
        await wait_until(lambda: "ctrl+c again to exit" in fragments_text(terminal._footer_fragments()))
        assert not pending.done()

        # 再次 Ctrl+C 退出
        pipe.send_text("\x03")
        with pytest.raises(EOFError):
            await asyncio.wait_for(pending, 2)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_ctrl_d_deletes_char_when_nonempty_and_exits_within_800ms_when_empty(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        # 非空时删除光标后字符
        pipe.send_text("ab\x1b[D\x04")
        await wait_until(lambda: terminal.session.default_buffer.text == "a")
        pipe.send_text("\x15")
        await wait_until(lambda: terminal.session.default_buffer.text == "")

        # 空输入首次 Ctrl+D 显示提示，超过 800ms 后再按仍不退出
        pipe.send_text("\x04")
        await wait_until(lambda: "ctrl+d again to exit" in fragments_text(terminal._footer_fragments()))
        await asyncio.sleep(0.85)
        assert "ctrl+d again to exit" not in fragments_text(terminal._footer_fragments())

        # 800ms 内连按两次退出
        pipe.send_text("\x04")
        await wait_until(lambda: "ctrl+d again to exit" in fragments_text(terminal._footer_fragments()))
        pipe.send_text("\x04")
        with pytest.raises(EOFError):
            await asyncio.wait_for(pending, 2)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# Ctrl+U、Ctrl+L、Ctrl+O、Ctrl+T、Alt+P
# ---------------------------------------------------------------------------


def test_ctrl_u_deletes_to_start_of_current_line(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("keep\ndrop_me")
        await wait_until(lambda: terminal.session.default_buffer.text == "keep\ndrop_me")
        pipe.send_text("\x15")
        await wait_until(lambda: terminal.session.default_buffer.text == "keep\n")
        pipe.send_text("next\r")
        assert await asyncio.wait_for(pending, 2) == "keep\nnext"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_ctrl_l_ctrl_o_ctrl_t_and_alt_p(tmp_path):
    toggled = []
    tasks = [
        {"task": "Pending item", "status": "pending"},
        {"task": "Working item", "status": "in_progress"},
        {"task": "Done item", "status": "completed"},
        {"task": "Task 4", "status": "pending"},
        {"task": "Task 5", "status": "pending"},
        {"task": "Task 6", "status": "pending"},
    ]

    renderer = TerminalRenderer(theme="dark", color=True)

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path,
            pipe,
            commands={},
            toggle_details=lambda: toggled.append(True),
            tasks_provider=lambda: tasks,
            todo_panel_formatter=renderer.format_todo_panel,
        )
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        # Ctrl+O 展开/折叠详情
        pipe.send_text("\x0f")
        await wait_until(lambda: len(toggled) == 1)

        # Ctrl+T 切换任务列表显示，最多 5 项 + … +1 more
        assert terminal._tasks_fragments() == []
        pipe.send_text("\x14")
        await wait_until(lambda: terminal._show_tasks)
        task_frags = terminal._tasks_fragments()
        text = fragments_text(task_frags)
        assert "☐ Pending item" in text
        assert "☐ Working item" in text
        assert "☒ Done item" in text
        assert any("bold" in style for style, _ in task_frags)
        assert any("strike" in style for style, _ in task_frags)
        assert "… +1 more" in text
        assert "Task 6" not in text

        # 再次 Ctrl+T 隐藏
        pipe.send_text("\x14")
        await wait_until(lambda: not terminal._show_tasks)

        # Ctrl+L 重绘并保留输入
        pipe.send_text("draft text\x0c")
        await wait_until(lambda: terminal.session.default_buffer.text == "draft text")

        # Alt+P 保存草稿并返回 /model
        pipe.send_text("\x1bp")
        assert await asyncio.wait_for(pending, 2) == "/model"
        assert terminal._draft == "draft text"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# ? 快捷键面板
# ---------------------------------------------------------------------------


def test_question_mark_toggles_shortcuts_panel_when_empty_and_types_when_nonempty(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={}, columns=100)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        # 空输入按 ? 打开快捷键面板，不写入 buffer
        pipe.send_text("?")
        await wait_until(lambda: terminal._show_shortcuts)
        assert terminal.session.default_buffer.text == ""
        panel = terminal._shortcuts_fragments()
        panel_text = fragments_text(panel)
        # 第二列最后一项必须在同一列折行；第三列的编辑器提示不是其正文。
        rows = panel_text.splitlines()
        assert len(rows) == 6
        for item in SHORTCUT_PANEL_ITEMS:
            if item.startswith("backslash"):
                assert " ".join(line[18:47].strip() for line in rows[-2:]) == item
            else:
                assert item in panel_text
        assert all(style in {"class:inactive", ""} for style, _ in panel)

        # 再按 ? 隐藏面板
        pipe.send_text("?")
        await wait_until(lambda: not terminal._show_shortcuts)

        # 非空输入按 ? 为普通字符
        pipe.send_text("why?\r")
        assert await asyncio.wait_for(pending, 2) == "why?"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# Shift+Tab 循环权限模式、模式标签与上下文提示
# ---------------------------------------------------------------------------


def test_shift_tab_cycles_host_modes_and_updates_footer_label(tmp_path):
    modes = ["default", "acceptEdits", "plan"]
    state = {"mode": "default"}

    def cycle():
        idx = (modes.index(state["mode"]) + 1) % len(modes)
        state["mode"] = modes[idx]

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path,
            pipe,
            commands={},
            permission_mode=lambda: state["mode"],
            cycle_permission_mode=cycle,
        )
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        # 默认模式：常驻标签与 `? for shortcuts`（ui.md §4.3）
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:inactive", "⏸ manual mode · ? for shortcuts"),
        ]

        # Shift+Tab -> acceptEdits
        pipe.send_text("\x1b[Z")
        await wait_until(lambda: state["mode"] == "acceptEdits")
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:autoaccept", "⏵⏵ accept edits"),
            ("class:inactive", "(shift+tab)"),
        ]

        # Shift+Tab -> plan
        pipe.send_text("\x1b[Z")
        await wait_until(lambda: state["mode"] == "plan")
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:planmode", "⏸ plan mode"),
            ("class:inactive", "(shift+tab)"),
        ]

        # Shift+Tab -> default
        pipe.send_text("\x1b[Z")
        await wait_until(lambda: state["mode"] == "default")
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:inactive", "⏸ manual mode · ? for shortcuts"),
        ]

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_shift_tab_includes_full_mode_when_host_provides_it(tmp_path):
    modes = ["default", "acceptEdits", "plan", "full"]
    state = {"mode": "plan"}

    async def cycle_async():
        idx = (modes.index(state["mode"]) + 1) % len(modes)
        state["mode"] = modes[idx]

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path,
            pipe,
            commands={},
            permission_mode=lambda: state["mode"],
            cycle_permission_mode=cycle_async,
        )
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        pipe.send_text("\x1b[Z")
        await wait_until(lambda: state["mode"] == "full")
        assert terminal._footer_fragments() == [
            ("", "  "),
            ("class:error", "⏵⏵ bypass permissions"),
            ("class:inactive", "(shift+tab)"),
        ]

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_command_controller_cycle_permission_mode_uses_host_service(tmp_path, monkeypatch):
    switched: list[str] = []

    class FakeController(CommandController):
        def __init__(self):
            super().__init__(
                session=SimpleNamespace(
                    agent=SimpleNamespace(workspace_dir=str(tmp_path)),
                    permission_mode="default",
                    _terminal_started_with_full_permissions=False,
                ),
                workspace=tmp_path,
                # 故意与 session.permission_mode 不同，验证当前值取自会话而不是 settings
                settings=CLISettings(permission_mode="plan"),
                terminal=SimpleNamespace(),
                renderer=SimpleNamespace(),
                config_path=tmp_path / "config.yaml",
                session_id="test-session",
            )

        async def apply_setting(self, key, value):
            assert key == "permission_mode"
            switched.append(value)
            self.session.permission_mode = value
            self.settings = CLISettings(permission_mode=value)

    monkeypatch.setattr(
        "box_agent.cli_commands._cyclable_permission_modes",
        lambda session: ["default", "acceptEdits", "plan"],
    )
    controller = FakeController()
    assert asyncio.run(controller.cycle_permission_mode()) == "acceptEdits"
    assert asyncio.run(controller.cycle_permission_mode()) == "plan"
    assert asyncio.run(controller.cycle_permission_mode()) == "default"
    assert switched == ["acceptEdits", "plan", "default"]
    assert controller.session.permission_mode == "default"


def test_context_low_footer_messages():
    # >= 20% 不显示右侧提示
    ok = format_footer_line("default", context_remaining_percent=25, auto_compact=True, width=100)
    assert "Context" not in fragments_text(ok)

    # < 20% 且开启自动压缩
    auto_on = format_footer_line("default", context_remaining_percent=12, auto_compact=True, width=100)
    assert ("class:warning", "Context left until auto-compact: 12%") in auto_on

    # < 20% 且关闭自动压缩
    auto_off = format_footer_line("default", context_remaining_percent=8, auto_compact=False, width=120)
    assert (
        "class:warning",
        "Context low (8% remaining) · Run /compact to compact & continue",
    ) in auto_off


# ---------------------------------------------------------------------------
# U02 遗留修复：清空输入时斜杠菜单与 @ 文件菜单同步关闭
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("clear_seq", ["\x15", "\x03", "\x1b\x1b"])
def test_clearing_input_closes_slash_and_file_menus(tmp_path, clear_seq):
    (tmp_path / "alpha.py").write_text("x = 1\n", encoding="utf-8")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        # 斜杠菜单打开 -> 清空后同步关闭
        pipe.send_text("/he")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text(clear_seq)
        await wait_until(lambda: terminal.session.default_buffer.text == "")
        assert terminal._menu.open is False
        assert terminal._file_menu.open is False

        # @ 文件菜单打开 -> 清空后同步关闭
        pipe.send_text("@al")
        await wait_until(lambda: terminal._file_menu.open)
        pipe.send_text(clear_seq)
        await wait_until(lambda: terminal.session.default_buffer.text == "")
        assert terminal._file_menu.open is False
        assert terminal._menu.open is False

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# §4.2 上方区域顺序、圆角边框、窄终端、CJK 与无颜色
# ---------------------------------------------------------------------------


def test_above_input_region_order_border_and_indicator(tmp_path):
    now = [100.0]
    renderer = TerminalRenderer(theme="dark", color=True, clock=lambda: now[0])
    renderer.activity = "thinking"
    now[0] = 102.0

    with create_pipe_input() as pipe:
        terminal = make_terminal(
            tmp_path,
            pipe,
            columns=60,
            queued_messages=lambda: ["queued one"],
            tasks_provider=lambda: [{"task": "check", "status": "pending"}],
            todo_panel_formatter=renderer.format_todo_panel,
            indicator=renderer.indicator_fragments,
        )
        terminal._show_tasks = True

        # 上下各一条占满宽度的横线，无左右边框（ui.md §4.2）
        top = terminal._top_border_fragments()
        bottom = terminal._bottom_border_fragments()
        assert top == [("class:promptborder", "─" * 60)]
        assert bottom == [("class:promptborder", "─" * 60)]
        assert calculate_display_width(fragments_text(top)) == 60

        # 上方区域按 排队消息 -> 任务列表 -> 运行中指示器 顺序排布在输入框之前
        children = terminal.session.layout.container.get_children()
        assert len(children) >= 4
        assert "queued one" in fragments_text(terminal._queued_fragments())
        assert "☐ check" in fragments_text(terminal._tasks_fragments())
        ind_text = fragments_text(terminal._indicator_fragments())
        assert ind_text.split("…", 1)[0][2:] in {
            "Thinking", "Working", "Pondering", "Crafting", "Computing",
            "Brewing", "Cultivating", "Deliberating", "Mulling", "Tinkering",
        }
        assert ind_text.endswith("… (2s)")
        assert "esc to interrupt" not in ind_text
        terminal.set_busy(True)
        assert "esc to interrupt" in fragments_text(terminal._footer_fragments())


def test_narrow_terminal_cjk_and_no_color(tmp_path):
    # 窄终端（50 列）下快捷键面板与底栏、排队消息、任务列表均不超过 50 列
    width = 50
    panel = format_shortcuts_panel(width)
    for line in fragments_text(panel).splitlines():
        assert calculate_display_width(line) <= width

    footer = format_footer_line("full", context_remaining_percent=10, auto_compact=False, width=width)
    for line in fragments_text(footer).splitlines():
        assert calculate_display_width(line) <= width

    queued = format_queued_messages(["这是一段很长的中文排队消息用于验证窄终端下的显示宽度截断效果与省略号"], width)
    for line in fragments_text(queued).splitlines():
        assert calculate_display_width(line) <= width

    tasks = format_task_list([{"task": "这是一段很长的中文任务描述用于验证窄终端显示宽度截断", "status": "in_progress"}], width)
    assert calculate_display_width(fragments_text(tasks)) <= width

    # 无颜色主题（plain）不输出颜色规则
    with create_pipe_input() as pipe:
        plain_terminal = make_terminal(tmp_path, pipe, theme="plain", columns=50)
        assert plain_terminal.session.style.style_rules == []


def test_long_paste_history_up_and_draft_handover_expand_full_text(tmp_path):
    body = "line1\nline2\nline3\nline4\nline5"

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text(f"\x1b[200~{body}\x1b[201~")
        await wait_until(lambda: terminal.session.default_buffer.text == "[Pasted text #1 +4 lines]")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == body

        # ↑ 取回上一条历史再提交，模型收到的是全文而不是占位符
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[A")
        await wait_until(lambda: terminal.session.default_buffer.text == body)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == body

        # 草稿交接：粘贴 5 行 -> finish_read -> take_draft() -> 新 TerminalInput 提交全文
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        pipe.send_text(f"\x1b[200~{body}\x1b[201~")
        await wait_until(lambda: terminal.session.default_buffer.text == "[Pasted text #1 +4 lines]")
        assert await asyncio.wait_for(terminal.finish_read(pending), 2) is None
        draft = terminal.take_draft()
        assert draft == body

        next_terminal = make_terminal(tmp_path, pipe, commands={})
        next_terminal.restore_draft(draft)
        pending = asyncio.create_task(next_terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == body

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_shift_tab_async_failure_keeps_input_responsive_and_mode_unchanged(tmp_path):
    state = {"mode": "acceptEdits"}
    called = asyncio.Event()
    loop_exceptions: list[dict] = []

    async def failing_cycle():
        called.set()
        raise RuntimeError("permission switch rejected")

    async def exercise(pipe):
        loop = asyncio.get_running_loop()
        previous_handler = loop.get_exception_handler()
        loop.set_exception_handler(lambda _loop, context: loop_exceptions.append(context))
        try:
            terminal = make_terminal(
                tmp_path,
                pipe,
                commands={},
                permission_mode=lambda: state["mode"],
                cycle_permission_mode=failing_cycle,
            )
            pending = asyncio.create_task(terminal.read())
            await asyncio.sleep(0.05)

            pipe.send_text("\x1b[Z")
            await asyncio.wait_for(called.wait(), 2)
            await asyncio.sleep(0.05)

            assert loop_exceptions == []
            assert terminal._footer_fragments() == [
                ("", "  "),
                ("class:autoaccept", "⏵⏵ accept edits"),
                ("class:inactive", "(shift+tab)"),
            ]

            pipe.send_text("still responsive\r")
            assert await asyncio.wait_for(pending, 2) == "still responsive"
        finally:
            loop.set_exception_handler(previous_handler)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
