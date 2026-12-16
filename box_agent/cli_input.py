"""Terminal input, completion and exclusive ownership of stdin."""

from __future__ import annotations

import asyncio
import inspect
import mimetypes
import os
import re
import sys
from dataclasses import dataclass, replace
from time import monotonic
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from prompt_toolkit import PromptSession
from prompt_toolkit.application import Application, get_app
from prompt_toolkit.application.run_in_terminal import in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.enums import EditingMode
from prompt_toolkit.filters import (
    Condition, is_searching, to_filter, vi_insert_mode, vi_mode, vi_navigation_mode,
)
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.formatted_text.utils import split_lines
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.vi_state import InputMode
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import BufferControl, HSplit, Layout, Window
from prompt_toolkit.layout.containers import ConditionalContainer
from prompt_toolkit.layout.controls import FormattedTextControl, SearchBufferControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.processors import Processor, Transformation, TransformationInput
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType

from box_agent import cli_clipboard, cli_editor, cli_theme
from box_agent.api.input import UserInput
from box_agent.cli_effort import EffortAnimation, effort_track
from box_agent.cli_history_search import HistorySearch
from box_agent.cli_meter import SessionMetrics, footer_meter, row_width
from box_agent.cli_permissions import (
    apply_permission_decision,
    has_existing_permission_grant,
    permission_dialog_title,
    prepare_permission_dialog,
    run_permission_dialog,
)
from box_agent.cli_renderer import PLAN_APPROVAL_OPTIONS, PLAN_APPROVAL_QUESTION, visible_command
from box_agent.cli_screen import ClickControl, TerminalDisplay, prepare_dialog, suspend_screen
from box_agent.terminal_commands import (
    COMMANDS, CONTEXT_COMMANDS, QUICK_COMMANDS, REQUIRES_ARGUMENT, RUN_COMMANDS,
    canonical_command, command_entries, command_label,
)
from box_agent.tools.permissions import PermissionDecision
from box_agent.utils import calculate_display_width, truncate_with_ellipsis

if TYPE_CHECKING:
    from prompt_toolkit.key_binding.key_bindings import NotImplementedOrNone

    from box_agent.terminal_models import ModelRate


KEYBINDINGS = {
    "Enter": "Submit; while running, queue the next turn",
    "\\ + Enter / Shift+Enter / Ctrl+J / Alt+Enter": "Insert a newline",
    "Up / Down": "Navigate menu, multiline input, history, or pop queued message",
    "Tab": "Complete commands, arguments, and @file references",
    "Ctrl+R": "Reverse search input history",
    "Esc": "Interrupt active run, close menu/selector, or reject permission",
    "Esc Esc": "Clear non-empty input (saved to history) or open /rewind",
    "Ctrl+C": "Interrupt active run, clear input, or press twice to exit",
    "Ctrl+D": "Delete character after cursor, or press twice when empty to exit",
    "Ctrl+U": "Delete from cursor to start of line",
    "Ctrl+L": "Redraw screen",
    "Ctrl+O": "Show detailed transcript",
    "Ctrl+T": "Show or hide task list",
    "Ctrl+B": "Run the current foreground Bash command in the background",
    "Shift+Tab": "Cycle permission mode",
    "Alt+P": "Open model selector",
    "Ctrl+G": "Edit the current input in $EDITOR",
    "Ctrl+S": "Stash the current input, or restore the stashed draft when empty",
    "Ctrl+X Ctrl+S": "Send queued messages to the active run now",
    "Alt+V": "Paste images from clipboard",
    "Ctrl+_": "Undo the last edit",
    "?": "Show or hide shortcuts panel when input is empty",
}

PASTE_CHAR_THRESHOLD = 800
PASTE_LINE_THRESHOLD = 3
CTRL_C_EXIT_WINDOW = 1.5
CTRL_D_EXIT_WINDOW = 0.8
DOUBLE_ESC_WINDOW = 0.6
TASK_LIST_MAX_ITEMS = 5
# ui.md §3.1：输入区最多显示的行数取终端行数的一半与本上限中的小者，超出后在输入区内滚动
INPUT_AREA_MAX_ROWS = 15

# ui.md §4.3：`?` 快捷键面板的三列原文（第二列最后一项在列内折行）
SHORTCUT_PANEL_COLUMNS = (
    ("! for shell mode", "/ for commands", "@ for file paths"),
    ("esc twice to clear input", "shift+tab to cycle modes", "ctrl+o to see full transcript",
     "ctrl+t to toggle tasks", "backslash (\\) then enter to add a line"),
    ("ctrl+shift+_ to undo", "alt+v to paste images", "alt+p to switch model",
     "ctrl+s to stash prompt", "ctrl+g to edit in $EDITOR"),
)
SHORTCUT_PANEL_ITEMS = tuple(item for column in SHORTCUT_PANEL_COLUMNS for item in column)

# ui.md §5.7：vim 模式 INSERT 时底部提示行左侧的模式字样与剪贴板无图的提示原文
VIM_INSERT_LABEL = "-- INSERT --"
NO_IMAGE_MESSAGE = "No image found in clipboard"

# ui.md §4.2：输入框提示符、仅有的两种占位文字与排队消息末行提示
PROMPT_SYMBOL = "❯ "
SHELL_PROMPT_SYMBOL = "! "
QUEUED_PLACEHOLDER = "Press up to edit queued messages"
RESEND_PLACEHOLDER = "Resend your message to try again"
QUEUED_HINT = "  ⎿  Queued · ctrl+x ctrl+s to send now"

# ui.md §3.1：Ctrl+S 暂存提示、输入区滚动时的编辑器提示与上边框的隐藏行数
DRAFT_STASHED_HINT = "draft stashed"
EDITOR_HINT = "ctrl+g to edit in {editor}"
HIDDEN_ROWS_LABEL = "↑ {count} more"

# ui.md §4.3：临时替换底部提示行左侧的提示原文
CTRL_C_EXIT_HINT = "ctrl+c again to exit"
CTRL_D_EXIT_HINT = "ctrl+d again to exit"
SHELL_MODE_HINT = "! for shell mode"
PASTE_EXPAND_HINT = "paste again to expand"

# ui.md §3.1：Ctrl+X Ctrl+S 的内部标记。输入层不持有排队消息，只把标记交回宿主，
# 由 CommandController.during_run 取出排队消息注入当前运行并在会话区回显。
SEND_QUEUED_NOW = "\x00box-agent:send-queued-now"

_MODE_LABELS: dict[str, tuple[str, str]] = {
    "acceptEdits": ("class:autoaccept", "⏵⏵ accept edits"),
    "plan": ("class:planmode", "⏸ plan mode"),
    "full": ("class:error", "⏵⏵ bypass permissions"),
}
DEFAULT_MODE_LABEL = "⏸ manual mode"

_FILE_REF = re.compile(r'''(?<![\w\\])@(?:"([^"]+)"|'([^']+)'|([^\s]+))''')

_IMAGE_PLACEHOLDER = re.compile(r"\[Image #\d+\]")

_PASTED_TEXT_PLACEHOLDER = re.compile(r"\[Pasted text #\d+ \+\d+ lines\]")

SLASH_MENU_MAX_ROWS = 5

FILE_MENU_MAX_ROWS = 10

SELECTOR_MAX_ROWS = 10

# ui.md §3.1 的按键提示原文
SELECTOR_KEY_HINT = "↑/↓ to select · Enter to confirm · Esc to cancel"
PANEL_LIST_KEY_HINT = "←/→ or Tab to switch · ↑/↓ to select · Enter to confirm · Esc to cancel"
CONFIG_LIST_KEY_HINT = "Tab/Shift+Tab tabs · ↑/↓ select · ←/→ adjust · Enter edit · Esc close"
PANEL_TEXT_KEY_HINT = "←/→ or Tab to switch · Esc to close"
# 只有一个标签时不显示标签名行，按键提示省去切换项；列表页沿用选择器的提示
PANEL_TEXT_KEY_HINT_SINGLE = "Esc to close"
# ui.md §5.5 的按键提示原文
MODEL_KEY_HINT = "↑/↓ to select · ←/→ effort · Enter to save as default · s for this session only · Esc to cancel"
EFFORT_KEY_HINT = "←/→ to adjust · Enter to save as default · s for this session only · Esc to cancel"

_IGNORED_NAMES = {".git", "node_modules", ".venv"}

_FILE_TOKEN = re.compile(r'''(?:^|\s)@("[^"]*"|'[^']*'|"[^"]*|'[^']*|[^\s]*)\Z''')


def file_reference(path: str | Path, workspace: Path, *, extra_allowed_directories=()) -> dict[str, Any]:
    selected = Path(path).expanduser()
    if not selected.is_absolute():
        selected = workspace / selected
    selected = selected.resolve(strict=True)
    if not any(selected.is_relative_to(Path(root).resolve()) for root in (workspace, *extra_allowed_directories)):
        raise ValueError("File references must be inside the current workspace")
    if not selected.is_file():
        raise ValueError(f"Not a file: {selected}")
    return {
        "type": "resource_link", "uri": selected.as_uri(), "name": selected.name,
        "mimeType": mimetypes.guess_type(selected.name)[0] or "application/octet-stream",
    }


def prepare_input(text: str, workspace: Path, attachments: Iterable[str | Path] = (),
                  *, extra_allowed_directories=(), images: Iterable[dict[str, Any]] = (),
                  allow_missing_inline_files: bool = False) -> str | UserInput:
    """Use the native resource-link path; the session validates permissions and versions."""
    from .mcp_input_resources import resource_references
    images = tuple(images)
    mcp_ranges = [match.span() for match, _, _ in resource_references(text)]
    paths = [next(value for value in match.groups() if value is not None)
             for match in _FILE_REF.finditer(text)
             if not any(start <= match.start() < end for start, end in mcp_ranges)]
    links = {}
    for path in paths:
        try:
            link = file_reference(path, workspace, extra_allowed_directories=extra_allowed_directories)
        except (FileNotFoundError, NotADirectoryError):
            # 无头输入可能包含代码装饰器。交互输入和显式附件仍须严格校验。
            if not allow_missing_inline_files:
                raise
            continue
        links[link["uri"]] = link
    for path in attachments:
        link = file_reference(path, workspace, extra_allowed_directories=extra_allowed_directories)
        links[link["uri"]] = link
    if not links and not images:
        return text
    return UserInput(blocks=({"type": "text", "text": text}, *links.values(), *images))


class _FileToken(NamedTuple):
    """光标前的 @ 路径片段：路径值、引号、@ 的位置与片段长度。"""

    value: str
    quote: str
    start: int
    length: int


def _file_token(text: str) -> _FileToken | None:
    """取光标前的 @ 路径片段；引号未闭合时按已输入的部分处理。"""

    match = _FILE_TOKEN.search(text)
    if match is None:
        return None
    raw = match.group(1)
    quote = raw[:1] if raw[:1] in {'"', "'"} else ""
    value = raw[1:] if quote else raw
    if quote and len(raw) > 1 and raw.endswith(quote):
        value = value[:-1]
    return _FileToken(value, quote, match.start(1) - 1, len(raw))


def _glob_to_regex(pattern: str) -> str:
    """把 .gitignore 通配模式翻译为正则：** 跨目录，* 与 ? 不跨 /。"""

    result: list[str] = []
    index = 0
    length = len(pattern)
    while index < length:
        char = pattern[index]
        index += 1
        if char == "*":
            if index < length and pattern[index] == "*":
                index += 1
                if index < length and pattern[index] == "/":
                    index += 1
                    result.append("(?:.*/)?")
                else:
                    result.append(".*")
            else:
                result.append("[^/]*")
        elif char == "?":
            result.append("[^/]")
        elif char == "[":
            end = index
            if end < length and pattern[end] in "!^":
                end += 1
            if end < length and pattern[end] == "]":
                end += 1
            while end < length and pattern[end] != "]":
                end += 1
            if end >= length:
                result.append(re.escape(char))
            else:
                stuff = pattern[index:end].replace("\\", "\\\\")
                index = end + 1
                if stuff.startswith("!"):
                    stuff = "^" + stuff[1:]
                result.append("[" + stuff + "]")
        else:
            result.append(re.escape(char))
    return "".join(result)


