"""Golden contracts captured from Box-Agent da029d4 before terminal development."""

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from openai import AsyncOpenAI

import box_agent
from box_agent.agent_session import AgentSession
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.llm import LLMClient, SessionBoundLLM
from box_agent.schema import FunctionCall, LLMProvider, Message, ToolCall
from box_agent.terminal_auth import RACCOON_API_BASE
from box_agent.terminal_models import effort_options, model_options


BASELINE_FILES = {
    "config/system_prompt.md": "20c35d7a6efb02581e2e732fcf5c1dad671a1eca08c3557977d284ec8e9497e0",
    "config/analysis_prompt.md": "caafddb1b7bcd0229de168ba14a7f383eea66cbde7147ff4f36530bfea49c82e",
    "config/code_prompt.md": "3325def56149d079fcbb9b5b3e0186edabddb293d4ffe49f04b53a934702a7a5",
    "session_prompts.py": "5c37f0bb2c08de451b7c41b5a401ce7d3817a2ab2b3785e31a4c96558c0acfc4",
    "client_info.py": "39b0be303d0a62a53b31c3f1199109b92197e43585f3c2a2c5b03c908d9d3576",
}


@pytest.mark.parametrize("relative, digest", BASELINE_FILES.items())
def test_original_identity_and_fixed_session_prompt_snapshots(relative, digest):
    root = Path(box_agent.__file__).parent
    assert hashlib.sha256((root / relative).read_bytes()).hexdigest() == digest
    assert box_agent.__version__ == "1.0.7"


@pytest.mark.asyncio
async def test_terminal_discovery_preserves_native_http_body_identity_and_history(tmp_path):
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps({"access_token": "synthetic-login-token", "office_identity": "team-fixture"}))
    config = Config(llm=LLMConfig(api_key="box-agent-auth-json", provider="openai", api_base=RACCOON_API_BASE,
                    model="original-catalog-model", auth_file=str(auth_file), max_output_tokens=8000),
                    agent=AgentConfig(workspace_dir=str(tmp_path), enable_memory_extraction=False), tools=ToolsConfig(enable_mcp=False))
    raw = LLMClient(api_key=config.llm.api_key, provider=LLMProvider.OPENAI, api_base=RACCOON_API_BASE,
                    model=config.llm.model, auth_file=str(auth_file), max_output_tokens=8000)
    requests = []
    async def respond(request):
        requests.append(request)
        return httpx.Response(200, json={
            "id": "completion-fixture", "object": "chat.completion", "created": 1,
            "model": "original-catalog-model", "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
        })
    await raw._client.client.close()
    transport = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    raw._client.client = AsyncOpenAI(api_key=config.llm.api_key, base_url=RACCOON_API_BASE, http_client=transport)
    messages = [
        Message(role="system", content="Original Box-Agent system content"),
        Message(role="user", content="Inspect the original file"),
        Message(role="assistant", content="", tool_calls=[ToolCall(id="call-fixture", type="function", function=FunctionCall(name="read_file", arguments={"path": "test.txt"}))]),
        Message(role="tool", tool_call_id="call-fixture", content="original contents"),
    ]
    metadata = dict(session_id="session-fixture", turn_id="turn-fixture", title="Box-Agent", call_kind="main")
    try:
        await raw.generate(messages, **metadata)
        bound = SessionBoundLLM(raw)
        session = AgentSession.create(config=config, llm_client=bound, tools=[], system_prompt="Original Box-Agent system content")
        session.session_llm = bound
        model_options(config, session)
        assert effort_options(session) == []
        await bound.generate(messages, **metadata)
    finally:
        await raw.aclose()
    assert len(requests) == 2
    original, terminal = requests
    expected_messages = [
        {"role": "system", "content": "Original Box-Agent system content"},
        {"role": "user", "content": "Inspect the original file"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "call-fixture", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "test.txt"}'}}]},
        {"role": "tool", "tool_call_id": "call-fixture", "content": "original contents"},
    ]
    assert json.loads(terminal.content) == json.loads(original.content) == {
        "messages": expected_messages, "model": "original-catalog-model", "max_tokens": 8000,
    }
    expected_headers = {
        "x-client-name": "raccoon", "x-client-platform": "unknown", "x-org-code": "team-fixture",
        "x-raccoon-session-id": "session-fixture", "x-raccoon-turn-id": "turn-fixture",
        "x-raccoon-title": "Box-Agent", "x-raccoon-call-kind": "main",
        "authorization": "Bearer synthetic-login-token",
    }
    for key, value in expected_headers.items():
        assert original.headers[key] == terminal.headers[key] == value
    assert terminal.headers["user-agent"] == original.headers["user-agent"]
