"""Terminal-only rendering for the backward-compatible CLI Agent facade."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from box_agent import cli_theme
from box_agent.cli_theme import Colors
from box_agent.events import (
    AgentEvent,
    ArtifactEvent,
    ContentEvent,
    DoneEvent,
    ErrorEvent,
    InjectedMessageEvent,
    LogFileEvent,
    MemoryProposalEvent,
    PermissionRequestEvent,
    StepEnd,
    StepStart,
    StopReason,
    SubAgentEvent,
    SummarizationEvent,
    ThinkingEvent,
    ToolCallResult,
    ToolCallStart,
    LLMOutputEvent,
    PlanSnapshotEvent,
)
from box_agent.utils import calculate_display_width

if TYPE_CHECKING:
    from box_agent.agent import Agent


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
        self.theme = theme or cli_theme.resolve_theme("auto", color=True)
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
                if event.mode == "fallback":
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


class TerminalRenderer:
    """Compact terminal presentation without changing the agent event stream."""

    def __init__(self, *, verbose: bool = False, color: bool | None = None) -> None:
        self.verbose = verbose
        self.theme = cli_theme.resolve_theme("auto", stream=sys.stdout, color=color)
        self.color = self.theme.enabled
        self.streaming_active = False
        self.activity = "ready"
        self.usage: dict[str, Any] = {}
        self.last_tool: ToolCallResult | None = None
        self._line = ""
        self._code: list[str] | None = None
        self._language = ""
        self._rendered = False
        self._thinking = False

    def _style(self, value: str, token: str, *, bold: bool = False) -> str:
        return self.theme.ansi(value, token, bold=bold)

    def _markdown(self, line: str) -> None:
        if line.startswith("```"):
            if self._code is None:
                self._code = []
                self._language = line[3:].strip()
                print(self._style(f"  ┌ {self._language or 'code'}", "subtle"))
            else:
                self._finish_code()
            return
        if self._code is not None:
            self._code.append(line)
            return
        if self.color:
            line = re.sub(r"^(#{1,6})\s+(.+)$", lambda m: self._style(m[2], "text", bold=True), line)
            line = re.sub(r"\*\*(.+?)\*\*", lambda m: self._style(m[1], "text", bold=True), line)
            line = re.sub(r"`([^`]+)`", lambda m: self._style(m[1], "permission"), line)
        print(line)

    def _finish_code(self) -> None:
        if self._code is None:
            return
        code = "\n".join(self._code)
        if self.color and code:
            from pygments import highlight
            from pygments.formatters import Terminal256Formatter
            from pygments.lexers import get_lexer_by_name, TextLexer
            from pygments.util import ClassNotFound

            try:
                lexer = get_lexer_by_name(self._language)
            except ClassNotFound:
                lexer = TextLexer()
            code = highlight(code, lexer, Terminal256Formatter(style=self.theme.pygments_style())).rstrip("\n")
        for line in code.splitlines():
            print("  │ " + line)
        print(self._style("  └", "subtle"))
        self._code = None

    def _flush(self) -> None:
        if self._line:
            self._markdown(self._line)
            self._line = ""
        self._finish_code()
        self.streaming_active = False

    def _content(self, text: str) -> None:
        self._rendered |= bool(text.strip())
        self._line += text
        while "\n" in self._line:
            line, self._line = self._line.split("\n", 1)
            self._markdown(line)
        self.streaming_active = True

    def toggle_details(self) -> None:
        self.verbose = not self.verbose
        print(self._style(f"Tool details {'on' if self.verbose else 'off'}", "inactive"))
        if self.verbose and self.last_tool is not None:
            print(self.last_tool.content if self.last_tool.success else self.last_tool.error)

    def render(self, event: AgentEvent) -> None:
        if not isinstance(event, ContentEvent):
            self._flush()
        match event:
            case StepStart(step=step):
                self.activity = f"thinking · step {step}"
                self._thinking = False
                self._rendered = False
            case ThinkingEvent(content=text):
                self.activity = "thinking"
                if self.verbose and text:
                    print(self._style(text, "inactive"), end="" if event._streaming else "\n", flush=True)
                    self._thinking = True
            case ContentEvent(content=text):
                self.activity = "responding"
                if event._header:
                    if self._thinking:
                        print()
                    print(self._style("● Box Agent", "text", bold=True))
                elif event._streaming:
                    self._content(text)
                else:
                    if not self._rendered:
                        print(self._style("● Box Agent", "text", bold=True))
                    self._content(text)
                    self._flush()
            case ToolCallStart(tool_name=name, arguments=arguments, user_visible=True):
                self.activity = name
                detail = next((str(arguments[key]) for key in
                               ("command", "path", "file_path", "query", "url", "task")
                               if key in arguments), "")
                label = detail.replace("\n", " ")
                if len(label) > 96:
                    label = label[:93] + "…"
                print(self._style(f"● {name}", "warning") + (f"  {label}" if label else ""))
                if self.verbose:
                    print(json.dumps(arguments, indent=2, ensure_ascii=False))
            case ToolCallResult(success=ok, content=content, error=error, user_visible=True):
                self.last_tool = event
                text = content if ok else str(error or content)
                lines = text.splitlines()
                visible = lines if self.verbose else lines[:3]
                for line in visible:
                    print(self._style("  ⎿ " + line, "inactive" if ok else "error"))
                if not self.verbose and len(lines) > 3:
                    print(self._style(f"    … {len(lines) - 3} more lines · Ctrl+O to expand", "inactive"))
            case LLMOutputEvent(usage=usage):
                if usage:
                    self.usage = dict(usage)
            case SummarizationEvent(estimated_tokens=before, estimated_after=after, mode=mode):
                self.activity = "compacting"
                print(self._style(f"◌ Context compacted · {before:,} → {after:,} tokens · {mode}", "warning"))
            case PlanSnapshotEvent(payload=payload):
                self.activity = "plan updated"
                plan = payload.get("plan") or {}
                if plan:
                    print(self._style(f"◇ Plan: {plan.get('title', '')}", "text", bold=True))
                    for index, step in enumerate(plan.get("steps", ()), 1):
                        print(f"  {index}. {step.get('title', '')} · {step.get('status', 'pending')}")
                    for check in plan.get("verification", ()):
                        print(f"  Verify: {check}")
                if (payload.get("approval") or {}).get("state") == "pending":
                    print(self._style("  Waiting for approval · /approve to execute · /deny to reject", "warning"))
            case ArtifactEvent(filename=name, rel_path=path, size=size):
                print(self._style(f"↳ {name} · {_format_size(size)} · {path}", "text"))
            case SubAgentEvent(event=inner, title=title, task_preview=preview):
                label = (title or preview)[:48]
                if isinstance(inner, ToolCallStart) and inner.user_visible:
                    print(self._style(f"  ┊ {label} · {inner.tool_name}", "inactive"))
                elif isinstance(inner, DoneEvent):
                    print(self._style(f"  ┊ {label} · {inner.stop_reason.value}", "inactive"))
            case PermissionRequestEvent(reason=reason):
                self.activity = "approval required"
                print(self._style(f"◇ {reason}", "warning"))
            case InjectedMessageEvent(content=text, user_visible=True):
                print(self._style(f"↪ Steering accepted: {text[:120]}", "inactive"))
            case ErrorEvent(message=message):
                print(self._style(f"✗ {message}", "error"))
            case DoneEvent(stop_reason=reason, final_content=content):
                self.activity = "ready"
                if not self._rendered and content:
                    self._content(content)
                    self._flush()
                if reason in {StopReason.CANCELLED, StopReason.MAX_STEPS, StopReason.WAITING_FOR_USER}:
                    print(self._style(f"◌ {reason.value.replace('_', ' ')}", "warning"))
            case _:
                pass


__all__ = ["CliRenderer", "TerminalRenderer", "Colors", "_format_size", "render_agent_events"]