def _parse_ignore_file(path: Path) -> list[tuple[re.Pattern[str], bool, bool, bool]]:
    """解析 .gitignore：返回 (正则, 仅目录, 取反, 锚定) 列表。"""

    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    rules: list[tuple[re.Pattern[str], bool, bool, bool]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if negated:
            line = line[1:].strip()
        elif line.startswith("\\"):
            line = line[1:]
        dir_only = line.endswith("/")
        if dir_only:
            line = line[:-1]
        if not line:
            continue
        anchored = "/" in line
        if line.startswith("/"):
            line = line[1:]
            anchored = True
        try:
            compiled = re.compile(_glob_to_regex(line))
        except re.error:
            continue
        rules.append((compiled, dir_only, negated, anchored))
    return rules


class _IgnoreRules:
    """一组 .gitignore 规则；最后命中的规则决定是否忽略。"""

    def __init__(self, rules: list[tuple[re.Pattern[str], bool, bool, bool]]) -> None:
        self.rules = rules

    def ignored(self, relative: str, is_dir: bool) -> bool | None:
        """True 表示忽略，False 表示重新包含，None 表示没有规则命中。"""

        decision: bool | None = None
        parts = relative.split("/")
        for regex, dir_only, negated, anchored in self.rules:
            for index, name in enumerate(parts):
                ancestor = index < len(parts) - 1
                if dir_only and not (ancestor or is_dir):
                    continue
                target = "/".join(parts[:index + 1]) if anchored else name
                if regex.fullmatch(target):
                    decision = not negated
        return decision


_IGNORE_CACHE_MAX_SIZE = 512
_IGNORE_CACHE: dict[Path, tuple[int | None, _IgnoreRules]] = {}
_EMPTY_IGNORE_RULES = _IgnoreRules([])


def _load_ignore_rules(directory: Path) -> _IgnoreRules:
    """按目录缓存 .gitignore 解析结果，以文件修改时间作为失效条件。"""

    ignore_file = directory / ".gitignore"
    try:
        mtime_ns: int | None = ignore_file.stat().st_mtime_ns
    except OSError:
        mtime_ns = None
    cached = _IGNORE_CACHE.get(ignore_file)
    if cached is not None and cached[0] == mtime_ns:
        return cached[1]
    rules = _EMPTY_IGNORE_RULES if mtime_ns is None else _IgnoreRules(_parse_ignore_file(ignore_file))
    if ignore_file not in _IGNORE_CACHE and len(_IGNORE_CACHE) >= _IGNORE_CACHE_MAX_SIZE:
        _IGNORE_CACHE.pop(next(iter(_IGNORE_CACHE)))
    _IGNORE_CACHE[ignore_file] = (mtime_ns, rules)
    return rules


class _WorkspaceIgnore:
    """从工作区根到被浏览目录沿途每一级的 .gitignore 规则。"""

    def __init__(self, workspace: Path, base: Path) -> None:
        self.base = base
        workspace_root = workspace.resolve()
        try:
            target = (workspace / base).resolve()
            rel_parts = target.relative_to(workspace_root).parts
        except (OSError, ValueError):
            rel_parts = tuple(part for part in base.parts if part not in {"", "."})
        self._layers: list[tuple[tuple[str, ...], _IgnoreRules]] = []
        current = workspace_root
        for index in range(len(rel_parts) + 1):
            rules = _load_ignore_rules(current)
            if rules.rules:
                self._layers.append((rel_parts[index:], rules))
            if index < len(rel_parts):
                current = current / rel_parts[index]

    def ignored(self, name: str, is_dir: bool) -> bool:
        decision: bool | None = None
        for suffix_parts, rules in self._layers:
            relative = "/".join((*suffix_parts, name)) if suffix_parts else name
            layer_decision = rules.ignored(relative, is_dir)
            if layer_decision is not None:
                decision = layer_decision
        return bool(decision)


class TerminalCompleter(Completer):
    def __init__(self, workspace: Path, commands: dict[str, str],
                 choices: Callable[[str], Iterable[str]] | None = None) -> None:
        self.workspace = workspace
        self.menu = SlashMenu(commands)
        self.choices = choices or (lambda command: ())

    def get_completions(self, document: Document, complete_event):
        before = document.text_before_cursor
        if before.startswith("/") and " " not in before:
            for entry in sorted(self.menu.candidates(before[1:]), key=lambda value: value.name):
                if any(name.startswith(before) for name in entry.keys):
                    yield Completion(entry.name, start_position=-len(before),
                                     display=command_label(entry.name), display_meta=entry.description)
            return
        if before.startswith("/"):
            command, _, args = before.partition(" ")
            for value in self.choices(canonical_command(command)):
                if value.startswith(args):
                    yield Completion(value, start_position=-len(args))
        token = _file_token(before)
        if token is None:
            return
        raw = before[token.start:token.start + token.length]
        quote = token.quote
        value = token.value
        candidate = Path(value)
        directory = candidate if value.endswith("/") else candidate.parent
        workspace_root = self.workspace.resolve()
        try:
            parent = (self.workspace / directory).resolve()
        except OSError:
            return
        if not parent.is_relative_to(workspace_root):
            return
        prefix = "" if value.endswith("/") else candidate.name
        try:
            children = sorted(parent.iterdir(), key=lambda item: (not item.is_dir(), item.name.casefold()))
        except OSError:
            return
        ignore = _WorkspaceIgnore(self.workspace, directory)
        for child in children:
            if not child.name.startswith(prefix) or child.name in _IGNORED_NAMES:
                continue
            try:
                if not child.resolve().is_relative_to(workspace_root):
                    continue
            except OSError:
                continue
            is_dir = child.is_dir()
            if ignore.ignored(child.name, is_dir):
                continue
            relative = (directory / child.name).as_posix()
            if is_dir:
                relative += "/"
            needs_quote = quote or ('"' if " " in relative else "")
            completed = needs_quote + relative + (needs_quote if not is_dir else "")
            yield Completion(completed, start_position=-len(raw), display_meta="directory" if is_dir else "file")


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

    return [SlashMenuItem(entry.name, entry.description, (entry.name, *entry.aliases))
            for entry in command_entries(commands)]


class SlashMenu:
    """斜杠命令联想菜单：筛选、选中与两列渲染。"""

    def __init__(self, commands: dict[str, str]) -> None:
        self._items = {item.name: item for item in _slash_menu_items(commands)}
        self.busy = False
        self.unavailable: Callable[[bool], set[str]] | None = None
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
            if query != previous[1] or [item.name for item in self.matches] != previous[2]:
                self.index = next((index for index, item in enumerate(self.matches)
                                   if any(key.lstrip("/").casefold() == query.casefold() for key in item.keys)), 0)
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

    def candidates(self, query: str) -> list[SlashMenuItem]:
        """现代菜单与旧版补全共用候选；不可用的完整命令不能被补成其他命令。"""

        if not query and self.busy:
            return [self._items[name] for name in RUN_COMMANDS if name in self._items]
        hidden = self.unavailable(self.busy) if self.unavailable else (() if query else CONTEXT_COMMANDS)
        if canonical_command("/" + query) in hidden:
            return []
        return [item for name, item in self._items.items() if name not in hidden
                and (query or name in QUICK_COMMANDS or name not in COMMANDS)]

    def _filter(self, query: str) -> list[SlashMenuItem]:
        """前缀匹配优先，其次包含匹配。"""

        normalized = _normalize_command(query)
        prefix: list[SlashMenuItem] = []
        contains: list[SlashMenuItem] = []
        for item in self.candidates(query):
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
        """可见的行与是否选中；最多五行（ui.md §3.2），随选中项滚动。"""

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
        return max(len(command_label(item.name)) for item in self.matches) + 2

    def fragments(self, width: int) -> list[tuple[str, str]]:
        """两列渲染：命令名与说明；超出终端宽度以 `…` 截断。

        选中行两列都用 `suggestion` 色，其他行两列都用 `inactive` 色（ui.md §3.2）。
        """

        rows = self.rows()
        if not rows:
            return []
        name_width = self.name_width()
        available = width - name_width
        result: list[tuple[str, str]] = []
        for position, (item, selected) in enumerate(rows):
            style = "class:suggestion" if selected else "class:inactive"
            description = item.description
            if available <= 0:
                description = ""
            elif len(description) > available:
                description = description[:available - 1] + "…"
            result.append((style, command_label(item.name).ljust(name_width)))
            result.append((style, description))
            if position < len(rows) - 1:
                result.append(("", "\n"))
        return result


@dataclass(frozen=True)
class FileMenuItem:
    """文件联想菜单的一行：工作区相对路径、名称与是否为目录。"""

    path: str
    name: str
    is_dir: bool


class FileMenu:
    """文件联想菜单：工作区文件与目录的筛选、选中与渲染。"""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.query = ""
        self.directory = ""
        self.matches: list[FileMenuItem] = []
        self.index = 0
        self.open = False

    @property
    def selected(self) -> FileMenuItem | None:
        if not self.matches:
            return None
        return self.matches[min(self.index, len(self.matches) - 1)]

    def update(self, text_before_cursor: str) -> bool:
        """按光标前的输入刷新菜单，返回可见状态是否变化。"""

        previous = (self.open, self.query, [item.path for item in self.matches])
        token = _file_token(text_before_cursor)
        if token is None:
            self.query = ""
            self.directory = ""
            self.matches = []
            self.index = 0
            self.open = False
        else:
            value = token.value
            self.query = value
            self.matches = self._collect(value)
            self.open = bool(self.matches)
            if value != previous[1] or not self.matches:
                self.index = 0
        current = (self.open, self.query, [item.path for item in self.matches])
        return previous != current

    def _collect(self, value: str) -> list[FileMenuItem]:
        """列出正在浏览的目录中匹配路径片段的条目。"""

        directory, _, prefix = value.rpartition("/")
        base = Path(directory) if directory else Path("")
        self.directory = base.as_posix() if directory else ""
        workspace_root = self.workspace.resolve()
        try:
            target_dir = (self.workspace / base).resolve()
        except OSError:
            return []
        if not target_dir.is_relative_to(workspace_root):
            return []
        try:
            children = list(target_dir.iterdir())
        except OSError:
            return []
        ignore = _WorkspaceIgnore(self.workspace, base)
        folded = prefix.casefold()
        result: list[FileMenuItem] = []
        for child in children:
            name = child.name
            if name in _IGNORED_NAMES:
                continue
            try:
                if not child.resolve().is_relative_to(workspace_root):
                    continue
            except OSError:
                continue
            is_dir = child.is_dir()
            if ignore.ignored(name, is_dir):
                continue
            if folded and not (name.casefold().startswith(folded) or folded in name.casefold()):
                continue
            path = (base / name).as_posix() + ("/" if is_dir else "")
            result.append(FileMenuItem(path, name, is_dir))
        result.sort(key=lambda item: (not item.is_dir,
                                      0 if item.name.casefold().startswith(folded) else 1,
                                      item.name.casefold()))
        return result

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
        self.directory = ""

    def rows(self) -> list[tuple[FileMenuItem, bool]]:
        """可见的行与是否选中；最多十行，随选中项滚动。"""

        if not self.open or not self.matches:
            return []
        total = len(self.matches)
        offset = max(0, min(self.index - FILE_MENU_MAX_ROWS + 1, total - FILE_MENU_MAX_ROWS))
        visible = self.matches[offset:offset + FILE_MENU_MAX_ROWS]
        return [(item, offset + position == self.index)
                for position, item in enumerate(visible)]

    def fragments(self, width: int) -> list[tuple[str, str]]:
        """每行一个相对路径；超出终端宽度以省略号截断。

        选中行用 `suggestion` 色，其他行用 `inactive` 色（ui.md §3.3）。
        """

        rows = self.rows()
        if not rows:
            return []
        result: list[tuple[str, str]] = []
        for position, (item, selected) in enumerate(rows):
            style = "class:suggestion" if selected else "class:inactive"
            result.append((style, truncate_with_ellipsis(item.path, width)))
            if position < len(rows) - 1:
                result.append(("", "\n"))
        return result


class _SlashAwareCompleter(Completer):
    """菜单打开或处于 shell 模式时不再给出命令补全，避免与联想菜单同时出现。"""

    def __init__(
        self,
        inner: Completer,
        menu: SlashMenu,
        file_menu: FileMenu,
        *,
        shell_mode: Callable[[], bool] | None = None,
    ) -> None:
        self.inner = inner
        self.menu = menu
        self.file_menu = file_menu
        self._shell_mode = shell_mode or (lambda: False)

    @property
    def choices(self):
        return self.inner.choices

    @choices.setter
    def choices(self, value) -> None:
        self.inner.choices = value

    def get_completions(self, document: Document, complete_event):
        if self.menu.open or self.file_menu.open or self._shell_mode():
            return
        yield from self.inner.get_completions(document, complete_event)


def _truncate_fragments(fragments: list[tuple[str, str]], max_width: int) -> list[tuple[str, str]]:
    """按显示宽度截断带样式的片段列表，超出时在末尾加省略号。"""

    if max_width <= 0:
        return []
    total = sum(calculate_display_width(text) for _, text in fragments)
    if total <= max_width:
        return list(fragments)
    ellipsis = "…"
    ellipsis_w = calculate_display_width(ellipsis)
    if max_width <= ellipsis_w:
        # 只剩一列时取首字可能是双宽汉字，直接显示省略号。
        return [(fragments[0][0], ellipsis)] if max_width == ellipsis_w else []
    budget = max_width - ellipsis_w
    result: list[tuple[str, str]] = []
    used = 0
    last_style = fragments[0][0]
    for style, text in fragments:
        last_style = style
        chunk: list[str] = []
        for char in text:
            char_w = calculate_display_width(char)
            if used + char_w > budget:
                if chunk:
                    result.append((style, "".join(chunk)))
                result.append((style, ellipsis))
                return result
            chunk.append(char)
            used += char_w
        if chunk:
            result.append((style, "".join(chunk)))
    result.append((last_style, ellipsis))
    return result


def _merge_chars(chars: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """把相邻同样式的字符合并回片段。"""

    merged: list[tuple[str, str]] = []
    for style, char in chars:
        if merged and merged[-1][0] == style:
            merged[-1] = (style, merged[-1][1] + char)
        else:
            merged.append((style, char))
    return merged


def _wrap_fragments(
    fragments: list[tuple[str, str]], max_width: int, *, word_wrap: bool = True
) -> list[list[tuple[str, str]]]:
    """按显示宽度折行带样式的片段，优先在空格处折行（CJK 按显示宽度计算）。"""

    lines: list[list[tuple[str, str]]] = []
    current: list[tuple[str, str]] = []
    used = 0
    for style, char in ((style, char) for style, text in fragments for char in text):
        char_width = calculate_display_width(char)
        while current and used + char_width > max_width:
            cut = len(current)
            while word_wrap and cut > 0 and current[cut - 1][1] != " ":
                cut -= 1
            if 0 < cut < len(current):
                lines.append(current[:cut - 1])
                current = current[cut:]
            else:
                lines.append(current)
                current = []
            used = sum(calculate_display_width(text) for _, text in current)
        current.append((style, char))
        used += char_width
    if current or not lines:
        lines.append(current)
    return [_merge_chars(line) for line in lines]


def _context_remaining(info: Mapping[str, Any] | None) -> tuple[int | None, bool]:
    """从上下文状态字典计算剩余百分比与自动压缩开关。"""

    if not info:
        return None, True
    auto_compact = bool(info.get("auto_compact", True))
    if (meter := info.get("footer_meter")) is not None:
        used, trigger = meter
        return (max(0, round(100 * (1 - used / trigger))) if trigger else 0), auto_compact
    if info.get("remaining_percent") is not None:
        return max(0, int(info["remaining_percent"])), auto_compact
    if "estimated_tokens" in info and "input_limit" in info:
        limit = (info.get("trigger_tokens")
                 if (auto_compact and info.get("trigger_tokens"))
                 else info["input_limit"])
        if limit and limit > 0:
            ratio = max(0.0, 1.0 - float(info["estimated_tokens"]) / float(limit))
            return int(round(ratio * 100)), auto_compact
    if info.get("utilization") is not None:
        ratio = max(0.0, 1.0 - float(info["utilization"]))
        return int(round(ratio * 100)), auto_compact
    return None, auto_compact


def _mode_label_fragments(permission_mode: str, hint: str = "") -> list[tuple[str, str]]:
    """权限模式标签与可独立收起的尾部操作提示（ui.md §4.3）。"""

    if permission_mode not in _MODE_LABELS:
        return [("class:inactive", DEFAULT_MODE_LABEL + hint)]
    style, label = _MODE_LABELS[permission_mode]
    fragments = [(style, label), ("class:inactive", "(shift+tab)")]
    if hint:
        fragments.append(("class:inactive", hint))
    return fragments


def format_footer_line(
    permission_mode: str = "default",
    *,
    context: Mapping[str, Any] | None = None,
    office_points: str | None = None,
    session_metrics: SessionMetrics | None = None,
    color: bool = False,
    notice: str | None = None,
    context_remaining_percent: int | None = None,
    auto_compact: bool = True,
    exit_prompt: str | None = None,
    width: int = 80,
    status_line_configured: bool = False,
    insert_mode: bool = False,
    busy: bool = False,
    shell_mode: bool = False,
    paste_collapsed: bool = False,
) -> list[tuple[str, str]]:
    """按 ui.md §4.3 构造输入框下方状态行：左侧提示/模式标签与右侧上下文提示。

    左侧一行缩进两格：常驻权限模式标签，临时提示（退出确认、shell 模式、
    折叠粘贴）整体替换这一行；运行中在标签后追加 ` · esc to interrupt`。
    """

    hint = " · esc to interrupt" if busy else ""
    if not busy and permission_mode not in _MODE_LABELS and not status_line_configured:
        hint = " · ? for shortcuts"

    mode_start: int | None = None
    left: list[tuple[str, str]] = [("", "  ")]
    if notice is not None:
        left = [("class:error", " ".join(notice.splitlines()))]
    elif exit_prompt:
        left.append(("class:inactive", exit_prompt))
    elif paste_collapsed:
        left.append(("class:inactive", PASTE_EXPAND_HINT))
    elif shell_mode:
        left.append(("class:bashborder", SHELL_MODE_HINT))
    else:
        if insert_mode:
            # vim 模式的 INSERT 字样固定在左侧最前（ui.md §5.7）
            left.extend([("class:subtle", VIM_INSERT_LABEL), ("", "  ")])
        mode_start = len(left)
        left.extend(_mode_label_fragments(permission_mode, hint))

    right: list[tuple[str, str]] = []
    if context_remaining_percent is not None and context_remaining_percent < 20:
        pct = max(0, int(context_remaining_percent))
        if auto_compact:
            warning = f"Context left until auto-compact: {pct}%"
        else:
            warning = f"Context low ({pct}% remaining) · Run /compact to compact & continue"
        right = [("class:warning", warning)]

    meter = footer_meter(context, office_points, metrics=session_metrics, width=width, color=color)
    if right and meter:
        right.append(("", "  "))
    right.extend(meter)
    available = width - row_width(right) - (2 if right else 0)
    if notice is not None and right:
        # 长错误提示只使用正常左栏空间，不挤动右侧统计。
        mode = _mode_label_fragments(permission_mode, hint)
        if available >= 2 + row_width(mode):
            left = _truncate_fragments(left, available)
    if mode_start is not None and row_width(left) > available:
        # 先收起分隔点和尾部提示；长警告仍放不下时，优先保留完整模式和右侧统计。
        if hint:
            left[mode_start:] = _mode_label_fragments(permission_mode)
        if len(right) > len(meter) and row_width(left) > available:
            right = meter
            available = width - row_width(right) - (2 if right else 0)
    if row_width(left) > available:
        # 完整模式仍放不下才使用短标。
        style, label = _MODE_LABELS.get(permission_mode, ("class:inactive", DEFAULT_MODE_LABEL))
        short = " ".join(label.split()[:2])
        short_width = calculate_display_width(short)
        if notice is not None:
            left = _truncate_fragments(left, max(short_width + 2, width - row_width(meter) - 1))
        elif not (exit_prompt or paste_collapsed or shell_mode):
            indent = [("", "  ")] if width >= short_width + 2 else []
            left = [*indent, (style, short)]
        left = _truncate_fragments(left, width)
        budget = width - row_width(left) - 1
        right = meter
        if row_width(meter) > budget:
            right = footer_meter(context, office_points, metrics=session_metrics, width=width,
                                 color=color, available=budget)
    if not right:
        return left
    return [*left, ("", " " * (width - row_width(left) - row_width(right))), *right]


def format_status_line(
    lines: Sequence[str], *, padding: int = 0, width: int = 80
) -> list[tuple[str, str]]:
    """按 ui.md §5.6 构造状态行片段：多行、ANSI 颜色与左侧缩进。"""

    if not lines:
        return []
    indent = ("", " " * min(padding, width))
    fragments: list[tuple[str, str]] = []
    # 整段解析后再按行拆分：跨行的颜色与终端一样延续到后续行。
    parsed_lines = split_lines(to_formatted_text(ANSI("\n".join(lines))))
    for index, line in enumerate(parsed_lines):
        parsed = [(style, text) for style, text, *_ in line if text]
        if index:
            fragments.append(("", "\n"))
        if parsed:
            fragments.extend(_truncate_fragments([indent, *parsed], width))
    return fragments


def format_shortcuts_panel(width: int) -> list[tuple[str, str]]:
    """按 ui.md §4.3 构造 `?` 快捷键面板：三列（`inactive` 色），条目超出列宽时在列内折行。"""

    gap = 2
    count = len(SHORTCUT_PANEL_COLUMNS)
    # 以非折行项决定自然列宽；单独较长的反斜杠提示在第二列内折行。
    widths = [max(map(calculate_display_width, column[:-1] if index == 1 else column))
              for index, column in enumerate(SHORTCUT_PANEL_COLUMNS)]
    available = max(count, width - gap * (count - 1))
    while sum(widths) > available:
        widest = widths.index(max(widths))
        widths[widest] -= 1
    cells: list[tuple[int, list[list[list[tuple[str, str]]]]]] = []
    for column_width, column in zip(widths, SHORTCUT_PANEL_COLUMNS):
        wrapped = [_wrap_fragments([("class:inactive", item)], column_width) for item in column]
        cells.append((column_width, wrapped))

    result: list[tuple[str, str]] = []
    for row in range(max(len(wrapped) for _, wrapped in cells)):
        # 同一行各列的折行行数取最大，缺项补空
        height = max((len(wrapped[row]) if row < len(wrapped) else 0) for _, wrapped in cells)
        for offset in range(height):
            if result:
                result.append(("", "\n"))
            for index, (column_width, wrapped) in enumerate(cells):
                cell = wrapped[row][offset] if row < len(wrapped) and offset < len(wrapped[row]) else []
                text = "".join(part for _, part in cell)
                if index:
                    result.append(("", " " * gap))
                result.append(("class:inactive", text))
                padding = column_width - calculate_display_width(text)
                if padding > 0 and index < count - 1:
                    result.append(("", " " * padding))
    return result


def format_queued_messages(messages: Iterable[str], width: int) -> list[tuple[str, str]]:
    """按 ui.md §4.2 构造输入框上方的排队消息：每条 `❯ <首行>`，末行给出立即发送的按键提示。

    全部为 `inactive` 色。
    """

    items = [visible_command(re.split(r"[\r\n]", str(msg), maxsplit=1)[0]) for msg in messages]
    if not items:
        return []
    result: list[tuple[str, str]] = []
    for text in items:
        result.append(("class:inactive", truncate_with_ellipsis(f"{PROMPT_SYMBOL}{text}", width)))
        result.append(("", "\n"))
    result.append(("class:inactive", truncate_with_ellipsis(QUEUED_HINT, width)))
    return result


def input_area_max_rows(rows: int) -> int:
    """输入区最多显示的行数（ui.md §3.1：展开后超过输入区高度时在输入区内滚动）。"""

    return max(1, min(INPUT_AREA_MAX_ROWS, rows // 2))


def _right_aligned(text: str, width: int) -> list[tuple[str, str]]:
    """输入框上方右对齐的提示行（`inactive` 色）。"""

    text = truncate_with_ellipsis(text, width)
    return [("", " " * max(0, width - calculate_display_width(text))), ("class:inactive", text)]


def _editor_name() -> str:
    """外部编辑器的显示名（ui.md §3.1 的 `ctrl+g to edit in <编辑器名>`）。"""

    try:
        name = Path(cli_editor.editor_command()[0]).name
    except ValueError:
        # 命令行无法拆分时按环境变量原文显示；Ctrl+G 会给出具体错误
        name = (os.environ.get("VISUAL") or os.environ.get("EDITOR") or "").strip()
    if name.lower().endswith(".exe"):
        name = name[:-4]
    return "Notepad" if name.lower() == "notepad" else name


class _PlaceholderProcessor(Processor):
    """输入为空时在提示符之后显示占位文字（ui.md §4.2）。"""

    def __init__(self, get_fragments: Callable[[], list[tuple[str, str]]]) -> None:
        self._get_fragments = get_fragments

    def apply_transformation(self, ti: TransformationInput) -> Transformation:
        if ti.lineno != 0 or ti.document.text:
            return Transformation(fragments=ti.fragments)
        return Transformation(fragments=[*ti.fragments, *self._get_fragments()])


def format_task_list(tasks: Iterable[Mapping[str, Any]], width: int) -> list[tuple[str, str]]:
    """按 ui.md §4.7 构造 Ctrl+T 任务列表面板（最多 5 项，超出末行 `… +N more`）。"""

    items = list(tasks)
    if not items:
        return []
    visible = items[:TASK_LIST_MAX_ITEMS]
    overflow = len(items) - len(visible)
    result: list[tuple[str, str]] = []
    for index, item in enumerate(visible):
        content = str(item.get("task") or item.get("content") or "").replace("\n", " ")
        status = str(item.get("status") or "pending").lower()
        if status == "completed":
            style, prefix = "class:inactive strike", "☒ "
        elif status == "in_progress":
            style, prefix = "class:text bold", "☐ "
        else:
            style, prefix = "class:text", "☐ "
        result.append((style, truncate_with_ellipsis(prefix + content, width)))
        if index < len(visible) - 1 or overflow > 0:
            result.append(("", "\n"))
    if overflow > 0:
        result.append(("class:inactive", truncate_with_ellipsis(f"… +{overflow} more", width)))
    return result


@dataclass(frozen=True)
class ModelSelection:
    """模型选择器结果：选中项、effort 与是否保存为用户默认。"""

    value: str
    effort: str | None = None
    save_default: bool = True


def _effort_index(choices: Sequence[tuple[str, str]], current: str | None) -> int | None:
    """优先使用请求层给出的焦点；仅传了档位列表的调用方按声明顺序取中间档。"""
    ids = [key for key, _ in choices]
    if current in ids:
        return ids.index(current)
    # 含 fast 的原生路由可能只有开关，没有真实档位，不能从别名反推可用等级。
    if "fast" not in ids:
        levels = [i for i, key in enumerate(ids) if key not in {"off", "default"}]
        if levels:
            return levels[len(levels) // 2]
        if "off" in ids:
            return ids.index("off")
    return ids.index("default") if "default" in ids else None


@dataclass
class PanelListView:
    """在子选择器前后复用列表焦点、筛选条件和滚动视口。"""

    selected: str | None = None
    offset: int = 0
    query: str = ""
    searching: bool = False
    rows: int = SELECTOR_MAX_ROWS

    def fit(self, count: int, selection: int, rows: int) -> None:
        self.rows = max(1, rows)
        first = max(self.offset, selection - self.rows + 1)
        self.offset = max(0, min(first, selection, count - self.rows))

    def follow(self, count: int, selection: int, direction: int) -> None:
        # 从移动方向相反的一端计数，到视口的四分之三后随焦点滚动。
        lower_edge = (3 * self.rows - 1) // 4
        upper_edge = self.rows - 1 - lower_edge
        if direction > 0:
            self.offset = max(self.offset, selection - lower_edge)
        else:
            self.offset = min(self.offset, selection - upper_edge)
        self.fit(count, selection, self.rows)


@dataclass(frozen=True)
class PanelTab:
    """标签面板的一页：标题、选项列表或只读文本行，以及可选的分组。"""

    title: str
    values: Sequence[tuple[str, str]] = ()
    lines: Sequence[str] = ()
    groups: Mapping[str, str] | None = None
    description: Sequence[str] = ()
    fit_text: bool = False
    load_lines: Callable[[], Awaitable[Sequence[str]]] | None = None
    list_view: PanelListView | None = None
    adjustable: frozenset[str] = frozenset()


def render_selector_lines(lines: list[list[tuple[str, str]]], *, width: int) -> list[tuple[str, str]]:
    """选择器与标签面板共用一条顶线，不加侧框或底线（ui.md §3.1）。"""

    result = [("class:suggestion", "▔" * width)]
    for line in lines:
        result.append(("", "\n"))
        result.extend(_truncate_fragments(line, width))
    return result


def _rate_fragments(
    rate: ModelRate | None, room: int, *, name_style: str = "", full_room: int = 0,
) -> list[tuple[str, str]]:
    """原价和现价成组显示。窄屏先省原价，再省整组，不截断数字或括号。"""
    if rate is None:
        return []
    sale = rate.discount
    if sale:
        sale_width = calculate_display_width(f" ({rate.regular} → {sale})")
        if sale_width <= room:
            original = [("class:model-original", rate.regular)]
            # SGR 9 不能独立设置线色和线宽。仅在整行放得下时用模型名同色粗线补强两端。
            if name_style and sale_width + 2 <= full_room:
                original = [(name_style, "╺"), *original, (name_style, "╸")]
            return [
                ("class:model-sale", " ("), *original,
                ("class:inactive", " → "), ("class:model-sale", sale + ")"),
            ]
    label = f" ({sale or rate.regular})"
    if calculate_display_width(label) > room:
        return []
    return [("class:model-sale" if sale else "class:model-rate", label)]


def _model_label(
    label: str, width: int, style: str, rate: ModelRate | None = None,
    *, accent_discounts: bool = False,
) -> list[tuple[str, str]]:
    """目录中正式名称居前，倍率不参与搜索或提交；内部 ID 次要显示。"""
    mark = f" {CURRENT_MARK}" if label.endswith(f" {CURRENT_MARK}") else ""
    bare = label.removesuffix(mark)
    name, sep, identifier = bare.rpartition(" - ")
    if not sep:
        name = bare
    room = width - calculate_display_width(mark)
    label_width = max(8 if sep else 0, calculate_display_width(bare))
    badge = _rate_fragments(
        rate, room - min(5, calculate_display_width(name)),
        name_style=style if accent_discounts else "", full_room=room - label_width,
    )
    room -= sum(calculate_display_width(text) for _, text in badge)
    if not sep or room < 8:
        short = name if badge else bare
        parts = [(style, "…" if room == 1 and calculate_display_width(short) > 1
                  else truncate_with_ellipsis(short, room)), *badge]
    else:
        budget = room - len(sep)
        name_room = max(budget // 2, budget - calculate_display_width(identifier))
        name = truncate_with_ellipsis(name, name_room)
        identifier = truncate_with_ellipsis(identifier, budget - calculate_display_width(name))
        parts = [(style, name), *badge, ("class:inactive", sep + identifier)]
    if mark:
        parts.append(("class:success", mark))
    return parts


def _model_rows(
    visible: Sequence[tuple[str, str]], selection: int, width: int, height: int,
    lines: list[list[tuple[str, str]]], option_rows: dict[int, int] | None,
    model_rates: Mapping[str, ModelRate] | None, *, accent_discounts: bool,
) -> None:
    """模型一行一个。滑块长度与可见比例一致，首尾分别贴齐轨道两端。"""
    total = len(visible)
    height = min(total, max(1, height))
    selection = min(total - 1, max(0, selection))
    offset = min(total - height, max(0, selection - height // 2))
    scroll = total > height and width >= 8
    thumb = max(1, min(height - 1, round(height * height / total)))
    top = round((height - thumb) * offset / (total - height)) if scroll else 0
    for pos, (key, label) in enumerate(visible[offset:offset + height]):
        index = offset + pos
        active = index == selection
        style = "class:suggestion" if active else "class:text"
        prefix = ("❯ " if active else "  ") + f"{index + 1}. "
        line = [("[SetCursorPosition]", "")] if active else []
        line.append((style, prefix))
        rate = model_rates.get(key) if model_rates else None
        line.extend(_model_label(
            label, width - len(prefix) - (2 if scroll else 0), style, rate, accent_discounts=accent_discounts,
        ))
        if scroll:
            used = sum(calculate_display_width(text) for _, text in line)
            line.append(("", " " * (width - used - 1)))
            line.append(("class:suggestion", "┃") if top <= pos < top + thumb else ("class:subtle", "│"))
        if option_rows is not None:
            option_rows[len(lines) + 1] = index
        lines.append(line)


def _inline_option_label(label: str, width: int) -> str:
    """优先保留两边箭头与当前值，过窄时缩短名称。"""
    name, _, value = label.partition("  ")
    if width < 8 or not value:
        return truncate_with_ellipsis(label, width)
    value = truncate_with_ellipsis(value, width - 7)
    room = width - 6 - calculate_display_width(value)
    return f"{truncate_with_ellipsis(name, room)}  ◂ {value} ▸"


def format_selector_fragments(
    title: str,
    visible: list[tuple[str, str]],
    *,
    selection: int = 0,
    query: str = "",
    width: int = 80,
    border_style: str = "class:promptborder",
    numbered: bool = True,
    effort_options: list[str] | None = None,
    effort_index: int | None = 0,
    effort_frame: int | None = None,
    model_height: int | None = None,
    model_rates: Mapping[str, ModelRate] | None = None,
    accent_discounts: bool = False,
    max_rows: int = SELECTOR_MAX_ROWS,
    groups: Mapping[str, str] | None = None,
    footer: str | None = None,
    tabs: Sequence[tuple[str, bool]] | None = None,
    text_lines: Sequence[str] | None = None,
    scroll: int = 0,
    description: Sequence[str] = (),
    option_rows: dict[int, int] | None = None,
    searching: bool = False,
    list_view: PanelListView | None = None,
    list_height: int | None = None,
    adjustable: frozenset[str] = frozenset(),
) -> list[tuple[str, str]]:
    """按 ui.md §3.1 构造输入框位置的选择器与标签面板片段。"""

    inner_width = max(1, width)
    if option_rows is not None:
        option_rows.clear()
    lines: list[list[tuple[str, str]]] = [[("class:text bold", title)]]
    if tabs:
        tab_fragments: list[tuple[str, str]] = []
        for index, (name, current) in enumerate(tabs):
            if index:
                tab_fragments.append(("", "  "))
            style = "class:selector-tab.current" if current else "class:inactive"
            tab_fragments.append((style, name))
        lines.extend(_wrap_fragments(tab_fragments, inner_width))
    for line in description:
        lines.extend(_wrap_fragments([("class:inactive", line)], inner_width))
    if query or searching:
        lines.append([("class:inactive", f"Filter: {query}")])
    if effort_options:
        lines.extend(effort_track(
            effort_options, selection=effort_index, width=inner_width, frame=effort_frame,
        ))
        # 预留顶线、空行和至少一个模型行。
        if model_height is None or model_height >= len(lines) + 3:
            lines.append([])
    footer_lines = _wrap_fragments([("class:inactive", footer)], inner_width) if footer else []

    if list_view is not None and list_height is not None:
        # 顶线之外至少留出一条选项；极小终端优先保证焦点行可见。
        body = max(1, list_height - 1)
        lines = lines[:body - 1]
        remaining = body - len(lines)
        footer_lines = footer_lines[:remaining - 1]
        max_rows = min(max_rows, remaining - len(footer_lines))

    if text_lines is not None:
        start = min(max(0, scroll), max(0, len(text_lines) - max_rows))
        for line in text_lines[start:start + max_rows]:
            lines.append([("class:text", line)])
    elif not visible:
        lines.append([("class:inactive", "No matching options")])
    elif model_height is not None:
        # 顶线一行；标题、筛选、轨道与折行后的提示均占用实际屏幕行。
        remaining = model_height - 1 - len(lines)
        footer_lines = footer_lines[:max(0, remaining - 1)]
        _model_rows(
            visible, selection, inner_width, remaining - len(footer_lines), lines, option_rows, model_rates,
            accent_discounts=accent_discounts,
        )
    else:
        total = len(visible)
        clamped = min(max(0, selection), total - 1)
        if list_view is None:
            offset = max(0, min(clamped - max_rows + 1, total - max_rows))
        else:
            list_view.fit(total, clamped, max_rows)
            offset = list_view.offset
        window = visible[offset:offset + max_rows]
        for pos, (item_id, label) in enumerate(window):
            item_index = offset + pos
            if groups:
                group = groups.get(item_id)
                previous = groups.get(visible[item_index - 1][0]) if item_index else None
                if group and group != previous:
                    lines.append([("class:inactive", group)])
            num_prefix = f"{item_index + 1}. " if numbered else ""
            current = item_index == clamped
            prefix = ("❯ " if current else "  ") + num_prefix
            style = "class:suggestion" if current else "class:text"
            if list_view is None:
                parts = _wrap_fragments([(style, label)], max(1, width - len(prefix)))
            else:
                room = max(0, width - len(prefix))
                content = _inline_option_label(label, room) if item_id in adjustable else truncate_with_ellipsis(label, room)
                parts = [[(style, content)]]
            for row, part in enumerate(parts):
                if option_rows is not None:
                    # 顶线占一行；每条选项折出的各行均指向同一项。
                    option_rows[len(lines) + 1] = item_index
                line = [(style, (prefix if not row else " " * len(prefix)) + "".join(t for _, t in part))]
                if not row and current:
                    line.insert(0, ("[SetCursorPosition]", ""))
                lines.append(line)

    lines.extend(footer_lines)
    return render_selector_lines(lines, width=inner_width)


# 选择器当前项的标记：只用于显示，不计入筛选匹配文本
CURRENT_MARK = "✔"


def _description_lines(description: Sequence[str]) -> list[str]:
    """说明行按行给出；字符串（cli_trust 传入带换行的文本）按行拆分。"""

    return description.splitlines() if isinstance(description, str) else list(description)


def _filter_text(label: str) -> str:
    """去掉当前项标记后的标签，作为筛选匹配文本。"""

    return label.replace(f" {CURRENT_MARK}", "").replace(CURRENT_MARK, "")


def format_effort_fragments(
    title: str,
    values: Sequence[tuple[str, str]],
    *,
    selection: int | None = 0,
    current: str | None = None,
    width: int = 80,
    border_style: str = "class:promptborder",
    frame: int | None = None,
    targets: dict[tuple[int, int], int] | None = None,
) -> list[tuple[str, str]]:
    """使用与模型选择器相同的轨道，另标出会话当前值。"""

    inner_width = max(1, width)
    current_index = next((i for i, (value, _) in enumerate(values) if value == current), None)
    lines = [
        [("class:text bold", title)],
        *effort_track(
            [label for _, label in values], selection=selection, width=inner_width,
            current=current_index, frame=frame, targets=targets,
        ),
        [],
        *_wrap_fragments([("class:inactive", EFFORT_KEY_HINT)], inner_width),
    ]
    return render_selector_lines(lines, width=inner_width)


def format_autocompact_fragments(
    *, model: str, options: Mapping[str, Any], selection: int, width: int, rows: int,
) -> list[tuple[str, str]]:
    """压缩窗口面板：与上方会话区共屏，缩小时优先显示档位和按键。"""
    from box_agent.cli_panels import token_label

    accent = "class:suggestion bold"
    dim = "class:inactive"
    bold = "class:text bold"
    indent = "  " if width >= 12 else ""
    room = max(1, width - len(indent))
    labels = ["auto", *(token_label(value, exact=True) for value in options["choices"])]
    current = token_label(options["window"], exact=True)
    source = "from settings" if options["custom"] else "auto"
    selected = labels[selection] + " tokens" if selection else (
        "auto (" + token_label(options["default"], exact=True) + ")"
    )

    # 轨道和标签使用相同的栏宽；不足一屏时仅平移可见范围，所有档位仍可达。
    cell = max(map(len, labels))
    span = min(len(labels), max(1, (room + 2) // (cell + 2)))
    start = min(max(0, selection - span // 2), len(labels) - span)
    last = labels[start + span - 1].center(cell)
    track = min(room, (span - 1) * (cell + 2) + len(last.rstrip()))
    pointer = min(track - 1, (selection - start) * (cell + 2) + (cell - 1) // 2)
    ticks: list[tuple[str, str]] = []
    for index in range(start, start + span):
        if index > start:
            ticks.append(("", "  "))
        caption = last.rstrip() if index == start + span - 1 else labels[index].center(cell)
        ticks.append((accent if index == selection else dim, caption))
    scale = [
        [("class:text", "Window: "), (accent, selected)],
        [(dim, "─" * pointer), ("[SetCursorPosition]", ""), (bold, "▲"), (dim, "─" * (track - pointer - 1))],
        ticks,
    ]
    title = [(bold, "Auto-compact window")]
    summary = [(dim, f"Current setting for {model}: {current} tokens ({source})")]
    hint = [(dim, "←/→ to adjust · enter to apply · esc to cancel")]
    explanation = [
        [("class:text", "Auto-compact runs as the context nears this size, or your model's maximum context window "
                        "if that is smaller.")],
        [],
        [("class:text", "The auto setting picks a window tuned for your model and is "),
         (bold, "strongly recommended"), ("class:text", " for the best cost and performance.")],
        [("class:text", "You can override it below.")],
    ]
    lines = [part for line in [title, summary, [], *explanation, []]
             for part in _wrap_fragments(line, room)]
    # 含定位标记的轨道必须按显示宽度原样输出。
    lines += [*scale, [], *_wrap_fragments(hint, room)]
    if len(lines) + 3 > rows:
        lines = [title, summary, [], *scale, [], *_wrap_fragments(hint, room)]
        if len(lines) + 3 > rows:
            lines = [*scale, [(dim, "←/→ · enter · esc")]]
    result = [("class:text", "▔" * width)]
    for line in lines:
        result.append(("", "\n" + (indent if line else "")))
        result.extend(_truncate_fragments(line, room))
    return result


async def apply_plan_approval_choice(choice: str | None, controller: Any) -> Any:
    """按 ui.md §4.7 把计划批准三选项映射到控制器调用（/approve、/deny、权限模式）。"""

    if choice == "approve_auto":
        await controller.apply_setting("permission_mode", "acceptEdits")
        return await controller.dispatch("/approve")
    if choice == "approve_manual":
        await controller.apply_setting("permission_mode", "default")
        return await controller.dispatch("/approve")
    return await controller.dispatch("/deny")


class LegacyCommandInput:
    """Command selectors using the legacy host's existing prompt owner."""

    input_mode = "legacy"

    def __init__(self, session: PromptSession) -> None:
        self.session = session
        self._draft = ""

    async def read(self, prompt):
        draft, self._draft = self._draft, ""
        try:
            return await self.session.prompt_async(
                prompt, default=draft, multiline=False, enable_history_search=False,
                complete_while_typing=False,
            )
        except asyncio.CancelledError:
            self._draft = self.session.default_buffer.text
            raise

    def take_draft(self) -> str:
        draft, self._draft = self._draft, ""
        return draft

    def restore_draft(self, draft: str) -> None:
        self._draft = draft

    async def choose(self, title, values, current=None, description=(), *, hint=None):
        if not values:
            return None
        print(title)
        for value, label in values:
            print(f"  {value}: {label}")
        selected = (await self.session.prompt_async("Selection (blank to cancel): ")).strip()
        if not selected:
            return None
        if selected not in {value for value, _ in values}:
            raise ValueError(f"Unknown selection: {selected}")
        return selected

    async def choose_model(self, title, values, *, current=None, effort_options=None, current_effort=None,
                           model_rates=None):
        if model_rates:
            values = [(key, "".join(text for _, text in _model_label(label, sys.maxsize, "", model_rates.get(key))))
                      for key, label in values]
        selected = await self.choose(title, values, current)
        if isinstance(current_effort, Mapping):
            current_effort = current_effort.get(selected)
        return ModelSelection(selected, current_effort, False) if selected is not None else None

    @asynccontextmanager
    async def pause(self):
        yield

    def set_theme(self, theme: str) -> None:
        self.session.style = cli_theme.resolve_theme(theme).style()


class TerminalInput:
    """One prompt owns stdin; legacy approval prompts temporarily borrow it."""

    input_mode = "modern"

    def __init__(self, *, workspace: Path, history_path: Path,
                 commands: dict[str, str], choices=None, status=None,
                 toggle_details=None, theme: str = "auto", input=None, output=None,
                 display: TerminalDisplay | None = None,
                 permission_mode: Callable[[], str] | None = None,
                 set_permission_mode: Callable[[str], Any] | None = None,
                 cycle_permission_mode: Callable[[], Any] | None = None,
                 context_info: Callable[[], Mapping[str, Any] | None] | None = None,
                 queued_messages: Callable[[], Iterable[str]] | None = None,
                 pop_queued_message: Callable[[], str | None] | None = None,
                 tasks_provider: Callable[[], Iterable[Mapping[str, Any]]] | None = None,
                 todo_panel_formatter: Callable[[list[Mapping[str, Any]]], list[str]],
                 indicator: Callable[[], list[tuple[str, str]]] | None = None,
                 on_shell_command: Callable[[str], Any] | None = None,
                 request_background: Callable[[], bool] | None = None,
                 status_line: Callable[[], list[str] | None] | None = None,
                 status_line_padding: int = 0) -> None:
        history_path.parent.mkdir(parents=True, exist_ok=True)
        self._ready = asyncio.Event()
        self._ready.set()
        self._pause_depth = 0
        self._prompt_task: asyncio.Task | None = None
        self._draft = ""
        self._history_draft_cursor: tuple[int, int] | None = None
        self._busy = False
        self._shell_mode = False
        self._last_interrupt = 0.0
        self._last_ctrl_c = 0.0
        self._last_ctrl_d = 0.0
        self._last_escape = 0.0
        self._exit_prompt: str | None = None
        self._exit_prompt_deadline = 0.0
        self._exit_prompt_timer: asyncio.TimerHandle | None = None
        self._show_shortcuts = False
        self._show_tasks = False
        self._paste_counter = 0
        self._pasted_chunks: dict[str, str] = {}
        # 最近一次折叠粘贴的占位：紧接着再次粘贴同一内容时展开为全文（ui.md §3.1）
        self._last_paste_key: str | None = None
        # Ctrl+S 暂存的草稿，以及提交后待放回输入框的标记（ui.md §3.1）
        self._stash: cli_clipboard.PastedText | None = None
        self._stash_submitted = False
        # 上一回合因请求错误结束时的重发占位（ui.md §4.2）
        self._resend_hint = False
        self.display = display or TerminalDisplay("default")
        self._copied: str | None = None
        self._copy_timer: asyncio.TimerHandle | None = None
        # 上边框最近一次渲染的隐藏行数，用于滚动状态变化时补排一帧
        self._border_hidden = 0
        self.pasted_images = cli_clipboard.PastedImages()
        self.on_activity: Callable[[], None] | None = None
        self.on_permission_dialog: Callable[[], None] | None = None
        self.last_panel_key: str | None = None
        self._notice: str | None = None
        self._has_custom_status = status is not None
        self._status = status or (lambda: "")
        self._toggle_details = toggle_details or (lambda: None)
        self._permission_mode = permission_mode
        self._set_permission_mode = set_permission_mode
        self._cycle_permission_mode = cycle_permission_mode
        self._context_info = context_info
        self._office_points: Callable[[], str | None] | None = None
        self._session_metrics: Callable[[], SessionMetrics] | None = None
        self._queued_messages = queued_messages
        self._pop_queued_message = pop_queued_message
        self._tasks_provider = tasks_provider
        self._todo_panel_formatter = todo_panel_formatter
        self._indicator = indicator
        self._on_shell_command = on_shell_command
        self._request_background = request_background
        self._status_line = status_line
        self._status_line_padding = status_line_padding
        self._theme = (
            theme
            if isinstance(theme, cli_theme.Theme)
            else cli_theme.resolve_theme(theme, stream=output)
        )
        completer = TerminalCompleter(workspace, commands, choices)
        self._menu = completer.menu
        self._file_menu = FileMenu(workspace)
        self._chat_history = FileHistory(str(history_path))
        self._shell_history = FileHistory(str(history_path.with_name(f"{history_path.name}.shell")))
        self._bindings = self._key_bindings()
        self.session = PromptSession(
            history=self._chat_history,
            completer=_SlashAwareCompleter(
                completer,
                self._menu,
                self._file_menu,
                shell_mode=lambda: self._shell_mode,
            ),
            complete_while_typing=False, key_bindings=self._bindings,
            style=self._theme.style(), input=input, output=output,
        )
        self.session.default_buffer.on_text_changed += self._on_text_changed
        self.session.default_buffer.on_cursor_position_changed += self._on_cursor_position_changed
        self._history_search = HistorySearch(
            buffer=self.session.default_buffer,
            search_buffer=self.session.search_buffer,
        )
        self._history_search.bind(self._bindings, submit=self._submit, refresh=self._refresh_menus)
        self._install_menus()
        self._track_activity(self.session.app)
        self.display.bind(self.session.app, self._copy_selection)

    def configure_host(
        self,
        *,
        unavailable_commands: Callable[[bool], set[str]] | None = None,
        permission_mode: Callable[[], str] | None = None,
        set_permission_mode: Callable[[str], Any] | None = None,
        cycle_permission_mode: Callable[[], Any] | None = None,
        context_info: Callable[[], Mapping[str, Any] | None] | None = None,
        office_points: Callable[[], str | None] | None = None,
        session_metrics: Callable[[], SessionMetrics] | None = None,
        queued_messages: Callable[[], Iterable[str]] | None = None,
        pop_queued_message: Callable[[], str | None] | None = None,
        tasks_provider: Callable[[], Iterable[Mapping[str, Any]]] | None = None,
        todo_panel_formatter: Callable[[list[Mapping[str, Any]]], list[str]] | None = None,
        indicator: Callable[[], list[tuple[str, str]]] | None = None,
        on_shell_command: Callable[[str], Any] | None = None,
        request_background: Callable[[], bool] | None = None,
        status_line: Callable[[], list[str] | None] | None = None,
        status_line_padding: int = 0,
    ) -> None:
        """接线终端宿主服务与渲染器数据源；只覆盖显式传入的回调。"""

        if unavailable_commands is not None:
            self._menu.unavailable = unavailable_commands
        if permission_mode is not None:
            self._permission_mode = permission_mode
        if set_permission_mode is not None:
            self._set_permission_mode = set_permission_mode
        if cycle_permission_mode is not None:
            self._cycle_permission_mode = cycle_permission_mode
        if context_info is not None:
            self._context_info = context_info
        if office_points is not None:
            self._office_points = office_points
        if session_metrics is not None:
            self._session_metrics = session_metrics
        if queued_messages is not None:
            self._queued_messages = queued_messages
        if pop_queued_message is not None:
            self._pop_queued_message = pop_queued_message
        if tasks_provider is not None:
            self._tasks_provider = tasks_provider
        if todo_panel_formatter is not None:
            self._todo_panel_formatter = todo_panel_formatter
        if indicator is not None:
            self._indicator = indicator
        if on_shell_command is not None:
            self._on_shell_command = on_shell_command
        if request_background is not None:
            self._request_background = request_background
        if status_line is not None:
            self._status_line = status_line
            self._status_line_padding = status_line_padding

    def columns(self) -> int:
        """当前终端列宽。"""

        return max(1, self.session.output.get_size().columns)

    @staticmethod
    def _style(theme: str, output=None):
        return cli_theme.resolve_theme(theme, stream=output).style()

    def set_theme(self, theme: str | cli_theme.Theme) -> None:
        self._theme = (
            theme
            if isinstance(theme, cli_theme.Theme)
            else cli_theme.resolve_theme(theme, stream=self.session.output)
        )
        self.session.style = self._theme.style()

    def set_editor_mode(self, mode: str) -> None:
        """切换输入模式（ui.md §5.7）：`normal` 用默认键位，`vim` 用 vi 键位，立即生效。"""

        if mode not in {"normal", "vim"}:
            raise ValueError(f"Unknown editor mode: {mode}")
        self.session.editing_mode = EditingMode.VI if mode == "vim" else EditingMode.EMACS
        # 新模式从 INSERT 开始；输入框按 vi 键位处理后续按键
        self.session.app.vi_state.input_mode = InputMode.INSERT
        self.session.app.invalidate()

    def write_sequence(self, text: str) -> None:
        """把一段控制序列写到终端并刷新；输出不是交互终端时不写。"""

        stream = self.session.output.stdout
        if stream is None or not stream.isatty():
            return
        self.session.output.write_raw(text)
        self.session.output.flush()
        self.session.app.invalidate()

    def _note_activity(self, _sender) -> None:
        """用户每次按键调用一次 on_activity（供通知判定是否离开）。"""

        if self.on_activity is not None:
            self.on_activity()

    def _track_activity(self, app: Application) -> Application:
        """让应用的每次按键都记为用户活动。"""

        app.key_processor.before_key_press += self._note_activity
        prepare_dialog(app)
        return app

    def _bind_input_copy(self, control: BufferControl) -> None:
        """只接管输入框内有选区的右键，其他定位、拖选仍由 prompt_toolkit 处理。"""
        original = control.mouse_handler
        copying = False

        def mouse_handler(mouse_event: MouseEvent) -> NotImplementedOrNone:
            nonlocal copying
            event = mouse_event.event_type
            if event is MouseEventType.MOUSE_DOWN:
                copying = False
                if (mouse_event.button is MouseButton.RIGHT
                        and get_app().layout.current_control is control):
                    # 默认按下会清空选区。只从不可变的 Document 取文本，不修改 Buffer。
                    _, data = control.buffer.document.cut_selection()
                    if data.text:
                        copying = True
                        self._copy_selection(data.text)
                        return None
            elif copying and event in (MouseEventType.MOUSE_MOVE, MouseEventType.MOUSE_UP):
                # 部分终端松开时不报告按键；不能让这次松开被当成双击选词。
                if event is MouseEventType.MOUSE_UP:
                    copying = False
                return None
            return original(mouse_event)

        control.mouse_handler = mouse_handler

    def _copy_selection(self, text: str) -> None:
        """异步复制选中文字到剪贴板，只在成功时显示字符数。"""
        from box_agent.terminal_utilities import copy_text

        def clear() -> None:
            self._copied = None
            self._copy_timer = None
            self.session.app.invalidate()

        async def copy() -> None:
            try:
                result = await copy_text(text)
            except RuntimeError as exc:
                self._set_notice(str(exc))
            else:
                self._copied = f"Copied {result['characters']} characters"
                if self._copy_timer is not None:
                    self._copy_timer.cancel()
                self._copy_timer = asyncio.get_running_loop().call_later(2, clear)
            self.session.app.invalidate()

        get_app().create_background_task(copy())

    def _vim_insert(self) -> bool:
        """vim 模式下是否处于 INSERT。"""

        return (self.session.editing_mode == EditingMode.VI
                and self.session.app.vi_state.input_mode == InputMode.INSERT)

    def _set_notice(self, message: str) -> None:
        """在底部提示行显示一行提示；下一次按键或输入时清除。"""

        self._notice = message

    async def _edit_in_editor(self, buffer, app: Application) -> None:
        """Ctrl+G / Ctrl+X Ctrl+E：挂起终端，在外部编辑器中编辑当前输入，不提交。"""

        try:
            async with in_terminal():
                with suspend_screen():
                    edited = await cli_editor.edit_text(buffer.text)
        except cli_editor.EditorError as error:
            self._set_notice(str(error))
        else:
            buffer.text = edited
            buffer.cursor_position = len(edited)
        app.invalidate()

    async def _paste_clipboard_image(self, buffer, app: Application) -> None:
        """Alt+V / Ctrl+V：读取剪贴板图片，在光标处插入占位。"""

        try:
            image = await asyncio.to_thread(cli_clipboard.read_clipboard_image)
        except cli_clipboard.ClipboardUnavailable as error:
            self._set_notice(str(error))
        else:
            if image is None:
                self._set_notice(NO_IMAGE_MESSAGE)
            else:
                buffer.insert_text(self.pasted_images.add(image))
        app.invalidate()

    @property
    def shell_mode(self) -> bool:
        """当前是否处于 shell 模式（`!`）。"""

        return self._shell_mode

    def _set_shell_mode(self, enabled: bool) -> None:
        """切换普通模式与 shell 模式，并同步切换对应的输入历史。"""

        if self._shell_mode == enabled:
            return
        self._shell_mode = enabled
        target = self._shell_history if enabled else self._chat_history
        self.session.history = target
        buffer = self.session.default_buffer
        buffer.history = target
        self._history_draft_cursor = None
        buffer.reset(document=buffer.document)
        if self.session.app.is_running:
            buffer.load_history_if_not_yet_loaded()

    def _border_style(self) -> str:
        return "class:bashborder" if self._shell_mode else "class:promptborder"

    def _prompt_fragments(self) -> list[tuple[str, str]]:
        if self._shell_mode:
            return [("class:bashborder", SHELL_PROMPT_SYMBOL)]
        return [("class:text", PROMPT_SYMBOL)]

    def _input_height(self) -> Dimension:
        """输入区高度：按内容行数伸展，上限为终端行数的一半与 INPUT_AREA_MAX_ROWS 中的小者。"""

        return Dimension(min=1, max=input_area_max_rows(self.session.output.get_size().rows))

    def _hidden_rows(self) -> int:
        """输入区上方被滚动隐藏的行数（ui.md §3.1 的 `↑ N more`）。"""

        window = self._buffer_window
        info = window.render_info
        if info is None:
            return 0
        hidden = window.vertical_scroll_2
        for lineno in range(info.vertical_scroll):
            hidden += info.get_height_for_line(lineno)
        return hidden

    def _top_border_fragments(self) -> list[tuple[str, str]]:
        width = self.columns()
        if width < 1:
            return []
        style = self._border_style()
        hidden = self._hidden_rows()
        if hidden != self._border_hidden:
            # 上边框先于输入区渲染，滚动状态变化后再排一帧，让 `↑ N more` 与可见行一致
            self._border_hidden = hidden
            self.session.app.invalidate()
        if hidden <= 0:
            return [(style, "─" * width)]
        label = HIDDEN_ROWS_LABEL.format(count=hidden)
        prefix = "─── "
        if calculate_display_width(prefix) + calculate_display_width(label) + 1 > width:
            return [(style, "─" * width)]
        return [(style, prefix), ("class:text", label),
                (style, " " + "─" * (width - calculate_display_width(prefix)
                                     - calculate_display_width(label) - 1))]

    def _bottom_border_fragments(self) -> list[tuple[str, str]]:
        width = self.columns()
        if width < 1:
            return []
        return [(self._border_style(), "─" * width)]

    def _placeholder_fragments(self) -> list[tuple[str, str]]:
        """输入为空时的占位文字（ui.md §4.2 仅有的两种）。"""

        if self.session.default_buffer.text:
            return []
        if self._queued_items():
            return [("class:text", QUEUED_PLACEHOLDER)]
        if self._resend_hint:
            return [("class:inactive", RESEND_PLACEHOLDER)]
        return []

    def _editor_hint_fragments(self) -> list[tuple[str, str]]:
        """输入区滚动时输入框上方右对齐的编辑器提示（ui.md §3.1）。"""

        if self._hidden_rows() <= 0:
            return []
        return _right_aligned(EDITOR_HINT.format(editor=_editor_name()), self.columns())

    def _stash_fragments(self) -> list[tuple[str, str]]:
        """Ctrl+S 暂存后输入框上方右对齐的提示（ui.md §3.1）。"""

        if self._stash is None:
            return []
        return _right_aligned(DRAFT_STASHED_HINT, self.columns())

    def _queued_items(self) -> list[str]:
        if self._queued_messages is None:
            return []
        return list(self._queued_messages())

    def _queued_fragments(self) -> list[tuple[str, str]]:
        return format_queued_messages(self._queued_items(), self.columns())

    def _tasks_fragments(self) -> list[tuple[str, str]]:
        if not self._show_tasks or self._tasks_provider is None:
            return []
        items = list(self._tasks_provider())
        if not items:
            return []
        lines = self._todo_panel_formatter(items)
        if not lines:
            return []
        width = self.columns()
        fragments: list[tuple[str, str]] = []
        for index, line in enumerate(lines):
            parsed = [(style, text) for style, text, *_ in to_formatted_text(ANSI(line))]
            fragments.extend(_truncate_fragments(parsed, width))
            if index < len(lines) - 1:
                fragments.append(("", "\n"))
        return fragments

    def _indicator_fragments(self) -> list[tuple[str, str]]:
        if self._indicator is None:
            return []
        return list(self._indicator())

    def _status_line_fragments(self) -> list[tuple[str, str]]:
        if self._status_line is None:
            return []
        lines = self._status_line()
        if not lines:
            return []
        return format_status_line(
            lines, padding=self._status_line_padding, width=self.columns()
        )

    def _shortcuts_fragments(self) -> list[tuple[str, str]]:
        if not self._show_shortcuts:
            return []
        return format_shortcuts_panel(self.columns())

    def _active_exit_prompt(self) -> str | None:
        if self._exit_prompt is None:
            return None
        if monotonic() > self._exit_prompt_deadline:
            self._exit_prompt = None
            self._exit_prompt_deadline = 0.0
            return None
        return self._exit_prompt

    def _footer_fragments(self) -> list[tuple[str, str]]:
        width = self.columns()
        exit_prompt = self._active_exit_prompt()
        insert = [("class:subtle", VIM_INSERT_LABEL), ("", "  ")] if self._vim_insert() else []
        if self._notice is not None and self._context_info is None and self._office_points is None:
            return _truncate_fragments([("class:error", " ".join(self._notice.splitlines()))], width)
        if self._permission_mode is None and self._context_info is None:
            raw = self._status()
            if exit_prompt:
                right = []
                if isinstance(raw, list):
                    right = [(style, text) for style, text in raw if style == "class:warning"]
                if right:
                    left = [("class:subtle", exit_prompt)]
                    left_w = calculate_display_width(exit_prompt)
                    right_w = sum(calculate_display_width(text) for _, text in right)
                    if left_w + 2 + right_w <= width:
                        return [*left, ("", " " * (width - left_w - right_w)), *right]
                    return _truncate_fragments(left, width)
                return _truncate_fragments([("class:subtle", exit_prompt)], width)
            if isinstance(raw, list) and raw:
                return [*insert, *raw]
            if isinstance(raw, str) and raw:
                return [*insert, ("class:subtle", raw)]
        mode = self._permission_mode() if self._permission_mode is not None else "default"
        info = self._context_info() if self._context_info is not None else None
        remaining, auto_compact = _context_remaining(info)
        return format_footer_line(
            mode,
            context=info,
            office_points=self._office_points() if self._office_points else None,
            session_metrics=self._session_metrics() if self._session_metrics else None,
            color=self._theme.enabled,
            notice=self._notice,
            context_remaining_percent=remaining,
            auto_compact=auto_compact,
            exit_prompt=exit_prompt,
            width=width,
            status_line_configured=self._status_line is not None,
            insert_mode=self._vim_insert(),
            busy=self._busy,
            shell_mode=self._shell_mode,
            paste_collapsed=self._has_collapsed_paste(),
        )

    def _install_menus(self) -> None:
        """按 ui.md §4.2、§4.3 装配输入框上方区域、上下横线与下方区域。"""

        self._reserved_menu_space = self.session.reserve_space_for_menu
        self.session.reserve_space_for_menu = 0

        queued_container = ConditionalContainer(
            Window(FormattedTextControl(self._queued_fragments), dont_extend_height=True, wrap_lines=False),
            filter=Condition(lambda: bool(self._queued_fragments())),
        )
        tasks_container = ConditionalContainer(
            Window(FormattedTextControl(self._tasks_fragments), dont_extend_height=True, wrap_lines=False),
            filter=Condition(lambda: self._show_tasks and bool(self._tasks_fragments())),
        )
        indicator_container = ConditionalContainer(
            Window(FormattedTextControl(self._indicator_fragments), dont_extend_height=True, wrap_lines=False),
            filter=Condition(lambda: bool(self._indicator_fragments())),
        )
        copied_container = ConditionalContainer(
            Window(FormattedTextControl(lambda: _right_aligned(self._copied or "", self.columns())),
                   height=1, wrap_lines=False),
            filter=Condition(lambda: self._copied is not None),
        )
        editor_hint_container = ConditionalContainer(
            Window(FormattedTextControl(self._editor_hint_fragments), dont_extend_height=True, wrap_lines=False),
            filter=Condition(lambda: bool(self._editor_hint_fragments())),
        )
        stash_container = ConditionalContainer(
            Window(FormattedTextControl(self._stash_fragments), dont_extend_height=True, wrap_lines=False),
            filter=Condition(lambda: self._stash is not None),
        )

        children = self.session.layout.container.get_children()
        # 搜索提示行由本模块渲染，隐藏 prompt_toolkit 自带的搜索工具栏
        def search_toolbar_parent(container):
            for child in container.get_children():
                if (isinstance(child, Window)
                        and isinstance(child.content, SearchBufferControl)
                        and child.content.buffer is self.session.search_buffer):
                    return container
                parent = search_toolbar_parent(child)
                if parent is not None:
                    return parent
            return None

        search_toolbar_parent(self.session.layout.container).filter = Condition(lambda: False)
        main_input = children[0]
        top_border = Window(FormattedTextControl(self._top_border_fragments), height=1, dont_extend_height=True)
        bottom_border = Window(FormattedTextControl(self._bottom_border_fragments), height=1, dont_extend_height=True)
        framed_input = HSplit([
            top_border,
            main_input,
            bottom_border,
        ])

        history_search_container = ConditionalContainer(
            Window(FormattedTextControl(self._history_search_fragments), dont_extend_height=True, wrap_lines=False),
            filter=Condition(lambda: bool(self._history_search_fragments())),
        )
        menu_window = Window(
            ClickControl(self._menu_fragments, self._click_menu),
            height=Dimension(min=0, max=max(SLASH_MENU_MAX_ROWS, FILE_MENU_MAX_ROWS)),
            dont_extend_height=True,
            wrap_lines=False,
        )
        menu_container = ConditionalContainer(
            menu_window,
            filter=Condition(lambda: self._menu.open or self._file_menu.open),
        )
        shortcuts_container = ConditionalContainer(
            Window(FormattedTextControl(self._shortcuts_fragments), dont_extend_height=True, wrap_lines=False),
            filter=Condition(lambda: self._show_shortcuts and not self._menu.open and not self._file_menu.open),
        )
        status_line_container = ConditionalContainer(
            Window(FormattedTextControl(self._status_line_fragments), dont_extend_height=True, wrap_lines=False),
            filter=Condition(lambda: self._status_line is not None and bool(self._status_line())),
        )
        footer_container = ConditionalContainer(
            Window(FormattedTextControl(self._footer_fragments), height=1, wrap_lines=False),
            filter=Condition(lambda: not self._menu.open and not self._file_menu.open
                             and not self._show_shortcuts and bool(self._footer_fragments())),
        )
        spacer = Window(FormattedTextControl(""), height=self._spacer_height)

        fullscreen = Condition(lambda: self.display.mode == "fullscreen")
        children[0:1] = [
            ConditionalContainer(indicator_container, filter=fullscreen),
            queued_container,
            tasks_container,
            ConditionalContainer(indicator_container, filter=~fullscreen),
            menu_container,
            editor_hint_container,
            stash_container,
            copied_container,
            framed_input,
            history_search_container,
            shortcuts_container,
            status_line_container,
            footer_container,
            spacer,
        ]
        buffer_window = next(
            window for window in self.session.layout.find_all_windows()
            if isinstance(window.content, BufferControl)
            and window.content.buffer is self.session.default_buffer)
        self._buffer_window = buffer_window
        buffer_window.dont_extend_height = to_filter(True)
        buffer_window.height = self._input_height
        # 历史搜索的匹配由 cli_history_search 写入输入框，不使用 prompt_toolkit 的搜索预览
        buffer_window.content.preview_search = to_filter(False)
        control = buffer_window.content
        self._bind_input_copy(control)
        control.input_processors = [*(control.input_processors or []),
                                    _PlaceholderProcessor(self._placeholder_fragments)]

    def _spacer_height(self) -> Dimension:
        """保留浮动的补全菜单所需空间；菜单的行数从保留空间中抵消。"""

        if self.display.mode == "fullscreen":
            return Dimension.exact(0)
        if not (self._menu.open or self._file_menu.open):
            reserved = self._reserved_menu_space
        else:
            rows = len(self._file_menu.rows()) if self._file_menu.open else len(self._menu.rows())
            reserved = max(0, self._reserved_menu_space - rows)
        return Dimension(min=reserved, max=reserved)

    def _click_menu(self, row: int, column: int) -> None:
        menu = self._file_menu if self._file_menu.open else self._menu
        rows = menu.rows()
        if row < len(rows):
            menu.index = menu.matches.index(rows[row][0])
            # 与 Tab 相同，补全但不直接执行命令。
            from prompt_toolkit.key_binding.key_processor import KeyPress
            get_app().key_processor.feed(KeyPress(Keys.ControlI), first=True)

    def _menu_fragments(self) -> list[tuple[str, str]]:
        width = self.session.output.get_size().columns
        if self._file_menu.open:
            return self._file_menu.fragments(width)
        return self._menu.fragments(width)

    def _history_search_fragments(self) -> list[tuple[str, str]]:
        """Ctrl+R 历史搜索提示行（ui.md §5.5）。"""

        return self._history_search.fragments()

    def _refresh_menus(self, buffer: Buffer) -> bool:
        """刷新两个联想菜单；同一时刻只显示一个。"""

        if self._shell_mode:
            was_open = self._menu.open or self._file_menu.open
            if was_open:
                self._close_menus()
                buffer.cancel_completion()
            return was_open
        text = buffer.document.text_before_cursor
        was_open = self._file_menu.open
        changed = self._file_menu.update(text)
        if self._file_menu.open:
            if self._menu.open:
                self._menu.close()
                changed = True
            if not was_open:
                buffer.cancel_completion()
        else:
            changed = self._menu.update(text) or changed
        return changed

    def _close_menus(self) -> None:
        """同步关闭斜杠命令与文件联想菜单。"""

        self._menu.close()
        self._file_menu.close()

    def _clear_pastes(self) -> None:
        self._paste_counter = 0
        self._pasted_chunks.clear()
        self._last_paste_key = None

    def _has_collapsed_paste(self) -> bool:
        """输入框里是否还有折叠的粘贴占位（决定 `paste again to expand` 提示）。"""

        text = self.session.default_buffer.text
        return any(key in text for key in self._pasted_chunks)

    def _submit_text(self, buffer: Buffer) -> None:
        """提交当前输入；重发占位清除，暂存的草稿在下一次输入时放回（ui.md §3.1、§4.2）。"""

        buffer.validate_and_handle()
        self._resend_hint = False
        self._stash_submitted = self._stash is not None

    def _stash_input(self, event) -> None:
        """Ctrl+S：暂存当前输入并清空输入框（ui.md §3.1）。"""

        expanded = self._expand_pastes(event.current_buffer.text)
        self._stash = cli_clipboard.PastedText(expanded, self.pasted_images.image_blocks(expanded))
        self._reset_input(event)

    def _restore_stash(self, event) -> None:
        """Ctrl+S：输入为空时把暂存的草稿放回输入框（ui.md §3.1）。"""

        stashed, self._stash = self._stash, None
        buffer = event.current_buffer
        buffer.text = str(stashed)
        buffer.cursor_position = len(str(stashed))
        self._restore_pasted_images(stashed)

    def _reclaim_queued(self, draft: str) -> str:
        """Esc 中断时把尚未发送的排队消息取回输入框（ui.md §3.1）。"""

        if self._pop_queued_message is None:
            return draft
        items: list[str] = []
        while (item := self._pop_queued_message()) is not None:
            items.append(item)
            self._restore_pasted_images(item)
        if not items:
            return draft
        # pop_queued_message 取最后一条：还原成先入先出的顺序，再接上输入框里已有的草稿
        parts = [*reversed(items), *([draft] if draft else [])]
        return "\n".join(parts)

    def _expand_pastes(self, text: str) -> str:
        if not self._pasted_chunks:
            return text
        pattern = re.compile("|".join(re.escape(key) for key in self._pasted_chunks))
        return pattern.sub(lambda match: self._pasted_chunks[match.group(0)], text)

    def _image_limit_error(self, text: str) -> str | None:
        """每条消息最多 20 张图片：超限时给出提示，未超限返回 None。"""

        try:
            self.pasted_images.blocks_for(text)
        except ValueError as error:
            return str(error)
        return None

    def _restore_pasted_images(self, value: str) -> None:
        """把随文本搬运的图片放回图片表：占位编号保持一致。"""

        blocks = getattr(value, "images", ())
        if blocks:
            self.pasted_images.restore(str(value), blocks)

    def _cancel_exit_prompt_timer(self) -> None:
        if self._exit_prompt_timer is not None:
            self._exit_prompt_timer.cancel()
            self._exit_prompt_timer = None

    def _clear_transient_state(self) -> None:
        self._cancel_exit_prompt_timer()
        self._exit_prompt = None
        self._exit_prompt_deadline = 0.0
        self._notice = None
        self._last_ctrl_c = 0.0
        self._last_ctrl_d = 0.0
        self._last_escape = 0.0

    def _set_exit_prompt(self, message: str, duration: float) -> None:
        self._cancel_exit_prompt_timer()
        self._exit_prompt = message
        self._exit_prompt_deadline = monotonic() + duration
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._exit_prompt_timer = loop.call_later(duration, self._expire_exit_prompt)

    def _expire_exit_prompt(self) -> None:
        self._exit_prompt_timer = None
        if self._exit_prompt is not None and monotonic() >= self._exit_prompt_deadline:
            self._exit_prompt = None
            self._exit_prompt_deadline = 0.0
            self.session.app.invalidate()

    def _on_text_changed(self, buffer: Buffer) -> None:
        if self._history_search.active:
            return
        changed = self._refresh_menus(buffer)
        if buffer.text:
            if self._show_shortcuts:
                self._show_shortcuts = False
                changed = True
            if (self._exit_prompt is not None or self._notice is not None
                    or self._last_ctrl_c or self._last_ctrl_d or self._last_escape):
                self._clear_transient_state()
                changed = True
        if changed:
            self.session.app.invalidate()

    def _on_cursor_position_changed(self, buffer: Buffer) -> None:
        if self._history_search.active:
            return
        if self._refresh_menus(buffer):
            self.session.app.invalidate()

    def _requires_argument(self, command: str) -> bool:
        """命令本身必填参数，或所有补全项都还需要参数时，Enter 只补全命令名。

        `/queue` 这类命令既有完整子命令（`clear`）又有带参数的子命令
        （`remove `），裸命令本身可用，回车应直接执行而不是停在补全状态。
        """

        if command in REQUIRES_ARGUMENT:
            return True
        choices = [str(choice) for choice in self.session.completer.choices(command)]
        return bool(choices) and all(choice.endswith(" ") for choice in choices)

    def _apply_selection(self, event, *, execute: bool) -> None:
        """把选中的命令写回输入区；命令需要参数时等同 Tab。"""

        item = self._menu.selected
        if item is None:
            return
        buffer = event.current_buffer
        text = buffer.document.text
        tail = buffer.document.text_after_cursor
        cursor = len(text) - len(tail)
        # 命令名的结束位置：光标后第一个空白与第一个占位起点中靠前的那个，
        # 图片与长文本占位内部含空格，不能当作命令名的结尾。
        ends = [len(text)]
        blanks = [index for index, char in enumerate(tail) if char.isspace()]
        if blanks:
            ends.append(cursor + blanks[0])
        for pattern in (_IMAGE_PLACEHOLDER, _PASTED_TEXT_PLACEHOLDER):
            placeholder = pattern.search(tail)
            if placeholder is not None:
                ends.append(cursor + placeholder.start())
        end = min(ends)
        needs_argument = self._requires_argument(item.name)
        name = item.name
        if name == "/clear" and "/new".startswith(text[:end].lower()) and len(text[:end]) > 1:
            name = "/new"
        replacement = name if execute and not needs_argument else f"{name} "
        buffer.text = replacement + text[end:]
        buffer.cursor_position = len(replacement)
        event.app.invalidate()
        if execute and not needs_argument:
            error = self._image_limit_error(buffer.text)
            if error is not None:
                # 超过 20 张：提示错误并保留草稿，不提交
                self._set_notice(error)
                event.app.invalidate()
                return
            self._submit_text(buffer)

    def _apply_file_selection(self, event) -> None:
        """把选中的文件或目录写回输入区；目录保留末尾斜杠并继续下钻。"""

        item = self._file_menu.selected
        if item is None:
            return
        buffer = event.current_buffer
        buffer.cancel_completion()
        text = buffer.document.text
        before = buffer.document.text_before_cursor
        token = _file_token(before)
        if token is None:
            return
        start = token.start
        reference = f'@"{item.path}"' if " " in item.path else f"@{item.path}"
        if not item.is_dir:
            reference += " "
        buffer.text = text[:start] + reference + text[len(before):]
        buffer.cursor_position = start + len(reference)
        event.app.invalidate()

    def _reset_input(self, event) -> None:
        """清空输入区并同步关闭斜杠命令与文件联想菜单。"""

        self._close_menus()
        self._clear_pastes()
        self.pasted_images.clear()
        self._clear_transient_state()
        self._show_shortcuts = False
        self._history_draft_cursor = None
        event.current_buffer.reset()
        event.current_buffer.load_history_if_not_yet_loaded()
        event.current_buffer.cancel_completion()
        event.app.invalidate()

    def _handle_double_escape(self, event) -> None:
        """Esc Esc：输入非空时清空并存入历史，输入为空时打开回退选择器。"""

        self._clear_transient_state()
        buffer = event.current_buffer
        if buffer.text:
            full_text = self._expand_pastes(buffer.text)
            buffer.history.append_string(full_text)
            self._reset_input(event)
        else:
            event.app.exit(result="/rewind")

    def _on_async_cycle_done(self, task: asyncio.Task) -> None:
        if not task.cancelled():
            task.exception()
        self.session.app.invalidate()

    def _key_bindings(self) -> KeyBindings:
        bindings = KeyBindings()
        # vim 模式（ui.md §5.7）：只有 NORMAL 保留应用层的 Esc 行为，INSERT 中 Esc 只回到 NORMAL；
        # `!` 与 `?` 只在默认键位或 vim 的 INSERT 中生效，NORMAL 下交给 vi 键位；
        # Alt+Enter、Alt+P 在 vim 下也只在 INSERT 中生效；
        # Ctrl+V 只在非 vim 模式或 vim 的 INSERT 且没有打开补全菜单时粘贴图片，
        # NORMAL、VISUAL 交给 vi 键位；Alt+V 与 Ctrl+G 不限模式
        app_escape = ~vi_mode | vi_navigation_mode
        typing = ~vi_mode | vi_insert_mode
        alt_key = ~vi_mode | vi_insert_mode

        def completion_open() -> bool:
            """补全菜单（联想菜单或补全弹窗）是否打开。"""

            return (self._menu.open or self._file_menu.open
                    or self.session.default_buffer.complete_state is not None)

        paste_key = ~vi_mode | (vi_insert_mode & ~Condition(completion_open))

        @bindings.add("enter", filter=~is_searching)
        def submit(event):
            if event.data == "\x1b[27;2;13~":
                newline(event)
                return
            self._clear_transient_state()
            self._show_shortcuts = False
            if self._file_menu.open and self._file_menu.selected is not None:
                self._apply_file_selection(event)
                return
            if self._menu.open and self._menu.selected is not None:
                self._apply_selection(event, execute=True)
                return
            buffer = event.current_buffer
            if buffer.document.text_before_cursor.endswith("\\"):
                buffer.delete_before_cursor(1)
                buffer.insert_text("\n")
                return
            if self._pasted_chunks:
                expanded = self._expand_pastes(buffer.text)
                if expanded != buffer.text:
                    buffer.text = expanded
                    buffer.cursor_position = len(expanded)
            error = self._image_limit_error(buffer.text)
            if error is not None:
                # 超过 20 张：提示错误并保留草稿，不提交
                self._set_notice(error)
                event.app.invalidate()
                return
            self._submit_text(buffer)

        @bindings.add("c-j", filter=~is_searching)
        @bindings.add("escape", "enter", filter=~is_searching & alt_key)
        @bindings.add("escape", "[", "1", "3", ";", "2", "u", filter=~is_searching)
        def newline(event):
            self._clear_transient_state()
            self._show_shortcuts = False
            event.current_buffer.insert_text("\n")

        @bindings.add(Keys.BracketedPaste)
        def paste(event):
            self._clear_transient_state()
            self._show_shortcuts = False
            raw = event.data.replace("\r\n", "\n").replace("\r", "\n")
            if not raw:
                return
            buffer = event.current_buffer
            key = self._last_paste_key
            if key is not None and self._pasted_chunks.get(key) == raw and key in buffer.text:
                # 紧接着再次粘贴同一内容：占位就地展开为全文（ui.md §3.1）
                start = buffer.text.index(key)
                buffer.text = buffer.text[:start] + raw + buffer.text[start + len(key):]
                buffer.cursor_position = start + len(raw)
                self._pasted_chunks.pop(key)
                self._last_paste_key = None
                event.app.invalidate()
                return
            newline_count = raw.count("\n")
            line_count = newline_count + 1
            if len(raw) > PASTE_CHAR_THRESHOLD or line_count > PASTE_LINE_THRESHOLD:
                self._paste_counter += 1
                extra_lines = max(1, newline_count)
                placeholder = f"[Pasted text #{self._paste_counter} +{extra_lines} lines]"
                self._pasted_chunks[placeholder] = raw
                self._last_paste_key = placeholder
                buffer.insert_text(placeholder)
            else:
                buffer.insert_text(raw)

        @bindings.add("c-s", filter=~is_searching)
        def stash_or_restore(event):
            self._clear_transient_state()
            if event.current_buffer.text:
                self._stash_input(event)
            elif self._stash is not None:
                self._restore_stash(event)
            event.app.invalidate()

        @bindings.add(
            "c-x", "c-s",
            filter=Condition(lambda: self._busy and bool(self._queued_items())) & ~is_searching,
        )
        def send_queued_now(event):
            # 输入框清空，排队消息由宿主取出注入当前运行（ui.md §3.1）
            self._clear_transient_state()
            event.current_buffer.reset()
            event.app.exit(result=SEND_QUEUED_NOW)

        @bindings.add(
            "!",
            filter=Condition(
                lambda: not self._busy
                and not self._shell_mode
                and not self.session.default_buffer.text
            ) & ~is_searching & typing,
        )
        def enter_shell_mode(event):
            self._clear_transient_state()
            self._close_menus()
            self._show_shortcuts = False
            self._set_shell_mode(True)
            event.current_buffer.cancel_completion()
            event.app.invalidate()

        @bindings.add(
            "backspace",
            filter=Condition(
                lambda: self._shell_mode and not self.session.default_buffer.text
            ) & ~is_searching,
        )
        def exit_shell_mode_backspace(event):
            self._clear_transient_state()
            self._set_shell_mode(False)
            event.app.invalidate()

        @bindings.add(
            "?",
            filter=Condition(
                lambda: not self._shell_mode and not self.session.default_buffer.text
            ) & ~is_searching & typing,
        )
        def toggle_shortcuts(event):
            self._clear_transient_state()
            self._show_shortcuts = not self._show_shortcuts
            event.app.invalidate()

        @bindings.add(
            "escape",
            "escape",
            filter=Condition(
                lambda: not self._busy
                and not (self._shell_mode and not self.session.default_buffer.text)
            ) & ~is_searching & app_escape,
        )
        def double_escape(event):
            self._handle_double_escape(event)

        @bindings.add("escape", filter=(~is_searching | Condition(lambda: self._busy)) & app_escape)
        def escape(event):
            if self._busy:
                self._clear_transient_state()
                # 尚未发送的排队消息回到输入框（ui.md §3.1）
                self._draft = self._reclaim_queued(event.current_buffer.text)
                event.app.exit(result="/stop")
            elif self._shell_mode and not event.current_buffer.text:
                self._clear_transient_state()
                self._set_shell_mode(False)
                event.app.invalidate()
            elif self._menu.open:
                self._clear_transient_state()
                self._last_escape = monotonic()
                self._menu.close()
                event.current_buffer.cancel_completion()
                event.app.invalidate()
            elif self._file_menu.open:
                self._clear_transient_state()
                self._last_escape = monotonic()
                self._file_menu.close()
                event.current_buffer.cancel_completion()
                event.app.invalidate()
            elif event.current_buffer.complete_state is not None:
                self._clear_transient_state()
                self._last_escape = monotonic()
                event.current_buffer.cancel_completion()
            elif self._show_shortcuts:
                self._clear_transient_state()
                self._last_escape = monotonic()
                self._show_shortcuts = False
                event.app.invalidate()
            else:
                now = monotonic()
                if self._last_escape and (now - self._last_escape) <= DOUBLE_ESC_WINDOW:
                    self._handle_double_escape(event)
                else:
                    self._clear_transient_state()
                    self._last_escape = now

        @bindings.add("up", filter=Condition(lambda: self._menu.open or self._file_menu.open))
        def previous_item(event):
            if self._file_menu.open:
                self._file_menu.move(-1)
            else:
                self._menu.move(-1)
            event.app.invalidate()

        browse = typing & ~is_searching & ~Condition(completion_open)

        @bindings.add("up", filter=browse)
        @bindings.add("down", filter=browse)
        def browse_input(event):
            buffer = event.current_buffer
            up = event.key_sequence[-1].key == Keys.Up
            if up and not self._shell_mode and not buffer.text and self._pop_queued_message is not None:
                self._clear_transient_state()
                item = self._pop_queued_message()
                if item is not None:
                    buffer.text = item
                    buffer.cursor_position = len(item)
                    self._restore_pasted_images(item)
                    event.app.invalidate()
                    return

            # prompt_toolkit 的末项就是未提交草稿；只记录首次离开时的光标。
            index, cursor = buffer.working_index, buffer.cursor_position
            if up:
                buffer.auto_up(count=event.arg)
            else:
                buffer.auto_down(count=event.arg)
            if buffer.working_index == index:
                return  # 多行内移动、选区或已到边界
            if up and self._history_draft_cursor is None:
                self._history_draft_cursor = index, cursor
            elif self._history_draft_cursor and buffer.working_index == self._history_draft_cursor[0]:
                buffer.cursor_position = self._history_draft_cursor[1]
                self._history_draft_cursor = None
            # 历史中的斜杠命令和文件引用不能抢走下一次方向键。
            self._close_menus()

        @bindings.add("down", filter=Condition(lambda: self._menu.open or self._file_menu.open))
        def next_item(event):
            if self._file_menu.open:
                self._file_menu.move(1)
            else:
                self._menu.move(1)
            event.app.invalidate()

        @bindings.add("tab", filter=Condition(lambda: self._menu.open or self._file_menu.open))
        def complete_command(event):
            if self._file_menu.open:
                self._apply_file_selection(event)
            else:
                self._apply_selection(event, execute=False)

        @bindings.add("c-c", filter=~is_searching | Condition(lambda: self._busy))
        def interrupt(event):
            if self._busy:
                self._draft = event.current_buffer.text
                now = monotonic()
                if now - self._last_interrupt < CTRL_C_EXIT_WINDOW:
                    self._clear_transient_state()
                    event.app.exit(exception=EOFError)
                else:
                    self._last_interrupt = now
                    self._clear_transient_state()
                    event.app.exit(result="/stop")
            elif event.current_buffer.text:
                self._reset_input(event)
            else:
                now = monotonic()
                if self._last_ctrl_c and (now - self._last_ctrl_c) <= CTRL_C_EXIT_WINDOW:
                    self._clear_transient_state()
                    event.app.exit(exception=EOFError)
                else:
                    self._clear_transient_state()
                    self._last_ctrl_c = now
                    self._set_exit_prompt(CTRL_C_EXIT_HINT, CTRL_C_EXIT_WINDOW)
                    event.app.invalidate()

        @bindings.add("c-d")
        def delete_or_exit(event):
            buffer = event.current_buffer
            if buffer.text:
                self._clear_transient_state()
                buffer.delete(1)
                if not buffer.text:
                    self._close_menus()
                    self._clear_pastes()
                    buffer.cancel_completion()
                event.app.invalidate()
                return
            now = monotonic()
            if self._last_ctrl_d and (now - self._last_ctrl_d) <= CTRL_D_EXIT_WINDOW:
                self._clear_transient_state()
                event.app.exit(exception=EOFError)
            else:
                self._clear_transient_state()
                self._last_ctrl_d = now
                self._set_exit_prompt(CTRL_D_EXIT_HINT, CTRL_D_EXIT_WINDOW)
                event.app.invalidate()

        @bindings.add("c-u")
        def clear_to_line_start(event):
            self._clear_transient_state()
            buffer = event.current_buffer
            if self._shell_mode and not buffer.text:
                self._set_shell_mode(False)
                event.app.invalidate()
                return
            before_in_line = buffer.document.current_line_before_cursor
            if before_in_line:
                buffer.delete_before_cursor(len(before_in_line))
            if not buffer.text:
                self._close_menus()
                self._clear_pastes()
                buffer.cancel_completion()
            else:
                self._refresh_menus(buffer)
            event.app.invalidate()

        @bindings.add("c-l")
        def clear_screen(event):
            event.app.renderer.clear()

        @bindings.add("c-o")
        def details(event):
            self._toggle_details()
            event.app.invalidate()

        @bindings.add("c-b", filter=~is_searching & Condition(
            lambda: self._busy and self._request_background is not None))
        def move_to_background(event):
            self._request_background()

        @bindings.add("c-t")
        def toggle_tasks(event):
            self._clear_transient_state()
            self._show_tasks = not self._show_tasks
            event.app.invalidate()

        @bindings.add("s-tab")
        def cycle_mode(event):
            self._clear_transient_state()
            if self._cycle_permission_mode is None:
                return
            result = self._cycle_permission_mode()
            if inspect.isawaitable(result):
                task = asyncio.create_task(result)
                task.add_done_callback(self._on_async_cycle_done)
            else:
                event.app.invalidate()

        @bindings.add("escape", "p", filter=Condition(lambda: not self._busy) & alt_key)
        def open_model_selector(event):
            self._clear_transient_state()
            self._draft = event.current_buffer.text
            event.app.exit(result="/model")

        @bindings.add("c-g", filter=~is_searching)
        @bindings.add("c-x", "c-e", filter=~is_searching)
        def edit_in_editor(event):
            task = asyncio.create_task(self._edit_in_editor(event.current_buffer, event.app))
            task.add_done_callback(self._on_async_cycle_done)

        @bindings.add("c-v", filter=~is_searching & paste_key)
        @bindings.add("escape", "v", filter=~is_searching)
        def paste_image(event):
            task = asyncio.create_task(self._paste_clipboard_image(event.current_buffer, event.app))
            task.add_done_callback(self._on_async_cycle_done)

        @bindings.add("c-_", filter=~is_searching)
        def undo(event):
            event.current_buffer.undo()

        @bindings.add("c-z", filter=~is_searching)
        def suspend(event):
            # Linux 挂起进程；Windows 不做事（ui.md §3.1）
            if sys.platform != "win32":
                if self.display.mode != "fullscreen":
                    event.app.suspend_to_background()
                    return

                async def suspend_group() -> None:
                    import signal
                    async with in_terminal():
                        with suspend_screen():
                            os.kill(0, signal.SIGTSTP)

                event.app.create_background_task(suspend_group())

        self._submit = submit
        return bindings

    def set_busy(self, busy: bool) -> None:
        """Change turn state without restarting the active input prompt."""
        was_busy = self._busy
        self._busy = busy
        self._menu.busy = busy
        if busy != was_busy and self._menu.open:
            self._menu.update(self.session.default_buffer.document.text_before_cursor)
        if busy:
            self._set_shell_mode(False)
            if not was_busy:
                self._last_interrupt = 0.0
        self.session.app.invalidate()

    def set_resend_hint(self, active: bool) -> None:
        """上一回合因请求错误结束时显示重发占位；下一次提交自动清除（ui.md §4.2）。

        只在输入为空且没有排队消息时显示，有排队消息时显示排队占位。
        """

        self._resend_hint = bool(active)
        self.session.app.invalidate()

    async def read(self, *, busy: bool | None = False) -> str | UserInput:
        if busy is not None:
            self.set_busy(busy)
        while True:
            await self._ready.wait()
            draft, self._draft = self._draft, ""
            self._history_draft_cursor = None
            prompt = asyncio.create_task(self.session.prompt_async(
                self._prompt_fragments, default=draft, multiline=True,
                prompt_continuation=[("class:text", "  ")],
                bottom_toolbar=None, refresh_interval=0.12,
                enable_history_search=False,
            ))
            self._prompt_task = prompt
            try:
                result = await prompt
                was_shell = self._shell_mode
                self._set_shell_mode(False)
                expanded = self._expand_pastes(result)
                # 占位仍在文本里的图片随消息一起提交；删除占位即不带该图
                blocks = self.pasted_images.blocks_for(expanded)
                if not self._draft:
                    self._clear_pastes()
                    self.pasted_images.clear()
                if self._stash_submitted:
                    # 下一次提交后自动放回暂存的草稿（ui.md §3.1）
                    self._stash_submitted = False
                    stashed, self._stash = self._stash, None
                    self._draft = str(stashed)
                    self._restore_pasted_images(stashed)
                if was_shell:
                    if not expanded.strip():
                        continue
                    if self._on_shell_command is not None:
                        outcome = self._on_shell_command(expanded)
                        if inspect.isawaitable(outcome):
                            await outcome
                        continue
                    return f"!{expanded}"
                if blocks:
                    return UserInput(blocks=({"type": "text", "text": expanded}, *blocks))
                return expanded
            except asyncio.CancelledError:
                if self._pause_depth == 0:
                    raise
            finally:
                self._close_menus()
                self._clear_transient_state()
                self._show_shortcuts = False
                self._stash_submitted = False
                if self._pause_depth == 0:
                    self._set_shell_mode(False)
                if self._prompt_task is prompt:
                    self._prompt_task = None

    async def wait_for_interrupt(self) -> bool:
        """在 shell 命令执行期间监听 Esc / Ctrl+C 中断并显示运行中指示器。"""

        bindings = KeyBindings()

        @bindings.add("escape")
        @bindings.add("c-c")
        def _interrupt(event) -> None:
            event.app.exit(result=True)

        window = Window(
            FormattedTextControl(self._indicator_fragments),
            dont_extend_height=True,
            wrap_lines=False,
        )
        app = self._track_activity(Application(
            layout=Layout(window),
            key_bindings=bindings,
            style=self.session.style,
            erase_when_done=True,
            refresh_interval=0.12,
            input=self.session.input,
            output=self.session.output,
        ))
        try:
            return bool(await app.run_async())
        except asyncio.CancelledError:
            if not app.is_done:
                app.exit(result=False)
            raise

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

    async def finish_read(self, task: asyncio.Task | None) -> str | UserInput | None:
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
        expanded = self._expand_pastes(draft)
        self._clear_pastes()
        # 草稿里的图片随文本一起交接，占位编号保持一致
        images = self.pasted_images.image_blocks(expanded)
        self.pasted_images.clear()
        return cli_clipboard.PastedText(expanded, images)

    def restore_draft(self, draft: str) -> None:
        self._draft = draft
        self._restore_pasted_images(draft)

    async def choose(
        self,
        title: str,
        values: list[tuple[str, str]],
        current: str | None = None,
        description: Sequence[str] = (),
        *,
        border_style: str = "class:promptborder",
        numbered: bool = True,
        filterable: bool = True,
        escape_result: str | None = None,
        groups: Mapping[str, str] | None = None,
        footer: bool = True,
        hint: str | None = None,
    ) -> str | None:
        """按 ui.md §3.1 在输入框位置显示带圆角边框的选择器列表。"""

        if not values:
            return None
        async with self.pause():
            selection = next(
                (index for index, item in enumerate(values) if item[0] == current), 0
            )
            query = ""
            visible = list(values)
            bindings = KeyBindings()

            def refilter() -> None:
                nonlocal visible, selection
                folded = query.casefold()
                visible = [
                    item for item in values
                    if folded in _filter_text(item[1]).casefold() or folded in item[0].casefold()
                ]
                selection = 0

            option_rows: dict[int, int] = {}

            def fragments() -> list[tuple[str, str]]:
                return format_selector_fragments(
                    title,
                    visible,
                    option_rows=option_rows,
                    selection=selection,
                    query=query,
                    width=self.columns(),
                    border_style=border_style,
                    numbered=numbered,
                    groups=groups,
                    footer=hint if hint is not None else (SELECTOR_KEY_HINT if footer else None),
                    description=_description_lines(description),
                )

            def click(row, _column):
                if row in option_rows:
                    get_app().exit(result=visible[option_rows[row]][0])

            control = ClickControl(fragments, click, focusable=True)

            @bindings.add("up")
            @bindings.add("c-p")
            def previous(event) -> None:
                nonlocal selection
                if visible:
                    selection = (selection - 1) % len(visible)
                    event.app.invalidate()

            @bindings.add("down")
            @bindings.add("c-n")
            @bindings.add("tab")
            def next_choice(event) -> None:
                nonlocal selection
                if visible:
                    selection = (selection + 1) % len(visible)
                    event.app.invalidate()

            if numbered:
                for digit in range(1, 10):
                    def _bind_digit(num: int) -> None:
                        @bindings.add(str(num))
                        def digit_key(event) -> None:
                            nonlocal query
                            if not query and num <= len(visible):
                                event.app.exit(result=visible[num - 1][0])
                                return
                            if filterable:
                                query += str(num)
                                refilter()
                                event.app.invalidate()

                    _bind_digit(digit)

            @bindings.add("enter")
            def accept(event) -> None:
                if visible:
                    event.app.exit(result=visible[selection][0])

            @bindings.add("escape")
            @bindings.add("c-c")
            def cancel(event) -> None:
                event.app.exit(result=escape_result)

            if filterable:
                @bindings.add("backspace")
                def backspace(event) -> None:
                    nonlocal query
                    if query:
                        query = query[:-1]
                        refilter()
                        event.app.invalidate()

                @bindings.add(Keys.Any)
                def search(event) -> None:
                    nonlocal query
                    if event.data and event.data.isprintable():
                        query += event.data
                        refilter()
                        event.app.invalidate()

            window = Window(control, dont_extend_height=True, wrap_lines=False)
            dialog = self._track_activity(Application(
                layout=Layout(window, focused_element=control),
                key_bindings=bindings,
                style=self.session.style,
                erase_when_done=True,
                input=self.session.input,
                output=self.session.output,
            ))
            return await dialog.run_async()

    async def prompt_panel_text(self, title: str, *, initial: str = "", secret: bool = False) -> str | None:
        """面板内的单行编辑，提交原文，不写入会话输入历史。"""

        from prompt_toolkit.layout.processors import PasswordProcessor

        if secret:
            initial = ""
        async with self.pause():
            buffer = Buffer(document=Document(initial, len(initial)), multiline=False)
            bindings = KeyBindings()

            @bindings.add("enter")
            def submit(event) -> None:
                event.app.exit(result=buffer.text)

            @bindings.add("escape", eager=True)
            @bindings.add("c-c")
            def cancel(event) -> None:
                event.app.exit(result=None)

            @bindings.add(Keys.BracketedPaste)
            def paste(event) -> None:
                buffer.insert_text(event.data.replace("\r\n", "\n").replace("\r", "\n").replace("\n", " "))

            header = Window(FormattedTextControl(
                lambda: render_selector_lines([[("class:text bold", title)]], width=self.columns())),
                height=2, wrap_lines=False)
            processors = [PasswordProcessor()] if secret else []
            editor = Window(BufferControl(buffer=buffer, input_processors=processors), height=1, wrap_lines=False)
            dialog = self._track_activity(Application(
                layout=Layout(HSplit([header, editor]), focused_element=editor),
                key_bindings=bindings, style=self.session.style, erase_when_done=True,
                input=self.session.input, output=self.session.output,
            ))
            return await dialog.run_async()

    async def show_panel(
        self,
        title: str,
        tabs: Sequence[PanelTab],
        initial: int = 0,
        *,
        hint: str | None = None,
        extra_keys: Sequence[str] = (),
        close_on_enter: bool = False,
    ) -> tuple[int, str] | None:
        """按 ui.md §3.1 显示标签面板：列表页 Enter 返回（标签下标, 选项 id），Esc 返回 None。

        `hint` 替换底部按键提示；按下 `extra_keys` 中的键时返回当前项，键名记在
        `last_panel_key`，Enter/Space 时为 None。`close_on_enter` 打开时，文本页的
        Enter、Space 与 Esc 一样关闭面板。
        """

        if not tabs:
            return None
        self.last_panel_key = None
        async with self.pause():
            tabs = list(tabs)
            tab_index = initial
            selections = [0] * len(tabs)
            scrolls = [0] * len(tabs)
            scroll_limits = [max(0, len(tab.lines) - SELECTOR_MAX_ROWS) for tab in tabs]
            query = ""
            searching = False
            visible = list(tabs[tab_index].values)
            bindings = KeyBindings()
            single_tab = len(tabs) == 1

            def is_list_page() -> bool:
                return not tabs[tab_index].lines

            def refilter() -> None:
                nonlocal visible
                folded = query.casefold()
                visible = [
                    item for item in tabs[tab_index].values
                    if folded in item[1].casefold() or folded in item[0].casefold()
                ]
                selections[tab_index] = 0
                view = tabs[tab_index].list_view
                if view is not None:
                    view.offset = 0

            def restore_list_view() -> None:
                nonlocal query, searching
                view = tabs[tab_index].list_view
                if view is None:
                    return
                offset = view.offset
                query, searching = view.query, view.searching
                refilter()
                view.offset = offset
                selections[tab_index] = next(
                    (index for index, (key, _) in enumerate(visible) if key == view.selected),
                    min(offset, max(0, len(visible) - 1)),
                )

            def accept_row(app, index: int, key: str | None = None) -> None:
                selected = visible[index][0]
                view = tabs[tab_index].list_view
                if view is not None:
                    view.selected = selected
                    view.query, view.searching = query, searching
                self.last_panel_key = key
                app.exit(result=(tab_index, selected))

            restore_list_view()

            async def load_tab(index: int, tab: PanelTab) -> None:
                assert tab.load_lines is not None
                try:
                    lines = await tab.load_lines()
                except (OSError, ValueError, RuntimeError) as exc:
                    if not dialog.is_done:
                        dialog.exit(exception=exc)
                    return
                tabs[index] = replace(tab, lines=lines, load_lines=None)
                scroll_limits[index] = max(0, len(lines) - SELECTOR_MAX_ROWS)
                dialog.invalidate()

            def switch_tab(delta: int) -> None:
                nonlocal tab_index, query, visible, searching
                view = tabs[tab_index].list_view
                if view is not None:
                    view.selected = visible[selections[tab_index]][0] if visible else None
                    view.query, view.searching = "", False
                tab_index = (tab_index + delta) % len(tabs)
                query = ""
                searching = False
                tab = tabs[tab_index]
                visible = list(tab.values)
                restore_list_view()
                if tab.load_lines is not None:
                    # 尚未加载时仍视为文本页，快速来回切换不会重复扫描。
                    tabs[tab_index] = replace(tab, lines=("",), load_lines=None)
                    dialog.create_background_task(load_tab(tab_index, tab))

            option_rows: dict[int, int] = {}

            def fragments() -> list[tuple[str, str]]:
                tab = tabs[tab_index]
                if single_tab:
                    # 只有一个标签：不显示标签名行，按键提示省去切换项
                    footer = SELECTOR_KEY_HINT if is_list_page() else PANEL_TEXT_KEY_HINT_SINGLE
                    tab_names = None
                else:
                    footer = PANEL_LIST_KEY_HINT if is_list_page() else PANEL_TEXT_KEY_HINT
                    tab_names = [(item.title, index == tab_index) for index, item in enumerate(tabs)]
                if tab.list_view is not None:
                    footer = CONFIG_LIST_KEY_HINT
                footer = hint if hint is not None else footer
                width = self.columns()
                text_lines = tab.lines
                max_rows = SELECTOR_MAX_ROWS
                if tab.fit_text:
                    # 路径按列硬折行，保留空格。滚动以折行后的显示行为单位。
                    text_lines = [
                        "".join(text for _, text in row)
                        for line in tab.lines
                        for row in _wrap_fragments([("", line)], width, word_wrap=False)
                    ]
                    # 顶线、标题、会话区及间隔各一行，标签、说明和按键提示可能折行。
                    fixed = [*tab.description, footer]
                    if tab_names:
                        fixed.append("  ".join(name for name, _ in tab_names))
                    reserved = 4 + sum(len(_wrap_fragments([("", line)], width)) for line in fixed)
                    max_rows = max(1, self.session.output.get_size().rows - reserved)
                    scroll_limits[tab_index] = max(0, len(text_lines) - max_rows)
                    scrolls[tab_index] = min(scrolls[tab_index], scroll_limits[tab_index])
                return format_selector_fragments(
                    title,
                    visible,
                    selection=selections[tab_index],
                    option_rows=option_rows,
                    query=query,
                    width=width,
                    max_rows=max_rows,
                    numbered=True,
                    groups=tab.groups,
                    description=tab.description,
                    searching=searching,
                    footer=footer,
                    tabs=tab_names,
                    text_lines=text_lines or None,
                    scroll=scrolls[tab_index],
                    list_view=tab.list_view,
                    list_height=self.session.output.get_size().rows - 2 if tab.list_view is not None else None,
                    adjustable=tab.adjustable,
                )

            def click(row, _column):
                if row in option_rows:
                    accept_row(get_app(), option_rows[row])

            control = ClickControl(fragments, click, focusable=True)

            @bindings.add("up")
            @bindings.add("c-p")
            def previous(event) -> None:
                if is_list_page():
                    if visible:
                        selections[tab_index] = (selections[tab_index] - 1) % len(visible)
                        if (view := tabs[tab_index].list_view) is not None:
                            view.follow(len(visible), selections[tab_index], -1)
                else:
                    scrolls[tab_index] = max(0, scrolls[tab_index] - 1)
                event.app.invalidate()

            @bindings.add("down")
            @bindings.add("c-n")
            def next_choice(event) -> None:
                if is_list_page():
                    if visible:
                        selections[tab_index] = (selections[tab_index] + 1) % len(visible)
                        if (view := tabs[tab_index].list_view) is not None:
                            view.follow(len(visible), selections[tab_index], 1)
                else:
                    scrolls[tab_index] = min(scroll_limits[tab_index], scrolls[tab_index] + 1)
                event.app.invalidate()

            def adjust(event, direction: int) -> None:
                tab = tabs[tab_index]
                if tab.list_view is None:
                    switch_tab(direction)
                    event.app.invalidate()
                elif visible and visible[selections[tab_index]][0] in tab.adjustable:
                    accept_row(event.app, selections[tab_index], "left" if direction < 0 else "right")

            @bindings.add("left")
            def adjust_left(event) -> None:
                adjust(event, -1)

            @bindings.add("right")
            def adjust_right(event) -> None:
                adjust(event, 1)

            @bindings.add("s-tab")
            def previous_tab(event) -> None:
                switch_tab(-1)
                event.app.invalidate()

            @bindings.add("tab")
            def next_tab(event) -> None:
                switch_tab(1)
                event.app.invalidate()

            for digit in range(1, 10):
                def _bind_digit(num: int) -> None:
                    @bindings.add(str(num))
                    def digit_key(event) -> None:
                        nonlocal query
                        if not is_list_page():
                            return
                        if not searching and not query and num <= len(visible):
                            accept_row(event.app, num - 1)
                            return
                        query += str(num)
                        refilter()
                        event.app.invalidate()

                _bind_digit(digit)
            @bindings.add("enter")
            @bindings.add("space", filter=Condition(lambda: not searching))
            def accept(event) -> None:
                self.last_panel_key = None
                if is_list_page() and visible:
                    accept_row(event.app, selections[tab_index])
                elif close_on_enter:
                    # 文本页：Enter、Space 与 Esc 一样关闭面板
                    event.app.exit(result=None)

            @bindings.add("escape")
            @bindings.add("c-c")
            def cancel(event) -> None:
                nonlocal query, searching
                self.last_panel_key = None
                if searching and event.key_sequence[0].key == Keys.Escape:
                    searching = False
                    query = ""
                    refilter()
                    return
                event.app.exit(result=None)

            @bindings.add("backspace")
            def backspace(event) -> None:
                nonlocal query
                if is_list_page() and query:
                    query = query[:-1]
                    refilter()
                    event.app.invalidate()

            @bindings.add(Keys.Any)
            def search(event) -> None:
                nonlocal query, searching
                if is_list_page() and event.data and event.data.isprintable():
                    if not searching and not query and event.data == "/" and hint and "/ to search" in hint:
                        searching = True
                    else:
                        query += event.data
                    refilter()
                    event.app.invalidate()

            def _bind_extra_key(key: str) -> None:
                # 最后登记：优先于标签切换与筛选；返回当前项并记下键名
                @bindings.add(key, filter=Condition(lambda: not searching))
                def extra_key(event) -> None:
                    self.last_panel_key = key
                    current = visible[selections[tab_index]][0] if is_list_page() and visible else ""
                    event.app.exit(result=(tab_index, current))

            for key in extra_keys:
                _bind_extra_key(key)

            window = Window(control, dont_extend_height=True, wrap_lines=False)
            dialog = self._track_activity(Application(
                layout=Layout(window, focused_element=control),
                key_bindings=bindings,
                style=self.session.style,
                erase_when_done=True,
                input=self.session.input,
                output=self.session.output,
            ))
            if tabs[initial].load_lines is not None:
                await load_tab(initial, tabs[initial])
            return await dialog.run_async()

    async def choose_model(
        self,
        title: str,
        values: list[tuple[str, str]],
        *,
        current: str | None = None,
        effort_options: Mapping[str, Sequence[tuple[str, str]]] | list[str] | None = None,
        current_effort: str | Mapping[str, str | None] | None = None,
        model_rates: Mapping[str, ModelRate] | None = None,
    ) -> ModelSelection | None:
        """按 ui.md §3.1 运行模型选择器：←/→ 调 effort、Enter 保存默认、s 仅本会话。"""

        if not values:
            return None
        if isinstance(effort_options, Mapping):
            by_model = effort_options
        else:
            # 兼容直接传入所有模型共用档位的调用方。
            common = [(item, item) for item in effort_options or ()]
            by_model = {value: common for value, _ in values}
        async with self.pause():
            selection = next(
                (index for index, item in enumerate(values) if item[0] == current), 0
            )
            query = ""
            visible = list(values)
            bindings = KeyBindings()
            animation = EffortAnimation(self._theme.enabled)
            # 草稿按未筛选的行 ID 隔离。换行时不能把上一模型的档位当成新模型的偏好。
            focus = dict(current_effort) if isinstance(current_effort, Mapping) else {
                current if current is not None else values[0][0]: current_effort,
            }

            def row_efforts(index: int) -> tuple[Sequence[tuple[str, str]], int | None]:
                if not visible:
                    return (), None
                row = visible[index][0]
                choices = by_model.get(row, ())
                return choices, _effort_index(choices, focus.get(row))

            def result_for(index: int, *, save_default: bool = True) -> ModelSelection:
                choices, position = row_efforts(index)
                effort = choices[position][0] if position is not None else "default" if choices else None
                return ModelSelection(visible[index][0], effort, save_default)

            def refilter() -> None:
                nonlocal visible, selection
                folded = query.casefold()
                visible = [
                    item for item in values
                    if folded in _filter_text(item[1]).casefold()
                    or folded in item[0].casefold()
                ]
                selection = 0

            option_rows: dict[int, int] = {}

            def fragments() -> list[tuple[str, str]]:
                efforts, effort_index = row_efforts(selection)
                return format_selector_fragments(
                    title,
                    visible,
                    option_rows=option_rows,
                    selection=selection,
                    query=query,
                    width=self.columns(),
                    border_style="class:promptborder",
                    numbered=True,
                    effort_options=[label for _, label in efforts],
                    effort_index=effort_index,
                    effort_frame=animation.frame(efforts[effort_index][1] if effort_index is not None else ""),
                    model_height=self.session.output.get_size().rows - 2,
                    model_rates=model_rates,
                    accent_discounts=self._theme.enabled,
                    footer=MODEL_KEY_HINT,
                )

            def click(row, _column):
                if row in option_rows:
                    get_app().exit(result=result_for(option_rows[row]))

            control = ClickControl(fragments, click, focusable=True)

            @bindings.add("up")
            @bindings.add("c-p")
            def previous(event) -> None:
                nonlocal selection
                if visible:
                    selection = (selection - 1) % len(visible)
                    event.app.invalidate()

            @bindings.add("down")
            @bindings.add("c-n")
            @bindings.add("tab")
            def next_choice(event) -> None:
                nonlocal selection
                if visible:
                    selection = (selection + 1) % len(visible)
                    event.app.invalidate()

            @bindings.add("left")
            @bindings.add("right")
            def adjust_effort(event) -> None:
                efforts, position = row_efforts(selection)
                if efforts:
                    step = -1 if event.key_sequence[-1].key == Keys.Left else 1
                    if position is None:
                        position = 0 if step > 0 else len(efforts) - 1
                    else:
                        position = (position + step) % len(efforts)
                    focus[visible[selection][0]] = efforts[position][0]
                    event.app.invalidate()

            for digit in range(1, 10):
                def _bind_digit(num: int) -> None:
                    @bindings.add(str(num))
                    def digit_key(event) -> None:
                        nonlocal query
                        if not query and num <= len(visible):
                            event.app.exit(result=result_for(num - 1))
                            return
                        query += str(num)
                        refilter()
                        event.app.invalidate()

                _bind_digit(digit)

            @bindings.add("s")
            def session_only(event) -> None:
                nonlocal query
                if not query and visible:
                    event.app.exit(result=result_for(selection, save_default=False))
                    return
                query += "s"
                refilter()
                event.app.invalidate()

            @bindings.add("enter")
            def accept_default(event) -> None:
                if visible:
                    event.app.exit(result=result_for(selection))

            @bindings.add("escape")
            @bindings.add("c-c")
            def cancel(event) -> None:
                event.app.exit(result=None)

            @bindings.add("backspace")
            def backspace(event) -> None:
                nonlocal query
                if query:
                    query = query[:-1]
                    refilter()
                    event.app.invalidate()

            @bindings.add(Keys.Any)
            def search(event) -> None:
                nonlocal query
                if event.data and event.data.isprintable():
                    query += event.data
                    refilter()
                    event.app.invalidate()

            window = Window(control, dont_extend_height=True, wrap_lines=False)
            dialog = self._track_activity(Application(
                layout=Layout(window, focused_element=control),
                key_bindings=bindings,
                style=self.session.style,
                erase_when_done=True,
                input=self.session.input,
                output=self.session.output,
            ))
            try:
                return await dialog.run_async()
            finally:
                animation.close()

    async def choose_effort(
        self,
        title: str,
        values: list[tuple[str, str]],
        *,
        current: str | None = None,
    ) -> ModelSelection | None:
        """按 ui.md §5.5 运行 effort 档位选择器：←/→ 移动、Enter 保存默认、s 仅本会话、Esc 取消。"""

        if not values:
            return None
        async with self.pause():
            selection = _effort_index(values, current)
            bindings = KeyBindings()
            animation = EffortAnimation(self._theme.enabled)

            targets: dict[tuple[int, int], int] = {}

            def fragments() -> list[tuple[str, str]]:
                return format_effort_fragments(
                    title,
                    values,
                    selection=selection,
                    current=current,
                    width=self.columns(),
                    border_style="class:promptborder",
                    frame=animation.frame(values[selection][1] if selection is not None else ""),
                    targets=targets,
                )

            def click(row, column):
                # 顶线与标题各一行，轨道记录节点和标签的命中位置。
                index = targets.get((row - 2, column))
                if index is not None:
                    get_app().exit(result=ModelSelection(value=values[index][0], save_default=True))

            control = ClickControl(fragments, click, focusable=True)

            @bindings.add("left")
            def previous(event) -> None:
                nonlocal selection
                selection = len(values) - 1 if selection is None else (selection - 1) % len(values)
                event.app.invalidate()

            @bindings.add("right")
            def next_choice(event) -> None:
                nonlocal selection
                selection = 0 if selection is None else (selection + 1) % len(values)
                event.app.invalidate()

            @bindings.add("s")
            @bindings.add("enter")
            def accept(event) -> None:
                result = (None if selection is None else
                          ModelSelection(value=values[selection][0], save_default=event.data != "s"))
                event.app.exit(result=result)

            @bindings.add("escape")
            @bindings.add("c-c")
            def cancel(event) -> None:
                event.app.exit(result=None)

            window = Window(control, dont_extend_height=True, wrap_lines=False)
            dialog = self._track_activity(Application(
                layout=Layout(window, focused_element=control),
                key_bindings=bindings,
                style=self.session.style,
                erase_when_done=True,
                input=self.session.input,
                output=self.session.output,
            ))
            try:
                return await dialog.run_async()
            finally:
                animation.close()

    async def choose_autocompact(self, model: str, options: Mapping[str, Any]) -> str | None:
        """返回原始窗口数字、auto，取消则返回 None；仅 Enter 时保存。"""
        values = ["auto", *(str(size) for size in options["choices"])]
        selection = values.index(str(options["window"])) if options["custom"] else 0
        async with self.pause():
            bindings = KeyBindings()

            @bindings.add("left")
            @bindings.add("right")
            def move(event) -> None:
                nonlocal selection
                step = -1 if event.key_sequence[0].key == Keys.Left else 1
                selection = max(0, min(len(values) - 1, selection + step))
                event.app.invalidate()

            @bindings.add("enter")
            def apply(event) -> None:
                event.app.exit(result=values[selection])

            @bindings.add("escape")
            @bindings.add("c-c")
            def cancel(event) -> None:
                event.app.exit(result=None)

            def fragments():
                size = self.session.output.get_size()
                return format_autocompact_fragments(model=model, options=options, selection=selection,
                                                    width=size.columns, rows=size.rows)

            control = FormattedTextControl(fragments, focusable=True, show_cursor=False)
            window = Window(control, dont_extend_height=True, wrap_lines=False)
            dialog = self._track_activity(Application(
                layout=Layout(window, focused_element=control), key_bindings=bindings,
                style=self.session.style, erase_when_done=True, input=self.session.input, output=self.session.output,
            ))
            return await dialog.run_async()

    async def choose_permission(
        self,
        request: Mapping[str, Any],
        options: list[tuple[str, str]],
    ) -> str | PermissionDecision:
        """暂停主输入并在输入框位置运行统一权限对话。"""

        async with self.pause():
            if self.on_permission_dialog is not None:
                self.on_permission_dialog()
            return await run_permission_dialog(
                request,
                options,
                theme=self._theme,
                input=self.session.input,
                output=self.session.output,
                on_keypress=self._note_activity,
            )

    async def choose_plan_approval(self) -> str:
        """按 ui.md §4.7 运行计划批准三选项选择器（Esc 等同拒绝）。"""

        result = await self.choose(
            PLAN_APPROVAL_QUESTION,
            list(PLAN_APPROVAL_OPTIONS),
            border_style="class:planmode",
            numbered=True,
            filterable=False,
            escape_result="reject",
            footer=False,
        )
        return result or "reject"


class PausingNegotiator:
    def __init__(self, terminal: TerminalInput, delegate) -> None:
        self.terminal = terminal
        self.delegate = delegate

    async def negotiate(self, request):
        async with self.terminal.pause():
            with suspend_screen(exclusive=True):
                return await self.delegate.negotiate(request)


class TerminalPermissionNegotiator:
    def __init__(
        self,
        terminal: TerminalInput,
        grant_store,
        cancel_run,
        *,
        permission_mode: Callable[[], str] | None = None,
        set_permission_mode: Callable[[str], Any] | None = None,
    ) -> None:
        self.terminal = terminal
        self.store = grant_store
        self.cancel_run = cancel_run
        self._permission_mode = permission_mode
        self._set_permission_mode = set_permission_mode
        self._accept_all_edits = False

    def _current_mode(self) -> str:
        provider = self._permission_mode or getattr(self.terminal, "_permission_mode", None)
        if provider is None:
            return "acceptEdits" if self._accept_all_edits else "default"
        return str(provider() or "default")

    def _mode_setter(self) -> Callable[[str], Any] | None:
        return self._set_permission_mode or getattr(self.terminal, "_set_permission_mode", None)

    async def negotiate(self, request: dict) -> bool | PermissionDecision:
        mode = self._current_mode()
        if has_existing_permission_grant(
            self.store,
            request,
            current_permission_mode=mode,
            accept_all_edits=self._accept_all_edits,
        ):
            return True

        options, project_directory = prepare_permission_dialog(request, current_permission_mode=mode)
        if hasattr(self.terminal, "choose_permission"):
            choice = await self.terminal.choose_permission(request, options)
        else:
            description = "\n".join(
                str(value)
                for value in (request.get("reason"), request.get("path"), request.get("command"))
                if value
            )
            choice = await self.terminal.choose(
                permission_dialog_title(request), options, "reject",
                description=description.splitlines(), footer=False,
            )

        if choice is None:
            await self.cancel_run()
            return False

        granted, accepted_all = await apply_permission_decision(
            self.store,
            request,
            choice,
            set_permission_mode=self._mode_setter(),
            project_directory=project_directory,
        )
        if accepted_all:
            self._accept_all_edits = True
        return granted
