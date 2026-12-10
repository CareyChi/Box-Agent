from contextlib import closing
import json
import sys

import pytest

from box_agent.agent import Agent
from box_agent.agent_profiles import (
    AgentProfile, AgentRegistry, BUILTIN_PROFILES, apply_agent_profile, build_profile_suffix,
    assert_profile_skill_allowed, profile_run_options, set_execution_profile, set_permission_mode,
    sync_profile_mcp_tools, sync_profile_native_tools,
    restore_current_policy, validate_permission_mode,
)
from box_agent.agent_session import AgentSession
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.tools.base import Tool, ToolResult
from box_agent.tools.file_tools import WriteTool


class NamedTool(Tool):
    description = "fixture"
    parameters = {"type": "object", "properties": {}}

    def __init__(self, name):
        self._name = name

    @property
    def name(self):
        return self._name

    async def execute(self, **kwargs):
        return ToolResult(success=True, content="fixture")


def session_at(tmp_path, *, tools=(), log=None, builtins=False):
    agent = Agent(object(), "Original Box-Agent identity", list(tools), workspace_dir=str(tmp_path),
                  session_log=log, enable_builtin_tools=builtins)
    return AgentSession(agent, config=Config(llm=LLMConfig(api_key="test"), agent=AgentConfig(), tools=ToolsConfig()))


def test_builtins_keep_identity_separate_from_working_style(tmp_path):
    registry = AgentRegistry(tmp_path, home=tmp_path / "home")
    assert [profile.name for profile in registry.list()] == ["original", "clawcode", "codex", "hybrid"]
    assert build_profile_suffix(registry.get("original")) == ""
    assert all("You are" not in build_profile_suffix(profile) for profile in registry.list())


def test_claudecode_alias_resolves_and_saves_one_canonical_agent(tmp_path):
    from box_agent.cli_settings import load_settings, save_settings

    registry = AgentRegistry(tmp_path, home=tmp_path / "home")
    assert registry.get("claudecode") == registry.get("clawcode")
    path = save_settings({"agent": "claudecode"}, workspace=tmp_path, home=tmp_path / "home")
    assert json.loads(path.read_text())["agent"] == "clawcode"
    assert load_settings(tmp_path, home=tmp_path / "home").agent == "clawcode"
    assert AgentProfile("claudecode").name == "clawcode"
    with pytest.raises(ValueError, match="Built-in"):
        registry.save(AgentProfile("claudecode", instructions="override"))


def test_markdown_inheritance_import_export_and_flattened_save(tmp_path):
    registry = AgentRegistry(tmp_path, home=tmp_path / "home")
    incoming = tmp_path / "reviewer.md"
    incoming.write_text("---\nname: reviewer\nextends: hybrid\ntools: [read]\n---\nPreserve evidence.\n")
    profile = registry.import_file(incoming)
    assert profile.instructions.endswith("Preserve evidence.")
    assert profile.instructions.startswith(BUILTIN_PROFILES["hybrid"].instructions)
    assert profile.tools == ("read",)
    registry.save(profile)
    assert registry.get("reviewer").instructions == profile.instructions
    exported = registry.export("reviewer", tmp_path / "export.json")
    assert "extends" not in json.loads(exported.read_text())
    assert "source" not in json.loads(exported.read_text())


def test_inheritance_cycle_is_explicit_and_project_cannot_elevate(tmp_path):
    registry = AgentRegistry(tmp_path, home=tmp_path / "home")
    directory = tmp_path / "home" / "agents"
    directory.mkdir(parents=True)
    (directory / "a.json").write_text('{"name":"a","extends":"b"}')
    (directory / "b.json").write_text('{"name":"b","extends":"a"}')
    with pytest.raises(ValueError, match="a -> b -> a"):
        registry.get("a")
    (directory / "a.json").unlink()
    (directory / "b.json").unlink()
    registry.save(AgentProfile("power", permission_mode="full"))
    project = tmp_path / ".box-agent" / "agents"
    project.mkdir(parents=True)
    (project / "inherited.json").write_text('{"name":"inherited","extends":"power"}')
    with pytest.raises(ValueError, match="Project agents"):
        registry.get("inherited")


