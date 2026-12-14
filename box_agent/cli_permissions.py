"""终端权限对话与统一授权协商（ui.md §4.8、T01 编辑确认）。"""

from __future__ import annotations

import inspect
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import Layout, Window

from . import cli_theme, cli_transcript
from .cli_renderer import TerminalRenderer, tool_display_name
from .cli_screen import ClickControl, prepare_dialog
from .directory_permissions import permission_directory, save_directory_permission
from .tools.engine.execution import permission_tool_identity
from .tools.permissions import GrantStore, PermissionDecision
from .utils import calculate_display_width, truncate_with_ellipsis

PERMISSION_QUESTION = "Do you want to proceed?"
DIALOG_DIFF_MAX_LINES = 16
DIALOG_COMMAND_MAX_LINES = 6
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

    # 路径访问的 requested_scope 是授权范围（如 user_home），不是发起调用的工具。
    name, server, identifier = permission_tool_identity(request) or ("", None, None)
    tool_name = str(name or request.get("tool_name") or "").strip()
    server_name = server or request.get("server_name")
    tool_id = identifier or request.get("tool_id")
    scope = str(request.get("scope") or "").strip()
    requested_scope = str(request.get("requested_scope") or "").strip()

    if tool_name == "bash":
        return "Bash command"
    if tool_name:
        if not isinstance(server_name, str) or not server_name.strip():
            match = re.fullmatch(r"mcp__(.+?)__.+", tool_name)
            server_name = match[1] if match else None
        return tool_display_name(
            tool_name, server_name=server_name,
            tool_id=tool_id if isinstance(tool_id, str) else None,
        )
    if isinstance(tool_id, str) and re.fullmatch(r"mcp:[^/\s]+/\S.*", tool_id):
        return tool_display_name("", tool_id=tool_id)
    if request.get("command") or requested_scope == "dangerous_command":
        return "Bash command"
    if scope == "network":
        return "Fetch"
    if scope == "filesystem":
        op = str(request.get("operation") or requested_scope).strip().lower()
        if op == "read":
            return "Read"
        if op in {"write", "edit", "update", "append", "create"}:
            return "Create file" if op == "create" else "Edit file"
    return "Permission"


def permission_dialog_options(
    request: Mapping[str, Any],
    *,
    current_permission_mode: str = "default",
) -> list[tuple[str, str]]:
    """按 ui.md §4.8 与当前权限模式生成权限对话选项。"""

    options, _ = prepare_permission_dialog(request, current_permission_mode=current_permission_mode)
    return options


def prepare_permission_dialog(
    request: Mapping[str, Any],
    *,
    current_permission_mode: str = "default",
) -> tuple[list[tuple[str, str]], Path | None]:
    """仅在显示项目目录授权选项时，随选项保留用户看到的目录。"""

    if is_workspace_edit_request(request):
        options: list[tuple[str, str]] = [("prompt", "Yes")]
        if current_permission_mode != "acceptEdits":
            options.append(
                ("accept_edits", "Yes, allow all edits during this session (shift+tab)")
            )
        if request.get("persist_rule_supported") and request.get("suggested_rule"):
            options.append(("approve_rule", "Yes, save this exact rule in local project settings"))
        options.append(("reject", "No"))
        return options, None

    options = []
    directory = None
    if request.get("temporary_supported", True) is not False:
        options.append(("prompt", "Yes"))
    if request.get("persistent_supported", True) is not False:
        label = "Yes, and don't ask again this session"
        directory = permission_directory(request)
        if directory is not None:
            label = f"Yes, and always allow access to {directory} from this project"
        options.append(("session", label))
    if request.get("persist_rule_supported") and request.get("suggested_rule"):
        options.append(("approve_rule", "Yes, save this exact rule in local project settings"))
    options.append(("reject", "No"))
    return options, directory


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
        return [[("class:inactive", f" … +{len(items)} more lines")]]
    visible_count = min(default_cap, budget - 1)
    hidden = len(items) - visible_count
    return [*items[:visible_count], [("class:inactive", f" … +{hidden} more lines")]]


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


def _feedback_line(document: Document, width: int) -> list[tuple[str, str]]:
    """在选项文字下方横向滚动，始终给编辑光标留一列。"""

    indent = " " * 6
    room = max(1, width - len(indent) - 1)
    left = document.text_before_cursor
    if calculate_display_width(left) > room:
        left = truncate_with_ellipsis(left[::-1], room)[::-1]
    right = truncate_with_ellipsis(document.text_after_cursor, room - calculate_display_width(left))
    return [("", indent), ("class:text", left), ("[SetCursorPosition]", ""), ("class:text", right)]


