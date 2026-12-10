"""Terminal-only rendering for the backward-compatible CLI Agent facade."""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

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


class Colors:
    """ANSI color definitions shared by CLI-facing renderers."""

    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    BLACK = "\033[30m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"
    BRIGHT_BLACK = "\033[90m"
    BRIGHT_RED = "\033[91m"
    BRIGHT_GREEN = "\033[92m"
    BRIGHT_YELLOW = "\033[93m"
    BRIGHT_BLUE = "\033[94m"
    BRIGHT_MAGENTA = "\033[95m"
    BRIGHT_CYAN = "\033[96m"
    BRIGHT_WHITE = "\033[97m"
    BG_RED = "\033[41m"
    BG_GREEN = "\033[42m"
    BG_YELLOW = "\033[43m"
    BG_BLUE = "\033[44m"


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

    def __init__(self) -> None:
        self.streaming_active = False
        self._step_content_rendered = False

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
                print(f"{Colors.DIM}📝 Log file: {p}{Colors.RESET}")

            case SummarizationEvent(estimated_tokens=est, api_tokens=api, token_limit=limit):
                print(
                    f"\n{Colors.BRIGHT_YELLOW}📊 Token usage - Local estimate: {est}, "
                    f"API reported: {api}, Limit: {limit}{Colors.RESET}"
                )
                if event.mode == "fallback":
                    print(
                        f"{Colors.BRIGHT_YELLOW}⚠️ Summary provider failed; "
                        "using a bounded deterministic history record."
                        f"{Colors.RESET}"
                    )
                elif event.mode == "blocked":
                    print(
                        f"{Colors.BRIGHT_RED}⛔ Context remains above the safe limit "
                        f"after compaction ({event.estimated_after} tokens).{Colors.RESET}"
                    )
                else:
                    print(
                        f"{Colors.BRIGHT_YELLOW}🔄 Message history compacted to "
                        f"approximately {event.estimated_after} tokens.{Colors.RESET}"
                    )

            case StepStart(step=s, max_steps=mx):
                self._step_content_rendered = False
                box_width = 58
                step_text = f"{Colors.BOLD}{Colors.BRIGHT_CYAN}💭 Step {s}/{mx}{Colors.RESET}"
                step_display_width = calculate_display_width(step_text)
                padding = max(0, box_width - 1 - step_display_width)
                print(f"\n{Colors.DIM}╭{'─' * box_width}╮{Colors.RESET}")
                print(f"{Colors.DIM}│{Colors.RESET} {step_text}{' ' * padding}{Colors.DIM}│{Colors.RESET}")
                print(f"{Colors.DIM}╰{'─' * box_width}╯{Colors.RESET}")

            case ThinkingEvent() if event._streaming:
                if event._header:
                    print(f"\n{Colors.BOLD}{Colors.MAGENTA}🧠 Thinking:{Colors.RESET}")
                else:
                    print(f"{Colors.DIM}{event.content}{Colors.RESET}", end="", flush=True)
                    self.streaming_active = True

            case ThinkingEvent(content=text):
                print(f"\n{Colors.BOLD}{Colors.MAGENTA}🧠 Thinking:{Colors.RESET}")
                print(f"{Colors.DIM}{text}{Colors.RESET}")

            case ContentEvent() if event._streaming:
                if event._header:
                    print(f"\n{Colors.BOLD}{Colors.BRIGHT_BLUE}🤖 Assistant:{Colors.RESET}")
                else:
                    print(f"{event.content}", end="", flush=True)
                    self.streaming_active = True
                    self._step_content_rendered |= bool(event.content.strip())

            case ContentEvent(content=text):
                self._step_content_rendered |= bool(text.strip())
                print(f"\n{Colors.BOLD}{Colors.BRIGHT_BLUE}🤖 Assistant:{Colors.RESET}")
                print(f"{text}")

            case ToolCallStart(tool_name=name, arguments=args, user_visible=user_visible):
                if not user_visible:
                    return
                print(
                    f"\n{Colors.BRIGHT_YELLOW}🔧 Tool Call:{Colors.RESET} "
                    f"{Colors.BOLD}{Colors.CYAN}{name}{Colors.RESET}"
                )
                print(f"{Colors.DIM}   Arguments:{Colors.RESET}")
                truncated = {}
                for key, value in args.items():
                    value_string = str(value)
                    truncated[key] = (
                        value_string[:200] + "..." if len(value_string) > 200 else value
                    )
                for line in json.dumps(truncated, indent=2, ensure_ascii=False).split("\n"):
                    print(f"   {Colors.DIM}{line}{Colors.RESET}")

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
                        text[:300] + f"{Colors.DIM}...{Colors.RESET}"
                        if len(text) > 300
                        else text
                    )
                    print(f"{Colors.BRIGHT_GREEN}✓ Result:{Colors.RESET} {display}")
                    if raw_output and raw_output.get("type") == "memory_search":
                        self.render_memory_search(raw_output)
                else:
                    print(f"{Colors.BRIGHT_RED}✗ Error:{Colors.RESET} {Colors.RED}{err}{Colors.RESET}")

            case ArtifactEvent(kind=kind, filename=fname, rel_path=rel, size=sz):
                size_label = _format_size(sz)
                print(
                    f"{Colors.BRIGHT_CYAN}📎 {kind}{Colors.RESET} {fname} · "
                    f"{size_label} · {Colors.DIM}{rel}{Colors.RESET}"
                )

            case SubAgentEvent(task_preview=preview, event=inner, sub_agent_id=_, title=sub_title):
                raw_label = sub_title or preview
                label = raw_label[:40] + "..." if len(raw_label) > 40 else raw_label
                prefix = f"{Colors.DIM}  ┊ [{label}]{Colors.RESET}"
                match inner:
                    case StepStart(step=s, max_steps=mx):
                        print(f"{prefix}{Colors.DIM} Step {s}/{mx}{Colors.RESET}")
                    case ToolCallStart(tool_name=name, user_visible=True):
                        print(f"{prefix}{Colors.DIM} 🔧 {name}{Colors.RESET}")
                    case ToolCallResult(tool_name=name, success=ok, user_visible=True):
                        mark = "✓" if ok else "✗"
                        print(f"{prefix}{Colors.DIM} {mark} {name}{Colors.RESET}")
                    case ArtifactEvent(filename=fname):
                        print(f"{prefix}{Colors.DIM} 📎 {fname}{Colors.RESET}")
                    case ErrorEvent(message=msg):
                        print(f"{prefix}{Colors.DIM} ❌ {msg}{Colors.RESET}")

            case ErrorEvent(message=msg):
                print(f"\n{Colors.BRIGHT_RED}❌ Error:{Colors.RESET} {msg}")

            case PermissionRequestEvent(scope=scope, requested_scope=req_scope, path=path, reason=reason):
                print(f"\n{Colors.BRIGHT_YELLOW}🔒 Permission required: {scope} → {req_scope}{Colors.RESET}")
                if path:
                    print(f"   Path: {path}")
                print(f"   Reason: {reason}")

            case InjectedMessageEvent(content=text, user_visible=user_visible, status=status, local_reply=local_reply):
                if not user_visible:
                    return
                preview = text[:80] + "..." if len(text) > 80 else text
                print(
                    f"\n{Colors.DIM}💉 Injected:{Colors.RESET} "
                    f"{Colors.BRIGHT_WHITE}{preview}{Colors.RESET}"
                )
                if status == "injected" and local_reply is not None:
                    print(local_reply)

            case StepEnd(step=s, elapsed_seconds=el, total_elapsed_seconds=tot):
                print(
                    f"\n{Colors.DIM}⏱️  Step {s} completed in {el:.2f}s "
                    f"(total: {tot:.2f}s){Colors.RESET}"
                )

            case DoneEvent(stop_reason=reason, final_content=_):
                if reason == StopReason.CANCELLED:
                    print(f"\n{Colors.BRIGHT_YELLOW}⚠️  Task cancelled by user.{Colors.RESET}")
                elif reason == StopReason.MAX_STEPS:
                    notice = (
                        "Step limit reached; see the output above for partial results."
                        if self._step_content_rendered else event.final_content
                    )
                    print(f"\n{Colors.BRIGHT_YELLOW}⚠️  {notice}{Colors.RESET}")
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
            print(f"{Colors.BRIGHT_CYAN}🧠 Matched memories:{Colors.RESET} {query}")
            for item in matches:
                if not isinstance(item, dict):
                    continue
                text = str(item.get("text", "")).strip()
                if text:
                    print(f"  {Colors.DIM}{text}{Colors.RESET}")
        else:
            print(f"{Colors.DIM}🧠 Matched memories: none for {query}{Colors.RESET}")