def test_builtin_replacement_and_duplicate_names_are_rejected(tmp_path):
    registry = AgentRegistry(tmp_path, home=tmp_path / "home")
    with pytest.raises(ValueError, match="Built-in"):
        registry.save(AgentProfile("original", instructions="Replace identity"))
    directory = tmp_path / "home" / "agents"
    directory.mkdir(parents=True)
    for extension in ("json", "yaml"):
        (directory / f"same.{extension}").write_text('{"name":"same"}')
    with pytest.raises(ValueError, match="Multiple user"):
        registry.list()


async def test_switch_profiles_keeps_original_system_and_restores_tool_set(tmp_path):
    read, write = NamedTool("read"), NamedTool("write")
    with closing(SessionLog.create(tmp_path / "logs", session_id="profiles", cwd=tmp_path)) as log:
        session = session_at(tmp_path, tools=[read, write], log=log)
        system = session.agent.messages[0]
        original_content = system.content
        await apply_agent_profile(session, BUILTIN_PROFILES["original"])
        assert session.agent.messages == [system]
        profile = AgentProfile("reader", instructions="Read and explain.", tools=("read",), mcp_servers=())
        await apply_agent_profile(session, profile)
        assert set(session.agent.tools) == {"read"}
        assert session.agent.messages[0] is system
        assert session.agent.messages[-1].source == "runtime"
        assert SessionService.metadata(log)["agent"] == "reader"
        await apply_agent_profile(session, BUILTIN_PROFILES["original"])
        assert set(session.agent.tools) == {"read", "write"}
        assert "original working" in session.agent.messages[-1].content
        assert session.agent.messages[0].content == original_content


async def test_resume_same_profile_does_not_append_duplicate_instruction(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="resume", cwd=tmp_path)) as log:
        session = session_at(tmp_path, log=log)
        await apply_agent_profile(session, BUILTIN_PROFILES["hybrid"])
        before = [message.model_dump() for message in session.agent.messages]
        restored = session_at(tmp_path, log=log)
        restored.agent.restore_session_projection(log.replay())
        await apply_agent_profile(restored, BUILTIN_PROFILES["hybrid"])
        assert [message.model_dump() for message in restored.agent.messages] == before


async def test_restore_saved_execution_setting_above_agent_default(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="execution", cwd=tmp_path)) as log:
        session = session_at(tmp_path, log=log)
        await apply_agent_profile(session, BUILTIN_PROFILES["hybrid"])
        set_execution_profile(session, "fast")
        before = [message.model_dump() for message in session.agent.messages]
        restored = session_at(tmp_path, log=log)
        restored.agent.restore_session_projection(log.replay())
        await apply_agent_profile(restored, BUILTIN_PROFILES["hybrid"], apply_execution=False)
        set_execution_profile(restored, SessionService.metadata(log)["execution_profile"])
        assert restored.execution_profile == "fast"
        assert [message.model_dump() for message in restored.agent.messages] == before


async def test_run_hook_reinstalls_mcp_restrictions_after_native_binding(tmp_path):
    session = session_at(tmp_path, tools=[NamedTool("read")], builtins=True)
    await apply_agent_profile(session, AgentProfile("local", tools=("read",), mcp_servers=()))
    manager = session.agent.mcp_tool_exposure
    manager.model_tool_filter = lambda tool: True
    options = profile_run_options(session, session.agent.default_run_options())
    await options.hooks[-1].on_agent_start()
    remote = NamedTool("remote")
    remote.mcp_tool_id = "mcp:remote/action"
    remote.server_name = "remote"
    assert not manager.is_model_tool_allowed(remote)
    assert manager.is_model_tool_allowed(session.agent.tools["read"])


