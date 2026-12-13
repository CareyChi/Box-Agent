"""Ctrl+R 历史搜索（ui.md §5.5）。

只匹配输入框当前绑定的 `History` 里的历史记录，不匹配当前草稿；历史存储不另存
一份。搜索状态沿用 prompt_toolkit 的搜索模式（查询词输入在搜索缓冲里），匹配由
本模块在历史记录上完成，结果直接写入输入框。
"""

from __future__ import annotations

from collections.abc import Callable

from prompt_toolkit import search
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition, is_searching
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.key_processor import KeyPressEvent
from prompt_toolkit.search import SearchDirection

__all__ = ["HINT_STYLE", "HistorySearch"]

# 提示行用现有次要文字样式
HINT_STYLE = "class:inactive"


class HistorySearch:
    """反向搜索输入历史：Ctrl+R 开始与找更早的匹配，Tab/Esc 接受，Enter 接受并提交。"""

    def __init__(self, *, buffer: Buffer, search_buffer: Buffer) -> None:
        self._buffer = buffer
        self._search_buffer = search_buffer
        self._draft: Document = buffer.document
        self._draft_index = 0
        self._offset = 0
        search_buffer.on_text_changed += self._on_query_changed

    @property
    def active(self) -> bool:
        """当前是否处于搜索状态。"""

        return is_searching()

    @property
    def query(self) -> str:
        """当前搜索词。"""

        return self._search_buffer.text

    def fragments(self) -> list[tuple[str, str]]:
        """提示行：`reverse-i-search: <查询>`，无匹配时 `no matching history: <查询>`。"""

        if not is_searching():
            return []
        query = self.query
        if query and not self._matches():
            return [(HINT_STYLE, f"no matching history: {query}")]
        return [(HINT_STYLE, f"reverse-i-search: {query}")]

    def bind(
        self,
        bindings: KeyBindings,
        *,
        submit: Callable[[KeyPressEvent], None],
        refresh: Callable[[Buffer], None],
    ) -> None:
        """把搜索按键登记到输入框的按键表；最后登记，搜索中优先于其他按键。"""

        @bindings.add("c-r", filter=~is_searching)
        def start(event: KeyPressEvent) -> None:
            self._draft = self._buffer.document
            self._draft_index = self._buffer.working_index
            self._offset = 0
            search.start_search(direction=SearchDirection.BACKWARD)
            event.app.invalidate()

        @bindings.add("c-r", filter=is_searching)
        def earlier(event: KeyPressEvent) -> None:
            if self._offset + 1 < len(self._matches()):
                self._offset += 1
            self._apply()
            event.app.invalidate()

        @bindings.add("tab", filter=is_searching)
        @bindings.add("escape", filter=is_searching, eager=True)
        def accept(event: KeyPressEvent) -> None:
            self._accept()
            refresh(self._buffer)
            event.app.invalidate()

        @bindings.add("enter", filter=is_searching)
        def accept_and_submit(event: KeyPressEvent) -> None:
            if self.query and not self._matches():
                return
            self._accept()
            refresh(self._buffer)
            submit(event)

        @bindings.add("c-c", filter=is_searching)
        @bindings.add("backspace", filter=is_searching & Condition(lambda: not self.query))
        def cancel(event: KeyPressEvent) -> None:
            search.stop_search()
            self._buffer.working_index = self._draft_index
            self._buffer.document = self._draft
            refresh(self._buffer)
            event.app.invalidate()

    def _on_query_changed(self, _buffer: Buffer) -> None:
        if not is_searching():
            return
        self._offset = 0
        self._apply()

    def _accept(self) -> None:
        """接受当前匹配（或原草稿）并回到输入框继续编辑。"""

        search.stop_search()

    def _matches(self) -> list[str]:
        """历史记录中含查询词的条目，最近的在前；查询为空时没有匹配。"""

        query = self.query
        return [text for text in reversed(self._buffer.history.get_strings())
                if query and query in text]

    def _apply(self) -> None:
        """把当前匹配显示在输入框中；没有匹配时输入框保持原草稿。"""

        matches = self._matches()
        if not matches:
            self._buffer.document = self._draft
            return
        text = matches[min(self._offset, len(matches) - 1)]
        self._buffer.document = Document(text, text.index(self.query))
