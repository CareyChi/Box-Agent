"""全屏渲染的会话区组件（ui.md §4.11）。

终端输入、对话框与记录视图共用同一备用屏：

- `ScreenTranscript`：类文件对象的会话缓冲区，保留 SGR 样式，支持分多次写入的半行、
  `\\r` 回到行首覆盖当前行、可原地更新的内容块。
- `TranscriptControl`：会话区的 prompt_toolkit 控件，按显示宽度折行，跟随底部，
  支持滚动、拖选复制与双击展开块。
- `Screen`：备用屏进出、包装 output、整屏布局、按键与输出重定向。
"""

from __future__ import annotations

import os
import re
import sys
import threading
from bisect import bisect_left, bisect_right
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from time import monotonic
from typing import TYPE_CHECKING, Callable, Iterator, NamedTuple

from prompt_toolkit.application import Application
from prompt_toolkit.application.current import get_app_or_none
from prompt_toolkit.filters import to_filter
from prompt_toolkit.cursor_shapes import CursorShape
from prompt_toolkit.data_structures import Size
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples, to_formatted_text
from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
from prompt_toolkit.layout.containers import (
    AnyContainer,
    Container,
    HSplit,
    Window,
    to_container,
)
from prompt_toolkit.layout.controls import FormattedTextControl, UIContent, UIControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import ColorDepth, Output
from prompt_toolkit.renderer import Renderer
from prompt_toolkit.utils import get_cwidth

from box_agent.cli_scrollbar import TranscriptWindow
from box_agent.cli_theme import RESET_CODE

if TYPE_CHECKING:
    from prompt_toolkit.key_binding.key_bindings import (
        KeyBindingsBase,
        NotImplementedOrNone,
    )
    from prompt_toolkit.layout.layout import Layout
    from prompt_toolkit.layout.mouse_handlers import MouseHandlers
    from prompt_toolkit.layout.screen import Screen as LayoutScreen
    from prompt_toolkit.layout.screen import WritePosition
    from prompt_toolkit.styles import Attrs

__all__ = ["ClickControl", "Screen", "ScreenTranscript", "TerminalDisplay", "TranscriptControl",
           "prepare_dialog", "suspend_screen"]

JUMP_HINT = "Jump to bottom (ctrl+end)"
NEW_MESSAGES_HINT = "{count} new messages (ctrl+end)"
WHEEL_LINES = 3
TAB_WIDTH = 8
_DOUBLE_CLICK_SECONDS = 0.5

# 折行缓存最多保留的条目数；超过后整体清空，只重新计算视口附近的内容。
_WRAP_CACHE_LIMIT = 4096
_MAX_HELD = 4096
_MAX_CHARS = 4 * 1024 * 1024

_TOKEN_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"                 # CSI 序列
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"      # OSC 序列
    r"|\x1b[ -/]*[0-~]"                        # 其余 ESC 序列
    r"|[\x00-\x1f\x7f]"                        # C0 控制字符与 DEL
)
_SGR_RE = re.compile(r"\x1b\[[0-9;]*m")
_INCOMPLETE_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*|[ -/]*)$")


@dataclass(frozen=True, slots=True)
class _Block:
    """可原地更新、可展开收起的内容块。"""

    id: int
    collapsed: str
    expanded: str | None
    is_expanded: bool = False

    @property
    def text(self) -> str:
        if self.is_expanded and self.expanded is not None:
            return self.expanded
        return self.collapsed


@dataclass(frozen=True, slots=True)
class _Entry:
    """缓冲区里的一项：一行文本或一个内容块。条目不可变，变化时整体替换。"""

    seq: int
    text: str
    version: int = 0
    block: _Block | None = None
    render: Callable[[int], str] | None = None
    source_chars: int = 0
    gap_after: bool = False

    @property
    def size(self) -> int:
        if self.block is not None:
            return len(self.block.collapsed) + len(self.block.expanded or "")
        return self.source_chars if self.render else len(self.text)

    def display_text(self, width: int) -> str:
        if self.block is not None and not self.block.is_expanded:
            return "\n".join(_clip_preview(line, width) for line in self.text.split("\n"))
        return self.render(width).removesuffix("\n") if self.render else self.text


def _clip_preview(line: str, width: int) -> str:
    """预览不折行，截断时为省略号预留一列，不切断宽字符或颜色序列。"""
    used = index = cut = 0
    while index < len(line):
        if line[index] == "\x1b" and (sgr := _SGR_RE.match(line, index)):
            index = sgr.end()
        else:
            used += get_cwidth(line[index])
            index += 1
            if used > width:
                return line[:cut] + "…" + (RESET_CODE if "\x1b" in line else "")
        if used < width:
            cut = index
    return line


def _split_cells(text: str) -> tuple[list[tuple[str, str]], str]:
    """把一行文本拆成（其前的 SGR 序列, 字符）单元，末尾未跟随字符的序列单独返回。"""

    cells: list[tuple[str, str]] = []
    seqs = ""
    pos = 0
    for match in _TOKEN_RE.finditer(text):
        for char in text[pos:match.start()]:
            cells.append((seqs, char))
            seqs = ""
        if _SGR_RE.fullmatch(match.group(0)):
            seqs += match.group(0)
        pos = match.end()
    for char in text[pos:]:
        cells.append((seqs, char))
        seqs = ""
    return cells, seqs


class _Prompt(NamedTuple):
    seq: int
    render: Callable[[int, bool], str]
    attached_result: bool