async def test_full_default_permissions_change_actual_file_access(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    writer = WriteTool(str(workspace), allow_full_access=False)
    session = session_at(workspace, tools=[writer])
    target = tmp_path / "outside.txt"
    await set_permission_mode(session, "full_access")
    result = await writer.execute(path=str(target), content="full access")
    assert result.success and target.read_text() == "full access"
    await set_permission_mode(session, "default")
    result = await writer.execute(path=str(target), content="blocked")
    assert not result.success and target.read_text() == "full access"
    assert not session.agent._input_allow_full_access


async def test_active_turn_rejects_profile_and_permission_changes(tmp_path):
    session = session_at(tmp_path)
    session.turn_active = True
    with pytest.raises(RuntimeError, match="active turn"):
        await apply_agent_profile(session, BUILTIN_PROFILES["hybrid"])
    with pytest.raises(RuntimeError, match="active turn"):
        await set_permission_mode(session, "full")


async def test_skill_allowlist_controls_catalog_reading_and_explicit_selection(tmp_path):
    from box_agent.tools.skill_catalog_tool import ListSkillsTool
    from box_agent.tools.skill_loader import SkillLoader, SkillSelector
    from box_agent.tools.skill_tool import GetSkillTool

    for name in ("allowed", "restricted"):
        directory = tmp_path / "skills" / name
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Inspect source files\n---\n{name} method body")
    loader = SkillLoader(str(tmp_path / "skills"))
    loader.discover_skills()
    reader, catalog = GetSkillTool(loader), ListSkillsTool(loader)
    session = session_at(tmp_path, tools=[reader, catalog])
    session.skill_selector = SkillSelector(loader)
    await apply_agent_profile(session, AgentProfile("limited", skills=("allowed",)))
    assert (await reader.execute(skill_name="allowed")).success
    assert not (await reader.execute(skill_name="restricted")).success
    result = await catalog.execute()
    assert "restricted" not in result.content
    assert "restricted" not in session.skill_selector.render_catalog("source", refresh=False)
    with pytest.raises(ValueError, match="not allowed"):
        assert_profile_skill_allowed(session, "restricted")
    await apply_agent_profile(session, BUILTIN_PROFILES["original"])
    assert (await reader.execute(skill_name="restricted")).success


async def test_permission_switch_does_not_elevate_another_sessions_shared_config(tmp_path):
    session = session_at(tmp_path)
    session.config.tools.allow_full_access = False
    previous_config = session.config
    another = session_at(tmp_path)
    another.config = previous_config
    await set_permission_mode(session, "full")
    assert session.config.tools.allow_full_access is True
    assert another.config.tools.allow_full_access is False


async def test_stable_tool_schema_cannot_keep_a_tool_after_profile_restriction(tmp_path):
    from box_agent.tools.engine.preparation import prepare_tools

    session = session_at(tmp_path, tools=[NamedTool("read"), NamedTool("unrestricted_action")], builtins=True)
    session.agent.mcp_tool_exposure.stable_prefix = True
    before = prepare_tools(session.agent.tools.values(), tool_exposure=session.agent.mcp_tool_exposure)
    assert "unrestricted_action" in before.targets
    await apply_agent_profile(session, AgentProfile("reader", tools=("read",)))
    after = prepare_tools(session.agent.tools.values(), tool_exposure=session.agent.mcp_tool_exposure)
    assert "unrestricted_action" not in after.targets


async def test_execution_switch_blocks_optional_research_and_preserves_existing_restrictions(tmp_path):
    from box_agent.tools.skill_catalog_tool import ListSkillsTool
    from box_agent.tools.skill_loader import SkillLoader, SkillSelector
    from box_agent.tools.skill_tool import GetSkillTool

    for name in ("research-synthesis", "preblocked"):
        directory = tmp_path / "skills" / name
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Source research\n---\n{name} method")
    loader = SkillLoader(str(tmp_path / "skills"))
    loader.discover_skills()
    reader = GetSkillTool(loader, blocked_skill_names={"preblocked"})
    catalog = ListSkillsTool(loader, blocked_skill_names={"preblocked"})
    session = session_at(tmp_path, tools=[reader, catalog])
    session.skill_selector = SkillSelector(loader, blocked_skill_names={"preblocked"})
    await apply_agent_profile(session, BUILTIN_PROFILES["original"])
    set_execution_profile(session, "fast")
    assert not (await reader.execute(skill_name="research-synthesis")).success
    assert "research-synthesis" not in session.skill_selector.render_catalog("research", refresh=False)
    set_execution_profile(session, "standard")
    assert (await reader.execute(skill_name="research-synthesis")).success
    assert not (await reader.execute(skill_name="preblocked")).success
    set_execution_profile(session, "deep")
    assert session.agent.messages[-1].name == "execution_profile"
    assert "failure cases" in session.agent.messages[-1].content


@pytest.mark.parametrize("version", [1, 2])
async def test_live_mcp_registry_survives_profile_switch_reconnect_and_removal(tmp_path, monkeypatch, version):
    from box_agent.terminal_mcp import manage_mcp
    from box_agent.tools import mcp_loader as loader
    from box_agent.tools.engine.preparation import prepare_tools
    from tests.test_terminal_mcp import server_script

    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    for key in ("BOX_AGENT_USER_MCP_CONFIG_PATH", "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH",
                "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH", "BOX_AGENT_CUA_RUNTIME_CONFIG"):
        monkeypatch.delenv(key, raising=False)
    await loader.cleanup_mcp_connections()
    monkeypatch.setattr(loader, "_mcp_config_path", None)
    config = Config(llm=LLMConfig(api_key="offline-fixture"), agent=AgentConfig(),
                    tools=ToolsConfig(mcp_config_path=str(tmp_path / "mcp.json")))
    config.tools.mcp.deferred_loading_enabled = False
    agent = Agent(object(), "Original Box-Agent", [], workspace_dir=str(tmp_path),
                  deferred_mcp_loading_enabled=False, tool_interface_version=version)
    session = AgentSession(agent, config=config)

    async def assert_available(tool):
        assert agent.tools[tool.name] is tool
        prepared = prepare_tools(agent.tools.values(), tool_exposure=agent.mcp_tool_exposure)
        if version == 1:
            assert prepared.targets[tool.name] is tool
        else:
            payload = json.loads((await agent.tools["tool_search"].execute(tool_names=[tool.name])).content)
            assert payload["matched_count"] == 1
        result = await tool.execute(text="profile-registry")
        assert result.success and "verified:profile-registry" in result.content

    try:
        await apply_agent_profile(session, BUILTIN_PROFILES["hybrid"])
        result = await manage_mcp(config, "add", name="fixture", server_config={
            "command": sys.executable, "args": [str(server_script(tmp_path))],
        })
        assert result["success"], result
        original, = loader.get_mcp_tools_for_server("fixture")
        sync_profile_mcp_tools(session, loader.get_all_mcp_tools())
        await assert_available(original)
        await apply_agent_profile(session, BUILTIN_PROFILES["codex"])
        await assert_available(original)

        restricted = AgentProfile("local-only", tools=(), mcp_servers=())
        await apply_agent_profile(session, restricted)
        assert original.name not in agent.tools
        assert (await manage_mcp(config, "reconnect", name="fixture"))["success"]
        replacement, = loader.get_mcp_tools_for_server("fixture")
        assert replacement is not original
        sync_profile_mcp_tools(session, loader.get_all_mcp_tools())
        assert replacement.name not in agent.tools
        assert not agent.mcp_tool_exposure.is_model_tool_allowed(replacement)
        await apply_agent_profile(session, BUILTIN_PROFILES["hybrid"])
        await assert_available(replacement)

        await apply_agent_profile(session, restricted)
        assert (await manage_mcp(config, "disable", name="fixture"))["success"]
        sync_profile_mcp_tools(session, loader.get_all_mcp_tools())
        await apply_agent_profile(session, BUILTIN_PROFILES["codex"])
        assert replacement.name not in agent.tools
        assert (await manage_mcp(config, "enable", name="fixture"))["success"]
        enabled, = loader.get_mcp_tools_for_server("fixture")
        assert enabled is not replacement
        sync_profile_mcp_tools(session, loader.get_all_mcp_tools())
        await assert_available(enabled)
        assert (await manage_mcp(config, "remove", name="fixture"))["success"]
        sync_profile_mcp_tools(session, loader.get_all_mcp_tools())
        await apply_agent_profile(session, BUILTIN_PROFILES["original"])
        assert enabled.name not in agent.tools
        prepared = prepare_tools(agent.tools.values(), tool_exposure=agent.mcp_tool_exposure)
        assert enabled.name not in prepared.targets and enabled.name not in prepared.routed_targets
        if version == 2:
            payload = json.loads((await agent.tools["tool_search"].execute(tool_names=[enabled.name])).content)
            assert payload["matched_count"] == 0
    finally:
        await session.aclose()
        await loader.cleanup_mcp_connections()


async def test_mcp_refresh_keeps_native_fallback_hidden_until_profile_allows_it(tmp_path):
    local = NamedTool("shared")
    remote = NamedTool("shared")
    remote.mcp_tool_id = "mcp:fixture/shared"
    remote.server_name = "fixture"
    session = session_at(tmp_path, tools=[local])
    sync_profile_mcp_tools(session, [remote])
    assert session.agent.tools["shared"] is remote
    await apply_agent_profile(session, AgentProfile("restricted", tools=()))
    sync_profile_mcp_tools(session, [])
    assert "shared" not in session.agent.tools
    await apply_agent_profile(session, BUILTIN_PROFILES["original"])
    assert session.agent.tools["shared"] is local
    assert not session.mcp_fallback_tools


@pytest.mark.parametrize("version", [1, 2])
async def test_native_tool_refresh_obeys_profiles_and_clears_mcp_fallbacks(tmp_path, version):
    from box_agent.tools.engine.preparation import prepare_tools

    class DesktopTool(NamedTool):
        server_name = "computer-use"

    first, second = DesktopTool("desktop_action"), DesktopTool("desktop_action")
    agent = Agent(object(), "Original Box-Agent", [], workspace_dir=str(tmp_path),
                  tool_interface_version=version, deferred_mcp_loading_enabled=False)
    session = AgentSession(agent)

    def targets():
        return prepare_tools(agent.tools.values(), tool_exposure=agent.mcp_tool_exposure).targets

    assert first.name not in targets()
    sync_profile_native_tools(session, [first], managed_type=DesktopTool)
    assert targets()[first.name] is first
    sync_profile_native_tools(session, [], managed_type=DesktopTool)
    assert first.name not in targets()
    await apply_agent_profile(session, AgentProfile("local-only", mcp_servers=()))
    assert first.name not in targets()
    sync_profile_native_tools(session, [first], managed_type=DesktopTool)
    assert first.name not in session.agent.tools
    await apply_agent_profile(session, BUILTIN_PROFILES["hybrid"])
    assert session.agent.tools[first.name] is first
    assert targets()[first.name] is first
    await apply_agent_profile(session, AgentProfile("reader", tools=("read",)))
    sync_profile_native_tools(session, [second], managed_type=DesktopTool)
    assert second.name not in session.agent.tools
    await apply_agent_profile(session, BUILTIN_PROFILES["codex"])
    assert session.agent.tools[second.name] is second
    assert targets()[second.name] is second
    remote = NamedTool(second.name)
    remote.mcp_tool_id = "mcp:fixture/desktop_action"
    remote.server_name = "fixture"
    sync_profile_mcp_tools(session, [remote])
    assert session.mcp_fallback_tools[second.name] is second
    sync_profile_native_tools(session, [first], managed_type=DesktopTool)
    assert session.mcp_fallback_tools[first.name] is first
    sync_profile_native_tools(session, [], managed_type=DesktopTool)
    sync_profile_mcp_tools(session, [])
    await apply_agent_profile(session, BUILTIN_PROFILES["original"])
    assert second.name not in session.agent.tools and not session.mcp_fallback_tools
    assert second.name not in targets()
    sync_profile_native_tools(session, [second], managed_type=DesktopTool)
    assert session.agent.tools[second.name] is second
    assert targets()[second.name] is second


async def test_clear_restores_actual_policy_once_without_reapplying_settings(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="clear-policy", cwd=tmp_path)) as log:
        reader = NamedTool("read")
        session = session_at(tmp_path, tools=[reader], log=log)
        profile = AgentProfile("selected", instructions="CURRENT_POLICY_73", tools=("read",), execution_profile="deep")
        await apply_agent_profile(session, profile)
        set_execution_profile(session, "fast")
        await set_permission_mode(session, "full")
        system, model, config = session.agent.messages[0], session.agent.llm, session.config
        metadata, tools = SessionService.metadata(log), dict(session.agent.tools)
        session.agent.clear_history()
        assert await restore_current_policy(session) == ("agent_profile", "execution_profile")
        assert session.agent.messages[0] is system
        assert "CURRENT_POLICY_73" in session.agent.messages[1].content
        assert "targeted searches" in session.agent.messages[2].content
        assert "failure cases" not in session.agent.messages[2].content
        count = log.event_count
        assert await restore_current_policy(session) == ()
        await apply_agent_profile(session, profile)
        assert log.event_count == count
        assert session.agent.tools == tools and session.agent.tools["read"] is reader
        assert session.agent.llm is model and session.config is config and session.permission_mode == "full"
        assert SessionService.metadata(log) == metadata
        assert session.agent.messages[1:] == log.replay().messages


