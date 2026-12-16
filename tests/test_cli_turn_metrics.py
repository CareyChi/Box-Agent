"""终端运行行、会话缓存与历史记录的端到端口径。"""

from contextlib import closing
import io
from types import SimpleNamespace

import pytest

from box_agent import cli
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_settings import CLISettings
from box_agent.cli_transcript import Transcript, TranscriptView
from box_agent.events import (
    ContentEvent, DoneEvent, LLMActivityEvent, LLMOutputEvent, StepStart, StopReason, SubAgentEvent,
    ThinkingEvent, ToolCallStart,
)
from box_agent.schema import Message, StreamEvent, TokenUsage
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.utils.terminal_utils import calculate_display_width
from tests.test_cli_transcript import FixedSizeOutput, plain
from tests.test_context_control import session_at


def test_stream_measures_only_model_spans_and_weights_cache():
    now = [0.0]
    output = io.StringIO()
    renderer = TerminalRenderer(theme="plain", output=output, clock=lambda: now[0], width=100)
    renderer.render(StepStart(1, 4))
    now[0] = 20  # 等待第一段流
    renderer.render(ThinkingEvent("四个字啊", _streaming=True))
    now[0] = 21
    assert "↓ 4 tokens · 4 tok/s · cache —)" in renderer.format_indicator()
    now[0] = 22
    renderer.render(LLMOutputEvent(1, "", usage={"completion_tokens": 106, "cached_tokens": 971,
                                                 "prompt_tokens": 1000}))
    renderer.render(ToolCallStart("a", "bash", {"command": "pwd"}))
    now[0] = 122
    assert "53 tok/s · cache 97.1%" in renderer.format_indicator()
    assert renderer.session_cache_percent == pytest.approx(97.1)
    renderer.render(SubAgentEvent("a", "child", LLMOutputEvent(
        1, "", usage={"completion_tokens": 9999, "cached_tokens": 0, "prompt_tokens": 100})))
    renderer.render(StepStart(2, 4))
    now[0] = 200
    renderer.render(ContentEvent("More", _streaming=True))
    now[0] = 201
    renderer.render(LLMOutputEvent(2, "", usage={"completion_tokens": 14, "prompt_tokens": 10000}))
    assert "40 tok/s · cache 88.3%" in renderer.format_indicator()
    renderer.render(DoneEvent(StopReason.END_TURN, ""))
    assert " · done " in output.getvalue()
    assert output.getvalue().rstrip().endswith(" · 40 tok/s · Cache 88.3%")
    assert renderer.session_cache_percent == pytest.approx(100 * 971 / 1100)
    renderer.render(StepStart(1, 1))
    assert "tok/s" not in renderer.format_indicator()
    renderer.render(LLMOutputEvent(1, "", usage={"prompt_tokens": 900, "cached_tokens": 0}))
    assert "— tok/s · cache 0.0%" in renderer.format_indicator()
    assert renderer.session_cache_percent == pytest.approx(48.55)
    renderer.render(DoneEvent(StopReason.CANCELLED, ""))
    assert output.getvalue().count(" · done ") == 1


@pytest.mark.parametrize(("elapsed", "expected"), [
    (59.999, "59s"), (60, "1m 00s"), (65, "1m 05s"), (2126, "35m 26s"),
    (3599.999, "59m 59s"), (3600, "1h 00m 00s"), (3601, "1h 00m 01s"),
    (3723, "1h 02m 03s"), (90061, "25h 01m 01s"),
])
def test_live_elapsed_units_in_text_and_terminal_fragments(elapsed, expected):
    renderer = TerminalRenderer(theme="plain", output=io.StringIO(), width=100, clock=lambda: 10)
    renderer.render(StepStart(1, 2))
    line = renderer.format_indicator(now=10 + elapsed)
    assert line.endswith(f"({expected})")
    assert "".join(text for _, text in renderer.indicator_fragments(now=10 + elapsed)) == line


def test_narrow_live_indicator_preserves_elapsed_before_metrics():
    renderer = TerminalRenderer(theme="plain", output=io.StringIO(), width=20, clock=lambda: 0)
    renderer.render(StepStart(1, 2))
    renderer.render(LLMActivityEvent(1, {"input_tokens": 1200}))
    line = renderer.format_indicator(now=3600)
    assert calculate_display_width(line) <= 20
    assert line.endswith("(1h 00m 00s)")


@pytest.mark.parametrize("width", [20, 28, 40, 55, 80])
@pytest.mark.parametrize("elapsed", [3, 3723])
def test_narrow_live_indicator_keeps_speed_and_percent(width, elapsed):
    renderer = TerminalRenderer(theme="plain", output=io.StringIO(), width=width, clock=lambda: 0)
    renderer.render(StepStart(1, 2))
    renderer.render(LLMActivityEvent(1, {"phase": "provider_stream"}))
    renderer._clock = lambda: 3
    renderer.render(LLMOutputEvent(1, "", usage={"prompt_tokens": 1000, "cached_tokens": 971,
                                                 "completion_tokens": 159}))
    line = renderer.format_indicator(now=elapsed)
    assert calculate_display_width(line) <= width
    assert "53" in line and "97.1%" in line
    if width >= 80 and elapsed == 3723:
        assert "(1h 02m 03s · ↓ 159 tokens · 53 tok/s · cache 97.1%)" in line
    if width >= 55:
        assert "53 tok/s · cache 97.1%" in line


