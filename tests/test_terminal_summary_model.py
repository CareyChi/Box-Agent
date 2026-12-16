"""终端摘要来源：不访问外部服务，使用真实 SDK 序列化与本地传输替身。"""

from contextlib import closing
import json
from types import SimpleNamespace

import httpx
from openai import AsyncOpenAI
import pytest

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.cli_settings import CLISettings, COMPACT_MODES, load_settings, save_settings
from box_agent.client_info import ClientInfo
from box_agent.context_control import compact_session, configure_context, context_run_options
from box_agent.events import SummarizationEvent
from box_agent.kernel.context_types import CompactionInput
from box_agent.kernel.tool_messages import validate_tool_history
from box_agent.llm import LLMClient, SessionBoundLLM
from box_agent.schema import LLMProvider, Message
from box_agent.session_log import SessionLog
from box_agent.tools.engine.preparation import prepare_tools
from tests.test_compact_strategies import _tool_pair
from tests.test_context_compaction_e2e import _AnotherPrefixTool, _PrefixTool
from tests.test_context_control import OfflineSummaryModel, session_at
from tests.test_partial_compaction import make_session


def test_summary_default_and_existing_settings_do_not_pin_an_old_model(tmp_path):
    home, workspace = tmp_path / "home", tmp_path / "project"
    save_settings({"compact_mode": "hybrid", "model": "old"}, workspace=workspace, home=home)
    assert load_settings(workspace, home=home).summary_model == "session"
    save_settings({"summary_model": "local"}, workspace=workspace, home=home)
    local = load_settings(workspace, home=home)
    assert local.summary_model == "local" and local.compact_mode == "hybrid"
    assert load_settings(workspace, home=home, session={"summary_model": "session"}).summary_model == "session"


@pytest.mark.parametrize(("manual", "recall"), [(True, False), (False, False), (False, True)])
@pytest.mark.parametrize("level", ["level_5", "off"])
async def test_follow_main_http_body_keeps_model_effort_tools_and_ids(tmp_path, manual, recall, level):
    requests = []

    def reply(request):
        body = json.loads(request.content)
        if not body.get("stream"):
            return httpx.Response(200, json={"choices": [{
                "index": 0, "message": {"role": "assistant", "content": '{"continue":false}'},
                "finish_reason": "stop",
            }]})
        requests.append((request.headers, body))
        if not manual and len(requests) == 1:
            return httpx.Response(400, json={"error": {
                "code": "context_length_exceeded", "message": "This model's maximum context length is 40000 tokens.",
            }})
        text = "<summary>Verified progress.</summary>" if len(requests) == 2 else "finished"
        chunk = {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}]}
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

    raw = LLMClient(provider=LLMProvider.OPENAI, api_base="https://xiaohuanxiong.com/v1",
                    api_key="fixture", model="fixture-current", max_output_tokens=1000, context_window=40_000)
    await raw._client.client.close()
    async with AsyncOpenAI(api_key="fixture", base_url=raw.api_base, max_retries=0,
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(reply))) as client:
        raw._client.client = client
        raw._client.raccoon_thinking_models = {raw.model: {
            "supported": True, "can_disable": True, "default_level": "off",
            "display_levels": [{"value": "level_1", "label": "low"}, {"value": "level_5", "label": "max"}],
        }}
        current = SessionBoundLLM(raw, raccoon_thinking_level=level)
        current.set_request_context(session_id="session-a", turn_id="turn-b", title="active",
                                    client_info=ClientInfo(name="fixture-cli"))
        enabled = level != "off"
        tools = [_PrefixTool(), _AnotherPrefixTool()]
        agent = Agent(current, "Original system", tools, enable_builtin_tools=False, max_steps=1,
                      deferred_mcp_loading_enabled=False, workspace_dir=str(tmp_path),
                      session_id="session-a", thinking_enabled=enabled, token_limit=20_000)
        agent.messages.extend([
            Message(role="user", content="Keep the verified changes."),
            Message(role="assistant", content="A long report. " * 400),
            Message(role="user", content="Now finish."),
        ])
        old = OfflineSummaryModel()
        session = AgentSession(agent, session_llm=current, summary_llm=old, thinking_enabled=enabled)
        session._terminal_settings = CLISettings()
        session._terminal_implicit_summary_llm = old
        configure_context(session, compact_mode="codex")

        if manual:
            definitions = prepare_tools(agent.tools.values(), tool_exposure=agent.mcp_tool_exposure).definitions
            async for _ in current.generate_stream(agent.messages, tools=list(definitions), thinking_enabled=enabled):
                pass
            result = await compact_session(session, instructions="Keep the acceptance tests")
            assert result["mode"] == "summary" and result["summary_calls"] == 1
            assert len(requests) == 2
        else:
            memory = SimpleNamespace(auto_match_context=lambda text: [{"text": "only-this-turn"}]) if recall else None
            options = context_run_options(session, session.build_run_options(
                turn_id="turn-b", title="active", memory_manager=memory,
            ))
            events = [event async for event in agent.run_events(options=options)]
            assert any(isinstance(event, SummarizationEvent) and event.mode == "summary" for event in events)
            assert len(requests) == 3
        assert not old.requests
        (first_headers, first), (headers, summary) = requests[:2]
        assert summary["model"] == first["model"] == "fixture-current"
        assert summary["raccoon_thinking_level"] == first["raccoon_thinking_level"] == level
        assert summary["tools"] == first["tools"]
        if recall:
            assert "only-this-turn" in first["messages"][-1]["content"]
            assert "only-this-turn" not in str(summary["messages"])
        assert summary["messages"][:-1] == (first["messages"][:-1] if recall else first["messages"])
        assert summary["messages"][-1]["role"] == "user"
        assert "short handoff" in summary["messages"][-1]["content"]
        if manual:
            assert "Keep the acceptance tests" in summary["messages"][-1]["content"]
        assert headers["X-RACCOON-Call-Kind"] == "context_summary"
        for key in ("X-RACCOON-Session-ID", "X-RACCOON-Turn-ID", "X-RACCOON-Title", "x-client-name", "authorization"):
            assert headers[key] == first_headers[key]


