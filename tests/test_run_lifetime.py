"""Finished runs release execution inputs while preserving host-facing state."""

import asyncio
from contextlib import aclosing, closing
import gc
from pathlib import Path
from types import SimpleNamespace
import threading
import weakref

import pytest

from box_agent.agent_run import AgentRunHandle
from box_agent.agent_service import AgentService
from box_agent.api import ControlCommand, RunRequest
from box_agent.api.input import UserInput
from box_agent.events import ContentEvent, DoneEvent, StopReason
from box_agent.run_control import RunControl
from box_agent.session_log import SessionLog
from tests.test_project_services import open_session


@pytest.mark.asyncio
async def test_session_close_joins_input_cleanup_without_waiting_for_caller_finally(tmp_path, monkeypatch):
    session, _, _ = await open_session(tmp_path, monkeypatch)
    preparing, cleaning, release, cleaned, caller_finally = (asyncio.Event() for _ in range(5))
    end_states = []
    original_dispatch = session.command_hooks.dispatch

    async def pause_input(record, images):
        preparing.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await release.wait()
            cleaned.set()

    async def dispatch(event, payload, **kwargs):
        if event == "SessionEnd":
            end_states.append(cleaned.is_set())
        return await original_dispatch(event, payload, **kwargs)

    monkeypatch.setattr(session.agent, "_prepare_input_attachments", pause_input)
    monkeypatch.setattr(session.command_hooks, "dispatch", dispatch)
    value = UserInput.text("pending input", input_id="not-accepted")

    async def submit():
        try:
            await session.add_user_input(value)
        finally:
            caller_finally.set()
            await session.aclose()

    pending = asyncio.create_task(submit())
    closer = None
    try:
        await asyncio.wait_for(preparing.wait(), 2)
        closer = asyncio.create_task(session.aclose())
        await asyncio.wait_for(cleaning.wait(), 2)
        assert not session._closed and not closer.done() and not pending.done()
        assert not caller_finally.is_set() and not end_states
        release.set()
        results = await asyncio.wait_for(asyncio.gather(pending, closer, return_exceptions=True), 3)
        assert isinstance(results[0], asyncio.CancelledError) and results[1] is None
        assert caller_finally.is_set() and session._closed
        assert end_states == [True]
        assert session.agent.accepted_input(value) is None
        assert not any(message.role == "user" for message in session.agent.messages)
        assert session._input_preparation_task is None and session._input_preparation_finished is None
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, *([closer] if closer else []), return_exceptions=True)
        await session.aclose()


@pytest.mark.asyncio
async def test_session_close_waits_for_accepted_input_write_to_settle(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    with closing(SessionLog.create(tmp_path / "logs", session_id="fixture-session", cwd=work)) as log:
        session, _, _ = await open_session(tmp_path, monkeypatch, session_log=log)
        committed = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        original_add = session.agent.add_user_message
        value = UserInput.text("committed input", input_id="accepted-before-close")

        def pause_after_commit(*args, **kwargs):
            original_add(*args, **kwargs)
            loop.call_soon_threadsafe(committed.set)
            assert release.wait(4)

        monkeypatch.setattr(session.agent, "add_user_message", pause_after_commit)
        pending = asyncio.create_task(session.add_user_input(value))
        closer = None
        try:
            await asyncio.wait_for(committed.wait(), 2)
            assert session.agent.accepted_input(value) is not None
            closer = asyncio.create_task(session.aclose())
            await asyncio.sleep(0)
            assert session._closing and not session._closed
            assert not closer.done() and not pending.done()
            release.set()
            results = await asyncio.wait_for(asyncio.gather(pending, closer, return_exceptions=True), 3)
            assert isinstance(results[0], asyncio.CancelledError) and results[1] is None
            assert session._closed and not session._preparing_input
            accepted = [message for message in log.replay().messages
                        if (message.input_facts or {}).get("id") == value.input_id]
            assert len(accepted) == 1 and accepted[0].content == value.user_text
            assert session.agent.accepted_input(value) is not None
        finally:
            release.set()
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending, *([closer] if closer else []), return_exceptions=True)
            await session.aclose()


