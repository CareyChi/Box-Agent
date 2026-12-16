"""消息、运行中指示器和连续工具在两种终端上的可见行为。"""

from __future__ import annotations

import asyncio
import io
import re

import pytest

from box_agent import cli, cli_theme
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_screen import ScreenTranscript, TranscriptControl
from box_agent.events import (
    ContentEvent,
    DoneEvent,
    ErrorEvent,
    LLMActivityEvent,
    LLMOutputEvent,
    PermissionRequestEvent,
    StepEnd,
    StepStart,
    StopReason,
    SummarizationEvent,
    ThinkingEvent,
    ToolCallResult,
    ToolCallStart,
)
from box_agent.utils.terminal_utils import calculate_display_width


def test_turn_verb_usage_and_clock_survive_tool_and_permission(monkeypatch):
    now = [10.0]
    buffer = io.StringIO()
    renderer = TerminalRenderer(theme="plain", output=buffer, clock=lambda: now[0])
    monkeypatch.setattr("box_agent.cli_renderer.random.choice", lambda verbs: verbs[-1])
    renderer.render(StepStart(1, 4))
    assert renderer.format_indicator() == "✻ Tinkering… (0s)"
    renderer.render(LLMActivityEvent(1, {"input_tokens": 1200}))
    assert renderer.format_indicator() == "✻ Tinkering… (0s · ↑ 1.2k tokens)"
    renderer.render(ThinkingEvent("一段思考", _streaming=True))
    assert "↓ 4 tokens" in renderer.format_indicator()
    renderer.render(ContentEvent("输出" * 100, _streaming=True))
    assert "↓ 218 tokens" in renderer.format_indicator()
    assert renderer.usage == {}
    renderer.render(LLMOutputEvent(1, "", usage={"completion_tokens": 260}))
    assert "↓ 260 tokens" in renderer.format_indicator()
    renderer.render(ToolCallStart("a", "bash", {"command": "pwd"}))
    assert "● Bash(pwd)" in "".join(text for _, text in renderer.live_fragments())
    renderer.render(PermissionRequestEvent(tool_call_id="a", scope="tool", requested_scope="bash", reason="run"))
    assert renderer.live_fragments() == []
    now[0] += 61
    renderer.render(ToolCallResult("a", "bash", True, "/example"))
    assert "Tinkering… (1m 01s" in renderer.format_indicator()
    renderer.render(StepStart(2, 4))
    assert "Tinkering… (1m 01s" in renderer.format_indicator()
    assert "↓ 260" not in renderer.format_indicator()
    now[0] += 64
    renderer.render(DoneEvent(StopReason.END_TURN, "OK"))
    assert renderer.format_indicator() == ""
    assert re.fullmatch(r"✻ Tinkered for 2m 5s · done \d\d:\d\d", buffer.getvalue().splitlines()[-1])


@pytest.mark.parametrize("reason", [StopReason.ERROR, StopReason.MAX_TOKENS,
                                     StopReason.INTERRUPTED, StopReason.CANCELLED])
def test_interrupted_or_failed_turn_never_emits_success_or_repeated_error(reason):
    buffer = io.StringIO()
    renderer = TerminalRenderer(theme="plain", output=buffer)
    renderer.render(StepStart(1, 1))
    if reason in (StopReason.ERROR, StopReason.MAX_TOKENS):
        msg = "API timeout" if reason == StopReason.ERROR else "context length exceeded"
        renderer.render(ErrorEvent(msg, is_fatal=True))
        renderer.render(DoneEvent(reason, msg))
        expected = msg if reason == StopReason.ERROR else "Context limit reached · /compact or /clear to continue"
        assert buffer.getvalue().splitlines() == [f"● {expected}"]
    else:
        renderer.render(DoneEvent(reason, ""))
        assert buffer.getvalue().splitlines() == ["  ⎿  Interrupted by user"]
    assert renderer.live_fragments() == []
    renderer.render(StepStart(1, 1))
    renderer.render(DoneEvent(StopReason.END_TURN, "API timeout"))
    assert buffer.getvalue().splitlines()[-3:-1] == ["● API timeout", ""]


