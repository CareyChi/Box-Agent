"""File checkpoint ownership through managed Session and terminal entry points."""

import asyncio
import base64
from dataclasses import fields
import json
import shlex
import sys
from types import SimpleNamespace

import pytest

from box_agent.agent_session import AgentSession
from box_agent.agent import Agent
from box_agent.api import RunRequest, UserInput
from box_agent.agent_service import AgentService
from box_agent.cli_commands import CommandController
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.events import DoneEvent, ErrorEvent, StopReason, ToolCallResult
from box_agent.schema import FunctionCall, Message, StreamEvent, ToolCall
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog, SessionLogDurabilityError
from box_agent.tools.bash_tool import BashTool
from box_agent.tools.file_tools import WriteTool
from box_agent.tools.skill_execution_env import bind_user_source_text
from tests.test_bash_background_output import make_shell, manager


class ScriptedModel:
    model = "checkpoint-fixture"
    context_window = 64_000
    max_output_tokens = 1_000

    def __init__(self, actions):
        self.actions = list(actions)
        self.requests = []

    @staticmethod
    def estimate_text_tokens(text):
        return (len(text) + 3) // 4

    async def generate_stream(self, messages, **kwargs):
        self.requests.append((messages, kwargs))
        action = self.actions.pop(0)
        if isinstance(action, BaseException):
            raise action
        if isinstance(action, asyncio.Event):
            await action.wait()
            action = "finished"
        if isinstance(action, tuple):
            name, arguments = action
            yield StreamEvent(type="finish", finish_reason="tool_calls", tool_calls=[ToolCall(
                id=f"fixture-{len(self.requests)}", type="function",
                function=FunctionCall(name=name, arguments=arguments),
            )])
        else:
            yield StreamEvent(type="text", delta=action)
            yield StreamEvent(type="finish", finish_reason="stop")


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))


def config_at(workspace):
    return Config(
        llm=LLMConfig(api_key="fictional", model="checkpoint-fixture"),
        agent=AgentConfig(enable_memory=False,
            enable_memory_extraction=False, goal_autopilot_enabled=False,
            tool_interface_version=1, max_steps=6),
        tools=ToolsConfig(enable_mcp=False, enable_skills=False, allow_full_access=True),
    )


async def open_session(workspace, log, model, *, enabled=True, resume=False, tools=None):
    return await AgentSession.open(
        config=config_at(workspace),
        options=SessionOptions(workspace_dir=workspace, code_checkpoints=enabled,
                               resume_session_log=resume),
        host=HostBindings(llm_client=model, tools=tools if tools is not None else [WriteTool(str(workspace))],
                          system_prompt="Follow the requested task.", session_log=log),
    )


async def complete(session, text="Apply the requested change"):
    await session.add_user_input(text)
    return [event async for event in session.run_events(options=session.build_run_options(logger=None))]


def test_checkpoint_option_is_opt_in_and_keyword_only():
    field = next(field for field in fields(SessionOptions) if field.name == "code_checkpoints")
    assert field.kw_only and field.default is False
    options = SessionOptions("workspace", None, False, "python")
    assert options.profile == "python" and options.code_checkpoints is False


async def test_enabled_checkpoint_requires_durable_log_before_model_setup(tmp_path):
    model = ScriptedModel([])
    with pytest.raises(ValueError, match="code_checkpoints.*SessionLog"):
        await open_session(tmp_path, None, model)
    assert model.requests == []


@pytest.mark.parametrize("enabled", [False, True])
async def test_managed_turn_capture_and_code_restore_preserve_conversation(tmp_path, enabled):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = workspace / "中文.txt"
    path.write_bytes("before\n原文".encode())
    log = SessionLog.create(tmp_path / "sessions", session_id="managed-checkpoint", cwd=workspace)
    model = ScriptedModel([("write_file", {"path": path.name, "content": "after\n新文"}), "saved"])
    session = await open_session(workspace, log, model, enabled=enabled)
    try:
        events = await complete(session)
        assert not [event for event in events if isinstance(event, ErrorEvent)]
        assert [event.stop_reason for event in events if isinstance(event, DoneEvent)] == [StopReason.END_TURN]
        assert path.read_text(encoding="utf-8") == "after\n新文"
        assert session.code_checkpoints is session.agent.code_checkpoints
        if not enabled:
            assert session.code_checkpoints is None
            return
        listed = await session.code_checkpoints.list()
        checkpoint, = listed["checkpoints"]
        assert checkpoint["state"] == "ready", checkpoint
        users = [message.content for message in session.agent.messages
                 if message.role == "user" and message.source != "runtime"]
        result = await SessionService(log.path.parent.parent).checkpoints(session, action="restore", mode="code")
        assert result["state"] == "restored" and result["mode"] == "code"
        assert path.read_bytes() == "before\n原文".encode()
        assert [message.content for message in session.agent.messages if message.role == "user"
                and message.source != "runtime"] == users
        assert len([event for event in log.events if event["type"] == "turn/start"]) == 1
    finally:
        await session.aclose()
        log.close()


