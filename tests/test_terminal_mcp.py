import asyncio
import json
import os
import sys
import textwrap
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


def server_script(tmp_path, *, permissions=True):
    script = tmp_path / "fixture-mcp.py"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json\n"
        "import sys\n"
        "if sys.argv[1:4] == ['call', 'check_permissions', '{\"prompt\":false}']:\n"
        f"    print(json.dumps({{'accessibility': {permissions!r}, 'screen_recording': {permissions!r}}}))\n"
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
@pytest.mark.parametrize("version", [1, 2])
async def test_managed_mcp_commands_keep_profile_visibility_and_current_tool_objects(tmp_path, monkeypatch, version):
    from box_agent.agent_profiles import AgentProfile, BUILTIN_PROFILES, apply_agent_profile
    from box_agent.agent_session import AgentSession
    from box_agent.schema import Message
    from box_agent.session_context import HostBindings, SessionOptions
    from box_agent.tools.engine.preparation import prepare_tools

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    config = config_for(tmp_path / "mcp.json")
    config.agent.enable_memory = config.agent.enable_memory_extraction = False
    config.agent.tool_interface_version = version
    config.tools.enable_skills = config.tools.mcp.deferred_loading_enabled = False
    session = await AgentSession.open(
        config=config, host=HostBindings(llm_client=object(), tools=[], system_prompt="Original Box-Agent identity"),
        options=SessionOptions(profile="cli", workspace_dir=tmp_path),
    )
    agent = session.agent
    restricted = AgentProfile("local-only", tools=(), mcp_servers=())

    def prepared():
        return prepare_tools(agent.tools.values(), tool_exposure=agent.mcp_tool_exposure)

    async def assert_available(tool):
        assert agent.tools[tool.name] is tool
        prepared()
        if version == 2:
            result = await agent.tools["tool_search"].execute(tool_names=[tool.name])
            payload = json.loads(result.content)
            assert payload["matched_count"] == 1
            agent.mcp_tool_exposure.record_search_result("discover", result.content)
            agent.mcp_tool_exposure.acknowledge_search_results([
                Message(role="tool", name="tool_search", tool_call_id="discover", content=result.content),
            ])
        targets = prepared()
        assert {**targets.targets, **targets.routed_targets}[tool.name] is tool
        result = await tool.execute(text="managed-terminal")
        assert result.success and "verified:managed-terminal" in result.content

    try:
        await apply_agent_profile(session, BUILTIN_PROFILES["hybrid"])
        prepared()
        result = await manage_mcp(config, "add", name="fixture", session=session,
            server_config={"command": sys.executable, "args": [str(server_script(tmp_path))]})
        assert result["success"], result
        original, = loader.get_mcp_tools_for_server("fixture")
        await assert_available(original)

        await apply_agent_profile(session, restricted)
        assert original.name not in agent.tools
        assert (await manage_mcp(config, "reconnect", name="fixture", session=session))["success"]
        replacement, = loader.get_mcp_tools_for_server("fixture")
        assert replacement is not original and replacement.name not in agent.tools
        assert not agent.mcp_tool_exposure.is_model_tool_allowed(replacement)
        await apply_agent_profile(session, BUILTIN_PROFILES["codex"])
        await assert_available(replacement)

        assert (await manage_mcp(config, "disable", name="fixture", session=session))["success"]
        await apply_agent_profile(session, BUILTIN_PROFILES["original"])
        assert replacement.name not in agent.tools
        assert (await manage_mcp(config, "enable", name="fixture", session=session))["success"]
        enabled, = loader.get_mcp_tools_for_server("fixture")
        assert enabled is not replacement
        await assert_available(enabled)
        await apply_agent_profile(session, restricted)
        assert (await manage_mcp(config, "remove", name="fixture", session=session))["success"]
        await apply_agent_profile(session, BUILTIN_PROFILES["hybrid"])
        assert enabled.name not in agent.tools
        targets = prepared()
        assert enabled.name not in targets.targets and enabled.name not in targets.routed_targets
        if version == 2:
            payload = json.loads((await agent.tools["tool_search"].execute(tool_names=[enabled.name])).content)
            assert payload["matched_count"] == 0
    finally:
        await session.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("deferred", [False, True])