@pytest.mark.parametrize("body", ["Finished", "Finished\n\n", "```\nFinished\n```"])
def test_turn_end_keeps_one_gap_after_answer_but_none_for_replay(body):
    stream = ScreenTranscript()
    renderer = TerminalRenderer(theme="plain", output=stream)
    renderer.render(StepStart(1, 1))
    renderer.render(ContentEvent(body, _streaming=True))
    renderer.render(DoneEvent(StopReason.END_TURN, ""))
    renderer.render(ContentEvent("History"), replayed=True)
    renderer.render(DoneEvent(StopReason.END_TURN, ""), replayed=True)
    rows = _rows(TranscriptControl(stream), 60)
    assert rows[:2] == ["● Finished", " "]
    assert " · done " in rows[2]
    assert rows[3:5] == ["● History", " "]


def test_screen_previews_wide_single_line_result_at_current_width_and_preserves_details():
    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    theme = cli_theme.resolve_theme("dark", env={"COLORTERM": "truecolor"}, color=True)
    renderer = TerminalRenderer(theme=theme, output=stream, width=120)
    payload = '{"结果":"' + "晴天" * 11 + '"}'
    renderer.render(ToolCallStart("a", "web_search", {"query": "天气"}))
    renderer.render(ToolCallResult("a", "web_search", True, payload))
    renderer.render(ContentEvent("OK"))
    for width in (48, 19, 25):
        header, result, answer = _rows(control, width)[:3]
        assert header == "● Web Search(天气)"
        assert result.startswith('  ⎿  {"结果":') and result.endswith("…")
        assert calculate_display_width(result) <= width
        assert answer == "● OK"
        assert any(style for style, _ in control.create_content(width, 10).get_line(1))
    stream.set_all_expanded(True)
    assert "".join(_rows(control, 25)[1:4]) == f"  ⎿  {payload}"
    stream.set_all_expanded(False)
    assert _rows(control, 90)[1] == f"  ⎿  {payload}"


def test_server_context_category_precedes_localized_text():
    out = io.StringIO()
    renderer = TerminalRenderer(theme="plain", output=out)
    renderer.render(ErrorEvent("超过上下文长度", error_category="context_length", is_fatal=True))
    renderer.render(DoneEvent(StopReason.ERROR, "超过上下文长度"))
    assert out.getvalue().splitlines() == ["● Context limit reached · /compact or /clear to continue"]


def test_retry_clear_removes_message_and_does_not_print_diagnostics(capsys):
    # Adding a deadline to this fractional clock and subtracting it rounds above 10s.
    indicator = cli._RetryIndicator(clock=lambda: 6.036)

    async def run():
        indicator.schedule(RuntimeError("Request failed Authorization: Bearer fake-token"), 2, 4, 10)
        line = "".join(text for _, text in indicator.fragments(120))
        assert "fake-token" not in line
        assert "retrying in 10s · attempt 2/4" in line
        indicator.clear()
        assert indicator.fragments(120) == []

    asyncio.run(run())
    assert capsys.readouterr().out == ""


def test_classic_groups_across_steps_and_keeps_failure_separate():
    now = [0.0]
    out = io.StringIO()
    renderer = TerminalRenderer(theme="plain", width=120, output=out, clock=lambda: now[0])
    renderer.render(StepStart(1, 5))
    renderer.render(ThinkingEvent("private"))
    now[0] += 1
    for index, (tool, args) in enumerate([
        ("read_file", {"path": "a.py"}),
        ("read_file", {"path": "b.py"}),
        ("grep", {"pattern": "abc"}),
        ("bash", {"command": "ls -a"}),
        ("bash", {"command": "pwd"}),
    ]):
        renderer.render(ToolCallStart(str(index), tool, args))
        renderer.render(ToolCallResult(str(index), tool, True, "result"))
        renderer.render(StepEnd(index + 1, 1, index + 1))
    assert out.getvalue() == ""
    renderer.render(ToolCallStart("f", "read_file", {"path": "c.py"}))
    renderer.render(ToolCallResult("f", "read_file", False, "", error="not found"))
    assert out.getvalue().splitlines() == [
        "  Thought for 1s, read 2 files, searched for 1 pattern, listed 1 directory, ran 1 shell command",
        "● Read(c.py)",
        "  ⎿  Error: not found",
    ]


