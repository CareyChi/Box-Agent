import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio

from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.terminal_mcp import computer_use, manage_mcp, mcp_status
from box_agent.tools import mcp_loader as loader


@pytest_asyncio.fixture(autouse=True)
async def clean_runtime(monkeypatch):
    await loader.cleanup_mcp_connections()
    monkeypatch.setattr(loader, "_mcp_config_path", None)
    for key in ("BOX_AGENT_USER_MCP_CONFIG_PATH", "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH", "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH", "BOX_AGENT_CUA_RUNTIME_CONFIG"):
        monkeypatch.delenv(key, raising=False)
    yield
    await loader.cleanup_mcp_connections()


def config_for(path):
    return Config(llm=LLMConfig(api_key="test-key"), agent=AgentConfig(),
                  tools=ToolsConfig(mcp_config_path=str(path)))


def server_script(tmp_path):
    script = tmp_path / "fixture-mcp.py"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json\n"
        "import sys\n"
        "if sys.argv[1:4] == ['call', 'check_permissions', '{\"prompt\":false}']:\n"
        "    print(json.dumps({'accessibility': True, 'screen_recording': True}))\n"
        "    raise SystemExit(0)\n"
        "if len(sys.argv) > 1 and sys.argv[1] == 'status':\n"
        "    print('running')\n"
        "    raise SystemExit(0)\n"
        "from mcp.server.fastmcp import FastMCP\n"
        "server = FastMCP('terminal-test')\n"
        "@server.tool()\n"
        "def echo(text: str) -> str:\n"
        "    return 'verified:' + text\n"
        "server.run(transport='stdio')\n"
    )
    script.chmod(0o700)
    return script


@pytest.mark.asyncio
async def test_real_stdio_mcp_add_call_disable_enable_reconnect_remove(tmp_path):
    config = config_for(tmp_path / "mcp.json")
    script = server_script(tmp_path)
    result = await manage_mcp(config, "add", name="fixture", server_config={"command": sys.executable, "args": [str(script)]})
    assert result["success"], result
    assert result["server"]["state"] == "connected"
    tools = loader.get_mcp_tools_for_server("fixture")
    assert len(tools) == 1
    answer = await tools[0].execute(text="actual-transport")
    assert answer.success and "verified:actual-transport" in answer.content
    result = await manage_mcp(config, "disable", name="fixture")
    assert result["success"] and result["server"]["state"] == "disabled"
    assert loader.get_mcp_tools_for_server("fixture") == []
    assert (await manage_mcp(config, "enable", name="fixture"))["success"]
    assert (await manage_mcp(config, "reconnect", name="fixture"))["success"]
    assert (await manage_mcp(config, "remove", name="fixture"))["success"]
    assert loader.get_mcp_tools_for_server("fixture") == []
    assert json.loads(Path(config.tools.mcp_config_path).read_text())["mcpServers"] == {}


@pytest.mark.asyncio
async def test_eager_registry_sync_preserves_local_tools_and_deferred_does_not_expand_schemas(tmp_path):
    config = config_for(tmp_path / "mcp.json")
    local = SimpleNamespace(name="local")
    session = SimpleNamespace(turn_active=False, run_handle=SimpleNamespace(is_active=False), plugin_session=None,
                              agent=SimpleNamespace(tools={"local": local}), mcp_fallback_tools={})
    script = server_script(tmp_path)
    config.tools.mcp.deferred_loading_enabled = False
    result = await manage_mcp(config, "add", name="fixture", server_config={"command": sys.executable, "args": [str(script)]}, session=session)
    assert result["success"] and len(session.agent.tools) == 2
    await manage_mcp(config, "disable", name="fixture", session=session)
    assert session.agent.tools == {"local": local}
    config.tools.mcp.deferred_loading_enabled = True
    await manage_mcp(config, "enable", name="fixture", session=session)
    assert session.agent.tools == {"local": local}
    assert len(loader.get_mcp_tools_for_server("fixture")) == 1


@pytest.mark.asyncio
async def test_invalid_add_and_protected_owner_leave_configuration_unchanged(tmp_path, monkeypatch):
    path = tmp_path / "user.json"
    path.write_text('{"mcpServers": {}}')
    protected = tmp_path / "system.json"
    protected.write_text(json.dumps({"mcpServers": {"managed": {"command": "system-server", "disabled": True}}}))
    monkeypatch.setenv("BOX_AGENT_SYSTEM_MCP_CONFIG_PATH", str(protected))
    config = config_for(path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="managed by its host"):
        await manage_mcp(config, "remove", name="managed")
    with pytest.raises(ValueError, match="one executable"):
        await manage_mcp(config, "add", name="invalid", server_config={"command": "a", "url": "https://example.org"})
    assert path.read_bytes() == before


def test_mcp_status_redacts_url_headers_and_env_credentials(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps({"mcpServers": {"remote": {"url": "https://user:secret@example.org/mcp?token=url-secret",
        "headers": {"Authorization": "Bearer header-secret"}, "env": {"KEY": "env-secret"}}}}))
    loader._record_status("remote", "failed", error="Failed https://user:secret@example.org/mcp?token=url-secret Bearer header-secret env-secret")
    serialized = json.dumps(mcp_status(config_for(path)))
    assert "user:secret" not in serialized and "url-secret" not in serialized
    assert "header-secret" not in serialized and "env-secret" not in serialized


@pytest.mark.asyncio
async def test_missing_cua_driver_reports_unavailable_without_claiming_enablement(tmp_path, monkeypatch):
    from box_agent.plugins.cua import driver, pinned_release, ready_tool
    monkeypatch.setattr(driver, "installed_driver", lambda: None)
    monkeypatch.setattr(ready_tool, "installed_driver", lambda: None)
    monkeypatch.setattr(pinned_release, "installed_pinned_driver", lambda: None)
    config = config_for(tmp_path / "mcp.json")
    result = await computer_use(config, "enable")
    assert not result["success"] and not result["available"]
    assert result["state"] == "unavailable" and "CuaDriver" in result["reason"]


@pytest.mark.asyncio
@pytest.mark.skipif(os.name == "nt", reason="POSIX executable fixture uses a shebang")
async def test_cua_external_driver_uses_verified_readiness_and_real_mcp(tmp_path):
    config = config_for(tmp_path / "mcp.json")
    script = server_script(tmp_path)
    config.plugins["cua"] = {"tool_interface": "driver", "runtime": {
        "enabled": False, "mode": "external", "driver_path": str(script), "endpoint": str(tmp_path / "fixture.sock"),
    }}
    result = await computer_use(config, "enable")
    assert result["success"] and result["available"], result
    assert result["verification"] == "last_probe"
    assert result["os_permissions"] == ("verified" if sys.platform == "darwin" else "not_checked")
    tool = loader.get_mcp_tools_for_server("computer-use")[0]
    assert (await tool.execute(text="desktop-contract")).success
    assert (await computer_use(config, "disable"))["state"] == "disabled"
    assert loader.get_mcp_tools_for_server("computer-use") == []
    assert (await computer_use(config, "enable"))["available"]


@pytest.mark.asyncio
async def test_mcp_mutations_are_rejected_during_a_turn(tmp_path):
    session = SimpleNamespace(turn_active=True, run_handle=SimpleNamespace(is_active=True))
    with pytest.raises(ValueError, match="current turn"):
        await manage_mcp(config_for(tmp_path / "mcp.json"), "add", name="test", server_config={"command": "fixture"}, session=session)
