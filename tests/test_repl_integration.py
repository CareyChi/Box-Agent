import asyncio
import base64
import io
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from box_agent.plugins.repl.config import ReplConfig
from box_agent.plugins.repl.runtime import ReplRuntime
from box_agent.plugins.repl.tools import create_tools
from box_agent.plugins.builtins import SessionCleanup
from box_agent.tools.base import ToolResult
from box_agent.schema import FunctionCall, StreamEvent, ToolCall
from box_agent.tools.local_tool_exposure import SKILL_TOOL_HINTS, DISCOVERABLE_LOCAL_NAMES


@pytest.mark.parametrize(("legacy", "trust", "expected"), [
    (True, False, False), (True, True, True), (False, True, False), ("false", True, False),
])
def test_retired_switch_cannot_grant_local_js_or_override_prior_opt_out(legacy, trust, expected):
    config = ReplConfig.model_validate({"enabled": legacy, "trusted_local_code": trust})
    assert config.trusted_local_code is expected
    assert "enabled" not in config.model_dump()
    assert not ReplConfig().trusted_local_code


@pytest.mark.asyncio
async def test_restricted_python_sdk_session_chats_with_repl_configured(tmp_path):
    from box_agent.agent_session import AgentSession
    from box_agent.session_context import HostBindings, SessionOptions
    from tests.test_agent_session import session_config
    from tests.test_session_plugins import RecordingLLM

    config = session_config(tmp_path)
    config.plugins["repl"] = {"trusted_local_code": True}
    llm = RecordingLLM("你好")
    session = await AgentSession.open(
        config=config, host=HostBindings(llm_client=llm, base_tools=[], system_prompt="test"),
        options=SessionOptions(workspace_dir=tmp_path, allow_full_access=False),
    )
    try:
        session.agent.add_user_message("你好")
        events = [event async for event in session.run_events()]
        assert any(getattr(event, "final_content", None) == "你好" for event in events)
        assert "browser_repl_js" not in session.agent.tools
        assert "cua_repl_js" not in session.agent.tools
        assert "ensure_cua_ready" not in session.agent.tools
    finally:
        await session.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("profile,trusted", [("cli", True), ("acp", True), ("acp", False)])
async def test_without_repl_configured_browsers_remain_callable(
    tmp_path, monkeypatch, profile, trusted,
):
    from box_agent.agent_session import AgentSession
    from box_agent.session_context import HostBindings, SessionOptions
    from box_agent.tools import mcp_tool_catalog
    from tests.test_mcp_tool_search import FakeMCPTool
    from tests.test_web_access_policy import session_config

    managed = FakeMCPTool("managed_browser_navigate", "playwright")
    user = FakeMCPTool("user_browser_snapshot", "browser-gateway")
    catalog = mcp_tool_catalog.MCPToolCatalog()
    for tool in (managed, user):
        catalog.replace_server(tool.server_name, [tool])
    monkeypatch.setattr(mcp_tool_catalog, "_CATALOG", catalog)
    config = session_config(tmp_path)
    config.agent.tool_interface_version = 2
    if trusted:
        config.plugins["repl"] = {"trusted_local_code": True, "node_path": str(tmp_path / "missing-node")}

    class DiscoverAndCall:
        found = None

        async def generate_stream(self, messages, **kwargs):
            start = max(i for i, m in enumerate(messages) if m.role == "user" and m.source == "user")
            replies = {m.tool_call_id: m for m in messages[start + 1:] if m.role == "tool"}
            if "find" not in replies:
                name = "tool_search"
                arguments = {"tool_names": [managed.name, user.name, "browser_repl_js"]}
                call_id = "find"
            else:
                self.found = {t["name"]: t["tool_ref"] for t in json.loads(replies["find"].content)["activated"]}
                pending = next((n for n in self.found if n not in replies), None)
                if pending is None:
                    yield StreamEvent(type="text", delta="done")
                    yield StreamEvent(type="finish", finish_reason="stop")
                    return
                name = "call_tool"
                arguments = {"tool_ref": self.found[pending], "arguments_json": "{}"}
                call_id = pending
            yield StreamEvent(type="finish", finish_reason="tool_use", tool_calls=[
                ToolCall(id=call_id, type="function", function=FunctionCall(name=name, arguments=arguments)),
            ])

    model = DiscoverAndCall()
    session = await AgentSession.open(
        config=config, host=HostBindings(llm_client=model, base_tools=[], system_prompt="test"),
        options=SessionOptions(profile=profile, workspace_dir=tmp_path, allow_full_access=False),
    )
    try:
        assert "browser_repl_js" not in session.agent.tools
        session.agent.add_user_message("打开内置浏览器，然后读取我真实浏览器的当前页面")
        _ = [event async for event in session.run_events()]
        assert model.found is not None
        assert set(model.found) == {managed.name, user.name}
        assert (managed.calls, user.calls) == (1, 1)
        model.found = None
        session.agent.add_user_message("把一公里换算成米")
        _ = [event async for event in session.run_events()]
        assert model.found is not None and user.name not in model.found
        assert user.calls == 1
    finally:
        await session.aclose()


def test_skills_discover_distinct_tool_groups():
    assert SKILL_TOOL_HINTS["computer-use"] == {"cua_repl_js", "cua_repl_reset"}
    assert {"browser_repl_js", "browser_repl_reset"} <= SKILL_TOOL_HINTS["browser-use"]
    assert not SKILL_TOOL_HINTS["computer-use"] & SKILL_TOOL_HINTS["browser-use"]
    assert {tool.name for tool in create_tools(None)} <= DISCOVERABLE_LOCAL_NAMES


@pytest.mark.asyncio
async def test_repl_groups_are_independently_found_by_tool_search():
    from tests.test_local_tool_search import setup_search
    tools = create_tools(None)
    search, exposure, _ = setup_search(tools)
    assert exposure.prepare_tools(tools).offered_names == frozenset()
    result = await search.execute(tool_names=["browser_repl_js", "browser_repl_reset"])
    assert result.success
    assert exposure.prepare_tools(tools).offered_names == {"browser_repl_js", "browser_repl_reset"}
    result = await search.execute(tool_names=["cua_repl_js"])
    assert result.success
    assert "cua_repl_js" in exposure.prepare_tools(tools).offered_names


def test_repl_is_not_implicitly_delegated():
    from box_agent.tools.sub_agent_capabilities import _tool_denial_reason, DelegationConstraints
    for tool in create_tools(None):
        assert _tool_denial_reason(tool.name, tool, strategy="general_loop",
                                  constraints=DelegationConstraints()) == "gui_delegation_disabled"
