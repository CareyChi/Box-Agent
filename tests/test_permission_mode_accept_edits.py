import asyncio
import os
import subprocess
import sys
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from box_agent.agent import Agent
from box_agent.agent_profiles import AgentProfile, set_permission_mode, validate_permission_mode
from box_agent.agent_session import AgentSession
from box_agent.cli_commands import CommandController
from box_agent.cli_settings import (
    CLISettings, cyclable_permission_modes, load_settings, save_settings, switch_permission_mode,
)
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.plugins.builtins import SessionResources
from box_agent.session_context import HostBindings, SessionContext, SessionOptions
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.tools.bash_tool import BashTool
from box_agent.tools.file_tools import WriteTool


@pytest.fixture
def terminal_session(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    writer = WriteTool(workspace, allow_full_access=False)
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(), tools=ToolsConfig())
    log = SessionLog.create(tmp_path / "sessions", session_id="l03", cwd=workspace)
    try:
        agent = Agent(object(), "Box-Agent", [writer], workspace_dir=str(workspace),
                      session_log=log, enable_builtin_tools=False)
        session = AgentSession(agent, config=config)
        options = SessionOptions(profile="cli", workspace_dir=workspace)
        resources = SessionResources(SessionContext(config, options, HostBindings()), tools=[writer])
        session.plugin_session = SimpleNamespace(resources=resources)
        yield session, workspace, writer
    finally:
        log.close()


@pytest.mark.parametrize("mode", ["default", "acceptEdits", "plan", "full"])
def test_canonical_modes_parse_in_terminal_settings_and_agent_profiles(terminal_session, mode):
    session, workspace, _ = terminal_session
    path = save_settings({"permission_mode": mode}, workspace=workspace)
    assert load_settings(workspace).permission_mode == mode
    assert AgentProfile("custom", permission_mode=mode).permission_mode == mode
    assert validate_permission_mode(session, mode) == mode
    assert f'"permission_mode": "{mode}"' in path.read_text(encoding="utf-8")


def test_legacy_alias_and_invalid_mode(terminal_session):
    session, _, _ = terminal_session
    assert validate_permission_mode(session, "full_access") == "full"
    with pytest.raises(ValueError, match="permission_mode"):
        validate_permission_mode(session, "unknown")


def test_cycle_uses_explicit_startup_full_or_user_default(terminal_session):
    session, workspace, _ = terminal_session
    base_modes = ["default", "acceptEdits", "plan"]
    full_modes = [*base_modes, "full"]
    session.permission_mode = "full"
    save_settings({"permission_mode": "plan"}, workspace=workspace, scope="project")
    assert cyclable_permission_modes(session) == base_modes

    session._terminal_started_with_full_permissions = True
    session.permission_mode = "acceptEdits"
    assert cyclable_permission_modes(session) == full_modes

    session._terminal_started_with_full_permissions = False
    save_settings({"permission_mode": "full"}, workspace=workspace)
    assert load_settings(workspace).permission_mode == "plan"
    assert cyclable_permission_modes(session) == full_modes
    save_settings({"permission_mode": "acceptEdits"}, workspace=workspace)
    assert cyclable_permission_modes(session) == base_modes


