"""全屏会话区的单列滚动条；轨道与滑块不属于可复制的正文。"""

from __future__ import annotations

from bisect import bisect_right
from typing import TYPE_CHECKING

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.layout import Window
from prompt_toolkit.layout.mouse_handlers import MouseHandlers
from prompt_toolkit.layout.screen import Char, Screen, WritePosition
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType

if TYPE_CHECKING:
    from prompt_toolkit.key_binding.key_bindings import NotImplementedOrNone

    from box_agent.cli_screen import _Entry, _WindowTranscriptControl


class _RowIndex:
    """按不可变条目复用折行高度，前缀和用于在显示行与条目锚点间换算。"""

    def __init__(self) -> None:
        self.width = 0
        self.entries: tuple[_Entry, ...] = ()
        self.starts = [0]

    def measure(self, control: _WindowTranscriptControl, entries: tuple[_Entry, ...], width: int) -> int:
        if self.width == width and entries is self.entries:
            return self.starts[-1]
        old = self.entries if self.width == width else ()
        # 流式写入一般只改变末项；元组比较可跳过全部未变的条目。
        keep = len(old) - 1
        if keep > 0 and entries[:keep] == old[:keep]:
            starts = self.starts[:keep + 1]
        else:
            keep = 0
            starts = [0]
        shift = entries[0].seq - old[0].seq if entries and old else 0
        for i, entry in enumerate(entries[keep:], keep + shift):
            if 0 <= i < len(old) and old[i] is entry:
                count = self.starts[i + 1] - self.starts[i]
            else:
                count = control.entry_height(entry, width)
            starts.append(starts[-1] + count)
        self.width, self.entries, self.starts = width, entries, starts
        return starts[-1]

    def position(self, row: int) -> tuple[int, int]:
        i = bisect_right(self.starts, row) - 1
        return self.entries[i].seq, row - self.starts[i]

    def offset(self, anchor: tuple[int, int]) -> int:
        seq, subrow = anchor
        i = seq - self.entries[0].seq
        if i < 0:
            return 0
        return min(self.starts[i] + subrow, self.starts[i + 1] - 1)


class TranscriptWindow(Window):
    """给溢出的会话保留一列；只有拖动期间才捕获其它区域的鼠标。"""

    def __init__(self, control: _WindowTranscriptControl) -> None:
        super().__init__(control, wrap_lines=False)
        self.control = control
        self._full = _RowIndex()
        self._body = _RowIndex()
        self._grip: int | None = None
        self._saved: MouseHandlers | None = None

    def write_to_screen(
        self, screen: Screen, mouse_handlers: MouseHandlers, write_position: WritePosition,
        parent_style: str, erase_bg: bool, z_index: int | None,
    ) -> None:
        control = self.control
        entries = control.transcript._entries
        p = write_position
        # 先按完整宽度判断，避免滚动条自身造成折行后无法消失。
        fits = len(entries) <= p.height and (
            self._full.measure(control, entries, max(1, p.width)) <= p.height
        )
        if fits or p.width < 3 or p.height < 2:
            if fits and not control.following:
                control.scroll_end()
            if self._grip is not None:
                self._release(get_app())
            if self._body.entries:
                self._body = _RowIndex()
            super().write_to_screen(screen, mouse_handlers, p, parent_style, erase_bg, z_index)
            return

        if len(entries) > p.height and self._full.entries:
            self._full = _RowIndex()
        total = self._body.measure(control, entries, p.width - 1)
        self._limit = total - p.height
        offset = self._limit if control.following else self._body.offset(control._anchor)
        if not control.following and offset >= self._limit:
            control.scroll_end()

        body = WritePosition(p.xpos, p.ypos, p.width - 1, p.height)
        super().write_to_screen(screen, mouse_handlers, body, parent_style, erase_bg, z_index)
        self._y = p.ypos
        self._size = max(1, min(p.height - 1, round(p.height * p.height / total)))
        self._travel = p.height - self._size
        self._top = self._travel if control.following else min(
            self._travel - 1, round(self._travel * offset / self._limit)
        )
        x = p.xpos + p.width - 1
        for row in range(p.height):
            thumb = self._top <= row < self._top + self._size
            screen.data_buffer[p.ypos + row][x] = (
                Char("┃", "class:suggestion") if thumb else Char("│", "class:subtle")
            )
        mouse_handlers.set_mouse_handler_for_range(x, x + 1, p.ypos, p.ypos + p.height, self._mouse)

    def _mouse(self, event: MouseEvent) -> NotImplementedOrNone:
        app = get_app()
        if self not in app.layout.walk_through_modal_area():
            return NotImplemented
        self.control.clear_prompt_hover()
        if event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            return self.control.mouse_handler(event)
        if event.event_type is MouseEventType.MOUSE_DOWN and event.button is MouseButton.LEFT:
            row = event.position.y - self._y
            self._grip = row - self._top
            if not 0 <= self._grip < self._size:
                self._grip = self._size // 2
                self._seek(row)
            self._last_row = row
            app.after_render += self._capture
            self._capture(app)
            return None
        # 正文拖选到最右列仍能结束复制。
        if self.control._drag_origin is not None:
            return self.control.mouse_handler(event)
        return NotImplemented

    def _seek(self, row: int) -> None:
        top = min(self._travel, max(0, row - self._grip))
        if top == self._travel:
            self.control.scroll_end()
        else:
            offset = round(top * self._limit / self._travel)
            self.control._settle(self._body.entries, self._body.position(offset))

    def _capture(self, app: Application) -> None:
        # 重绘会替换整张鼠标表，按下时也要立即捕获同一批次的移动与松开事件。
        if app.is_done:
            self._release(app)
            return
        self._saved = app.renderer.mouse_handlers
        size = app.output.get_size()
        handlers = MouseHandlers()
        handlers.set_mouse_handler_for_range(0, size.columns, 0, size.rows, self._drag)
        app.renderer.mouse_handlers = handlers

    def _release(self, app: Application) -> None:
        app.after_render -= self._capture
        if self._saved is not None:
            app.renderer.mouse_handlers = self._saved
        self._saved = None
        self._grip = None

    def _drag(self, event: MouseEvent) -> NotImplementedOrNone:
        app = get_app()
        moving = event.event_type is MouseEventType.MOUSE_MOVE and event.button is MouseButton.LEFT
        if moving or event.event_type is MouseEventType.MOUSE_UP:
            row = event.position.y - self._y
            if row != self._last_row:
                self._seek(row)
                self._last_row = row
            if not moving:
                self._release(app)
            return None
        # 在终端外松开时可能收不到抬起事件，不吞掉用户的下一次点击。
        self._release(app)
        pos = event.position
        return app.renderer.mouse_handlers.mouse_handlers[pos.y][pos.x](event)
