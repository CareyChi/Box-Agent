"""Checkpoint restores keep input admission and live user provenance coherent."""

import asyncio
import base64
from copy import deepcopy
import json
import threading

import pytest

from box_agent.api.input import UserInput
from box_agent.cli_commands import CommandController
from box_agent.schema import Message
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.tools.bash_tool import BashTool
from box_agent.tools.file_tools import WriteTool
from box_agent.tools.skill_execution_env import bind_user_source_text
from tests.test_checkpoint_session import ScriptedModel, complete, open_session
from tests.test_terminal_shell import python_command


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))


def bind_source(session, text):
    session.source_text = bind_user_source_text(session.agent.tools, session.source_text, text)


def decoded_source(bash):
    return base64.b64decode(bash._subprocess_env["BOX_AGENT_SOURCE_TEXT_B64"]).decode("utf-8")


def controller_for(session, root):
    controller = object.__new__(CommandController)
    controller.session = session
    controller.sessions = SessionService(root)
    controller.session_id = session.agent.session_log.header["id"]
    return controller


async def child_source(bash):
    result = await bash.execute(python_command(
        "import base64,json,os; "
        "print(json.dumps(base64.b64decode(os.environ['BOX_AGENT_SOURCE_TEXT_B64']).decode('utf-8')))"
    ))
    assert result.success and result.exit_code == 0, result
    assert result.stderr == ""
    return json.loads(result.stdout)


def input_events(log, input_id):
    return [event for event in log.events if event["type"] == "user/message"
            and (event["data"].get("input_facts") or {}).get("id") == input_id]


