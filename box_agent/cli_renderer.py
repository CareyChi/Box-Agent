"""Terminal-only rendering for the backward-compatible CLI Agent facade."""

from __future__ import annotations

import difflib
import io
import json
import random
import re
import shutil
import sys
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Protocol, TextIO

from prompt_toolkit.formatted_text import ANSI, to_formatted_text

from box_agent import cli_theme, cli_transcript
from box_agent.cli_screen import ScreenTranscript
from box_agent.cli_theme import Colors
from box_agent.cli_turn_metrics import CacheUsage, TurnMetrics, TurnRecord, read_turn_records
from box_agent.events import (
    AgentEvent,
    ArtifactEvent,
    ContentEvent,
    DoneEvent,
    ErrorEvent,
    InjectedMessageEvent,
    LLMActivityEvent,
    LLMOutputEvent,
    LogFileEvent,
    MemoryProposalEvent,
    PermissionRequestEvent,
    PlanSnapshotEvent,
    StepEnd,
    StepStart,
    StopReason,
    SubAgentEvent,
    SummarizationEvent,
    ThinkingEvent,
    TokenUsageEvent,
    ToolCallResult,
    ToolCallStart,
)
from box_agent.llm.error_messages import TRANSPORT_ERROR_MESSAGES
from box_agent.llm.token_estimator import estimate_text_tokens
from box_agent.payload_privacy import CREDENTIAL_FIELD, redact_diagnostic_text
from box_agent.terminal_utilities import strip_terminal_controls
from box_agent.utils.terminal_utils import (
    ANSI_ESCAPE_RE,
    calculate_display_width,
    pad_to_width,
    truncate_with_ellipsis,
)

if TYPE_CHECKING:
    from box_agent.agent import Agent


class UsageReporter(Protocol):
    """usage 的接收方：主代理的响应更新累计与最近一次响应，子代理只更新累计。"""

    def __call__(self, usage: dict[str, Any], *, main: bool = True) -> None:
        ...


async def render_agent_events(agent: Agent, events: AsyncIterator[AgentEvent]) -> str:
    """Consume a turn with the terminal behavior shared by CLI and Agent.run."""

    final_content = ""
    agent.last_stop_reason = None
    try:
        async for event in events:
            agent._render_event(event)
            if isinstance(event, MemoryProposalEvent) and agent._proposal_negotiator is not None:
                try:
                    await agent._proposal_negotiator.negotiate(event)
                except Exception:
                    pass
            if isinstance(event, DoneEvent):
                final_content = event.final_content
                agent.last_stop_reason = event.stop_reason.value
    finally:
        close = getattr(events, "aclose", None)
        if callable(close):
            await close()
    return final_content


def _format_size(n: int) -> str:
    """Render a byte count as a short human label (``12.4KB``)."""

    if n < 0:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{n}B"
        n /= 1024  # type: ignore[assignment]
    return f"{n}B"


class CliRenderer:
    """Render structured Agent events to the existing terminal format."""

    def __init__(self, theme: cli_theme.Theme | None = None) -> None:
        self.theme = theme or cli_theme.resolve_theme("auto", stream=sys.stdout)
        self.streaming_active = False
        self._step_content_rendered = False

    def _style(self, value: str, token: str, *, bold: bool = False) -> str:
        return self.theme.ansi(value, token, bold=bold)

    def render(self, event: AgentEvent) -> None:  # noqa: C901 — legacy flat mapping
        """Translate one ``AgentEvent`` into terminal output."""

        is_streaming = (
            isinstance(event, (ThinkingEvent, ContentEvent))
            and getattr(event, "_streaming", False)
        )
        if not is_streaming and self.streaming_active:
            print()
            self.streaming_active = False

        match event:
            case LogFileEvent(path=p):
                print(self._style(f"📝 Log file: {p}", "inactive"))

            case SummarizationEvent(estimated_tokens=est, api_tokens=api, token_limit=limit):
                print("\n" + self._style(
                    f"📊 Token usage - Local estimate: {est}, "
                    f"API reported: {api}, Limit: {limit}", "warning"))
                if event.mode == "resource_shedding":
                    print(self._style(
                        "🔄 Unloaded reconstructable resource text; "
                        f"context is approximately {event.estimated_after} tokens. No summary model call.", "warning"))
                elif event.mode == "fallback":
                    print(self._style(
                        "⚠️ Summary provider failed; "
                        "using a bounded deterministic history record.", "warning"))
                elif event.mode == "blocked":
                    print(self._style(
                        "⛔ Context remains above the safe limit "
                        f"after compaction ({event.estimated_after} tokens).", "error"))
                else:
                    print(self._style(
                        "🔄 Message history compacted to "
                        f"approximately {event.estimated_after} tokens.", "warning"))

            case StepStart(step=s, max_steps=mx):
                self._step_content_rendered = False
                box_width = 58
                step_label = f"💭 Step {s}/{mx}"
                step_display_width = calculate_display_width(step_label)
                padding = max(0, box_width - 1 - step_display_width)
                print("\n" + self._style(f"╭{'─' * box_width}╮", "subtle"))
                print(self._style("│", "subtle") + " "
                      + self._style(step_label, "text", bold=True)
                      + " " * padding + self._style("│", "subtle"))
                print(self._style(f"╰{'─' * box_width}╯", "subtle"))

            case ThinkingEvent() if event._streaming:
                if event._header:
                    print("\n" + self._style("🧠 Thinking:", "text", bold=True))
                else:
                    print(self._style(event.content, "inactive"), end="", flush=True)
                    self.streaming_active = True

            case ThinkingEvent(content=text):
                print("\n" + self._style("🧠 Thinking:", "text", bold=True))
                print(self._style(text, "inactive"))

            case ContentEvent() if event._streaming:
                if event._header:
                    print("\n" + self._style("🤖 Assistant:", "text", bold=True))
                else:
                    print(f"{event.content}", end="", flush=True)
                    self.streaming_active = True
                    self._step_content_rendered |= bool(event.content.strip())

            case ContentEvent(content=text):
                self._step_content_rendered |= bool(text.strip())
                print("\n" + self._style("🤖 Assistant:", "text", bold=True))
                print(f"{text}")

            case ToolCallStart(tool_name=name, arguments=args, user_visible=user_visible):
                if not user_visible:
                    return
                print(
                    "\n" + self._style("🔧 Tool Call:", "warning") + " "
                    + self._style(name, "text", bold=True)
                )
                print(self._style("   Arguments:", "inactive"))
                truncated = {}
                for key, value in args.items():
                    value_string = str(value)
                    truncated[key] = (
                        value_string[:200] + "..." if len(value_string) > 200 else value
                    )
                for line in json.dumps(truncated, indent=2, ensure_ascii=False).split("\n"):
                    print("   " + self._style(line, "inactive"))

            case ToolCallResult(
                success=ok,
                content=text,
                error=err,
                raw_output=raw_output,
                user_visible=user_visible,
            ):
                if not user_visible:
                    return
                if ok:
                    display = (
                        text[:300] + self._style("...", "inactive")
                        if len(text) > 300
                        else text
                    )
                    print(self._style("✓ Result:", "success") + " " + display)
                    if raw_output and raw_output.get("type") == "memory_search":
                        self.render_memory_search(raw_output)
                else:
                    print(self._style("✗ Error:", "error") + " "
                          + self._style(str(err), "error"))

            case ArtifactEvent(kind=kind, filename=fname, rel_path=rel, size=sz):
                size_label = _format_size(sz)
                print(
                    self._style(f"📎 {kind}", "text", bold=True) + f" {fname} · "
                    + f"{size_label} · " + self._style(rel, "inactive")
                )

            case SubAgentEvent(task_preview=preview, event=inner, sub_agent_id=_, title=sub_title):
                raw_label = sub_title or preview
                label = raw_label[:40] + "..." if len(raw_label) > 40 else raw_label
                prefix = self._style(f"  ┊ [{label}]", "inactive")
                match inner:
                    case StepStart(step=s, max_steps=mx):
                        print(prefix + self._style(f" Step {s}/{mx}", "inactive"))
                    case ToolCallStart(tool_name=name, user_visible=True):
                        print(prefix + self._style(f" 🔧 {name}", "inactive"))
                    case ToolCallResult(tool_name=name, success=ok, user_visible=True):
                        mark = "✓" if ok else "✗"
                        print(prefix + self._style(f" {mark} {name}", "inactive"))
                    case ArtifactEvent(filename=fname):
                        print(prefix + self._style(f" 📎 {fname}", "inactive"))
                    case ErrorEvent(message=msg):
                        print(prefix + self._style(f" ❌ {msg}", "inactive"))

            case ErrorEvent(message=msg):
                print("\n" + self._style("❌ Error:", "error") + f" {msg}")

            case PermissionRequestEvent(scope=scope, requested_scope=req_scope, path=path, reason=reason):
                print("\n" + self._style(
                    f"🔒 Permission required: {scope} → {req_scope}", "warning"))
                if path:
                    print(f"   Path: {path}")
                print(f"   Reason: {reason}")

            case InjectedMessageEvent(content=text, user_visible=user_visible, status=status, local_reply=local_reply):
                if not user_visible:
                    return
                preview = text[:80] + "..." if len(text) > 80 else text
                print(
                    "\n" + self._style("💉 Injected:", "inactive") + " "
                    + self._style(preview, "text")
                )
                if status == "injected" and local_reply is not None:
                    print(local_reply)

            case StepEnd(step=s, elapsed_seconds=el, total_elapsed_seconds=tot):
                print("\n" + self._style(
                    f"⏱️  Step {s} completed in {el:.2f}s "
                    f"(total: {tot:.2f}s)", "inactive"))

            case DoneEvent(stop_reason=reason, final_content=_):
                if reason == StopReason.CANCELLED:
                    print("\n" + self._style("⚠️  Task cancelled by user.", "warning"))
                elif reason == StopReason.MAX_STEPS:
                    notice = (
                        "Step limit reached; see the output above for partial results."
                        if self._step_content_rendered else event.final_content
                    )
                    print("\n" + self._style(f"⚠️  {notice}", "warning"))
                self._step_content_rendered = False

            case _:
                pass

    def render_memory_search(self, raw_output: dict[str, Any]) -> None:
        """Render structured memory-search matches in the terminal."""

        matches = raw_output.get("matched_memories")
        if not isinstance(matches, list):
            return

        query = raw_output.get("query", "")
        if matches:
            print(self._style("🧠 Matched memories:", "text", bold=True) + f" {query}")
            for item in matches:
                if not isinstance(item, dict):
                    continue
                text = str(item.get("text", "")).strip()
                if text:
                    print("  " + self._style(text, "inactive"))
        else:
            print(self._style(f"🧠 Matched memories: none for {query}", "inactive"))


# 使用文本星号，避免终端将标题的 ✳ 渲染成彩色表情。
SPINNER_FRAMES: tuple[str, ...] = ("·", "✢", "✲", "✶", "✻", "✽", "✻", "✶", "✲", "✢")
SPINNER_STATIC = "✻"
SPINNER_INTERVAL_SECONDS = 0.12

_TURN_VERBS = (
    ("Thinking", "Thought"),
    ("Working", "Worked"),
    ("Pondering", "Pondered"),
    ("Crafting", "Crafted"),
    ("Computing", "Computed"),
    ("Brewing", "Brewed"),
    ("Cultivating", "Cultivated"),
    ("Deliberating", "Deliberated"),
    ("Mulling", "Mulled"),
    ("Tinkering", "Tinkered"),
)
_IDLE_ACTIVITIES: frozenset[str] = frozenset({"ready", "approval required", "plan pending"})

