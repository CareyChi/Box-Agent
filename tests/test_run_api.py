from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from box_agent.agent_service import AgentService
from box_agent.agent import Agent, AgentRunOptions
from box_agent.agent_session import AgentSession
from box_agent.api import ControlCommand, RunRequest
from box_agent.events import ContentEvent, DoneEvent, StopReason, TokenUsageEvent
from box_agent.input_preparation import prepare_user_input
from box_agent.schema import Message


class _FakeAgent:
    accepted_input = Agent.accepted_input

    def __init__(self) -> None:
        self.messages: list[Message] = []
        self._accepted_inputs = {}
        self.workspace_dir = "."
        self.session_log = None

    def add_user_message(self, content, *, input_facts=None) -> None:
        text = content if isinstance(content, str) else content.user_text
        self.messages.append(Message(role="user", content=text, input_facts=input_facts))


class _FakeSession:
    def __init__(self) -> None:
        self.agent = _FakeAgent()
        self.cancelled = False
        self.inject_queue: asyncio.Queue[object] = asyncio.Queue()
        self.started = asyncio.Event()
        self.options = None

    async def add_user_input(self, value, *, input_facts, _command_invocation,
                             _explicit_skill_invocation, _submit_hook):
        assert _command_invocation is None
        assert not _explicit_skill_invocation
        record, images = prepare_user_input(value, self.agent.workspace_dir)
        assert not images
        record["policy"].update(input_facts["policy"])
        self.agent.add_user_message(value, input_facts=record)

    def build_run_options(self, **overrides: object) -> AgentRunOptions:
        self.options = AgentRunOptions(llm=None, **overrides)
        return self.options

    async def run_events(self, *, options=None):
        self.started.set()
        self.options = options
        yield ContentEvent(content="working")
        yield TokenUsageEvent(total_tokens=7)
        yield DoneEvent(
            stop_reason=StopReason.END_TURN,
            final_content="finished",
        )

    def request_cancel(self) -> None:
        self.cancelled = True


@pytest.mark.asyncio
async def test_shared_run_commands_use_the_same_injection_deduplication(tmp_path):
    from box_agent.injections import InjectionManager

    release = asyncio.Event()

    class InjectionSession(_FakeSession):
        async def run_events(self, *, options=None):
            await release.wait()
            async for event in super().run_events(options=options):
                yield event

    session = InjectionSession()
    session.agent = Agent(llm_client=None, system_prompt="injection lifecycle fixture",
                          tools=[], workspace_dir=str(tmp_path), enable_builtin_tools=False)
    session.inject_queue = InjectionManager()
    try:
        handle = await AgentService().start(
            RunRequest(run_id="run-1", session_id="session-1", user_message="work"),
            session=session,
        )
        try:
            command = ControlCommand.inject_message("extra", injection_id="same-id")
            await handle.send(command)
            await handle.send(command)
            assert session.inject_queue.qsize() == 1
            release.set()
            await handle.result()
        finally:
            release.set()
            await handle.aclose()
    finally:
        await session.agent.aclose()


@pytest.mark.asyncio
async def test_agent_service_start_exposes_events_commands_and_result() -> None:
    session = _FakeSession()
    request = RunRequest(
        run_id="run-1",
        session_id="session-1",
        user_message="Do the work",
    )

    handle = await AgentService().start(request, session=session)
    await handle.send(ControlCommand.cancel())
    await handle.send(
        ControlCommand.inject_message("Keep going", injection_id="injection-1")
    )

    events = [event async for event in handle.events()]
    result = await handle.result()

    assert [message.content for message in session.agent.messages] == ["Do the work"]
    assert session.options.session_id == "session-1"
    assert session.options.turn_id == "run-1"
    assert session.options.current_turn_text == "Do the work"
    assert session.cancelled is True
    assert await session.inject_queue.get() == {
        "id": "injection-1",
        "content": "Keep going",
    }
    assert [event.sequence for event in events] == [1, 2, 3]
    assert [event.payload for event in events] == [
        ContentEvent(content="working"),
        TokenUsageEvent(total_tokens=7),
        DoneEvent(stop_reason=StopReason.END_TURN, final_content="finished"),
    ]
    assert result.run_id == "run-1"
    assert result.status == "completed"
    assert result.final_content == "finished"
    assert result.usage == {"total_tokens": 7}


