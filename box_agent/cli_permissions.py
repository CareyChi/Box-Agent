"""终端权限对话与统一授权协商（ui.md §4.8、T01 编辑确认）。"""

from __future__ import annotations

import inspect
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl

from . import cli_theme, cli_transcript
from .cli_renderer import TerminalRenderer, tool_display_name
from .tools.permissions import GrantStore
from .utils import calculate_display_width, truncate_with_ellipsis

PERMISSION_QUESTION = "Do you want to proceed?"
DIALOG_DIFF_MAX_LINES = 16
DIALOG_COMMAND_MAX_LINES = 6
DIALOG_REASON_MAX_LINES = 4
DEFAULT_DIALOG_ROWS = 24

_ESC_SEQUENCE_RE = re.compile(
    r"\x1b(?:"
    r"\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)?"
    r"|[PX^_][^\x1b]*(?:\x1b\\)?"
    r"|[ -/]*[@-~]"
    r")"
)
_C0_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _sanitize_dialog_text(text: str) -> str:
    """去除文本中的 ESC 序列与 C0 控制字符（保留换行与制表符）。"""

    normalized = text.replace("\r\n", "\n")
    stripped = _ESC_SEQUENCE_RE.sub("", normalized)
    return _C0_CONTROL_RE.sub("", stripped)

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
        if request.get("persist_rule_supported") and request.get("suggested_rule"):
            options.append(("approve_rule", "Yes, save this exact rule in local project settings"))
        options.append(
            ("reject", "No, and tell Box Agent what to do differently (esc)")
        )
        return options

    options = []
    if request.get("temporary_supported", True) is not False:
        options.append(("prompt", "Yes"))
    if request.get("persistent_supported", True) is not False:
        options.append(("session", "Yes, and don't ask again this session"))
    if request.get("persist_rule_supported") and request.get("suggested_rule"):
        options.append(("approve_rule", "Yes, save this exact rule in local project settings"))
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


def _wrap_option_label(text: str, max_width: int) -> list[str]:
    """按显示宽度折行选项文案，优先按空格词边界折行，超长词与 CJK 按显示宽度折行。"""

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
        words = raw_line.split(" ")
        current = ""
        current_w = 0
        for word in words:
            word_w = calculate_display_width(word)
            if not current:
                if word_w <= max_width:
                    current = word
                    current_w = word_w
                else:
                    chunks = _wrap_plain_text(word, max_width)
                    wrapped.extend(chunks[:-1])
                    current = chunks[-1]
                    current_w = calculate_display_width(current)
            elif current_w + 1 + word_w <= max_width:
                current = f"{current} {word}"
                current_w += 1 + word_w
            else:
                wrapped.append(current)
                if word_w <= max_width:
                    current = word
                    current_w = word_w
                else:
                    chunks = _wrap_plain_text(word, max_width)
                    wrapped.extend(chunks[:-1])
                    current = chunks[-1]
                    current_w = calculate_display_width(current)
        if current or not wrapped:
            wrapped.append(current)
    return wrapped or [""]


def _fit_section_budgets(natural_counts: list[int], total_budget: int) -> list[int]:
    """在总行数预算内压缩各正文区段行数，优先压缩行数最多的区段。"""

    budgets = list(natural_counts)
    excess = sum(budgets) - max(0, total_budget)
    while excess > 0:
        max_val = max(budgets, default=0)
        if max_val <= 0:
            break
        idx = budgets.index(max_val)
        budgets[idx] -= 1
        excess -= 1
    return budgets