class ScreenTranscript:
    """会话缓冲区：类文件对象，保留 SGR 样式，线程安全。

    - 分多次写入的半行保持为最后一个未结束的行；`\\n` 结束当前行。
    - `\\r` 回到行首，之后的字符从行首起逐个覆盖，末尾多出的字符保留。
    - SGR 颜色序列保留并跨行延续；其余光标控制与清屏序列丢弃。
    - 超过行数或字符总量上限时丢弃最早的条目。
    """

    encoding = "utf-8"

    def __init__(self, max_lines: int = 20000, *, max_chars: int = _MAX_CHARS) -> None:
        self.max_lines = max(0, max_lines)
        self.max_chars = max(1, max_chars)
        self._chars = 0
        self.on_change: Callable[[], None] | None = None
        self._lock = threading.Lock()
        self._entries: tuple[_Entry, ...] = ()
        self._prompts: tuple[_Prompt, ...] = ()
        self._next_seq = 0
        self._message_count = 0
        self._block_seq: dict[int, int] = {}
        self._next_block_id = 1
        self._held = ""
        self._sgr_history: list[str] = []
        self._open_seq: int | None = None
        self._open_text = ""
        self._open_cells: list[tuple[str, str]] | None = None
        self._open_cursor = 0
        self._open_version = 0
        self._cell_seqs = ""
        self._mirror: Callable[[str], None] | None = None

    # ---- 类文件接口 ----

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            raise TypeError("write() argument must be str")
        with self._lock:
            self._consume(text)
        mirror = self._mirror
        if mirror is not None:
            mirror(text)
        self._notify()
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return True

    # ---- 内容块 ----

    def add_user_message(
        self,
        render: Callable[[int], str],
        *,
        source_chars: int | None = None,
        pinned: Callable[[int, bool], str] | None = None,
        attached_result: bool = False,
        gap_after: bool = False,
    ) -> int:
        """重排依赖宽度的条目；只有真实用户消息提供置顶行，欢迎区不参与轮次定位。"""
        if source_chars is None:
            source_chars = len(render(80))
        with self._lock:
            self._close_open()
            seq = self._content_seq(prompt=pinned is not None)
            if pinned is not None:
                self._prompts += (_Prompt(seq, pinned, attached_result),)
            self._append(_Entry(seq, "", render=render, source_chars=source_chars, gap_after=gap_after))
        self._notify()
        return seq

    def update_render(self, seq: int, render: Callable[[int], str]) -> None:
        """原位更新随窗口宽度重排的条目；不重插已清空或淘汰的内容。"""
        with self._lock:
            if not self._entries:
                return
            index = seq - self._entries[0].seq
            if not 0 <= index < len(self._entries) or self._entries[index].render is None:
                return
            entry = self._entries[index]
            self._replace(index, replace(entry, version=entry.version + 1, render=render,
                                         source_chars=len(render(80))))
        self._notify()

    def add_block(self, collapsed: str, expanded: str | None = None) -> int:
        with self._lock:
            self._close_open()
            block = _Block(self._next_block_id, collapsed, expanded)
            self._next_block_id += 1
            seq = self._content_seq()
            self._block_seq[block.id] = seq
            self._append(_Entry(seq, block.text, block=block))
        self._notify()
        return block.id

    def update_block(self, block_id: int, collapsed: str, expanded: str | None = None) -> None:
        """原地更新内容块；已因上限被丢弃的块忽略更新。"""

        with self._lock:
            found = self._find_block(block_id)
            if found is None:
                return
            index, entry = found
            block = replace(entry.block, collapsed=collapsed, expanded=expanded)
            self._replace(index, _Entry(entry.seq, block.text, entry.version + 1, block))
        self._notify()

    def toggle_block(self, block_id: int) -> None:
        with self._lock:
            found = self._find_block(block_id)
            if found is None:
                return
            index, entry = found
            block = replace(entry.block, is_expanded=not entry.block.is_expanded)
            entries = self._entries
            self._entries = (
                entries[:index]
                + (_Entry(entry.seq, block.text, entry.version + 1, block),)
                + entries[index + 1:]
            )
        self._notify()

    def set_all_expanded(self, flag: bool) -> None:
        with self._lock:
            items: list[_Entry] = []
            changed = False
            for entry in self._entries:
                if entry.block is not None and entry.block.is_expanded != flag:
                    block = replace(entry.block, is_expanded=flag)
                    entry = _Entry(entry.seq, block.text, entry.version + 1, block)
                    changed = True
                items.append(entry)
            if changed:
                self._entries = tuple(items)
        if changed:
            self._notify()

    # ---- 消息与清空 ----

    def begin_message(self) -> None:
        """标记一条新消息开始，供离开底部后的新消息计数。"""

        with self._lock:
            self._message_count += 1
        self._notify()

    def clear(self) -> None:
        with self._lock:
            self._entries = ()
            self._prompts = ()
            self._chars = 0
            self._block_seq.clear()
            self._message_count = 0
            self._held = ""
            self._sgr_history = []
            self._reset_open()
        self._notify()

    # ---- 内部 ----

    def _notify(self) -> None:
        callback = self.on_change
        if callback is not None:
            callback()

    def _new_seq(self) -> int:
        seq = self._next_seq
        self._next_seq += 1
        return seq

    def _content_seq(self, *, prompt: bool = False) -> int:
        """只在相邻内容之间补欢迎区或用户消息的留白，空行本身不参与置顶定位。"""
        if self._entries:
            last = self._entries[-1]
            previous = self._prompts[-1] if self._prompts else None
            after_prompt = previous and previous.seq == last.seq and not previous.attached_result
            if last.gap_after or after_prompt or (prompt and (
                last.render is not None or _SGR_RE.sub("", last.text.rsplit("\n", 1)[-1]).strip()
            )):
                self._append(_Entry(self._new_seq(), ""))
        return self._new_seq()

    def _append(self, entry: _Entry) -> None:
        self._entries += (entry,)
        self._chars += entry.size
        self._trim()

    def _replace(self, index: int, entry: _Entry) -> None:
        entries = self._entries
        self._chars += entry.size - entries[index].size
        self._entries = entries[:index] + (entry,) + entries[index + 1:]
        self._trim()

    def _trim(self) -> None:
        """折叠与展开内容都占用预算；淘汰时同步清理块索引。"""
        dropped = 0
        while len(self._entries) - dropped > self.max_lines or self._chars > self.max_chars:
            entry = self._entries[dropped]
            self._chars -= entry.size
            if entry.block is not None:
                self._block_seq.pop(entry.block.id, None)
            dropped += 1
        if dropped:
            last = self._entries[dropped - 1].seq
            prompts = self._prompts
            self._prompts = prompts[bisect_right(prompts, last, key=lambda p: p.seq):]
            self._entries = self._entries[dropped:]

    def _find_block(self, block_id: int) -> tuple[int, _Entry] | None:
        seq = self._block_seq.get(block_id)
        entries = self._entries
        if seq is None or not entries:
            return None
        index = seq - entries[0].seq
        if not 0 <= index < len(entries):
            return None
        entry = entries[index]
        if entry.block is None or entry.block.id != block_id:
            return None
        return index, entry

    def _reset_open(self) -> None:
        self._open_seq = None
        self._open_text = ""
        self._open_cells = None
        self._open_cursor = 0
        self._open_version = 0
        self._cell_seqs = ""

    def _consume(self, text: str) -> None:
        text = self._held + text
        self._held = ""
        tail = _INCOMPLETE_RE.search(text)
        if tail is not None and len(text) - tail.start() <= _MAX_HELD:
            # 末尾的转义序列还没写完，留到下一次写入再解析。
            self._held = text[tail.start():]
            text = text[:tail.start()]
        pos = 0
        for match in _TOKEN_RE.finditer(text):
            if match.start() > pos:
                self._put_text(text[pos:match.start()])
            token = match.group(0)
            if token == "\n":
                self._end_line()
            elif token == "\r":
                self._carriage_return()
            elif token == "\t":
                self._put_text(" " * (TAB_WIDTH - self._column() % TAB_WIDTH))
            elif _SGR_RE.fullmatch(token):
                self._put_sgr(token)
            pos = match.end()
        if pos < len(text):
            self._put_text(text[pos:])
        self._sync_open()

    def _open_line(self) -> None:
        if self._open_seq is None:
            self._open_seq = self._content_seq()
            self._open_text = "".join(self._sgr_history)

    def _put_text(self, chunk: str) -> None:
        self._open_line()
        if self._open_cells is None:
            self._open_text += chunk
            return
        cells = self._open_cells
        cursor = self._open_cursor
        seqs = self._cell_seqs
        for char in chunk:
            if cursor < len(cells):
                cells[cursor] = (seqs, char)
            else:
                cells.append((seqs, char))
            seqs = ""
            cursor += 1
        self._cell_seqs = seqs
        self._open_cursor = cursor

    def _put_sgr(self, token: str) -> None:
        self._open_line()
        if self._open_cells is None:
            self._open_text += token
        else:
            self._cell_seqs += token
        params = token[2:-1].split(";")
        if params[0] in ("", "0"):
            self._sgr_history = [] if len(params) == 1 else [token]
        elif token not in self._sgr_history:
            self._sgr_history.append(token)

    def _carriage_return(self) -> None:
        if self._open_seq is None:
            return
        if self._open_cells is None:
            self._open_cells, self._cell_seqs = _split_cells(self._open_text)
        self._open_cursor = 0

    def _column(self) -> int:
        if self._open_seq is None:
            return 0
        if self._open_cells is None:
            return max(0, get_cwidth(_SGR_RE.sub("", self._open_text)))
        return sum(max(0, get_cwidth(char)) for _, char in self._open_cells[:self._open_cursor])

    def _sync_open(self) -> None:
        if self._open_seq is None:
            return
        if self._open_cells is None:
            text = self._open_text
        else:
            text = "".join(seqs + char for seqs, char in self._open_cells)
        if len(text) > self.max_chars:
            # 单个未换行的长流也不能在条目之外永久持有早期内容。
            text = text[-self.max_chars:]
            self._open_text = text
            if self._open_cells is not None:
                gap = len(self._open_cells) - self._open_cursor
                self._open_cells, self._cell_seqs = _split_cells(text)
                self._open_cursor = max(0, len(self._open_cells) - gap)
        # 半行每次写入内容都变：版本号随之递增，折行缓存才会按新内容重算。
        entry = _Entry(self._open_seq, text, self._open_version)
        self._open_version += 1
        entries = self._entries
        if entries and entries[-1].seq == self._open_seq:
            self._replace(len(entries) - 1, entry)
        else:
            self._append(entry)

    def _close_open(self) -> None:
        if self._open_seq is None:
            return
        self._sync_open()
        self._reset_open()

    def _end_line(self) -> None:
        if self._open_seq is None:
            self._append(_Entry(self._new_seq(), ""))
        else:
            self._close_open()


