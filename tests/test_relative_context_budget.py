"""Offline checks for the opt-in 90% deferred foreground request budget."""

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


def test_resolution_uses_catalog_evidence_and_falls_back_for_unknown_routes():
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
    assert terminal_relative_budget(session) == (None, None)
    session._terminal_settings = CLISettings(relative_context_budget=True)
    assert terminal_relative_budget(session)[0].soft_limit(398_975) == 360_000
    session._terminal_window.source = "fallback"
    assert "verified" in terminal_relative_budget(session)[1]
    session._terminal_window.source = "catalog"
    session.context_policy = {"compact_threshold": 0.8}
    assert "compact_threshold" in terminal_relative_budget(session)[1]
    session.context_policy = {}
    route.model = "unknown"
    assert "verified" in terminal_relative_budget(session)[1]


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
            session._terminal_settings = CLISettings(relative_context_budget=True)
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
async def test_soft_trigger_defers_until_next_user_query_and_suspends_failed_summary():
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
    for total in (359_990, 360_001, 364_000):
        first.observe_terminal_input(total, 398_975)
        await first.compact_if_needed(inputs)
        assert first.terminal_meter == (total, 360_000)
    assert calls == [False, False, False]
    first.observe_terminal_output(370_000)
    assert state.relative_pending
    # 自动续跑不是用户的新输入，保留 pending 而不加一次有费用的摘要。
    continuation = ControlledCompactEngine(delegate=Reject(), stage_terminal_automatic=True,
                                           threshold_state=state, relative_budget=budget,
                                           relative_user_boundary=False)
    continuation.observe_terminal_input(366_000, 398_975)
    await continuation.compact_if_needed(inputs)
    assert calls == [False, False, False, False] and state.relative_pending
    # 下一条用户输入前可以尝试；失败仍可物理发出原请求，不反复摘要。
    following = ControlledCompactEngine(delegate=Reject(), stage_terminal_automatic=True,
                                        threshold_state=state, relative_budget=budget)
    for total, trigger in ((367_000, 398_975), (368_000, 398_975), (359_900, 360_000)):
        following.observe_terminal_input(total, 398_975)
        result = await following.compact_if_needed(inputs)
        assert not result.blocked
        assert following.terminal_meter == (total, trigger)
    assert calls == [False, False, False, False, True, False, False]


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
