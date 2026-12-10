"""Terminal input, completion and exclusive ownership of stdin."""

from __future__ import annotations

import asyncio
import mimetypes
import re
from dataclasses import dataclass
from time import monotonic
from collections.abc import Callable, Iterable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from prompt_toolkit import PromptSession
from prompt_toolkit.application import Application
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition, to_filter
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import BufferControl, HSplit, Layout, Window
from prompt_toolkit.layout.containers import ConditionalContainer
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.widgets import Frame, Label

from box_agent import cli_theme
from box_agent.api.input import UserInput


KEYBINDINGS = {
    "Enter": "Submit; while running, queue the next turn",
    "Ctrl+J / Alt+Enter": "Insert a newline",
    "Tab": "Complete commands, choices and @file references",
    "Up / Down / Ctrl+R": "Browse / search persistent input history",
    "Esc": "Interrupt the active run; otherwise close completion / clear input",
    "Ctrl+C": "Clear input or interrupt; press twice during a run to save and exit",
    "Ctrl+D": "Exit when input is empty",
    "Ctrl+U / Ctrl+L": "Clear input / clear the visible terminal",
    "Ctrl+O": "Toggle detailed tool output",
    "Ctrl+T": "Show tasks",
    "Shift+Tab": "Choose permission mode",
    "Alt+M / Alt+E / Alt+A": "Choose model / effort / agent",
}

_FILE_REF = re.compile(r'''(?<![\w\\])@(?:"([^"]+)"|'([^']+)'|([^\s]+))''')

SLASH_MENU_MAX_ROWS = 10

_ALIAS_MARKER = re.compile(r"\(alias for (/[^\s)]+)\)")


def file_reference(path: str | Path, workspace: Path) -> dict[str, Any]:
    selected = Path(path).expanduser()
    if not selected.is_absolute():
        selected = workspace / selected
    selected = selected.resolve(strict=True)
    if not selected.is_relative_to(workspace.resolve()):
        raise ValueError("File references must be inside the current workspace")
    if not selected.is_file():
        raise ValueError(f"Not a file: {selected}")
    return {
        "type": "resource_link", "uri": selected.as_uri(), "name": selected.name,
        "mimeType": mimetypes.guess_type(selected.name)[0] or "application/octet-stream",
    }


def prepare_input(text: str, workspace: Path, attachments: Iterable[str | Path] = ()) -> str | UserInput:
    """Use the native resource-link path; the session validates permissions and versions."""
    paths = [next(value for value in match.groups() if value is not None)
             for match in _FILE_REF.finditer(text)]
    paths.extend(attachments)
    if not paths:
        return text
    links = {}
    for path in paths:
        link = file_reference(path, workspace)
        links[link["uri"]] = link
    return UserInput(blocks=({"type": "text", "text": text}, *links.values()))


class TerminalCompleter(Completer):
    def __init__(self, workspace: Path, commands: dict[str, str],
                 choices: Callable[[str], Iterable[str]] | None = None) -> None:
        self.workspace = workspace
        self.commands = commands
        self.choices = choices or (lambda command: ())

    def get_completions(self, document: Document, complete_event):
        before = document.text_before_cursor
        if before.startswith("/") and " " not in before:
            for name, description in sorted(self.commands.items()):
                if name.startswith(before):
                    yield Completion(name, start_position=-len(before), display_meta=description)
            return
        if before.startswith("/"):
            command, _, args = before.partition(" ")
            for value in self.choices(command):
                if value.startswith(args):
                    yield Completion(value, start_position=-len(args))
        match = re.search(r'''(?:^|\s)@("[^"]*|'[^']*|[^\s]*)$''', before)
        if match is None:
            return
        raw = match.group(1)
        quote = raw[:1] if raw[:1] in {"'", '"'} else ""
        value = raw[1:] if quote else raw
        candidate = Path(value)
        directory = candidate if value.endswith("/") else candidate.parent
        parent = self.workspace / directory
        prefix = "" if value.endswith("/") else candidate.name
        try:
            children = sorted(parent.iterdir(), key=lambda item: (not item.is_dir(), item.name.casefold()))
        except OSError:
            return
        for child in children:
            if not child.name.startswith(prefix) or child.name in {".git", "node_modules", ".venv"}:
                continue
            relative = str(directory / child.name)
            if child.is_dir():
                relative += "/"
            needs_quote = quote or ('"' if " " in relative else "")
            completed = needs_quote + relative + (needs_quote if not child.is_dir() else "")
            yield Completion(completed, start_position=-len(raw), display_meta="directory" if child.is_dir() else "file")