@pytest.fixture
def without_cyclic_gc():
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


class _Payload:
    pass


@pytest.mark.asyncio
@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_cleanup_blocks_only_reuse_of_the_old_session_objects(cleanup_fails):
    release = asyncio.Event()

    class Session:
        cancelled = False

        def __init__(self):
            self.agent = SimpleNamespace(workspace_dir="same-workspace")

        def build_run_options(self, **kwargs):
            return kwargs

        async def run_events(self, *, options):
            yield DoneEvent(stop_reason=StopReason.CANCELLED, final_content=options["turn_id"])

    async def cleanup():
        await release.wait()
        if cleanup_fails:
            raise RuntimeError("cleanup failed")

    service = AgentService()
    session_a, session_b = Session(), Session()
    control = RunControl()
    control.retain_cleanup_task(asyncio.create_task(cleanup()))
    first = await service.start(RunRequest("first", "a"), session=session_a, control=control)
    try:
        assert (await first.result()).status == "cancelled"
        with pytest.raises(RuntimeError, match="unconfirmed run cleanup"):
            await service.start(RunRequest("unsafe-reuse", "a", user_message="next"), session=session_a)
        second = await service.start(RunRequest("independent", "b"), session=session_b)
        assert (await second.result()).final_content == "independent"
        release.set()
        assert await control.wait_cleanup(timeout=1)
        if cleanup_fails:
            with pytest.raises(RuntimeError, match="unconfirmed run cleanup"):
                await service.start(RunRequest("failed-cleanup", "a"), session=session_a)
        else:
            resumed = await service.start(RunRequest("after-cleanup", "a"), session=session_a)
            assert (await resumed.result()).final_content == "after-cleanup"
    finally:
        release.set()
        await control.wait_cleanup(timeout=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_abandoned_active_run_releases_inputs_and_keeps_outcome(
    without_cyclic_gc, cleanup_fails,
):
    references = []
    waiting, closed = asyncio.Event(), asyncio.Event()

    async def provider():
        local = _Payload()
        references.append(weakref.ref(local))
        try:
            yield ContentEvent(content="started")
            waiting.set()
            await asyncio.Event().wait()
        finally:
            closed.set()
            if cleanup_fails:
                raise ValueError("cleanup failed")

    state = object()
    handle = AgentRunHandle.for_run(state=state, run_id="abandoned", events_factory=provider)
    async with aclosing(handle.events()) as events:
        assert (await anext(events)).payload.content == "started"
        await asyncio.wait_for(waiting.wait(), 1)
    result = await handle.result()
    await asyncio.sleep(0)

    assert closed.is_set()
    assert references[0]() is None
    assert handle.state is state
    assert await handle.result() is result
    assert result.status == ("failed" if cleanup_fails else "cancelled")
    assert result.error["type"] == ("ValueError" if cleanup_fails else "CancelledError")
    if cleanup_fails:
        assert result.error["message"] == "cleanup failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("close_before_start", [False, True])
async def test_finished_handle_releases_factory_but_keeps_result_and_state(
    without_cyclic_gc, close_before_start,
):
    calls = []

    class Factory:
        async def __call__(self):
            calls.append(True)
            yield DoneEvent(stop_reason=StopReason.END_TURN, final_content="saved answer")

    state = SimpleNamespace(agent=object())
    factory = Factory()
    reference = weakref.ref(factory)
    handle = AgentRunHandle.for_run(state=state, run_id="first", events_factory=factory)
    del factory
    if close_before_start:
        async with handle:
            pass
    result = await handle.result()
    await handle.aclose()
    await asyncio.sleep(0)

    assert reference() is None
    assert calls == ([] if close_before_start else [True])
    assert result.status == ("cancelled" if close_before_start else "completed")
    assert await handle.result() is result
    assert handle.state is state and handle.agent is state.agent
    assert not handle.is_active


@pytest.mark.asyncio
async def test_close_after_done_releases_run_inputs_and_allows_next_turn(without_cyclic_gc):
    references = []
    cleaning = asyncio.Event()

    class Session:
        cancelled = False
        agent = SimpleNamespace(add_user_message=lambda text: None)

        def build_run_options(self, **kwargs):
            return kwargs

        async def run_events(self, *, options):
            local = _Payload()
            references.append(weakref.ref(local))
            try:
                yield DoneEvent(stop_reason=StopReason.END_TURN, final_content=options['turn_id'])
            finally:
                cleaning.set()
                await asyncio.Event().wait()

    session = Session()
    service = AgentService()
    first = await service.start(RunRequest("first", "session"), session=session)
    async with aclosing(first.events()) as events:
        assert (await anext(events)).payload.final_content == "first"
        await cleaning.wait()
    result = await first.result()
    await asyncio.sleep(0)
    assert references[0]() is None
    assert result.status == "completed" and result.final_content == "first"
    assert first.state is session and session._run_handle is first

    cleaning.clear()
    second = await service.start(RunRequest("second", "session"), session=session)
    async with aclosing(second.events()) as events:
        assert (await anext(events)).payload.final_content == "second"
        await cleaning.wait()
        with pytest.raises(RuntimeError, match="active run"):
            await first.send(ControlCommand.cancel())
    assert (await second.result()).final_content == "second"
    assert await first.result() is result
    await asyncio.sleep(0)
    assert all(ref() is None for ref in references)


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [ValueError, asyncio.CancelledError])
async def test_failure_keeps_original_exception_and_traceback(error_type):
    original_error = error_type("provider failed")

    async def provider():
        diagnostic = "provider diagnostic"
        raise original_error
        yield  # Make this a provider event stream.

    handle = AgentRunHandle.for_run(state=object(), run_id="failed", events_factory=provider)
    async with aclosing(handle.events()) as events:
        try:
            await anext(events)
        except error_type as caught:
            assert caught is original_error
        else:
            pytest.fail("provider failure was lost")
    result = await handle.result()
    await asyncio.sleep(0)

    assert result.status == ("cancelled" if error_type is asyncio.CancelledError else "failed")
    assert result.error == {"type": error_type.__name__, "message": "provider failed"}
    names = []
    tb = original_error.__traceback__
    while tb is not None:
        names.append(tb.tb_frame.f_code.co_name)
        if tb.tb_frame.f_code.co_name == "provider":
            assert tb.tb_frame.f_locals["diagnostic"] == "provider diagnostic"
        tb = tb.tb_next
    assert "provider" in names
    assert await handle.result() is result