async def test_reopen_loads_capture_and_fork_has_no_parent_code_history(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    root = tmp_path / "sessions"
    service = SessionService(root)
    log = SessionLog.create(root, session_id="checkpoint-original", cwd=workspace)
    model = ScriptedModel([("write_file", {"path": "created.txt", "content": "created"}), "saved"])
    session = await open_session(workspace, log, model)
    try:
        await complete(session)
        listed = await session.code_checkpoints.list()
        fork_id = service.fork(log, new_id="checkpoint-fork")
    finally:
        await session.aclose()
        log.close()
    fork_log = service.open(fork_id, cwd=workspace)
    fork = await open_session(workspace, fork_log, ScriptedModel([]), resume=True)
    try:
        assert (await fork.code_checkpoints.list())["checkpoints"] == []
        unavailable = await service.checkpoints(fork, action="restore", mode="code")
        assert unavailable["state"] == "unavailable" and unavailable["code"]
        assert (workspace / "created.txt").read_text() == "created"
    finally:
        await fork.aclose()
        fork_log.close()
    log = service.open("checkpoint-original", cwd=workspace)
    session = await open_session(workspace, log, ScriptedModel([]), resume=True)
    try:
        assert [row["id"] for row in (await session.code_checkpoints.list())["checkpoints"]] == [
            row["id"] for row in listed["checkpoints"]]
        result = await service.checkpoints(session, action="restore", mode="both")
        assert result["state"] == "restored" and result["mode"] == "both"
        assert not (workspace / "created.txt").exists()
        assert not [message for message in session.agent.messages
                    if message.role == "user" and message.source != "runtime"]
    finally:
        await session.aclose()
        log.close()


async def test_child_writes_share_parent_checkpoint_and_restore_without_child_history(tmp_path):
    from box_agent.tools.sub_agent_tool import SubAgentTool

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = workspace / "child.txt"
    path.write_bytes(b"original")
    model = ScriptedModel([
        ("sub_agent", {"task": "Replace child.txt", "allowed_tools": ["write_file"]}),
        ("write_file", {"path": "child.txt", "content": "child change"}),
        "child finished", "parent finished",
    ])
    writer = WriteTool(str(workspace))
    child = SubAgentTool(llm=model, parent_tools={writer.name: writer}, workspace_dir=str(workspace))
    log = SessionLog.create(tmp_path / "sessions", session_id="child-checkpoint", cwd=workspace)
    session = await open_session(workspace, log, model, tools=[writer, child])
    try:
        events = await complete(session)
        assert not [event for event in events if isinstance(event, ErrorEvent)]
        assert path.read_bytes() == b"child change"
        checkpoint, = (await session.code_checkpoints.list())["checkpoints"]
        assert checkpoint["state"] == "ready", checkpoint
        result = await SessionService(tmp_path / "sessions").checkpoints(session, action="restore", mode="code")
        assert result["state"] == "restored"
        assert path.read_bytes() == b"original"
        assert len([event for event in log.events if event["type"] == "turn/start"]) == 1
    finally:
        await session.aclose()
        log.close()


async def test_cancellation_settles_capture_before_next_turn(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = workspace / "cancelled.txt"
    path.write_bytes(b"before")
    model = ScriptedModel([("write_file", {"path": path.name, "content": "committed"}), asyncio.Event(), "next turn"])
    log = SessionLog.create(tmp_path / "sessions", session_id="cancelled-checkpoint", cwd=workspace)
    session = await open_session(workspace, log, model)
    handle = None
    try:
        handle = await AgentService().start(RunRequest("first", "cancelled-checkpoint", "write then wait"), session=session)

        async def started_wait():
            while len(model.requests) < 2:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(started_wait(), 5)
        await handle.aclose()
        assert (await handle.result()).status == "cancelled"
        assert path.read_bytes() == b"committed"
        captured = await session.code_checkpoints.list()
        checkpoint, = captured["checkpoints"]
        assert checkpoint["state"] == "ready", checkpoint
        await complete(session, "new independent turn")
        assert len((await session.code_checkpoints.list())["checkpoints"]) == 2
        result = await SessionService(tmp_path / "sessions").checkpoints(
            session, action="restore", mode="code", turns=2,
        )
        assert result["state"] == "restored" and path.read_bytes() == b"before"
    finally:
        if handle is not None:
            await handle.aclose()
        await session.aclose()
        log.close()


async def test_external_checkpoint_owner_keeps_receipts_and_marks_local_capture_unavailable(tmp_path):
    from box_agent.tools.file_change_receipts import (
        ChangeCheckpointTarget, reset_change_checkpoint, set_change_checkpoint,
    )

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = workspace / "external.txt"
    path.write_bytes(b"before")
    checkpoint_root = tmp_path / "external-checkpoint"
    checkpoint_root.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="external-owner", cwd=workspace)
    model = ScriptedModel([("write_file", {"path": path.name, "content": "after"}), "saved"])
    session = await open_session(workspace, log, model)
    target = ChangeCheckpointTarget(checkpoint_root, workspace)
    token = set_change_checkpoint(target)
    try:
        await complete(session)
        assert path.read_bytes() == b"after" and target.recorded_paths
        checkpoint, = (await session.code_checkpoints.list())["checkpoints"]
        assert checkpoint["state"] == "unavailable"
        assert "external-checkpoint" in json.dumps(checkpoint)
        assert any(item.is_file() for item in checkpoint_root.rglob("*"))
    finally:
        reset_change_checkpoint(token)
        await session.aclose()
        log.close()


@pytest.mark.parametrize("arguments", [[], ["conversation"]])
async def test_conversation_rewind_leaves_captured_workspace_change(tmp_path, arguments):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = workspace / "unchanged-by-history.txt"
    path.write_bytes(b"before")
    log = SessionLog.create(tmp_path / "sessions", session_id="conversation-only", cwd=workspace)
    session = await open_session(workspace, log, ScriptedModel([
        ("write_file", {"path": path.name, "content": "retained"}), "saved",
    ]))
    try:
        await complete(session)
        controller = object.__new__(CommandController)
        controller.session = session
        controller.sessions = SessionService(tmp_path / "sessions")
        controller.session_id = "conversation-only"
        result = await controller._session("/rewind", arguments)
        assert result.resume == ("conversation-only" if not arguments else None)
        assert path.read_bytes() == b"retained"
        assert not [message for message in session.agent.messages
                    if message.role == "user" and message.source != "runtime"]
    finally:
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["list", "code", "conversation", "both"])
async def test_rewind_modes_route_to_shared_service_without_session_reopen(tmp_path, mode, capsys):
    controller = object.__new__(CommandController)
    controller.session = object()
    calls = []

    async def checkpoints(session, **kwargs):
        assert session is controller.session
        calls.append(kwargs)
        return {"state": "ready" if mode == "list" else "restored", "mode": mode}

    controller.sessions = SimpleNamespace(checkpoints=checkpoints)
    result = await controller._session("/rewind", [mode] if mode == "list" else [mode, "2"])
    assert result.handled and result.resume is None
    assert calls == ([{"action": "list"}] if mode == "list" else
                     [{"action": "restore", "mode": mode, "turns": 2}])
    assert json.loads(capsys.readouterr().out)["mode"] == mode


