import json
import threading
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI

from box_agent import terminal_models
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
from box_agent.terminal_models import (
    commit_model_selection, effort_options, gateway_model_options, model_completion_ids, model_options,
    model_picker_efforts, prepare_model_selection, set_effort, set_model, uses_model_catalog,
)
from box_agent.tools.base import Tool, ToolResult


def make_session(tmp_path, *, model="gpt-5", api_base="https://api.openai.com/v1", provider="openai",
                 auth_file="", api_key="test-key"):
    config = Config(llm=LLMConfig(api_key=api_key, provider=provider, model=model, api_base=api_base,
                                  max_output_tokens=8000, auth_file=auth_file),
                    agent=AgentConfig(workspace_dir=str(tmp_path), enable_memory_extraction=False), tools=ToolsConfig(enable_mcp=False))
    raw = LLMClient(api_key=config.llm.api_key, provider=LLMProvider(provider), api_base=api_base,
                    model=model, max_output_tokens=8000, context_window=180000, timeout=1200, auth_file=auth_file)
    bound = SessionBoundLLM(raw)
    session = AgentSession.create(config=config, llm_client=bound, tools=[], system_prompt="Original Box system")
    session.session_llm = bound
    return session, raw


def catalog_payload():
    """虚构的网关目录响应：含非 chat 类别、不可见模型与重复条目。"""
    thinking = {"managed": True, "supported": True, "can_disable": False,
                "display_levels": [{"value": "level_1", "label": "Minimal"}, {"value": "level_5", "label": "Deep"}],
                "default_level": "level_1"}
    return {"code": 0, "biz_code": "OK", "message": "success", "data": {"categories": [
        {"type": "embedding", "default_model": "fixture-embedding", "models": [
            {"model_name": "fixture-embedding", "description": "Fixture embedding", "visible": True, "params": {}}]},
        {"type": "chat", "default_model": "fixture-chat-a", "models": [
            {"model_name": "fixture-chat-a", "description": "Fixture Chat A", "visible": True,
             "params": {"raccoon_thinking": thinking, "context_window": 1000000, "max_tokens": 0}},
            {"model_name": "fixture-chat-b", "description": "Fixture Chat B", "visible": False,
             "params": {"raccoon_thinking": thinking, "context_window": 128000, "max_tokens": 0}},
            {"model_name": "fixture-chat-a", "description": "Fixture Chat A duplicate", "visible": True, "params": {}},
        ]},
    ]}}


@contextmanager
def catalog_gateway(payload, *, status=200):
    """回环地址上的目录模拟服务：记录请求并返回固定响应。"""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.command, self.path, self.headers.get("Authorization")))
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        origin = f"http://127.0.0.1:{server.server_port}"
        yield SimpleNamespace(origin=origin, base=f"{origin}/api/web/llm/v2", requests=requests)
    finally:
        server.shutdown()
        server.server_close()


def gateway_session(tmp_path, gateway, monkeypatch, *, model="fixture-retired"):
    """把网关基址指向回环模拟服务，建立用 Office 登录文件的会话。"""
    monkeypatch.setattr(terminal_models, "RACCOON_API_BASE", gateway.base)
    monkeypatch.setenv("BOX_AGENT_LOCAL_GATEWAY_ORIGIN", gateway.origin)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    auth_file = tmp_path / "auth.json"
    auth_file.parent.mkdir(parents=True, exist_ok=True)
    auth_file.write_text('{"access_token": "fixture-access-token"}')
    return make_session(tmp_path, model=model, api_base=gateway.base, auth_file=str(auth_file),
                        api_key="box-agent-auth-json")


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
async def test_effort_controls_change_native_wire_and_default_uses_unpinned_middle(tmp_path):
    session, original = make_session(tmp_path)
    try:
        choices = effort_options(session)
        assert {"low", "medium", "high"} <= {choice["id"] for choice in choices}
        set_effort(session, "high")
        assert request_body(session)["reasoning_effort"] == "high"
        assert session.thinking_enabled
        set_effort(session, "default")
        assert session.thinking_enabled
        assert session.reasoning_effort is None
        assert request_body(session)["reasoning_effort"] == "high"
        assert terminal_models.current_effort(session) == "default"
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
@pytest.mark.parametrize("limit", [8000, 1024])
async def test_profile_switch_routes_and_tracks_transport_cleanup_and_budget(tmp_path, monkeypatch, limit):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    session, original = make_session(tmp_path)
    cleanup = SessionCleanup()
    session.plugin_session = SimpleNamespace(resources=SimpleNamespace(cleanup=cleanup))
    path = terminal_model_profile_path()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "profiles": {"small": {
        "profileId": "custom", "profileRevision": "small", "provider": "anthropic",
        "apiBase": "https://api.anthropic.com", "apiKey": "private-profile-key", "authFile": "",
        "defaultModel": "claude-model", "contextWindow": 32000, "maxTokens": limit,
    }}}))
    try:
        set_effort(session, "default")
        assert session.thinking_enabled
        result = set_model(session, "claude-model", profile_revision="small")
        assert session.agent.llm.provider == LLMProvider.ANTHROPIC
        assert session.agent.llm.api_base == "https://api.anthropic.com"
        assert session.agent.token_limit == derive_context_token_limit(32000, limit)
        body = session.session_llm._delegate._client._request_body_params(
            None, [], [], thinking_enabled=session.thinking_enabled,
        )
        assert ("thinking" in body) == (limit == 8000)
        assert session.agent.thinking_enabled == session.thinking_enabled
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