@dataclass(frozen=True)
class SlashMenuItem:
    """联想菜单的一行：命令名、说明与用于匹配的键。"""

    name: str
    description: str
    keys: tuple[str, ...]


def _normalize_command(value: str) -> str:
    """比较命令名时忽略 `-`、`_`、`:`。"""

    return value.replace("-", "").replace("_", "").replace(":", "").lower()


def _slash_menu_items(commands: dict[str, str]) -> list[SlashMenuItem]:
    """从命令表生成菜单项；别名归到目标命令，同一命令只出现一次。"""

    aliases: dict[str, str] = {}
    for name, description in commands.items():
        match = _ALIAS_MARKER.search(description)
        if match and match.group(1) in commands:
            aliases[name] = match.group(1)
    keys: dict[str, list[str]] = {name: [name] for name in commands}
    for alias, target in aliases.items():
        keys[target].append(alias)
    items = []
    for name, description in commands.items():
        if name in aliases:
            continue
        items.append(SlashMenuItem(name, description, tuple(keys[name])))
    return items


class SlashMenu:
    """斜杠命令联想菜单：筛选、选中与两列渲染。"""

    def __init__(self, commands: dict[str, str]) -> None:
        self._items = _slash_menu_items(commands)
        self.query = ""
        self.matches: list[SlashMenuItem] = []
        self.index = 0
        self.open = False

    @property
    def selected(self) -> SlashMenuItem | None:
        if not self.matches:
            return None
        return self.matches[min(self.index, len(self.matches) - 1)]

    def update(self, text_before_cursor: str) -> bool:
        """按光标前的输入刷新菜单，返回可见状态是否变化。"""

        previous = (self.open, self.query, [item.name for item in self.matches])
        query = self._query_of(text_before_cursor)
        if query is None:
            self.query = ""
            self.matches = []
            self.index = 0
            self.open = False
        else:
            self.query = query
            self.matches = self._filter(query)
            self.open = bool(self.matches)
            if query != previous[1] or not self.matches:
                self.index = 0
        current = (self.open, self.query, [item.name for item in self.matches])
        return previous != current

    @staticmethod
    def _query_of(text: str) -> str | None:
        """命令名区域内的输入；已离开命令名时返回 None。"""

        if not text.startswith("/"):
            return None
        body = text[1:]
        if any(character.isspace() for character in body):
            return None
        return body

    def _filter(self, query: str) -> list[SlashMenuItem]:
        """前缀匹配优先，其次包含匹配。"""

        normalized = _normalize_command(query)
        prefix: list[SlashMenuItem] = []
        contains: list[SlashMenuItem] = []
        for item in self._items:
            rank: int | None = None
            for key in item.keys:
                candidate = _normalize_command(key.lstrip("/"))
                if candidate.startswith(normalized):
                    rank = 0
                    break
                if normalized in candidate:
                    rank = 1 if rank is None else rank
            if rank == 0:
                prefix.append(item)
            elif rank == 1:
                contains.append(item)
        return prefix + contains

    def move(self, delta: int) -> None:
        """上下移动选中项，首尾循环。"""

        if not self.matches:
            return
        self.index = (self.index + delta) % len(self.matches)

    def close(self) -> None:
        """关闭菜单并清空选中状态。"""

        self.open = False
        self.matches = []
        self.index = 0
        self.query = ""

    def rows(self) -> list[tuple[SlashMenuItem, bool]]:
        """可见的行与是否选中；最多十行，随选中项滚动。"""

        if not self.open or not self.matches:
            return []
        total = len(self.matches)
        offset = max(0, min(self.index - SLASH_MENU_MAX_ROWS + 1, total - SLASH_MENU_MAX_ROWS))
        visible = self.matches[offset:offset + SLASH_MENU_MAX_ROWS]
        return [(item, offset + position == self.index)
                for position, item in enumerate(visible)]

    def name_width(self) -> int:
        """命令名列宽：当前列表中最长的命令名加两个空格。"""

        if not self.matches:
            return 0
        return max(len(item.name) for item in self.matches) + 2

    def fragments(self, width: int) -> list[tuple[str, str]]:
        """两列渲染：命令名与说明；超出终端宽度以 `…` 截断。"""

        rows = self.rows()
        if not rows:
            return []
        name_width = self.name_width()
        available = width - name_width
        result: list[tuple[str, str]] = []
        for position, (item, selected) in enumerate(rows):
            name_style = "class:suggestion" if selected else "class:text"
            description_style = "class:suggestion" if selected else "class:inactive"
            description = item.description
            if available <= 0:
                description = ""
            elif len(description) > available:
                description = description[:available - 1] + "…"
            result.append((name_style, item.name.ljust(name_width)))
            result.append((description_style, description))
            if position < len(rows) - 1:
                result.append(("", "\n"))
        return result