def test_control_command_rejects_empty_injected_message() -> None:
    with pytest.raises(ValueError, match="message"):
        ControlCommand.inject_message(" ")


def test_control_command_builds_pause_resume_and_permission_response() -> None:
    assert ControlCommand.pause().to_dict() == {"kind": "pause", "request_id": None, "payload": {}}
    assert ControlCommand.resume().to_dict() == {"kind": "resume", "request_id": None, "payload": {}}
    assert ControlCommand.permission_response(
        "permission-1", approved=True,
    ).to_dict() == {
        "kind": "permission_response",
        "request_id": "permission-1",
        "payload": {"approved": True},
    }


@pytest.mark.asyncio
async def test_start_runs_without_an_event_consumer() -> None:
    session = _FakeSession()
    handle = await AgentService().start(
        RunRequest("run-2", "session-2", "Start immediately"),
        session=session,
    )

    await asyncio.wait_for(session.started.wait(), timeout=0.1)
    result = await handle.result()

    assert result.final_content == "finished"


def test_run_request_and_commands_are_json_serializable() -> None:
    request = RunRequest("run-3", "session-3", "Work", metadata={"origin": "sdk"})
    command = ControlCommand.inject_message("More work", injection_id="injection-3")

    assert json.loads(json.dumps(request.to_dict())) == {
        "run_id": "run-3",
        "session_id": "session-3",
        "user_message": "Work",
        "metadata": {"origin": "sdk"},
    }
    assert json.loads(json.dumps(command.to_dict())) == {
        "kind": "inject_message",
        "request_id": "injection-3",
        "payload": {"content": "More work"},
    }


@pytest.mark.asyncio
async def test_run_can_continue_existing_history_without_adding_a_message() -> None:
    session = _FakeSession()
    session.agent.add_user_message("Already staged by the host")

    handle = await AgentService().start(
        RunRequest("continued-run", "session-1", None), session=session,
    )
    await handle.result()

    assert [message.content for message in session.agent.messages] == ["Already staged by the host"]
    assert session._run_handle is handle


@pytest.mark.asyncio
async def test_closing_handle_settles_active_run_and_closes_its_stream() -> None:
    closed = asyncio.Event()

    class WaitingSession(_FakeSession):
        async def run_events(self, *, options=None):
            try:
                self.started.set()
                yield ContentEvent(content="working")
                await asyncio.Event().wait()
            finally:
                closed.set()

    session = WaitingSession()
    handle = await AgentService().start(
        RunRequest("close-run", "session-1", "Work"), session=session,
    )
    await session.started.wait()

    await handle.aclose()

    assert closed.is_set()
    assert not handle.is_active
    assert (await handle.result()).status == "cancelled"


@pytest.mark.asyncio
async def test_closing_handle_after_done_preserves_completed_result() -> None:
    cleaning = asyncio.Event()

    class ClosingSession(_FakeSession):
        async def run_events(self, *, options=None):
            try:
                yield DoneEvent(stop_reason=StopReason.END_TURN, final_content="finished")
            finally:
                cleaning.set()
                await asyncio.Event().wait()

    handle = await AgentService().start(
        RunRequest("close-after-done", "session", "Work"), session=ClosingSession(),
    )
    result_waiter = asyncio.create_task(handle.result())
    await cleaning.wait()

    await handle.aclose()

    result = await result_waiter
    assert result.status == "completed"
    assert result.final_content == "finished"


class _SessionAgent(Agent):
    def __init__(self):
        super().__init__(llm_client=None, system_prompt="run lifecycle fixture", tools=[],
                         workspace_dir=str(Path.home()), enable_builtin_tools=False)

    def default_run_options(self):
        return AgentRunOptions(llm=None)

    async def run_events(self, *, options):
        running = await options.run_control.checkpoint() if options.run_control else True
        reason = StopReason.CANCELLED if not running or options.is_cancelled() else StopReason.END_TURN
        yield DoneEvent(stop_reason=reason, final_content="finished")


@pytest.mark.asyncio
async def test_busy_start_preserves_history_and_current_handle():
    session = AgentSession(agent=_SessionAgent())
    service = AgentService()
    first = await service.start(RunRequest("first", "session", "accepted"), session=session)
    await first.send(ControlCommand.pause())
    try:
        # A second start must also be rejected before the runner's first step.
        for _ in range(2):
            with pytest.raises(RuntimeError, match="active run"):
                await service.start(RunRequest("second", "session", "rejected"), session=session)
            assert [message.content for message in session.agent.messages if message.role == "user"] == ["accepted"]
            assert session.run_handle is first
            await asyncio.sleep(0)
    finally:
        await first.aclose()