class TerminalRenderer:
    """Compact terminal presentation without changing the agent event stream."""

    def __init__(self, *, verbose: bool = False, color: bool | None = None) -> None:
        self.verbose = verbose
        self.color = (sys.stdout.isatty() and "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb") if color is None else color
        self.streaming_active = False
        self.activity = "ready"
        self.usage: dict[str, Any] = {}
        self.last_tool: ToolCallResult | None = None
        self._line = ""
        self._code: list[str] | None = None
        self._language = ""
        self._rendered = False
        self._thinking = False

    def _style(self, value: str, color: str) -> str:
        return f"{color}{value}{Colors.RESET}" if self.color else value

    def _markdown(self, line: str) -> None:
        if line.startswith("```"):
            if self._code is None:
                self._code = []
                self._language = line[3:].strip()
                print(self._style(f"  ┌ {self._language or 'code'}", Colors.DIM))
            else:
                self._finish_code()
            return
        if self._code is not None:
            self._code.append(line)
            return
        if self.color:
            line = re.sub(r"^(#{1,6})\s+(.+)$", lambda m: self._style(m[2], Colors.BOLD + Colors.CYAN), line)
            line = re.sub(r"\*\*(.+?)\*\*", lambda m: self._style(m[1], Colors.BOLD), line)
            line = re.sub(r"`([^`]+)`", lambda m: self._style(m[1], Colors.GREEN), line)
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
            code = highlight(code, lexer, Terminal256Formatter(style="monokai")).rstrip("\n")
        for line in code.splitlines():
            print("  │ " + line)
        print(self._style("  └", Colors.DIM))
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
        print(self._style(f"Tool details {'on' if self.verbose else 'off'}", Colors.DIM))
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
                    print(self._style(text, Colors.DIM), end="" if event._streaming else "\n", flush=True)
                    self._thinking = True
            case ContentEvent(content=text):
                self.activity = "responding"
                if event._header:
                    if self._thinking:
                        print()
                    print(self._style("● Box Agent", Colors.BOLD + Colors.CYAN))
                elif event._streaming:
                    self._content(text)
                else:
                    if not self._rendered:
                        print(self._style("● Box Agent", Colors.BOLD + Colors.CYAN))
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
                print(self._style(f"● {name}", Colors.YELLOW) + (f"  {label}" if label else ""))
                if self.verbose:
                    print(json.dumps(arguments, indent=2, ensure_ascii=False))
            case ToolCallResult(success=ok, content=content, error=error, user_visible=True):
                self.last_tool = event
                text = content if ok else str(error or content)
                lines = text.splitlines()
                visible = lines if self.verbose else lines[:3]
                for line in visible:
                    print(self._style("  ⎿ " + line, Colors.DIM if ok else Colors.RED))
                if not self.verbose and len(lines) > 3:
                    print(self._style(f"    … {len(lines) - 3} more lines · Ctrl+O to expand", Colors.DIM))
            case LLMOutputEvent(usage=usage):
                if usage:
                    self.usage = dict(usage)
            case SummarizationEvent(estimated_tokens=before, estimated_after=after, mode=mode):
                self.activity = "compacting"
                print(self._style(f"◌ Context compacted · {before:,} → {after:,} tokens · {mode}", Colors.YELLOW))
            case PlanSnapshotEvent(payload=payload):
                self.activity = "plan updated"
                plan = payload.get("plan") or {}
                if plan:
                    print(self._style(f"◇ Plan: {plan.get('title', '')}", Colors.BOLD + Colors.CYAN))
                    for index, step in enumerate(plan.get("steps", ()), 1):
                        print(f"  {index}. {step.get('title', '')} · {step.get('status', 'pending')}")
                    for check in plan.get("verification", ()):
                        print(f"  Verify: {check}")
                if (payload.get("approval") or {}).get("state") == "pending":
                    print(self._style("  Waiting for approval · /approve to execute · /deny to reject", Colors.YELLOW))
            case ArtifactEvent(filename=name, rel_path=path, size=size):
                print(self._style(f"↳ {name} · {_format_size(size)} · {path}", Colors.CYAN))
            case SubAgentEvent(event=inner, title=title, task_preview=preview):
                label = (title or preview)[:48]
                if isinstance(inner, ToolCallStart) and inner.user_visible:
                    print(self._style(f"  ┊ {label} · {inner.tool_name}", Colors.DIM))
                elif isinstance(inner, DoneEvent):
                    print(self._style(f"  ┊ {label} · {inner.stop_reason.value}", Colors.DIM))
            case PermissionRequestEvent(reason=reason):
                self.activity = "approval required"
                print(self._style(f"◇ {reason}", Colors.YELLOW))
            case InjectedMessageEvent(content=text, user_visible=True):
                print(self._style(f"↪ Steering accepted: {text[:120]}", Colors.DIM))
            case ErrorEvent(message=message):
                print(self._style(f"✗ {message}", Colors.RED))
            case DoneEvent(stop_reason=reason, final_content=content):
                self.activity = "ready"
                if not self._rendered and content:
                    self._content(content)
                    self._flush()
                if reason in {StopReason.CANCELLED, StopReason.MAX_STEPS, StopReason.WAITING_FOR_USER}:
                    print(self._style(f"◌ {reason.value.replace('_', ' ')}", Colors.YELLOW))
            case _:
                pass


__all__ = ["CliRenderer", "TerminalRenderer", "Colors", "_format_size", "render_agent_events"]