@pytest.mark.asyncio
@pytest.mark.parametrize("consumption", ["events", "result", "late_result"])
@pytest.mark.parametrize("error_type", [ValueError, asyncio.CancelledError])
async def test_consumed_failure_releases_run_inputs(without_cyclic_gc, consumption, error_type):
    references = []

    async def provider():
        local = _Payload()
        references.append(weakref.ref(local))
        raise error_type("failed run")
        yield

    handle = AgentRunHandle.for_run(state=object(), run_id="failed", events_factory=provider)
    async with handle:
        if consumption == "events":
            try:
                async for _ in handle.events():
                    pass
            except error_type as error:
                assert str(error) == "failed run"
            else:
                pytest.fail("provider failure was lost")
        elif consumption == "late_result":
            # The producer has already saved its error before result-only
            # consumption is chosen; it must still release that error.
            await asyncio.sleep(0)
        result = await handle.result()
    await asyncio.sleep(0)
    assert references[0]() is None
    assert result.status == ("cancelled" if error_type is asyncio.CancelledError else "failed")
    assert result.error == {"type": error_type.__name__, "message": "failed run"}
    assert await handle.result() is result


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [ValueError, asyncio.CancelledError])
async def test_late_event_consumer_receives_error_after_runner_is_closed(error_type):
    original_error = error_type("saved failure")

    async def provider():
        raise original_error
        yield

    handle = AgentRunHandle.for_run(state=object(), run_id="late", events_factory=provider)
    async with handle:
        await asyncio.sleep(0)
    try:
        async for _ in handle.events():
            pass
    except error_type as caught:
        assert caught is original_error
    else:
        pytest.fail("late event consumer lost the failure")
    assert (await handle.result()).error["message"] == "saved failure"