@pytest.mark.parametrize("mode", ["default", "conversation", "both"])
async def test_history_restore_owns_input_admission_through_commit(tmp_path, monkeypatch, mode):
    from box_agent import session_history

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="restore-admission", cwd=workspace)
    session = await open_session(workspace, log, ScriptedModel(["old answer"]))
    reached, release = asyncio.Event(), asyncio.Event()
    original = session_history.prepare_agent_history_revision
    task = None

    async def prepare(agent, revision):
        result = await original(agent, revision)
        reached.set()
        await release.wait()
        return result

    try:
        await complete(session, "old input")
        monkeypatch.setattr(session_history, "prepare_agent_history_revision", prepare)
        service = SessionService(tmp_path / "sessions")
        restore = (service.rewind(session) if mode == "default" else
                   service.checkpoints(session, action="restore", mode=mode))
        task = asyncio.create_task(restore)
        await asyncio.wait_for(reached.wait(), 5)
        assert session._host_configuration_busy and not session.turn_active
        value = UserInput.text("new input", input_id="concurrent-input")
        with pytest.raises(RuntimeError, match="session is not available for input"):
            await session.add_user_input(value)
        assert session.agent.accepted_input(value) is None
        assert not log.has_committed_input(value.input_id)
        assert not any((event["data"].get("input_facts") or {}).get("id") == value.input_id
                       for event in log.events if event["type"] == "user/message")
        release.set()
        result = await asyncio.wait_for(task, 5)
        if mode != "default":
            assert result["state"] == "restored"
        assert not session._host_configuration_busy
        assert not [message for message in session.agent.messages
                    if message.role == "user" and message.source != "runtime"]
        await session.add_user_input(value)
        assert session.agent.accepted_input(value) is not None
        assert log.has_committed_input(value.input_id)
    finally:
        release.set()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["default", "conversation", "both", "code"])