def raccoon_profile(revision, auth_file, *, window=128000, level="level_1", created="2026-12-01"):
    return {
        "profileId": "Raccoon", "profileRevision": revision, "provider": "openai",
        "apiBase": RACCOON_API_BASE, "apiKey": "box-agent-auth-json", "authFile": str(auth_file),
        "defaultModel": "catalog-model", "contextWindow": window, "maxTokens": 8000,
        "createdAt": created,
        "raccoonThinkingModels": {"catalog-model": {
            "supported": True, "can_disable": True, "default_level": "off",
            "display_levels": [{"value": "level_1", "label": "Standard"}]
                              + ([{"value": level, "label": level}] if level != "level_1" else []),
        }},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("colocated", [False, True])
async def test_shared_office_refresh_preserves_explicit_pins_and_copied_credentials_in_real_requests(tmp_path, monkeypatch, colocated):
    from box_agent import terminal_auth

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    auth_file = terminal_auth.office_auth_path()
    own = auth_file.parent.parent if colocated else tmp_path / "state"
    monkeypatch.setenv("BOX_AGENT_HOME", str(own))
    auth_file.parent.mkdir(parents=True)
    auth_file.write_text('{"access_token": "shared-original-token"}')
    auth_file.with_name("config.yaml").write_text(
        f"provider: openai\napi_base: {RACCOON_API_BASE}\nmodel: catalog-model\n"
    )
    registry = auth_file.with_name("model-profiles.json")
    old = raccoon_profile("old", auth_file)
    if colocated:
        old["apiKey"] = "native-office-key"
    registry.write_text(json.dumps({"version": 1, "profiles": {"old": old}}))
    source_before = (registry.read_bytes(), auth_file.read_bytes(), auth_file.with_name("config.yaml").read_bytes())
    config = terminal_auth.load_login_config(own / "config/config.yaml")
    shared = terminal_auth.login_office_default(config)
    shared_revision = shared["profiles_imported"]["imported"][0]["profile_revision"]
    copied_config = terminal_auth.load_login_config(own / "config/copied.yaml")
    copied = terminal_auth.login(copied_config, office_auth=auth_file)
    copied_revision = copied["profiles_imported"]["imported"][0]["profile_revision"]
    assert config.llm.auth_file != copied_config.llm.auth_file
    assert (registry.read_bytes(), auth_file.read_bytes(), auth_file.with_name("config.yaml").read_bytes()) == source_before
    config.agent.enable_memory = config.agent.enable_memory_extraction = False
    config.agent.goal_autopilot_enabled = config.agent.retry_on_suspected_truncation = False
    config.tools.enable_mcp = config.tools.enable_skills = False
    requests = []

    async def respond(request):
        body = json.loads(request.content)
        requests.append((body, request.headers["authorization"]))
        common = {"id": "fixture", "object": "chat.completion.chunk", "created": 1, "model": body["model"]}
        chunks = [
            {**common, "choices": [{"index": 0, "delta": {"content": "Verified."}, "finish_reason": None}]},
            {**common, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25}},
        ]
        stream = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream)

    async def attach_transport(client):
        await client._client.client.close()
        client._client.client = AsyncOpenAI(
            api_key=client.api_key, base_url=client.api_base,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        )

    original = LLMClient(api_key=config.llm.api_key, provider=LLMProvider.OPENAI, api_base=RACCOON_API_BASE,
                         auth_file=config.llm.auth_file, model="catalog-model", context_window=128000,
                         max_output_tokens=8000, timeout=1200)
    await attach_transport(original)
    bound = SessionBoundLLM(original)
    with closing(SessionLog.create(own / "logs", session_id="office-current-catalog", cwd=own)) as log:
        session = await AgentSession.open(
            config=config, host=HostBindings(llm_client=bound, tools=[], system_prompt="Original identity", session_log=log),
            options=SessionOptions(profile="cli", workspace_dir=own),
        )
        session.session_llm = bound
        configure_context(session, token_budget=40000)
        try:
            set_model(session, "catalog-model", profile_revision=shared_revision)
            set_effort(session, "level_1")
            new = raccoon_profile("new", auth_file, window=32000, level="level_5", created="2026-12-10")
            if colocated:
                new["apiKey"] = "native-office-key"
            registry.write_text(json.dumps({"version": 1, "profiles": {"new": new, "old": old}}))
            current_registry = registry.read_bytes()
            current_revision = "office-shared:new" if colocated else "new"
            auth_file.write_text('{"access_token": "shared-current-token"}')
            rows = [row for row in model_options(config, session) if row["profile_revision"]]
            assert {row["profile_revision"] for row in rows} == {
                current_revision, copied_revision, shared_revision, *( ["new"] if colocated else [] ),
            }
            assert [row["profile_revision"] for row in rows if row["selected"]] == [shared_revision]

            before = (bound._delegate, config.model_dump(), session.agent.token_limit,
                      [message.model_dump() for message in session.agent.messages], log.path.read_bytes())
            rejected = []
            def reject_save(receipt):
                rejected.append(receipt)
                assert receipt["profile_revision"] == current_revision and not receipt["effort_reset"]
                assert receipt["context_token_limit"] == derive_context_token_limit(32000, 8000)
                assert receipt["supported_efforts"] == ["default", "off", "low", "max"]
                raise OSError("fixture preference storage is read-only")
            with pytest.raises(OSError, match="read-only"):
                set_model(session, "catalog-model", before_bind=reject_save)
            assert bound._delegate is before[0] and config.model_dump() == before[1]
            assert session.agent.token_limit == before[2] and session.raccoon_thinking_level == "level_1"
            assert [message.model_dump() for message in session.agent.messages] == before[3]
            assert log.path.read_bytes() == before[4]

            prepared = []
            receipt = set_model(session, "catalog-model", before_bind=prepared.append)
            assert receipt == prepared[0] == rejected[0]
            assert receipt["profile_revision"] == current_revision and receipt["context_window"] == 32000
            assert session.context_policy["token_budget"] == 40000
            assert session.agent.token_limit == derive_context_token_limit(32000, 8000)
            assert {row["id"] for row in effort_options(session)} == {"off", "low", "max"}
            set_effort(session, "max")
            await session.add_user_input("Use the current shared Office catalog.")
            _ = [event async for event in session.run_events(options=session.build_run_options(logger=None))]
            assert requests[-1][0]["raccoon_thinking_level"] == "level_5"
            assert requests[-1][0]["model"] == "catalog-model" and requests[-1][0]["max_tokens"] == 8000
            assert requests[-1][1] == "Bearer shared-current-token"

            selected, = [row for row in model_options(config, session) if row["selected"]]
            assert selected["profile_revision"] == current_revision
            selected_result = set_model(session, profile_revision=selected["profile_revision"])
            assert selected_result["model"] == "catalog-model" and selected_result["context_window"] == 32000
            await session.add_user_input("Use the revision selected from the current model picker.")
            _ = [event async for event in session.run_events(options=session.build_run_options(logger=None))]
            assert requests[-1][0]["raccoon_thinking_level"] == "level_5"
            assert requests[-1][1] == "Bearer shared-current-token"
            assert config.llm.api_key == "box-agent-auth-json"

            if colocated:
                native = set_model(session, profile_revision="new")
                assert native["context_window"] == 32000 and session.agent.llm.api_key == "native-office-key"
                await attach_transport(bound._delegate)
                await session.add_user_input("Use the explicitly selected original native credential route.")
                _ = [event async for event in session.run_events(options=session.build_run_options(logger=None))]
                assert requests[-1][1] == "Bearer native-office-key"
                assert [row["profile_revision"] for row in model_options(config, session) if row["selected"]] == ["new"]

            pinned_prepared = []
            pinned = set_model(session, "catalog-model", profile_revision=shared_revision, before_bind=pinned_prepared.append)
            assert pinned == pinned_prepared[0] and pinned["effort_reset"] and pinned["effort"] == "default"
            assert pinned["profile_revision"] == shared_revision and pinned["context_window"] == 128000
            assert session.agent.token_limit == 40000
            assert {row["id"] for row in effort_options(session)} == {"off", "low"}
            copied_result = set_model(session, "catalog-model", profile_revision=copied_revision)
            assert copied_result["profile_revision"] == copied_revision
            assert session.agent.llm.auth_file == copied_config.llm.auth_file
            assert {row["id"] for row in effort_options(session)} == {"off", "level_1"}
            await attach_transport(bound._delegate)
            set_effort(session, "level_1")
            await session.add_user_input("Use the explicit independent copied login.")
            _ = [event async for event in session.run_events(options=session.build_run_options(logger=None))]
            assert requests[-1][0]["raccoon_thinking_level"] == "level_1"
            assert requests[-1][1] == "Bearer shared-original-token"
            assert "shared-current-token" not in json.dumps(model_options(config, session))
            assert registry.read_bytes() == current_registry
        finally:
            await session.aclose()
            await original.aclose()