class _SlashAwareCompleter(Completer):
    """菜单打开时不再给出命令补全，避免与联想菜单同时出现。"""

    def __init__(self, inner: Completer, menu: SlashMenu) -> None:
        self.inner = inner
        self.menu = menu

    @property
    def choices(self):
        return self.inner.choices

    @choices.setter
    def choices(self, value) -> None:
        self.inner.choices = value

    def get_completions(self, document: Document, complete_event):
        if self.menu.open:
            return
        yield from self.inner.get_completions(document, complete_event)


class TerminalInput:
    """One prompt owns stdin; legacy approval prompts temporarily borrow it."""

    def __init__(self, *, workspace: Path, history_path: Path,
                 commands: dict[str, str], choices=None, status=None,
                 toggle_details=None, theme: str = "auto", input=None, output=None) -> None:
        history_path.parent.mkdir(parents=True, exist_ok=True)
        self._ready = asyncio.Event()
        self._ready.set()
        self._pause_depth = 0
        self._prompt_task: asyncio.Task | None = None
        self._draft = ""
        self._busy = False
        self._last_interrupt = 0.0
        self._status = status or (lambda: "")
        self._toggle_details = toggle_details or (lambda: None)
        self._menu = SlashMenu(commands)
        self._bindings = self._key_bindings()
        self.session = PromptSession(
            history=FileHistory(str(history_path)),
            auto_suggest=AutoSuggestFromHistory(),
            completer=_SlashAwareCompleter(TerminalCompleter(workspace, commands, choices), self._menu),
            complete_while_typing=True, key_bindings=self._bindings,
            style=self._style(theme, output), input=input, output=output,
        )
        self.session.default_buffer.on_text_changed += self._on_text_changed
        self.session.default_buffer.on_cursor_position_changed += self._on_cursor_position_changed
        self._install_slash_menu()

    @staticmethod
    def _style(theme: str, output=None):
        return cli_theme.resolve_theme(theme, stream=output).style()

    def set_theme(self, theme: str) -> None:
        self.session.style = self._style(theme, self.session.output)

    def _install_slash_menu(self) -> None:
        """把联想菜单插入输入区下方。"""

        self._reserved_menu_space = self.session.reserve_space_for_menu
        self.session.reserve_space_for_menu = 0
        menu_window = Window(
            FormattedTextControl(self._menu_fragments),
            height=Dimension(min=0, max=SLASH_MENU_MAX_ROWS),
            dont_extend_height=True,
            wrap_lines=False,
        )
        menu_container = ConditionalContainer(
            menu_window, filter=Condition(lambda: self._menu.open))
        spacer = Window(FormattedTextControl(""), height=self._spacer_height)
        children = self.session.layout.container.get_children()
        children.insert(1, menu_container)
        children.insert(2, spacer)
        buffer_window = next(
            window for window in self.session.layout.find_all_windows()
            if isinstance(window.content, BufferControl)
            and window.content.buffer is self.session.default_buffer)
        buffer_window.dont_extend_height = to_filter(True)

    def _spacer_height(self) -> Dimension:
        """保留浮动的补全菜单所需空间；菜单的行数从保留空间中抵消。"""

        if not self._menu.open:
            reserved = self._reserved_menu_space
        else:
            reserved = max(0, self._reserved_menu_space - len(self._menu.rows()))
        return Dimension(min=reserved, max=reserved)

    def _menu_fragments(self) -> list[tuple[str, str]]:
        return self._menu.fragments(self.session.output.get_size().columns)

    def _on_text_changed(self, buffer: Buffer) -> None:
        if self._menu.update(buffer.document.text_before_cursor):
            self.session.app.invalidate()

    def _on_cursor_position_changed(self, buffer: Buffer) -> None:
        if self._menu.update(buffer.document.text_before_cursor):
            self.session.app.invalidate()

    def _requires_argument(self, command: str) -> bool:
        """所有补全项都还需要参数时，Enter 只补全命令名。

        `/queue` 这类命令既有完整子命令（`clear`）又有带参数的子命令
        （`remove `），裸命令本身可用，回车应直接执行而不是停在补全状态。
        """

        choices = [str(choice) for choice in self.session.completer.choices(command)]
        return bool(choices) and all(choice.endswith(" ") for choice in choices)

    def _apply_selection(self, event, *, execute: bool) -> None:
        """把选中的命令写回输入区；命令需要参数时等同 Tab。"""

        item = self._menu.selected
        if item is None:
            return
        buffer = event.current_buffer
        text = buffer.document.text
        before = buffer.document.text_before_cursor
        tail = buffer.document.text_after_cursor
        blanks = [index for index, char in enumerate(tail) if char.isspace()]
        end = len(text) if not blanks else len(text) - len(tail) + blanks[0]
        needs_argument = self._requires_argument(item.name)
        replacement = item.name if execute and not needs_argument else f"{item.name} "
        buffer.text = replacement + text[end:]
        buffer.cursor_position = len(replacement)
        event.app.invalidate()
        if execute and not needs_argument:
            buffer.validate_and_handle()

    def _key_bindings(self) -> KeyBindings:
        bindings = KeyBindings()

        @bindings.add("enter")
        def submit(event):
            if self._menu.open and self._menu.selected is not None:
                self._apply_selection(event, execute=True)
                return
            event.current_buffer.validate_and_handle()

        @bindings.add("c-j")
        @bindings.add("escape", "enter")
        def newline(event):
            event.current_buffer.insert_text("\n")

        @bindings.add("escape")
        def escape(event):
            if self._busy:
                self._draft = event.current_buffer.text
                event.app.exit(result="/stop")
            elif self._menu.open:
                self._menu.close()
                event.current_buffer.cancel_completion()
                event.app.invalidate()
            elif event.current_buffer.complete_state is not None:
                event.current_buffer.cancel_completion()
            else:
                event.current_buffer.reset()

        @bindings.add("up", filter=Condition(lambda: self._menu.open))
        def previous_item(event):
            self._menu.move(-1)
            event.app.invalidate()

        @bindings.add("down", filter=Condition(lambda: self._menu.open))
        def next_item(event):
            self._menu.move(1)
            event.app.invalidate()

        @bindings.add("tab", filter=Condition(lambda: self._menu.open))
        def complete_command(event):
            self._apply_selection(event, execute=False)

        @bindings.add("c-c")
        def interrupt(event):
            if self._busy:
                self._draft = event.current_buffer.text
                now = monotonic()
                if now - self._last_interrupt < 1.5:
                    event.app.exit(exception=EOFError)
                else:
                    self._last_interrupt = now
                    event.app.exit(result="/stop")
            elif event.current_buffer.text:
                event.current_buffer.reset()
            else:
                event.app.exit(exception=EOFError)

        @bindings.add("c-u")
        def clear_input(event):
            event.current_buffer.reset()

        @bindings.add("c-l")
        def clear_screen(event):
            event.app.renderer.clear()

        @bindings.add("c-o")
        def details(event):
            self._toggle_details()
            event.app.invalidate()

        for keys, command in (("c-t", "/tasks"), ("s-tab", "/permissions"),
                              (("escape", "m"), "/model"),
                              (("escape", "e"), "/effort"),
                              (("escape", "a"), "/agent")):
            key_sequence = keys if isinstance(keys, tuple) else (keys,)

            @bindings.add(*key_sequence, filter=Condition(lambda: not self._busy))
            def select(event, command=command):
                self._draft = event.current_buffer.text
                event.app.exit(result=command)

        return bindings

    def set_busy(self, busy: bool) -> None:
        """Change turn state without restarting the active input prompt."""
        self._busy = busy
        self.session.app.invalidate()

    async def read(self, *, busy: bool | None = False) -> str:
        if busy is not None:
            self.set_busy(busy)
        while True:
            await self._ready.wait()
            draft, self._draft = self._draft, ""
            prompt = asyncio.create_task(self.session.prompt_async(
                [("class:prompt", "❯ ")], default=draft, multiline=True,
                prompt_continuation=[("class:prompt", "  ")],
                bottom_toolbar=lambda: self._status(), refresh_interval=0.25,
                enable_history_search=True,
            ))
            self._prompt_task = prompt
            try:
                return await prompt
            except asyncio.CancelledError:
                if self._pause_depth == 0:
                    raise
            finally:
                self._menu.close()
                if self._prompt_task is prompt:
                    self._prompt_task = None

    @asynccontextmanager
    async def pause(self):
        self._pause_depth += 1
        self._ready.clear()
        await self.stop_reading()
        try:
            yield
        finally:
            self._pause_depth -= 1
            if self._pause_depth == 0:
                self._ready.set()

    async def stop_reading(self) -> None:
        if self._prompt_task is not None:
            prompt = self._prompt_task
            if not self.session.app.is_done:
                self._draft = self.session.default_buffer.text
                prompt.cancel()
            await asyncio.gather(prompt, return_exceptions=True)

    async def finish_read(self, task: asyncio.Task | None) -> str | None:
        """Release stdin and return an input already submitted during teardown."""
        prompt = self._prompt_task
        await self.stop_reading()
        if task is None:
            return None
        if prompt is None or prompt.cancelled():
            task.cancel()
        result, = await asyncio.gather(task, return_exceptions=True)
        if isinstance(result, asyncio.CancelledError):
            return None
        if isinstance(result, BaseException):
            raise result
        return result

    def take_draft(self) -> str:
        draft, self._draft = self._draft, ""
        return draft

    def restore_draft(self, draft: str) -> None:
        self._draft = draft

    async def choose(self, title: str, values: list[tuple[str, str]], current: str | None = None,
                     description: str = "↑/↓ select · Enter confirm · Esc cancel · type to filter") -> str | None:
        if not values:
            return None
        async with self.pause():
            selection = next((index for index, item in enumerate(values) if item[0] == current), 0)
            query = ""
            visible = list(values)
            bindings = KeyBindings()

            def fragments():
                if not visible:
                    return [("", "No matching options")]
                result = []
                for index, (_, label) in enumerate(visible):
                    if index == selection:
                        result.append(("[SetCursorPosition]", ""))
                    result.append(("class:prompt" if index == selection else "",
                                   ("❯ " if index == selection else "  ") + label + "\n"))
                return result

            control = FormattedTextControl(fragments, focusable=True)

            @bindings.add("up")
            @bindings.add("c-p")
            def previous(event):
                nonlocal selection
                if visible:
                    selection = (selection - 1) % len(visible)

            @bindings.add("down")
            @bindings.add("c-n")
            @bindings.add("tab")
            def next_choice(event):
                nonlocal selection
                if visible:
                    selection = (selection + 1) % len(visible)

            @bindings.add("enter")
            def accept(event):
                if visible:
                    event.app.exit(result=visible[selection][0])

            @bindings.add("escape")
            @bindings.add("c-c")
            def cancel(event):
                event.app.exit(result=None)

            @bindings.add("backspace")
            @bindings.add(Keys.Any)
            def search(event):
                nonlocal query, visible, selection
                query = query[:-1] if event.key_sequence[-1].key == Keys.ControlH else query + event.data
                visible = [item for item in values if query.casefold() in item[1].casefold()]
                selection = 0

            frame = Frame(HSplit([
                Label(lambda: description + (f"\nFilter: {query}" if query else "")),
                Window(control, height=Dimension(min=1, max=12)),
            ], padding=1), title=title)
            dialog = Application(layout=Layout(frame, focused_element=control),
                key_bindings=bindings, style=self.session.style, erase_when_done=True,
                input=self.session.input, output=self.session.output)
            return await dialog.run_async()