@pytest.mark.asyncio
@pytest.mark.parametrize("relationship", ["direct", "cause", "cleanup_group"])
async def test_run_cleanup_does_not_clear_a_suspended_exception_owner(relationship):
    ready = asyncio.Event()
    resume = asyncio.Event()
    shared = []

    async def owner():
        try:
            raise ValueError("shared failure")
        except ValueError as error:
            shared.append(error)
        ready.set()
        await resume.wait()
        return "owner continued"

    task = asyncio.create_task(owner())
    await ready.wait()

    async def provider():
        if relationship == "cause":
            raise RuntimeError("provider failed") from shared[0]
        if relationship == "cleanup_group":
            from box_agent.plugins.host import PluginCleanupError

            raise PluginCleanupError(shared)
        raise shared[0]
        yield

    handle = AgentRunHandle.for_run(state=object(), run_id="shared", events_factory=provider)
    try:
        assert (await handle.result()).status == "failed"
        await handle.aclose()
        await asyncio.sleep(0)
    finally:
        resume.set()
    assert await asyncio.wait_for(task, 1) == "owner continued"


@pytest.mark.asyncio
async def test_late_event_subscription_preserves_completed_run_after_factory_release(without_cyclic_gc):
    ready = asyncio.Event()

    class Factory:
        async def __call__(self):
            yield DoneEvent(stop_reason=StopReason.END_TURN, final_content="ready before subscription")
            ready.set()

    factory = Factory()
    reference = weakref.ref(factory)
    handle = AgentRunHandle.for_run(state=object(), run_id="late", events_factory=factory)
    del factory
    async with handle:
        await asyncio.wait_for(ready.wait(), 1)
        assert reference() is None
        events = [event async for event in handle.events()]
    assert len(events) == 1
    assert events[0].payload.final_content == "ready before subscription"
    assert (await handle.result()).final_content == "ready before subscription"


@pytest.mark.asyncio
async def test_delivered_exception_does_not_close_consumer_waiting_for_next_action():
    received = asyncio.Event()
    resume = asyncio.Event()

    async def provider():
        raise ValueError("failed run")
        yield

    handle = AgentRunHandle.for_run(state=object(), run_id="consumer", events_factory=provider)

    async def consumer():
        try:
            async for _ in handle.events():
                pass
        except ValueError as error:
            assert str(error) == "failed run"
        received.set()
        await resume.wait()
        return "next action"

    task = asyncio.create_task(consumer())
    try:
        await asyncio.wait_for(received.wait(), 1)
        await asyncio.sleep(0)
    finally:
        resume.set()
    assert await asyncio.wait_for(task, 1) == "next action"