@pytest.mark.asyncio
async def test_colocated_native_office_registry_retains_all_provider_and_credential_bindings(tmp_path, monkeypatch):
    from box_agent import terminal_auth, terminal_models

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    auth_file = terminal_auth.office_auth_path()
    own = auth_file.parent.parent
    monkeypatch.setenv("BOX_AGENT_HOME", str(own))
    auth_file.parent.mkdir(parents=True)
    profile = raccoon_profile("office-native", auth_file)
    profile["apiKey"] = "native-office-key"
    custom = {**profile, "profileId": "Custom", "profileRevision": "custom", "provider": "anthropic",
              "apiBase": "https://custom.example/v1", "apiKey": "native-custom-key", "authFile": "",
              "defaultModel": "custom-model", "raccoonThinkingModels": {}}
    registry = auth_file.with_name("model-profiles.json")
    registry.write_text(json.dumps({"version": 1, "profiles": {"office-native": profile, "custom": custom}}))
    before = registry.read_bytes()
    profiles = {row["profileRevision"]: row for row in terminal_models._profiles()}
    assert set(profiles) == {"office-native", "office-shared:office-native", "custom"}
    assert profiles["office-native"]["apiKey"] == "native-office-key"
    assert profiles["office-shared:office-native"]["apiKey"] == "box-agent-auth-json"
    assert profiles["custom"]["apiKey"] == "native-custom-key" and profiles["custom"]["authFile"] == ""
    config = Config(llm=LLMConfig(api_key="fixture-key"),
                    agent=AgentConfig(enable_memory=False, enable_memory_extraction=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False))
    original = LLMClient(api_key="fixture-key", model="gpt-5", provider=LLMProvider.OPENAI)
    session = await AgentSession.open(config=config, host=HostBindings(llm_client=original, tools=[], system_prompt="Original identity"))
    try:
        assert {row["profile_revision"] for row in model_options(config) if row["profile_revision"]} == set(profiles)
        before_config = config.model_dump()
        def reject_provider_save(receipt):
            assert receipt["provider"] == "anthropic" and receipt["profile_revision"] == "custom"
            raise OSError("cannot persist provider selection")
        with pytest.raises(OSError, match="persist provider"):
            set_model(session, "custom-model", profile_revision="custom", before_bind=reject_provider_save)
        assert session.agent.llm is original and session.summary_llm is None
        assert config.model_dump() == before_config
        receipt = set_model(session, "custom-model", profile_revision="custom")
        assert receipt["provider"] == "anthropic" and session.agent.llm.api_base == custom["apiBase"]
        assert session.agent.llm.api_key == "native-custom-key" and session.agent.llm.auth_file == ""
        assert "native-custom-key" not in json.dumps(receipt)
        assert "native-office-key" not in json.dumps(model_options(config, session))
        assert registry.read_bytes() == before
    finally:
        await session.aclose()
        await original.aclose()


