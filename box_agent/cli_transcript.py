"""完整记录视图（ui.md §4.10）：记录渲染器收到的原始数据，并在备用屏幕全屏重放。"""

from __future__ import annotations

import asyncio
import io
import sys
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from prompt_toolkit.application import (
    Application,
    create_app_session,
    get_app_or_none,
    in_terminal,
)
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl

from box_agent import cli_theme
from box_agent.events import AgentEvent, ContentEvent, ThinkingEvent, ToolCallResult

if TYPE_CHECKING:
    from box_agent.cli_renderer import TerminalRenderer

ENTRY_USER = "user"
ENTRY_SHELL_COMMAND = "shell_command"
ENTRY_SHELL_RESULT = "shell_result"
ENTRY_SHELL_INTERRUPTED = "shell_interrupted"
ENTRY_EVENT = "event"

FOOTER_TEXT = "Showing detailed transcript · Ctrl+O to toggle"

__all__ = [
    "ENTRY_EVENT",
    "ENTRY_SHELL_COMMAND",
    "ENTRY_SHELL_INTERRUPTED",
    "ENTRY_SHELL_RESULT",
    "ENTRY_USER",
    "FOOTER_TEXT",
    "Transcript",
    "TranscriptEntry",
    "TranscriptView",
    "close_active_view",
    "recorded_event",
    "show_transcript",
]


@dataclass(frozen=True)
class TranscriptEntry:
    """一条记录：渲染器收到的原始数据、发生时间与当时的模型名。

    恢复会话时重放的消息没有原始时间，`at` 为 None。
    """

    kind: str
    payload: Any
    at: float | None
    model: str
    summary: str | None = None


class Transcript:
    """本进程内本会话已显示过的记录，按发生顺序追加；随进程或会话对象释放。"""

    def __init__(self) -> None:
        self.entries: list[TranscriptEntry] = []

    def record(self, kind: str, payload: Any, *, model: str, summary: str | None = None,
               replayed: bool = False) -> None:
        self.entries.append(TranscriptEntry(kind, payload, None if replayed else time.time(), model, summary))


def recorded_event(event: AgentEvent) -> AgentEvent:
    """工具结果不保留图片载荷：视图不显示图片，记录也不需要长期持有。"""

    if isinstance(event, ToolCallResult) and (
        event.image_content is not None or event.image_source is not None
    ):
        return replace(event, image_content=None, image_source=None)
    return event


def _is_assistant_output(entry: TranscriptEntry) -> bool:
    return entry.kind == ENTRY_EVENT and isinstance(entry.payload, (ThinkingEvent, ContentEvent))


def _replay_entry(renderer: TerminalRenderer, entry: TranscriptEntry) -> None:
    """把一条记录交给展开模式的渲染器重放，复用现有渲染函数。"""

    if entry.kind == ENTRY_USER:
        renderer.render_user_echo(entry.payload)
    elif entry.kind == ENTRY_SHELL_COMMAND:
        renderer.render_shell_command(entry.payload)
    elif entry.kind == ENTRY_SHELL_RESULT:
        renderer.render_shell_result(entry.payload, expanded=True)
    elif entry.kind == ENTRY_SHELL_INTERRUPTED:
        renderer.render_shell_interrupted()
    else:
        renderer.render(entry.payload)
        if entry.summary:
            renderer._emit_result_lines(entry.summary.splitlines(), token="inactive", expanded=True)


def _header_line(entry: TranscriptEntry) -> str:
    """助手消息上方的模型行；没有原始时间的重放条目只显示模型名（ui.md §4.10）。"""

    if entry.at is None:
        return entry.model
    return f"{time.strftime('%H:%M:%S', time.localtime(entry.at))} · {entry.model}"