@pytest.mark.parametrize("interactive_terminal", [False, True])
async def test_switch_rebinds_tool_and_input_permissions(terminal_session, interactive_terminal, tmp_path):
    session, workspace, writer = terminal_session
    resources = session.plugin_session.resources
    outside = tmp_path / "outside.txt"
    for mode, full, plan, confirm in (
        ("full", True, False, False),
        ("default", False, False, interactive_terminal),
        ("acceptEdits", False, False, False),
        ("plan", False, True, interactive_terminal),
    ):
        result = await set_permission_mode(session, mode, interactive_terminal=interactive_terminal)
        assert result == {"permission_mode": mode, "allow_full_access": full, "plan_approval": plan,
                          "confirm_workspace_edits": confirm}
        assert session.permission_mode == mode
        assert session.force_plan_start == session.require_plan_approval == plan
        assert writer.allow_full_access == session.agent._input_allow_full_access == full
        assert (session.permission_engine is None) is full
        assert (writer._perm is resources.state["permission_engine"]
                is session.agent._input_permission_engine is session.permission_engine)
        assert resources.context.options.state["confirm_workspace_edits"] is confirm
        assert resources.state["confirm_workspace_edits"] is confirm
        assert resources.context.options.allow_full_access is full
        assert SessionService.metadata(session.agent.session_log)["permission_mode"] == mode
        inside = workspace / "inside.txt"
        if interactive_terminal and mode == "default":
            write_result = await writer.execute(path=str(inside), content=mode)
            assert not write_result.success
            assert write_result.permission_request["scope"] == "workspace_edit"
            assert inside.read_text(encoding="utf-8") == "full"
        elif interactive_terminal and mode == "acceptEdits":
            assert (await writer.execute(path=str(inside), content="default")).success
            assert inside.read_text(encoding="utf-8") == "default"
        elif interactive_terminal and mode == "plan":
            write_result = await writer.execute(path=str(inside), content=mode)
            writer.approve_permission_request(write_result.permission_request)
            assert (await writer.execute(path=str(inside), content=mode)).success
        else:
            assert (await writer.execute(path=str(inside), content=mode)).success
        assert (await writer.execute(path=str(outside), content=mode)).success is full
        assert outside.read_text(encoding="utf-8") == "full"


def make_controller(session, workspace):
    return CommandController(session=session, workspace=workspace, settings=CLISettings(),
                             terminal=None, renderer=None, config_path=workspace / "config.yaml", session_id="l03")


async def test_command_and_service_share_activation_and_repeat_without_extra_metadata(terminal_session):
    session, workspace, _ = terminal_session
    controller = make_controller(session, workspace)
    log = session.agent.session_log
    await controller.dispatch("/permissions default acceptEdits")
    assert controller.settings.permission_mode == load_settings(workspace).permission_mode == "acceptEdits"
    assert session.plugin_session.resources.state["confirm_workspace_edits"] is False
    before = list(log.events)
    await switch_permission_mode(session, "acceptEdits")
    await controller.dispatch("/permissions acceptEdits")
    assert list(log.events) == before
    await controller.dispatch("/permissions plan")
    assert session.permission_mode == controller.settings.permission_mode == "plan"
    assert session.plugin_session.resources.state["confirm_workspace_edits"] is True
    assert load_settings(workspace).permission_mode == "acceptEdits"


async def test_busy_terminal_queues_permissions_command_until_idle(terminal_session):
    session, workspace, _ = terminal_session
    controller = make_controller(session, workspace)
    await controller.dispatch("/permissions default")
    session.turn_active = True
    await controller.during_run("/permissions acceptEdits")
    assert session.permission_mode == controller.settings.permission_mode == "default"

    session.turn_active = False
    await controller.dispatch(controller.queued.pop(0))
    assert session.permission_mode == controller.settings.permission_mode == "acceptEdits"


async def test_permission_save_rolls_back_user_file_when_session_write_fails(terminal_session, monkeypatch):
    session, workspace, writer = terminal_session
    controller = make_controller(session, workspace)
    await controller.dispatch("/permissions default default")
    path = save_settings({"verbose": True}, workspace=workspace)
    old_bytes = path.read_bytes()
    engine = session.permission_engine

    def reject(*args):
        raise OSError("fixture metadata write failed")

    monkeypatch.setattr(SessionService, "record_metadata", staticmethod(reject))
    with pytest.raises(OSError, match="metadata write failed"):
        await controller.dispatch("/permissions default acceptEdits")
    assert path.read_bytes() == old_bytes
    assert session.permission_mode == controller.settings.permission_mode == "default"
    assert writer._perm is session.agent._input_permission_engine is engine
    assert session.plugin_session.resources.state["confirm_workspace_edits"] is True


