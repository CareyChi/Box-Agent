"""终端权限对话与统一授权协商（ui.md §4.8、T01 编辑确认）。"""

from __future__ import annotations

import inspect
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl

from . import cli_theme
from .cli_renderer import TerminalRenderer, tool_display_name
from .tools.permissions import GrantStore
from .utils import calculate_display_width, truncate_with_ellipsis

PERMISSION_QUESTION = "Do you want to proceed?"
DIALOG_DIFF_MAX_LINES = 16
DIALOG_COMMAND_MAX_LINES = 6
DIALOG_REASON_MAX_LINES = 4

_OPERATION_LABELS: dict[str, str] = {
    "create": "Create",
    "edit": "Update",
    "update": "Update",
    "append": "Append",
}


def is_workspace_edit_request(request: Mapping[str, Any]) -> bool:
    """判断权限请求是否为 T01 工作区编辑确认（workspace_edit）。"""

    return (
        request.get("requested_scope") == "workspace_edit"
        or request.get("scope") == "workspace_edit"
    )


def workspace_edit_operation_label(request: Mapping[str, Any]) -> str:
    """把 workspace_edit 的 operation 映射为展示用操作类型。"""

    raw = str(request.get("operation") or "edit").strip().lower()
    return _OPERATION_LABELS.get(raw, "Update")


def permission_dialog_title(request: Mapping[str, Any]) -> str:
    """按 ui.md §4.8 确定权限对话标题。"""

    if is_workspace_edit_request(request):
        op = str(request.get("operation") or "edit").strip().lower()
        return "Create file" if op == "create" else "Edit file"

    tool_name = str(request.get("tool_name") or "").strip()
    server_name = request.get("server_name")
    tool_id = request.get("tool_id")
    scope = str(request.get("scope") or "").strip()
    requested_scope = str(request.get("requested_scope") or "").strip()

    if request.get("command") or requested_scope == "dangerous_command" or tool_name == "bash":
        return "Bash command"
    if tool_name in {"web_fetch", "web_extract"} or scope == "network":
        return "Fetch"
    if tool_name or server_name:
        return tool_display_name(
            tool_name or str(server_name),
            server_name=server_name if isinstance(server_name, str) else None,
            tool_id=tool_id if isinstance(tool_id, str) else None,
        )
    if scope == "filesystem" and requested_scope in {"write", "edit", "create"}:
        op = str(request.get("operation") or requested_scope).strip().lower()
        return "Create file" if op == "create" else "Edit file"
    return requested_scope or scope or "Permission"


def permission_dialog_options(
    request: Mapping[str, Any],
    *,
    current_permission_mode: str = "default",
) -> list[tuple[str, str]]:
    """按 ui.md §4.8 与当前权限模式生成权限对话选项。"""

    if is_workspace_edit_request(request):
        options: list[tuple[str, str]] = [("prompt", "Yes")]
        if current_permission_mode != "acceptEdits":
            options.append(
                ("accept_edits", "Yes, allow all edits during this session (shift+tab)")
            )
        options.append(
            ("reject", "No, and tell Box Agent what to do differently (esc)")
        )
        return options

    options = []
    if request.get("temporary_supported", True) is not False:
        options.append(("prompt", "Yes"))
    if request.get("persistent_supported", True) is not False:
        options.append(("session", "Yes, and don't ask again this session"))
    options.append(("reject", "No, and tell Box Agent what to do differently (esc)"))
    return options


def _truncate_styled_fragments(
    fragments: list[tuple[str, str]],
    max_width: int,
) -> list[tuple[str, str]]:
    """按终端显示宽度截断带样式的片段列表，保留光标定位标记。"""

    if max_width <= 0:
        return []
    total = sum(calculate_display_width(text) for _, text in fragments)
    if total <= max_width:
        return list(fragments)
    ellipsis = "…"
    ellipsis_w = calculate_display_width(ellipsis)
    if max_width <= ellipsis_w:
        markers = [(s, t) for s, t in fragments if s == "[SetCursorPosition]"]
        plain = "".join(t for s, t in fragments if s != "[SetCursorPosition]")
        style = next((s for s, _ in fragments if s != "[SetCursorPosition]"), "")
        return [*markers, (style, truncate_with_ellipsis(plain, max_width))]

    budget = max_width - ellipsis_w
    result: list[tuple[str, str]] = []
    used = 0
    last_style = ""
    for style, text in fragments:
        if style == "[SetCursorPosition]":
            result.append((style, text))
            continue
        last_style = style
        chunk: list[str] = []
        for ch in text:
            ch_w = calculate_display_width(ch)
            if used + ch_w > budget:
                if chunk:
                    result.append((style, "".join(chunk)))
                result.append((style, ellipsis))
                return result
            chunk.append(ch)
            used += ch_w
        if chunk:
            result.append((style, "".join(chunk)))
    result.append((last_style, ellipsis))
    return result