_INLINE_MD_RE = re.compile(
    r"`(?P<code>[^`\n]+)`"
    r"|\[(?P<link_label>[^\]\n]+)\]\((?P<link_url>[^)\n]+)\)"
    r"|\*\*(?P<bold_star>[^*\n]+?)\*\*"
    r"|__(?P<bold_under>[^_\n]+?)__"
    r"|(?<!\*)\*(?P<italic_star>[^*\n]+?)\*(?!\*)"
    r"|(?<!\w)_(?P<italic_under>[^_\n]+?)_(?!\w)"
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
_LIST_ITEM_RE = re.compile(r"^(\s*)([-*+]|\d+\.)\s+(.*)$")
_BLOCKQUOTE_RE = re.compile(r"^\s*>\s?(.*)$")
_HR_RE = re.compile(r"^\s*([-*_])\1{2,}\s*$")
_TABLE_SEP_RE = re.compile(r"^\|?(?:\s*:?-{1,}:?\s*\|)+\s*:?-{1,}:?\s*\|?$")


def _format_indicator_elapsed(seconds: int) -> str:
    """运行中的计时保留整秒，满分钟或小时后补齐低位。"""
    minutes, seconds = divmod(seconds, 60)
    if not minutes:
        return f"{seconds}s"
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes}m {seconds:02d}s"
    return f"{hours}h {minutes:02d}m {seconds:02d}s"


def _format_token_count(count: int) -> str:
    """按 ui.md §4.5 格式化 token 数：超过 1000 显示为 1.2k。"""

    if count > 1000:
        return f"{count / 1000:.1f}k"
    return str(max(0, count))