@pytest.mark.asyncio
@pytest.mark.skipif(not hasattr(asyncio, "eager_task_factory"), reason="requires Python 3.12")
@pytest.mark.parametrize("failure", [False, True])
async def test_run_can_finish_during_eager_task_creation(failure):
    async def provider():
        if failure:
            raise ValueError("eager failure")
        yield DoneEvent(stop_reason=StopReason.END_TURN, final_content="eager answer")

    loop = asyncio.get_running_loop()
    previous = loop.get_task_factory()
    loop.set_task_factory(asyncio.eager_task_factory)
    try:
        handle = AgentRunHandle.for_run(state=object(), run_id="eager", events_factory=provider)
        result = await handle.result()
        await handle.aclose()
        assert result.status == ("failed" if failure else "completed")
        if failure:
            assert result.error == {"type": "ValueError", "message": "eager failure"}
        else:
            assert result.final_content == "eager answer"
    finally:
        loop.set_task_factory(previous)


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [ValueError, asyncio.CancelledError])
async def test_session_releases_propagated_failure_locals(without_cyclic_gc, error_type):
    from box_agent.agent import Agent, AgentRunOptions
    from box_agent.agent_session import AgentSession

    references = []

    class FailingAgent(Agent):
        async def run_events(self, *, options):
            local = _Payload()
            references.append(weakref.ref(local))
            raise error_type("session failure")
            yield

    session = AgentSession(agent=FailingAgent(
        llm_client=None, system_prompt="failure lifecycle fixture", tools=[],
        workspace_dir=str(Path.home()), enable_builtin_tools=False,
    ))
    try:
        async for _ in session.run_events(options=AgentRunOptions(llm=None)):
            pass
    except error_type as error:
        assert str(error) == "session failure"
    else:
        pytest.fail("session failure was lost")
    assert references[0]() is None
    assert not session.turn_active
    await session.aclose()


@pytest.mark.asyncio
async def test_cancelled_hook_wait_releases_cancellation_inputs(without_cyclic_gc):
    from box_agent.composition import _wait_for_hook_cleanup

    release = asyncio.Event()
    cleanup = asyncio.create_task(release.wait())

    # Hook cleanup returns None on success, like the real cleanup task.
    async def clean():
        await cleanup

    cleanup_task = asyncio.create_task(clean())

    async def wait():
        try:
            await _wait_for_hook_cleanup(cleanup_task, settle=True)
        except asyncio.CancelledError:
            return "cancelled after cleanup"

    waiter = asyncio.create_task(wait())
    await asyncio.sleep(0)
    payload = _Payload()
    reference = weakref.ref(payload)
    waiter.cancel(payload)
    del payload
    await asyncio.sleep(0)
    assert not waiter.done()
    release.set()
    assert await asyncio.wait_for(waiter, 1) == "cancelled after cleanup"
    assert reference() is None


@pytest.mark.asyncio
async def test_managed_done_cleanup_releases_run_context_without_gc(
    tmp_path, monkeypatch, without_cyclic_gc,
):
    import box_agent.composition as composition
    from tests.test_acp import DoneLLM
    from tests.test_plugin_runtime_lifecycle import open_session

    references = []
    original_capabilities = composition._default_capabilities
    original_cleanup = composition._cleanup_hook_run
    entered, release = asyncio.Event(), asyncio.Event()

    def capabilities(arguments):
        references.append(weakref.ref(arguments["context_engine"]))
        return original_capabilities(arguments)

    async def cleanup(*args):
        entered.set()
        await release.wait()
        return await original_cleanup(*args)

    monkeypatch.setattr(composition, "_default_capabilities", capabilities)
    monkeypatch.setattr(composition, "_cleanup_hook_run", cleanup)
    session = await open_session(tmp_path, llm=DoneLLM())
    try:
        handle = await AgentService().start(RunRequest("first", "session", "hello"), session=session)
        events = handle.events()
        async for envelope in events:
            if isinstance(envelope.payload, DoneEvent):
                break
        await asyncio.wait_for(entered.wait(), 1)
        closing = asyncio.create_task(events.aclose())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not closing.done()
        release.set()
        await asyncio.wait_for(closing, 1)
        assert (await handle.result()).status == "completed"
        await asyncio.sleep(0)
        assert references and all(ref() is None for ref in references)
    finally:
        release.set()
        await session.aclose()


async def _input_preparation_session(tmp_path, monkeypatch, *, durable=False):
    from box_agent.agent import Agent
    from box_agent.agent_session import AgentSession
    from box_agent.session_log import SessionLog
    from tests.test_project_services import TextModel

    work = tmp_path / "workspace"
    work.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    store = SessionLog.create(tmp_path / "logs", session_id="prepare-close", cwd=work) if durable else None
    model = TextModel()
    session = AgentSession(agent=Agent(
        llm_client=model, system_prompt="Input preparation ownership.",
        tools=[], workspace_dir=str(work), enable_builtin_tools=False,
        session_log=store, session_id="prepare-close",
    ))
    return session, model, store


