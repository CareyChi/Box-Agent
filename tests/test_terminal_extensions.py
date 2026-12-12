"""Installed extensions exercise the native tool, Hook, Skill and session paths."""

import asyncio
from contextlib import closing
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from box_agent.agent_session import AgentSession
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.events import DoneEvent, StopReason
from box_agent.plugins.host import PluginCleanupError, PluginValidationError
from box_agent.schema import FunctionCall, StreamEvent, ToolCall
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.session_log import SessionLog, SessionLogInUseError
from box_agent.terminal_extensions import ExtensionRegistry
from box_agent.tools.skill_loader import SkillLoader


@pytest.fixture(autouse=True)
def isolated_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("BOX_AGENT_PLUGIN_SKILLS_DIR", raising=False)
    monkeypatch.delenv("BOX_AGENT_BUILTIN_SKILLS_DIR", raising=False)


def skill_package(path, name="local-guide", body="ORIGINAL_SKILL_INSTRUCTIONS"):
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Local verification guide\n---\n{body}\n")
    (path / "example.txt").write_text("local companion resource")
    return path


def package_bytes(path):
    return {str(item.relative_to(path)): item.read_bytes() for item in path.rglob("*") if item.is_file()}


def plugin_package(path, *, version="1.0.0", name="example.echo", dependency="session.hooks"):
    path.mkdir(parents=True, exist_ok=True)
    (path / "box-plugin.json").write_text(json.dumps({
        "manifestVersion": 1, "name": name, "version": version, "entrypoint": "plugin.py:descriptors",
    }))
    (path / "support.py").write_text(f"VERSION = {version!r}\n")
    (path / "marker.txt").write_text(version)
    (path / "plugin.py").write_text('''from pathlib import Path
from .support import VERSION
from box_agent.hooks import BaseHook
from box_agent.plugins.builtins import SessionInitializerPort
from box_agent.plugins.descriptors import PluginDescriptor, PluginScope
from box_agent.tools.base import Tool, ToolResult

class EchoTool(Tool):
    name = "extension_echo"
    description = "Echo a fixture value"
    parameters = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
    async def execute(self, text):
        return ToolResult(success=True, content=VERSION + ":" + text)

class EchoHook(BaseHook):
    async def on_tool_result(self, *, tool_call_id, tool_name, success, content, error):
        return content + "|hook-" + VERSION, error

class Extension:
    def __init__(self, context):
        self.resources = context.dependencies["session.resources"]
    async def prepare(self):
        self.resources.tools.append(EchoTool())
        self.resources.hooks = [*(self.resources.hooks or []), EchoHook()]
    async def close(self):
        marker = (Path(__file__).parent / "marker.txt").read_text()
        path = self.resources.context.workspace / "disposals.txt"
        with path.open("a") as handle:
            handle.write(marker + "\\n")

def descriptors():
    return (PluginDescriptor(
        NAME + ".session", VERSION, (SessionInitializerPort,), scope=PluginScope.SESSION,
        dependencies=("session.resources", DEPENDENCY), context_factory=Extension,
        disposer=lambda extension: extension.close(),
    ),)
'''.replace("NAME", repr(name)).replace("DEPENDENCY", repr(dependency)))
    return path


def failing_disposer_package(path, *, error="OSError('fixture session disposer unavailable')"):
    source = plugin_package(path)
    entry = source / "plugin.py"
    entry.write_text(entry.read_text() + '''
import asyncio
from box_agent.plugins.host import PluginCleanupError

original_close = Extension.close
async def failing_close(self):
    await original_close(self)
    if (self.resources.context.workspace / "fail-disposal").exists():
        raise DISPOSER_ERROR
Extension.close = failing_close
'''.replace("DISPOSER_ERROR", error))
    return source


class FixtureLLM:
    def __init__(self, *, tool=False):
        self.tool = tool
        self.requests = []

    async def generate_stream(self, **kwargs):
        self.requests.append(kwargs)
        if self.tool and len(self.requests) == 1:
            yield StreamEvent(type="finish", finish_reason="tool_use", tool_calls=[ToolCall(
                id="extension-call-" + str(len(kwargs["messages"])), type="function",
                function=FunctionCall(name="extension_echo", arguments={"text": "actual-call"}),
            )])
        else:
            yield StreamEvent(type="text", delta="The extension check completed.")
            yield StreamEvent(type="finish", finish_reason="stop")


def config_for(workspace):
    return Config(
        llm=LLMConfig(api_key="fixture-key"),
        agent=AgentConfig(max_steps=4, tool_interface_version=1,
                          enable_memory=False, enable_memory_extraction=False,
                          goal_autopilot_enabled=False, retry_on_suspected_truncation=False),
        tools=ToolsConfig(enable_mcp=False, enable_skills=True, enable_file_tools=False,
                          enable_bash=False, enable_sub_agent=False, enable_plan=False, enable_todo=False),
    )


async def open_session(registry, log, *, llm=None, loader=None, resumed=False, native_tools=False):
    runtime = registry.create_runtime()
    try:
        session = await AgentSession.open(
            config=config_for(registry.workspace), runtime=runtime,
            options=SessionOptions(profile="cli", workspace_dir=registry.workspace, resume_session_log=resumed),
            host=HostBindings(llm_client=llm or FixtureLLM(), tools=None if native_tools else [], skill_loader=loader,
                              system_prompt="Original Box-Agent system identity.", session_log=log),
        )
    except BaseException:
        await runtime.aclose()
        raise
    return session, runtime