def _is_table_candidate(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _wrap_ansi_text(text: str, max_width: int) -> list[str]:
    """按终端显示宽度折行，兼容 ANSI 序列与 CJK 宽字符。"""

    if max_width <= 0 or not text or calculate_display_width(text) <= max_width:
        return [text]

    tokens: list[tuple[bool, str]] = []
    pos = 0
    for match in ANSI_ESCAPE_RE.finditer(text):
        if match.start() > pos:
            for ch in text[pos:match.start()]:
                tokens.append((False, ch))
        tokens.append((True, match.group(0)))
        pos = match.end()
    if pos < len(text):
        for ch in text[pos:]:
            tokens.append((False, ch))

    lines: list[str] = []
    current: list[str] = []
    current_width = 0
    active_ansi: list[str] = []

    last_space_idx: int | None = None
    ansi_after_space: list[str] = []

    def emit_current() -> None:
        nonlocal current, current_width, last_space_idx, ansi_after_space
        line_str = "".join(current)
        if active_ansi:
            line_str += cli_theme.RESET_CODE
        lines.append(line_str)
        current = list(active_ansi)
        current_width = 0
        last_space_idx = None
        ansi_after_space = []

    for is_ansi, token in tokens:
        if is_ansi:
            current.append(token)
            if token == cli_theme.RESET_CODE:
                active_ansi.clear()
            else:
                active_ansi.append(token)
            continue

        ch_width = calculate_display_width(token)
        if current_width + ch_width <= max_width:
            if token == " ":
                last_space_idx = len(current)
                ansi_after_space = list(active_ansi)
            current.append(token)
            current_width += ch_width
            continue

        if token == " ":
            emit_current()
            continue

        if ch_width == 1 and last_space_idx is not None:
            head = current[:last_space_idx]
            tail = current[last_space_idx + 1:]
            head_str = "".join(head)
            if ansi_after_space:
                head_str += cli_theme.RESET_CODE
            lines.append(head_str)
            current = list(ansi_after_space) + tail
            current_width = calculate_display_width("".join(tail))
            last_space_idx = None
            ansi_after_space = []
            if current_width + ch_width <= max_width:
                current.append(token)
                current_width += ch_width
                continue

        if current_width > 0:
            emit_current()
        current.append(token)
        current_width += ch_width

    if current:
        tail = "".join(current)
        if calculate_display_width(tail) > 0 or not lines:
            lines.append(tail)
    elif not lines:
        lines.append("")
    return lines


def _is_context_limit_error(event: ErrorEvent) -> bool:
    if event.error_category in {"context_length", "context_length_exceeded", "context_limit"}:
        return True
    lowered = event.message.lower()
    return "context" in lowered and any(
        keyword in lowered for keyword in ("limit", "full", "too long", "exceed", "window")
    )


TOOL_DISPLAY_NAMES: dict[str, str] = {
    "bash": "Bash",
    "read_file": "Read",
    "write_file": "Write",
    "write": "Write",
    "edit_file": "Update",
    "edit": "Update",
    "append_file": "Update",
    "staged_file_write": "Update",
    "search_files": "Search",
    "grep": "Search",
    "glob": "Search",
    "web_search": "Web Search",
    "web_fetch": "Fetch",
    "web_extract": "Fetch",
    "sub_agent": "Task",
    "todo_write": "Update Todos",
}

_RESULT_PREFIX = "  ⎿  "
_RESULT_INDENT = "     "
_DEFAULT_COLLAPSED_LINES = 3
_WRITE_PREVIEW_LINES = 10
_DIFF_COLLAPSED_LINES = 20
_DIFF_CONTEXT_LINES = 3
_TODO_PANEL_MAX_ITEMS = 5
_READ_TOOLS = frozenset({"read_file"})
_WRITE_TOOLS = frozenset({"write_file", "write"})
_EDIT_TOOLS = frozenset({"edit_file", "edit", "append_file", "staged_file_write"})
_SEARCH_TOOLS = frozenset({"search_files", "grep", "glob"})
_COMMAND_TOOLS = frozenset({"bash", "execute_code"})
_EXPLORATION_LABELS = {
    "read": ("file", "files"),
    "searched for": ("pattern", "patterns"),
    "listed": ("directory", "directories"),
    "ran": ("shell command", "shell commands"),
}
_TODO_WRITE_TOOLS = frozenset({"todo_write"})
_DIFF_WORD_RE = re.compile(r"\w+|\s+|[^\w\s]")
_UNIFIED_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")

PLAN_APPROVAL_QUESTION = "Would you like to proceed?"
PLAN_APPROVAL_OPTIONS: tuple[tuple[str, str], ...] = (
    ("approve_auto", "Yes, and auto-accept edits"),
    ("approve_manual", "Yes, manually approve edits"),
    ("reject", "No, keep planning"),
)


def _exploration_action(name: str, arguments: dict[str, Any]) -> str | None:
    """只影响终端摘要，不改调用、权限或工具结果。"""

    if name in _READ_TOOLS:
        return "read"
    if name in _SEARCH_TOOLS:
        return "searched for"
    if name == "list_directory":
        return "listed"
    if name == "bash":
        command = str(arguments.get("command") or arguments.get("cmd") or "").strip()
        if re.fullmatch(r"(?:ls|dir|get-childitem|gci)(?:\s+[^;&|\n]*)?", command, re.IGNORECASE):
            return "listed"
        return "ran"
    return None


def _parse_mcp_identity(
    tool_name: str,
    *,
    server_name: str | None = None,
    tool_id: str | None = None,
) -> tuple[str, str] | None:
    """识别非内置网页工具的 MCP 调用，返回 (server_name, remote_tool_name)。"""

    if tool_name in TOOL_DISPLAY_NAMES:
        return None
    resolved_server = server_name.strip() if isinstance(server_name, str) and server_name.strip() else None
    remote_name: str | None = None
    if isinstance(tool_id, str) and tool_id.startswith("mcp:"):
        body = tool_id[4:]
        if "/" in body:
            parsed_server, parsed_remote = body.split("/", 1)
            if not resolved_server and parsed_server.strip():
                resolved_server = parsed_server.strip()
            if parsed_remote.strip():
                remote_name = parsed_remote.strip()
    if not resolved_server:
        return None
    if not remote_name:
        prefix = f"mcp__{resolved_server}__"
        if tool_name.startswith(prefix):
            remote_name = tool_name[len(prefix):]
        else:
            remote_name = tool_name
    return resolved_server, remote_name


def tool_display_name(
    tool_name: str,
    *,
    server_name: str | None = None,
    tool_id: str | None = None,
) -> str:
    """按 ui.md §4.6 把注册工具名映射为终端显示名。"""

    if tool_name in TOOL_DISPLAY_NAMES:
        return TOOL_DISPLAY_NAMES[tool_name]
    mcp_identity = _parse_mcp_identity(tool_name, server_name=server_name, tool_id=tool_id)
    if mcp_identity is not None:
        mcp_server, remote_tool = mcp_identity
        return f"{mcp_server} - {remote_tool} (MCP)"
    return tool_name


def _extract_tool_main_arg(tool_name: str, arguments: dict[str, Any] | None) -> str:
    """按 ui.md §4.6 提取工具调用主参数，并将换行替换为空格。"""

    if not arguments or tool_name in _TODO_WRITE_TOOLS:
        return ""
    if tool_name in _COMMAND_TOOLS:
        keys = ("command", "cmd", "code")
    elif tool_name in _READ_TOOLS or tool_name in _WRITE_TOOLS or tool_name in _EDIT_TOOLS:
        keys = ("path", "file_path")
    elif tool_name in _SEARCH_TOOLS:
        keys = ("pattern", "query", "path")
    elif tool_name == "web_search":
        keys = ("query", "q")
    elif tool_name in {"web_fetch", "web_extract"}:
        keys = ("url", "urls")
    elif tool_name == "sub_agent":
        keys = ("task", "description", "prompt")
    else:
        keys = ("command", "cmd", "path", "file_path", "pattern", "query", "url", "urls", "task")
    for key in keys:
        if key not in arguments or arguments[key] is None:
            continue
        raw_val = arguments[key]
        if isinstance(raw_val, list):
            if not raw_val:
                continue
            raw_val = raw_val[0]
        text = str(raw_val).replace("\r\n", " ").replace("\r", " ").replace("\n", " ").strip()
        if text:
            return text
    return ""


def _compute_diff_rows(
    old_text: str,
    new_text: str,
    *,
    start_line: int = 1,
    context: int = _DIFF_CONTEXT_LINES,
) -> tuple[list[tuple[str, int | None, str, str | None]], int, int]:
    """根据新旧文本生成带 3 行上下文、块分隔与行内配对的 diff 行。"""

    old_lines = old_text.splitlines() if old_text else []
    new_lines = new_text.splitlines() if new_text else []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    groups = list(matcher.get_grouped_opcodes(context))
    rows: list[tuple[str, int | None, str, str | None]] = []
    additions = 0
    removals = 0
    for group_idx, group in enumerate(groups):
        if group_idx > 0:
            rows.append(("sep", None, "...", None))
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for offset in range(i2 - i1):
                    rows.append(("ctx", start_line + j1 + offset, new_lines[j1 + offset], None))
            elif tag == "delete":
                for offset in range(i2 - i1):
                    rows.append(("del", start_line + i1 + offset, old_lines[i1 + offset], None))
                    removals += 1
            elif tag == "insert":
                for offset in range(j2 - j1):
                    rows.append(("add", start_line + j1 + offset, new_lines[j1 + offset], None))
                    additions += 1
            elif tag == "replace":
                old_chunk = old_lines[i1:i2]
                new_chunk = new_lines[j1:j2]
                pair_count = min(len(old_chunk), len(new_chunk))
                for offset, old_line in enumerate(old_chunk):
                    paired = new_chunk[offset] if offset < pair_count else None
                    rows.append(("del", start_line + i1 + offset, old_line, paired))
                    removals += 1
                for offset, new_line in enumerate(new_chunk):
                    paired = old_chunk[offset] if offset < pair_count else None
                    rows.append(("add", start_line + j1 + offset, new_line, paired))
                    additions += 1
    return rows, additions, removals


def _parse_unified_diff_rows(
    diff_text: str,
) -> tuple[list[tuple[str, int | None, str, str | None]], int, int]:
    """解析 unified diff 文本为与 _compute_diff_rows 相同的行结构。"""

    rows: list[tuple[str, int | None, str, str | None]] = []
    additions = 0
    removals = 0
    old_ln = 1
    new_ln = 1
    hunk_count = 0
    raw_lines = diff_text.splitlines()
    idx = 0
    while idx < len(raw_lines):
        line = raw_lines[idx]
        if line.startswith("\\ No newline"):
            idx += 1
            continue
        if hunk_count == 0 and line.startswith(("--- ", "+++ ")):
            idx += 1
            continue
        match = _UNIFIED_HUNK_RE.match(line)
        if match:
            if hunk_count > 0:
                rows.append(("sep", None, "...", None))
            hunk_count += 1
            old_ln = int(match.group(1))
            new_ln = int(match.group(2))
            idx += 1
            continue
        if line.startswith("-"):
            del_block: list[tuple[int, str]] = []
            while (
                idx < len(raw_lines)
                and raw_lines[idx].startswith("-")
                and (hunk_count > 0 or not raw_lines[idx].startswith("--- "))
            ):
                del_block.append((old_ln, raw_lines[idx][1:]))
                old_ln += 1
                idx += 1
            add_block: list[tuple[int, str]] = []
            while (
                idx < len(raw_lines)
                and raw_lines[idx].startswith("+")
                and (hunk_count > 0 or not raw_lines[idx].startswith("+++ "))
            ):
                add_block.append((new_ln, raw_lines[idx][1:]))
                new_ln += 1
                idx += 1
            pair_count = min(len(del_block), len(add_block))
            for pos, (ln, content) in enumerate(del_block):
                paired = add_block[pos][1] if pos < pair_count else None
                rows.append(("del", ln, content, paired))
                removals += 1
            for pos, (ln, content) in enumerate(add_block):
                paired = del_block[pos][1] if pos < pair_count else None
                rows.append(("add", ln, content, paired))
                additions += 1
            continue
        if line.startswith("+"):
            rows.append(("add", new_ln, line[1:], None))
            new_ln += 1
            additions += 1
            idx += 1
            continue
        if line.startswith(" "):
            rows.append(("ctx", new_ln, line[1:], None))
            old_ln += 1
            new_ln += 1
            idx += 1
            continue
        idx += 1
    return rows, additions, removals


def _is_rejected_tool_result(event: ToolCallResult) -> bool:
    """判断失败的工具结果是否由拒绝编辑/审批导致。"""

    if event.success:
        return False
    policy = event.policy_decision or {}
    decision = str(policy.get("decision") or policy.get("action") or "").lower()
    if decision in {"deny", "denied", "reject", "rejected"}:
        return True
    error_text = str(event.error or "").lower()
    return any(word in error_text for word in ("denied", "rejected", "declined", "拒绝"))


def visible_command(text: str) -> str:
    """只显示提交的斜杠命令，不展开登录参数或可能携带凭据的服务器配置。"""
    if not text.lstrip().startswith("/"):
        return text
    text = strip_terminal_controls(text.strip())
    parts = text.split(maxsplit=2)
    if not parts:
        return ""
    command = parts[0].lower()
    if command in {"/login", "/auth", "/setup", "/logout"} and text.lower() not in {
        "/login discover", "/login office", "/login --token", "/login token", "/auth status", "/auth refresh",
    }:
        return parts[0]
    if command == "/mcp" and len(parts) == 3 and parts[1].lower() == "add":
        return f"{parts[0]} add <redacted>"
    if command in {"/config", "/settings"} and any(
        CREDENTIAL_FIELD.fullmatch(field.split("=", 1)[0]) for field in text.split()[1:]
    ):
        return f"{parts[0]} <redacted>"
    return redact_diagnostic_text(text)


class TerminalRenderer:
    """Compact terminal presentation without changing the agent event stream."""

    def __init__(
        self,
        *,
        verbose: bool = False,
        modern_interactive: bool = True,
        color: bool | None = None,
        theme: str | cli_theme.Theme = "auto",
        width: int | None = None,
        prefers_reduced_motion: bool = False,
        clock: Callable[[], float] | None = None,
        output: TextIO | None = None,
        transcript: cli_transcript.Transcript | None = None,
        model_name: Callable[[], str] | None = None,
        compaction_summary: Callable[[SummarizationEvent], str | None] | None = None,
    ) -> None:
        self.verbose = verbose
        self.modern_interactive = modern_interactive
        self._width = width
        self._output = output
        self.transcript = transcript
        self._model_name = model_name or (lambda: "")
        self._compaction_summary = compaction_summary
        # 每次模型响应报告的 usage 的接收方；渲染器只转发，累计由接收方负责。
        self.usage_reported: UsageReporter | None = None
        # 主会话的助手消息或压缩完成后调用，供自定义状态行刷新。
        self.status_refresh: Callable[[], None] | None = None
        self.prefers_reduced_motion = prefers_reduced_motion
        self._clock = clock or time.monotonic
        self.set_theme(theme, color=color)
        self.streaming_active = False
        self._activity = "ready"
        self._run_started_at: float | None = None
        self._turn_metrics = TurnMetrics()
        self._session_cache = CacheUsage()
        self.last_turn_record: TurnRecord | None = None
        self._summary_active = False
        self._verb, self._past_verb = _TURN_VERBS[0]
        self._estimated_tokens = 0
        self._estimate_tail = ""
        self._last_error: str | None = None
        self._context_error = False
        self._input_tokens = 0
        self._output_tokens = 0
        self._total_tokens = 0
        self.usage: dict[str, Any] = {}
        self.last_tool: ToolCallResult | None = None
        self._pending_tools: dict[str, ToolCallStart] = {}
        self._last_tool_start: ToolCallStart | None = None
        self._mcp_group_server: str | None = None
        self._mcp_group: list[tuple[ToolCallStart | None, ToolCallResult]] = []
        self._last_mcp_group: tuple[str, list[tuple[ToolCallStart | None, ToolCallResult]]] | None = None
        self._last_detail_kind: str | None = None
        self._last_compaction: SummarizationEvent | None = None
        self._last_shell_result: Any = None
        self._todos: list[dict[str, Any]] = []
        self._line = ""
        self._code: list[str] | None = None
        self._language = ""
        self._table_lines: list[str] = []
        self._rendered = False
        self._assistant_started = False
        self._last_line_blank = False
        self._classic_prompt_gap = False
        self._thinking = False
        self._thinking_buffer: list[str] = []
        self._thinking_shown_collapsed = False
        self._thinking_streaming_verbose = False
        self._thinking_finished = True
        self._thought_started: float | None = None
        self._thought_duration = 0.0
        self._actions: Counter[str] = Counter()
        self._group_block: tuple[ScreenTranscript, int] | None = None
        self._group_details: list[str] = []
        self._last_exploration = ""
        self.pending_plan: dict[str, Any] | None = None

    def set_theme(self, theme: str | cli_theme.Theme, *, color: bool | None = None) -> None:
        """切换渲染器主题。"""

        if isinstance(theme, cli_theme.Theme):
            self.theme = theme
        else:
            self.theme = cli_theme.resolve_theme(theme, stream=sys.stdout, color=color)
        self.color = self.theme.enabled

    @property
    def activity(self) -> str:
        return self._activity

    @activity.setter
    def activity(self, value: str) -> None:
        self._activity = value
        if value == "ready":
            self._run_started_at = None
            self._input_tokens = 0
            self._reset_output_tokens()
            self._last_error = None
            self._context_error = False
        elif value not in _IDLE_ACTIVITIES and self._run_started_at is None:
            self._run_started_at = self._clock()
            self._turn_metrics = TurnMetrics()
            self.last_turn_record = None
            if self.modern_interactive:
                self._verb, self._past_verb = random.choice(_TURN_VERBS)

    def set_summary_active(self, active: bool) -> None:
        """自动摘要只覆盖动词，保留主回合的实际状态与计时。"""

        self._summary_active = active

    def _reset_output_tokens(self) -> None:
        self._estimated_tokens = 0
        self._estimate_tail = ""
        self._output_tokens = 0
        self._total_tokens = 0

    def _estimate_stream(self, text: str) -> None:
        # 保留短尾，避免逐块取整或每次重新计算完整回复。估算不计入实际用量。
        self._estimate_tail += text
        end = len(self._estimate_tail) // 256 * 256
        if end:
            self._estimated_tokens += estimate_text_tokens(self._estimate_tail[:end])
            self._estimate_tail = self._estimate_tail[end:]

    @property
    def session_cache_percent(self) -> float | None:
        return self._session_cache.percent

    def restore_turn_metrics(self, log) -> dict[int, TurnRecord]:
        self._session_cache, records = read_turn_records(log)
        return records

    def _record_cache_usage(self, usage: dict[str, Any]) -> None:
        self._turn_metrics.cache.add(usage)
        self._session_cache.add(usage)

    def _turn_record(self) -> TurnRecord:
        now = self._clock()
        cache = self._turn_metrics.cache
        return TurnRecord(self._past_verb, int(max(0, now - self._run_started_at)),
                          time.strftime("%H:%M"), self._turn_metrics.speed(now),
                          cache.cached, cache.prompt)

    def _screen(self) -> ScreenTranscript | None:
        stream = sys.stdout if self._output is None else self._output
        return stream if isinstance(stream, ScreenTranscript) else None

    def _terminal_width(self) -> int:
        if self._width is not None:
            return max(20, self._width)
        return max(20, shutil.get_terminal_size(fallback=(80, 24)).columns)

    def _style(
        self,
        value: str,
        token: str,
        *,
        background: bool = False,
        bold: bool = False,
        italic: bool = False,
        underline: bool = False,
        strikethrough: bool = False,
        blink: bool = False,
    ) -> str:
        return self.theme.ansi(
            value,
            token,
            background=background,
            bold=bold,
            italic=italic,
            underline=underline,
            strikethrough=strikethrough,
            blink=blink,
        )

    def set_output(self, output: TextIO | None) -> None:
        """切换输出目标；None 表示写回标准输出。"""

        self._output = output

    def _print(self, *args: Any, **kwargs: Any) -> None:
        self._classic_prompt_gap = False
        if self._output is None:
            print(*args, **kwargs)
        else:
            print(*args, file=self._output, **kwargs)

    def _record(self, kind: str, payload: Any, *, summary: str | None = None,
                replayed: bool = False, turn: TurnRecord | None = None) -> None:
        """按发生顺序把渲染器收到的原始数据写入完整记录（ui.md §4.10）。"""

        if self.transcript is not None:
            self.transcript.record(kind, payload, model=self._model_name(), summary=summary, replayed=replayed,
                                   turn=turn)

    def render_startup_line(self, text: str, *, gap_after: bool = False) -> None:
        """经典终端的欢迎区和首条输入共用同一行留白。"""
        self._print(text, end="\n\n" if gap_after else "\n")
        self._classic_prompt_gap = gap_after

    def render_command_echo(self, text: str) -> None:
        """命令与普通输入共用回显；/context 的用量图紧接在命令行下。"""
        if self.modern_interactive:
            shown = visible_command(text)
            if shown:
                self.render_user_echo(shown, attached_result=shown.split(maxsplit=1)[0].lower() == "/context")

    def render_user_echo(
        self, text: str, *, replayed: bool = False, attached_result: bool = False,
    ) -> None:
        """用户原文使用默认前景，只有提示符使用次要色。"""

        self._record(cli_transcript.ENTRY_USER, text, replayed=replayed)
        self._flush_exploration()
        self._flush_mcp_group()
        screen = self._screen()
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")

        def row(segment: str, width: int, *, first: bool, hovered: bool = False) -> str:
            if not self.modern_interactive:
                return self._style(("> " if first else "  ") + segment, "inactive")
            prefix = "❯ " if first else "  "
            if self.color:
                token = "userMessageHoverBackground" if hovered else "userMessageBackground"
                prefix = self.theme.code(token, background=True) + self._style(prefix, "inactive")
                segment = self._style(pad_to_width(segment, width), token, background=True)
            return prefix + segment

        def message(columns: int) -> str:
            lines: list[str] = []
            width = max(1, columns - 2)
            for raw_line in normalized.split("\n"):
                for segment in _wrap_ansi_text(raw_line, width):
                    lines.append(row(segment, width, first=not lines))
            return "\n".join(lines)

        if screen is not None:
            @lru_cache(maxsize=1)
            def excerpt(width: int) -> str:
                # 大段粘贴只在首次置顶或宽度改变时压成一行，悬停不重复扫描。
                plain = strip_terminal_controls(normalized).replace("\n", " ").replace("\t", " ")
                if width <= 3 and calculate_display_width(plain) > width:
                    return "." * width
                return truncate_with_ellipsis(plain, width, "...")

            def pinned(columns: int, hovered: bool) -> str:
                width = max(0, columns - 2)
                return row(excerpt(width), width, first=True, hovered=hovered)

            screen.begin_message()
            screen.add_user_message(
                message, source_chars=len(normalized), pinned=pinned, attached_result=attached_result,
            )
        else:
            body = message(self._terminal_width())
            stream = sys.stdout if self._output is None else self._output
            if self.modern_interactive and getattr(stream, "isatty", lambda: False)():
                before = "" if self._classic_prompt_gap else "\n"
                self._print(before + body + ("" if attached_result else "\n"))
                self._classic_prompt_gap = not attached_result
            else:
                self._print(body)

    def render_shell_command(self, command: str) -> None:
        """按 ui.md §3.1 回显 shell 模式命令：`! <命令>`（`bashBorder` 色）。"""

        self._record(cli_transcript.ENTRY_SHELL_COMMAND, command)
        normalized = command.replace("\r\n", "\n").replace("\r", "\n")
        raw_lines = normalized.split("\n") if normalized else [""]
        content_width = max(10, self._terminal_width() - 2)
        first = True
        for raw_line in raw_lines:
            wrapped = _wrap_ansi_text(raw_line, content_width)
            for segment in wrapped:
                prefix = "! " if first else "  "
                first = False
                self._print(self._style(f"{prefix}{segment}", "bashBorder"))

    def _render_shell_result_body(self, result: Any, *, expanded: bool = False) -> None:
        """按 ui.md §3.1 与 §4.6 渲染 shell 命令输出并按 3 行折叠。"""

        raw_output = str(getattr(result, "output", "") or "")
        normalized = raw_output.replace("\r\n", "\n").replace("\r", "\n")
        exit_code = getattr(result, "exit_code", 0)
        timed_out = bool(getattr(result, "timed_out", False))
        has_output = bool(normalized.strip())

        if timed_out:
            error_line = "Error: Command timed out"
            if has_output:
                self._emit_result_lines(
                    normalized.splitlines(),
                    max_lines=_DEFAULT_COLLAPSED_LINES,
                    expanded=expanded,
                )
                self._print(self._style(f"{_RESULT_INDENT}{error_line}", "error"))
            else:
                self._emit_result_lines(
                    [error_line],
                    token="error",
                    max_lines=_DEFAULT_COLLAPSED_LINES,
                    expanded=expanded,
                )
            return

        if exit_code not in (None, 0):
            error_line = f"Error: Exit code {exit_code}"
            if has_output:
                self._emit_result_lines(
                    normalized.splitlines(),
                    max_lines=_DEFAULT_COLLAPSED_LINES,
                    expanded=expanded,
                )
                self._print(self._style(f"{_RESULT_INDENT}{error_line}", "error"))
            else:
                self._emit_result_lines(
                    [error_line],
                    token="error",
                    max_lines=_DEFAULT_COLLAPSED_LINES,
                    expanded=expanded,
                )
            return

        if not has_output:
            self._emit_result_lines(["Done" if self.modern_interactive else "(No content)"],
                                    token="inactive", expanded=True)
            return
        self._emit_result_lines(
            normalized.splitlines(),
            max_lines=_DEFAULT_COLLAPSED_LINES,
            expanded=expanded,
        )

    def render_shell_result(
        self,
        result: Any,
        *,
        command: str | None = None,
        expanded: bool | None = None,
    ) -> None:
        """渲染 shell 命令结果并登记为最近可展开项（支持 Ctrl+O）。"""

        if command is not None:
            self.render_shell_command(command)
        self._record(cli_transcript.ENTRY_SHELL_RESULT, result)
        self._last_shell_result = result
        self._last_detail_kind = "shell"
        show_all = self.verbose if expanded is None else expanded
        screen = self._screen()
        if screen is not None and not show_all:
            collapsed = self._capture(lambda: self._render_shell_result_body(result))
            full = self._capture(lambda: self._render_shell_result_body(result, expanded=True))
            screen.add_block(collapsed, full if full != collapsed else None)
        else:
            self._render_shell_result_body(result, expanded=show_all)

    def render_shell_interrupted(self) -> None:
        """按 ui.md §4.4 输出 shell 命令被用户中断的提示。"""

        self._record(cli_transcript.ENTRY_SHELL_INTERRUPTED, None)
        self._print(self._style(f"{_RESULT_PREFIX}Interrupted by user", "error"))

    def _received_tokens(self) -> int:
        if not self._output_tokens and (self._estimated_tokens or self._estimate_tail):
            return max(1, self._estimated_tokens + estimate_text_tokens(self._estimate_tail))
        return self._output_tokens

    def _indicator_token_segment(self, received: int) -> str:
        if received:
            return f"↓ {_format_token_count(received)} tokens"
        if self._input_tokens > 0:
            return f"↑ {_format_token_count(self._input_tokens)} tokens"
        if self._total_tokens > 0:
            return f"↓ {_format_token_count(self._total_tokens)} tokens"
        return ""

    def _indicator_parts(self, *, now: float | None = None) -> tuple[str, str] | None:
        if self._activity in _IDLE_ACTIVITIES or self._run_started_at is None:
            return None
        current_time = self._clock() if now is None else now
        elapsed = max(0.0, current_time - self._run_started_at)
        if self.prefers_reduced_motion or not self.color:
            symbol = SPINNER_STATIC
        else:
            frame_index = int((elapsed + 1e-9) / SPINNER_INTERVAL_SECONDS) % len(SPINNER_FRAMES)
            symbol = SPINNER_FRAMES[frame_index]
        compacting = self._summary_active or self._activity == "compacting"
        verb = "Compacting conversation" if compacting else self._verb
        meta_parts = [_format_indicator_elapsed(int(elapsed))]
        received = self._received_tokens()
        token_segment = "" if compacting else self._indicator_token_segment(received)
        if token_segment:
            meta_parts.append(token_segment)
        lead = f"{symbol} {verb}…"
        metrics = "" if compacting else self._turn_metrics.live(current_time, received)
        if metrics:
            meta_parts.append(metrics)
        # 运行栏不换行，窄屏先省略 token 计数和动词，再退回简写。
        width = self._terminal_width()
        if token_segment and calculate_display_width(f"{lead} ({' · '.join(meta_parts)})") > width:
            meta_parts.remove(token_segment)
        if calculate_display_width(f"{lead} ({' · '.join(meta_parts)})") > width:
            lead = symbol
        if metrics and calculate_display_width(f"{lead} ({' · '.join(meta_parts)})") > width:
            meta_parts = [metrics.replace(" tok/s", "t/s").replace("cache ", "")]
        return lead, f"({' · '.join(meta_parts)})"

    def format_indicator(self, *, now: float | None = None) -> str:
        """按 ui.md §4.5 返回运行中指示器行；空闲或等待确认时返回空串。"""

        parts = self._indicator_parts(now=now)
        if parts is None:
            return ""
        lead, meta = parts
        return f"{self._style(lead, 'claude')} {self._style(meta, 'inactive')}"

    def indicator_fragments(self, *, now: float | None = None) -> list[tuple[str, str]]:
        """供 prompt_toolkit 输入框上方区域直接消费的运行中指示器片段。"""

        parts = self._indicator_parts(now=now)
        if parts is None:
            return []
        lead, meta = parts
        return [("class:claude", lead), ("", " "), ("class:inactive", meta)]

    def live_fragments(self) -> list[tuple[str, str]]:
        """临时调用行随执行状态消失，不写入经典终端回滚区。"""

        indicator = self.indicator_fragments()
        if not indicator:
            return []
        lines = self.running_tool_lines()
        if self._thought_started is not None and self._screen() is None:
            lines.insert(0, self._style("✻ Thinking…", "inactive", italic=True))
        if not lines:
            return indicator
        tool_lines = [(style, char) for style, char, *_ in to_formatted_text(ANSI("\n".join(lines) + "\n"))]
        return tool_lines + indicator

    def _emit_assistant_line(self, line: str) -> None:
        if not self._assistant_started:
            screen = self._screen()
            if screen is not None:
                screen.begin_message()
            prefix = self._style("● ", "text")
            self._assistant_started = True
        else:
            prefix = "  "
        self._print(prefix + line)
        self._last_line_blank = False

    def _emit_blank_line(self) -> None:
        if self._assistant_started and not self._last_line_blank:
            self._print()
            self._last_line_blank = True

    def _render_inline(self, text: str) -> str:
        def replace(match: re.Match[str]) -> str:
            code = match.group("code")
            if code is not None:
                return self._style(code, "permission")
            link_label = match.group("link_label")
            if link_label is not None:
                return self._style(link_label, "text", underline=True)
            bold = match.group("bold_star") or match.group("bold_under")
            if bold is not None:
                return self._style(bold, "text", bold=True)
            italic = match.group("italic_star") or match.group("italic_under")
            if italic is not None:
                return self._style(italic, "text", italic=True)
            return match.group(0)

        return _INLINE_MD_RE.sub(replace, text)

    def _flush_table(self) -> None:
        if not self._table_lines:
            return
        lines = self._table_lines
        self._table_lines = []
        if len(lines) < 2 or not _TABLE_SEP_RE.match(lines[1].strip()):
            for raw in lines:
                self._markdown_non_table(raw)
            return

        header_cells = _split_table_row(lines[0])
        body_rows = [_split_table_row(row) for row in lines[2:]]
        ncols = max([len(header_cells), *(len(row) for row in body_rows)])
        if ncols == 0:
            return

        def normalize_row(cells: list[str]) -> list[str]:
            if len(cells) < ncols:
                return cells + [""] * (ncols - len(cells))
            return cells[:ncols]

        styled_headers = [
            self._style(cell, "text", bold=True) for cell in normalize_row(header_cells)
        ]
        styled_body = [
            [self._render_inline(cell) for cell in normalize_row(row)]
            for row in body_rows
        ]
        all_rows = [styled_headers, *styled_body]
        col_widths = [
            max(1, max(calculate_display_width(row[i]) for row in all_rows))
            for i in range(ncols)
        ]

        avail = max(12, self._terminal_width() - 2)
        overhead = 3 * ncols + 1
        if overhead + ncols > avail:
            if not styled_body:
                for header in styled_headers:
                    for segment in _wrap_ansi_text(header, avail):
                        self._emit_assistant_line(segment)
                return
            for row_idx, row in enumerate(styled_body):
                if row_idx > 0:
                    self._emit_blank_line()
                for header, cell in zip(styled_headers, row):
                    entry = f"{header}: {cell}" if cell else f"{header}:"
                    for segment in _wrap_ansi_text(entry, avail):
                        self._emit_assistant_line(segment)
            return

        max_content_budget = avail - overhead
        total_content = sum(col_widths)
        if total_content > max_content_budget:
            scale = max_content_budget / total_content
            col_widths = [max(1, int(w * scale)) for w in col_widths]
            while sum(col_widths) > max_content_budget:
                widest = max(range(ncols), key=lambda idx: col_widths[idx])
                if col_widths[widest] <= 1:
                    break
                col_widths[widest] -= 1

        pipe = self._style("│", "subtle")

        def format_row(row: list[str], *, is_header: bool = False) -> str:
            formatted_cells: list[str] = []
            for cell, target_w in zip(row, col_widths):
                if calculate_display_width(cell) > target_w:
                    cell = truncate_with_ellipsis(cell, target_w)
                    if is_header:
                        cell = self._style(cell, "text", bold=True)
                formatted_cells.append(" " + pad_to_width(cell, target_w) + " ")
            return pipe + pipe.join(formatted_cells) + pipe

        self._emit_assistant_line(format_row(styled_headers, is_header=True))
        sep = "│" + "│".join("─" * (w + 2) for w in col_widths) + "│"
        self._emit_assistant_line(self._style(sep, "subtle"))
        for row in styled_body:
            self._emit_assistant_line(format_row(row))

    def _markdown_non_table(self, line: str) -> None:
        if not line.strip():
            self._emit_blank_line()
            return

        avail = max(10, self._terminal_width() - 2)

        heading = _HEADING_RE.match(line)
        if heading:
            rendered = self._style(heading.group(2).strip(), "text", bold=True)
            for segment in _wrap_ansi_text(rendered, avail):
                self._emit_assistant_line(segment)
            return

        if _HR_RE.match(line):
            rule = self._style("─" * min(40, avail), "subtle")
            self._emit_assistant_line(rule)
            return

        quote = _BLOCKQUOTE_RE.match(line)
        if quote:
            quote_prefix = self._style("▎ ", "inactive")
            inner = self._render_inline(quote.group(1))
            for segment in _wrap_ansi_text(inner, max(8, avail - 2)):
                self._emit_assistant_line(quote_prefix + segment)
            return

        list_item = _LIST_ITEM_RE.match(line)
        if list_item:
            raw_indent, marker, body = list_item.groups()
            level = len(raw_indent.replace("\t", "  ")) // 2
            indent = "  " * level
            normalized_marker = "-" if marker in {"-", "*", "+"} else marker
            item_prefix = f"{indent}{normalized_marker} "
            cont_prefix = f"{indent}{' ' * (len(normalized_marker) + 1)}"
            inner = self._render_inline(body)
            item_width = max(8, avail - calculate_display_width(item_prefix))
            for idx, segment in enumerate(_wrap_ansi_text(inner, item_width)):
                self._emit_assistant_line((item_prefix if idx == 0 else cont_prefix) + segment)
            return

        rendered = self._render_inline(line)
        for segment in _wrap_ansi_text(rendered, avail):
            self._emit_assistant_line(segment)

    def _markdown(self, line: str) -> None:
        # 按完整行清洗，防止同一转义序列被切到不同的流式片段中。
        line = strip_terminal_controls(line)
        if line.lstrip().startswith("```"):
            self._flush_table()
            if self._code is None:
                self._code = []
                self._language = line.lstrip()[3:].strip()
            else:
                self._finish_code()
            return
        if self._code is not None:
            self._code.append(line)
            return
        if _is_table_candidate(line):
            self._table_lines.append(line)
            return
        if self._table_lines:
            self._flush_table()
        self._markdown_non_table(line)

    def _finish_code(self) -> None:
        if self._code is None:
            return
        code = "\n".join(self._code)
        self._code = None
        if self.color and code:
            from pygments import highlight
            from pygments.formatters import Terminal256Formatter
            from pygments.lexers import TextLexer, get_lexer_by_name
            from pygments.util import ClassNotFound

            try:
                lexer = get_lexer_by_name(self._language)
            except ClassNotFound:
                lexer = TextLexer()
            code = highlight(
                code,
                lexer,
                Terminal256Formatter(style=self.theme.pygments_style()),
            ).rstrip("\n")
        self._emit_blank_line()
        for code_line in code.splitlines():
            self._emit_assistant_line(code_line)
        self._emit_blank_line()

    def _flush(self) -> None:
        if self._line:
            self._markdown(self._line)
            self._line = ""
        self._flush_table()
        self._finish_code()
        self.streaming_active = False

    def _content(self, text: str) -> None:
        text = text.replace("\r\n", "\n")
        self._rendered |= bool(text.strip())
        self._line += text
        while "\n" in self._line:
            line, self._line = self._line.split("\n", 1)
            self._markdown(line)
        self.streaming_active = True

    def _update_tokens_from_usage(self, usage: dict[str, Any]) -> None:
        prompt_tokens = usage.get("prompt_tokens") or usage.get("input_tokens") or 0
        completion_tokens = usage.get("completion_tokens") or usage.get("output_tokens") or 0
        total_tokens = usage.get("total_tokens") or 0
        if isinstance(prompt_tokens, int) and prompt_tokens > 0:
            self._input_tokens = prompt_tokens
        if isinstance(completion_tokens, int) and completion_tokens > 0:
            self._output_tokens = completion_tokens
        if isinstance(total_tokens, int) and total_tokens > 0:
            self._total_tokens = total_tokens

    def _render_error_lines(self, message: str) -> None:
        lines = redact_diagnostic_text(message.strip() or "Unknown error").splitlines()
        avail = max(10, self._terminal_width() - 2)
        first = True
        for raw_line in lines:
            for segment in _wrap_ansi_text(raw_line, avail):
                prefix = "● " if first else "  "
                first = False
                self._print(self._style(prefix + segment, "error"))

    def format_tool_call_line(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        status: str = "running",
        server_name: str | None = None,
        tool_id: str | None = None,
    ) -> str:
        """按 ui.md §4.6 格式化工具调用行：`● <显示名>(<主参数>)`。"""

        display = tool_display_name(tool_name, server_name=server_name, tool_id=tool_id)
        if status == "success":
            dot = self._style("●", "success")
        elif status == "error":
            dot = self._style("●", "error")
        else:
            dot = self._style("●", "inactive", blink=not self.prefers_reduced_motion)
        styled_name = self._style(display, "text", bold=True)
        main_arg = _extract_tool_main_arg(tool_name, arguments)
        if not main_arg:
            return f"{dot} {styled_name}"
        prefix_width = calculate_display_width(f"● {display}()")
        avail = max(4, self._terminal_width() - prefix_width)
        if calculate_display_width(main_arg) > avail:
            main_arg = truncate_with_ellipsis(main_arg, avail)
        return f"{dot} {styled_name}({main_arg})"

    def running_tool_lines(self) -> list[str]:
        """返回当前执行中的工具调用行列表（圆点 `inactive` 闪烁）。"""

        return [
            self.format_tool_call_line(
                call.tool_name,
                call.arguments,
                status="running",
                server_name=call.server_name,
                tool_id=call.tool_id,
            )
            for call in self._pending_tools.values()
        ]

    def _style_diff_text_with_words(
        self,
        text: str,
        other_text: str | None,
        *,
        kind: str,
    ) -> str:
        bg_token = "diffAdded" if kind == "add" else "diffRemoved"
        word_token = "diffAddedWord" if kind == "add" else "diffRemovedWord"
        if not self.color:
            return text
        if other_text is None:
            return self._style(text, bg_token, background=True)
        a_tokens = _DIFF_WORD_RE.findall(other_text if kind == "add" else text)
        b_tokens = _DIFF_WORD_RE.findall(text if kind == "add" else other_text)
        matcher = difflib.SequenceMatcher(None, a_tokens, b_tokens, autojunk=False)
        parts: list[str] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if kind == "add":
                segment = "".join(b_tokens[j1:j2])
                is_changed = tag in {"replace", "insert"}
            else:
                segment = "".join(a_tokens[i1:i2])
                is_changed = tag in {"replace", "delete"}
            if not segment:
                continue
            token = word_token if is_changed else bg_token
            parts.append(self._style(segment, token, background=True))
        return "".join(parts)

    def format_diff_lines(
        self,
        old_text: str,
        new_text: str,
        *,
        start_line: int = 1,
        rejected: bool = False,
        unified_diff_text: str | None = None,
        max_width: int | None = None,
    ) -> tuple[list[str], int, int]:
        """按 ui.md §4.7 格式化 diff 行，返回 (格式化行列表, additions, removals)。"""

        if unified_diff_text:
            rows, additions, removals = _parse_unified_diff_rows(unified_diff_text)
        else:
            rows, additions, removals = _compute_diff_rows(
                old_text, new_text, start_line=start_line, context=_DIFF_CONTEXT_LINES
            )
        if not rows:
            return [], additions, removals
        num_width = max(1, max((len(str(ln)) for _, ln, _, _ in rows if ln is not None), default=1))
        line_limit = (
            max(10, self._terminal_width() - len(_RESULT_INDENT))
            if max_width is None
            else max(10, max_width)
        )
        prefix_width = num_width + 3
        content_width = max(1, line_limit - prefix_width)
        blank_ln = " " * num_width
        formatted: list[str] = []
        for kind, line_no, text, paired in rows:
            if kind == "sep":
                formatted.append(self._style(f"{blank_ln} ...", "inactive"))
                continue
            ln_str = f"{line_no:>{num_width}}" if line_no is not None else blank_ln
            if kind == "ctx":
                first_prefix = f"{ln_str}   "
                cont_prefix = f"{blank_ln}   "
                for seg_idx, segment in enumerate(_wrap_ansi_text(text, content_width)):
                    prefix = first_prefix if seg_idx == 0 else cont_prefix
                    formatted.append(self._style(prefix + segment, "inactive"))
            elif kind == "del":
                first_prefix = f"{ln_str} - "
                cont_prefix = f"{blank_ln} - "
                if rejected:
                    for seg_idx, segment in enumerate(_wrap_ansi_text(text, content_width)):
                        prefix = first_prefix if seg_idx == 0 else cont_prefix
                        formatted.append(self._style(prefix + segment, "inactive"))
                else:
                    styled_body = self._style_diff_text_with_words(text, paired, kind="del")
                    for seg_idx, segment in enumerate(_wrap_ansi_text(styled_body, content_width)):
                        prefix = first_prefix if seg_idx == 0 else cont_prefix
                        styled_prefix = self._style(prefix, "diffRemoved", background=True)
                        formatted.append(styled_prefix + segment)
            elif kind == "add":
                first_prefix = f"{ln_str} + "
                cont_prefix = f"{blank_ln} + "
                if rejected:
                    for seg_idx, segment in enumerate(_wrap_ansi_text(text, content_width)):
                        prefix = first_prefix if seg_idx == 0 else cont_prefix
                        formatted.append(self._style(prefix + segment, "inactive"))
                else:
                    styled_body = self._style_diff_text_with_words(text, paired, kind="add")
                    for seg_idx, segment in enumerate(_wrap_ansi_text(styled_body, content_width)):
                        prefix = first_prefix if seg_idx == 0 else cont_prefix
                        styled_prefix = self._style(prefix, "diffAdded", background=True)
                        formatted.append(styled_prefix + segment)
        return formatted, additions, removals

    def format_todo_item(self, item: dict[str, Any]) -> str:
        """按 ui.md §4.7 格式化单条任务项：待办 / 进行中 / 完成。"""

        text = str(item.get("task") or item.get("content") or "").replace("\r\n", " ").replace("\n", " ").strip()
        status = str(item.get("status") or "pending").lower()
        if status == "completed":
            return self._style(f"☒ {text}", "inactive", strikethrough=True)
        if status == "in_progress":
            return self._style(f"☐ {text}", "text", bold=True)
        return self._style(f"☐ {text}", "text")

    def format_todo_panel(
        self,
        items: list[dict[str, Any]] | None = None,
        *,
        max_items: int = _TODO_PANEL_MAX_ITEMS,
    ) -> list[str]:
        """按 ui.md §4.7 格式化 Ctrl+T 任务列表面板（最多 5 项，超出末行 `… +N more`）。"""

        source = self._todos if items is None else items
        if not source:
            return []
        visible = source[:max_items]
        lines = [self.format_todo_item(item) for item in visible]
        remaining = len(source) - len(visible)
        if remaining > 0:
            lines.append(self._style(f"… +{remaining} more", "inactive"))
        return lines

    def format_plan_box(self, plan: dict[str, Any]) -> list[str]:
        """按 ui.md §4.7 用 `planMode` 圆角边框格式化计划正文（Markdown）。"""

        width = self._terminal_width()
        inner_width = max(10, width - 4)
        raw_lines: list[str] = []
        title = str(plan.get("title") or "").strip()
        if title:
            raw_lines.append(self._style(title, "text", bold=True))
        for body_key in ("markdown", "body", "summary"):
            body = plan.get(body_key)
            if isinstance(body, str) and body.strip():
                if raw_lines:
                    raw_lines.append("")
                for line in body.replace("\r\n", "\n").splitlines():
                    raw_lines.append(self._render_inline(line) if line.strip() else "")
                break
        steps = plan.get("steps") or ()
        if steps:
            if raw_lines:
                raw_lines.append("")
            for index, step in enumerate(steps, 1):
                if isinstance(step, dict):
                    step_title = str(step.get("title") or "").strip()
                    step_status = str(step.get("status") or "pending").strip()
                    step_text = f"{index}. {self._render_inline(step_title)}"
                    if step_status:
                        step_text += self._style(f" · {step_status}", "inactive")
                else:
                    step_text = f"{index}. {self._render_inline(str(step))}"
                raw_lines.append(step_text)
        verification = plan.get("verification") or ()
        if verification:
            if raw_lines:
                raw_lines.append("")
            raw_lines.append(self._style("Verification", "text", bold=True))
            for check in verification:
                raw_lines.append(f"- {self._render_inline(str(check))}")
        if not raw_lines:
            raw_lines.append("")

        top = self._style("╭" + "─" * (width - 2) + "╮", "planMode")
        bottom = self._style("╰" + "─" * (width - 2) + "╯", "planMode")
        left_edge = self._style("│ ", "planMode")
        right_edge = self._style(" │", "planMode")
        boxed = [top]
        for line in raw_lines:
            wrapped = _wrap_ansi_text(line, inner_width) if line else [""]
            for segment in wrapped:
                boxed.append(f"{left_edge}{pad_to_width(segment, inner_width)}{right_edge}")
        boxed.append(bottom)
        return boxed

    def format_plan_approval_prompt(self, *, selected_index: int = 0) -> list[str]:
        """按 ui.md §4.7 格式化计划框下的三选项批准提示。"""

        width = self._terminal_width()
        lines = [self._style(truncate_with_ellipsis(PLAN_APPROVAL_QUESTION, width), "text")]
        for idx, (_, label) in enumerate(PLAN_APPROVAL_OPTIONS):
            prefix = "❯ " if idx == selected_index else "  "
            text = truncate_with_ellipsis(f"{prefix}{idx + 1}. {label}", width)
            token = "suggestion" if idx == selected_index else "text"
            lines.append(self._style(text, token))
        return lines

    def _emit_result_lines(
        self,
        lines: list[str],
        *,
        token: str | None = None,
        max_lines: int | None = None,
        expanded: bool = False,
        wrap: bool = True,
    ) -> None:
        """以 `  ⎿  ` 首行与 5 格续行缩进输出工具结果行，超出时折叠。"""

        visible = lines if (expanded or max_lines is None) else lines[:max_lines]
        avail = max(10, self._terminal_width() - 5)
        first = True
        for raw_line in visible:
            segments = _wrap_ansi_text(raw_line, avail) if wrap else [raw_line]
            for segment in segments:
                prefix = _RESULT_PREFIX if first else _RESULT_INDENT
                first = False
                if token is not None:
                    self._print(self._style(prefix + segment, token))
                else:
                    self._print(prefix + segment)
        if not expanded and max_lines is not None and len(lines) > max_lines:
            hidden = len(lines) - max_lines
            self._print(self._style(f"{_RESULT_INDENT}… +{hidden} lines (ctrl+o to expand)", "inactive"))

    def _extract_todo_items(
        self,
        start: ToolCallStart | None,
        result: ToolCallResult,
    ) -> list[dict[str, Any]]:
        raw = result.raw_output or {}
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            return [item for item in raw["items"] if isinstance(item, dict)]
        args = start.arguments if start is not None else {}
        if isinstance(args, dict) and isinstance(args.get("todos"), list):
            return [item for item in args["todos"] if isinstance(item, dict)]
        return []

    def _render_tool_result_body(
        self,
        start: ToolCallStart | None,
        result: ToolCallResult,
        *,
        expanded: bool = False,
    ) -> None:
        tool_name = result.tool_name
        args = start.arguments if start is not None and isinstance(start.arguments, dict) else {}
        raw = result.raw_output if isinstance(result.raw_output, dict) else {}

        if not result.success:
            err_msg = str(result.error or result.content or "Unknown error").strip()
            if err_msg.startswith("Error:"):
                err_msg = "Error: " + err_msg[len("Error:"):].lstrip()
            else:
                err_msg = f"Error: {err_msg}"
            err_lines = err_msg.splitlines() or ["Error: Unknown error"]
            self._emit_result_lines(
                err_lines,
                token="error",
                max_lines=_DEFAULT_COLLAPSED_LINES,
                expanded=expanded,
            )
            if tool_name in _EDIT_TOOLS and _is_rejected_tool_result(result):
                unified_diff = raw.get("diff") if isinstance(raw.get("diff"), str) else None
                old_str = str(args.get("old_str") or "")
                new_str = str(args.get("new_str") if "new_str" in args else args.get("content") or "")
                start_line = raw.get("start_line") if isinstance(raw.get("start_line"), int) else 1
                if unified_diff or old_str or new_str:
                    diff_lines, _, _ = self.format_diff_lines(
                        old_str,
                        new_str,
                        start_line=start_line,
                        rejected=True,
                        unified_diff_text=unified_diff,
                    )
                    visible_diff = diff_lines if expanded else diff_lines[:_DIFF_COLLAPSED_LINES]
                    for diff_line in visible_diff:
                        self._print(_RESULT_INDENT + diff_line)
                    if not expanded and len(diff_lines) > _DIFF_COLLAPSED_LINES:
                        hidden = len(diff_lines) - _DIFF_COLLAPSED_LINES
                        self._print(self._style(f"{_RESULT_INDENT}… +{hidden} lines (ctrl+o to expand)", "inactive"))
            return

        if tool_name in _TODO_WRITE_TOOLS:
            items = self._extract_todo_items(start, result)
            if items:
                self._todos = [dict(item) for item in items]
                todo_lines = [self.format_todo_item(item) for item in items]
                self._emit_result_lines(todo_lines, max_lines=None, expanded=True, wrap=True)
                return
            self._todos = []
            self._emit_result_lines(["(No content)"], token="inactive", expanded=True)
            return

        if tool_name in _READ_TOOLS:
            if isinstance(raw.get("selected_line_count"), int):
                line_count = raw["selected_line_count"]
            elif isinstance(raw.get("total_lines"), int):
                line_count = raw["total_lines"]
            else:
                line_count = len(result.content.splitlines()) if result.content else 0
            self._print(self._style(f"{_RESULT_PREFIX}Read {line_count} lines", "inactive"))
            if expanded and result.content:
                for line in result.content.splitlines():
                    self._print(_RESULT_INDENT + line)
            return

        if tool_name in _WRITE_TOOLS:
            path = str(args.get("path") or args.get("file_path") or raw.get("path") or "")
            written = args.get("content")
            if isinstance(written, str):
                written_lines = written.splitlines()
                self._print(self._style(f"{_RESULT_PREFIX}Wrote {len(written_lines)} lines to {path}", "inactive"))
                visible = written_lines if expanded else written_lines[:_WRITE_PREVIEW_LINES]
                avail = max(10, self._terminal_width() - 5)
                for line in visible:
                    for segment in _wrap_ansi_text(line, avail):
                        self._print(_RESULT_INDENT + segment)
                if not expanded and len(written_lines) > _WRITE_PREVIEW_LINES:
                    hidden = len(written_lines) - _WRITE_PREVIEW_LINES
                    self._print(self._style(f"{_RESULT_INDENT}… +{hidden} lines (ctrl+o to expand)", "inactive"))
                return
            summary = f"Wrote 0 lines to {path}" if path else (result.content or "(No content)")
            self._print(self._style(f"{_RESULT_PREFIX}{summary}", "inactive"))
            return

        if tool_name in _EDIT_TOOLS:
            path = str(args.get("path") or args.get("file_path") or raw.get("path") or "")
            unified_diff = raw.get("diff") if isinstance(raw.get("diff"), str) else None
            start_line = raw.get("start_line") if isinstance(raw.get("start_line"), int) else 1
            if tool_name == "append_file":
                old_str = ""
                new_str = str(args.get("content") or "")
            else:
                old_str = str(args.get("old_str") or "")
                new_str = str(args.get("new_str") or "")
            diff_lines, additions, removals = self.format_diff_lines(
                old_str,
                new_str,
                start_line=start_line,
                rejected=False,
                unified_diff_text=unified_diff,
            )
            self._print(
                self._style(
                    f"{_RESULT_PREFIX}Updated {path} with {additions} additions and {removals} removals",
                    "inactive",
                )
            )
            visible_diff = diff_lines if expanded else diff_lines[:_DIFF_COLLAPSED_LINES]
            for diff_line in visible_diff:
                self._print(_RESULT_INDENT + diff_line)
            if not expanded and len(diff_lines) > _DIFF_COLLAPSED_LINES:
                hidden = len(diff_lines) - _DIFF_COLLAPSED_LINES
                self._print(self._style(f"{_RESULT_INDENT}… +{hidden} lines (ctrl+o to expand)", "inactive"))
            return

        if tool_name in _SEARCH_TOOLS:
            is_files = (
                tool_name == "glob"
                or raw.get("target") == "files"
                or args.get("target") == "files"
                or args.get("output_mode") == "files_only"
            )
            if is_files:
                if isinstance(raw.get("returned_files"), int):
                    count = raw["returned_files"]
                elif isinstance(raw.get("returned_matches"), int):
                    count = raw["returned_matches"]
                elif isinstance(raw.get("files"), list):
                    count = len(raw["files"])
                else:
                    stripped = result.content.strip()
                    count = 0 if stripped in {"", "No files found.", "No matches found."} else len(stripped.splitlines())
                summary = f"Found {count} files"
            else:
                if isinstance(raw.get("returned_matches"), int):
                    count = raw["returned_matches"]
                elif isinstance(raw.get("matches"), list):
                    count = len(raw["matches"])
                else:
                    stripped = result.content.strip()
                    count = 0 if stripped in {"", "No matches found.", "No files found."} else len(stripped.splitlines())
                summary = f"Found {count} lines"
            self._print(self._style(f"{_RESULT_PREFIX}{summary}", "inactive"))
            if expanded and result.content:
                for line in result.content.splitlines():
                    self._print(_RESULT_INDENT + line)
            return

        text = result.content or ""
        if not text.strip():
            empty = "Done" if self.modern_interactive and tool_name in _COMMAND_TOOLS else "(No content)"
            self._emit_result_lines([empty], token="inactive", expanded=True)
            return
        lines = text.splitlines()
        self._emit_result_lines(
            lines,
            token="inactive" if tool_name not in _COMMAND_TOOLS else None,
            max_lines=_DEFAULT_COLLAPSED_LINES,
            expanded=expanded,
        )

    def _render_completed_tool(
        self,
        start: ToolCallStart | None,
        result: ToolCallResult,
        *,
        expanded: bool = False,
    ) -> None:
        server_name = result.server_name or (start.server_name if start is not None else None)
        tool_id = result.tool_id or (start.tool_id if start is not None else None)
        args = start.arguments if start is not None else None
        status = "success" if result.success else "error"
        self._print(
            self.format_tool_call_line(
                result.tool_name,
                args,
                status=status,
                server_name=server_name,
                tool_id=tool_id,
            )
        )
        self._render_tool_result_body(start, result, expanded=expanded)

    def _capture(self, render: Callable[[], None]) -> str:
        """复用逐条渲染逻辑，为屏幕块生成展开文本。"""

        original = self._output
        buffer = io.StringIO()
        try:
            self._output = buffer
            render()
        finally:
            self._output = original
        return buffer.getvalue().removesuffix("\n")

    def _show_tool(self, start: ToolCallStart | None, result: ToolCallResult) -> None:
        screen = self._screen()
        if screen is None or self.verbose:
            self._render_completed_tool(start, result, expanded=self.verbose)
            return
        expanded = self._capture(lambda: self._render_completed_tool(start, result, expanded=True))
        # 保留调用行与第一条结果。可用列宽要到会话区排版时才知道。
        lines = expanded.split("\n", 2)
        preview = expanded if len(lines) < 3 else f"{lines[0]}\n{lines[1]}…"
        screen.add_block(preview, expanded)

    def _exploration_line(self) -> str:
        parts: list[str] = []
        if self._actions["thought"]:
            parts.append(f"Thought for {int(self._thought_duration)}s")
        for action, (singular, plural) in _EXPLORATION_LABELS.items():
            count = self._actions[action]
            if count:
                parts.append(f"{action} {count} {singular if count == 1 else plural}")
        text = ", ".join(parts)
        if len(self._actions) == 1 and self._actions["thought"]:
            text += " (ctrl+o to expand)"
        text = f"  {text[0].upper()}{text[1:]}"
        return "".join(self._style(part, "inactive", bold=part.isdigit())
                       for part in re.split(r"(\d+)", text) if part)

    def _update_exploration(self, *, thinking: bool = False) -> None:
        # 完整记录视图暂存主屏输出时，已开始的同一组仍更新原来的块。
        screen = self._group_block[0] if self._group_block is not None else self._screen()
        if screen is None:
            return
        if thinking and not self._actions:
            collapsed = self._style("✻ Thinking…", "inactive", italic=True)
        else:
            collapsed = self._exploration_line()
        expanded = "\n".join(self._group_details) or None
        if self._group_block is None:
            self._group_block = screen, screen.add_block(collapsed, expanded)
        else:
            screen.update_block(self._group_block[1], collapsed, expanded)

    def _finish_thinking(self) -> None:
        if self._thought_started is None:
            return
        self._thought_duration += max(0, self._clock() - self._thought_started)
        self._thought_started = None
        self._actions["thought"] += 1
        self._thinking_finished = True
        self._group_details.append("\n".join(
            self._style(line, "inactive", italic=True)
            for line in "".join(self._thinking_buffer).splitlines()
        ))
        self._thinking_buffer.clear()
        self._update_exploration()

    def _flush_exploration(self, *, emit: bool = True) -> None:
        self._finish_thinking()
        if not self._actions:
            return
        if emit and self._group_block is None:
            self._print(self._exploration_line())
        self._last_exploration = "\n".join(self._group_details)
        self._last_detail_kind = "exploration"
        self._group_details.clear()
        self._actions.clear()
        self._thought_duration = 0
        self._group_block = None

    def _flush_mcp_group(self) -> None:
        if not self._mcp_group:
            self._mcp_group_server = None
            return
        server = self._mcp_group_server or ""
        group = list(self._mcp_group)
        self._mcp_group = []
        self._mcp_group_server = None
        if len(group) == 1:
            start, result = group[0]
            self._show_tool(start, result)
            self._last_detail_kind = "tool"
            return
        self._last_mcp_group = (server, group)
        self._last_detail_kind = "mcp_group"
        all_ok = all(result.success for _, result in group)
        dot = self._style("●", "success" if all_ok else "error")
        label = self._style(f"Called {server} {len(group)} times", "text", bold=True)
        screen = self._screen()
        if screen is None:
            self._print(f"{dot} {label}")
        else:
            def expand() -> None:
                for start, result in group:
                    self._render_completed_tool(start, result, expanded=True)
            screen.add_block(f"{dot} {label}", self._capture(expand))

    def toggle_details(self) -> None:
        self.verbose = not self.verbose
        if not self.verbose:
            return
        self._flush_exploration(emit=False)
        if self._last_detail_kind == "exploration":
            self._print(self._last_exploration)
            return
        if self._thinking_buffer:
            full_thinking = "".join(self._thinking_buffer)
            for line in full_thinking.splitlines():
                self._print(self._style(line, "inactive", italic=True))
        if self._mcp_group:
            server = self._mcp_group_server or ""
            group = list(self._mcp_group)
            self._mcp_group = []
            self._mcp_group_server = None
            self._last_mcp_group = (server, group)
            for start, result in group:
                self._render_completed_tool(start, result, expanded=True)
            return
        if self._last_detail_kind == "mcp_group" and self._last_mcp_group is not None:
            _, group = self._last_mcp_group
            for start, result in group:
                self._render_completed_tool(start, result, expanded=True)
            return
        if self._last_detail_kind == "compaction" and self._last_compaction is not None:
            compaction = self._last_compaction
            details = [f"mode: {compaction.mode}"]
            if compaction.resource_shedding is not None:
                details.extend((
                    f"resource bodies unloaded: {compaction.resource_shedding['transformed']}",
                    f"resource tokens saved: {compaction.resource_shedding['tokens_saved']}",
                    f"summary calls: {compaction.summary_calls}",
                ))
            if compaction.summary_path:
                details.append(f"summary: {compaction.summary_path}")
            self._emit_result_lines(details, token="inactive", expanded=True)
            return
        if self._last_detail_kind == "shell" and self._last_shell_result is not None:
            self._render_shell_result_body(self._last_shell_result, expanded=True)
            return
        if self.last_tool is not None:
            self._render_tool_result_body(self._last_tool_start, self.last_tool, expanded=True)

    def render(self, event: AgentEvent, *, replayed: bool = False,
               replay_record: TurnRecord | None = None) -> None:
        record = replay_record if replayed else None
        if (isinstance(event, DoneEvent) and self.modern_interactive
                and not replayed and self._run_started_at is not None):
            self.last_turn_record = record = self._turn_record()
        summary_error: OSError | None = None
        summary = None
        if self.transcript is not None and not isinstance(event, LLMOutputEvent):
            if (isinstance(event, SummarizationEvent) and event.mode == "summary"
                    and self._compaction_summary is not None):
                try:
                    summary = self._compaction_summary(event)
                    if summary:
                        summary = redact_diagnostic_text(strip_terminal_controls(summary)).strip() or None
                except OSError as exc:
                    summary_error = exc
            self._record(cli_transcript.ENTRY_EVENT, cli_transcript.recorded_event(event),
                         summary=summary, replayed=replayed, turn=record)
        if not isinstance(event, (ContentEvent, LLMActivityEvent)):
            self._flush()
        if not isinstance(event, (ThinkingEvent, LLMActivityEvent)):
            self._finish_thinking()
        if not isinstance(event, (StepStart, StepEnd, ThinkingEvent, ToolCallStart, ToolCallResult,
                                  LLMActivityEvent, LLMOutputEvent, TokenUsageEvent, LogFileEvent)):
            self._flush_exploration()
        if not isinstance(
            event,
            (StepStart, StepEnd, ToolCallStart, ToolCallResult, LLMOutputEvent, TokenUsageEvent, LLMActivityEvent),
        ):
            self._flush_mcp_group()
        match event:
            case StepStart():
                self.activity = "thinking"
                self._turn_metrics.started = None
                self._reset_output_tokens()
                self._thinking = False
                self._thinking_shown_collapsed = False
                self._thinking_streaming_verbose = False
                self._rendered = False
                self._assistant_started = False
                self._last_line_blank = False
            case ThinkingEvent(content=text):
                self.activity = "thinking"
                text = strip_terminal_controls(text) if text else text
                if self._thinking_finished:
                    self._thinking_buffer = []
                    self._thinking_shown_collapsed = False
                    self._thinking_finished = False
                if text:
                    if event._streaming and not replayed:
                        self._turn_metrics.streaming(self._clock())
                    self._estimate_stream(text)
                    self._thinking_buffer.append(text)
                if self.verbose:
                    if text:
                        self._print(
                            self._style(text, "inactive", italic=True),
                            end="" if event._streaming else "\n",
                            flush=True,
                        )
                        self._thinking = True
                        self._thinking_streaming_verbose = bool(event._streaming)
                elif self.modern_interactive:
                    if self._thought_started is None:
                        self._thought_started = self._clock()
                        self._update_exploration(thinking=True)
                elif not self._thinking_shown_collapsed:
                    self._print(self._style("✻ Thinking…", "inactive", italic=True))
                    self._thinking_shown_collapsed = True
            case ContentEvent(content=text):
                self._flush_mcp_group()
                self.activity = "responding"
                if text and not event._header:
                    if event._streaming and not replayed:
                        self._turn_metrics.streaming(self._clock())
                    self._estimate_stream(text)
                self._thinking_finished = True
                if self._thinking_streaming_verbose:
                    self._print()
                    self._thinking_streaming_verbose = False
                if event._header:
                    pass
                elif event._streaming:
                    self._content(text)
                else:
                    self._content(text)
                    self._flush()
                    if not replayed and self.status_refresh is not None:
                        self.status_refresh()
            case ToolCallStart(user_visible=True):
                mcp_identity = _parse_mcp_identity(
                    event.tool_name,
                    server_name=event.server_name,
                    tool_id=event.tool_id,
                )
                if mcp_identity is None or (
                    self._mcp_group_server is not None and mcp_identity[0] != self._mcp_group_server
                ):
                    self._flush_mcp_group()
                if mcp_identity is not None or _exploration_action(event.tool_name, event.arguments) is None:
                    self._flush_exploration()
                self._pending_tools[event.tool_call_id] = event
                self.activity = "running"
                self._thinking_finished = True
                self._assistant_started = False
                self._last_line_blank = False
            case ToolCallResult(user_visible=True):
                start = self._pending_tools.pop(event.tool_call_id, None)
                if self.activity == "approval required":
                    self.activity = "running"
                self.last_tool = event
                self._last_tool_start = start
                raw = event.raw_output if isinstance(event.raw_output, dict) else None
                if (
                    raw is not None
                    and raw.get("type") == "plan_snapshot"
                    and isinstance(raw.get("approval"), dict)
                    and raw["approval"].get("state") == "pending"
                ):
                    self._flush_exploration()
                    self._flush_mcp_group()
                    self._show_tool(start, event)
                    self._last_detail_kind = "tool"
                    self.activity = "plan pending"
                    self.pending_plan = raw
                    plan = raw.get("plan")
                    if isinstance(plan, dict) and plan:
                        for line in self.format_plan_box(plan):
                            self._print(line)
                    return
                server_name = event.server_name or (start.server_name if start is not None else None)
                tool_id = event.tool_id or (start.tool_id if start is not None else None)
                mcp_identity = _parse_mcp_identity(
                    event.tool_name,
                    server_name=server_name,
                    tool_id=tool_id,
                )
                action = _exploration_action(event.tool_name, start.arguments if start else {})
                if self.modern_interactive and not self.verbose and event.success and action and not mcp_identity:
                    self._flush_mcp_group()
                    self._actions[action] += 1
                    self._group_details.append(self._capture(
                        lambda: self._render_completed_tool(start, event, expanded=True)
                    ))
                    self._update_exploration()
                    return
                self._flush_exploration()
                if mcp_identity is not None and not self.verbose and (event.success or not self.modern_interactive):
                    mcp_server = mcp_identity[0]
                    if self._mcp_group_server is not None and self._mcp_group_server != mcp_server:
                        self._flush_mcp_group()
                    self._mcp_group_server = mcp_server
                    self._mcp_group.append((start, event))
                    self._last_detail_kind = "mcp_group"
                else:
                    self._flush_mcp_group()
                    self._show_tool(start, event)
                    self._last_detail_kind = "tool"
            case LLMOutputEvent(usage=usage):
                if not replayed:
                    self._turn_metrics.finish_call(self._clock(), usage)
                    if usage:
                        self._record_cache_usage(usage)
                if usage:
                    self.usage = dict(usage)
                    self._update_tokens_from_usage(usage)
                    if self.usage_reported is not None:
                        self.usage_reported(usage)
                if self.status_refresh is not None:
                    self.status_refresh()
            case TokenUsageEvent(total_tokens=total_tokens):
                if total_tokens > 0:
                    self._total_tokens = total_tokens
            case LLMActivityEvent(payload=payload):
                if isinstance(payload, dict):
                    if not replayed and payload.get("phase") in {"provider_stream", "tool_arguments"}:
                        self._turn_metrics.streaming(self._clock())
                    self._update_tokens_from_usage(payload)
            case SummarizationEvent(estimated_tokens=before, api_tokens=api_tokens, estimated_after=after, mode=mode, error=err):
                self._last_compaction = event
                self._last_detail_kind = "compaction"
                if (err and mode != "fallback") or mode in {"blocked", "error", "failed"}:
                    message = err or "Context limit reached · /compact or /clear to continue"
                    self._render_error_lines(message)
                elif mode == "unchanged":
                    self._emit_result_lines([
                        f"Context unchanged ({before:,} estimated tokens). The summary would not save space.",
                    ], token="inactive")
                elif self.modern_interactive and mode == "fallback":
                    note = "Using the local fallback; some earlier messages may be omitted."
                    if event.trigger_source == "manual":
                        note = "Earlier messages omitted from context; originals remain in the session log."
                    self._emit_result_lines([
                        f"No new summary · {before:,} → {after:,} estimated tokens", note,
                    ], token="warning")
                elif self.modern_interactive and event.trigger_source == "manual" and mode == "summary":
                    lines = [f"Compacted · {before:,} → {after:,} estimated tokens"]
                    if summary:
                        lines[0] += " (ctrl+o to see full summary)"
                        preview = " ".join(summary.split())
                        lines.append(truncate_with_ellipsis(preview, self._terminal_width() - 5))
                    self._emit_result_lines(lines, token="inactive")
                    if event.head_truncated:
                        self._emit_result_lines([
                            "Summary excludes some earlier messages. Originals remain in the session log.",
                        ], token="warning")
                elif self.modern_interactive and mode != "resource_shedding":
                    self._print(self._style(f"{_RESULT_PREFIX}Compacted (ctrl+o to see full summary)", "inactive"))
                else:
                    before_tokens = before if before > 0 else api_tokens
                    shedding = mode == "resource_shedding"
                    label = "● Unloaded resource text" if shedding else "● Compacted conversation"
                    if self.modern_interactive and shedding and event.resource_shedding is not None:
                        label += f" ({event.resource_shedding['transformed']} bodies)"
                    self._print(self._style(label, "text"))
                    self._print(
                        self._style(
                            f"{_RESULT_PREFIX}{_format_token_count(before_tokens)} → "
                            f"{_format_token_count(after)} tokens "
                            + ("(no summary model call)" if shedding else "(ctrl+o to see full summary)"),
                            "inactive",
                        )
                    )
                if self.status_refresh is not None:
                    self.status_refresh()
            case PlanSnapshotEvent(payload=payload):
                approval_state = (payload.get("approval") or {}).get("state")
                self.activity = "plan pending" if approval_state == "pending" else "running"
                plan = payload.get("plan") or {}
                if plan and approval_state != "drafting":
                    for line in self.format_plan_box(plan):
                        self._print(line)
                if approval_state == "pending":
                    self.pending_plan = payload
                else:
                    self.pending_plan = None
            case ArtifactEvent(filename=name, rel_path=path, size=size):
                self._print(self._style(f"↳ {name} · {_format_size(size)} · {path}", "text"))
            case SubAgentEvent(event=inner, title=title, task_preview=preview):
                self.activity = "running"
                label = (title or preview)[:48]
                if isinstance(inner, ToolCallStart) and inner.user_visible:
                    inner_name = tool_display_name(
                        inner.tool_name,
                        server_name=inner.server_name,
                        tool_id=inner.tool_id,
                    )
                    self._print(self._style(f"  ┊ {label} · {inner_name}", "inactive"))
                elif isinstance(inner, DoneEvent):
                    self._print(self._style(f"  ┊ {label} · {inner.stop_reason.value}", "inactive"))
                elif isinstance(inner, LLMOutputEvent) and inner.usage and not replayed:
                    # 并行子代理参与缓存计权，不能把它们的输出除以主模型的耗时。
                    self._record_cache_usage(inner.usage)
                    if self.usage_reported is not None:
                        self.usage_reported(inner.usage, main=False)
            case PermissionRequestEvent(reason=reason):
                self.activity = "approval required"
                self._print(self._style(f"◇ {reason}", "warning"))
            case InjectedMessageEvent(content=text, user_visible=True):
                self._print(self._style(f"↪ Steering accepted: {text[:120]}", "inactive"))
            case ErrorEvent():
                self._thinking_finished = True
                self._last_error = event.message.strip()
                self._context_error = _is_context_limit_error(event)
                if self._context_error:
                    self._render_error_lines("Context limit reached · /compact or /clear to continue")
                elif (self.modern_interactive and (event.error_details or {}).get("source") == "llm_provider"
                      and event.error_category in TRANSPORT_ERROR_MESSAGES):
                    self._render_error_lines(TRANSPORT_ERROR_MESSAGES[event.error_category])
                else:
                    self._render_error_lines(event.message)
            case DoneEvent(stop_reason=reason, final_content=content):
                end_line = record.line() if record and reason == StopReason.END_TURN else None
                repeated_error = (reason in {StopReason.ERROR, StopReason.MAX_TOKENS, StopReason.MAX_STEPS}
                                  and self._last_error == content.strip())
                context_error = self._context_error
                self.activity = "ready"
                self._thinking_finished = True
                if reason in {StopReason.CANCELLED, StopReason.INTERRUPTED} and self._pending_tools:
                    for pending in self._pending_tools.values():
                        self._print(
                            self.format_tool_call_line(
                                pending.tool_name,
                                pending.arguments,
                                status="error",
                                server_name=pending.server_name,
                                tool_id=pending.tool_id,
                            )
                        )
                self._pending_tools.clear()
                if not self._rendered and content and not repeated_error:
                    if reason == StopReason.ERROR:
                        self._render_error_lines(content)
                    else:
                        self._content(content)
                        self._flush()
                if end_line is not None:
                    self._emit_blank_line()
                self._assistant_started = False
                self._last_line_blank = False
                if reason in {StopReason.CANCELLED, StopReason.INTERRUPTED}:
                    self._print(self._style("  ⎿  Interrupted by user", "error"))
                elif reason == StopReason.MAX_TOKENS and not context_error:
                    self._render_error_lines("Context limit reached · /compact or /clear to continue")
                elif reason == StopReason.MAX_STEPS:
                    self._render_error_lines("Step limit reached · send a follow-up message to continue")
                elif end_line is not None:
                    self._print(self._style(end_line, "inactive"))
            case _:
                pass
        if summary_error is not None:
            self._emit_result_lines([f"Error: {summary_error}"], token="error", expanded=True)


__all__ = [
    "CliRenderer",
    "Colors",
    "PLAN_APPROVAL_OPTIONS",
    "PLAN_APPROVAL_QUESTION",
    "SPINNER_FRAMES",
    "SPINNER_INTERVAL_SECONDS",
    "SPINNER_STATIC",
    "TOOL_DISPLAY_NAMES",
    "TerminalRenderer",
    "_format_size",
    "_format_token_count",
    "_wrap_ansi_text",
    "render_agent_events",
    "tool_display_name",
]