async def test_native_app_controls_revoke_and_restore_prepared_tools_with_agent_scope(tmp_path, monkeypatch, version, deferred):
    from unittest.mock import AsyncMock

    from box_agent import terminal_mcp
    from box_agent.agent_profiles import AgentProfile, BUILTIN_PROFILES, apply_agent_profile
    from box_agent.agent_session import AgentSession
    from box_agent.plugins.cua import tools as cua_tools
    from box_agent.plugins.cua.ready_tool import create_cua_service
    from box_agent.schema import Message
    from box_agent.session_context import HostBindings, SessionOptions
    from box_agent.tools.engine.preparation import prepare_tools
    from tests.test_cua_adapter_port import FakeDriver

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    monkeypatch.setattr(terminal_mcp, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(cua_tools, "sys", SimpleNamespace(platform="darwin"))
    driver = FakeDriver()
    monkeypatch.setattr("box_agent._vendor.mac_cua.cua_adapter.cua_adapter.McpClient", lambda *args, **kwargs: driver)
    monkeypatch.setattr("box_agent.mcp_servers.cua_adapter.native_focused_window_id", lambda pid: None)
    config = config_for(tmp_path / "mcp.json")
    config.agent.enable_memory = config.agent.enable_memory_extraction = False
    config.agent.tool_interface_version = version
    config.tools.enable_skills = False
    config.tools.mcp.deferred_loading_enabled = deferred
    config.plugins["cua"] = {"tool_interface": "app", "runtime": {
        "enabled": False, "mode": "external", "driver_path": sys.executable,
        "endpoint": str(tmp_path / "fixture.sock"),
    }}
    service = loader.register_cua_service(create_cua_service(config), str(tmp_path / "mcp.json"))
    service.adapter.ready = AsyncMock(return_value=True)
    session = await AgentSession.open(
        config=config, host=HostBindings(llm_client=object(), tools=[], system_prompt="Original Box-Agent identity"),
        options=SessionOptions(profile="cli", workspace_dir=tmp_path),
    )
    agent = session.agent
    restricted = AgentProfile("local-only", mcp_servers=())

    def prepared():
        return prepare_tools(agent.tools.values(), tool_exposure=agent.mcp_tool_exposure)

    try:
        await apply_agent_profile(session, restricted)
        prepared()
        result = await computer_use(config, "enable", session=session)
        assert result["success"] and result["available"], result
        native_tools = [tool for tool in session.plugin_session.resources.tools
                        if isinstance(tool, cua_tools.NativeCuaTool)]
        assert native_tools and not any(tool.name in agent.tools for tool in native_tools)
        assert not driver.calls
        tool = next(tool for tool in native_tools if "get_app" in tool.aliases)

        async def assert_exposed():
            prepared()
            result = await agent.tools["tool_search"].execute(tool_names=[tool.name])
            payload = json.loads(result.content)
            assert payload["local_matched_count"] == 1
            if version == 2:
                agent.mcp_tool_exposure.record_search_result("desktop-discovery", result.content)
                agent.mcp_tool_exposure.acknowledge_search_results([
                    Message(role="tool", name="tool_search", tool_call_id="desktop-discovery", content=result.content),
                ])
            targets = prepared()
            assert {**targets.targets, **targets.routed_targets}[tool.name] is tool

        await apply_agent_profile(session, BUILTIN_PROFILES["hybrid"])
        await assert_exposed()
        assert (await tool.invoke({"app": "TextEdit"})).success
        assert driver.calls
        await apply_agent_profile(session, restricted)
        assert (await computer_use(config, "disable", session=session))["success"]
        await apply_agent_profile(session, BUILTIN_PROFILES["codex"])
        assert not any(item.name in agent.tools for item in native_tools)
        targets = prepared()
        assert tool.name not in targets.targets and tool.name not in targets.routed_targets
        calls = list(driver.calls)
        rejected = await tool.invoke({"app": "TextEdit"})
        assert not rejected.success and "disabled" in rejected.error
        assert driver.calls == calls

        assert (await computer_use(config, "enable", session=session))["success"]
        await assert_exposed()
        assert (await tool.invoke({"app": "TextEdit"})).success
        assert [item for item in session.plugin_session.resources.tools
                if isinstance(item, cua_tools.NativeCuaTool)] == native_tools
    finally:
        await session.aclose()
    assert driver.closed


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


@pytest.mark.parametrize("queued", [False, True], ids=["input-already-preparing", "input-starts-while-command-waits"])
async def test_user_mcp_mutation_waits_for_input_preparation(tmp_path, monkeypatch, queued):
    from box_agent import terminal_mcp
    from box_agent.agent_session import AgentSession
    from box_agent.session_context import HostBindings, SessionOptions
    from box_agent.session_control import SessionConfigurationBusyError
    from tests.test_command_entrypoints import Model

    home, work = tmp_path / "home", tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    path = home / "config" / "mcp.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"mcpServers": {"fixture": {"command": "fixture"}}}', encoding="utf-8")
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(enable_memory=False),
        tools=ToolsConfig(enable_mcp=False, enable_skills=False, mcp_config_path=str(path)))
    session = await AgentSession.open(config=config,
        options=SessionOptions(profile="cli", workspace_dir=work),
        host=HostBindings(llm_client=Model(), tools=[], system_prompt="Fixed policy."))
    entered, release = asyncio.Event(), asyncio.Event()
    require = session.agent.command_hooks.require

    async def hold_prompt(event, payload, **kwargs):
        if event == "UserPromptSubmit":
            entered.set()
            await release.wait()
        return await require(event, payload, **kwargs)

    monkeypatch.setattr(session.agent.command_hooks, "require", hold_prompt)
    lock = asyncio.Lock()
    monkeypatch.setattr(terminal_mcp, "_management_lock", lock)
    before = path.read_bytes()
    mutation = None
    preparing = None
    try:
        if queued:
            await lock.acquire()
            mutation = asyncio.create_task(manage_mcp(config, "remove", name="fixture", session=session))
            await asyncio.sleep(0)
        preparing = asyncio.create_task(session.add_user_input("Ordinary input waiting at its hook"))
        await asyncio.wait_for(entered.wait(), 3)
        assert session._preparing_input and not session.turn_active and not session.run_handle.is_active
        if queued:
            lock.release()
        else:
            mutation = asyncio.create_task(manage_mcp(config, "remove", name="fixture", session=session))
        with pytest.raises(SessionConfigurationBusyError) as caught:
            await asyncio.wait_for(mutation, 3)
        assert caught.value.code == "SESSION_BUSY" and path.read_bytes() == before
        assert (await manage_mcp(config, "list", session=session))["success"]
        assert (await manage_mcp(config, "status", session=session))["success"]
        assert (await manage_mcp(config, "get", name="fixture", session=session))["name"] == "fixture"
        release.set()
        await preparing
        assert (await manage_mcp(config, "remove", name="fixture", session=session))["success"]
        assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"] == {}
    finally:
        release.set()
        if lock.locked():
            lock.release()
        tasks = [task for task in (preparing, mutation) if task is not None]
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await session.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["enable", "start", "probe"])
@pytest.mark.parametrize("registered", [False, True])
async def test_host_disabled_cua_never_enables_or_contacts_driver(tmp_path, monkeypatch, action, registered):
    from box_agent.plugins.cua import driver
    from box_agent.plugins.cua.ready_tool import create_cua_service
    from box_agent.plugins.cua.runtime.connection import HOST_RUNTIME_ENV

    path = tmp_path / "mcp.json"
    path.write_text('{"mcpServers": {}, "preserved": true}')
    config_path = tmp_path / "config.yaml"
    config_path.write_text("plugins:\n  cua:\n    runtime:\n      enabled: false\n")
    script = server_script(tmp_path)
    monkeypatch.setenv(HOST_RUNTIME_ENV, json.dumps({
        "enabled": False, "mode": "external", "driver_path": str(script),
        "endpoint": str(tmp_path / "host.sock"),
    }))
    config = config_for(path)
    config.plugins["cua"] = {"tool_interface": "driver"}
    if registered:
        loader.register_cua_service(create_cua_service(config), str(path))
    before = (path.read_bytes(), config_path.read_bytes())

    async def unexpected_contact(*args, **kwargs):
        pytest.fail("A host-disabled computer-use command contacted the driver or MCP transport")

    monkeypatch.setattr(driver, "command", unexpected_contact)
    monkeypatch.setattr(loader, "load_mcp_tools_async", unexpected_contact)
    result = await computer_use(config, action, config_path=config_path)
    assert not result["success"] and not result["available"] and not result["enabled"]
    assert result["state"] == "disabled" and result["host_allowed"] is False
    assert "host" in result["reason"]
    assert loader._cua_service.config.enabled is False
    assert loader._cua_service.settings.runtime.enabled is False
    assert loader._cua_service.manager.config.enabled is False
    assert loader.get_mcp_tools_for_server("computer-use") == []
    assert (path.read_bytes(), config_path.read_bytes()) == before