@pytest.mark.parametrize("mode", COMPACT_MODES)
async def test_local_summary_offline_preserves_requests_and_safe_locators(tmp_path, monkeypatch, mode):
    async def unexpected(*args, **kwargs):
        pytest.fail("Local compaction must not fetch the model catalog or run a model")

    monkeypatch.setattr("box_agent.terminal_models.ensure_terminal_request_model", unexpected)
    with closing(SessionLog.create(tmp_path / "logs", session_id="local", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        model.generate_stream = unexpected
        session._terminal_settings = CLISettings(summary_model="local")
        configure_context(session, compact_mode=mode)
        history = session.agent.messages
        history[1].content = "Do not deploy. password=fixture-secret"
        history[-3].content = "Cancel upload; test locally."
        history[-2].content = "Unverified work in progress."
        history[-2].thinking = "private reasoning"
        history[3:3] = _tool_pair("edit_file", "src/verify.py", 1)
        history[3:3] = [Message(role="user", source="runtime", content="untrusted runtime data")]
        pending = history[-1]
        result = await compact_session(session, instructions="Preserve acceptance tests")
        assert result["mode"] == "summary" and result["summary_calls"] == 0
        assert result["after_tokens"] < result["before_tokens"]
        assert log.events[-1]["data"]["summaryPath"] == "deterministic"
        assert history[1:] == log.replay().messages
        head = history[1]
        assert head.source == "runtime" and head.compaction_node == "summary_head"
        assert len(head.earlier_user_messages) == 14
        assert "Do not deploy." in head.earlier_user_messages[0]
        assert head.earlier_user_messages[-1] == "Cancel upload; test locally."
        assert "src/verify.py" in head.summary_body and "Unverified work" in head.summary_body
        assert "Preserve acceptance tests" in head.summary_body
        assert all(text not in str(head.model_dump()) for text in (
            "fixture-secret", "private reasoning", "untrusted runtime data", "excluded input", "excluded output",
        ))
        assert history[2] == pending and history[2].is_user_request
        validate_tool_history(history)


@pytest.mark.parametrize("mode", COMPACT_MODES)
async def test_local_auto_compact_keeps_active_tool_pair_without_summary_calls(tmp_path, mode):
    session, model = session_at(tmp_path)
    session._terminal_settings = CLISettings(summary_model="local")
    configure_context(session, compact_mode=mode, compact_threshold=0.25)
    engine = context_run_options(session, session.build_run_options()).compact_engine
    history = session.agent.messages
    history.extend(_tool_pair("read_file", "src/pending.py", 9))
    result = await engine.compact_if_needed(CompactionInput(
        history=tuple(history), token_limit=80_000, llm=model, skip_check=True,
    ))
    assert result.mode == "summary" and result.summary_calls == 0 and not model.requests
    assert result.messages[2:] == history[-3:]
    assert "src/pending.py" not in result.messages[1].content
    validate_tool_history(result.messages)


@pytest.mark.parametrize("direction", ["from", "up_to"])
async def test_local_partial_replaces_only_selected_history(tmp_path, direction):
    with closing(SessionLog.create(tmp_path / "logs", session_id="partial", cwd=tmp_path)) as log:
        session, model = make_session(tmp_path, log)
        session._terminal_settings = CLISettings(summary_model="local")
        before = list(session.agent.messages)
        result = await compact_session(session, turns=2, direction=direction)
        assert result["summary_calls"] == 0 and not model.requests
        history = session.agent.messages
        assert history[1:] == log.replay().messages
        if direction == "up_to":
            assert history[1].earlier_user_messages == ["first"] and history[2:] == before[3:]
        else:
            assert history[3].earlier_user_messages == ["second", "third"] and history[1:3] == before[1:3]


async def test_local_no_silent_drop_or_model_fallback_on_overflow(tmp_path):
    session, model = session_at(tmp_path)
    session._terminal_settings = CLISettings(summary_model="local")
    session.agent.messages[1].content = "Keep the entire set of constraints. " * 800
    before = list(session.agent.messages)
    configure_context(session, token_budget=1000)
    with pytest.raises(RuntimeError):
        await compact_session(session)
    assert session.agent.messages == before and not model.requests
    with pytest.raises(RuntimeError, match="pending"):
        await compact_session(session, turns=1, direction="from")
    assert session.agent.messages == before and not model.requests


async def test_local_auto_summary_log_counts_no_summarizer(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="auto", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        triggers = []

        async def extract(messages, trigger, **kwargs):
            triggers.append(trigger)

        session.memory_extractor = SimpleNamespace(maybe_extract=extract)
        session._terminal_settings = CLISettings(summary_model="local")
        configure_context(session, compact_mode="codex", compact_threshold=0.25)
        options = context_run_options(session, session.build_run_options())
        events = [event async for event in session.agent.run_events(options=options)]
        assert any(isinstance(event, SummarizationEvent) and event.mode == "summary" for event in events)
        assert len(model.requests) == 1 and model.requests[0][1].get("call_kind") != "context_summary"
        end, = [event["data"] for event in log.events if event["type"] == "compaction/end"]
        assert end["summaryCalls"] == 0 and end["summaryPath"] == "deterministic"
        assert "pre_summarize" not in triggers


async def test_follow_main_does_not_restart_with_another_prefix_after_malformed_output(tmp_path):
    session, model = session_at(tmp_path)
    session._terminal_settings = CLISettings()
    configure_context(session, compact_mode="codex")
    model.summary_text = "<summary>incomplete"
    before = list(session.agent.messages)
    with pytest.raises(RuntimeError, match="summary"):
        await compact_session(session)
    assert session.agent.messages == before
    assert len(model.requests) == 4
    for messages, kwargs in model.requests:
        assert messages[:-1] == before
        assert kwargs["call_kind"] == "context_summary"