def format_permission_dialog_fragments(
    request: Mapping[str, Any],
    options: list[tuple[str, str]],
    *,
    selected_index: int = 0,
    width: int = 80,
    rows: int = DEFAULT_DIALOG_ROWS,
    theme: cli_theme.Theme | None = None,
    feedback: Document | None = None,
    option_rows: dict[int, int] | None = None,
) -> list[tuple[str, str]]:
    """按 ui.md §4.8 绘制无侧框的权限对话，记录折行后的可点击选项。"""

    width = max(10, width)
    body_width = width - 1
    effective_rows = rows if isinstance(rows, int) and rows > 0 else DEFAULT_DIALOG_ROWS
    title = _sanitize_dialog_text(permission_dialog_title(request)).replace("\n", " ").strip() or "Permission"
    reason = _sanitize_dialog_text(str(request.get("reason") or "")).strip().replace("\n", " ")
    lines: list[list[tuple[str, str]]] = [
        [("class:permission", "─" * width)],
        [("class:permission bold", f" {title}")],
    ]
    if reason:
        lines.append([("class:inactive", f" {reason}")])
    lines.append([])
    sections: list[tuple[list[list[tuple[str, str]]], int, bool]] = []
    for field, cap in (("command", DIALOG_COMMAND_MAX_LINES), ("path", 2), ("url", 2)):
        content = _sanitize_dialog_text(str(request.get(field) or "")).strip().expandtabs(4)
        if content:
            parts = _wrap_plain_text(content, body_width)
            sections.append(([[("class:text", " " + part)] for part in parts], cap, True))

    diff = request.get("diff")
    if is_workspace_edit_request(request) and isinstance(diff, str) and diff.strip():
        renderer = TerminalRenderer(theme=theme or cli_theme.resolve_theme("auto"), width=width)
        diff_lines, _, _ = renderer.format_diff_lines(
            "", "", unified_diff_text=_sanitize_dialog_text(diff), max_width=body_width)
        sections.append(([[("", " "), *_ansi_line_to_fragments(line)] for line in diff_lines],
                         DIALOG_DIFF_MAX_LINES, True))

    footer: list[list[tuple[str, str]]] = [[], [("class:text", f" {PERMISSION_QUESTION}")]]
    selected = min(max(0, selected_index), max(0, len(options) - 1))
    hits: dict[int, int] = {}
    for index, (key, label) in enumerate(options):
        current = index == selected
        editing = current and feedback is not None
        if editing:
            label = ("No, and tell Box what to do differently" if key == "reject"
                     else "Yes, and tell Box what to do next")
        style = "class:suggestion" if current else "class:text"
        prefix = " ❯ " if current else "   "
        number = f"{index + 1}. "
        indent = " " * (len(prefix) + len(number))
        clean = _sanitize_dialog_text(label).replace("\n", " ")
        for row, part in enumerate(_wrap_option_label(clean, width - len(indent))):
            hits[len(footer)] = index
            if row:
                footer.append([("", indent), (style, part)])
            else:
                line = [(style, prefix), ("class:inactive", number), (style, part)]
                if current and not editing:
                    line.insert(0, ("[SetCursorPosition]", ""))
                footer.append(line)
        if current and feedback is not None:
            hits[len(footer)] = index
            footer.append(_feedback_line(feedback, width))
    footer.append([])
    hint = "esc to cancel" if feedback is not None else "tab to amend · esc to cancel"
    footer.extend([("class:inactive", " " + part)] for part in _wrap_option_label(hint, body_width))

    if sections:
        divider = [("class:subtle", "╌" * width)]
        counts = [min(len(items), cap + 1) for items, cap, _ in sections]
        # 矮终端先让出装饰与留白，绝不能只显示同意选项却看不见要执行的内容。
        minimum = min(2, sum(counts))
        room = effective_rows - 2 - len(lines) - len(footer)
        dividers = room >= minimum + 2
        if room < minimum:
            lines.pop()
            footer.pop(0)
            hits = {row - 1: index for row, index in hits.items()}
            room += 2
        if dividers:
            lines.append(divider)
            room -= 2
        if room < sum(min(2, count) for count in counts):
            lines.append(sections[0][0][0])
            hidden = sum(len(items) for items, _, _ in sections) - 1
            if hidden:
                lines.append([("class:inactive", f" … +{hidden} more lines")])
        else:
            budgets = _fit_section_budgets(counts, room)
            for (items, cap, ellipsis), budget in zip(sections, budgets):
                lines.extend(_apply_section_budget(items, budget, default_cap=cap, show_ellipsis=ellipsis))
        if dividers:
            lines.append(divider)
    if option_rows is not None:
        option_rows.clear()
        option_rows.update({len(lines) + row: index for row, index in hits.items()})
    lines.extend(footer)

    result: list[tuple[str, str]] = []
    for index, line in enumerate(lines):
        if index:
            result.append(("", "\n"))
        result.extend(_truncate_styled_fragments(line, width))
    return result


