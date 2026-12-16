"""Offline checks for the default 90% foreground request budget."""

from dataclasses import replace
import json
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.cli_settings import CLISettings
from box_agent.context_control import context_run_options, terminal_relative_budget
from box_agent.context_input import DefaultContextEngine
from box_agent.events import DoneEvent, ErrorEvent, StopReason
from box_agent.kernel.compact_engine import CompactionOutcome
from box_agent.kernel.context_engine import ContextTokenCalibration
from box_agent.kernel.context_types import CompactionInput
from box_agent.kernel.relative_budget import RelativeContextBudget
from box_agent.llm.llm_wrapper import LLMClient
from box_agent.schema import LLMProvider, Message
from box_agent.terminal_auth import RACCOON_API_BASE


MODEL = "sn-deepseek-v4-1-flash-1214-p"


@pytest.mark.parametrize("window,hard,soft", [
    (32_000, 30_975, 28_800),
    (200_000, 198_975, 180_000),
    (400_000, 398_975, 360_000),
    (600_000, 598_975, 540_000),
    (1_000_000, 998_975, 900_000),
])
def test_budget_separates_soft_trigger_from_configured_safe_request_limit(window, hard, soft):
    budget = RelativeContextBudget(window)
    assert budget.input_limit() == hard
    assert budget.soft_limit(hard) == soft
    assert budget.output_room(hard) == 1
    assert budget.output_room(hard + 1) == 0
    assert budget.input_limit(reported_input_limit=16_000) == min(hard, 14_976)
    assert budget.input_limit(reported_window=32_000) == 30_975
    assert replace(budget, configured_input_limit=10_000).input_limit() == min(hard, 10_000)


def test_default_window_budget_is_not_gated_to_one_model_or_catalog():
    class Route:
        model = MODEL
        api_base = RACCOON_API_BASE
        provider = LLMProvider.OPENAI
        context_window = 400_000
        max_output_tokens = 100_000

        async def generate_stream(self, messages, *, max_output_tokens=None):
            yield None

    route = Route()
    calibration = ContextTokenCalibration()
    session = SimpleNamespace(session_llm=route, _terminal_settings=CLISettings(),
                              _terminal_window=SimpleNamespace(source="catalog", window=400_000, maximum=400_000),
                              agent=SimpleNamespace(_context_token_calibration=calibration))
    for model, source in ((MODEL, "catalog"), ("sn-minimax-m4-p", "catalog"), ("unknown", "fallback"),
                          ("model-b", "profile"), ("", "config")):
        session._terminal_window.source = source
        route.model = model
        budget, reason = terminal_relative_budget(session)
        assert reason is None and budget.matches(route)
        assert budget.soft_limit(budget.input_limit()) == 360_000
    assert budget.route is None and not budget.matches(Route())
    route.model = "new-binding"
    assert not budget.matches(route)
    session._terminal_settings = CLISettings(conservative_compaction_reserve=True)
    assert terminal_relative_budget(session) == (None, None)
    session._terminal_settings = CLISettings()
    session.context_policy = {"compact_threshold": 0.8}
    assert "compact_threshold" in terminal_relative_budget(session)[1]
    session.context_policy = {}
    route.provider = LLMProvider.ANTHROPIC
    session.thinking_enabled = True
    assert terminal_relative_budget(session)[0].input_limit() == 400_000 - 1024 - 2048
    route.generate_stream = lambda messages: None
    assert "输出上限" in terminal_relative_budget(session)[1]


@pytest.mark.parametrize("legacy", [False, True])
def test_config_persists_only_explicit_conservative_reserve_and_drops_retired_key(tmp_path, monkeypatch, legacy):
    import asyncio

    from box_agent.cli_settings import load_settings, save_settings
    from tests.test_cli_commands import _panel_controller, _PanelTerminal, _saved_settings

    key = "conservative_compaction_reserve"
    terminal = _PanelTerminal([(1, key), None])
    controller, writes = _panel_controller(tmp_path, monkeypatch, terminal)
    controller.session.turn_active = False
    controller.session.run_handle = SimpleNamespace(is_active=False)
    path = tmp_path / "state" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"relative_context_budget": legacy, "other": "kept"}), encoding="utf-8")
    assert not load_settings(tmp_path).conservative_compaction_reserve
    with pytest.raises(ValueError, match=key):
        save_settings({key: 1}, workspace=tmp_path)
    asyncio.run(controller.dispatch("/config"))
    assert (key, "启用保守压缩预留  on") in terminal.panels[-1][1][1].values
    assert not writes
    assert controller.session._terminal_settings.conservative_compaction_reserve
    assert load_settings(tmp_path, session={key: False}).conservative_compaction_reserve
    assert _saved_settings(tmp_path) == {key: True, "other": "kept"}
    asyncio.run(controller.dispatch(f"/config set {key} false"))
    assert not controller.session._terminal_settings.conservative_compaction_reserve
    assert not load_settings(tmp_path, session={key: True}).conservative_compaction_reserve
    assert _saved_settings(tmp_path) == {key: False, "other": "kept"}
    save_settings({key: True}, workspace=tmp_path, scope="project")
    asyncio.run(controller.dispatch(f"/config set {key} false"))
    assert controller.session._terminal_settings.conservative_compaction_reserve
    assert load_settings(tmp_path).conservative_compaction_reserve