@pytest.mark.parametrize("cached", [None, -1, True, 200, "10"])
def test_invalid_or_missing_usage_and_replay_do_not_charge_cache(cached):
    renderer = TerminalRenderer(theme="plain", output=io.StringIO())
    renderer.render(StepStart(1, 2))
    renderer.render(LLMOutputEvent(1, "", usage={"prompt_tokens": 100, "cached_tokens": cached}))
    renderer.render(LLMOutputEvent(1, "", usage={"prompt_tokens": 10, "cached_tokens": 2}), replayed=True)
    assert renderer.session_cache_percent is None
    assert "cache" not in renderer.format_indicator().lower()


async def test_cli_history_reopens_by_sequence_and_respects_rewind_and_fork(tmp_path, monkeypatch):
    service = SessionService(tmp_path / "logs")
    now = [0.0]
    stream = io.StringIO()
    renderer = TerminalRenderer(theme="plain", output=stream, clock=lambda: now[0], transcript=Transcript())
    with closing(SessionLog.create(service.root, session_id="demo", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        session.agent.messages[:] = session.agent.messages[:1]
        session.agent._cli_renderer = renderer
        session._terminal_settings = CLISettings()
        readings = iter([(971, 106), (0, 60)])

        async def generate_stream(messages, **kwargs):
            cached, output = next(readings)
            yield StreamEvent(type="text", delta="identical reply")
            yield StreamEvent(type="finish", finish_reason="stop", usage=TokenUsage(
                prompt_tokens=1000, completion_tokens=output, total_tokens=1000 + output,
                cache_read_input_tokens=cached, cache_read_input_tokens_reported=True,
            ))

        monkeypatch.setattr(model, "generate_stream", generate_stream)
        render = renderer.render

        def timed(event, **kwargs):
            if isinstance(event, LLMOutputEvent):
                now[0] += 2
            render(event, **kwargs)

        monkeypatch.setattr(renderer, "render", timed)
        try:
            for index in range(2):
                renderer.activity = "thinking"
                assert await cli._run_session_turn(
                    session, session_id="demo", turn_id=f"t{index}", user_message="repeat",
                ) == "identical reply"
            assert renderer.session_cache_percent == pytest.approx(48.55)
            done = [line for line in stream.getvalue().splitlines() if " · done " in line]
            assert len(done) == 2
            assert done[0].endswith(" · 53 tok/s · Cache 97.1%")
            assert done[1].endswith(" · 30 tok/s · Cache 0.0%")
            view = TranscriptView(renderer.transcript, output=FixedSizeOutput(100, 80))
            assert [line for line in plain(view.visible_lines()) if " · done " in line] == done
            assert all(e["ignorable"] for e in log.events_of_type("cli/turn-metrics"))
            assert all("tok/s" not in str(m.content) for m in log.replay().messages)
            service.fork(log, new_id="branch", through_turn=1)
        finally:
            await session.aclose()

    def replay(log, expected):
        out = io.StringIO()
        restored = TerminalRenderer(theme="plain", output=out, clock=lambda: 9999999)
        agent = SimpleNamespace(messages=log.replay().messages, session_log=log)
        cli._replay_resumed_session(agent, restored)
        assert [line for line in out.getvalue().splitlines() if " · done " in line] == expected
        again = restored.session_cache_percent
        cli._replay_resumed_session(agent, restored)
        assert restored.session_cache_percent == again
        return restored

    with closing(service.open("demo", cwd=tmp_path)) as log:
        assert replay(log, done).session_cache_percent == pytest.approx(48.55)
        await service.rewind(log, turns=1)
        assert replay(log, done[:1]).session_cache_percent == pytest.approx(97.1)
    with closing(service.open("branch", cwd=tmp_path)) as log:
        restored = replay(log, done[:1])
        assert restored.session_cache_percent == pytest.approx(97.1)
        log.append("compaction/start", {"turn": 1, "step": 2, "format": 2})
        log.replace_surface([Message(role="user", content="summary")], turn=1, step=2)
        log.append("compaction/end", {"turn": 1, "step": 2})
        assert [m.content for m in log.replay().messages] == ["summary"]
        assert replay(log, done[:1]).session_cache_percent == pytest.approx(97.1)
        log.reset_surface(reason="cli_clear")
        assert replay(log, []).session_cache_percent == pytest.approx(97.1)
    with closing(SessionLog.create(service.root, session_id="fresh", cwd=tmp_path)) as log:
        assert not restored.restore_turn_metrics(log)
        assert restored.session_cache_percent is None


def test_invalid_imported_record_is_not_replayed_and_duplicates_are_not_counted(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="demo", cwd=tmp_path)) as log:
        record = dict(verb="Thought", at="11:03", speed=53, duration=8, cached=500, prompt=1000)
        log.append("turn/start", {"turn": 1})
        log.append("assistant/message", {"message": {"role": "assistant", "content": "Answer"}},
                   surface_op="append")
        log.append("turn/end", {"turn": 1, "reason": "completed"})
        for item in (None, {**record, "verb": "\x1b[31munsafe"}, {**record, "cached": 5000},
                     record, {**record, "cached": 0}):
            log.append("cli/turn-metrics", {"assistant_seq": 1, "record": item}, ignorable=True)
        output = io.StringIO()
        renderer = TerminalRenderer(theme="plain", output=output)
        cli._replay_resumed_session(SimpleNamespace(messages=log.replay().messages, session_log=log), renderer)
        assert renderer.session_cache_percent == 50
        assert output.getvalue().count("done 11:03 · 53 tok/s · Cache 50.0%") == 1
        assert "unsafe" not in output.getvalue()