async def run_turn(session, message="Use the extension and preserve the conversation."):
    await session.add_user_input(message)
    events = [event async for event in session.run_events(options=session.build_run_options(logger=None))]
    assert [event for event in events if isinstance(event, DoneEvent)][-1].stop_reason == StopReason.END_TURN


@pytest.mark.asyncio
async def test_skill_scope_precedence_reload_and_owned_uninstall_preserve_builtins(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = skill_package(tmp_path / "source", body="USER_BODY")
    user = await registry.manage_skill("install", source=source)
    skill_package(source, body="PROJECT_BODY")
    project = await registry.manage_skill("install", source=source, scope="project")
    assert Path(user["path"]).parent == tmp_path / "state" / "skills"
    assert Path(project["path"]).parent == workspace / ".box-agent" / "skills"
    assert (Path(user["path"]) / "example.txt").read_text() == "local companion resource"
    assert (await registry.manage_skill("show", name="local-guide"))["skill"]["path"] == str(Path(user["path"]) / "SKILL.md")
    assert (await registry.manage_skill("show", name="local-guide", scope="project"))["skill"]["path"] == str(Path(project["path"]) / "SKILL.md")
    assert (await registry.manage_skill("show", name="local-guide"))["content"] == "USER_BODY"
    assert (await registry.manage_skill("show", name="local-guide", scope="project"))["content"] == "PROJECT_BODY"
    assert {row["scope"] for row in (await registry.manage_skill("list"))["installed"]} == {"user", "project"}
    builtin = skill_package(tmp_path / "builtins" / "local-guide", body="BUILTIN_BODY")
    loader = SkillLoader(sources=[(builtin.parent, "builtin")])
    with closing(SessionLog.create(tmp_path / "logs", session_id="skills-scope", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log, loader=loader)
        try:
            original_loader = session.agent.skill_runtime.loader
            assert "PROJECT_BODY" in original_loader.get_skill("local-guide").content
            assert original_loader is loader
            await registry.manage_skill("uninstall", name="local-guide", scope="project", session=session)
            assert "USER_BODY" in loader.get_skill("local-guide").content
            await registry.manage_skill("uninstall", name="local-guide", session=session)
            assert "BUILTIN_BODY" in loader.get_skill("local-guide").content
            assert builtin.is_dir() and source.is_dir()
            with pytest.raises(ValueError, match="No terminal-managed"):
                await registry.manage_skill("uninstall", name="local-guide", session=session)
            assert builtin.is_dir()
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("offline_uninstall", [False, True])
async def test_used_project_skill_uninstall_and_resume_preserve_historical_instructions(tmp_path, offline_uninstall):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    await registry.manage_skill("install", source=skill_package(tmp_path / "source"), scope="project")

    def loader():
        return SkillLoader(sources=[(tmp_path / "state" / "skills", "user")])

    with closing(SessionLog.create(tmp_path / "logs", session_id="skills-resume", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log, loader=loader(), native_tools=offline_uninstall)
        session.agent.skill_runtime.select(["local-guide"])
        await run_turn(session)
        history = [message.model_dump() for message in session.agent.messages]
        assert any("ORIGINAL_SKILL_INSTRUCTIONS" in str(message["content"]) for message in history)
        assert log.replay().skills
        await session.aclose()
        await runtime.aclose()
        session, runtime = await open_session(registry, log, loader=loader(), resumed=True, native_tools=offline_uninstall)
        assert session.agent.skill_runtime.current_active_names == ("local-guide",)
        if offline_uninstall:
            await session.aclose()
            await runtime.aclose()
        await registry.manage_skill("uninstall", name="local-guide", scope="project",
                                    session=None if offline_uninstall else session)
        await session.aclose()
        await runtime.aclose()
        session, runtime = await open_session(registry, log, loader=loader(), resumed=True, native_tools=offline_uninstall)
        try:
            assert not session.agent.skill_runtime.current_active_names
            assert session.agent.skill_runtime.loader.get_skill("local-guide") is None
            assert any("ORIGINAL_SKILL_INSTRUCTIONS" in str(message.content) for message in session.agent.messages)
            await run_turn(session, "Continue using the original historical evidence.")
            assert any("ORIGINAL_SKILL_INSTRUCTIONS" in str(message.content) for message in log.replay().messages)
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
async def test_skill_install_rejects_reserved_names_and_preserves_unmanaged_files(tmp_path):
    registry = ExtensionRegistry(tmp_path)
    source = skill_package(tmp_path / "reserved", name="roadmap")
    with pytest.raises(ValueError, match="reserved"):
        await registry.manage_skill("install", source=source)
    source = skill_package(tmp_path / "source")
    existing = skill_package(tmp_path / "state" / "skills" / "local-guide", body="MANUAL_BODY")
    with pytest.raises(ValueError, match="existing files are preserved"):
        await registry.manage_skill("install", source=source)
    with pytest.raises(ValueError, match="No terminal-managed"):
        await registry.manage_skill("uninstall", name="local-guide")
    assert "MANUAL_BODY" in (existing / "SKILL.md").read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["user", "project"])
async def test_skill_uninstall_save_failure_preserves_discovery_and_can_retry_then_reinstall(tmp_path, monkeypatch, scope):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = skill_package(tmp_path / "source")
    source_before = package_bytes(source)
    installed = await registry.manage_skill("install", source=source, scope=scope)
    target = Path(installed["path"])
    installed_before = package_bytes(target)
    before_registry = registry.path.read_bytes()
    loader = SkillLoader(sources=[])
    with closing(SessionLog.create(tmp_path / "logs", session_id="skill-save-failure", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log, loader=loader)
        try:
            session.agent.skill_runtime.select(["local-guide"])
            await run_turn(session)
            history_before = log.path.read_bytes()

            def reject_storage(*args):
                raise OSError("fixture storage unavailable")

            with monkeypatch.context() as blocked:
                blocked.setattr("box_agent.terminal_extensions.write_json", reject_storage)
                with pytest.raises(OSError, match="storage unavailable"):
                    await registry.manage_skill("uninstall", name="local-guide", scope=scope, session=session)
            assert registry.path.read_bytes() == before_registry
            assert package_bytes(target) == installed_before and target.is_dir()
            assert package_bytes(source) == source_before
            assert log.path.read_bytes() == history_before
            assert session.agent.skill_runtime.current_active_names == ("local-guide",)
            await loader.areload()
            assert loader.get_skill("local-guide").skill_path == target / "SKILL.md"
            await run_turn(session, "Continue after the rejected Skill uninstall.")

            receipt = await registry.manage_skill("uninstall", name="local-guide", scope=scope, session=session)
            assert receipt["committed"] and receipt["cleanup_errors"] == []
            assert not target.exists() and not registry._read()["skills"]
            assert loader.get_skill("local-guide") is None
            assert not session.agent.skill_runtime.current_active_names
            assert history_before in log.path.read_bytes()
            reinstalled = await registry.manage_skill("install", source=source, scope=scope, session=session)
            assert len(registry._read()["skills"]) == 1 and reinstalled["path"] == str(target)
            assert package_bytes(target) == installed_before
            await registry.manage_skill("uninstall", name="local-guide", scope=scope, session=session)
            assert registry._read()["skills"] == [] and not target.exists()
            assert package_bytes(source) == source_before
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["user", "project"])
async def test_skill_cleanup_failure_leaves_only_inactive_residue_outside_discovery(tmp_path, monkeypatch, scope):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = skill_package(tmp_path / "source")
    source_before = package_bytes(source)
    installed = await registry.manage_skill("install", source=source, scope=scope)
    target = Path(installed["path"])
    remove = shutil.rmtree

    def reject_retired_directory(path, *args, **kwargs):
        if Path(path).parent.name == "terminal-skill-removals":
            raise PermissionError("fixture retired Skill removal unavailable")
        return remove(path, *args, **kwargs)

    with monkeypatch.context() as blocked:
        blocked.setattr("box_agent.terminal_extensions.shutil.rmtree", reject_retired_directory)
        receipt = await registry.manage_skill("uninstall", name="local-guide", scope=scope)
    assert receipt["committed"] and not target.exists() and registry._read()["skills"] == []
    assert len(receipt["cleanup_errors"]) == 1
    remaining = Path(receipt["cleanup_errors"][0]["path"])
    assert remaining.parent == target.parent.parent / "terminal-skill-removals"
    assert (remaining / "SKILL.md").is_file()
    assert receipt["cleanup_errors"][0]["error"] == "fixture retired Skill removal unavailable"
    loader = SkillLoader(sources=[(target.parent, "user")])
    await loader.areload()
    assert loader.get_skill("local-guide") is None
    assert not any(row["name"] == "local-guide" for row in (await registry.manage_skill("list"))["skills"])
    await registry.manage_skill("install", source=source, scope=scope)
    await loader.areload()
    assert loader.get_skill("local-guide").skill_path == target / "SKILL.md"
    assert len(registry._read()["skills"]) == 1
    assert package_bytes(source) == source_before


@pytest.mark.asyncio
async def test_skill_rename_failure_preserves_files_and_registry(tmp_path, monkeypatch):
    registry = ExtensionRegistry(tmp_path)
    source = skill_package(tmp_path / "source")
    installed = await registry.manage_skill("install", source=source)
    target = Path(installed["path"])
    before_registry, before_files = registry.path.read_bytes(), package_bytes(target)
    rename = Path.rename

    def reject_rename(path, destination):
        if path == target:
            raise PermissionError("fixture installed Skill rename unavailable")
        return rename(path, destination)

    with monkeypatch.context() as blocked:
        blocked.setattr(Path, "rename", reject_rename)
        with pytest.raises(PermissionError, match="Skill rename unavailable"):
            await registry.manage_skill("uninstall", name="local-guide")
    assert registry.path.read_bytes() == before_registry and package_bytes(target) == before_files
    await registry.manage_skill("uninstall", name="local-guide")
    assert not target.exists() and registry._read()["skills"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["user", "project"])
async def test_missing_skill_installation_cleans_old_duplicate_records_before_reinstall(tmp_path, scope):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = skill_package(tmp_path / "source")
    installed = await registry.manage_skill("install", source=source, scope=scope)
    other_scope = "project" if scope == "user" else "user"
    other = await registry.manage_skill("install", source=source, scope=other_scope)
    data = registry._read()
    data["skills"].append(dict(data["skills"][0]))
    registry.path.write_text(json.dumps(data))
    shutil.rmtree(installed["path"])
    before = registry.path.read_bytes()
    with pytest.raises(ValueError, match="already registered"):
        await registry.manage_skill("install", source=source, scope=scope)
    assert registry.path.read_bytes() == before
    result = await registry.manage_skill("uninstall", name="local-guide", scope=scope)
    assert result["committed"] and result["cleanup_errors"] == []
    assert [row["scope"] for row in registry._read()["skills"]] == [other_scope]
    assert Path(other["path"]).is_dir()
    await registry.manage_skill("install", source=source, scope=scope)
    assert len(registry._read()["skills"]) == 2
    await registry.manage_skill("uninstall", name="local-guide", scope=scope)
    assert [row["scope"] for row in registry._read()["skills"]] == [other_scope]


@pytest.mark.asyncio
@pytest.mark.parametrize("managed", [False, True])
async def test_skill_show_returns_body_and_native_availability_without_activating(tmp_path, managed):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = skill_package(tmp_path / "builtin" / "local-guide", body="# Full guide\n\nActual **body**")
    if managed:
        installed = await registry.manage_skill("install", source=source)
        expected_path = Path(installed["path"]) / "SKILL.md"
    else:
        expected_path = source / "SKILL.md"
    settings = tmp_path / "skill-settings.json"
    settings.write_text('{"disabledSkillNames":["local-guide"]}')
    loader = SkillLoader(sources=[(source.parent, "builtin")], skill_settings_path=settings)
    with closing(SessionLog.create(tmp_path / "logs", session_id="skill-show", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log, loader=loader)
        try:
            before = [message.model_dump() for message in session.agent.messages]
            result = await registry.manage_skill("show", name="local-guide", session=session)
            assert result["content"] == "# Full guide\n\nActual **body**"
            assert result["skill"]["path"] == str(expected_path)
            assert result["skill"]["source"] == ("user" if managed else "builtin")
            assert result["skill"]["disabled"] == loader.get_skill("local-guide", include_disabled=True).disabled
            assert result["skill"]["available"] is False and result["skill"]["broken"] is False
            assert loader.get_skill("local-guide") is None
            assert session.agent.skill_runtime.loader is loader
            assert not session.agent.skill_runtime.selected_names
            assert not session.agent.skill_runtime.log_records() and not log.replay().skills
            assert [message.model_dump() for message in session.agent.messages] == before
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
async def test_plugin_tool_and_hook_enable_disable_uninstall_release_native_bindings(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = plugin_package(tmp_path / "source")
    installed = await registry.manage_plugin("install", source=source)
    package = Path(installed["plugin"]["path"])
    assert installed["effective"] == "next_session" and installed["plugin"]["enabled"]
    assert package != source and package.is_relative_to(tmp_path / "state")
    with closing(SessionLog.create(tmp_path / "logs", session_id="plugin-lifecycle", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log, llm=FixtureLLM(tool=True))
        assert "extension_echo" in session.agent.tools
        await run_turn(session)
        assert any(message.content == "1.0.0:actual-call|hook-1.0.0" for message in log.replay().messages)
        receipt = await registry.manage_plugin("disable", name="example.echo", session=session)
        assert receipt["session_closed"] and receipt["restart_required"] and runtime._closed
        assert (workspace / "disposals.txt").read_text().splitlines() == ["1.0.0"]
        session, runtime = await open_session(registry, log, resumed=True)
        assert "extension_echo" not in session.agent.tools
        await run_turn(session, "Continue the same session after disabling the extension.")
        await registry.manage_plugin("enable", name="example.echo", session=session)
        session, runtime = await open_session(registry, log, llm=FixtureLLM(tool=True), resumed=True)
        await run_turn(session)
        await registry.manage_plugin("uninstall", name="example.echo", session=session)
        assert runtime._closed and not package.exists() and source.exists()
        assert (workspace / "disposals.txt").read_text().splitlines() == ["1.0.0", "1.0.0"]
        session, runtime = await open_session(registry, log, resumed=True)
        try:
            assert "extension_echo" not in session.agent.tools
            assert registry.list_plugins() == [] and registry.load_enabled_descriptors() == ()
            await run_turn(session, "Continue after uninstall with all previous tool evidence.")
            assert sum(message.content == "1.0.0:actual-call|hook-1.0.0" for message in log.replay().messages) == 2
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
async def test_project_registry_never_executes_uninstalled_project_python(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = plugin_package(workspace / ".box-agent" / "plugins" / "echo")
    (source / "plugin.py").write_text("raise RuntimeError('unapproved project source executed')")
    (workspace / ".box-agent" / "terminal-extensions.json").write_text('{"plugins":[{"enabled":true}]}')
    assert registry.load_enabled_descriptors() == ()
    assert registry.list_plugins() == []
    plugin_package(source)
    await registry.manage_plugin("install", source=source, scope="project")
    (source / "plugin.py").write_text("raise RuntimeError('source was changed after install')")
    assert registry.load_enabled_descriptors()[0].version == "1.0.0"
    assert ExtensionRegistry(tmp_path / "other-project").load_enabled_descriptors() == ()


@pytest.mark.asyncio
async def test_project_plugin_scope_masks_user_until_uninstalled(tmp_path):
    registry = ExtensionRegistry(tmp_path / "project")
    await registry.manage_plugin("install", source=plugin_package(tmp_path / "user"))
    await registry.manage_plugin("install", source=plugin_package(tmp_path / "project-source", version="2.0.0"), scope="project")
    assert registry.load_enabled_descriptors()[0].version == "2.0.0"
    assert ExtensionRegistry(tmp_path / "other").load_enabled_descriptors()[0].version == "1.0.0"
    await registry.manage_plugin("disable", name="example.echo", scope="project")
    assert registry.load_enabled_descriptors() == ()
    await registry.manage_plugin("uninstall", name="example.echo", scope="project")
    assert registry.load_enabled_descriptors()[0].version == "1.0.0"


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=Extension Fixture", "-c", "user.email=fixture@example.test", *args],
                          cwd=repo, check=True, text=True, capture_output=True).stdout.strip()


@pytest.mark.asyncio
async def test_explicit_git_update_changes_actual_native_tool_and_hook_without_losing_history(tmp_path, monkeypatch):
    source = plugin_package(tmp_path / "repository")
    git(source, "init", "--initial-branch=main")
    git(source, "add", ".")
    git(source, "commit", "-m", "version one")
    first_revision = git(source, "rev-parse", "HEAD")
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    receipt = await registry.manage_plugin("install", source="git+" + str(source), ref="main")
    first_path = Path(receipt["plugin"]["path"])
    assert receipt["plugin"]["revision"] == first_revision
    assert not (first_path / ".git").exists()
    with closing(SessionLog.create(tmp_path / "logs", session_id="git-update", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log, llm=FixtureLLM(tool=True))
        original_prompt = session.agent.messages[0].content
        await run_turn(session)
        plugin_package(source, version="2.0.0")
        git(source, "add", ".")
        git(source, "commit", "-m", "version two")
        assert registry.load_enabled_descriptors()[0].version == "1.0.0"
        updated = await registry.manage_plugin("update", name="example.echo", session=session)
        assert updated["plugin"]["revision"] == git(source, "rev-parse", "HEAD") != first_revision
        assert not first_path.exists() and runtime._closed

        async def no_git(*args):
            pytest.fail("startup must not run Git or perform background downloads")

        monkeypatch.setattr("box_agent.terminal_extensions._git", no_git)
        session, runtime = await open_session(registry, log, llm=FixtureLLM(tool=True), resumed=True)
        try:
            await run_turn(session)
            content = [message.content for message in log.replay().messages]
            assert "1.0.0:actual-call|hook-1.0.0" in content
            assert "2.0.0:actual-call|hook-2.0.0" in content
            assert session.agent.messages[0].content == original_prompt
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
async def test_invalid_plugin_update_keeps_active_session_and_previous_installation(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = plugin_package(tmp_path / "source")
    await registry.manage_plugin("install", source=source)
    before = registry.show_plugin("example.echo")
    with closing(SessionLog.create(tmp_path / "logs", session_id="invalid-update", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log, llm=FixtureLLM(tool=True))
        try:
            plugin_package(source, version="2.0.0", dependency="missing.package")
            with pytest.raises(PluginValidationError, match="missing"):
                await registry.manage_plugin("update", name="example.echo", session=session)
            assert not session._closed and not runtime._closed
            assert registry.show_plugin("example.echo") == before
            assert len(list(registry.packages.iterdir())) == 1
            await run_turn(session)
            assert any(message.content == "1.0.0:actual-call|hook-1.0.0" for message in log.replay().messages)
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["install", "update", "enable", "disable", "uninstall"])
async def test_registry_save_failure_preserves_running_plugin_tasks_history_and_disposer(tmp_path, monkeypatch, action):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = plugin_package(tmp_path / "source")
    await registry.manage_plugin("install", source=source)
    name = "example.echo"
    kwargs = {"name": name}
    if action == "install":
        kwargs = {"source": plugin_package(tmp_path / "additional", name="example.additional")}
    elif action == "update":
        plugin_package(source, version="2.0.0")
    elif action == "enable":
        await registry.manage_plugin("install", source=plugin_package(tmp_path / "optional", name="example.optional"))
        await registry.manage_plugin("disable", name="example.optional")
        kwargs = {"name": "example.optional"}
    before_registry = registry.path.read_bytes()
    before_packages = {path.name for path in registry.packages.iterdir()}
    with closing(SessionLog.create(tmp_path / "logs", session_id="failed-plugin-save", cwd=workspace)) as log:
        llm = FixtureLLM(tool=True)
        session, runtime = await open_session(registry, log, llm=llm)
        try:
            await run_turn(session)
            assert any(message.content == "1.0.0:actual-call|hook-1.0.0" for message in log.replay().messages)
            before_history = log.path.read_bytes()
            before_messages = [message.model_dump() for message in session.agent.messages]
            original_tool = session.agent.tools["extension_echo"]
            request_count = len(llm.requests)

            def reject_storage(*args):
                raise OSError("fixture registry storage unavailable")

            with monkeypatch.context() as blocked:
                blocked.setattr("box_agent.terminal_extensions.write_json", reject_storage)
                with pytest.raises(OSError, match="registry storage unavailable"):
                    await registry.manage_plugin(action, session=session, **kwargs)
            assert registry.path.read_bytes() == before_registry
            assert {path.name for path in registry.packages.iterdir()} == before_packages
            assert log.path.read_bytes() == before_history
            assert [message.model_dump() for message in session.agent.messages] == before_messages
            assert not session._closed and not runtime._closed
            assert registry.show_plugin(name)["enabled"] and session.agent.tools["extension_echo"] is original_tool
            assert not (workspace / "disposals.txt").exists()
            result = await original_tool.execute(text="after-rejected-save")
            assert result.success and result.content == "1.0.0:after-rejected-save"
            await run_turn(session, "Continue the task after the rejected plugin change.")
            assert len(llm.requests) > request_count
            assert not (workspace / "disposals.txt").exists()

            receipt = await registry.manage_plugin("disable", name=name, session=session)
            assert receipt["session_closed"] and receipt["restart_required"]
            assert runtime._closed and not registry.show_plugin(name)["enabled"]
            assert (workspace / "disposals.txt").read_text().splitlines() == ["1.0.0"]
            session, runtime = await open_session(registry, log, resumed=True)
            assert "extension_echo" not in session.agent.tools
            await run_turn(session, "Continue after the successful persisted disable.")
            assert any(message.content == "1.0.0:actual-call|hook-1.0.0" for message in log.replay().messages)
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["install", "update", "enable", "disable", "uninstall"])
async def test_committed_plugin_disposer_failure_finishes_native_close_and_preserves_host_writer(tmp_path, action):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = failing_disposer_package(tmp_path / "source")
    installed = await registry.manage_plugin("install", source=source)
    old_path = Path(installed["plugin"]["path"])
    kwargs = {"name": "example.echo"}
    if action in ("install", "enable"):
        optional = plugin_package(tmp_path / "optional", name="example.optional", version="3.0.0")
        entry = optional / "plugin.py"
        entry.write_text(entry.read_text() + "\nasync def prepare_optional(self):\n    pass\nExtension.prepare = prepare_optional\n")
        kwargs = {"source": optional}
        if action == "enable":
            await registry.manage_plugin("install", source=optional)
            await registry.manage_plugin("disable", name="example.optional")
            kwargs = {"name": "example.optional"}
    if action == "update":
        plugin_package(source, version="2.0.0")
    source_before = package_bytes(source)
    session_id = "committed-disposer-" + action
    marker = workspace / "fail-disposal"
    with closing(SessionLog.create(tmp_path / "logs", session_id=session_id, cwd=workspace)) as log:
        session, runtime = await open_session(registry, log, llm=FixtureLLM(tool=True))
        try:
            await run_turn(session)
            history = log.path.read_bytes()
            marker.touch()
            receipt = await registry.manage_plugin(action, session=session, **kwargs)
            assert receipt["committed"] and receipt["restart_required"] and receipt["session_closed"]
            assert receipt["effective"] == "reopen_session"
            assert receipt["cleanup_errors"] == [{
                "stage": "session_close", "error": "plugin cleanup failed: fixture session disposer unavailable",
            }]
            assert session._closed and session.plugin_session._closed and runtime._closed
            assert not runtime._sessions and not runtime.host._live_records
            assert not log._closed
            with pytest.raises(SessionLogInUseError):
                SessionLog.open(tmp_path / "logs", session_id=session_id, cwd=workspace)
            assert (workspace / "disposals.txt").read_text().splitlines() == ["1.0.0"]
            assert old_path.exists() is (action not in ("update", "uninstall"))
            saved = {row["name"]: (row["version"], row["enabled"]) for row in registry.list_plugins()}
            if action == "uninstall":
                assert saved == {}
            elif action in ("install", "enable"):
                assert saved == {"example.echo": ("1.0.0", True), "example.optional": ("3.0.0", True)}
            else:
                assert saved == {"example.echo": ("2.0.0" if action == "update" else "1.0.0", action != "disable")}
            assert log.path.read_bytes().startswith(history) and package_bytes(source) == source_before
        finally:
            marker.unlink(missing_ok=True)
            await session.aclose()
            await runtime.aclose()
    with closing(SessionLog.open(tmp_path / "logs", session_id=session_id, cwd=workspace)) as log:
        llm = FixtureLLM(tool=action not in ("disable", "uninstall"))
        session, runtime = await open_session(registry, log, llm=llm, resumed=True)
        try:
            assert log.header["id"] == session_id
            assert ("extension_echo" in session.agent.tools) is llm.tool
            await run_turn(session, "Continue after the committed plugin disposer failure.")
            await run_turn(session, "A second task after the completed native close.")
            assert len(llm.requests) == (3 if llm.tool else 2)
            if llm.tool:
                version = "2.0.0" if action == "update" else "1.0.0"
                assert any(message.content == f"{version}:actual-call|hook-{version}" for message in log.replay().messages)
            assert (workspace / "disposals.txt").read_text().splitlines() == ["1.0.0"]
            assert log.path.read_bytes().startswith(history) and package_bytes(source) == source_before
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
async def test_committed_plugin_change_reports_session_and_process_disposer_failures(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    source = failing_disposer_package(tmp_path / "source")
    entry = source / "plugin.py"
    entry.write_text(entry.read_text() + '''
class ProcessResource:
    async def prepare(self):
        pass
    async def close(self):
        path = Path(WORKSPACE) / "process-disposals.txt"
        with path.open("a") as handle:
            handle.write("process-disposed\\n")
        raise OSError("fixture process disposer unavailable")

session_descriptors = descriptors
def descriptors():
    return (*session_descriptors(), PluginDescriptor(
        "example.echo.process", VERSION, (SessionInitializerPort,),
        scope=PluginScope.PROCESS, factory=ProcessResource,
        disposer=lambda instance: instance.close(),
    ))
'''.replace("WORKSPACE", repr(str(workspace))))
    registry = ExtensionRegistry(workspace)
    await registry.manage_plugin("install", source=source)
    with closing(SessionLog.create(tmp_path / "logs", session_id="process-disposer", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log)
        try:
            (workspace / "fail-disposal").touch()
            receipt = await registry.manage_plugin("uninstall", name="example.echo", session=session)
            assert receipt["cleanup_errors"] == [
                {"stage": "session_close", "error": "plugin cleanup failed: fixture session disposer unavailable"},
                {"stage": "runtime_close", "error": "plugin cleanup failed: fixture process disposer unavailable"},
            ]
            assert receipt["committed"] and receipt["restart_required"] and receipt["session_closed"]
            assert session._closed and session.plugin_session._closed and runtime._closed
            assert not runtime._sessions and not runtime.host._live_records
            assert registry.list_plugins() == [] and not log._closed
        finally:
            await session.aclose()
            await runtime.aclose()
        assert (workspace / "disposals.txt").read_text().splitlines() == ["1.0.0"]
        assert (workspace / "process-disposals.txt").read_text().splitlines() == ["process-disposed"]


@pytest.mark.asyncio
@pytest.mark.parametrize("error, expected", [
    ("asyncio.CancelledError('fixture cleanup cancelled')", asyncio.CancelledError),
    ("BaseException('fixture cleanup aborted')", PluginCleanupError),
    ("PluginCleanupError([asyncio.CancelledError('fixture nested cancellation')])", PluginCleanupError),
])
async def test_committed_plugin_change_propagates_nonordinary_cleanup_and_retains_native_ownership(tmp_path, error, expected):
    workspace = tmp_path / "project"
    workspace.mkdir()
    source = failing_disposer_package(tmp_path / "source", error=error)
    registry = ExtensionRegistry(workspace)
    installed = await registry.manage_plugin("install", source=source)
    marker = workspace / "fail-disposal"
    with closing(SessionLog.create(tmp_path / "logs", session_id="interrupted-disposer", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log)
        try:
            marker.touch()
            with pytest.raises(expected):
                await registry.manage_plugin("uninstall", name="example.echo", session=session)
            assert registry.list_plugins() == [] and Path(installed["plugin"]["path"]).is_dir()
            assert session._closing and not session._closed and not runtime._closed
            assert len(runtime._sessions) == 1 and not log._closed
            with pytest.raises(SessionLogInUseError):
                SessionLog.open(tmp_path / "logs", session_id="interrupted-disposer", cwd=workspace)
            assert (workspace / "disposals.txt").read_text().splitlines() == ["1.0.0"]
        finally:
            marker.unlink(missing_ok=True)
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
async def test_committed_plugin_change_does_not_swallow_unaggregated_close_errors(tmp_path, monkeypatch):
    registry = ExtensionRegistry(tmp_path)
    source = plugin_package(tmp_path / "source")
    await registry.manage_plugin("install", source=source)
    with closing(SessionLog.create(tmp_path / "logs", session_id="unexpected-close", cwd=tmp_path)) as log:
        session, runtime = await open_session(registry, log)
        try:
            async def fail_close():
                raise RuntimeError("fixture unexpected close failure")

            with monkeypatch.context() as blocked:
                blocked.setattr(session, "aclose", fail_close)
                with pytest.raises(RuntimeError, match="fixture unexpected close failure"):
                    await registry.manage_plugin("disable", name="example.echo", session=session)
            assert not registry.show_plugin("example.echo")["enabled"]
            assert not session._closed and not runtime._closed and not log._closed
            assert not (tmp_path / "disposals.txt").exists()
        finally:
            await session.aclose()
            await runtime.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("disposer_failure", [False, True])
@pytest.mark.parametrize("action", ["update", "uninstall"])
async def test_committed_plugin_cleanup_failure_returns_restart_and_uses_new_registry(tmp_path, monkeypatch, action, disposer_failure):
    workspace = tmp_path / "project"
    workspace.mkdir()
    registry = ExtensionRegistry(workspace)
    source = (failing_disposer_package if disposer_failure else plugin_package)(tmp_path / "source")
    installed = await registry.manage_plugin("install", source=source)
    old_path = Path(installed["plugin"]["path"])
    remove = shutil.rmtree
    if disposer_failure:
        (workspace / "fail-disposal").touch()
    with closing(SessionLog.create(tmp_path / "logs", session_id="plugin-cleanup-failure", cwd=workspace)) as log:
        session, runtime = await open_session(registry, log, llm=FixtureLLM(tool=True))
        try:
            await run_turn(session)
            history = log.path.read_bytes()
            assert any(message.content == "1.0.0:actual-call|hook-1.0.0" for message in log.replay().messages)
            if action == "update":
                plugin_package(source, version="2.0.0")
            source_before = package_bytes(source)

            def reject_old_directory(path, *args, **kwargs):
                if Path(path) == old_path:
                    raise OSError("fixture installed package removal unavailable")
                return remove(path, *args, **kwargs)

            with monkeypatch.context() as blocked:
                blocked.setattr("box_agent.terminal_extensions.shutil.rmtree", reject_old_directory)
                receipt = await registry.manage_plugin(action, name="example.echo", session=session)
            assert receipt["committed"] and receipt["restart_required"] and receipt["session_closed"]
            assert receipt["effective"] == "reopen_session"
            errors = [{"stage": "session_close", "error": "plugin cleanup failed: fixture session disposer unavailable"}] if disposer_failure else []
            assert receipt["cleanup_errors"] == [*errors, {
                "path": str(old_path), "error": "fixture installed package removal unavailable",
            }]
            assert session._closed and runtime._closed and old_path.is_dir()
            assert (workspace / "disposals.txt").read_text().splitlines() == ["1.0.0"]
            versions = [row["version"] for row in registry.list_plugins()]
            assert versions == (["2.0.0"] if action == "update" else [])
            assert package_bytes(source) == source_before
            assert history in log.path.read_bytes()

            llm = FixtureLLM(tool=action == "update")
            session, runtime = await open_session(registry, log, llm=llm, resumed=True)
            assert log.header["id"] == "plugin-cleanup-failure"
            assert ("extension_echo" in session.agent.tools) is (action == "update")
            await run_turn(session, "Continue after the committed plugin change.")
            if action == "update":
                assert any(message.content == "2.0.0:actual-call|hook-2.0.0" for message in log.replay().messages)
                assert len(llm.requests) == 2
            else:
                assert len(llm.requests) == 1
            await run_turn(session, "A second task after the committed plugin change.")
            assert len(llm.requests) == (3 if action == "update" else 2)
            assert (workspace / "disposals.txt").read_text().splitlines() == ["1.0.0"]
            assert any(message.content == "1.0.0:actual-call|hook-1.0.0" for message in log.replay().messages)
            assert package_bytes(source) == source_before
        finally:
            await session.aclose()
            await runtime.aclose()
        assert (workspace / "disposals.txt").read_text().splitlines() == (
            ["1.0.0", "2.0.0"] if action == "update" else ["1.0.0"]
        )


@pytest.mark.asyncio
async def test_uninstall_respects_native_plugin_dependencies(tmp_path):
    registry = ExtensionRegistry(tmp_path)
    await registry.manage_plugin("install", source=plugin_package(tmp_path / "provider"))
    await registry.manage_plugin("install", source=plugin_package(
        tmp_path / "consumer", name="example.consumer", dependency="example.echo.session",
    ))
    with pytest.raises(PluginValidationError, match="missing"):
        await registry.manage_plugin("uninstall", name="example.echo")
    assert {row["name"] for row in registry.list_plugins()} == {"example.echo", "example.consumer"}


@pytest.mark.asyncio
async def test_plugin_mutation_does_not_close_other_sessions_in_shared_runtime(tmp_path):
    registry = ExtensionRegistry(tmp_path)
    await registry.manage_plugin("install", source=plugin_package(tmp_path / "source"))
    runtime = registry.create_runtime()
    sessions = []
    try:
        for _ in range(2):
            sessions.append(await AgentSession.open(
                config=config_for(tmp_path), runtime=runtime,
                host=HostBindings(llm_client=FixtureLLM(), tools=[], system_prompt="Original identity"),
            ))
        with pytest.raises(RuntimeError, match="other sessions"):
            await registry.manage_plugin("disable", name="example.echo", session=sessions[0])
        assert not any(session._closed for session in sessions)
        assert registry.show_plugin("example.echo")["enabled"]
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_package_ownership_rejects_links_and_source_containing_installation(tmp_path):
    registry = ExtensionRegistry(tmp_path)
    source = plugin_package(tmp_path / "source")
    try:
        (source / "escape").symlink_to(tmp_path / "outside")
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip(f"symlink requires privilege: {exc}")
        raise
    with pytest.raises(ValueError, match="symbolic links"):
        await registry.manage_plugin("install", source=source)
    assert registry.list_plugins() == []
    (source / "escape").unlink()
    plugin_package(tmp_path / "state")
    with pytest.raises(ValueError, match="contain its installation"):
        await registry.manage_plugin("install", source=tmp_path / "state")
    assert registry.list_plugins() == []