@pytest.mark.asyncio
async def test_runtime_footer_and_context_grid_follow_same_window_and_switch(tmp_path, monkeypatch):
    from box_agent.context_control import (
        configure_context, context_breakdown, context_status, set_autocompact_window, terminal_context_meter,
    )
    from box_agent.terminal_models import ensure_context_window
    from tests.test_terminal_models import make_session

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    session, raw = make_session(tmp_path / "state", model="example-model")
    raw.context_window = 1_000_000
    raw.max_output_tokens = 100_000
    try:
        await ensure_context_window(session)
        for window, conservative, trigger in ((400_000, False, 360_000), (400_000, True, 304_000),
                                               (200_000, False, 180_000), (600_000, False, 540_000)):
            session._terminal_settings = CLISettings(conservative_compaction_reserve=conservative)
            await set_autocompact_window(session, window)
            engine = context_run_options(session, session.build_run_options()).compact_engine
            assert (engine.relative_budget is None) == conservative
            view = context_status(session)
            assert view["trigger_tokens"] == trigger
            assert view["input_limit"] == (304_000 if conservative else window - 1025)
            assert terminal_context_meter(session, 10)[1] == trigger
            assert context_breakdown(session)["auto_compact_reserve"] == window - trigger
        configure_context(session, token_budget=150_000)
        assert context_status(session)["trigger_tokens"] == 150_000
        configure_context(session, token_budget=150_000, compact_threshold=0.75)
        assert context_status(session)["trigger_tokens"] == 112_500
        assert context_breakdown(session)["auto_compact_reserve"] == 487_500
        configure_context(session, auto_compact=False)
        assert context_breakdown(session)["auto_compact_reserve"] == 0
        assert terminal_context_meter(session, 10)[1] == 598_975
    finally:
        await raw.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("estimated,expected", [
    (26_831, 100_000), (49_188, 100_000), (360_000, 38_976),
    (380_000, 18_976), (398_975, 1), (398_976, None),
])
async def test_relative_budget_is_enforced_on_actual_transport_and_preserves_low_context_output(
    tmp_path, monkeypatch, estimated, expected,
):
    from pathlib import Path

    monkeypatch.delenv("BOX_AGENT_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    wire_params = []

    def respond(request):
        params = json.loads(request.content)
        wire_params.append(params)
        generated = min(params["max_tokens"], 100_000)
        payload = {
            "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": estimated, "completion_tokens": generated,
                      "total_tokens": estimated + generated},
        }
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=(
            f"data: {json.dumps(payload)}\n\ndata: [DONE]\n\n"
        ))

    model = LLMClient(provider=LLMProvider.OPENAI, model=MODEL, api_key="test-key",
                      api_base=RACCOON_API_BASE, context_window=400_000, max_output_tokens=100_000)
    await model._client.client.close()
    async with AsyncOpenAI(api_key="test-key", base_url=RACCOON_API_BASE, max_retries=0,
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))) as client:
        model._client.client = client
        agent = Agent(llm_client=model, system_prompt="Test fixed route", max_steps=1, tools=[],
                      token_limit=304_000, workspace_dir=str(tmp_path), deferred_mcp_loading_enabled=False)
        session = AgentSession(agent=agent, session_llm=model)
        try:
            session._terminal_window = SimpleNamespace(source="catalog", window=400_000, maximum=400_000)
            session._terminal_settings = CLISettings()
            agent._context_token_calibration.record(model, 100, 100)

            measure = DefaultContextEngine._prepare_request
            input_caps = []

            def measure_rich_projection(engine, *args, **kwargs):
                view = measure(engine, *args, **kwargs)
                limit = engine._token_limit
                input_caps.append(limit)
                if estimated > limit:
                    view = replace(view, budget_blocked=True, blocked_reason="Input exceeds safe context budget")
                return replace(view, total_input_tokens=estimated)

            monkeypatch.setattr(DefaultContextEngine, "_prepare_request", measure_rich_projection)
            agent.add_user_message("Keep this input unchanged.")
            options = context_run_options(session, session.build_run_options())
            assert options.compact_engine.relative_budget is not None
            events = [event async for event in session.run_events(options=options)]
            done, = [event for event in events if isinstance(event, DoneEvent)]
            assert input_caps == [398_975]
            if expected is None:
                assert not wire_params
                assert done.stop_reason == StopReason.ERROR
            else:
                wire, = wire_params
                assert wire["max_tokens"] == expected
                assert estimated + wire["max_tokens"] + 1_024 <= 400_000
                assert done.stop_reason == StopReason.END_TURN
                assert options.compact_engine.threshold_state.relative_pending == (estimated + expected >= 360_000)
                caps = [event for event in events if isinstance(event, ErrorEvent)
                        and event.error_code == "RELATIVE_CONTEXT_OUTPUT_LIMIT"]
                assert len(caps) == (expected < 100_000)
        finally:
            await session.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("next_projection", [359_000, 360_000])