@pytest.mark.asyncio
async def test_model_before_bind_can_reject_without_changing_unmanaged_session(tmp_path):
    session, original = make_session(tmp_path)
    set_effort(session, "high")
    before = (session.agent.llm, session.session_llm._delegate, request_body(session), session.config.model_dump())
    def reject(receipt):
        assert receipt["model"] == "gpt-5.2" and "high" in receipt["supported_efforts"]
        raise OSError("cannot persist model selection")
    try:
        with pytest.raises(OSError, match="persist"):
            set_model(session, "gpt-5.2", before_bind=reject)
        assert session.agent.llm is before[0] and session.session_llm._delegate is before[1]
        assert request_body(session) == before[2] and session.config.model_dump() == before[3]
        assert session.reasoning_effort == "high"
    finally:
        await original.aclose()


@pytest.mark.asyncio
async def test_prepared_model_commit_keeps_state_until_commit_and_uses_validated_candidate(tmp_path, monkeypatch):
    from box_agent import terminal_models

    session, original = make_session(tmp_path)
    set_effort(session, "high")
    before = (session.session_llm._delegate, session.config.model_dump(), request_body(session), session.agent.token_limit)
    prepared = await prepare_model_selection(session, "gpt-5.2")
    try:
        assert prepared.receipt["effort"] == "high" and prepared.receipt["route_changed"]
        assert (session.session_llm._delegate, session.config.model_dump(), request_body(session), session.agent.token_limit) == before

        def reject(receipt):
            raise OSError("candidate settings were not saved")

        with pytest.raises(OSError, match="not saved"):
            prepared.commit(before_bind=reject)
        assert (session.session_llm._delegate, session.config.model_dump(), request_body(session), session.agent.token_limit) == before

        def no_second_catalog_read():
            pytest.fail("commit must use its prepared native candidate")

        monkeypatch.setattr(terminal_models, "_profiles", no_second_catalog_read)
        receipt = commit_model_selection(session, prepared)
        assert receipt == prepared.receipt
        assert request_body(session)["model"] == "gpt-5.2" and request_body(session)["reasoning_effort"] == "high"
        await prepared.aclose()
        assert not original._client.client.is_closed()
        with pytest.raises(ValueError, match="no longer available"):
            prepared.commit()
    finally:
        await prepared.aclose()
        await original.aclose()