async def test_active_switch_to_accept_edits_keeps_workspace_boundary(terminal_session):
    session, workspace, writer = terminal_session
    await switch_permission_mode(session, "default")
    session.turn_active = True
    target = workspace / "edit.txt"
    pending = await writer.execute(path=str(target), content="first edit")
    assert pending.permission_request["scope"] == "workspace_edit"

    await switch_permission_mode(session, "acceptEdits")
    log = session.agent.session_log
    before = list(log.events)
    await switch_permission_mode(session, "acceptEdits")
    assert list(log.events) == before
    assert (await writer.execute(path=str(target), content="first edit")).success
    assert target.read_text(encoding="utf-8") == "first edit"
    outside = workspace.parent / "outside.txt"
    denied = await writer.execute(path=str(outside), content="blocked")
    assert not denied.success and not outside.exists()
    with pytest.raises(RuntimeError, match="active turn"):
        await switch_permission_mode(session, "full")


async def test_active_switch_build_failure_preserves_all_bindings_and_can_retry(terminal_session, monkeypatch):
    from box_agent import agent_runtime

    session, workspace, writer = terminal_session
    await switch_permission_mode(session, "default")
    session.turn_active = True
    config, engine, grants = session.config, session.permission_engine, session.grant_store
    log = session.agent.session_log
    before = log.path.read_bytes()

    def fail_build(*args, **kwargs):
        raise OSError("fixture policy build failed")

    with monkeypatch.context() as overrides:
        overrides.setattr(agent_runtime, "build_permission_engine", fail_build)
        with pytest.raises(OSError, match="policy build failed"):
            await switch_permission_mode(session, "plan")

    assert session.permission_mode == "default"
    assert not session.force_plan_start and not session.require_plan_approval
    assert session.config is config and session.grant_store is grants
    assert writer._perm is session.agent._input_permission_engine is session.permission_engine is engine
    assert log.path.read_bytes() == before
    pending = await writer.execute(path=str(workspace / "edit.txt"), content="pending")
    assert pending.permission_request["scope"] == "workspace_edit"
    assert (await switch_permission_mode(session, "acceptEdits"))["permission_mode"] == "acceptEdits"


@pytest.mark.parametrize("cancel_first", [False, True])
async def test_overlapping_active_switches_publish_in_order(terminal_session, monkeypatch, cancel_first):
    from box_agent import agent_runtime

    session, _, writer = terminal_session
    await switch_permission_mode(session, "default")
    session.turn_active = True
    build = agent_runtime.build_permission_engine
    loop = asyncio.get_running_loop()
    started, release = asyncio.Event(), Event()
    second_requested = asyncio.Event()

    def pause_first_build(*args, **kwargs):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        return build(*args, **kwargs)

    async def switch_next():
        second_requested.set()
        return await switch_permission_mode(session, "acceptEdits")

    with monkeypatch.context() as overrides:
        overrides.setattr(agent_runtime, "build_permission_engine", pause_first_build)
        first = asyncio.create_task(switch_permission_mode(session, "plan"))
        try:
            await asyncio.wait_for(started.wait(), 5)
            overrides.setattr(agent_runtime, "build_permission_engine", build)
            second = asyncio.create_task(switch_next())
            await asyncio.wait_for(second_requested.wait(), 5)
            assert not second.done()
            assert session.permission_mode == "default" and writer.confirm_workspace_edits
            if cancel_first:
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
        finally:
            release.set()

    if not cancel_first:
        assert (await first)["permission_mode"] == "plan"
    assert (await second)["permission_mode"] == "acceptEdits"
    modes = [event["data"]["permission_mode"] for event in session.agent.session_log.events
             if event["type"] == "cli/metadata" and "permission_mode" in event["data"]]
    assert modes == (["default", "acceptEdits"] if cancel_first else ["default", "plan", "acceptEdits"])
    assert session.permission_mode == "acceptEdits" and not writer.confirm_workspace_edits