@pytest.mark.parametrize("mode", ["conversation", "code", "both"])
@pytest.mark.parametrize("completion", ["success", "error", "cancel"])
async def test_restore_admission_gate_rejects_before_facts_and_releases(
    tmp_path, monkeypatch, mode, completion,
):
    import box_agent.session_history as history

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="admission", cwd=workspace)
    session = await open_session(workspace, log, ScriptedModel(["first answer"]))
    entered, release = asyncio.Event(), asyncio.Event()
    restoring = None
    original = (history.prepare_agent_history_revision if mode == "conversation"
                else session.code_checkpoints.prepare_restore)

    async def pause_after_prepare(*args, **kwargs):
        prepared = await original(*args, **kwargs)
        entered.set()
        await release.wait()
        if completion == "error":
            raise OSError("fixture restore preparation failed")
        return prepared

    try:
        bind_source(session, "first request")
        await complete(session, "first request")
        before = log.events
        if mode == "conversation":
            monkeypatch.setattr(history, "prepare_agent_history_revision", pause_after_prepare)
        else:
            monkeypatch.setattr(session.code_checkpoints, "prepare_restore", pause_after_prepare)
        service = SessionService(tmp_path / "sessions")
        restoring = asyncio.create_task(service.checkpoints(session, action="restore", mode=mode))
        await asyncio.wait_for(entered.wait(), 5)
        blocked = UserInput.text("must remain unaccepted during restore", input_id="blocked-input")
        with pytest.raises(RuntimeError, match="session is not available for input"):
            await session.add_user_input(blocked)
        assert session.agent.accepted_input(blocked) is None
        assert not log.has_committed_input(blocked.input_id)
        assert input_events(log, blocked.input_id) == []
        assert log.events == before
        assert session.source_text == "first request"
        if completion == "cancel":
            restoring.cancel()
            with pytest.raises(asyncio.CancelledError):
                await restoring
        else:
            release.set()
            if completion == "error":
                with pytest.raises(OSError, match="fixture restore preparation failed"):
                    await restoring
            else:
                assert (await restoring)["state"] == "restored"
        assert not session._host_configuration_busy
        if completion != "success":
            assert log.events == before
            assert session.source_text == "first request"
        await session.add_user_input(blocked)
        assert session.agent.accepted_input(blocked) is not None
        assert log.has_committed_input(blocked.input_id)
        assert len(input_events(log, blocked.input_id)) == 1
    finally:
        release.set()
        if restoring is not None:
            await asyncio.gather(restoring, return_exceptions=True)
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["conversation", "code", "both"])
async def test_controller_restore_rebinds_next_real_skill_process(tmp_path, mode, capsys):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="source", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace), allow_full_access=True,
                    runtime_env={"BOX_AGENT_BUNDLED_BASH": ""})
    session = await open_session(workspace, log, ScriptedModel(["first answer", "second answer"]), tools=[bash])
    try:
        retained, removed, replacement = "Retained original request.", "Discarded second request.", "Replacement request."
        for text in (retained, removed):
            bind_source(session, text)
            await complete(session, text)
        controller = controller_for(session, tmp_path / "sessions")
        outcome = await controller._session("/rewind", [mode, "1"])
        assert outcome.handled and outcome.resume is None and controller.session is session
        assert json.loads(capsys.readouterr().out)["state"] == "restored"
        expected = "\n\n".join((retained, removed)) if mode == "code" else retained
        assert session.source_text == expected
        assert decoded_source(bash) == expected
        assert [message.content for message in session.agent.messages
                if message.role == "user" and message.source == "user"] == (
                    [retained, removed] if mode == "code" else [retained]
                )
        bind_source(session, replacement)
        await session.add_user_input(replacement)
        assert await child_source(bash) == expected + "\n\n" + replacement
    finally:
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["conversation", "both"])
async def test_restore_sources_use_effective_original_facts_after_compaction(tmp_path, mode):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    commands = workspace / ".box-agent" / "commands"
    commands.mkdir(parents=True)
    (commands / "source-note.md").write_text("Expanded template must not become user source: $ARGUMENTS", encoding="utf-8")
    log = SessionLog.create(tmp_path / "sessions", session_id="original-facts", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace), allow_full_access=True,
                    runtime_env={"BOX_AGENT_BUNDLED_BASH": ""})
    writer = WriteTool(str(workspace))
    session = await open_session(workspace, log, ScriptedModel([
        ("write_file", {"path": "tool-produced.txt", "content": "tool-created content"}),
        "generated answer", "discarded answer",
    ]), tools=[bash, writer])
    try:
        legacy = "Retained legacy request."
        original = "Retained original facts."
        supplement = "Retained supplementary facts."
        command = "/source-note Keep these command arguments."
        session.agent.messages.append(Message(role="user", content=legacy))
        session.agent._persist_unlogged_messages(turn=1, step=0)
        log.flush()
        request = UserInput(({"type": "text", "text": "host-rendered input"},), context={
            "input_context": {"schemaVersion": 1, "userRequest": original,
                              "appshot": {"text": "captured reference text"}},
        }, input_id="retained-structured")
        await session.add_user_input(request)
        await session.add_user_input(UserInput.text(supplement, input_id="retained-supplement"))
        await session.add_user_input(UserInput.text("Refused request.", input_id="local-reply"),
                                     input_facts={"policy": {"local_reply": "This request was refused."}})
        await complete(session, command)
        session.agent.messages.append(Message(role="user", source="runtime", content="synthetic continuation"))
        session.agent._persist_unlogged_messages(turn=1, step=1)
        log.flush()
        log.replace_surface([Message(role="user", source="runtime", content="synthetic summary")], turn=1, step=2)
        log.flush()
        session.agent.restore_session_projection(log.replay())
        assert original not in str([message.content for message in session.agent.messages])
        for text in (legacy, original, supplement, command, "Discarded request."):
            bind_source(session, text)
        await complete(session, "Discarded request.")
        result = await SessionService(tmp_path / "sessions").checkpoints(session, action="restore", mode=mode)
        assert result["state"] == "restored"
        expected = "\n\n".join((legacy, original, supplement, command))
        assert session.source_text == expected
        assert decoded_source(bash) == expected
        assert await child_source(bash) == expected
        assert session.agent.accepted_input(request) is not None
        assert log.has_committed_input("retained-supplement")
        assert [message.content for message in session.agent.messages
                if message.role == "user" and message.source == "user"] == []
        assert any(message.content == "synthetic summary" for message in session.agent.messages)
    finally:
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["conversation", "both"])
async def test_committed_restore_cancellation_activates_source_before_releasing_gate(
    tmp_path, monkeypatch, mode,
):
    import box_agent.session_history as history

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="cancelled-source", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace), allow_full_access=True,
                    runtime_env={"BOX_AGENT_BUNDLED_BASH": ""})
    session = await open_session(workspace, log, ScriptedModel(["first answer", "second answer"]), tools=[bash])
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    restoring = None
    original_commit = history.commit_history_revision
    env_updates = []
    original_update = bash.update_runtime_env

    def pause_after_durable_commit(*args, **kwargs):
        original_commit(*args, **kwargs)
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5), "restore commit was not released"

    def observe_update(values):
        env_updates.append(dict(values))
        original_update(values)

    try:
        for text in ("Retained request.", "Discarded request."):
            bind_source(session, text)
            await complete(session, text)
        monkeypatch.setattr(history, "commit_history_revision", pause_after_durable_commit)
        monkeypatch.setattr(bash, "update_runtime_env", observe_update)
        controller = controller_for(session, tmp_path / "sessions")
        restoring = asyncio.create_task(controller._session("/rewind", [mode, "1"]))
        await asyncio.wait_for(entered.wait(), 5)
        assert log.current_revision() != "initial"
        assert [message.content for message in log.replay().messages
                if message.role == "user" and message.source == "user"] == ["Retained request."]
        assert session.source_text == "Retained request.\n\nDiscarded request."
        assert env_updates == []
        assert restoring.cancel()
        await asyncio.sleep(0)
        assert not restoring.done()
        blocked = UserInput.text("blocked after commit", input_id="blocked-after-commit")
        with pytest.raises(RuntimeError, match="session is not available for input"):
            await session.add_user_input(blocked)
        assert input_events(log, blocked.input_id) == []
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(restoring, 5)
        assert not session._host_configuration_busy
        assert session.source_text == "Retained request."
        assert decoded_source(bash) == "Retained request."
        assert len(env_updates) == 1
        assert [message.content for message in session.agent.messages
                if message.role == "user" and message.source == "user"] == ["Retained request."]
        bind_source(session, "Next request.")
        await session.add_user_input("Next request.")
        assert await child_source(bash) == "Retained request.\n\nNext request."
    finally:
        release.set()
        if restoring is not None:
            await asyncio.gather(restoring, return_exceptions=True)
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["conversation", "both"])
async def test_bound_turn_restore_keeps_real_supplement_and_excludes_runtime_continuation(tmp_path, mode):
    from box_agent.agent_service import AgentService
    from box_agent.api import ControlCommand, RunRequest
    from box_agent.injections import InjectionKind, MessageInjection

    entered, release = asyncio.Event(), asyncio.Event()

    class PausedModel(ScriptedModel):
        async def generate_stream(self, messages, **kwargs):
            if not self.requests:
                entered.set()
                await release.wait()
            async for event in super().generate_stream(messages, **kwargs):
                yield event

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="bound-supplement", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace), allow_full_access=True,
                    runtime_env={"BOX_AGENT_BUNDLED_BASH": ""})
    model = PausedModel(["first answer", "supplement answer", "discarded answer"])
    session = await open_session(workspace, log, model, tools=[bash])
    running = None
    try:
        value = UserInput.text("Retained bound request.", input_id="retained-turn")
        # ACP persists its outer binding before entering the shared run service.
        log.append("turn/binding", {"turn_id": value.input_id, "input_fingerprint": value.fingerprint()})
        log.flush()
        handle = await AgentService().start(
            RunRequest("retained-turn", log.header["id"], user_input=value), session=session,
        )
        running = asyncio.create_task(handle.result())
        await asyncio.wait_for(entered.wait(), 5)
        await handle.send(ControlCommand.inject_message("Retained real supplement.", injection_id="real-supplement"))
        session.inject_queue.put_nowait(MessageInjection(InjectionKind.TASK_CONTINUATION, "Synthetic task continuation"))
        release.set()
        assert (await asyncio.wait_for(running, 5)).status == "completed"
        assert len(model.requests) == 2
        assert log.has_turn_binding("retained-turn")
        assert log.has_committed_input("real-supplement")
        supplement, = [message for _, message, _ in log.history_messages()
                       if (message.input_facts or {}).get("id") == "real-supplement"]
        assert supplement.source == "user" and supplement.input_facts["kind"] == "user_supplement"
        synthetic, = [message for _, message, _ in log.history_messages()
                      if message.content == "Synthetic task continuation"]
        assert synthetic.source == "runtime"
        for text in ("Retained bound request.", "Retained real supplement.", "Discarded request."):
            bind_source(session, text)
        await complete(session, "Discarded request.")
        result = await SessionService(tmp_path / "sessions").checkpoints(session, action="restore", mode=mode)
        assert result["state"] == "restored"
        assert session.source_text == "Retained bound request.\n\nRetained real supplement."
        assert decoded_source(bash) == session.source_text
        assert "Synthetic task continuation" not in session.source_text
        assert log.has_committed_input("real-supplement")
    finally:
        release.set()
        if running is not None:
            await asyncio.gather(running, return_exceptions=True)
        await session.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["conversation", "both"])