async def test_history_restore_rebinds_actual_subprocess_user_source(tmp_path, mode, capsys):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="restore-source", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace))
    session = await open_session(workspace, log, ScriptedModel(["first answer", "second answer"]), tools=[bash])
    try:
        for text in ("Retained original request.", "Discarded second request."):
            session.source_text = bind_user_source_text(session.agent.tools, session.source_text, text)
            await complete(session, text)
        controller = object.__new__(CommandController)
        controller.session = session
        controller.sessions = SessionService(tmp_path / "sessions")
        controller.session_id = log.header["id"]
        result = await controller._session("/rewind", [] if mode == "default" else [mode, "1"])
        assert result.resume == (log.header["id"] if mode == "default" else None)
        if mode != "default":
            assert json.loads(capsys.readouterr().out)["state"] == "restored"
        expected = ["Retained original request."]
        if mode == "code":
            expected.append("Discarded second request.")
        assert session.source_text == "\n\n".join(expected)
        replacement = "Replacement request."
        session.source_text = bind_user_source_text(session.agent.tools, session.source_text, replacement)
        await session.add_user_input(replacement)
        expected.append(replacement)
        script = workspace / "read_source.py"
        script.write_text("import base64, json, os\n"
                          "print(json.dumps(base64.b64decode(os.environ['BOX_AGENT_SOURCE_TEXT_B64']).decode()))\n",
                          encoding="utf-8")
        if bash.is_windows and bash._bundled_win_bash is None:
            executable, script_path = sys.executable.replace("'", "''"), str(script).replace("'", "''")
            command = f"& '{executable}' '{script_path}'"
        else:
            command = shlex.join([sys.executable, str(script)])
        child = await bash.execute(command)
        assert child.success and child.exit_code == 0, child
        assert json.loads(child.stdout) == "\n\n".join(expected)
        assert [message.content for message in session.agent.messages
                if message.role == "user" and message.source != "runtime"] == expected
    finally:
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["default", "conversation", "both"])
@pytest.mark.parametrize("phase", ["preparing", "activated"])
async def test_cancelled_history_restore_keeps_source_with_committed_revision(tmp_path, monkeypatch, mode, phase):
    from box_agent import session_control, session_history

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="restore-cancel-source", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace))
    session = await open_session(workspace, log, ScriptedModel(["first answer", "second answer"]), tools=[bash])
    reached, release = asyncio.Event(), asyncio.Event()
    task = None

    if phase == "preparing":
        owner, name = session_history, "prepare_agent_history_revision"
    elif mode == "both":
        owner, name = session.code_checkpoints, "restore"
    else:
        owner, name = session_control, "revise_agent_history"
    original = getattr(owner, name)

    async def pause(*args, **kwargs):
        result = await original(*args, **kwargs)
        reached.set()
        await release.wait()
        return result

    try:
        for text in ("Retained input", "Discarded input"):
            session.source_text = bind_user_source_text(session.agent.tools, session.source_text, text)
            await complete(session, text)
        revision = log.current_revision()
        monkeypatch.setattr(owner, name, pause)
        service = SessionService(tmp_path / "sessions")
        restore = (service.rewind(session) if mode == "default" else
                   service.checkpoints(session, action="restore", mode=mode))
        task = asyncio.create_task(restore)
        await asyncio.wait_for(reached.wait(), 5)
        assert session._host_configuration_busy
        assert (log.current_revision() != revision) is (phase == "activated")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert task.cancelled() and not session._host_configuration_busy
        expected = "Retained input" if phase == "activated" else "Retained input\n\nDiscarded input"
        assert session.source_text == expected
        assert base64.b64decode(bash._subprocess_env["BOX_AGENT_SOURCE_TEXT_B64"]).decode() == expected
        assert "\n\n".join(message.content for message in session.agent.messages
                            if message.role == "user" and message.source != "runtime") == expected
    finally:
        release.set()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["conversation", "both"])