class _DisplayLine(NamedTuple):
    """一个显示行：带样式的片段、纯文本，以及它前面是否有一条真实换行。"""

    fragments: list[tuple[str, str]]
    text: str
    hard_break: bool


class _Caret(NamedTuple):
    """文档内的位置：条目序号、条目内的显示行偏移、该行内的字符下标。"""

    seq: int
    offset: int
    index: int


def _wrap_fragments(fragments: list[tuple[str, str]], width: int) -> list[_DisplayLine]:
    """按显示宽度逐字符硬折行；宽字符放不下时整体移到下一行。"""

    lines: list[_DisplayLine] = []
    current: list[tuple[str, str]] = []
    style: str | None = None
    chars: list[str] = []
    used = 0

    def flush() -> None:
        nonlocal chars
        if chars:
            current.append((style or "", "".join(chars)))
            chars = []

    def emit() -> None:
        nonlocal current, used
        flush()
        lines.append(_DisplayLine(current, "".join(text for _, text in current), not lines))
        current = []
        used = 0

    for fragment_style, text in fragments:
        if fragment_style != style:
            flush()
            style = fragment_style
        for char in text:
            char_width = max(0, get_cwidth(char))
            if (current or chars) and used + char_width > width:
                emit()
            chars.append(char)
            used += char_width
    emit()
    return lines


def _wrap_text(text: str, width: int) -> list[_DisplayLine]:
    lines: list[_DisplayLine] = []
    for logical in text.split("\n"):
        if "\x1b" in logical:
            fragments = to_formatted_text(ANSI(logical))
        else:
            fragments = [("", logical)]
        lines.extend(_wrap_fragments(fragments, width))
    return lines