class TranscriptView:
    """备用屏幕上的完整记录视图：按条目重放为带样式的行，支持滚动与底部跟随。"""

    def __init__(
        self,
        transcript: Transcript,
        *,
        theme: str | cli_theme.Theme = "auto",
        host: Application | None = None,
        input: Any = None,
        output: Any = None,
    ) -> None:
        self.transcript = transcript
        self.theme = (
            theme
            if isinstance(theme, cli_theme.Theme)
            else cli_theme.resolve_theme(theme, stream=output)
        )
        self._host = host
        self._width = 0
        self._lines: list[str] = []
        self._pending = ""
        self._consumed = 0
        self._in_assistant = False
        self._top = 0
        self._follow = True
        self._closed = asyncio.Event()
        self._renderer: TerminalRenderer
        self._buffer: io.StringIO

        bindings = KeyBindings()

        @bindings.add("up")
        @bindings.add("k")
        def _line_up(event) -> None:
            self._scroll(-1)
            event.app.invalidate()

        @bindings.add("down")
        @bindings.add("j")
        def _line_down(event) -> None:
            self._scroll(1)
            event.app.invalidate()

        @bindings.add("pageup")
        @bindings.add("c-b")
        @bindings.add("b")
        def _page_up(event) -> None:
            self._scroll(-self._height())
            event.app.invalidate()

        @bindings.add("pagedown")
        @bindings.add("c-f")
        @bindings.add("space")
        def _page_down(event) -> None:
            self._scroll(self._height())
            event.app.invalidate()

        @bindings.add("c-u")
        def _half_page_up(event) -> None:
            self._scroll(-max(1, self._height() // 2))
            event.app.invalidate()

        @bindings.add("c-d")
        def _half_page_down(event) -> None:
            self._scroll(max(1, self._height() // 2))
            event.app.invalidate()

        @bindings.add("g")
        @bindings.add("home")
        def _to_top(event) -> None:
            self._top = 0
            self._follow = False
            event.app.invalidate()

        @bindings.add("G")
        @bindings.add("end")
        def _to_bottom(event) -> None:
            self._follow = True
            self._top = self._max_top()
            event.app.invalidate()

        @bindings.add("c-o")
        @bindings.add("q")
        @bindings.add("escape")
        @bindings.add("c-c")
        def _close(event) -> None:
            event.app.exit()

        body = Window(FormattedTextControl(self._body_fragments, focusable=True), wrap_lines=False)
        footer = Window(
            FormattedTextControl(lambda: [("class:inactive", FOOTER_TEXT)]),
            height=1,
            wrap_lines=False,
        )
        self.app = Application(
            layout=Layout(HSplit([body, footer]), focused_element=body),
            key_bindings=bindings,
            style=self.theme.style(),
            full_screen=True,
            refresh_interval=0.1,
            input=input,
            output=output,
        )

    def _new_renderer(self, width: int) -> tuple[TerminalRenderer, io.StringIO]:
        from box_agent.cli_renderer import TerminalRenderer

        buffer = io.StringIO()
        renderer = TerminalRenderer(verbose=True, theme=self.theme, width=width, output=buffer)
        return renderer, buffer

    def _terminal_width(self) -> int:
        return max(20, self.app.output.get_size().columns)

    def _height(self) -> int:
        return max(1, self.app.output.get_size().rows - 1)

    def _max_top(self) -> int:
        return max(0, len(self._lines) - self._height())

    def _scroll(self, delta: int) -> None:
        self._top = min(max(0, self._top + delta), self._max_top())
        self._follow = self._top >= self._max_top()

    def _replay(self, entry: TranscriptEntry) -> None:
        if _is_assistant_output(entry) and not self._in_assistant:
            self._buffer.write(self.theme.ansi(_header_line(entry), "inactive") + "\n")
        _replay_entry(self._renderer, entry)
        self._in_assistant = _is_assistant_output(entry)
        text = self._pending + self._buffer.getvalue()
        self._buffer.seek(0)
        self._buffer.truncate(0)
        parts = text.split("\n")
        self._pending = parts.pop()
        self._lines.extend(parts)

    def _sync(self) -> None:
        """重放新条目；终端宽度变化时整体重放，停在底部时跟随新内容。"""

        # 宿主输入应用停止（如权限请求暂停输入）时视图随之关闭，否则 in_terminal
        # 不结束，宿主的收尾会一直等它。
        if self._host is not None and not self._host.is_running:
            self.close()
        columns = self._terminal_width()
        if columns != self._width:
            self._width = columns
            self._lines = []
            self._pending = ""
            self._in_assistant = False
            self._consumed = 0
            self._renderer, self._buffer = self._new_renderer(columns)
        entries = self.transcript.entries
        for entry in entries[self._consumed:]:
            self._replay(entry)
        self._consumed = len(entries)
        if self._follow:
            self._top = self._max_top()
        else:
            self._top = min(self._top, self._max_top())

    def visible_lines(self) -> list[str]:
        """当前视口内的带样式文本行。"""

        self._sync()
        return self._lines[self._top:self._top + self._height()]

    def _body_fragments(self) -> list[tuple[str, str]]:
        fragments: list[tuple[str, str]] = []
        for line in self.visible_lines():
            fragments.extend(to_formatted_text(ANSI(line)))
            fragments.append(("", "\n"))
        return fragments

    async def run(self) -> None:
        global _active_view
        _active_view = self
        try:
            await self.app.run_async()
        finally:
            _active_view = None
            self._closed.set()

    def close(self) -> None:
        if self.app.is_running and not self.app.is_done:
            self.app.exit()

    async def wait_closed(self) -> None:
        await self._closed.wait()


_active_view: TranscriptView | None = None


async def close_active_view() -> None:
    """显示权限对话或计划批准前关闭记录视图（ui.md §4.10）。"""

    view = _active_view
    if view is None:
        return
    view.close()
    await view.wait_closed()


async def show_transcript(renderer: TerminalRenderer, *, input: Any, output: Any) -> None:
    """在 in_terminal 里打开完整记录视图；期间主屏输出进缓冲，关闭后按原顺序写回主屏。"""

    held = io.StringIO()
    renderer.set_output(held)
    host = get_app_or_none()
    try:
        async with in_terminal():
            # 视图应用使用独立 AppSession：主屏的 stdout 代理仍指向被挂起的外层应用，
            # 其输出排在视图关闭之后，不会写到备用屏幕上。
            with create_app_session():
                view = TranscriptView(
                    renderer.transcript,
                    theme=renderer.theme,
                    host=host,
                    input=input,
                    output=output,
                )
                await view.run()
    finally:
        renderer.set_output(None)
        pending = held.getvalue()
        if pending:
            sys.stdout.write(pending)
            sys.stdout.flush()