def _apply_section_budget(
    items: list[list[tuple[str, str]]],
    budget: int,
    *,
    default_cap: int,
    show_ellipsis: bool = True,
) -> list[list[tuple[str, str]]]:
    """按分配到的行数预算裁剪区段，超限时在末行使用既有省略号样式标注。"""

    if budget <= 0 or not items:
        return []
    if not show_ellipsis:
        return items[: min(default_cap, budget)]
    if len(items) <= min(default_cap, budget):
        return items
    if budget == 1:
        return [[("class:inactive", f"  … +{len(items)} more lines")]]
    visible_count = min(default_cap, budget - 1)
    hidden = len(items) - visible_count
    return [*items[:visible_count], [("class:inactive", f"  … +{hidden} more lines")]]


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
    rows: int = DEFAULT_DIALOG_ROWS,
    theme: cli_theme.Theme | None = None,
) -> list[tuple[str, str]]:
    """按 ui.md §4.8 构造权限对话的圆角边框片段。"""

    box_width = max(10, width)
    inner_width = max(4, box_width - 4)
    body_width = max(4, inner_width - 2)
    effective_rows = rows if isinstance(rows, int) and rows > 0 else DEFAULT_DIALOG_ROWS
    max_total_lines = max(1, effective_rows - 2)
    max_inner_lines = max(0, max_total_lines - 2)
    resolved_theme = theme or cli_theme.resolve_theme("auto")

    title = _sanitize_dialog_text(permission_dialog_title(request)).replace("\n", " ")
    top_lines: list[list[tuple[str, str]]] = [[("class:permission bold", title)]]
    body_sections: list[tuple[list[list[tuple[str, str]]], int, bool]] = []

    if is_workspace_edit_request(request):
        op_label = workspace_edit_operation_label(request)
        path = _sanitize_dialog_text(str(request.get("path") or "")).replace("\n", " ")
        header = f"  {op_label}: {path}" if path else f"  {op_label}"
        top_lines.append([("class:text bold", header)])
        diff_text = request.get("diff")
        if isinstance(diff_text, str) and diff_text.strip():
            clean_diff = _sanitize_dialog_text(diff_text)
            if clean_diff.strip():
                renderer = TerminalRenderer(theme=resolved_theme, width=body_width)
                diff_lines, _, _ = renderer.format_diff_lines(
                    "", "", unified_diff_text=clean_diff
                )
                if diff_lines:
                    body_sections.append((
                        [[("", "  "), *_ansi_line_to_fragments(diff_line)] for diff_line in diff_lines],
                        DIALOG_DIFF_MAX_LINES,
                        True,
                    ))
    else:
        command = _sanitize_dialog_text(str(request.get("command") or "")).strip()
        if command:
            cmd_lines = _wrap_plain_text(command, body_width)
            body_sections.append((
                [[("class:text", "  " + seg)] for seg in cmd_lines],
                DIALOG_COMMAND_MAX_LINES,
                True,
            ))

        path = _sanitize_dialog_text(str(request.get("path") or "")).strip()
        if path:
            path_lines = _wrap_plain_text(path, body_width)[:2]
            body_sections.append((
                [[("class:text", "  " + seg)] for seg in path_lines],
                2,
                False,
            ))

        url = _sanitize_dialog_text(str(request.get("url") or "")).strip()
        if url:
            url_lines = _wrap_plain_text(url, body_width)[:2]
            body_sections.append((
                [[("class:text", "  " + seg)] for seg in url_lines],
                2,
                False,
            ))

    reason = _sanitize_dialog_text(str(request.get("reason") or "")).strip()
    if reason:
        reason_lines = _wrap_plain_text(reason, body_width)
        body_sections.append((
            [[("class:inactive", "  " + seg)] for seg in reason_lines],
            DIALOG_REASON_MAX_LINES,
            True,
        ))

    footer_lines: list[list[tuple[str, str]]] = [
        [],
        [("class:text", PERMISSION_QUESTION)],
    ]

    clamped = min(max(0, selected_index), max(0, len(options) - 1))
    for idx, (_, label) in enumerate(options):
        num = idx + 1
        prefix = f"❯ {num}. " if idx == clamped else f"  {num}. "
        prefix_width = calculate_display_width(prefix)
        indent = " " * prefix_width
        label_width = max(1, inner_width - prefix_width)
        wrapped_label = _wrap_option_label(label, label_width)
        style = "class:suggestion" if idx == clamped else "class:text"
        for seg_idx, seg in enumerate(wrapped_label):
            if seg_idx == 0:
                if idx == clamped:
                    footer_lines.append([
                        ("[SetCursorPosition]", ""),
                        (style, f"{prefix}{seg}"),
                    ])
                else:
                    footer_lines.append([(style, f"{prefix}{seg}")])
            else:
                footer_lines.append([(style, f"{indent}{seg}")])

    natural_counts = [
        (len(items) if (not show_ellipsis or len(items) <= cap) else cap + 1)
        for items, cap, show_ellipsis in body_sections
    ]
    body_budget = max(0, max_inner_lines - len(top_lines) - len(footer_lines))
    budgets = _fit_section_budgets(natural_counts, body_budget)

    lines: list[list[tuple[str, str]]] = list(top_lines)
    for (items, cap, show_ellipsis), budget in zip(body_sections, budgets):
        lines.extend(
            _apply_section_budget(
                items,
                budget,
                default_cap=cap,
                show_ellipsis=show_ellipsis,
            )
        )
    lines.extend(footer_lines)

    return render_bordered_box(lines, width=box_width, border_style="class:permission")


async def run_permission_dialog(
    request: Mapping[str, Any],
    options: list[tuple[str, str]],
    *,
    theme: cli_theme.Theme | None = None,
    input=None,
    output=None,
    on_keypress: Callable[[Any], None] | None = None,
) -> str:
    """在输入框位置运行统一权限对话，返回选中项 ID（Esc 等同拒绝）。"""

    if not options:
        return "reject"

    # 视图打开时先关闭记录视图，再显示对话（ui.md §4.10）。
    await cli_transcript.close_active_view()

    resolved_theme = theme or cli_theme.resolve_theme("auto", stream=output)
    selection = 0
    bindings = KeyBindings()

    def current_size() -> tuple[int, int]:
        size_output = output if output is not None else app.output
        cols = 80
        rows = DEFAULT_DIALOG_ROWS
        try:
            size = size_output.get_size()
        except Exception:
            return cols, rows
        raw_cols = getattr(size, "columns", None)
        raw_rows = getattr(size, "rows", None)
        if isinstance(raw_cols, int) and raw_cols > 0:
            cols = max(10, raw_cols)
        if isinstance(raw_rows, int) and raw_rows > 0:
            rows = raw_rows
        return cols, rows

    def get_fragments() -> list[tuple[str, str]]:
        cols, rows = current_size()
        return format_permission_dialog_fragments(
            request,
            options,
            selected_index=selection,
            width=cols,
            rows=rows,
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
    if on_keypress is not None:
        # 对话内的每次按键同样记为用户活动（ui.md §5.7）
        app.key_processor.before_key_press += on_keypress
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

    if scope == "tool_rule":
        return False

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
    if request.get("scope") == "tool_rule":
        return choice == "prompt", False
    if choice == "approve_rule":
        from .tools.engine.execution import approve_permission_rule
        return await approve_permission_rule(request), False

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