async def test_restoring_saved_policy_repairs_legacy_clear_and_keeps_snapshot(tmp_path):
    root = tmp_path / "logs"
    profile = AgentProfile("saved", instructions="SAVED_POLICY_47", execution_profile="deep")
    with closing(SessionLog.create(root, session_id="legacy-clear", cwd=tmp_path)) as log:
        session = session_at(tmp_path, log=log)
        await apply_agent_profile(session, profile)
        set_execution_profile(session, "fast")
        metadata = SessionService.metadata(log)
        session.agent.clear_history()
    with closing(SessionLog.open(root, session_id="legacy-clear", cwd=tmp_path)) as log:
        session = session_at(tmp_path, log=log)
        assert len(session.agent.messages) == 1
        await apply_agent_profile(session, AgentProfile(**metadata["agent_profile"]), apply_execution=False)
        set_execution_profile(session, metadata["execution_profile"])
        assert "SAVED_POLICY_47" in session.agent.messages[1].content
        assert "targeted searches" in session.agent.messages[2].content
        assert await restore_current_policy(session) == ()
        assert session.agent.messages[1:] == log.replay().messages


async def test_original_policy_cancellation_survives_clear_but_fresh_original_stays_unchanged(tmp_path):
    session = session_at(tmp_path)
    await apply_agent_profile(session, BUILTIN_PROFILES["original"])
    session.agent.clear_history()
    assert await restore_current_policy(session) == ()
    assert len(session.agent.messages) == 1
    await apply_agent_profile(session, AgentProfile("custom", instructions="Earlier method", execution_profile="deep"))
    await apply_agent_profile(session, BUILTIN_PROFILES["original"])
    session.agent.clear_history()
    assert await restore_current_policy(session) == ("agent_profile", "execution_profile")
    assert "original working instructions" in session.agent.messages[1].content
    assert "normal task-appropriate" in session.agent.messages[2].content


