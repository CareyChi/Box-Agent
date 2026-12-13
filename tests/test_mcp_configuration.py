"""Offline configuration and the existing host/model write boundary."""

import json

import pytest

from box_agent.agent_profiles import set_permission_mode
from box_agent.agent_session import AgentSession
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.mcp_configuration import manage_mcp_configuration, parse_mcp_cli_arguments
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.tools.file_tools import WriteTool
from box_agent.tools.mcp_config_tool import McpConfigTool
from tests.test_command_entrypoints import Model


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    value = tmp_path / "home"
    monkeypatch.setenv("BOX_AGENT_HOME", str(value))
    for name in ("BOX_AGENT_USER_MCP_CONFIG_PATH", "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH",
                 "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH", "BOX_AGENT_MCP_CONFIG_PATH"):
        monkeypatch.delenv(name, raising=False)
    return value


def test_scoped_crud_keeps_extensions_literals_and_placeholders(tmp_path, home):
    work = tmp_path / "work"
    work.mkdir()
    project = work / ".mcp.json"
    project.write_text(json.dumps({"extension": {"keep": True}, "mcpServers": {}}), encoding="utf-8")
    config = {"url": "https://example.invalid/mcp", "headers": {"Authorization": "fictional-secret"},
              "env": {"TOKEN": "${FIXTURE_TOKEN}"}}
    saved = manage_mcp_configuration(work, "add", scope="project", name="fixture", config=config)
    assert saved["saved"] and saved["connected"] is False
    assert json.loads(project.read_text(encoding="utf-8")) == {"extension": {"keep": True}, "mcpServers": {"fixture": config}}
    result = manage_mcp_configuration(work, "get", scope="project", name="fixture")
    assert "fictional-secret" not in json.dumps(result)
    assert result["config"]["env"]["TOKEN"] == "${FIXTURE_TOKEN}"
    assert manage_mcp_configuration(work)["servers"] == []
    with pytest.raises(ValueError, match="already exists"):
        manage_mcp_configuration(work, "add", scope="project", name="fixture", config=config)
    manage_mcp_configuration(work, "remove", scope="project", name="fixture")
    assert json.loads(project.read_text(encoding="utf-8")) == {"extension": {"keep": True}, "mcpServers": {}}


def test_json_file_is_explicit_and_protected_names_are_not_replaced(tmp_path):
    path = tmp_path / "配置.json"
    path.write_text(json.dumps({"command": "fixture", "args": ["中文"]}, ensure_ascii=False), encoding="utf-8")
    parsed = parse_mcp_cli_arguments(["add", "fixture", "@配置.json", "--scope", "project"], workspace=tmp_path)
    assert parsed == {"action": "add", "scope": "project", "name": "fixture", "config": {"command": "fixture", "args": ["中文"]}}
    with pytest.raises(ValueError):
        parse_mcp_cli_arguments(["add", "fixture", "配置.json"], workspace=tmp_path)
    with pytest.raises(ValueError, match="managed"):
        manage_mcp_configuration(tmp_path, protected_names={"fixture"}, **parsed)
    assert not (tmp_path / ".mcp.json").exists()


@pytest.mark.parametrize("field", ["type", "transport"])
@pytest.mark.parametrize("value", [[], {}, None, 1])
def test_non_string_transport_is_a_configuration_error(tmp_path, field, value):
    with pytest.raises(ValueError, match=f"Unsupported MCP {field}"):
        manage_mcp_configuration(tmp_path, "add", scope="project", name="fixture",
            config={"command": "fixture", field: value})
    assert not (tmp_path / ".mcp.json").exists()


@pytest.mark.parametrize(("field", "value"), [("type", []), ("transport", {})])
async def test_invalid_project_transport_does_not_prevent_non_mcp_input(tmp_path, field, value):
    work = tmp_path / "work"
    work.mkdir()
    source = work / ".mcp.json"
    source.write_text(json.dumps({"mcpServers": {"fixture": {"command": "fixture", field: value}}}), encoding="utf-8")
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(enable_memory=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False))
    session = await AgentSession.open(config=config,
        options=SessionOptions(profile="cli", workspace_dir=work),
        host=HostBindings(llm_client=Model(), tools=[], system_prompt="Fixed policy."))
    try:
        status = session.project_mcp.list()
        assert status["diagnostics"] and not status["servers"]
        await session.add_user_input("Ordinary input remains available")
        assert session.agent.messages[-1].input_facts["blocks"][0]["text"] == "Ordinary input remains available"
        source.write_text('{"mcpServers": {}}', encoding="utf-8")
        await session.project_mcp.manage("reload", is_idle=lambda: True)
        assert not session.project_mcp.list()["diagnostics"]
    finally:
        await session.aclose()


@pytest.mark.parametrize("action", ["add", "update", "remove", "enable", "disable"])
async def test_default_native_mutations_fail_before_resolving_storage(monkeypatch, action):
    def forbidden():
        raise AssertionError("denied model operation touched host storage")
    monkeypatch.setattr("box_agent.tools.mcp_config_tool._resolve_write_target", forbidden)
    result = await McpConfigTool().execute(action=action, name="fixture", config={"command": "fixture"})
    assert not result.success and "HOST_CONTROL_PROTECTED" in result.error


async def test_user_config_direct_write_is_protected_but_project_source_is_editable(tmp_path, home):
    tool = WriteTool(str(tmp_path), allow_full_access=False)
    user = home / "config" / "mcp.json"
    denied = await tool.execute(str(user), '{}')
    assert not denied.success and "HOST_CONTROL_PROTECTED" in denied.error
    project = await tool.execute(str(tmp_path / ".mcp.json"), '{"mcpServers":{}}')
    assert project.success
    assert (await WriteTool(str(tmp_path), allow_full_access=True).execute(str(user), '{}')).success


async def test_sessions_copy_native_tool_and_only_explicit_full_can_write(tmp_path, monkeypatch, home):
    work = tmp_path / "work"
    work.mkdir()
    target = home / "config" / "mcp.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"mcpServers": {}}', encoding="utf-8")
    monkeypatch.setattr("box_agent.tools.mcp_config_tool._resolve_write_target", lambda: target)
    borrowed = McpConfigTool()
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(enable_memory=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False, allow_full_access=False))

    async def open_one(identifier, full):
        return await AgentSession.open(config=config,
            options=SessionOptions(profile="python", workspace_dir=work, allow_full_access=full,
                                   state={"session_id": identifier}),
            host=HostBindings(llm_client=Model(), tools=[borrowed], system_prompt="Fixed policy."))

    safe = await open_one("safe", False)
    full = await open_one("full", True)
    try:
        first, second = safe.agent.tools["mcp_config"], full.agent.tools["mcp_config"]
        assert first is not second and first is not borrowed and second is not borrowed
        assert not borrowed.allow_full_access and not first.allow_full_access and second.allow_full_access
        assert not (await first.execute(action="add", name="denied", config={"command": "fixture"})).success
        assert (await second.execute(action="add", name="permitted", config={"command": "fixture"})).success
        for mode in ("acceptEdits", "plan", "default"):
            await set_permission_mode(safe, mode)
            assert not (await first.execute(action="disable", name="permitted")).success
            assert second.allow_full_access
        await set_permission_mode(full, "default")
        assert not (await second.execute(action="remove", name="permitted")).success
        assert "permitted" in json.loads(target.read_text(encoding="utf-8"))["mcpServers"]
    finally:
        await full.aclose()
        await safe.aclose()