def _highlight(
    fragments: list[tuple[str, str]], lo: int, hi: int
) -> list[tuple[str, str]]:
    """把片段中 [lo, hi) 的字符反色显示。"""

    if lo >= hi:
        return fragments
    result: list[tuple[str, str]] = []
    index = 0
    for style, text in fragments:
        start, stop = index, index + len(text)
        index = stop
        if stop <= lo or start >= hi:
            result.append((style, text))
            continue
        begin, end = max(lo, start), min(hi, stop)
        if begin > start:
            result.append((style, text[:begin - start]))
        result.append((f"{style} reverse" if style else "reverse", text[begin - start:end - start]))
        if end < stop:
            result.append((style, text[end - start:]))
    return result


class TranscriptControl(UIControl):
    """会话区控件：视口内的折行结果按宽度缓存，只计算视口所需的内容。

    位于底部时跟随新内容；离开底部后以（条目, 行内偏移）为锚点保持所看内容不动，
    并在最后一行显示回到底部的提示。
    """

    def __init__(
        self,
        transcript: ScreenTranscript,
        *,
        copy: Callable[[str], None] | None = None,
    ) -> None:
        self.transcript = transcript
        self._copy = copy
        self._width = 0
        self._height = 1
        self._wrap_cache: dict[int, tuple[int, list[_DisplayLine]]] = {}
        self._cache_first: int | None = None
        self._following = True
        self._anchor: tuple[int, int] | None = None
        self._seen_messages = transcript._message_count
        self._selection: tuple[_Caret, _Caret] | None = None
        self._drag_origin: tuple[_Caret, _Caret] | None = None
        self._last_click: tuple[_Caret, float] | None = None
        self._moved = False
        self._rows: list[StyleAndTextTuples] = []
        self._row_carets: list[_Caret | None] = []
        self._columns: list[list[int]] = []
        self._pinned_seq: int | None = None
        self._prompt_hovered = False

    @property
    def following(self) -> bool:
        return self._following

    @property
    def unseen_messages(self) -> int:
        if self._following:
            return 0
        return max(0, self.transcript._message_count - self._seen_messages)

    # ---- 滚动 ----

    def scroll_lines(self, n: int) -> None:
        """向下滚动 n 行（负数为向上）；滚到底部后恢复跟随。"""

        self._last_click = None
        if n == 0:
            return
        entries = self.transcript._entries
        if not entries:
            return
        if self._following:
            self._seen_messages = self.transcript._message_count
            position = self._bottom_top(entries, self._height)
        else:
            position = self._anchor
        if n < 0:
            position = self._walk_back(entries, position, -n)
        else:
            position = self._walk_forward(entries, position, n)
        self._settle(entries, position)

    def scroll_page(self, direction: int) -> None:
        """滚动半屏：direction 为负向上、为正向下。"""

        if direction == 0:
            return
        step = max(1, self._height // 2)
        self.scroll_lines(-step if direction < 0 else step)

    def scroll_home(self) -> None:
        entries = self.transcript._entries
        if not entries:
            return
        self._settle(entries, (entries[0].seq, 0))

    def scroll_end(self) -> None:
        self._last_click = None
        self._following = True
        self._anchor = None
        self._seen_messages = self.transcript._message_count

    # ---- 渲染 ----

    def create_content(self, width: int, height: int) -> UIContent:
        width = max(1, width)
        if width != self._width:
            self._width = width
            self._wrap_cache.clear()
            self._selection = None
            self._last_click = None
        self._height = max(1, height)
        entries = self.transcript._entries
        rows: list[StyleAndTextTuples] = []
        carets: list[_Caret | None] = []
        columns: list[list[int]] = []
        first = entries[0].seq if entries else None
        if self._cache_first != first:
            self._wrap_cache.clear()
            self._cache_first = first
        self._pinned_seq = None
        if entries:
            if self._following:
                self._seen_messages = self.transcript._message_count
                top = self._bottom_top(entries, self._height)
                collected = self._collect(entries, top, self._height)
            else:
                collected = self._collect(entries, self._anchor, self._height - 1)
            prompt = self._prompt_above(collected)
            if prompt is not None:
                # 覆盖视口首行，不改变文档高度、跟随判定或回底提示的位置。
                self._pinned_seq = prompt.seq
                rows.append(_wrap_text(prompt.render(width, self._prompt_hovered), width)[0].fragments)
                carets.append(None)
                columns.append([])
                collected = collected[1:]
            for position, line in collected:
                fragments = line.fragments
                if self._selection is not None:
                    start, end = sorted(self._selection)
                    if position < (start.seq, start.offset) or position > (end.seq, end.offset):
                        lo = hi = 0
                    else:
                        lo = start.index if position == (start.seq, start.offset) else 0
                        hi = end.index if position == (end.seq, end.offset) else len(line.text)
                    fragments = _highlight(fragments, lo, hi)
                rows.append(fragments)
                carets.append(_Caret(position[0], position[1], 0))
                # 只为视口建立显示列到字符的映射，末尾哨兵为选区右端（不含）。
                indices = [i for i, ch in enumerate(line.text) for _ in range(get_cwidth(ch))]
                columns.append([*indices, len(line.text)])
        if self._pinned_seq is None:
            self._prompt_hovered = False
        if not self._following:
            while len(rows) < self._height - 1:
                rows.append([])
                carets.append(None)
            rows.append(self._hint_row(width))
            carets.append(None)
        while len(rows) < self._height:
            rows.append([])
            carets.append(None)
        # 空行放一个空格：Window 只对有字符的行上报鼠标位置，否则会误报为 (0, 0)。
        self._rows = [row if row else [("", " ")] for row in rows]
        self._row_carets = carets
        self._columns = columns
        return UIContent(
            get_line=lambda i: self._rows[i],
            line_count=len(self._rows),
            show_cursor=False,
        )

    def mouse_handler(self, mouse_event: MouseEvent) -> NotImplementedOrNone:
        event_type = mouse_event.event_type
        x, y = mouse_event.position.x, mouse_event.position.y
        if y != 0:
            self.clear_prompt_hover()
        elif self._pinned_seq is not None:
            if event_type is MouseEventType.MOUSE_MOVE and mouse_event.button is MouseButton.NONE:
                if not self._prompt_hovered:
                    self._prompt_hovered = True
                    return None
                return NotImplemented
            if event_type is MouseEventType.MOUSE_DOWN and mouse_event.button is MouseButton.LEFT:
                self._selection = self._drag_origin = None
                seq, self._pinned_seq = self._pinned_seq, None
                self._prompt_hovered = False
                entries = self.transcript._entries
                if entries and entries[0].seq <= seq:
                    # 即使窗口刚拉高、剩余内容不足一屏，也应按原消息定位而非自动贴底。
                    self._anchor = (seq, 0)
                    self._following = False
                return None
        if event_type is MouseEventType.SCROLL_UP:
            self.scroll_lines(-WHEEL_LINES)
            return None
        if event_type is MouseEventType.SCROLL_DOWN:
            self.scroll_lines(WHEEL_LINES)
            return None
        if event_type is MouseEventType.MOUSE_DOWN and mouse_event.button is MouseButton.LEFT:
            if not self._following and y == len(self._rows) - 1:
                self._selection = None
                self.scroll_end()
                return None
            caret = self._caret_at(y, x, 0)
            if caret is None:
                self._selection = None
                self._last_click = None
                return None
            self._selection = self._drag_origin = (caret, self._caret_at(y, x, 1))
            self._moved = False
            return None
        if event_type is MouseEventType.MOUSE_MOVE:
            if self._selection is None or self._drag_origin is None or mouse_event.button is not MouseButton.LEFT:
                return NotImplemented
            caret = self._caret_at(y, x, 0)
            if caret is not None:
                start, end = self._drag_origin
                self._selection = ((caret, end) if caret < start
                                   else (start, self._caret_at(y, x, 1)))
                self._moved = True
            return None
        if event_type is MouseEventType.MOUSE_UP and mouse_event.button is MouseButton.LEFT:
            if self._selection is None:
                return NotImplemented
            start = self._selection[0]
            self._drag_origin = None
            moved = self._moved
            self._moved = False
            previous, self._last_click = self._last_click, None
            if not moved:
                self._selection = None
                if start == self._caret_at(y, x, 0):
                    now = monotonic()
                    if previous and previous[0] == start and now - previous[1] <= _DOUBLE_CLICK_SECONDS:
                        self._toggle_at(start)
                    else:
                        self._last_click = (start, now)
                return None
            text = self._selected_text()
            if text and self._copy is not None:
                self._copy(text)
            return None
        return NotImplemented

    def clear_prompt_hover(self) -> None:
        if self._prompt_hovered:
            self._prompt_hovered = False
            self.transcript._notify()

    # ---- 内部 ----

    def _prompt_above(
        self, rows: list[tuple[tuple[int, int], _DisplayLine]]
    ) -> _Prompt | None:
        """只为首行下方仍可见的正文找所属轮次，不能遮住还在视口内的原消息。"""

        prompts = self.transcript._prompts
        if not prompts or len(rows) < 2:
            return None
        (top_seq, _), _ = rows[0]
        for (seq, _), line in rows[1:]:
            if line.text.strip():
                index = bisect_right(prompts, seq, key=lambda p: p.seq) - 1
                if index >= 0 and prompts[index].seq < top_seq:
                    return prompts[index]
                break
        return None

    def _lines(self, entry: _Entry) -> list[_DisplayLine]:
        cached = self._wrap_cache.get(entry.seq)
        if cached is not None and cached[0] == entry.version:
            return cached[1]
        if cached is None and len(self._wrap_cache) >= _WRAP_CACHE_LIMIT:
            self._wrap_cache.clear()
        lines = _wrap_text(entry.display_text(self._width), self._width)
        self._wrap_cache[entry.seq] = (entry.version, lines)
        return lines

    def _resolve(
        self, entries: tuple[_Entry, ...], position: tuple[int, int]
    ) -> tuple[int, int] | None:
        """把（条目序号, 行内偏移）换算成当前条目元组里的下标；越界时取最近的边界。"""

        if not entries:
            return None
        index = position[0] - entries[0].seq
        if index < 0:
            return 0, 0
        if index >= len(entries):
            return len(entries) - 1, len(self._lines(entries[-1])) - 1
        return index, min(position[1], len(self._lines(entries[index])) - 1)

    def _walk_back(
        self, entries: tuple[_Entry, ...], position: tuple[int, int], count: int
    ) -> tuple[int, int]:
        resolved = self._resolve(entries, position)
        if resolved is None:
            return position
        index, offset = resolved
        while count > 0:
            if offset > 0:
                step = min(offset, count)
                offset -= step
                count -= step
            elif index > 0:
                index -= 1
                offset = len(self._lines(entries[index])) - 1
                count -= 1
            else:
                break
        return entries[index].seq, offset

    def _walk_forward(
        self, entries: tuple[_Entry, ...], position: tuple[int, int], count: int
    ) -> tuple[int, int]:
        resolved = self._resolve(entries, position)
        if resolved is None:
            return position
        index, offset = resolved
        last = len(entries) - 1
        while count > 0:
            if offset + 1 < len(self._lines(entries[index])):
                offset += 1
                count -= 1
            elif index < last:
                index += 1
                offset = 0
                count -= 1
            else:
                break
        return entries[index].seq, offset

    def _collect(
        self, entries: tuple[_Entry, ...], position: tuple[int, int], count: int
    ) -> list[tuple[tuple[int, int], _DisplayLine]]:
        rows: list[tuple[tuple[int, int], _DisplayLine]] = []
        resolved = self._resolve(entries, position)
        if resolved is None:
            return rows
        index, offset = resolved
        while len(rows) < count:
            lines = self._lines(entries[index])
            rows.append(((entries[index].seq, offset), lines[offset]))
            if offset + 1 < len(lines):
                offset += 1
            elif index + 1 < len(entries):
                index += 1
                offset = 0
            else:
                break
        return rows

    def _bottom_top(self, entries: tuple[_Entry, ...], height: int) -> tuple[int, int]:
        last = entries[-1]
        return self._walk_back(entries, (last.seq, len(self._lines(last)) - 1), height - 1)

    def _settle(self, entries: tuple[_Entry, ...], position: tuple[int, int]) -> None:
        """位置确定后判定是否位于底部；位于底部时改为跟随。"""

        if self._following:
            self._seen_messages = self.transcript._message_count
        if len(self._collect(entries, position, self._height + 1)) <= self._height:
            self._following = True
            self._anchor = None
            self._seen_messages = self.transcript._message_count
        else:
            self._following = False
            self._anchor = position

    def _hint_row(self, width: int) -> StyleAndTextTuples:
        unseen = self.unseen_messages
        text = NEW_MESSAGES_HINT.format(count=unseen) if unseen else JUMP_HINT
        text = text[:width]
        return [("class:inactive", " " * max(0, (width - len(text)) // 2) + text)]

    def _caret_at(self, y: int, x: int, extra: int) -> _Caret | None:
        if not 0 <= y < len(self._row_carets):
            return None
        caret = self._row_carets[y]
        if caret is None:
            return None
        indices = self._columns[y]
        column = min(max(0, x), len(indices) - 1)
        if extra and column < len(indices) - 1:
            # 宽字符左右两列同选；其后的零宽组合符一并包含。
            column = bisect_right(indices, indices[column])
        return _Caret(caret.seq, caret.offset, indices[column])

    def _toggle_at(self, caret: _Caret) -> None:
        entries = self.transcript._entries
        resolved = self._resolve(entries, (caret.seq, caret.offset))
        if resolved is None:
            return
        entry = entries[resolved[0]]
        if entry.seq == caret.seq and entry.block is not None:
            self.transcript.toggle_block(entry.block.id)

    def _selected_text(self) -> str:
        """选区的纯文本：不含样式，软折行处不插换行。"""

        if self._selection is None:
            return ""
        start, end = sorted(self._selection)
        entries = self.transcript._entries
        resolved = self._resolve(entries, (start.seq, start.offset))
        if resolved is None:
            return ""
        index, offset = resolved
        parts: list[str] = []
        while True:
            entry = entries[index]
            lines = self._lines(entry)
            line = lines[offset]
            position = (entry.seq, offset)
            lo = start.index if position == (start.seq, start.offset) else 0
            hi = end.index if position == (end.seq, end.offset) else len(line.text)
            if parts and line.hard_break:
                parts.append("\n")
            parts.append(line.text[lo:hi])
            if position == (end.seq, end.offset):
                break
            if offset + 1 < len(lines):
                offset += 1
            elif index + 1 < len(entries):
                index += 1
                offset = 0
            else:
                break
        return "".join(parts)


class _WindowTranscriptControl(TranscriptControl):
    """Window 已把屏幕列转成字符下标；还原为列后再走统一的拖选处理。"""

    @staticmethod
    def entry_height(entry: _Entry, width: int) -> int:
        """滚动条与正文共用折行算法，不把屏外片段存入视口缓存。"""
        text = entry.display_text(width)
        if text.isascii() and text.isprintable():
            return max(1, (len(text) + width - 1) // width)
        return len(_wrap_text(text, width))

    def _caret_at(self, y: int, x: int, extra: int) -> _Caret | None:
        if 0 <= y < len(self._columns):
            x = bisect_left(self._columns[y], x)
        return super()._caret_at(y, x, extra)


class _PreferredHeight(Container):
    """只占自身需要高度的容器：最大高度取首选高度，不随剩余空间拉伸。"""

    def __init__(self, content: AnyContainer) -> None:
        self.content = to_container(content)

    def reset(self) -> None:
        self.content.reset()

    def preferred_width(self, max_available_width: int) -> Dimension:
        return self.content.preferred_width(max_available_width)

    def preferred_height(self, width: int, max_available_height: int) -> Dimension:
        dimension = self.content.preferred_height(width, max_available_height)
        return Dimension(
            min=dimension.min,
            max=dimension.preferred,
            preferred=dimension.preferred,
            weight=dimension.weight,
        )

    def write_to_screen(
        self,
        screen: LayoutScreen,
        mouse_handlers: MouseHandlers,
        write_position: WritePosition,
        parent_style: str,
        erase_bg: bool,
        z_index: int | None,
    ) -> None:
        self.content.write_to_screen(
            screen, mouse_handlers, write_position, parent_style, erase_bg, z_index
        )

    def is_modal(self) -> bool:
        return self.content.is_modal()

    def get_key_bindings(self) -> KeyBindingsBase | None:
        return self.content.get_key_bindings()

    def get_children(self) -> list[Container]:
        return [self.content]


class _ScreenRenderer(Renderer):
    """备用屏由整个会话持有，提示符交接时不重绘或擦掉上一帧。"""

    def render(self, app: Application, layout: Layout, is_done: bool = False) -> None:
        # HSplit 在结束帧不分配剩余高度，会把会话区压到零。连续回车时，
        # 预读的按键还可能在首次普通绘制前就已结束下一次输入。
        if is_done or app.is_done:
            if self.last_rendered_screen is not None:
                self.output.enable_autowrap()
                self.reset()
            return
        if self.last_rendered_screen is None:
            # 和下一帧一起归位，不让光标在两次读入之间闪到左上角。
            self.output.cursor_goto(0, 0)
        super().render(app, layout)


class _ScreenOutput(Output):
    """供各 Application 使用的 output：进出备用屏不做任何事，其余全部转发。"""

    def __init__(self, wrapped: Output, screen: Screen) -> None:
        self._wrapped = wrapped
        self._screen = screen

    def enter_alternate_screen(self) -> None:
        self._screen._app_entered()

    def quit_alternate_screen(self) -> None:
        self._screen._app_quit()

    @property
    def stdout(self):
        return self._wrapped.stdout

    @property
    def responds_to_cpr(self) -> bool:
        return self._wrapped.responds_to_cpr

    def fileno(self) -> int:
        return self._wrapped.fileno()

    def encoding(self) -> str:
        return self._wrapped.encoding()

    def write(self, data: str) -> None:
        self._wrapped.write(data)

    def write_raw(self, data: str) -> None:
        self._wrapped.write_raw(data)

    def set_title(self, title: str) -> None:
        self._wrapped.set_title(title)

    def clear_title(self) -> None:
        self._wrapped.clear_title()

    def flush(self) -> None:
        self._wrapped.flush()

    def erase_screen(self) -> None:
        self._wrapped.erase_screen()

    def enable_mouse_support(self) -> None:
        self._wrapped.enable_mouse_support()

    def disable_mouse_support(self) -> None:
        self._wrapped.disable_mouse_support()

    def erase_end_of_line(self) -> None:
        self._wrapped.erase_end_of_line()

    def erase_down(self) -> None:
        self._wrapped.erase_down()

    def reset_attributes(self) -> None:
        self._wrapped.reset_attributes()

    def set_attributes(self, attrs: Attrs, color_depth: ColorDepth) -> None:
        self._wrapped.set_attributes(attrs, color_depth)

    def disable_autowrap(self) -> None:
        self._wrapped.disable_autowrap()

    def enable_autowrap(self) -> None:
        self._wrapped.enable_autowrap()

    def cursor_goto(self, row: int = 0, column: int = 0) -> None:
        self._wrapped.cursor_goto(row, column)

    def cursor_up(self, amount: int) -> None:
        self._wrapped.cursor_up(amount)

    def cursor_down(self, amount: int) -> None:
        self._wrapped.cursor_down(amount)

    def cursor_forward(self, amount: int) -> None:
        self._wrapped.cursor_forward(amount)

    def cursor_backward(self, amount: int) -> None:
        self._wrapped.cursor_backward(amount)

    def hide_cursor(self) -> None:
        self._wrapped.hide_cursor()

    def show_cursor(self) -> None:
        self._wrapped.show_cursor()

    def set_cursor_shape(self, cursor_shape: CursorShape) -> None:
        self._wrapped.set_cursor_shape(cursor_shape)

    def reset_cursor_shape(self) -> None:
        self._wrapped.reset_cursor_shape()

    def ask_for_cpr(self) -> None:
        self._wrapped.ask_for_cpr()

    def get_size(self) -> Size:
        return self._wrapped.get_size()

    def bell(self) -> None:
        self._wrapped.bell()

    def enable_bracketed_paste(self) -> None:
        self._wrapped.enable_bracketed_paste()

    def disable_bracketed_paste(self) -> None:
        self._wrapped.disable_bracketed_paste()

    def reset_cursor_key_mode(self) -> None:
        self._wrapped.reset_cursor_key_mode()

    def scroll_buffer_to_prompt(self) -> None:
        self._wrapped.scroll_buffer_to_prompt()

    def get_rows_below_cursor_position(self) -> int:
        return self._wrapped.get_rows_below_cursor_position()

    def get_default_color_depth(self) -> ColorDepth:
        return self._wrapped.get_default_color_depth()


_current_screen: ContextVar[Screen | None] = ContextVar("terminal_screen", default=None)


@contextmanager
def suspend_screen(*, exclusive: bool = False) -> Iterator[None]:
    """独占终端时让出备用屏；仅交互向导需要将 Python 标准流也还给终端。"""
    screen = _current_screen.get()
    if screen is None:
        yield
        return
    with screen.suspended():
        saved = sys.stdout, sys.stderr
        if exclusive:
            sys.stdout, sys.stderr = screen.native_streams
        try:
            yield
        finally:
            if exclusive:
                sys.stdout, sys.stderr = saved


class ClickControl(FormattedTextControl):
    """按滚动后的逻辑行、列分派点击，不把鼠标按下当作确认。"""

    def __init__(self, text, click: Callable[[int, int], None], *, focusable: bool = False) -> None:
        super().__init__(text, focusable=focusable)
        self._click = click

    def mouse_handler(self, mouse_event: MouseEvent) -> NotImplementedOrNone:
        if mouse_event.button is MouseButton.LEFT:
            if mouse_event.event_type is MouseEventType.MOUSE_UP:
                self._click(mouse_event.position.y, mouse_event.position.x)
            return None
        return super().mouse_handler(mouse_event)


def prepare_dialog(app: Application) -> None:
    """选择器与权限提示共用主输入的备用屏，只替换底部的输入区域。"""
    if isinstance(app.output, _ScreenOutput):
        app.output._screen.attach(app)


class Screen:
    """全屏渲染的屏幕：备用屏进出、包装 output、整屏布局、按键与输出重定向。

    整个进程只真正进出一次备用屏（`enter` / `leave`）；各 Application 使用包装后的
    `output`，其进出备用屏的调用不会发到终端。
    """

    def __init__(
        self,
        output: Output,
        transcript: ScreenTranscript,
        *,
        mouse: bool = True,
        copy: Callable[[str], None] | None = None,
    ) -> None:
        self._wrapped = output
        self._transcript = transcript
        self.mouse = mouse
        self._active = False
        self._lock = threading.Lock()
        self._apps = 0
        self._control = _WindowTranscriptControl(transcript, copy=copy)
        self.native_streams = (sys.stdout, sys.stderr)
        self.output = _ScreenOutput(output, self)
        self._bindings = self._make_bindings()

    def enter(self) -> None:
        """真正进入备用屏；已在备用屏中时不做任何事。"""

        if self._active:
            return
        self._wrapped.enter_alternate_screen()
        self._wrapped.flush()
        self._active = True

    def leave(self) -> None:
        """真正离开备用屏；不在备用屏中时不做任何事。"""

        if not self._active:
            return
        self._active = False
        self._wrapped.quit_alternate_screen()
        self._wrapped.flush()

    def write_scrollback(self) -> None:
        """切回经典界面时，把当前可见版本逐条送入主屏，不含底部控件。"""
        width = self._control._width or self._wrapped.get_size().columns
        for entry in self._transcript._entries:
            self._wrapped.write_raw(entry.display_text(width) + "\r\n")
        self._wrapped.flush()
        self.clear_scrollback()

    def clear_scrollback(self) -> None:
        self._transcript.clear()
        self._control.scroll_end()

    @contextmanager
    def suspended(self) -> Iterator[None]:
        """离开备用屏并关闭鼠标上报，退出时重新进入。"""

        active = self._active
        if active:
            if self.mouse:
                self._wrapped.disable_mouse_support()
            self.leave()
        try:
            yield
        finally:
            if active:
                self.enter()
                if self.mouse:
                    self._wrapped.enable_mouse_support()

    def attach(self, app: Application) -> None:
        """在应用运行前装配会话区，保留原有焦点、输入缓冲及按键。"""
        app.layout.container = self.frame(app.layout.container)
        app.output = self.output
        app.full_screen = True
        app.erase_when_done = False  # 输入框和对话框都通过共用屏的渲染器交接。
        app.mouse_support = to_filter(self.mouse)
        app.renderer = _ScreenRenderer(
            app.renderer.style, self.output, full_screen=True, mouse_support=app.mouse_support
        )
        app.key_bindings = merge_key_bindings([app.key_bindings, self.key_bindings()])
        app.before_render += self._set_invalidator

    def _set_invalidator(self, app: Application) -> None:
        self._transcript.on_change = app.invalidate

    def frame(self, bottom: AnyContainer) -> Container:
        """上方会话区、中间空一行、下方给定容器的整屏布局。"""

        return HSplit(
            [
                TranscriptWindow(self._control),
                Window(height=1),
                _PreferredHeight(bottom),
            ]
        )

    def key_bindings(self) -> KeyBindings:
        """会话区的按键：PageUp、PageDown（半屏）、Ctrl+Home、Ctrl+End、Ctrl+L（重绘）。"""

        return self._bindings

    @contextmanager
    def redirected(self) -> Iterator[None]:
        """把 `sys.stdout`、`sys.stderr` 换为会话缓冲区，退出时还原。

        仅在未启用备用屏的独立组件中镜像输出；编辑器或记录视图不能被运行消息覆盖。
        """

        saved = (sys.stdout, sys.stderr)
        token = _current_screen.set(self)
        self.native_streams = saved
        terminal = sys.stdout
        previous = self._transcript._mirror
        if not self._active:
            self._transcript._mirror = lambda text: self._write_terminal(terminal, text)
        sys.stdout = sys.stderr = self._transcript
        try:
            yield
        finally:
            sys.stdout, sys.stderr = saved
            self._transcript._mirror = previous
            _current_screen.reset(token)

    # ---- 内部 ----

    def _make_bindings(self) -> KeyBindings:
        bindings = KeyBindings()
        control = self._control

        @bindings.add("pageup")
        def _page_up(event) -> None:
            control.scroll_page(-1)
            event.app.invalidate()

        @bindings.add("pagedown")
        def _page_down(event) -> None:
            control.scroll_page(1)
            event.app.invalidate()

        @bindings.add("c-home")
        def _home(event) -> None:
            control.scroll_home()
            event.app.invalidate()

        @bindings.add("c-end")
        def _end(event) -> None:
            control.scroll_end()
            event.app.invalidate()

        @bindings.add("c-l")
        def _redraw(event) -> None:
            event.app.renderer.clear()

        return bindings

    def _app_entered(self) -> None:
        with self._lock:
            self._apps += 1

    def _app_quit(self) -> None:
        with self._lock:
            self._apps = max(0, self._apps - 1)

    def _app_running(self) -> bool:
        app = get_app_or_none()
        if app is not None and app.is_running:
            return True
        with self._lock:
            return self._apps > 0

    def _write_terminal(self, terminal, text: str) -> None:
        if self._active or self._app_running():
            return
        terminal.write(text)
        terminal.flush()


class TerminalDisplay:
    """在两次读入之间切换渲染器。备用屏与标准流的寿命跨越各个输入应用。"""

    def __init__(self, mode: str) -> None:
        self._mode = mode
        self._capable = (sys.stdin.isatty() and sys.stdout.isatty()
                         and os.environ.get("TERM") != "dumb"
                         and os.environ.get("BOX_AGENT_DISABLE_ALTERNATE_SCREEN") != "1")
        self._stack = ExitStack()
        self._stack_active = False
        self._screen: Screen | None = None
        self.mode = "default"

    def bind(self, app: Application, copy: Callable[[str], None]) -> None:
        if not self._capable:
            return
        self._app = app
        self._bottom = app.layout.container
        self._output = app.output
        self._keys = app.key_bindings
        self._mouse = app.mouse_support
        self._renderer = app.renderer
        self._erase_when_done = app.erase_when_done
        self._screen = Screen(app.output, ScreenTranscript(), copy=copy,
                              mouse=os.environ.get("BOX_AGENT_DISABLE_MOUSE") != "1")

    def _detach(self) -> None:
        app = self._app
        app.before_render -= self._screen._set_invalidator
        app.layout.container = self._bottom
        app.output = self._output
        app.renderer = self._renderer
        app.full_screen = False
        app.erase_when_done = self._erase_when_done
        app.mouse_support = self._mouse
        app.key_bindings = self._keys

    def clear_scrollback(self, output: Output) -> None:
        """清掉旧会话和滚动锚点；经典模式只擦除当前视口。"""
        if self._screen is not None:
            self._screen.clear_scrollback()
        if self.mode != "fullscreen":
            output.erase_screen()
            output.cursor_goto(0, 0)
            output.flush()

    def switch(self, mode: str) -> None:
        """只切换实际可用的渲染器，不用终端能力覆盖保存的偏好。"""
        from prompt_toolkit.patch_stdout import patch_stdout

        screen = self._screen
        selected = mode if screen is not None else "default"
        if self._stack_active and self.mode == selected:
            return
        if selected == "fullscreen":
            screen.enter()
        self._stack.close()
        if selected == "fullscreen":
            self._stack.callback(screen.leave)
            self._stack.enter_context(screen.redirected())
            self._stack.callback(self._detach)
            screen.attach(self._app)
        else:
            if self._stack_active and self.mode == "fullscreen":
                screen.write_scrollback()
            self._stack.enter_context(patch_stdout(raw=True))
        self.mode = selected
        self._stack_active = True

    @contextmanager
    def running(self) -> Iterator[None]:
        self._stack_active = False
        with self._stack:
            self.switch(self._mode)
            yield
