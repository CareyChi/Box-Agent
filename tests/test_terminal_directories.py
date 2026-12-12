from __future__ import annotations

import asyncio
import sys
import threading

import pytest

from box_agent.agent_profiles import set_permission_mode
from box_agent.agent_session import AgentSession
from box_agent.api.input import UserInput
from box_agent.cli_input import prepare_input
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.input_preparation import prepare_user_input
from box_agent.llm import LLMClient, SessionBoundLLM
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog, SessionLogDurabilityError, run_on_session_loop
from box_agent.terminal_directories import add_session_directories, normalize_directories, session_directories
from box_agent.tools.bash_tool import BashTool
from box_agent.tools.file_tools import ReadTool, WriteTool


@pytest.fixture
async def directory_session(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = Config(llm=LLMConfig(api_key="fixture", model="fixture"),
                    agent=AgentConfig(enable_memory=False, enable_memory_extraction=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False))
    raw = LLMClient(api_key="fixture", model="fixture")
    log = SessionLog.create(tmp_path / "sessions", session_id="directory-session", cwd=workspace)
    tools = [ReadTool(workspace_dir=str(workspace)), WriteTool(workspace_dir=str(workspace)),
             BashTool(workspace_dir=str(workspace), non_interactive=True)]
    session = await AgentSession.open(config=config,
        options=SessionOptions(profile="cli", workspace_dir=workspace),
        host=HostBindings(llm_client=SessionBoundLLM(raw), tools=tools,
                          system_prompt="Fixture system", session_log=log))
    await set_permission_mode(session, "acceptEdits")
    try:
        yield session
    finally:
        await session.aclose()
        await raw.aclose()
        log.close()


async def test_directory_grants_rebind_files_shell_and_input_together(directory_session, tmp_path):
    session = directory_session
    shared, outside = tmp_path / "shared folder", tmp_path / "outside"
    shared.mkdir()
    outside.mkdir()
    target = shared / "source.txt"
    target.write_text("目录内容\nsecond line", encoding="utf-8")
    denied = outside / "private.txt"
    denied.write_text("ungranted content", encoding="utf-8")
    reader = session.agent.tools["read_file"]
    writer = session.agent.tools["write_file"]
    shell = session.agent.tools["bash"]
    assert not (await reader.execute(path=str(target))).success
    result = await add_session_directories(session, ["../shared folder", str(shared)])
    assert result == {"directories": [str(shared.resolve())]}
    assert reader._perm is writer._perm is shell._perm is session.agent._input_permission_engine
    assert "目录内容" in (await reader.execute(path=str(target))).content
    assert (await writer.execute(path=str(shared / "written.txt"), content="permitted")).success
    assert not (await writer.execute(path=str(outside / "denied.txt"), content="forbidden")).success
    read_command = "Get-Content -Encoding UTF8" if sys.platform == "win32" else "cat"
    assert "目录内容" in (await shell.execute(command=f'{read_command} "{target}"')).content
    assert "ungranted content" not in (await shell.execute(command=f'{read_command} "{denied}"')).content
    prepared = prepare_input(f'Inspect @"{target}"', session.agent.workspace_dir,
                             extra_allowed_directories=session_directories(session))
    await session.add_user_input(prepared)
    facts = session.agent.messages[-1].input_facts
    assert facts["context"]["files"][0]["path"] == str(target)
    with pytest.raises(ValueError, match="outside_session_workspace"):
        await session.add_user_input(UserInput(({"type": "resource_link", "uri": denied.as_uri(), "name": denied.name},)))
    log = session.agent.session_log
    assert SessionService.metadata(log)["extra_allowed_directories"] == [str(shared)]
    assert not (tmp_path / "state" / "config" / "cli-settings.json").exists()
    assert not (session.agent.workspace_dir / ".box-agent" / "settings.json").exists()


@pytest.mark.parametrize("invalid", ["missing", "file", "empty", "wrong_type"])
async def test_directory_validation_preserves_existing_grants(directory_session, tmp_path, invalid):
    session = directory_session
    original = tmp_path / "original"
    original.mkdir()
    await add_session_directories(session, [str(original)])
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    regular_file = tmp_path / "file"
    regular_file.write_text("file", encoding="utf-8")
    invalid_value = {"missing": str(tmp_path / "missing"), "file": str(regular_file), "empty": "", "wrong_type": 42}[invalid]
    before = session.permission_engine, list(session.agent.session_log.events)
    with pytest.raises(ValueError):
        await add_session_directories(session, [str(candidate), invalid_value])
    assert session.permission_engine is before[0]
    assert list(session.agent.session_log.events) == before[1]
    assert session_directories(session) == (str(original),)


@pytest.mark.parametrize("failure", ["policy", "metadata", "fsync"])
async def test_directory_publication_waits_for_successful_policy_and_persistence(
    directory_session, tmp_path, monkeypatch, failure,
):
    session = directory_session
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    old_engine = session.permission_engine
    before = list(session.agent.session_log.events)

    def fail(*args, **kwargs):
        raise OSError("fixture storage failure")

    with monkeypatch.context() as patch:
        if failure == "policy":
            patch.setattr("box_agent.agent_runtime.build_permission_engine", fail)
        elif failure == "metadata":
            patch.setattr(SessionService, "record_metadata", fail)
        else:
            patch.setattr("box_agent.session_log._timed_fsync", fail)
        with pytest.raises((OSError, SessionLogDurabilityError)):
            await add_session_directories(session, [str(candidate)])
    assert session.permission_engine is session.agent._input_permission_engine is old_engine
    assert session_directories(session) == session.agent._input_allowed_directories == ()
    if failure == "fsync":
        assert session.agent.session_log._failed
    else:
        assert list(session.agent.session_log.events) == before


async def test_active_turn_rejects_changes_but_allows_listing(directory_session, tmp_path):
    session = directory_session
    session.turn_active = True
    try:
        assert await add_session_directories(session, []) == {"directories": []}
        with pytest.raises(RuntimeError, match="active turn"):
            await add_session_directories(session, [str(tmp_path)])
    finally:
        session.turn_active = False
    assert session_directories(session) == ()


async def test_turn_started_while_preparing_directories_keeps_old_policy(directory_session, tmp_path, monkeypatch):
    import box_agent.agent_runtime as runtime

    session = directory_session
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    entered, release = threading.Event(), threading.Event()
    original = runtime.build_permission_engine
    old_engine = session.permission_engine

    def prepare(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return original(*args, **kwargs)

    monkeypatch.setattr(runtime, "build_permission_engine", prepare)
    task = asyncio.create_task(add_session_directories(session, [str(candidate)]))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        session.turn_active = True
        release.set()
        with pytest.raises(RuntimeError, match="active turn"):
            await task
    finally:
        release.set()
        session.turn_active = False
    assert session.permission_engine is old_engine
    assert session_directories(session) == ()
    assert "extra_allowed_directories" not in SessionService.metadata(session.agent.session_log)


async def test_directory_persistence_rolls_back_if_a_turn_wins_publication(directory_session, tmp_path, monkeypatch):
    session = directory_session
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    old_engine = session.permission_engine
    record = SessionService.record_metadata

    def competing_turn(log, values):
        record(log, values)
        if values.get("extra_allowed_directories"):
            run_on_session_loop(setattr, session, "turn_active", True)

    monkeypatch.setattr(SessionService, "record_metadata", competing_turn)
    try:
        with pytest.raises(RuntimeError, match="active turn"):
            await add_session_directories(session, [str(candidate)])
    finally:
        session.turn_active = False
    assert session.permission_engine is old_engine
    assert session_directories(session) == ()
    assert SessionService.metadata(session.agent.session_log)["extra_allowed_directories"] == []


async def test_full_permission_switch_keeps_explicit_input_roots_and_rebuilds_grants(directory_session, tmp_path):
    session = directory_session
    shared = tmp_path / "shared"
    shared.mkdir()
    target = shared / "input.txt"
    target.write_text("known input", encoding="utf-8")
    await set_permission_mode(session, "full")
    await add_session_directories(session, [str(shared)])
    assert session.permission_engine is None
    value = prepare_input(f'@"{target}"', session.agent.workspace_dir,
                          extra_allowed_directories=session_directories(session))
    await session.add_user_input(value)
    await set_permission_mode(session, "default")
    assert session.permission_engine.check("filesystem.read", {"path": str(target)}).allowed
    assert session_directories(session) == (str(shared),)


async def test_fork_does_not_inherit_directory_grants(directory_session, tmp_path):
    session = directory_session
    await add_session_directories(session, [str(tmp_path)])
    service = SessionService(tmp_path / "sessions")
    fork_id = service.fork(session.agent.session_log)
    fork = service.open(fork_id)
    try:
        assert service.metadata(fork)["extra_allowed_directories"] == []
        assert service.metadata(session.agent.session_log)["extra_allowed_directories"] == [str(tmp_path)]
    finally:
        fork.close()


def test_normalization_resolves_paths_and_rejects_malformed_saved_metadata(tmp_path):
    nested = tmp_path / "目录 with space"
    nested.mkdir()
    assert normalize_directories([nested.name, str(nested), str(nested / ".." / nested.name)], tmp_path) == (str(nested),)
    for value in (None, str(nested), {"path": str(nested)}, [None]):
        with pytest.raises(ValueError):
            normalize_directories(value, tmp_path)


def test_input_uris_cannot_grant_their_own_outside_directory(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("ungranted", encoding="utf-8")
    value = UserInput(({"type": "resource_link", "uri": outside.as_uri(), "name": outside.name},))
    with pytest.raises(ValueError, match="outside_session_workspace"):
        prepare_user_input(value, workspace)