@pytest.mark.asyncio
async def test_cancelled_session_can_run_again_and_old_handle_cannot_control_it():
    session = AgentSession(agent=_SessionAgent())
    service = AgentService()
    first = await service.start(RunRequest("first", "session", "first"), session=session)
    await first.cancel()
    assert (await first.result()).status == "cancelled"
    second = await service.start(RunRequest("second", "session", "second"), session=session)
    for command in (ControlCommand.cancel(), ControlCommand.inject_message("stale")):
        with pytest.raises(RuntimeError, match="active run"):
            await first.send(command)
    assert session.inject_queue.empty()
    assert (await second.result()).status == "completed"


@pytest.mark.asyncio
async def test_closed_session_rejects_start_without_appending_message():
    session = AgentSession(agent=_SessionAgent())
    await session.aclose()
    with pytest.raises(RuntimeError, match="closed"):
        await AgentService().start(RunRequest("run", "session", "rejected"), session=session)
    assert all(message.role != "user" for message in session.agent.messages)


@pytest.mark.asyncio
async def test_session_close_settles_a_run_before_its_first_step():
    session = AgentSession(agent=_SessionAgent())
    handle = await AgentService().start(RunRequest("run", "session", "work"), session=session)
    await session.aclose()
    assert not handle.is_active
    assert (await handle.result()).status == "cancelled"


@pytest.mark.asyncio
async def test_legacy_stream_cannot_steal_a_reserved_protocol_run():
    session = AgentSession(agent=_SessionAgent())
    handle = await AgentService().start(RunRequest("run", "session", "work"), session=session)
    try:
        with pytest.raises(RuntimeError, match="active run"):
            await anext(session.run_events())
        assert (await handle.result()).status == "completed"
    finally:
        await handle.aclose()


@pytest.mark.asyncio
async def test_terminal_run_rejects_commands_while_cleanup_is_pending():
    cleaning = asyncio.Event()
    finish_cleanup = asyncio.Event()

    class ClosingAgent(_SessionAgent):
        async def run_events(self, *, options):
            try:
                yield DoneEvent(stop_reason=StopReason.END_TURN, final_content="done")
            finally:
                cleaning.set()
                await finish_cleanup.wait()

    session = AgentSession(agent=ClosingAgent())
    handle = await AgentService().start(RunRequest("run", "session", "work"), session=session)
    await cleaning.wait()
    try:
        with pytest.raises(RuntimeError, match="active run"):
            await handle.send(ControlCommand.inject_message("too late"))
        assert session.inject_queue.empty()
    finally:
        finish_cleanup.set()
        await handle.result()


@pytest.mark.asyncio
@pytest.mark.parametrize("mismatch", ["run", "store"])
async def test_foreign_permission_broker_rejects_start_without_changing_session(mismatch):
    from box_agent.run_control import PermissionBroker
    from box_agent.tools.permissions import GrantStore

    session = AgentSession(agent=_SessionAgent(), grant_store=GrantStore())
    original_handle = session.run_handle
    original_messages = list(session.agent.messages)
    broker = PermissionBroker(
        run_id="different" if mismatch == "run" else "run",
        grant_store=GrantStore() if mismatch == "store" else session.grant_store,
        on_request=lambda _: None,
    )
    with pytest.raises(ValueError, match="different"):
        await AgentService().start(
            RunRequest("run", "session", "rejected"), session=session,
            options=session.build_run_options(permission_negotiator=broker),
        )
    assert session.agent.messages == original_messages
    assert session.run_handle is original_handle


@pytest.mark.asyncio
async def test_start_preserves_cancellation_of_an_enclosing_host_turn():
    session = AgentSession(agent=_SessionAgent(), turn_active=True, cancelled=True)
    handle = await AgentService().start(RunRequest("run", "session"), session=session)
    assert (await handle.result()).status == "cancelled"
    assert session.cancelled