@pytest.mark.asyncio
async def test_profile_only_preparation_validates_model_and_effort_before_binding_and_releases_unused_transport(tmp_path, monkeypatch):
    from box_agent import terminal_models

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    session, original = make_session(tmp_path)
    cleanup = SessionCleanup()
    session.plugin_session = SimpleNamespace(resources=SimpleNamespace(cleanup=cleanup))
    profile = {"profileId": "Alternate", "profileRevision": "alternate", "provider": "openai",
               "apiBase": "https://alternate.example/v1", "apiKey": "alternate-fixture-key", "authFile": "",
               "defaultModel": "gpt-4o", "contextWindow": 32000, "maxTokens": 8000}
    path = terminal_model_profile_path()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "profiles": {"alternate": profile}}))
    created = []
    original_factory = terminal_models._profile_client

    def capture(*args):
        client = original_factory(*args)
        created.append(client)
        return client

    monkeypatch.setattr(terminal_models, "_profile_client", capture)
    before = session.config.model_dump()
    try:
        for model, revision, message in ((None, "missing", "unavailable"), ("gpt-5", "alternate", "not declared")):
            with pytest.raises(ValueError, match=message):
                await prepare_model_selection(session, model, profile_revision=revision)
        assert created == []
        with pytest.raises(ValueError, match="unavailable"):
            await prepare_model_selection(session, profile_revision="alternate", effort="high", effort_explicit=True)
        assert len(created) == 1 and created[-1]._client.client.is_closed()
        assert not cleanup._callbacks and session.config.model_dump() == before
        assert session.session_llm.model == "gpt-5"

        discarded = await prepare_model_selection(session, profile_revision="alternate", effort="default")
        await discarded.aclose()
        assert created[-1]._client.client.is_closed()
        assert not original._client.client.is_closed() and not cleanup._callbacks

        prepared = await prepare_model_selection(session, profile_revision="alternate", effort="default")
        active = created[-1]
        requests = []

        async def respond(request):
            body = json.loads(request.content)
            requests.append((body, request.headers["authorization"]))
            return httpx.Response(200, json={"id": "fixture", "object": "chat.completion", "created": 1,
                "model": body["model"], "choices": [{"index": 0, "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Validated alternate route"}}]})

        await active._client.client.close()
        active._client.client = AsyncOpenAI(api_key=active.api_key, base_url=active.api_base,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)))
        receipt = prepared.commit()
        await prepared.aclose()
        assert receipt["model"] == "gpt-4o" and receipt["profile_revision"] == "alternate"
        assert receipt["context_window"] == 32000 and receipt["effort"] == "default"
        assert len(cleanup._callbacks) == 1 and not active._client.client.is_closed()
        await session.session_llm.generate(session.agent.messages)
        assert requests[-1][0]["model"] == "gpt-4o" and requests[-1][1] == "Bearer alternate-fixture-key"
        assert "alternate-fixture-key" not in json.dumps(receipt)
        effort_only = await prepare_model_selection(session, effort="low", effort_explicit=True)
        assert effort_only.receipt["profile_revision"] == "alternate" and not effort_only.receipt["route_changed"]
        await effort_only.aclose()
        assert session.session_llm.model == "gpt-4o" and not active._client.client.is_closed()
    finally:
        await cleanup.aclose()
        await original.aclose()
    assert created[-1]._client.client.is_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("configured,inherited,target,explicit,allowed", [
    ("gpt-4o", "gpt-5", "gpt-4o", False, True),
    ("fixture-model", "gpt-4o", "gpt-4o", False, False),
    ("gpt-4o", "gpt-5", "gpt-4o", True, False),
])
async def test_startup_effort_validation_uses_inherited_selection_instead_of_yaml_binding(
    tmp_path, configured, inherited, target, explicit, allowed,
):
    session, original = make_session(tmp_path, model=configured)
    before = session.config.model_dump()
    kwargs = dict(effort="high", effort_explicit=explicit,
                  previous_selection={"model": inherited, "profile_revision": None})
    try:
        if allowed:
            prepared = await prepare_model_selection(session, target, **kwargs)
            assert prepared.receipt["route_changed"] and prepared.receipt["effort_reset"]
            assert prepared.receipt["effort"] == "default"
            prepared.commit()
            await prepared.aclose()
            assert "reasoning_effort" not in request_body(session)
        else:
            with pytest.raises(ValueError, match="unavailable"):
                await prepare_model_selection(session, target, **kwargs)
            assert session.config.model_dump() == before and session.session_llm.model == configured
    finally:
        await original.aclose()