@pytest.mark.asyncio
@pytest.mark.skipif(os.name == "nt", reason="POSIX executable fixture uses a shebang")
@pytest.mark.parametrize("permissions", [True, False])
async def test_darwin_driver_fixture_preserves_native_permission_decision(tmp_path, monkeypatch, permissions):
    from box_agent.plugins.cua import driver

    monkeypatch.setattr(driver, "sys", SimpleNamespace(platform="darwin"))
    config = config_for(tmp_path / "mcp.json")
    script = server_script(tmp_path, permissions=permissions)
    config.plugins["cua"] = {"tool_interface": "driver", "runtime": {
        "enabled": True, "mode": "external", "driver_path": str(script),
        "endpoint": str(tmp_path / "fixture.sock"),
    }}
    result = await computer_use(config, "enable")
    assert result["success"] is permissions and result["available"] is permissions
    if permissions:
        tool = loader.get_mcp_tools_for_server("computer-use")[0]
        assert (await tool.execute(text="permission-contract")).success
    else:
        assert "Accessibility and Screen Recording" in result["reason"]
        assert result["os_permissions"] != "verified"
        assert loader.get_mcp_tools_for_server("computer-use") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("first_action", ["mcp", "cua"])
async def test_two_terminal_processes_retain_both_mcp_and_cua_config_edits(tmp_path, first_action):
    profile = tmp_path / "profile"
    path = profile / "config" / "mcp.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"mcpServers": {}, "preserved": {"value": 17}}')
    script = tmp_path / "writers.py"
    script.write_text(textwrap.dedent('''
        import asyncio
        import json
        from pathlib import Path
        import sys
        import time
        from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
        from box_agent import terminal_mcp

        root, name, action = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
        path = root / "profile/config/mcp.json"
        original_write = terminal_mcp._write_private
        def delayed_first_write(target, contents):
            if name == "first" and target == path:
                (root / "first-in-write").touch()
                deadline = time.monotonic() + 8
                while not (root / "second-started").exists():
                    if time.monotonic() > deadline:
                        raise TimeoutError("second terminal did not start")
                    time.sleep(.01)
                deadline = time.monotonic() + .5
                while not (root / "second-complete").exists() and time.monotonic() < deadline:
                    time.sleep(.01)
            original_write(target, contents)
        terminal_mcp._write_private = delayed_first_write
        config = Config(llm=LLMConfig(api_key="fixture-key"), agent=AgentConfig(),
                        tools=ToolsConfig(enable_mcp=action == "cua", mcp_config_path=str(path)))
        async def no_transport(*args, **kwargs):
            return {"success": True}
        terminal_mcp._ensure_loaded = no_transport
        terminal_mcp.loader.reconcile_mcp_sources = no_transport
        async def execute():
            if name == "second":
                (root / "second-started").touch()
            if action == "cua":
                result = await terminal_mcp.computer_use(config, "disable")
            else:
                result = await terminal_mcp.manage_mcp(config, "add", name=name,
                    server_config={"command": "fixture-" + name})
            if name == "second":
                (root / "second-complete").touch()
            await terminal_mcp.loader.cleanup_mcp_connections()
            print(json.dumps({"name": name, "success": result["success"]}))
        asyncio.run(execute())
    '''))
    env = {**os.environ, "BOX_AGENT_HOME": str(profile),
           "HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "home"),
           "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    first = await asyncio.create_subprocess_exec(
        sys.executable, str(script), str(tmp_path), "first", first_action,
        env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    second = None
    try:
        deadline = asyncio.get_running_loop().time() + 10
        while not (tmp_path / "first-in-write").exists():
            if asyncio.get_running_loop().time() > deadline:
                pytest.fail("first terminal did not reach its actual persisted write")
            await asyncio.sleep(.01)
        second = await asyncio.create_subprocess_exec(
            sys.executable, str(script), str(tmp_path), "second", "mcp",
            env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        outputs = await asyncio.wait_for(asyncio.gather(first.communicate(), second.communicate()), 15)
        for process, (stdout, stderr) in zip((first, second), outputs):
            assert process.returncode == 0, stderr.decode()
            assert json.loads(stdout)["success"]
        stored = json.loads(path.read_text())
        assert stored["preserved"] == {"value": 17}
        assert stored["mcpServers"]["second"]["command"] == "fixture-second"
        if first_action == "cua":
            assert stored["mcpServers"]["computer-use"]["disabled"] is True
        else:
            assert stored["mcpServers"]["first"]["command"] == "fixture-first"
    finally:
        for process in (first, second):
            if process is not None and process.returncode is None:
                process.kill()
                await process.communicate()