async def run_permission_dialog(
    request: Mapping[str, Any],
    options: list[tuple[str, str]],
    *,
    theme: cli_theme.Theme | None = None,
    input=None,
    output=None,
    on_keypress: Callable[[Any], None] | None = None,
) -> str | PermissionDecision:
    """普通选择返回选项 ID；提交非空补充说明时返回单次决定。"""

    if not options:
        return "reject"

    # 视图打开时先关闭记录视图，再显示对话（ui.md §4.10）。
    await cli_transcript.close_active_view()

    resolved_theme = theme or cli_theme.resolve_theme("auto", stream=output)
    selection = 0
    bindings = KeyBindings()
    amendment = Buffer(multiline=False)
    amending = False
    editing = Condition(lambda: amending)
    option_rows: dict[int, int] = {}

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
            feedback=amendment.document if amending else None,
            option_rows=option_rows,
        )

    def click(row: int, column: int) -> None:
        if not amending and row in option_rows:
            app.exit(result=options[option_rows[row]][0])

    control = ClickControl(get_fragments, click, focusable=True)

    @bindings.add("up", filter=~editing)
    @bindings.add("c-p", filter=~editing)
    def previous(event) -> None:
        nonlocal selection
        selection = (selection - 1) % len(options)
        event.app.invalidate()

    @bindings.add("down", filter=~editing)
    @bindings.add("c-n", filter=~editing)
    def next_option(event) -> None:
        nonlocal selection
        selection = (selection + 1) % len(options)
        event.app.invalidate()

    for digit in range(1, min(len(options), 9) + 1):
        def _bind_digit(target_index: int) -> None:
            @bindings.add(str(target_index + 1), filter=~editing)
            def direct_select(event) -> None:
                event.app.exit(result=options[target_index][0])

        _bind_digit(digit - 1)

    if any(option_id == "accept_edits" for option_id, _ in options):
        @bindings.add("s-tab", filter=~editing)
        def select_accept_edits(event) -> None:
            event.app.exit(result="accept_edits")

    @bindings.add("tab")
    def amend(event) -> None:
        nonlocal amending
        if options[selection][0] in {"prompt", "reject"}:
            amending = True

    @bindings.add(Keys.Any, filter=editing)
    def insert(event) -> None:
        if event.data.isprintable():
            amendment.insert_text(event.data)

    @bindings.add(Keys.BracketedPaste, filter=editing)
    def paste(event) -> None:
        text = _sanitize_dialog_text(event.data).replace("\n", " ").replace("\t", " ")
        amendment.insert_text(text)

    @bindings.add("left", filter=editing)
    def left(event) -> None:
        amendment.cursor_left()

    @bindings.add("right", filter=editing)
    def right(event) -> None:
        amendment.cursor_right()

    @bindings.add("backspace", filter=editing)
    def backspace(event) -> None:
        amendment.delete_before_cursor()

    @bindings.add("delete", filter=editing)
    def delete(event) -> None:
        amendment.delete()

    @bindings.add("home", filter=editing)
    def home(event) -> None:
        amendment.cursor_position = 0

    @bindings.add("end", filter=editing)
    def end(event) -> None:
        amendment.cursor_position = len(amendment.text)

    @bindings.add("enter")
    def confirm(event) -> None:
        option = options[selection][0]
        if amending and amendment.text.strip():
            event.app.exit(result=PermissionDecision(allowed=option == "prompt", feedback=amendment.text))
        else:
            event.app.exit(result=option)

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
    prepare_dialog(app)
    result = await app.run_async()
    return result if isinstance(result, (str, PermissionDecision)) else "reject"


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
    choice: str | PermissionDecision,
    *,
    set_permission_mode: Callable[[str], Any] | None = None,
    project_directory: Path | None = None,
) -> tuple[bool | PermissionDecision, bool]:
    """说明仅用于单次应答；只有终端展示的项目目录选项才持久化目录。"""

    if isinstance(choice, PermissionDecision):
        # Tab 只修改单次允许与拒绝，不扩大授权范围。
        allowed = choice.allowed and (
            request.get("scope") == "tool_rule" or store.apply_permission_grant(request, "prompt")
        )
        return PermissionDecision(allowed=allowed, feedback=choice.feedback), False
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

    if choice == "session" and project_directory is not None:
        if request.get("persistent_supported") is False or permission_directory(request) != project_directory:
            return False, False
        if await save_directory_permission(store, project_directory):
            return True, False

    return store.apply_permission_grant(request, choice), False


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

    async def negotiate(self, permission_request: dict) -> bool | PermissionDecision:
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

        options, project_directory = prepare_permission_dialog(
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
            project_directory=project_directory,
        )
        if accepted_all:
            self._accept_all_edits = True
        return granted