@pytest.mark.asyncio
async def test_gateway_model_options_use_live_catalog_order_dedupe_and_current_model(tmp_path, monkeypatch):
    with catalog_gateway(catalog_payload()) as gateway:
        session, original = gateway_session(tmp_path, gateway, monkeypatch)
        try:
            assert model_completion_ids(session.config, session) == []
            rows = await gateway_model_options(session)
            assert gateway.requests == [("GET", "/api/web/llm/v2/model_catalog", "Bearer fixture-access-token")]
            assert [row["id"] for row in rows] == ["fixture-retired", "fixture-chat-a", "fixture-chat-b"]
            assert [row["label"] for row in rows] == [
                "fixture-retired", "Fixture Chat A - fixture-chat-a", "Fixture Chat B - fixture-chat-b"]
            assert [row["selected"] for row in rows] == [True, False, False]
            assert model_completion_ids(session.config, session) == ["fixture-chat-a", "fixture-chat-b"]
        finally:
            await original.aclose()


@pytest.mark.asyncio
async def test_model_picker_keeps_live_efforts_when_local_profile_is_stale(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    payload = catalog_payload()
    with catalog_gateway(payload) as gateway:
        session, raw = gateway_session(tmp_path, gateway, monkeypatch)
        profile = raccoon_profile("stale", raw.auth_file)
        profile.update(apiBase=gateway.base, defaultModel="fixture-chat-b",
                       raccoonThinkingModels={"fixture-chat-b": profile["raccoonThinkingModels"]["catalog-model"]})
        registry = terminal_model_profile_path()
        registry.parent.mkdir(parents=True, exist_ok=True)
        registry.write_text(json.dumps({"version": 1, "profiles": {"stale": profile}}))
        try:
            rows = await gateway_model_options(session)
            preview = await model_picker_efforts(session, rows, enable_default_effort=True)
            assert preview["2"] == [("default", "Provider default"), ("level_1", "Minimal"), ("level_5", "Deep")]
            assert session.session_llm.model == "fixture-retired"
            prepared = await prepare_model_selection(session, "fixture-chat-b", effort="level_5")
            assert prepared.commit()["profile_revision"] == "stale"
            await prepared.aclose()
            assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_5"}
            assert preview["2"][1:] == [(row["id"], row["label"]) for row in effort_options(session)]
            # 新目录撤掉该模型的能力，旧档案和上一次的实时结果均不能补回。
            payload["data"]["categories"][1]["models"][1]["params"] = {}
            rows = await gateway_model_options(session)
            assert "1" not in await model_picker_efforts(session, rows)
            assert effort_options(session) == []
        finally:
            await raw.aclose()


@pytest.mark.asyncio
async def test_model_picker_does_not_reuse_another_login_catalog(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    with catalog_gateway(catalog_payload()) as gateway:
        session, raw = gateway_session(tmp_path, gateway, monkeypatch)
        cleanup = SessionCleanup()
        session.plugin_session = SimpleNamespace(resources=SimpleNamespace(cleanup=cleanup))
        profile = raccoon_profile("other", tmp_path / "other.json")
        profile.update(apiBase=gateway.base, defaultModel="fixture-chat-b",
                       raccoonThinkingModels={"fixture-chat-b": profile["raccoonThinkingModels"]["catalog-model"]})
        registry = terminal_model_profile_path()
        registry.parent.mkdir(parents=True, exist_ok=True)
        registry.write_text(json.dumps({"version": 1, "profiles": {"other": profile}}))
        try:
            await gateway_model_options(session)
            candidate = await prepare_model_selection(session, profile_revision="other")
            await candidate.aclose()
            assert model_completion_ids(session.config, session) == ["fixture-chat-a", "fixture-chat-b"]
            set_model(session, profile_revision="other")
            set_model(session, "fixture-chat-b")
            assert [row["id"] for row in effort_options(session)] == ["off", "level_1"]
            assert model_completion_ids(session.config, session) == []
            assert len(gateway.requests) == 1 and not raw._client.client.is_closed()
        finally:
            await cleanup.aclose()
            await raw.aclose()


@pytest.mark.asyncio
async def test_model_picker_separates_local_profiles_for_same_model(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    session, raw = make_session(tmp_path)
    cleanup = SessionCleanup()
    session.plugin_session = SimpleNamespace(resources=SimpleNamespace(cleanup=cleanup))
    profiles = {
        "one": raccoon_profile("one", tmp_path / "one.json"),
        "two": raccoon_profile("two", tmp_path / "two.json", level="level_5"),
    }
    registry = terminal_model_profile_path()
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(json.dumps({"version": 1, "profiles": profiles}))
    try:
        rows = model_options(session.config, session)
        preview = await model_picker_efforts(session, rows)
        assert [row["id"] for row in rows] == ["gpt-5", "catalog-model", "catalog-model"]
        assert preview["1"] == [("off", "Off"), ("level_1", "Standard")]
        assert preview["2"] == [*preview["1"], ("level_5", "level_5")]
        assert session.session_llm.model == "gpt-5" and not cleanup._callbacks
        assert not raw._client.client.is_closed()
    finally:
        await cleanup.aclose()
        await raw.aclose()


@pytest.mark.asyncio
async def test_catalog_only_model_switches_with_catalog_effort_levels(tmp_path, monkeypatch):
    with catalog_gateway(catalog_payload()) as gateway:
        session, original = gateway_session(tmp_path, gateway, monkeypatch, model="fixture-chat-a")
        try:
            rows = await gateway_model_options(session)
            assert [(row["id"], row["selected"]) for row in rows] == [("fixture-chat-a", True), ("fixture-chat-b", False)]
            assert [row["id"] for row in effort_options(session)] == ["level_1", "level_5"]
            prepared = await prepare_model_selection(session, "fixture-chat-b", effort="level_5")
            receipt = prepared.commit()
            await prepared.aclose()
            assert receipt["model"] == "fixture-chat-b" and receipt["effort"] == "level_5"
            assert receipt["profile_revision"] is None and receipt["route_changed"]
            assert request_body(session)["model"] == "fixture-chat-b"
            assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_5"}
            assert {row["id"] for row in effort_options(session)} == {"level_1", "level_5"}
            set_effort(session, "level_1")
            assert request_body(session)["extra_body"] == {"raccoon_thinking_level": "level_1"}
        finally:
            await original.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,payload,reason", [
    (503, catalog_payload(), "HTTP 503"),
    (200, {"code": 40001, "biz_code": "FAIL", "message": "fixture denied", "data": None}, "code=40001, message=fixture denied"),
    (200, {"code": 0, "biz_code": "OK", "message": "success", "data": {"categories": []}}, "no chat category"),
    (200, {"code": 0, "data": {"categories": [{"type": "chat", "models": [{"model_name": "fixture-x"}]}]}}, "invalid model entry"),
])
async def test_gateway_model_options_report_failures_without_local_fallback(tmp_path, monkeypatch, status, payload, reason):
    with catalog_gateway(payload, status=status) as gateway:
        session, original = gateway_session(tmp_path, gateway, monkeypatch)
        try:
            with pytest.raises(ValueError, match=reason) as failure:
                await gateway_model_options(session)
            assert "fixture-access-token" not in str(failure.value)
            assert not hasattr(original._client, "_terminal_model_catalog")
            assert model_completion_ids(session.config, session) == []
            assert not hasattr(original._client, "raccoon_thinking_models")
        finally:
            await original.aclose()


@pytest.mark.asyncio
async def test_non_gateway_routes_keep_local_model_list(tmp_path, monkeypatch):
    with catalog_gateway(catalog_payload()) as gateway:
        monkeypatch.setattr(terminal_models, "RACCOON_API_BASE", gateway.base)
        keyless, keyless_raw = make_session(tmp_path / "keyless", api_base=gateway.base)
        other, other_raw = make_session(tmp_path / "other")
        try:
            assert not uses_model_catalog(keyless) and not uses_model_catalog(other)
            assert gateway.requests == []
            for session in (keyless, other):
                assert model_completion_ids(session.config, session) == [
                    row["id"] for row in model_options(session.config, session)]
        finally:
            await keyless_raw.aclose()
            await other_raw.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["normal", "hybrid", "codex", "claude"])
async def test_automatic_terminal_summary_uses_current_bound_route_unless_explicit(tmp_path, mode):
    session, original = make_session(tmp_path)
    try:
        set_model(session, "gpt-5.2")
        assert session.session_llm.model == "gpt-5.2" and session.summary_llm.model == "gpt-5"
        before = session.summary_llm
        options = session.build_run_options()
        assert context_run_options(session, options).summary_llm is before

        session._terminal_settings = object()
        session.context_policy = {"compact_mode": mode}
        terminal = context_run_options(session, options)
        assert terminal.compact_engine.stage_terminal_automatic
        assert terminal.summary_llm is None
        assert session.summary_llm is before

        explicit = object()
        terminal = context_run_options(session, session.build_run_options(summary_llm=explicit))
        assert terminal.summary_llm is explicit

        from box_agent.kernel.context_types import InitialContextTransition

        staged = InitialContextTransition(10_000, 60_000, before, lambda: None)
        transition = context_run_options(session, session.build_run_options(initial_context_transition=staged))
        assert transition.initial_context_transition is staged
        assert transition.summary_llm is before
        assert not getattr(transition.compact_engine, "stage_terminal_automatic", False)
    finally:
        await original.aclose()