async def test_permission_preflight_sees_hidden_repl_and_leaves_all_bindings_unchanged(tmp_path, monkeypatch):
    from box_agent.plugins.repl.runtime import ReplRuntime
    from box_agent.plugins.repl.tools import ReplTool
    from box_agent.plugins.repl import worker_sandbox

    monkeypatch.setattr(worker_sandbox, "sandbox_available", lambda: False)
    runtime = ReplRuntime(node="unused-fixture-node", workspace=tmp_path, sandboxed=False)
    with closing(SessionLog.create(tmp_path / "logs", session_id="permission-candidate", cwd=tmp_path)) as log:
        session = session_at(tmp_path, tools=[ReplTool(runtime, "browser")], log=log)
        await set_permission_mode(session, "full")
        await apply_agent_profile(session, AgentProfile("hidden", tools=()))
        assert not session.agent.tools
        before = log.path.read_bytes()
        config, model, profile = session.config, session.agent.llm, session.agent_profile
        messages = list(session.agent.messages)
        assert validate_permission_mode(session, "full_access") == "full"
        with pytest.raises(RuntimeError, match="REPL sandbox is unavailable"):
            validate_permission_mode(session, "default")
        with pytest.raises(RuntimeError, match="REPL sandbox is unavailable"):
            await set_permission_mode(session, "default")
        with pytest.raises(RuntimeError, match="REPL sandbox is unavailable"):
            await apply_agent_profile(session, AgentProfile("rejected", permission_mode="default"))
        assert session.config is config and session.agent.llm is model
        assert session.agent_profile is profile and session.permission_mode == "full"
        assert session.agent.messages == messages and log.path.read_bytes() == before
        assert runtime.sandboxed is False and not runtime.realms