async def test_source_activation_callback_failure_is_not_retried_by_restore_finalizer(tmp_path, monkeypatch, mode):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="source-callback-failure", cwd=workspace)
    bash = BashTool(workspace_dir=str(workspace), allow_full_access=True,
                    runtime_env={"BOX_AGENT_BUNDLED_BASH": ""})
    session = await open_session(workspace, log, ScriptedModel(["first answer", "second answer"]), tools=[bash])
    calls = []
    failure = ValueError("source activation callback failed")

    def fail_source_update():
        calls.append(log.current_revision())
        raise failure

    try:
        for text in ("Retained request.", "Discarded request."):
            bind_source(session, text)
            await complete(session, text)
        monkeypatch.setattr(session, "_restore_user_source_text", fail_source_update)
        restoring = SessionService(tmp_path / "sessions").checkpoints(session, action="restore", mode=mode)
        if mode == "conversation":
            with pytest.raises(ValueError) as caught:
                await restoring
            assert caught.value is failure
        else:
            result = await restoring
            assert result["state"] == "recovery_required"
            assert any("source activation callback failed" in warning for warning in result["warnings"])
            assert session.agent._session_surface_replay_failed
        assert calls == [log.current_revision()] and calls[0] != "initial"
        assert not log.failed and not session._host_configuration_busy
        assert [message.content for message in log.replay().messages
                if message.role == "user" and message.source == "user"] == ["Retained request."]
        assert session.source_text == "Retained request.\n\nDiscarded request."
    finally:
        await session.aclose()
        log.close()


