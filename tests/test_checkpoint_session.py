"""File checkpoint ownership through managed Session and terminal entry points."""

import asyncio
from dataclasses import fields
import json
from types import SimpleNamespace

import pytest

from box_agent.agent_session import AgentSession
from box_agent.agent import Agent
from box_agent.api import RunRequest
from box_agent.agent_service import AgentService
from box_agent.cli_commands import CommandController
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.events import DoneEvent, ErrorEvent, StopReason, ToolCallResult
from box_agent.schema import FunctionCall, StreamEvent, ToolCall
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.tools.file_tools import WriteTool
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
