"""Ctrl+R 历史搜索的 pipe-input 测试（U15，ui.md §5.5）。"""

from __future__ import annotations

import asyncio

from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent.cli_input import TerminalInput


class FixedSizeOutput(DummyOutput):
    """固定列数的终端输出。"""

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
    raise AssertionError("搜索状态未在预期时间内更新")


def make_terminal(tmp_path, pipe, **kwargs) -> TerminalInput:
    return TerminalInput(
        workspace=tmp_path,
        history_path=tmp_path / "history",
        commands={},
        theme="plain",
        input=pipe,
        output=FixedSizeOutput(),
        todo_panel_formatter=lambda items: [],
        **kwargs,
    )


def hint(terminal: TerminalInput) -> str:
    return "".join(text for _, text in terminal._history_search_fragments())


async def submit(terminal: TerminalInput, pipe, text: str) -> str:
    pending = asyncio.create_task(terminal.read())
    await asyncio.sleep(0.05)
    pipe.send_text(text + "\r")
    return await asyncio.wait_for(pending, 2)


async def seed_history(terminal: TerminalInput, pipe, *entries: str) -> None:
    for entry in entries:
        assert await submit(terminal, pipe, entry) == entry


# ---------------------------------------------------------------------------
# 提示行、当前匹配与接受
# ---------------------------------------------------------------------------