async def test_failed_history_durability_does_not_rebind_user_source(tmp_path, monkeypatch, mode):
    from box_agent import session_log

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="restore-source-failed", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace))
    session = await open_session(workspace, log, ScriptedModel(["answer"]), tools=[bash])
    original = session_log._timed_fsync

    def fail_revision(fd):
        if log.current_revision() != "initial":
            raise OSError("history durability failed")
        return original(fd)

    try:
        session.source_text = bind_user_source_text(session.agent.tools, "", "Retain on failure")
        await complete(session, "Retain on failure")
        monkeypatch.setattr(session_log, "_timed_fsync", fail_revision)
        restore = SessionService(tmp_path / "sessions").checkpoints(session, action="restore", mode=mode)
        if mode == "conversation":
            with pytest.raises(SessionLogDurabilityError, match="session log flush failed") as caught:
                await restore
            assert isinstance(caught.value.__cause__, OSError)
            assert str(caught.value.__cause__) == "history durability failed"
        else:
            assert (await restore)["state"] == "recovery_required"
        assert log.failed and not session._host_configuration_busy
        assert session.source_text == "Retain on failure"
        assert base64.b64decode(bash._subprocess_env["BOX_AGENT_SOURCE_TEXT_B64"]).decode() == session.source_text
        assert [message.content for message in session.agent.messages
                if message.role == "user" and message.source != "runtime"] == ["Retain on failure"]
    finally:
        monkeypatch.setattr(session_log, "_timed_fsync", original)
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["conversation", "both"])
async def test_history_restore_sources_use_original_inputs_before_compaction(tmp_path, monkeypatch, mode):
    from tests.test_command_entrypoints import define

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    define(workspace, body="Expanded command template @docs:fixture://source $ARGUMENTS")
    log = SessionLog.create(tmp_path / "sessions", session_id="restore-original-source", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace))
    session = await open_session(workspace, log, ScriptedModel(["answer"] * 5), tools=[bash])
    reads = []

    async def read_resource(server, uri):
        reads.append((server, uri))
        return {"contents": [{"uri": uri, "mimeType": "text/plain", "text": "Remote content is not a user instruction"}]}

    try:
        await complete(session, "Cleared old input")
        session.agent.clear_history()
        monkeypatch.setattr(session.agent.project_mcp, "read_resource", read_resource)
        retained = ["Retained user original", "/task-fixture raw arguments", "Read @docs:fixture://source"]
        structured = UserInput(({"type": "text", "text": "Host-rendered selection"},), context={
            "input_context": {"schemaVersion": 1, "userRequest": retained[0],
                              "appshot": {"text": "Captured reference is not a user instruction"}}},
                              input_id="structured-input")
        values = (structured, UserInput.text(retained[1], input_id="command-input"),
                  UserInput.text(retained[2], input_id="resource-input"))
        for value, source in zip(values, retained):
            session.source_text = bind_user_source_text(session.agent.tools, session.source_text, source)
            await complete(session, value)
        assert reads == [("docs", "fixture://source"), ("docs", "fixture://source")]
        log.replace_surface([Message(role="user", source="runtime", content="Synthetic compacted summary")],
                            turn=4, step=1)
        log.flush()
        session.agent.restore_session_projection(log.replay())
        session.source_text = bind_user_source_text(session.agent.tools, session.source_text, "Discarded input")
        await complete(session, "Discarded input")
        result = await SessionService(tmp_path / "sessions").checkpoints(session, action="restore", mode=mode)
        assert result["state"] == "restored"
        assert session.source_text == "\n\n".join(retained)
        assert base64.b64decode(bash._subprocess_env["BOX_AGENT_SOURCE_TEXT_B64"]).decode() == session.source_text
        assert session.agent.messages[1].content == "Synthetic compacted summary"
        assert "Cleared old input" not in session.source_text
        assert "Discarded input" not in session.source_text
        assert "Expanded command template" not in session.source_text
        assert "Remote content" not in session.source_text
        event_count = log.event_count
        for value in values:
            assert session.agent.accepted_input(value)["fingerprint"] == value.fingerprint()
            await session.add_user_input(value)
        assert log.event_count == event_count
        assert reads == [("docs", "fixture://source"), ("docs", "fixture://source")]
    finally:
        await session.aclose()
        log.close()