@pytest.mark.parametrize("entrypoint", ["direct", "service"])
@pytest.mark.parametrize("durable", [False, True])
@pytest.mark.parametrize("with_file", [False, True])
async def test_session_close_settles_owned_input_io_before_end(
    tmp_path, monkeypatch, entrypoint, durable, with_file,
):
    from threading import Event
    from box_agent.api.input import UserInput
    from box_agent.session_log import run_session_io, run_session_write

    session, model, store = await _input_preparation_session(tmp_path, monkeypatch, durable=durable)
    await session._ensure_project_service_bindings()
    source = session.agent.workspace_dir / "input.txt"
    source.write_text("owned input content", encoding="utf-8")
    value = UserInput(
        ({"type": "text", "text": "Read this input."},
         {"type": "resource_link", "name": "input.txt", "uri": source.as_uri(), "mimeType": "text/plain"}),
        input_id="pending-input",
    ) if with_file else UserInput.text("Read this input.", input_id="pending-input")
    entered = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    order = []
    original_prepare = session.agent._prepare_project_input
    original_dispatch = session.command_hooks.dispatch

    def read_input():
        loop.call_soon_threadsafe(entered.set)
        try:
            assert release.wait(10), "input IO barrier was not released"
            return source.read_text(encoding="utf-8")
        finally:
            order.append("io-settled")

    async def prepare(record, **kwargs):
        await run_session_io(read_input)
        await original_prepare(record, **kwargs)

    async def dispatch(event, payload, **kwargs):
        if event == "SessionEnd":
            order.append("session-end")
        return await original_dispatch(event, payload, **kwargs)

    monkeypatch.setattr(session.agent, "_prepare_project_input", prepare)
    monkeypatch.setattr(session.command_hooks, "dispatch", dispatch)
    previous_handle = session.run_handle

    async def submit():
        try:
            if entrypoint == "direct":
                await session.add_user_input(value)
            else:
                await AgentService().start(
                    RunRequest("prepare-run", "prepare-close", user_input=value), session=session,
                )
        finally:
            await session.aclose()

    owner = asyncio.create_task(submit())
    closing = None
    try:
        await asyncio.wait_for(entered.wait(), 5)
        closing = asyncio.create_task(session.aclose())
        await asyncio.sleep(0)
        assert session._closing and not closing.done()
        assert order == []
        with pytest.raises(RuntimeError, match="not available"):
            await session.add_user_input("late input")
        with pytest.raises(RuntimeError, match="closed"):
            await AgentService().start(RunRequest("late-run", "prepare-close"), session=session)
        release.set()
        await asyncio.wait_for(closing, 5)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(owner, 5)
        assert order == ["io-settled", "session-end"]
        assert session._closed
        assert session.run_handle is previous_handle and not previous_handle.is_active
        assert all(message.role != "user" for message in session.agent.messages)
        assert model.calls == []
        if store is not None:
            assert all(message.role != "user" for message in store.replay().messages)
        await asyncio.sleep(0)
        assert all(message.role != "user" for message in session.agent.messages)
    finally:
        release.set()
        if not owner.done():
            owner.cancel()
        await asyncio.gather(owner, return_exceptions=True)
        if closing is not None:
            await asyncio.gather(closing, return_exceptions=True)
        await session.aclose()
        if store is not None:
            await run_session_write(store, store.close)