class PausingNegotiator:
    def __init__(self, terminal: TerminalInput, delegate) -> None:
        self.terminal = terminal
        self.delegate = delegate

    async def negotiate(self, request):
        async with self.terminal.pause():
            return await self.delegate.negotiate(request)


class TerminalPermissionNegotiator:
    def __init__(self, terminal: TerminalInput, grant_store, cancel_run) -> None:
        self.terminal = terminal
        self.store = grant_store
        self.cancel_run = cancel_run

    async def negotiate(self, request: dict) -> bool:
        from box_agent.cli_permissions import _derive_grant_dir

        scope = request.get("scope", "")
        requested_scope = request.get("requested_scope", "")
        path = request.get("path", "")
        if scope == "filesystem" and path:
            if self.store.has_filesystem_dir_grant(Path(path).expanduser().resolve()):
                return True
        elif scope != "safety" and self.store.has_grant(scope, requested_scope):
            return True
        choices = []
        if request.get("temporary_supported", True) is not False:
            choices.append(("prompt", "Allow once"))
        if request.get("persistent_supported", True) is not False:
            choices.append(("session", "Allow for this session"))
        choices.append(("reject", "Deny"))
        description = "\n".join(str(value) for value in
            (request.get("reason"), path, request.get("command")) if value)
        choice = await self.terminal.choose("Permission required", choices, "reject", description)
        if choice is None:
            await self.cancel_run()
            return False
        if choice == "reject":
            return False
        if scope == "filesystem" and path:
            directory = _derive_grant_dir(path)
            if directory is None:
                return False
            self.store.add_filesystem_dir_grant(directory, choice)
        elif scope != "safety":
            self.store.add_grant(scope, requested_scope, choice)
        return True
