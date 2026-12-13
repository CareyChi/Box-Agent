"""Local model choices use real provider parameters without changing a Session."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from box_agent.llm import LLMClient, SessionBoundLLM
from box_agent.client_info import ClientInfo
from box_agent.llm.invocation_policy import (
    InvocationModelEvents, bind_invocation_model, bind_invocation_model_context,
    current_invocation_model_binding,
)
from box_agent.schema import LLMProvider


def native_body(binding):
    client = binding.llm._delegate._client
    return client._request_body_params([], [], max_tokens=client.max_output_tokens,
                                      thinking_enabled=binding.thinking_enabled, stream=False)


async def test_local_models_effort_and_default_preserve_parent_and_correlation():
    raw = LLMClient(api_key="fictional-key", provider=LLMProvider.OPENAI, model="gpt-5",
                    api_base="https://api.openai.com/v1", max_output_tokens=8000, context_window=96000)
    parent = SessionBoundLLM(raw, reasoning_effort="high")
    identity = ClientInfo(name="fictional-host", platform="test", version="1.2.3")
    parent.set_request_context(session_id="session-fixture", turn_id="turn-fixture", title="Fixture", call_kind="chat",
                               client_info=identity)
    parent.set_auto_model_candidates([
        {"model": "gpt-5.1", "contextWindow": 32000, "maxTokens": 2000},
        {"model": "gpt-5.2", "contextWindow": 48000, "maxTokens": 4000},
    ])
    try:
        one = bind_invocation_model(parent, model="gpt-5.1", effort="low", thinking_enabled=True,
                                    default_thinking_enabled=False)
        two = bind_invocation_model(parent, model="gpt-5.2", effort="default", thinking_enabled=True,
                                    default_thinking_enabled=False)
        inherited = bind_invocation_model(parent, thinking_enabled=True, default_thinking_enabled=False)
        assert native_body(one)["reasoning_effort"] == "low"
        assert "reasoning_effort" not in native_body(two)
        assert native_body(inherited)["reasoning_effort"] == "high"
        assert two.thinking_enabled is False and one.thinking_enabled is True
        for child in (one.llm, two.llm):
            assert isinstance(child, SessionBoundLLM) and child is not parent
            assert (child._session_id, child._turn_id, child._title, child._call_kind) == (
                "session-fixture", "turn-fixture", "Fixture", "chat")
            assert child._auto_model_candidates == parent._auto_model_candidates
            assert child._client_info is identity
            assert child._delegate._client.client is raw._client.client
        assert (one.llm.context_window, one.llm.max_output_tokens) == (32000, 2000)
        assert (two.llm.context_window, two.llm.max_output_tokens) == (48000, 4000)
        assert parent.model == "gpt-5" and parent.context_window == 96000 and parent.max_output_tokens == 8000
        assert not hasattr(raw._client, "reasoning_effort")
        json.dumps(one.snapshot())
    finally:
        await raw.aclose()


async def test_manual_model_lock_and_actual_effort_capabilities_are_enforced():
    raw = LLMClient(api_key="fictional-key", provider=LLMProvider.OPENAI, model="gpt-4.1",
                    api_base="https://api.openai.com/v1", max_output_tokens=4000)
    parent = SessionBoundLLM(raw)
    try:
        with pytest.raises(ValueError, match="outside"):
            bind_invocation_model(parent, model="gpt-5")
        with pytest.raises(ValueError, match="unavailable"):
            bind_invocation_model(parent, effort="high")
        assert bind_invocation_model(parent, model="gpt-4.1").llm.model == "gpt-4.1"
        assert parent.model == "gpt-4.1"
    finally:
        await raw.aclose()


async def test_gateway_local_preference_clears_native_preference_and_default_restores_default_thinking():
    raw = LLMClient(api_key="fictional-key", provider=LLMProvider.OPENAI, model="hosted",
                    api_base="https://gateway.xiaohuanxiong.com/v1", max_output_tokens=4000)
    raw._client.raccoon_thinking_models = {"hosted": {
        "supported": True, "can_disable": True, "default_level": "off",
        "display_levels": [{"value": "level_1", "label": "Standard"}, {"value": "level_5", "label": "Deep"}],
    }}
    parent = SessionBoundLLM(raw, reasoning_effort="high")
    try:
        selected = bind_invocation_model(parent, effort="level_5", thinking_enabled=False,
                                         default_thinking_enabled=True)
        assert native_body(selected)["extra_body"] == {"raccoon_thinking_level": "level_5"}
        assert not hasattr(selected.llm._delegate._client, "reasoning_effort")
        reset = bind_invocation_model(selected.llm, effort="default", thinking_enabled=False,
                                      default_thinking_enabled=True)
        assert reset.thinking_enabled
        assert not hasattr(reset.llm._delegate._client, "reasoning_effort")
        assert not hasattr(reset.llm._delegate._client, "raccoon_thinking_level")
        assert parent._delegate._client.reasoning_effort == "high"
        assert not hasattr(raw._client, "raccoon_thinking_level")
    finally:
        await raw.aclose()


async def test_invocation_event_binding_is_task_local_and_closure_restores_host_context():
    first = bind_invocation_model(SimpleNamespace(model="one"), thinking_enabled=True)
    second = bind_invocation_model(SimpleNamespace(model="two"), thinking_enabled=False)
    entered = asyncio.Event()
    released = asyncio.Event()
    closed = []

    async def events(binding):
        try:
            assert current_invocation_model_binding() is binding
            entered.set()
            await released.wait()
            yield binding.llm.model
        finally:
            closed.append(current_invocation_model_binding())

    left, right = InvocationModelEvents(events(first), first), InvocationModelEvents(events(second), second)
    tasks = [asyncio.create_task(anext(left)), asyncio.create_task(anext(right))]
    try:
        await entered.wait()
        assert current_invocation_model_binding() is None
        released.set()
        assert await asyncio.gather(*tasks) == ["one", "two"]
        with bind_invocation_model_context(first):
            await right.aclose()
            assert current_invocation_model_binding() is first
        await left.aclose()
        assert closed == [second, first]
        assert current_invocation_model_binding() is None
    finally:
        released.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await left.aclose()
        await right.aclose()