@pytest.fixture
async def completed_source_session(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="source-fallback-failure", cwd=workspace)
    session = await open_session(workspace, log, ScriptedModel(["first answer", "second answer"]))
    try:
        for text in ("Retained request.", "Discarded request."):
            bind_source(session, text)
            await complete(session, text)
        yield session, log
    finally:
        await session.aclose()
        log.close()


def linked_failures(error):
    pending, found = [error], {}
    while pending:
        current = pending.pop()
        if current is None or id(current) in found:
            continue
        found[id(current)] = current
        pending.extend((current.__cause__, current.__context__))
    return tuple(found.values())


def source_failures(source_type):
    activation = ValueError("live activation failed before source publication")
    source = source_type("source publication failed")
    activation.__cause__ = OSError("activation cause")
    activation.__context__ = RuntimeError("activation context")
    source.__cause__ = OSError("source cause")
    source.__context__ = RuntimeError("source context")
    return activation, source, (activation.__cause__, activation.__context__,
                                source.__cause__, source.__context__)


@pytest.mark.parametrize("mode", ["conversation", "both"])
@pytest.mark.parametrize("source_type", [ValueError, asyncio.CancelledError])
async def test_restore_source_fallback_keeps_original_cancellation(
    completed_source_session, tmp_path, monkeypatch, mode, source_type,
):
    import box_agent.session_history as history

    session, log = completed_source_session
    service = SessionService(tmp_path / "sessions")
    activation, source, diagnostics = source_failures(source_type)
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    original_commit = history.commit_history_revision
    original_operation = service._rewind if mode == "conversation" else session.code_checkpoints.restore
    primary, delivered, source_calls = [], [], []

    def pause_after_commit(*args, **kwargs):
        original_commit(*args, **kwargs)
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5), "restore commit was not released"

    def fail_activation(*args):
        raise activation

    def fail_source():
        source_calls.append(log.current_revision())
        raise source

    async def capture_operation(*args, **kwargs):
        try:
            return await original_operation(*args, **kwargs)
        except BaseException as error:
            primary.append(error)
            raise

    async def restore():
        try:
            return await service.checkpoints(session, action="restore", mode=mode)
        except BaseException as error:
            delivered.append(error)
            raise

    monkeypatch.setattr(history, "commit_history_revision", pause_after_commit)
    monkeypatch.setattr(history, "activate_agent_history_revision", fail_activation)
    monkeypatch.setattr(session, "_restore_user_source_text", fail_source)
    monkeypatch.setattr(service if mode == "conversation" else session.code_checkpoints,
                        "_rewind" if mode == "conversation" else "restore", capture_operation)
    restoring = asyncio.create_task(restore())
    try:
        await asyncio.wait_for(entered.wait(), 5)
        assert log.current_revision() != "initial"
        assert restoring.cancel("owning restore cancellation")
        await asyncio.sleep(0)
        assert not restoring.done()
        release.set()
        with pytest.raises(asyncio.CancelledError) as caught:
            await asyncio.wait_for(restoring, 5)
        assert restoring.cancelled()
        assert len(primary) == len(delivered) == 1
        assert isinstance(primary[0], asyncio.CancelledError)
        assert delivered[0] is primary[0]
        graph = linked_failures(caught.value)
        assert primary[0] in graph and source in graph
        assert all(error in graph for error in diagnostics[2:])
        if mode == "conversation":
            assert activation in graph and all(error in graph for error in diagnostics[:2])
        else:
            operations = (await session.code_checkpoints.list())["operations"]
            assert operations[-1]["state"] == "recovery_required"
            assert any("live activation failed" in warning for warning in operations[-1]["warnings"])
        assert source_calls == [log.current_revision()]
        assert not session._host_configuration_busy and not log.failed
    finally:
        release.set()
        await asyncio.gather(restoring, return_exceptions=True)