def test_run_result_carries_the_last_accepted_execution_result():
    """SDK and CLI read the model's own verdict from the shared RunResult."""
    import json

    from box_agent.events import DoneEvent, ToolCallResult
    from box_agent.run_result import RunResultCollector
    from box_agent.events import StopReason

    collector = RunResultCollector("run-1")
    report = {"type": "execution_result", "version": 1, "outcome": "blocked", "summary": "no browser"}
    collector.collect(ToolCallResult("c1", "report_execution_result", True, "ok", raw_output=report))
    # A rejected report never overrides the accepted one.
    collector.collect(ToolCallResult(
        "c2", "report_execution_result", False, "", error="invalid",
        raw_output={"type": "execution_result", "outcome": "completed"},
    ))
    # Other tools' raw output is ignored.
    collector.collect(ToolCallResult("c3", "bash", True, "", raw_output={"type": "artifact"}))
    collector.collect(DoneEvent(final_content="done", stop_reason=StopReason.END_TURN))

    result = collector.result
    assert result is not None
    assert result.execution_result["outcome"] == "blocked"
    assert json.loads(json.dumps(result.to_dict()))["execution_result"]["summary"] == "no browser"


def test_run_result_without_report_has_no_execution_result():
    from box_agent.events import DoneEvent
    from box_agent.run_result import RunResultCollector
    from box_agent.events import StopReason

    collector = RunResultCollector("run-2")
    collector.collect(DoneEvent(final_content="done", stop_reason=StopReason.END_TURN))
    assert collector.result.execution_result is None


def stop_command_barrier(tmp_path):
    from tests.test_command_hooks import command_script

    ready, release = tmp_path / "stop-ready", tmp_path / "stop-release"
    command = command_script(tmp_path,
        "import json,sys,time\nfrom pathlib import Path\n"
        "event=json.load(sys.stdin)\n"
        f"Path({str(ready)!r}).touch()\n"
        f"while not Path({str(release)!r}).exists():\n"
        "    time.sleep(0.01)\n",
        "stop admission")
    return command, ready, release


async def wait_for_command_barrier(ready, running):
    async def wait():
        while not ready.exists() and not running.done():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), 4)
    assert ready.exists(), "the real command Hook did not reach its input barrier"


@pytest.mark.parametrize("entrypoint", ["sdk", "cli", "local_reply"])
@pytest.mark.parametrize("cancelled", [False, True])
async def test_stop_wait_preserves_input_owned_by_the_current_run(
    tmp_path, monkeypatch, entrypoint, cancelled,
):
    from box_agent.api.input import UserInput
    from box_agent.injections import asubmit_user_input
    from tests.test_command_hooks import definition
    from tests.test_project_services import TextModel, controller_for, open_session

    command, ready, release = stop_command_barrier(tmp_path)
    model = TextModel()
    session, _, workspace = await open_session(
        tmp_path, monkeypatch, model=model, settings={"hooks": definition("Stop", command)},
    )
    handle = await AgentService().start(
        RunRequest("stop-run", session.agent.session_id, user_message="Complete the fixture task."),
        session=session,
    )
    running = asyncio.create_task(handle.result())
    try:
        await wait_for_command_barrier(ready, running)
        before = set(session.inject_queue._statuses)
        if entrypoint == "sdk":
            await handle.send(ControlCommand.inject_message("Late additional input.", injection_id="late-input"))
        elif entrypoint == "cli":
            await controller_for(session, workspace).during_run("/steer Late additional input.")
        else:
            receipt = await asubmit_user_input(
                UserInput.text("Local question.", input_id="late-input"),
                agent=session.agent, queue=session.inject_queue, local_reply="Local answer.",
            )
            assert receipt["status"] == "pending"
        identifier, = set(session.inject_queue._statuses) - before
        assert session.inject_queue.status(identifier).value == "pending"
        if cancelled:
            await handle.send(ControlCommand.cancel())
        release.touch()
        result = await asyncio.wait_for(running, 5)
        if cancelled:
            assert result.status == "cancelled"
            assert len(model.calls) == 1
            assert session.inject_queue.status(identifier).value != "injected"
        else:
            assert result.status == "completed"
            assert session.inject_queue.status(identifier).value == "injected"
            if entrypoint == "local_reply":
                assert len(model.calls) == 1
                assert any(message.role == "assistant" and message.content == "Local answer."
                           for message in session.agent.messages)
            else:
                assert len(model.calls) == 2
                assert any("Late additional input." in message.content for message in model.calls[1])
        assert not session.command_hooks._tasks
    finally:
        release.touch()
        if not running.done():
            await handle.aclose()
        await asyncio.gather(running, return_exceptions=True)
        await session.aclose()