def test_ctrl_r_shows_hint_and_match_in_input_then_tab_accepts(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        await seed_history(terminal, pipe, "alpha build", "beta deploy")

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x12")
        await wait_until(lambda: hint(terminal) == "reverse-i-search: ")
        pipe.send_text("alpha")
        await wait_until(
            lambda: terminal._history_search_fragments()
            == [("class:inactive", "reverse-i-search: alpha")]
        )
        # 当前匹配显示在输入框中
        assert terminal.session.default_buffer.text == "alpha build"

        # Tab 接受并继续编辑
        pipe.send_text("\t")
        await wait_until(lambda: hint(terminal) == "")
        assert terminal.session.default_buffer.text == "alpha build"
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "alpha build"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_ctrl_r_again_finds_earlier_match_and_escape_accepts(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        await seed_history(terminal, pipe, "alpha one", "alpha two")

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x12alpha")
        await wait_until(lambda: hint(terminal) == "reverse-i-search: alpha")

        # 再按 Ctrl+R 依次找更早的匹配
        pipe.send_text("\x12")
        await wait_until(lambda: terminal.session.default_buffer.text == "alpha two")
        pipe.send_text("\x12")
        await wait_until(lambda: terminal.session.default_buffer.text == "alpha one")
        assert hint(terminal) == "reverse-i-search: alpha"

        # Esc 接受并继续编辑
        pipe.send_text("\x1b")
        await wait_until(lambda: hint(terminal) == "")
        assert terminal.session.default_buffer.text == "alpha one"
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "alpha one"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_ctrl_r_enter_accepts_and_submits(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        await seed_history(terminal, pipe, "alpha build", "beta deploy")

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x12alpha\r")
        assert await asyncio.wait_for(pending, 2) == "alpha build"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_ctrl_r_without_match_shows_no_matching_history(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        await seed_history(terminal, pipe, "alpha build")

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x12zzz")
        await wait_until(
            lambda: terminal._history_search_fragments()
            == [("class:inactive", "no matching history: zzz")]
        )
        assert terminal.session.default_buffer.text == ""

        # Esc 接受后输入仍是原草稿
        pipe.send_text("\x1b")
        await wait_until(lambda: hint(terminal) == "")
        assert terminal.session.default_buffer.text == ""
        pipe.send_text("typed\r")
        assert await asyncio.wait_for(pending, 2) == "typed"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 只匹配历史记录，不匹配当前草稿；无匹配时 Enter 不提交
# ---------------------------------------------------------------------------


def test_draft_containing_the_query_does_not_mask_history(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        await seed_history(terminal, pipe, "alpha build", "beta deploy")

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("my alpha note")
        await wait_until(lambda: terminal.session.default_buffer.text == "my alpha note")

        # 草稿含查询词时匹配到的仍是历史记录
        pipe.send_text("\x12alpha")
        await wait_until(lambda: hint(terminal) == "reverse-i-search: alpha")
        assert terminal.session.default_buffer.text == "alpha build"

        pipe.send_text("\t")
        await wait_until(lambda: hint(terminal) == "")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "alpha build"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_draft_only_match_reports_no_matching_history(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        await seed_history(terminal, pipe, "beta deploy")

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("my alpha note")
        await wait_until(lambda: terminal.session.default_buffer.text == "my alpha note")

        # 草稿含查询词而历史无匹配
        pipe.send_text("\x12alpha")
        await wait_until(lambda: hint(terminal) == "no matching history: alpha")
        assert terminal.session.default_buffer.text == "my alpha note"

        # Esc 接受后输入仍是原草稿
        pipe.send_text("\x1b")
        await wait_until(lambda: hint(terminal) == "")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "my alpha note"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_enter_without_match_neither_submits_nor_leaves_search(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        await seed_history(terminal, pipe, "alpha build")

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("unsent draft")
        await wait_until(lambda: terminal.session.default_buffer.text == "unsent draft")
        pipe.send_text("\x12zzz")
        await wait_until(lambda: hint(terminal) == "no matching history: zzz")

        # 无匹配时 Enter 不提交，停留在搜索状态
        pipe.send_text("\r")
        await asyncio.sleep(0.1)
        assert not pending.done()
        assert hint(terminal) == "no matching history: zzz"
        assert terminal.session.default_buffer.text == "unsent draft"

        # 改查询词直到匹配，Enter 接受并提交
        pipe.send_text("\x7f\x7f\x7f")
        await wait_until(lambda: hint(terminal) == "reverse-i-search: ")
        pipe.send_text("alpha\r")
        assert await asyncio.wait_for(pending, 2) == "alpha build"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_shortcuts_panel_lists_the_transcript_shortcut(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("?")
        await wait_until(lambda: bool(terminal._shortcuts_fragments()))
        panel = "".join(text for _, text in terminal._shortcuts_fragments())
        # 条目超出列宽时在列内折行，按去空白后的文本比对
        compact_panel = "".join(panel.split())
        assert "".join("ctrl+o to see full transcript".split()) in compact_panel
        assert "ctrl + o to expand" not in panel

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 取消并恢复原草稿
# ---------------------------------------------------------------------------


def test_ctrl_c_and_empty_query_backspace_cancel_and_restore_draft(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        await seed_history(terminal, pipe, "alpha build")

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("unsent draft")
        await wait_until(lambda: terminal.session.default_buffer.text == "unsent draft")

        # Ctrl+C 取消并恢复原草稿
        pipe.send_text("\x12alpha")
        await wait_until(lambda: hint(terminal) == "reverse-i-search: alpha")
        pipe.send_text("\x03")
        await wait_until(lambda: hint(terminal) == "")
        assert terminal.session.default_buffer.text == "unsent draft"

        # 查询非空时 Backspace 删除查询词
        pipe.send_text("\x12alp")
        await wait_until(lambda: hint(terminal) == "reverse-i-search: alp")
        pipe.send_text("\x7f")
        await wait_until(lambda: hint(terminal) == "reverse-i-search: al")
        pipe.send_text("\x7f\x7f")
        await wait_until(lambda: hint(terminal) == "reverse-i-search: ")
        assert terminal.session.default_buffer.text == "unsent draft"

        # 查询为空时 Backspace 取消并恢复原草稿
        pipe.send_text("\x7f")
        await wait_until(lambda: hint(terminal) == "")
        assert terminal.session.default_buffer.text == "unsent draft"

        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "unsent draft"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 普通模式与 shell 模式各用自己的历史
# ---------------------------------------------------------------------------


def test_shell_mode_search_uses_shell_history(tmp_path):
    received: list[str] = []

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path, pipe, on_shell_command=lambda command: received.append(command)
        )
        assert await submit(terminal, pipe, "chat message") == "chat message"

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("!")
        await wait_until(lambda: terminal.shell_mode)

        # shell 历史里没有聊天消息
        pipe.send_text("\x12chat")
        await wait_until(lambda: hint(terminal) == "no matching history: chat")
        pipe.send_text("\x1b")
        await wait_until(lambda: hint(terminal) == "")

        pipe.send_text("echo from-shell\r")
        await wait_until(lambda: received == ["echo from-shell"])
        await wait_until(lambda: not terminal.shell_mode)

        pipe.send_text("!")
        await wait_until(lambda: terminal.shell_mode)
        pipe.send_text("\x12from-shell")
        await wait_until(lambda: hint(terminal) == "reverse-i-search: from-shell")
        await asyncio.sleep(0.05)
        pipe.send_text("\t")
        await wait_until(lambda: terminal.session.default_buffer.text == "echo from-shell")

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