async def test_bash_retains_policy_across_await_during_active_switch(terminal_session, monkeypatch):
    from box_agent import agent_runtime

    session, workspace, _ = terminal_session
    bash = BashTool(workspace_dir=str(workspace), allow_full_access=False, non_interactive=True)
    session.agent.tools[bash.name] = bash
    await switch_permission_mode(session, "default")
    session.turn_active = True
    loop = asyncio.get_running_loop()
    started, release = asyncio.Event(), Event()
    old_paths, new_paths = [], []

    def check_old(*, capability, resource, tool_name):
        old_paths.append(Path(resource["path"]).name)
        if len(old_paths) == 1:
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            return SimpleNamespace(allowed=True)
        return SimpleNamespace(allowed=False, reason="old policy", permission_request=None)

    def check_new(*, capability, resource, tool_name):
        new_paths.append(Path(resource["path"]).name)
        return SimpleNamespace(allowed=False, reason="new policy", permission_request=None)

    monkeypatch.setattr(bash._perm, "check", check_old)
    monkeypatch.setattr(agent_runtime, "build_permission_engine",
                        lambda *args, **kwargs: SimpleNamespace(check=check_new))
    command = "cat ./first.txt ./second.txt"
    attempt = asyncio.create_task(bash.execute(command))
    try:
        await asyncio.wait_for(started.wait(), 5)
        await switch_permission_mode(session, "acceptEdits")
    finally:
        release.set()
        first = await asyncio.wait_for(attempt, 5)
    assert first.error == "old policy"
    assert old_paths == ["first.txt", "second.txt"]
    assert new_paths == []
    assert (await bash.execute(command)).error == "new policy"
    assert new_paths == ["first.txt"]


async def test_write_retains_policy_across_await_during_active_switch(terminal_session, monkeypatch):
    from box_agent.tools import file_tools

    session, workspace, writer = terminal_session
    await switch_permission_mode(session, "acceptEdits")
    session.turn_active = True
    started, release = asyncio.Event(), asyncio.Event()
    before_write = file_tools.abefore_write

    async def pause_before_write(path):
        started.set()
        await release.wait()
        return await before_write(path)

    monkeypatch.setattr(file_tools, "abefore_write", pause_before_write)
    target = workspace / "edit.txt"
    attempt = asyncio.create_task(writer.execute(path=str(target), content="first edit"))
    try:
        await asyncio.wait_for(started.wait(), 5)
        await switch_permission_mode(session, "default")
    finally:
        release.set()
        first = await asyncio.wait_for(attempt, 5)

    assert first.success
    assert target.read_text(encoding="utf-8") == "first edit"
    second = await writer.execute(path=str(target), content="second edit")
    assert not second.success
    assert second.permission_request["scope"] == "workspace_edit"
    assert target.read_text(encoding="utf-8") == "first edit"


async def test_turn_started_during_preparation_rejects_switch_and_can_retry(terminal_session, monkeypatch):
    from box_agent import agent_runtime

    session, _, writer = terminal_session
    await switch_permission_mode(session, "full")
    build = agent_runtime.build_permission_engine
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = Event()

    def build_after_turn_starts(*args, **kwargs):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        return build(*args, **kwargs)

    monkeypatch.setattr(agent_runtime, "build_permission_engine", build_after_turn_starts)
    attempt = asyncio.create_task(switch_permission_mode(session, "acceptEdits"))
    try:
        await asyncio.wait_for(started.wait(), 5)
        session.turn_active = True
    finally:
        release.set()
    with pytest.raises(RuntimeError, match="active turn"):
        await attempt
    assert session.permission_mode == SessionService.metadata(session.agent.session_log)["permission_mode"] == "full"
    assert writer.allow_full_access and session.agent._input_allow_full_access
    session.turn_active = False
    assert (await switch_permission_mode(session, "acceptEdits"))["permission_mode"] == "acceptEdits"
    assert not writer.allow_full_access


def test_main_process_parses_accept_edits_without_starting_a_session(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "box_agent.cli", "--permission-mode", "acceptEdits", "--version"],
        cwd=Path(__file__).resolve().parents[1], env={**os.environ, "BOX_AGENT_HOME": str(tmp_path)},
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("box-agent ")