@pytest.mark.parametrize("entrypoint", ["direct", "service"])
async def test_close_retains_committed_input_without_publishing_a_run(
    tmp_path, monkeypatch, entrypoint,
):
    from box_agent.api.input import UserInput
    from box_agent.session_log import run_session_write

    session, model, store = await _input_preparation_session(tmp_path, monkeypatch, durable=True)
    value = UserInput.text("Keep the committed input.", input_id="committed-input")
    accepted = asyncio.Event()
    original_add = session.agent.aadd_user_input

    async def finish_committed_input(value, **kwargs):
        await original_add(value, **kwargs)
        accepted.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            # A completed admission may return after cancellation is delivered.
            return

    monkeypatch.setattr(session.agent, "aadd_user_input", finish_committed_input)
    previous_handle = session.run_handle

    async def submit():
        if entrypoint == "direct":
            return await session.add_user_input(value)
        return await AgentService().start(
            RunRequest("committed-run", "prepare-close", user_input=value), session=session,
        )

    owner = asyncio.create_task(submit())
    try:
        await asyncio.wait_for(accepted.wait(), 5)
        await asyncio.wait_for(session.aclose(), 5)
        if entrypoint == "service":
            with pytest.raises(RuntimeError, match="closed"):
                await owner
        else:
            await owner
        users = [message for message in session.agent.messages if message.role == "user"]
        saved = [message for message in store.replay().messages if message.role == "user"]
        assert len(users) == len(saved) == 1
        assert users[0].input_facts == saved[0].input_facts
        assert users[0].input_facts["id"] == "committed-input"
        assert session.run_handle is previous_handle and not previous_handle.is_active
        assert model.calls == []
    finally:
        if not owner.done():
            owner.cancel()
        await asyncio.gather(owner, return_exceptions=True)
        await session.aclose()
        await run_session_write(store, store.close)


async def test_input_preparation_cannot_close_its_own_session(tmp_path, monkeypatch):
    session, model, _ = await _input_preparation_session(tmp_path, monkeypatch)
    original_prepare = session.agent._prepare_project_input

    async def close_from_prepare(record, **kwargs):
        await session.aclose()

    monkeypatch.setattr(session.agent, "_prepare_project_input", close_from_prepare)
    try:
        with pytest.raises(RuntimeError, match="own input preparation"):
            await asyncio.wait_for(session.add_user_input("reentrant close"), 5)
        assert not session._closing and not session._closed
        assert all(message.role != "user" for message in session.agent.messages)
        monkeypatch.setattr(session.agent, "_prepare_project_input", original_prepare)
        await session.add_user_input("still available")
        assert [message.content for message in session.agent.messages if message.role == "user"] == [
            "still available",
        ]
        assert model.calls == []
    finally:
        await session.aclose()


async def test_close_releases_project_services_created_before_binding(tmp_path, monkeypatch):
    from threading import Event
    from box_agent.mcp_input_resources import SessionResourceStore

    session, model, _ = await _input_preparation_session(tmp_path, monkeypatch)
    entered = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    restore = SessionResourceStore.restore

    def blocked_restore(store, messages):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(10), "resource restore barrier was not released"
        return restore(store, messages)

    monkeypatch.setattr(SessionResourceStore, "restore", blocked_restore)
    owner = asyncio.create_task(session.add_user_input("never accepted"))
    closing = None
    closed_mcp = []
    try:
        await asyncio.wait_for(entered.wait(), 5)
        assert session.command_hooks is None and session.project_mcp is None
        hooks = session.agent.command_hooks
        runtime = session.agent.project_mcp
        close_mcp = runtime.close

        async def observe_close():
            await close_mcp()
            closed_mcp.append(runtime)

        monkeypatch.setattr(runtime, "close", observe_close)
        closing = asyncio.create_task(session.aclose())
        await asyncio.sleep(0)
        assert not closing.done()
        release.set()
        await asyncio.wait_for(closing, 5)
        with pytest.raises(asyncio.CancelledError):
            await owner
        assert hooks._closed and closed_mcp == [runtime]
        assert all(message.role != "user" for message in session.agent.messages)
        assert model.calls == []
    finally:
        release.set()
        if not owner.done():
            owner.cancel()
        await asyncio.gather(owner, return_exceptions=True)
        if closing is not None:
            await asyncio.gather(closing, return_exceptions=True)
        await session.aclose()
