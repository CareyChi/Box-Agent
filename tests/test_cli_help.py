"""U17：/help 与 /todos 面板的内容生成（ui.md §5.5）。"""

from __future__ import annotations

import asyncio
import io

from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.plain_text import PlainTextOutput

from box_agent import cli_input
from box_agent.cli_help import (
    HELP_INTRO,
    TODO_EMPTY,
    commands_lines,
    custom_command_lines,
    general_lines,
    help_tabs,
    todo_lines,
    todos_tab,
    wrap_lines,
)
from box_agent.cli_input import PANEL_TEXT_KEY_HINT, TerminalInput
from box_agent.utils import calculate_display_width


class FixedSizeOutput(PlainTextOutput):
    """固定列数的终端输出，用于窄终端断言。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__(io.StringIO())
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


def make_terminal(tmp_path, pipe, *, columns: int = 80) -> TerminalInput:
    return TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                         commands={}, theme="plain", input=pipe, output=FixedSizeOutput(columns),
                         todo_panel_formatter=lambda items: [])


def record_frames(monkeypatch) -> asyncio.Queue[str]:
    """按渲染顺序记录面板的完整文本。"""

    frames = asyncio.Queue()
    original = cli_input.format_selector_fragments

    def spy(*args, **kwargs):
        fragments = original(*args, **kwargs)
        frames.put_nowait("".join(text for _, text in fragments))
        return fragments

    monkeypatch.setattr(cli_input, "format_selector_fragments", spy)
    return frames


def compact(text: str) -> str:
    return "".join(text.split())


def test_general_tab_shows_the_intro_and_the_question_panel_shortcuts():
    lines = general_lines(76)
    joined = "\n".join(lines)

    assert "Shortcuts" in lines
    assert compact(HELP_INTRO) in compact(joined)
    # 逐列读回，不能把第三列的同一行拼入第二列的折行条目。
    rows = lines[lines.index("Shortcuts") + 1:]
    assert len(rows) == 6
    assert [line[:16].strip() for line in rows[:3]] == list(cli_input.SHORTCUT_PANEL_COLUMNS[0])
    middle = [line[18:47].strip() for line in rows]
    assert [*middle[:4], " ".join(middle[4:])] == list(cli_input.SHORTCUT_PANEL_COLUMNS[1])
    assert [line[49:].strip() for line in rows[:5]] == list(cli_input.SHORTCUT_PANEL_COLUMNS[2])


def test_commands_tab_lists_every_command_with_its_description():
    commands = {"/help": "Commands and keyboard shortcuts", "/todos": "Show tracked task items"}

    lines = commands_lines(commands, 76)

    assert lines == ["/help  Commands and keyboard shortcuts", "/todos  Show tracked task items"]


def test_custom_commands_tab_appears_only_when_skills_exist():
    tabs = help_tabs(commands={"/help": "Commands and keyboard shortcuts"}, width=76)

    assert [tab.title for tab in tabs] == ["general", "commands"]

    tabs = help_tabs(commands={"/help": "Commands and keyboard shortcuts"},
                     skills=[{"name": "demo-skill", "description": "Demo skill"}], width=76)

    assert [tab.title for tab in tabs] == ["general", "commands", "custom-commands"]
    assert tabs[2].lines == ["/demo-skill  Demo skill"]


def test_custom_command_lines_use_the_slash_name():
    lines = custom_command_lines([{"name": "demo-skill", "description": "Demo skill"}], 76)

    assert lines == ["/demo-skill  Demo skill"]


def test_todos_panel_lists_every_item_with_section_4_7_symbols():
    items = [{"task": f"Step {index}", "status": "pending"} for index in range(6)]

    lines = todo_lines(items, 76)

    assert len(lines) == 6
    assert lines[0] == "☐ Step 0"
    assert "… +" not in "\n".join(lines)

    items[0]["status"] = "completed"
    items[1]["status"] = "in_progress"
    lines = todo_lines(items, 76)

    assert lines[0] == "☒ Step 0"
    assert lines[1] == "☐ Step 1"
    assert lines[2] == "☐ Step 2"


def test_todos_panel_shows_the_empty_state():
    assert todo_lines([], 76) == [TODO_EMPTY]
    assert todos_tab([], 76).lines == ["No todos currently tracked"]


def test_narrow_terminal_wraps_lines_without_dropping_characters():
    width = 56
    commands = {"/teleport": "Search local workspace paths and contents without a model call"}

    lines = general_lines(width) + commands_lines(commands, width)

    assert all(calculate_display_width(line) <= width for line in lines)
    assert compact(HELP_INTRO) in compact("\n".join(lines))
    assert compact(commands["/teleport"]) in compact("\n".join(lines))


def test_wrap_lines_keeps_every_character():
    text = "alpha beta gamma delta epsilon"

    lines = wrap_lines(text, 11)

    assert lines == ["alpha beta", "gamma delta", "epsilon"]
    assert compact(text) == compact("\n".join(lines))


def test_help_panel_switches_tabs_scrolls_and_closes_with_escape(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    commands = {f"/cmd{index:02d}": f"Command {index}" for index in range(20)}
    tabs = help_tabs(commands=commands, width=56)

    async def next_frame(previous=None):
        # 相同内容可能被重复绘制，等画面真正改变再核对按键结果。
        while True:
            frame = await frames.get()
            if frame != previous:
                return frame

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, columns=60)
        pending = asyncio.create_task(terminal.show_panel("Box Agent 1.0.7", tabs))

        frame = await asyncio.wait_for(next_frame(), 2)
        assert "general" in frame and "commands" in frame
        assert PANEL_TEXT_KEY_HINT in frame
        assert "Box Agent understands your codebase" in frame

        # → 切到 commands 页：内容高于终端时按 ↓ 滚动
        pipe.send_text("\x1b[C")
        frame = await asyncio.wait_for(next_frame(frame), 2)
        assert "/cmd00" in frame and "/cmd09" in frame
        assert "/cmd10" not in frame
        pipe.send_text("\x1b[B")
        frame = await asyncio.wait_for(next_frame(frame), 2)
        assert "/cmd01" in frame and "/cmd10" in frame
        assert "/cmd00" not in frame

        # Esc 关闭面板
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