@pytest.mark.parametrize("source_type", [ValueError, asyncio.CancelledError])
async def test_restore_source_fallback_keeps_all_primary_error_diagnostics(
    completed_source_session, tmp_path, monkeypatch, source_type,
):
    import box_agent.session_history as history

    session, log = completed_source_session
    activation, source, diagnostics = source_failures(source_type)
    calls = []

    def fail_activation(*args):
        raise activation

    def fail_source():
        calls.append(log.current_revision())
        try:
            raise diagnostics[3]
        except RuntimeError:
            raise source

    monkeypatch.setattr(history, "activate_agent_history_revision", fail_activation)
    monkeypatch.setattr(session, "_restore_user_source_text", fail_source)
    expected = activation if source_type is ValueError else source
    with pytest.raises(type(expected)) as caught:
        await SessionService(tmp_path / "sessions").checkpoints(session, action="restore", mode="conversation")
    assert caught.value is expected
    graph = linked_failures(caught.value)
    assert activation in graph and source in graph
    assert all(error in graph for error in diagnostics)
    assert calls == [log.current_revision()] and calls[0] != "initial"
    assert not session._host_configuration_busy and not log.failed


@pytest.mark.parametrize("source_type", [ValueError, asyncio.CancelledError, KeyboardInterrupt, SystemExit])
async def test_restore_source_fallback_preserves_recovery_result_and_control_flow(
    completed_source_session, tmp_path, monkeypatch, source_type,
):
    import box_agent.session_history as history

    session, log = completed_source_session
    activation, source, _ = source_failures(source_type)
    original_restore = session.code_checkpoints.restore
    snapshots, calls = [], []

    def fail_activation(*args):
        raise activation

    def fail_source():
        calls.append(log.current_revision())
        raise source

    async def capture_result(*args, **kwargs):
        result = await original_restore(*args, **kwargs)
        snapshots.append(deepcopy(result))
        return result

    monkeypatch.setattr(history, "activate_agent_history_revision", fail_activation)
    monkeypatch.setattr(session, "_restore_user_source_text", fail_source)
    monkeypatch.setattr(session.code_checkpoints, "restore", capture_result)
    operation = SessionService(tmp_path / "sessions").checkpoints(session, action="restore", mode="both")
    if source_type is ValueError:
        result = await operation
        assert result["warnings"] == snapshots[0]["warnings"] + [
            "USER_SOURCE_RESTORE_FAILED: source publication failed",
        ]
        assert {key: value for key, value in result.items() if key != "warnings"} == {
            key: value for key, value in snapshots[0].items() if key != "warnings"
        }
    else:
        with pytest.raises(source_type) as caught:
            await operation
        assert caught.value is source
    assert len(snapshots) == 1 and snapshots[0]["state"] == "recovery_required"
    assert any("LIVE_RESTORE_FAILED: live activation failed" in warning for warning in snapshots[0]["warnings"])
    assert calls == [log.current_revision()] and calls[0] != "initial"
    assert session.agent._session_surface_replay_failed and not log.failed
    assert not session._host_configuration_busy