async def test_committed_restore_source_tracks_history_when_live_activation_fails(tmp_path, monkeypatch):
    from box_agent import session_history

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="restore-source-live-failed", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace))
    session = await open_session(workspace, log, ScriptedModel(["first answer", "second answer"]), tools=[bash])

    def fail_activation(agent, prepared):
        raise ValueError("live activation failed")

    try:
        for text in ("Retained input", "Discarded input"):
            session.source_text = bind_user_source_text(session.agent.tools, session.source_text, text)
            await complete(session, text)
        monkeypatch.setattr(session_history, "activate_agent_history_revision", fail_activation)
        result = await SessionService(tmp_path / "sessions").checkpoints(session, action="restore", mode="both")
        assert result["state"] == "recovery_required"
        assert any("live activation failed" in warning for warning in result["warnings"])
        assert session.agent._session_surface_replay_failed and not log.failed
        assert session.source_text == "Retained input"
        assert base64.b64decode(bash._subprocess_env["BOX_AGENT_SOURCE_TEXT_B64"]).decode() == session.source_text
        assert [message.content for message in log.replay().messages
                if message.role == "user" and message.source != "runtime"] == ["Retained input"]
    finally:
        await session.aclose()
        log.close()


def test_legacy_resource_facts_without_original_text_do_not_become_user_source(tmp_path):
    from box_agent.input_preparation import prepare_user_input
    from box_agent.session_control import _restored_user_source_text

    log = SessionLog.create(tmp_path / "sessions", session_id="legacy-resource-source", cwd=tmp_path)
    ordinary, _ = prepare_user_input("Retained ordinary input", tmp_path)
    legacy, _ = prepare_user_input("Expanded remote resource body", tmp_path)
    legacy["mcpResources"] = [{"server": "docs", "uri": "fixture://source", "contents": [
        {"type": "text", "text": "Expanded remote resource body"}]}]
    try:
        log.append_unlogged_messages([
            Message(role="user", content="Retained ordinary input", input_facts=ordinary),
            Message(role="user", content="Expanded remote resource body", input_facts=legacy),
        ], turn=1, step=0)
        log.flush()
        assert _restored_user_source_text(log) == "Retained ordinary input"
    finally:
        log.close()


