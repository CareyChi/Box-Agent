import json
from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI

from box_agent.agent_session import AgentSession
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig, derive_context_token_limit
from box_agent.context_control import configure_context, context_run_options, context_status
from box_agent.events import DoneEvent, StopReason
from box_agent.kernel.tool_messages import validate_tool_history
from box_agent.llm import LLMClient, SessionBoundLLM
from box_agent.plugins.builtins import SessionCleanup
from box_agent.schema import LLMProvider
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.session_log import SessionLog
from box_agent.terminal_auth import RACCOON_API_BASE, terminal_model_profile_path
from box_agent.terminal_models import effort_options, model_options, set_effort, set_model
from box_agent.tools.base import Tool, ToolResult


def make_session(tmp_path, *, model="gpt-5", api_base="https://api.openai.com/v1", provider="openai"):
    config = Config(llm=LLMConfig(api_key="test-key", provider=provider, model=model, api_base=api_base, max_output_tokens=8000),
                    agent=AgentConfig(workspace_dir=str(tmp_path), enable_memory_extraction=False), tools=ToolsConfig(enable_mcp=False))
    raw = LLMClient(api_key=config.llm.api_key, provider=LLMProvider(provider), api_base=api_base,
                    model=model, max_output_tokens=8000, context_window=180000, timeout=1200)
    bound = SessionBoundLLM(raw)
    session = AgentSession.create(config=config, llm_client=bound, tools=[], system_prompt="Original Box system")
    session.session_llm = bound
    return session, raw


def request_body(session):
    client = session.session_llm._delegate._client
    return client._request_body_params([], [], max_tokens=client.max_output_tokens,
                                        thinking_enabled=session.thinking_enabled, stream=False)


@pytest.mark.asyncio
async def test_model_switch_reuses_binding_and_preserves_history_and_identity(tmp_path):
    session, original = make_session(tmp_path)
    bound = session.session_llm
    session.agent.add_user_message("Keep this user message")
    before = list(session.agent.messages)
    try:
        receipt = set_model(session, "gpt-5.2")
        assert session.agent.llm is bound
        assert session.agent.messages == before
        assert session.summary_llm.model == "gpt-5"
        assert original.model == "gpt-5"
        assert session.session_llm._title == "Box-Agent"
        assert request_body(session)["model"] == "gpt-5.2"
        assert receipt["context_window"] is None
        assert session.config.llm.model == "gpt-5.2"
    finally:
        await original.aclose()


@pytest.mark.asyncio
async def test_effort_controls_change_native_wire_and_default_restores_flags(tmp_path):
    session, original = make_session(tmp_path)
    try:
        choices = effort_options(session)
        assert {"low", "medium", "high"} <= {choice["id"] for choice in choices}
        set_effort(session, "high")
        assert request_body(session)["reasoning_effort"] == "high"
        assert session.thinking_enabled
        set_effort(session, "default")
        assert not session.thinking_enabled
        assert session.reasoning_effort is None
        assert not hasattr(session.session_llm._delegate._client, "reasoning_effort")
    finally:
        await original.aclose()


@pytest.mark.asyncio
async def test_gateway_requires_catalog_and_never_claims_unsupported_effort(tmp_path):
    session, original = make_session(tmp_path, api_base=RACCOON_API_BASE, model="gateway-model")
    try:
        baseline = request_body(session)
        assert effort_options(session) == []
        with pytest.raises(ValueError, match="unavailable"):
            set_effort(session, "high")
        assert request_body(session) == baseline
    finally:
        await original.aclose()