def _rows(control, width):
    content = control.create_content(width, 10)
    return ["".join(text for _, text in content.get_line(i)) for i in range(content.line_count)]


def test_screen_updates_one_group_in_place_and_click_expands_every_result():
    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    renderer = TerminalRenderer(theme="plain", output=stream)
    for ident in ("a", "b"):
        renderer.render(ToolCallStart(ident, "read_file", {"path": f"{ident}.py"}))
        renderer.render(ToolCallResult(ident, "read_file", True, f"line-{ident}"))
        expected = "  Read 1 file" if ident == "a" else "  Read 2 files"
        assert [line for line in _rows(control, 40) if line.strip()] == [expected]
    renderer.render(ContentEvent("Finished"))
    assert [line for line in _rows(control, 40) if line.strip()] == ["  Read 2 files", "● Finished"]
    stream.toggle_block(stream._entries[0].block.id)
    assert [line for line in _rows(control, 40) if line.strip()] == [
        "● Read(a.py)", "  ⎿  Read 1 lines", "     line-a",
        "● Read(b.py)", "  ⎿  Read 1 lines", "     line-b", "● Finished",
    ]


def test_screen_keeps_expanded_shell_and_mcp_results():
    from types import SimpleNamespace

    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    renderer = TerminalRenderer(theme="plain", output=stream)
    renderer.render_shell_result(SimpleNamespace(exit_code=0, output="one\ntwo\nthree\nfour"))
    for ident in ("a", "b"):
        renderer.render(ToolCallStart(ident, "query", {"query": ident}, server_name="demo"))
        renderer.render(ToolCallResult(ident, "query", True, f"result {ident}", server_name="demo"))
    renderer.render(ContentEvent("OK"))
    assert [line for line in _rows(control, 60) if line.strip()] == [
        "  ⎿  one", "     two", "     three", "     … +1 lines (ctrl+o to expand)",
        "● Called demo 2 times", "● OK",
    ]
    stream.set_all_expanded(True)
    assert [line for line in _rows(control, 60) if line.strip()] == [
        "  ⎿  one", "     two", "     three", "     four",
        "● demo - query (MCP)(a)", "  ⎿  result a",
        "● demo - query (MCP)(b)", "  ⎿  result b", "● OK",
    ]


def test_user_message_reflows_at_cjk_display_width():
    stream = ScreenTranscript()
    control = TranscriptControl(stream)
    theme = cli_theme.resolve_theme("dark", env={"COLORTERM": "truecolor"}, color=True)
    renderer = TerminalRenderer(theme=theme, output=stream)
    renderer.render_user_echo("界" * 12 + "\nend")
    for width in (40, 20, 60):
        rows = [line for line in _rows(control, width) if line.strip()]
        assert all(calculate_display_width(row) == width for row in rows)
        assert rows[0].startswith("❯ ")
        assert all(row.startswith("  ") for row in rows[1:])
        assert "".join(row[2:].rstrip() for row in rows) == "界" * 12 + "end"


def test_compatibility_rendering_keeps_tool_and_summary_text_without_turn_line():
    out = io.StringIO()
    renderer = TerminalRenderer(theme="plain", modern_interactive=False, output=out)
    renderer.render(StepStart(1, 1))
    renderer.render(ToolCallStart("a", "bash", {"command": "pwd"}))
    renderer.render(ToolCallResult("a", "bash", True, "1\n2\n3\n4\n5"))
    renderer.render(SummarizationEvent(5000, 5000, 8000, estimated_after=1200))
    renderer.render(DoneEvent(StopReason.END_TURN, "answer"))
    assert out.getvalue().splitlines() == [
        "● Bash(pwd)", "  ⎿  1", "     2", "     3", "     … +2 lines (ctrl+o to expand)",
        "● Compacted conversation", "  ⎿  5.0k → 1.2k tokens (ctrl+o to see full summary)", "● answer",
    ]