def _wrap_plain_text(text: str, max_width: int) -> list[str]:
    """按显示宽度折行纯文本，兼容 CJK 宽字符。"""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if max_width <= 0:
        return [""]
    wrapped: list[str] = []
    for raw_line in normalized.split("\n"):
        if not raw_line:
            wrapped.append("")
            continue
        if calculate_display_width(raw_line) <= max_width:
            wrapped.append(raw_line)
            continue
        buf: list[str] = []
        used = 0
        for ch in raw_line:
            ch_w = calculate_display_width(ch)
            if used + ch_w > max_width and buf:
                wrapped.append("".join(buf))
                buf = [ch]
                used = ch_w
            else:
                buf.append(ch)
                used += ch_w
        if buf:
            wrapped.append("".join(buf))
    return wrapped or [""]


def render_bordered_box(
    lines: list[list[tuple[str, str]]],
    *,
    width: int,
    border_style: str,
) -> list[tuple[str, str]]:
    """按给定宽度与边框令牌渲染圆角边框列表（`╭─╮│╰─╯`）。"""

    box_width = max(10, width)
    inner_width = max(4, box_width - 4)
    result: list[tuple[str, str]] = [
        (border_style, "╭" + "─" * (box_width - 2) + "╮"),
        ("", "\n"),
    ]
    for line in lines:
        clipped = _truncate_styled_fragments(line, inner_width)
        line_w = sum(calculate_display_width(text) for _, text in clipped)
        pad = max(0, inner_width - line_w)
        result.append((border_style, "│ "))
        result.extend(clipped)
        if pad:
            result.append(("", " " * pad))
        result.append((border_style, " │"))
        result.append(("", "\n"))
    result.append((border_style, "╰" + "─" * (box_width - 2) + "╯"))
    return result


def _ansi_line_to_fragments(line: str) -> list[tuple[str, str]]:
    return [(item[0], item[1]) for item in to_formatted_text(ANSI(line))]