@pytest.mark.asyncio
async def test_imported_gateway_catalog_sets_real_level_without_mutating_baseline(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    session, original = make_session(tmp_path, api_base=RACCOON_API_BASE, model="gateway-model")
    registry = terminal_model_profile_path()
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"version": 1, "profiles": {"imported": {
        "profileId": "Raccoon", "profileRevision": "imported", "provider": "openai",
        "apiBase": RACCOON_API_BASE, "apiKey": "test-key", "authFile": str(tmp_path / "config/auth.json"),
        "defaultModel": "gateway-model", "contextWindow": 64000, "maxTokens": 8000,
        "raccoonThinkingModels": {"gateway-model": {"supported": True, "can_disable": True, "default_level": "off",
           "display_levels": [{"value": "level_1", "label": "Standard"}, {"value": "level_5", "label": "Deep"}]}},
    }}}))
    try:
        before = request_body(session)
        choices = effort_options(session)
        assert [row["id"] for row in choices] == ["off", "level_1", "level_5"]
        assert request_body(session) == before
        assert "test-key" not in json.dumps(model_options(session.config, session))
        set_effort(session, "level_5")
        assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_5"}
        assert not hasattr(original._client, "raccoon_thinking_models")
    finally:
        await original.aclose()


@pytest.mark.asyncio
async def test_profile_switch_routes_and_tracks_transport_cleanup_and_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    session, original = make_session(tmp_path)
    cleanup = SessionCleanup()
    session.plugin_session = SimpleNamespace(resources=SimpleNamespace(cleanup=cleanup))
    path = terminal_model_profile_path()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "profiles": {"small": {
        "profileId": "custom", "profileRevision": "small", "provider": "anthropic",
        "apiBase": "https://api.anthropic.com", "apiKey": "private-profile-key", "authFile": "",
        "defaultModel": "claude-model", "contextWindow": 32000, "maxTokens": 8000,
    }}}))
    try:
        result = set_model(session, "claude-model", profile_revision="small")
        assert session.agent.llm.provider == LLMProvider.ANTHROPIC
        assert session.agent.llm.api_base == "https://api.anthropic.com"
        assert session.agent.token_limit == derive_context_token_limit(32000, 8000)
        assert len(cleanup._callbacks) == 1
        assert "private-profile-key" not in json.dumps(result)
        assert session.summary_llm.model == "gpt-5"
    finally:
        await cleanup.aclose()
        await original.aclose()


@pytest.mark.asyncio
async def test_model_and_effort_reject_mid_turn_mutations(tmp_path):
    session, original = make_session(tmp_path)
    session.turn_active = True
    try:
        with pytest.raises(ValueError, match="current turn"):
            set_model(session, "other")
        with pytest.raises(ValueError, match="current turn"):
            set_effort(session, "high")
        assert original.model == "gpt-5"
    finally:
        await original.aclose()


class SwitchEvidenceTool(Tool):
    name = "switch_evidence"
    description = "Return the evidence used to test model switching."
    parameters = {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}

    async def execute(self, value: str) -> ToolResult:
        return ToolResult(success=True, content=f"preserved:{value}")