async def test_tool_turn_context_is_unique_inherited_and_keeps_provider_identity(monkeypatch):
    from box_agent import runtime
    from box_agent.tools.model_tool_context import (
        current_model_tool_context, reset_model_tool_context, set_model_tool_context,
    )

    observed, closed, calls = [], [], []

    async def core(**kwargs):
        calls.append(dict(kwargs))
        observed.append(current_model_tool_context())
        try:
            yield "event"
        finally:
            closed.append(current_model_tool_context())

    monkeypatch.setattr(runtime, "_run_agent_loop", core)
    llm = SimpleNamespace(model="fixture", max_output_tokens=1000)
    for unused in range(2):
        events = runtime.run_agent_loop(llm=llm, session_id="same-session", turn_id="")
        assert await asyncio.create_task(anext(events)) == "event"
        assert current_model_tool_context() is None
        await asyncio.create_task(events.aclose())
        assert current_model_tool_context() is None
    assert observed[0].turn_id and observed[0].turn_id != observed[1].turn_id
    assert closed == observed
    assert all(call["turn_id"] == "" and call["session_id"] == "same-session" for call in calls)
    token = set_model_tool_context(model="parent", max_output_tokens=1000,
                                   session_id="parent-session", turn_id="parent-tool-turn")
    try:
        child = runtime.run_agent_loop(llm=llm)
        assert await asyncio.create_task(anext(child)) == "event"
        await asyncio.create_task(child.aclose())
        assert observed[-1].turn_id == closed[-1].turn_id == "parent-tool-turn"
        assert observed[-1].session_id == "parent-session"
        assert "turn_id" not in calls[-1] and "session_id" not in calls[-1]
        assert current_model_tool_context().model == "parent"
    finally:
        reset_model_tool_context(token)


async def test_sdk_without_model_metadata_resets_polling_for_each_actual_turn(tmp_path, manager):
    from box_agent.tools.bash_tool import BashOutputTool
    from box_agent.tools.model_tool_context import current_model_tool_context, current_tool_turn_context

    shell = make_shell()
    manager.add(shell)
    scripted = ScriptedModel([
        *(("bash_output", {"bash_id": shell.bash_id}),) * 4, "first finished",
        *(("bash_output", {"bash_id": shell.bash_id}),) * 4, "second finished",
    ])
    scopes = []

    class ModelWithoutMetadata:
        estimate_text_tokens = staticmethod(ScriptedModel.estimate_text_tokens)

        async def generate_stream(self, messages, **kwargs):
            assert current_model_tool_context() is None
            scopes.append(current_tool_turn_context())
            async for event in scripted.generate_stream(messages, **kwargs):
                yield event

    agent = Agent(ModelWithoutMetadata(), "Follow the task.", [BashOutputTool("owner")],
                  workspace_dir=tmp_path, enable_builtin_tools=False)
    try:
        for text in ("first turn", "second turn"):
            await agent.aadd_user_input(text)
            events = [event async for event in agent.run_events()]
            results = [event.content for event in events if isinstance(event, ToolCallResult)]
            assert len(results) == 4, events
            assert "Three consecutive checks" in results[2]
            assert "Three consecutive checks" not in results[0] and len(results[3]) <= 160
            assert current_model_tool_context() is current_tool_turn_context() is None
        assert all(scope is not None and scope.turn_id for scope in scopes)
        assert len({scope.turn_id for scope in scopes[:5]}) == 1
        assert len({scope.turn_id for scope in scopes[5:]}) == 1
        assert scopes[0].turn_id != scopes[-1].turn_id
    finally:
        await agent.aclose()


@pytest.mark.parametrize("termination", ["close", "cancel", "error"])
async def test_missing_model_metadata_scope_is_released_on_all_exit_paths(monkeypatch, termination):
    from box_agent import runtime
    from box_agent.tools.model_tool_context import current_model_tool_context, current_tool_turn_context

    started = asyncio.Event()
    seen = []

    async def core(**kwargs):
        assert current_model_tool_context() is None
        try:
            seen.append(current_tool_turn_context())
            yield "ready"
            if termination == "error":
                raise RuntimeError("fixture failure")
            started.set()
            await asyncio.Event().wait()
        finally:
            seen.append(current_tool_turn_context())

    monkeypatch.setattr(runtime, "_run_agent_loop", core)
    events = runtime.run_agent_loop(llm=object(), session_id="metadata-free")
    assert await asyncio.create_task(anext(events)) == "ready"
    if termination == "close":
        await asyncio.create_task(events.aclose())
    else:
        async def drive():
            try:
                await anext(events)
            finally:
                assert current_model_tool_context() is current_tool_turn_context() is None

        task = asyncio.create_task(drive())
        if termination == "cancel":
            await started.wait()
            task.cancel()
        with pytest.raises(asyncio.CancelledError if termination == "cancel" else RuntimeError):
            await task
        await events.aclose()
    assert seen[0] == seen[-1] and seen[0].session_id == "metadata-free" and seen[0].turn_id
    assert current_model_tool_context() is current_tool_turn_context() is None