@pytest.mark.parametrize("modern", [True, False])
async def test_automatic_summary_indicator_through_cli_turn(tmp_path, monkeypatch, modern):
    from box_agent.cli_settings import CLISettings
    from box_agent.context_control import configure_context
    from tests.test_context_control import session_at

    session, model = session_at(tmp_path)
    out = io.StringIO()
    renderer = TerminalRenderer(theme="plain", output=out, modern_interactive=modern)
    session.agent._cli_renderer = renderer
    session._terminal_settings = CLISettings()
    configure_context(session, compact_threshold=0.2)
    seen = []
    stream = model.generate_stream

    async def observe(messages, **kwargs):
        seen.append((kwargs.get("call_kind"), renderer.format_indicator()))
        async for chunk in stream(messages, **kwargs):
            yield chunk

    monkeypatch.setattr(model, "generate_stream", observe)
    renderer.activity = "thinking"
    try:
        result = await cli._run_session_turn(
            session, session_id="demo", turn_id="turn", user_message="Continue the review.",
        )
    finally:
        await session.aclose()

    assert result == model.continuation_text
    assert len(seen) == 2 and seen[0][0] == "context_summary"
    assert ("Compacting conversation…" in seen[0][1]) is modern
    assert "Compacting conversation…" not in seen[1][1]
    assert renderer.format_indicator() == ""
    if modern:
        assert out.getvalue().count("  ⎿  Compacted (ctrl+o to see full summary)") == 1
        assert "Compacting conversation…" not in out.getvalue()
    else:
        assert "● Compacted conversation" in out.getvalue()


@pytest.mark.parametrize("cancel", [True, False])
async def test_summary_indicator_resets_after_cancel_or_failure(cancel):
    from box_agent.context_control import observe_summary_requests
    from box_agent.kernel.context_engine import _create_summary
    from box_agent.schema import Message, StreamEvent

    renderer = TerminalRenderer(theme="plain", clock=lambda: 0.0)
    renderer.activity = "thinking"
    regular = renderer.format_indicator()
    started = asyncio.Event()
    changes = []

    def report(active):
        changes.append(active)
        renderer.set_summary_active(active)

    class Interrupted:
        async def generate_stream(self, **kwargs):
            assert renderer.format_indicator() == "✻ Compacting conversation… (0s)"
            yield StreamEvent(type="text", delta="<summary>partial")
            started.set()
            if cancel:
                await asyncio.Event().wait()
            raise RuntimeError("summary failed")

    with observe_summary_requests("demo", "turn", report):
        request = asyncio.create_task(_create_summary(
            Interrupted(), [Message(role="user", content="question")], 1,
            session_id="demo", turn_id="turn",
        ))
    if cancel:
        await asyncio.wait_for(started.wait(), timeout=2)
        request.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else RuntimeError):
        await request
    assert changes == [True, False]
    assert renderer.format_indicator() == regular


async def test_summary_observer_does_not_cross_turns_or_announce_rejected_requests():
    from box_agent.context_control import observe_summary_requests
    from box_agent.kernel.context_engine import _SummaryInputBudgetExceeded, _create_summary
    from box_agent.schema import Message
    from tests.test_context_control import OfflineSummaryModel

    changes = []
    model = OfflineSummaryModel()
    model.context_window = 0
    history = [Message(role="user", content="question")]
    with observe_summary_requests("demo", "turn", changes.append):
        with pytest.raises(_SummaryInputBudgetExceeded):
            await _create_summary(model, history, 1, "demo", "turn", input_token_limit=1)
        assert model.requests == []
        model.context_window = 200_000
        for session_id, turn in [("child", "turn"), ("demo", "another-turn")]:
            await _create_summary(model, history, 1, session_id, turn)
    await _create_summary(model, history, 1, "demo", "turn")
    assert len(model.requests) == 3
    assert changes == []
