"""/help 与 /todos 面板的内容生成（U17，ui.md §5.5）。

面板内容在这里生成，cli_commands.py 只做接线：取数据、开面板。
面板用 cli_input 的标签面板（PanelTab 与 show_panel），样式由那里负责，这里只出纯文本行。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from box_agent.cli_input import PanelTab, format_shortcuts_panel
from box_agent.terminal_commands import command_entries, command_label
from box_agent.utils import calculate_display_width


__all__ = [
    "HELP_INTRO",
    "SHORTCUTS_HEADING",
    "TODO_EMPTY",
    "commands_lines",
    "custom_command_lines",
    "general_lines",
    "help_tabs",
    "todo_item_text",
    "todo_lines",
    "todos_tab",
    "wrap_lines",
]


HELP_INTRO = ("Box Agent understands your codebase, makes edits with your permission, "
              "and executes commands — right from your terminal.")

SHORTCUTS_HEADING = "Shortcuts"

TODO_EMPTY = "No todos currently tracked"


def wrap_lines(text: str, width: int) -> list[str]:
    """按显示宽度折行，优先在空格处断开，不丢字符。"""

    if width <= 0:
        return [text]
    result: list[str] = []
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split(" "):
            candidate = f"{current} {word}" if current else word
            if calculate_display_width(candidate) <= width:
                current = candidate
                continue
            if current:
                result.append(current)
                current = ""
            while calculate_display_width(word) > width:
                head, word = _split_at_width(word, width)
                result.append(head)
            current = word
        result.append(current)
    return result


def _split_at_width(text: str, width: int) -> tuple[str, str]:
    """按显示宽度切出不超过宽度的一段，余下部分另行折行。"""

    used = 0
    for index, char in enumerate(text):
        char_width = calculate_display_width(char)
        if used + char_width > width:
            return text[:index], text[index:]
        used += char_width
    return text, ""


def general_lines(width: int) -> list[str]:
    """general 标签：说明句与 Shortcuts（内容与 §4.3 的 ? 面板一致）。"""

    lines = wrap_lines(HELP_INTRO, width)
    lines.append("")
    lines.append(SHORTCUTS_HEADING)
    shortcuts = "".join(text for _, text in format_shortcuts_panel(width))
    lines.extend(shortcuts.split("\n"))
    return lines


def commands_lines(commands: Mapping[str, str], width: int) -> list[str]:
    """commands 标签：COMMANDS 里每个命令的规范名称与说明，别名不单列。"""

    lines: list[str] = []
    for entry in command_entries(commands):
        lines.extend(wrap_lines(f"{command_label(entry.name)}  {entry.description}", width))
    return lines


def custom_command_lines(skills: Sequence[Mapping[str, Any]], width: int) -> list[str]:
    """custom-commands 标签：可用 /<名称> 直接调用的 Skill 名称与说明。"""

    lines: list[str] = []
    for skill in skills:
        lines.extend(wrap_lines(f"/{skill['name']}  {skill['description']}", width))
    return lines


def todo_item_text(item: Mapping[str, Any]) -> str:
    """单条任务项的纯文本，状态符号与 cli_renderer.format_todo_panel 一致。"""

    content = str(item.get("task") or item.get("content") or "")
    content = content.replace("\r\n", " ").replace("\n", " ").strip()
    status = str(item.get("status") or "pending").lower()
    prefix = "☒ " if status == "completed" else "☐ "
    return prefix + content


def todo_lines(items: Sequence[Mapping[str, Any]], width: int) -> list[str]:
    """Todos 面板内容：按 §4.7 的状态符号列出全部任务项，不截断。"""

    if not items:
        return [TODO_EMPTY]
    lines: list[str] = []
    for item in items:
        lines.extend(wrap_lines(todo_item_text(item), width))
    return lines


def help_tabs(*, commands: Mapping[str, str], skills: Sequence[Mapping[str, Any]] = (),
              width: int) -> list[PanelTab]:
    """构造 /help 面板的标签页；没有可用 Skill 时不显示 custom-commands。"""

    tabs = [
        PanelTab("general", lines=general_lines(width)),
        PanelTab("commands", lines=commands_lines(commands, width)),
    ]
    if skills:
        tabs.append(PanelTab("custom-commands", lines=custom_command_lines(skills, width)))
    return tabs


def todos_tab(items: Sequence[Mapping[str, Any]], width: int) -> PanelTab:
    """构造 /todos 与无参 /tasks 的只读 Todos 面板。"""

    return PanelTab("Todos", lines=todo_lines(items, width))