def format_permission_dialog_fragments(
    request: Mapping[str, Any],
    options: list[tuple[str, str]],
    *,
    selected_index: int = 0,
    width: int = 80,
    theme: cli_theme.Theme | None = None,
) -> list[tuple[str, str]]:
    """按 ui.md §4.8 构造权限对话的圆角边框片段。"""

    box_width = max(10, width)
    inner_width = max(4, box_width - 4)
    body_width = max(4, inner_width - 2)
    resolved_theme = theme or cli_theme.resolve_theme("auto")

    lines: list[list[tuple[str, str]]] = []
    title = permission_dialog_title(request)
    lines.append([("class:permission bold", title)])

    if is_workspace_edit_request(request):
        op_label = workspace_edit_operation_label(request)
        path = str(request.get("path") or "")
        header = f"  {op_label}: {path}" if path else f"  {op_label}"
        lines.append([("class:text bold", header)])
        diff_text = request.get("diff")
        if isinstance(diff_text, str) and diff_text.strip():
            renderer = TerminalRenderer(theme=resolved_theme, width=body_width)
            diff_lines, _, _ = renderer.format_diff_lines(
                "", "", unified_diff_text=diff_text
            )
            visible_diff = diff_lines[:DIALOG_DIFF_MAX_LINES]
            for diff_line in visible_diff:
                lines.append([("", "  "), *_ansi_line_to_fragments(diff_line)])
            hidden = len(diff_lines) - len(visible_diff)
            if hidden > 0:
                lines.append([("class:inactive", f"  … +{hidden} more lines")])
    else:
        command = str(request.get("command") or "").strip()
        if command:
            cmd_lines = _wrap_plain_text(command, body_width)
            visible_cmd = cmd_lines[:DIALOG_COMMAND_MAX_LINES]
            for seg in visible_cmd:
                lines.append([("class:text", "  " + seg)])
            hidden_cmd = len(cmd_lines) - len(visible_cmd)
            if hidden_cmd > 0:
                lines.append([("class:inactive", f"  … +{hidden_cmd} more lines")])

        path = str(request.get("path") or "").strip()
        if path:
            for seg in _wrap_plain_text(path, body_width)[:2]:
                lines.append([("class:text", "  " + seg)])

        url = str(request.get("url") or "").strip()
        if url:
            for seg in _wrap_plain_text(url, body_width)[:2]:
                lines.append([("class:text", "  " + seg)])

    reason = str(request.get("reason") or "").strip()
    if reason:
        reason_lines = _wrap_plain_text(reason, body_width)
        visible_reason = reason_lines[:DIALOG_REASON_MAX_LINES]
        for seg in visible_reason:
            lines.append([("class:inactive", "  " + seg)])
        hidden_reason = len(reason_lines) - len(visible_reason)
        if hidden_reason > 0:
            lines.append([("class:inactive", f"  … +{hidden_reason} more lines")])

    lines.append([])
    lines.append([("class:text", PERMISSION_QUESTION)])

    clamped = min(max(0, selected_index), max(0, len(options) - 1))
    for idx, (_, label) in enumerate(options):
        num = idx + 1
        if idx == clamped:
            lines.append([
                ("[SetCursorPosition]", ""),
                ("class:suggestion", f"❯ {num}. {label}"),
            ])
        else:
            lines.append([("class:text", f"  {num}. {label}")])

    return render_bordered_box(lines, width=box_width, border_style="class:permission")


async def run_permission_dialog(
    request: Mapping[str, Any],
    options: list[tuple[str, str]],
    *,
    theme: cli_theme.Theme | None = None,
    input=None,
    output=None,
) -> str:
    """在输入框位置运行统一权限对话，返回选中项 ID（Esc 等同拒绝）。"""

    if not options:
        return "reject"

    resolved_theme = theme or cli_theme.resolve_theme("auto", stream=output)
    selection = 0
    bindings = KeyBindings()

    def current_width() -> int:
        if output is not None:
            return max(10, output.get_size().columns)
        return max(10, app.output.get_size().columns)

    def get_fragments() -> list[tuple[str, str]]:
        return format_permission_dialog_fragments(
            request,
            options,
            selected_index=selection,
            width=current_width(),
            theme=resolved_theme,
        )

    control = FormattedTextControl(get_fragments, focusable=True)

    @bindings.add("up")
    @bindings.add("c-p")
    def previous(event) -> None:
        nonlocal selection
        selection = (selection - 1) % len(options)
        event.app.invalidate()

    @bindings.add("down")
    @bindings.add("c-n")
    @bindings.add("tab")
    def next_option(event) -> None:
        nonlocal selection
        selection = (selection + 1) % len(options)
        event.app.invalidate()

    for digit in range(1, min(len(options), 9) + 1):
        def _bind_digit(target_index: int) -> None:
            @bindings.add(str(target_index + 1))
            def direct_select(event) -> None:
                event.app.exit(result=options[target_index][0])

        _bind_digit(digit - 1)

    if any(option_id == "accept_edits" for option_id, _ in options):
        @bindings.add("s-tab")
        def select_accept_edits(event) -> None:
            event.app.exit(result="accept_edits")

    @bindings.add("enter")
    def confirm(event) -> None:
        event.app.exit(result=options[selection][0])

    @bindings.add("escape")
    @bindings.add("c-c")
    def reject(event) -> None:
        event.app.exit(result="reject")

    window = Window(control, dont_extend_height=True, wrap_lines=False)
    app = Application(
        layout=Layout(window, focused_element=control),
        key_bindings=bindings,
        style=resolved_theme.style(),
        erase_when_done=True,
        input=input,
        output=output,
    )
    result = await app.run_async()
    return result if isinstance(result, str) else "reject"


