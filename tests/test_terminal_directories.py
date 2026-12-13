from __future__ import annotations

import asyncio
import json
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
from box_agent.project_instructions import ProjectInstructionError, project_request_messages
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
    assert not (tmp_path / "state" / "settings.json").exists()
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


@pytest.mark.parametrize("failure", ["policy", "instructions", "metadata", "fsync"])
async def test_directory_publication_waits_for_successful_policy_and_persistence(
    directory_session, tmp_path, monkeypatch, failure,
):
    session = directory_session
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    old_engine = session.permission_engine
    old_snapshot = session.project_instructions.snapshot
    before = list(session.agent.session_log.events)

    def fail(*args, **kwargs):
        raise OSError("fixture storage failure")

    with monkeypatch.context() as patch:
        if failure == "policy":
            patch.setattr("box_agent.agent_runtime.build_permission_engine", fail)
        elif failure == "instructions":
            patch.setattr("box_agent.project_instructions._InstructionLoader.load", fail)
        elif failure == "metadata":
            patch.setattr(SessionService, "record_metadata", fail)
        else:
            patch.setattr("box_agent.session_log._timed_fsync", fail)
        with pytest.raises((OSError, SessionLogDurabilityError)):
            await add_session_directories(session, [str(candidate)])
    assert session.permission_engine is session.agent._input_permission_engine is old_engine
    assert session_directories(session) == session.agent._input_allowed_directories == ()
    assert session.plugin_session.resources.context.options.extra_allowed_directories == ()
    assert session.project_instructions.allowed_roots == (session.agent.workspace_dir,)
    assert session.project_instructions.snapshot is old_snapshot
    if failure == "fsync":
        assert session.agent.session_log._failed
    else:
        assert list(session.agent.session_log.events) == before


async def test_invalid_instruction_candidate_preserves_directory_state(directory_session, tmp_path):
    session = directory_session
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    old_engine = session.permission_engine
    old_snapshot = session.project_instructions.snapshot
    log = session.agent.session_log
    before = log.path.read_bytes()
    (session.agent.workspace_dir / "AGENTS.md").write_text("@missing-instructions.md", encoding="utf-8")

    with pytest.raises(ProjectInstructionError) as caught:
        await add_session_directories(session, [str(candidate)])

    assert caught.value.code == "PROJECT_INSTRUCTION_MISSING"
    assert session.permission_engine is session.agent._input_permission_engine is old_engine
    assert session_directories(session) == session.agent._input_allowed_directories == ()
    assert session.project_instructions.allowed_roots == (session.agent.workspace_dir,)
    assert session.project_instructions.snapshot is old_snapshot
    assert log.path.read_bytes() == before


@pytest.mark.parametrize("phase", ["instruction_candidate", "waiting_writer"])
async def test_cancel_before_directory_commit_keeps_old_state(directory_session, tmp_path, monkeypatch, phase):
    import box_agent.project_instructions as instructions
    import box_agent.session_log as session_log

    session = directory_session
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    target = candidate / "data.txt"
    target.write_text("not yet authorized", encoding="utf-8")
    log = session.agent.session_log
    old_engine = session.permission_engine
    old_snapshot = session.project_instructions.snapshot
    before = log.path.read_bytes()
    entered, release = threading.Event(), threading.Event()

    if phase == "instruction_candidate":
        load = instructions._InstructionLoader.load

        def prepare(loader):
            snapshot = load(loader)
            entered.set()
            assert release.wait(5)
            return snapshot

        monkeypatch.setattr(instructions._InstructionLoader, "load", prepare)
    else:
        write = session_log.run_session_write

        async def waiting_write(*args, **kwargs):
            entered.set()
            return await write(*args, **kwargs)

        monkeypatch.setattr(session_log, "run_session_write", waiting_write)
        await log._write_lock.acquire()

    task = asyncio.create_task(add_session_directories(session, [str(candidate)]))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        task.cancel()
        if phase == "waiting_writer":
            log._write_lock.release()
        await asyncio.gather(task, return_exceptions=True)

    assert session.permission_engine is session.agent._input_permission_engine is old_engine
    assert session_directories(session) == session.agent._input_allowed_directories == ()
    assert session.plugin_session.resources.context.options.extra_allowed_directories == ()
    assert session.project_instructions.allowed_roots == (session.agent.workspace_dir,)
    assert session.project_instructions.snapshot is old_snapshot
    assert log.path.read_bytes() == before
    assert not getattr(session, "_host_configuration_busy", False)
    with pytest.raises(ValueError, match="outside_session_workspace"):
        await session.add_user_input(UserInput(({"type": "resource_link", "uri": target.as_uri(), "name": target.name},)))


async def test_cancelled_directory_commit_publishes_instructions_before_accepting_input(
    directory_session, tmp_path, monkeypatch,
):
    session = directory_session
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "AGENTS.md").write_text("SHARED_DIRECTORY_RULE", encoding="utf-8")
    imported = shared / "policy.md"
    imported.write_text("SHARED_IMPORT_RULE", encoding="utf-8")
    (session.agent.workspace_dir / "AGENTS.md").write_text(f'@"{imported.as_posix()}"', encoding="utf-8")
    target = shared / "data.txt"
    target.write_text("shared payload", encoding="utf-8")
    old_engine = session.permission_engine
    runtime = session.project_instructions
    old_snapshot = runtime.snapshot
    log = session.agent.session_log
    written, release = threading.Event(), threading.Event()
    record = SessionService.record_metadata

    def hold_after_write(log, values):
        record(log, values)
        if values.get("extra_allowed_directories"):
            written.set()
            assert release.wait(5)

    monkeypatch.setattr(SessionService, "record_metadata", staticmethod(hold_after_write))
    task = asyncio.create_task(add_session_directories(session, [str(shared)]))
    try:
        assert await asyncio.to_thread(written.wait, 5)
        assert session.permission_engine is old_engine
        assert session_directories(session) == session.agent._input_allowed_directories == ()
        assert runtime.allowed_roots == (session.agent.workspace_dir,)
        assert runtime.snapshot is old_snapshot
        with pytest.raises(RuntimeError, match="not available for input"):
            await session.add_user_input(UserInput.text("input while directory commit is pending"))
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert session.permission_engine is session.agent._input_permission_engine
    assert session.permission_engine is not old_engine
    assert all(session.agent.tools[name]._perm is session.permission_engine
               for name in ("read_file", "write_file", "bash"))
    assert session_directories(session) == session.agent._input_allowed_directories == (str(shared),)
    assert session.plugin_session.resources.context.options.extra_allowed_directories == (str(shared),)
    assert runtime is session.agent.project_instructions
    assert runtime.allowed_roots == (session.agent.workspace_dir, shared)
    assert "SHARED_IMPORT_RULE" in runtime.snapshot.prompt
    assert "SHARED_DIRECTORY_RULE" not in runtime.snapshot.prompt
    durable_events = [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()]
    durable_metadata = [event["data"] for event in durable_events if event.get("type") == "cli/metadata"]
    assert durable_metadata[-1]["extra_allowed_directories"] == [str(shared)]
    assert not session._host_configuration_busy
    assert "shared payload" in (await session.agent.tools["read_file"].execute(path=str(target))).content
    value = prepare_input(f'@"{target}"', session.agent.workspace_dir,
                          extra_allowed_directories=session_directories(session))
    await session.add_user_input(value)
    assert session.agent.messages[-1].input_facts["context"]["files"][0]["path"] == str(target)
    projected = await project_request_messages(session.agent.messages, runtime=runtime)
    assert any(message.role == "system" and "SHARED_DIRECTORY_RULE" in message.content for message in projected)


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
