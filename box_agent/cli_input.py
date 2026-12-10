"""Terminal input, completion and exclusive ownership of stdin."""

from __future__ import annotations

import asyncio
import mimetypes
import os
import re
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
from prompt_toolkit.filters import Condition
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import Frame, Label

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
        self._bindings = self._key_bindings()
        self.session = PromptSession(
            history=FileHistory(str(history_path)),
            auto_suggest=AutoSuggestFromHistory(),
            completer=TerminalCompleter(workspace, commands, choices),
            complete_while_typing=True, key_bindings=self._bindings,
            style=self._style(theme), input=input, output=output,
        )

    @staticmethod
    def _style(theme):
        if theme == "plain" or "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb":
            return Style.from_dict({})
        accent = "#b65836" if theme == "light" else "#d99376"
        return Style.from_dict({
            "prompt": f"{accent} bold", "bottom-toolbar": "noreverse",
            "bottom-toolbar.text": "#888888", "completion-menu": "bg:#252525 #dddddd",
            "completion-menu.completion.current": "bg:#555555 #ffffff",
        })

    def set_theme(self, theme: str) -> None:
        self.session.style = self._style(theme)

    def _key_bindings(self) -> KeyBindings:
        bindings = KeyBindings()

        @bindings.add("enter")
        def submit(event):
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
            elif event.current_buffer.complete_state is not None:
                event.current_buffer.cancel_completion()
            else:
                event.current_buffer.reset()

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