def has_existing_permission_grant(
    store: GrantStore,
    request: Mapping[str, Any],
    *,
    current_permission_mode: str = "default",
    accept_all_edits: bool = False,
) -> bool:
    """检查本次权限请求是否已具备有效授权（含目录授权与 acceptEdits 模式）。"""

    scope = request.get("scope", "")
    requested_scope = request.get("requested_scope", "")
    path = request.get("path", "")

    if is_workspace_edit_request(request):
        if current_permission_mode == "acceptEdits" or accept_all_edits:
            return True
        return store.has_grant("workspace_edit", "workspace_edit")

    if scope == "filesystem" and path:
        try:
            target = Path(path).expanduser().resolve()
        except (OSError, RuntimeError):
            target = None
        if target is not None and store.has_filesystem_dir_grant(target):
            return True
        return False

    if scope != "safety" and store.has_grant(scope, requested_scope):
        return True
    return False


async def apply_permission_decision(
    store: GrantStore,
    request: Mapping[str, Any],
    choice: str,
    *,
    set_permission_mode: Callable[[str], Any] | None = None,
) -> tuple[bool, bool]:
    """根据用户选择写入授权或切换权限模式，返回 (是否放行, 是否开启会话全部编辑)。"""

    if choice == "reject":
        return False, False

    if choice == "accept_edits":
        if set_permission_mode is not None:
            result = set_permission_mode("acceptEdits")
            if inspect.isawaitable(result):
                await result
        store.add_grant("workspace_edit", "workspace_edit", "session")
        return True, True

    scope = request.get("scope", "")
    requested_scope = request.get("requested_scope", "")
    path = request.get("path", "")

    if is_workspace_edit_request(request):
        return True, False

    if scope == "filesystem" and path:
        grant_dir = _derive_grant_dir(path)
        if grant_dir is None:
            return False, False
        store.add_filesystem_dir_grant(grant_dir, choice)
        return True, False

    if scope != "safety":
        store.add_grant(scope, requested_scope, choice)
    return True, False


class CLIPermissionNegotiator:
    """独立终端权限协商器，与 TerminalPermissionNegotiator 共用同一套权限对话。"""

    def __init__(
        self,
        grant_store: GrantStore,
        *,
        permission_mode: Callable[[], str] | None = None,
        set_permission_mode: Callable[[str], Any] | None = None,
        theme: str | cli_theme.Theme = "auto",
        input=None,
        output=None,
    ) -> None:
        self._store = grant_store
        self._permission_mode = permission_mode
        self._set_permission_mode = set_permission_mode
        self._theme = (
            theme
            if isinstance(theme, cli_theme.Theme)
            else cli_theme.resolve_theme(theme, stream=output)
        )
        self._input = input
        self._output = output
        self._accept_all_edits = False

    def _current_mode(self) -> str:
        if self._permission_mode is None:
            return "acceptEdits" if self._accept_all_edits else "default"
        return str(self._permission_mode() or "default")

    async def negotiate(self, permission_request: dict) -> bool:
        mode = self._current_mode()
        if has_existing_permission_grant(
            self._store,
            permission_request,
            current_permission_mode=mode,
            accept_all_edits=self._accept_all_edits,
        ):
            return True

        # 非交互输入（无头或 stdin 非 TTY 且未注入测试输入）不弹对话，直接拒绝。
        if self._input is None and not sys.stdin.isatty():
            return False

        options = permission_dialog_options(
            permission_request,
            current_permission_mode=mode,
        )
        choice = await run_permission_dialog(
            permission_request,
            options,
            theme=self._theme,
            input=self._input,
            output=self._output,
        )
        granted, accepted_all = await apply_permission_decision(
            self._store,
            permission_request,
            choice,
            set_permission_mode=self._set_permission_mode,
        )
        if accepted_all:
            self._accept_all_edits = True
        return granted


def _derive_grant_dir(path: str) -> Path | None:
    """Return the directory that should be opened by a filesystem grant.

    For an existing directory, that directory itself; otherwise the
    parent of the resolved target. ``None`` if the path cannot be
    resolved (rare — bad characters or filesystem error).
    """
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        return None
    if resolved.is_dir():
        return resolved
    return resolved.parent