async def test_soft_trigger_waits_for_next_request_not_next_user_and_suspends_failed_summary(next_projection):
    from box_agent.compact_policy import ControlledCompactEngine, ThresholdState

    calls = []

    class Reject:
        async def compact_if_needed(self, inputs):
            calls.append(inputs.force)
            return CompactionOutcome(None, 367_000, 367_000)

    state = ThresholdState()
    budget = RelativeContextBudget(400_000)
    first = ControlledCompactEngine(delegate=Reject(), stage_terminal_automatic=True,
                                    threshold_state=state, relative_budget=budget)
    inputs = CompactionInput(
        history=(Message(role="system", content="s"), Message(role="assistant", content="result")),
        token_limit=380_000, llm=None, skip_check=True,
    )
    first.observe_terminal_input(359_990, 398_975)
    await first.compact_if_needed(inputs)
    assert first.terminal_meter == (359_990, 360_000)
    first.observe_terminal_output(360_000)
    assert state.relative_pending and calls == [False]
    # 只在下一次真实请求投影时触发，同轮继续也生效，失败后保留原请求并暂停重试。
    for total, trigger in ((next_projection, 398_975), (368_000, 398_975), (359_900, 360_000), (360_010, 398_975)):
        first.observe_terminal_input(total, 398_975)
        result = await first.compact_if_needed(inputs)
        assert not result.blocked
        assert first.terminal_meter == (total, trigger)
    assert calls == [False, True, False, False, True]
    assert not state.relative_pending


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,truncated", [("summary", True), ("fallback", False)])
async def test_soft_line_never_commits_truncated_summary_or_failure_fallback(mode, truncated):
    from box_agent.compact_policy import ControlledCompactEngine

    class Lossy:
        async def compact_if_needed(self, inputs):
            assert inputs.force and not inputs.allow_resource_shedding
            return CompactionOutcome([Message(role="system", content="s")], 360_000, 400,
                                     mode=mode, head_truncated=truncated)

    engine = ControlledCompactEngine(delegate=Lossy(), stage_terminal_automatic=True,
                                     relative_budget=RelativeContextBudget(400_000))
    engine.observe_terminal_input(360_000, 398_975)
    outcome = await engine.compact_if_needed(CompactionInput(
        history=(Message(role="system", content="s"), Message(role="assistant", content="result")),
        token_limit=398_975, llm=None, skip_check=True,
    ))
    assert outcome.messages is None and outcome.plan is None and not outcome.blocked
    assert engine.threshold_state.suspended


@pytest.mark.asyncio
@pytest.mark.parametrize("same_route,provider_input_limit,expected", [
    (True, None, 27_198),
    (False, 300_000, 37_198),
    (True, 300_000, None),
])
async def test_summary_wire_honors_known_limits_only_for_matching_route(same_route, provider_input_limit, expected):
    from box_agent.kernel.context_engine import _create_summary, _SummaryInputBudgetExceeded, observe_summary_window
    from box_agent.schema import StreamEvent

    sent = []

    class Route:
        api_base = RACCOON_API_BASE
        model = MODEL if same_route else "different-summary-model"
        provider = LLMProvider.OPENAI
        context_window = 400_000
        max_output_tokens = 100_000

        async def generate_stream(self, *, max_output_tokens=None, **kwargs):
            sent.append(max_output_tokens)
            yield StreamEvent(type="text", delta="<summary>Restored state.</summary>")
            yield StreamEvent(type="finish", finish_reason="stop")

    class Estimate:
        def estimate(self, messages, tools, **kwargs):
            return 361_778, 361_778

    with observe_summary_window(("openai", RACCOON_API_BASE, MODEL), 390_000, provider_input_limit):
        args = (Route(), [Message(role="system", content="test")], 1)
        if expected is None:
            with pytest.raises(_SummaryInputBudgetExceeded):
                await _create_summary(*args, client_is_capped=True, input_estimate=Estimate())
            assert not sent
        else:
            assert await _create_summary(*args, client_is_capped=True, input_estimate=Estimate())
            assert sent == [expected]