@pytest.mark.asyncio
async def test_managed_model_switch_preserves_user_budget_effort_and_durable_tool_pair(tmp_path, monkeypatch):
    registry = tmp_path / "profiles.json"
    profiles = {
        "large": ("gpt-5", 128_000, 16_000),
        "small": ("gpt-5.2", 32_000, 8_000),
    }
    registry.write_text(json.dumps({"version": 1, "profiles": {
        revision: {"profileId": revision, "profileRevision": revision, "provider": "openai",
                   "apiBase": "https://fixture.example/v1", "apiKey": "fixture-key", "authFile": "",
                   "defaultModel": model, "contextWindow": window, "maxTokens": output}
        for revision, (model, window, output) in profiles.items()
    }}))
    monkeypatch.setenv("BOX_AGENT_MODEL_PROFILES_FILE", str(registry))
    config = Config(
        llm=LLMConfig(api_key="fixture-key", provider="openai", api_base="https://fixture.example/v1",
                      model="gpt-5", context_window=128_000, max_output_tokens=16_000),
        agent=AgentConfig(workspace_dir=str(tmp_path), max_steps=4, tool_interface_version=1,
                          goal_autopilot_enabled=False, enable_memory=False,
                          enable_memory_extraction=False, retry_on_suspected_truncation=False),
        tools=ToolsConfig(enable_mcp=False, enable_skills=False, enable_sub_agent=False,
                          enable_file_tools=False, enable_bash=False, enable_todo=False, enable_plan=False),
    )
    original = LLMClient(api_key="fixture-key", provider=LLMProvider.OPENAI,
                          api_base=config.llm.api_base, model="gpt-5", context_window=128_000,
                          max_output_tokens=16_000, timeout=1200)
    requests = []

    async def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": "switch-pair", "type": "function",
                       "function": {"name": "switch_evidence", "arguments": '{"value":"original evidence"}'}}]}
            stop = "tool_calls"
        else:
            delta = {"role": "assistant", "content": "The original evidence is preserved and this turn is complete."}
            stop = "stop"
        common = {"id": f"fixture-{len(requests)}", "object": "chat.completion.chunk", "created": 1, "model": body["model"]}
        chunks = [
            {**common, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {**common, "choices": [{"index": 0, "delta": {}, "finish_reason": stop}],
             "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}},
        ]
        stream = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream)

    await original._client.client.close()
    original._client.client = AsyncOpenAI(api_key="fixture-key", base_url=config.llm.api_base,
                                         http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    bound = SessionBoundLLM(original)
    with closing(SessionLog.create(tmp_path / "logs", session_id="managed-model-switch", cwd=tmp_path)) as log:
        session = await AgentSession.open(
            config=config, options=SessionOptions(profile="cli", workspace_dir=tmp_path),
            host=HostBindings(llm_client=bound, tools=[SwitchEvidenceTool()],
                              system_prompt="Original Box-Agent system identity.", session_log=log),
        )
        owner = session.plugin_session
        assert owner is not None
        session.session_llm = bound
        configure_context(session, token_budget=40_000)
        try:
            for index, revision in enumerate(("large", "small", "large")):
                model, window, output = profiles[revision]
                before = [message.model_dump() for message in session.agent.messages]
                result = set_model(session, model, profile_revision=revision)
                native_limit = derive_context_token_limit(window, output)
                assert session._context_native_limit == native_limit
                assert session.agent.token_limit == min(native_limit, 40_000)
                assert result["context_token_limit"] == session.agent.token_limit
                assert session.context_policy["token_budget"] == 40_000
                assert context_status(session)["context_window"] == window
                assert [message.model_dump() for message in session.agent.messages] == before
                assert session.plugin_session is owner and session.agent.llm is bound
                assert not session._closed and not session.run_handle.is_active
                if index == 0:
                    set_effort(session, "high")
                else:
                    assert session.reasoning_effort == "high" and not result["effort_reset"]
                await session.add_user_input(f"Continue checkpoint {index} and preserve the original evidence.")
                options = context_run_options(session, session.build_run_options(logger=None))
                events = [event async for event in session.run_events(options=options)]
                assert [event for event in events if isinstance(event, DoneEvent)][-1].stop_reason == StopReason.END_TURN
                assert requests[-1]["model"] == model
                assert requests[-1]["max_tokens"] == output
                assert requests[-1]["reasoning_effort"] == "high"
                validate_tool_history(session.agent.messages)
                replay = log.replay()
                validate_tool_history(replay.messages)
                calls = [call.id for message in replay.messages for call in message.tool_calls or ()]
                replies = [message.tool_call_id for message in replay.messages if message.role == "tool"]
                assert calls == replies == ["switch-pair"]
                assert any(message.content == "preserved:original evidence" for message in replay.messages)
            assert [request["model"] for request in requests] == ["gpt-5", "gpt-5", "gpt-5.2", "gpt-5"]
            assert session.summary_llm.model == "gpt-5"
            assert session.agent.token_limit == 40_000
            configure_context(session)
            assert session.agent.token_limit == derive_context_token_limit(128_000, 16_000)
        finally:
            await session.aclose()
            await original.aclose()
