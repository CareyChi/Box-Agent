"""`/resume` 会话选择器（U12，ui.md §5.5）。

组件只做显示与按键：条目、消息数与预览来自 `session_control.SessionService`，
重命名走传入的 rename 服务，恢复动作由命令层沿用 `/resume ID` 路径。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import Layout, Window

from .cli_input import SELECTOR_MAX_ROWS, _wrap_fragments, render_selector_lines
from .cli_screen import ClickControl, prepare_dialog
from .session_control import SessionEntry, normalized_cwd

__all__ = ["RESUME_KEY_HINT", "RESUME_TITLE", "choose_session", "format_resume_fragments", "relative_time"]

RESUME_TITLE = "Resume session"
# ui.md §5.5 的按键提示原文
RESUME_KEY_HINT = ("↑/↓ to select · Enter to resume · Space to preview · Ctrl+R to rename · "
                   "Ctrl+A all projects · type to search · Esc to cancel")
# 两行一条，条目窗口取通用选择器行数的一半
VISIBLE_ENTRIES = SELECTOR_MAX_ROWS // 2


def relative_time(timestamp_ms: int, *, now: float | None = None) -> str:
    """把毫秒时间戳格式化为相对时间。"""

    seconds = max(0, int((time.time() if now is None else now) - timestamp_ms / 1000))
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= size:
            count = seconds // size
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    return "just now"


def _inner_width(width: int) -> int:
    return max(1, width)


def format_resume_fragments(
    body: Sequence[Sequence[tuple[str, str]]],
    *,
    width: int,
    footer: str | None = None,
) -> list[tuple[str, str]]:
    """按 ui.md §3.1、§5.5 构造选择器：顶线、标题、条目与底部按键提示。"""

    lines = [[("class:text bold", RESUME_TITLE)], *[list(line) for line in body]]
    if footer:
        lines.extend(_wrap_fragments([("class:inactive", footer)], _inner_width(width)))
    return render_selector_lines(lines, width=width)


def _entry_lines(entries: Sequence[SessionEntry], selection: int) -> list[list[tuple[str, str]]]:
    """两行一条：标题，以及 `<相对时间> · <消息数> messages`（`inactive` 色）。"""

    offset = max(0, min(selection - VISIBLE_ENTRIES + 1, len(entries) - VISIBLE_ENTRIES))
    lines: list[list[tuple[str, str]]] = []
    for index, entry in enumerate(entries[offset:offset + VISIBLE_ENTRIES], start=offset):
        title = " ".join(entry.info.title.split())
        detail = f"{relative_time(entry.info.updated_at)} · {entry.message_count} messages"
        if index == selection:
            lines.append([("class:suggestion", f"❯ {title}")])
        else:
            lines.append([("class:text", f"  {title}")])
        lines.append([("class:inactive", f"  {detail}")])
    return lines


class _Selector:
    """选择器状态：列表、只读预览与重命名三种模式。"""

    def __init__(
        self,
        sessions: Any,
        *,
        workspace: Path,
        current: str | None,
        rename: Callable[[str, str], None],
    ) -> None:
        self._sessions = sessions
        self._workspace = workspace
        self._cwd = normalized_cwd(workspace)
        self._current = current
        self._rename = rename
        self._all_projects = False
        self._query = ""
        self._selection = 0
        self._mode = "list"
        self._scroll = 0
        self._title = ""
        self._all_entries: list[SessionEntry] = []
        self._entries: list[SessionEntry] = []
        self._read()
        self._load(self._current)

    def _read(self) -> None:
        """读取一次全部会话；之后筛选、移动与切换范围都在内存中完成。"""

        self._all_entries = list(self._sessions.entries(workspace=None))

    def _load(self, keep: str | None = None) -> None:
        """按当前目录或全部项目取条目，并按查询词筛选标题与用户消息正文。"""

        entries = self._all_entries
        if not self._all_projects:
            entries = [entry for entry in entries if entry.info.cwd == self._cwd]
        if self._query:
            folded = self._query.casefold()
            entries = [entry for entry in entries if folded in entry.search_text.casefold()]
        self._entries = entries
        self._selection = next(
            (index for index, entry in enumerate(self._entries) if entry.info.session_id == keep), 0)

    def _selected(self) -> SessionEntry:
        return self._entries[self._selection]

    def _apply_rename(self, session_id: str, title: str) -> None:
        """只更新内存中该条目的标题，不重读会话日志，选中项保持不变。"""

        def renamed(entry: SessionEntry) -> SessionEntry:
            if entry.info.session_id != session_id:
                return entry
            return replace(
                entry,
                info=replace(entry.info, title=title),
                search_text="\n".join((title, *entry.search_text.split("\n")[1:])),
            )

        self._all_entries = [renamed(entry) for entry in self._all_entries]
        self._entries = [renamed(entry) for entry in self._entries]

    def _preview_lines(self, inner_width: int) -> list[list[tuple[str, str]]]:
        """预览按行渲染：正文含换行时按面板可用宽度逐行折行。"""

        lines: list[list[tuple[str, str]]] = []
        for role, text in self._selected().preview:
            prefix = f"{role}: "
            for index, line in enumerate(text.splitlines()):
                label = prefix if index == 0 else " " * len(prefix)
                lines.extend(_wrap_fragments([("class:text", f"{label}{line}")], inner_width))
        return lines

    def fragments(self, width: int) -> list[tuple[str, str]]:
        if self._mode == "preview":
            lines = self._preview_lines(_inner_width(width))
            body = lines[self._scroll:self._scroll + SELECTOR_MAX_ROWS]
            return format_resume_fragments(body, width=width)
        body: list[list[tuple[str, str]]] = []
        if self._mode == "rename":
            body.append([("class:text", f"Rename: {self._title}")])
        elif self._query:
            body.append([("class:inactive", f"Filter: {self._query}")])
        if not self._entries:
            body.append([("class:inactive", "No matching options")])
        else:
            body.extend(_entry_lines(self._entries, self._selection))
        return format_resume_fragments(body, width=width, footer=RESUME_KEY_HINT)

    def click(self, row: int, _column: int) -> None:
        if self._mode != "list":
            return
        relative = row - 2 - bool(self._query)
        offset = max(0, self._selection - VISIBLE_ENTRIES + 1)
        index = offset + relative // 2
        if 0 <= relative < 2 * VISIBLE_ENTRIES and index < len(self._entries):
            get_app().exit(result=self._entries[index].info.session_id)

    def bind(self, bindings: KeyBindings) -> None:
        """登记选择器按键；列表、预览与重命名共用一张按键表。"""

        @bindings.add("up")
        @bindings.add("c-p")
        def previous(event) -> None:
            if self._mode == "preview":
                self._scroll = max(0, self._scroll - 1)
            elif self._mode == "list" and self._entries:
                self._selection = (self._selection - 1) % len(self._entries)
            event.app.invalidate()

        @bindings.add("down")
        @bindings.add("c-n")
        def next_choice(event) -> None:
            if self._mode == "preview":
                limit = max(0, len(self._preview_lines(_inner_width(event.app.output.get_size().columns)))
                            - SELECTOR_MAX_ROWS)
                self._scroll = min(limit, self._scroll + 1)
            elif self._mode == "list" and self._entries:
                self._selection = (self._selection + 1) % len(self._entries)
            event.app.invalidate()

        @bindings.add("enter")
        def accept(event) -> None:
            if self._mode == "rename":
                if self._title.strip():
                    session_id = self._selected().info.session_id
                    self._rename(session_id, self._title)
                    self._apply_rename(session_id, self._title)
                    self._mode = "list"
            elif self._mode == "list" and self._entries:
                event.app.exit(result=self._selected().info.session_id)
            event.app.invalidate()

        @bindings.add("space")
        def preview(event) -> None:
            if self._mode == "rename":
                self._title += " "
            elif self._mode == "list" and self._entries:
                self._mode = "preview"
                self._scroll = 0
            event.app.invalidate()

        @bindings.add("c-r")
        def rename(event) -> None:
            if self._mode == "list" and self._entries:
                self._mode = "rename"
                self._title = ""
            event.app.invalidate()

        @bindings.add("c-a")
        def toggle_projects(event) -> None:
            if self._mode == "list":
                keep = self._selected().info.session_id if self._entries else None
                self._all_projects = not self._all_projects
                self._load(keep=keep)
            event.app.invalidate()

        @bindings.add("backspace")
        def backspace(event) -> None:
            if self._mode == "rename" and self._title:
                self._title = self._title[:-1]
            elif self._mode == "list" and self._query:
                self._query = self._query[:-1]
                self._load()
            event.app.invalidate()

        @bindings.add("escape")
        @bindings.add("c-c")
        def cancel(event) -> None:
            if self._mode == "list":
                event.app.exit(result=None)
            else:
                self._mode = "list"
            event.app.invalidate()

        @bindings.add(Keys.Any)
        def search(event) -> None:
            if not (event.data and event.data.isprintable()):
                return
            if self._mode == "rename":
                self._title += event.data
            elif self._mode == "list" and event.data != " ":
                self._query += event.data
                self._load()
            event.app.invalidate()


async def choose_session(
    terminal: Any,
    sessions: Any,
    *,
    workspace: Path,
    current: str | None = None,
    rename: Callable[[str, str], None],
) -> str | None:
    """在输入框位置运行 `/resume` 会话选择器；返回要恢复的会话 ID，取消时返回 None。"""

    async with terminal.pause():
        selector = _Selector(sessions, workspace=workspace, current=current, rename=rename)
        bindings = KeyBindings()
        selector.bind(bindings)
        control = ClickControl(lambda: selector.fragments(terminal.columns()), selector.click, focusable=True)
        window = Window(control, dont_extend_height=True, wrap_lines=False)
        dialog = Application(
            layout=Layout(window, focused_element=control),
            key_bindings=bindings,
            style=terminal.session.style,
            erase_when_done=True,
            input=terminal.session.input,
            output=terminal.session.output,
        )
        prepare_dialog(dialog)
        return await dialog.run_async()
