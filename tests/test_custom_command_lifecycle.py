import asyncio
import base64
from contextlib import closing
from hashlib import sha256
import threading

import pytest

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.api import RunRequest, UserInput
from box_agent.context_control import compact_session, configure_context
from box_agent.custom_commands import load_command_catalog
from box_agent.injections import InjectionManager, InjectionStatus, asubmit_user_input, submit_user_input
from box_agent.mcp_input_resources import PreparedResourceBatch
from box_agent.session_log import SessionLog
from box_agent.session_projection import SessionProjection
from tests.test_command_entrypoints import Model, define, drain, session_at
from tests.test_context_control import OfflineSummaryModel


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))


async def test_invalid_yaml_depth_does_not_block_ordinary_input_or_other_commands(tmp_path):
    define(tmp_path, body="valid task")
    (tmp_path / ".box-agent/commands/broken.md").write_text(
        "---\ndescription: " + "[" * 600 + "x" + "]" * 600 + "\n---\nbroken", encoding="utf-8")
    session, _ = session_at(tmp_path)
    try:
        await session.add_user_input("ordinary task")
        await session.add_user_input("/task-fixture")
        assert [message.content for message in session.agent.messages if message.role == "user"] == [
            "ordinary task", "valid task"]
        diagnostic, = load_command_catalog(tmp_path).diagnostics
        assert diagnostic.name == "broken" and diagnostic.code == "COMMAND_FRONTMATTER_INVALID"
    finally:
        await session.aclose()


@pytest.mark.parametrize("structured", [False, True])
async def test_frozen_command_uses_submitted_identity_and_replays_without_reopening(tmp_path, structured):
    path = define(tmp_path, body="Frozen task", **{"allowed-tools": []})
    snapshot = load_command_catalog(tmp_path).resolve(UserInput.text("/task-fixture")).snapshot()
    identifier = "input-id" if structured else "run-id"
    values = {"user_input": UserInput.text("/task-fixture", input_id=identifier)} if structured else {
        "user_message": "/task-fixture"}
    request = RunRequest("run-id", "session", command_invocation=snapshot, **values)
    session, model = session_at(tmp_path)
    try:
        first = await drain(request, session)
        path.write_text("---\nunknown: invalid\n---\nchanged", encoding="utf-8")
        second = await drain(request, session)
        records = [message.input_facts for message in session.agent.messages if message.role == "user"]
        assert second is first and len(model.requests) == len(records) == 1
        record, = records
        assert record["id"] == identifier
        assert record["commandInvocation"]["originalInput"]["input_id"] == identifier
        assert record["commandInvocation"]["expandedInput"]["input_id"] == identifier
        assert snapshot["originalInput"]["input_id"] is None
    finally:
        await session.aclose()


async def test_conflicting_nonempty_frozen_input_id_is_rejected_before_acceptance(tmp_path):
    define(tmp_path)
    frozen = load_command_catalog(tmp_path).resolve(UserInput.text("/task-fixture", input_id="frozen"))
    session, model = session_at(tmp_path)
    try:
        request = RunRequest("run", "session", user_input=UserInput.text("/task-fixture", input_id="submitted"),
                             command_invocation=frozen.snapshot())
        with pytest.raises(ValueError, match="Command invocation input identity changed"):
            await drain(request, session)
        assert len(session.agent.messages) == 1 and not model.requests
    finally:
        await session.aclose()


class OpaqueStore:
    """Existing write/replay ports without readable original-event history."""

    def __init__(self, log):
        self.log = log

    @property
    def header(self):
        return self.log.header

    @property
    def failed(self):
        return self.log.failed

    def append(self, *args, **kwargs):
        return self.log.append(*args, **kwargs)

    def append_unlogged_messages(self, *args, **kwargs):
        return self.log.append_unlogged_messages(*args, **kwargs)

    def replace_surface(self, *args, **kwargs):
        return self.log.replace_surface(*args, **kwargs)

    def commit_compaction(self, *args, **kwargs):
        return self.log.commit_compaction(*args, **kwargs)

    def next_turn_number(self):
        return self.log.next_turn_number()

    def flush(self):
        return self.log.flush()

    def replay(self):
        return self.log.replay()


class EventStore(OpaqueStore):
    @property
    def events(self):
        return self.log.events


def make_agent(workspace, *, log=None, model=None):
    return Agent(model or Model(), system_prompt="Fixed system instructions.", tools=[],
                 workspace_dir=workspace, session_log=log, enable_builtin_tools=False, token_limit=80_000)


@pytest.mark.parametrize("store_kind", ["native", "events", "opaque", "direct"])
async def test_actual_compaction_preserves_input_identity_and_reset_discards_it(tmp_path, store_kind):
    command = define(tmp_path, body="Original frozen task")
    log = SessionLog.create(tmp_path / "logs", session_id="compact-command", cwd=tmp_path)
    store = {"native": log, "events": EventStore(log), "opaque": OpaqueStore(log), "direct": None}[store_kind]
    model = OfflineSummaryModel()
    agent = make_agent(tmp_path, log=store, model=model)
    session = AgentSession(agent)
    configure_context(session, auto_compact=False)
    value = UserInput.text("/task-fixture", input_id="accepted-command")
    try:
        await drain(RunRequest("first", "session", user_input=value), session)
        for index in range(14):
            text = f"Next task {index}:\n" + "Source evidence remains in the original history.\n" * 110
            await drain(RunRequest(f"next-{index}", "session", user_message=text), session)
        result = await compact_session(session)
        assert result["mode"] == "summary" and result["after_tokens"] < result["before_tokens"]
        assert not any((message.input_facts or {}).get("id") == value.input_id for message in agent.messages)
        command.write_text("Changed command body", encoding="utf-8")
        before = [message.model_dump() for message in agent.messages]
        requests = len(model.requests)
        await agent.aadd_user_input(value)
        assert [message.model_dump() for message in agent.messages] == before
        assert len(model.requests) == requests
        assert agent.accepted_input(value)["commandInvocation"]["expandedInput"]["blocks"][0]["text"] == "Original frozen task"
        with pytest.raises(ValueError, match="TURN_IDEMPOTENCY_CONFLICT"):
            await agent.aadd_user_input(UserInput.text("different", input_id=value.input_id))
        if store_kind in {"native", "events"}:
            restored = make_agent(tmp_path, log=store)
            try:
                assert restored.accepted_input(value) is not None
            finally:
                await restored.aclose()
        agent.clear_history()
        assert agent.accepted_input(value) is None
        await agent.aadd_user_input(value)
        assert agent.messages[-1].content == "Changed command body"
    finally:
        await session.aclose()
        log.close()


@pytest.mark.parametrize("store_kind", ["native", "events"])
async def test_input_identity_uses_current_revision_instead_of_discarded_history(tmp_path, store_kind):
    with closing(SessionLog.create(tmp_path / "logs", session_id="revision", cwd=tmp_path)) as log:
        agent = make_agent(tmp_path, log=log if store_kind == "native" else EventStore(log))
        first, discarded = UserInput.text("first", input_id="kept"), UserInput.text("discarded", input_id="removed")
        try:
            await agent.aadd_user_input(first)
            cutoff = log.events[-1]["seq"]
            await agent.aadd_user_input(discarded)
            assert agent.accepted_input(discarded) is not None
            log.append("history/revise", {"revision_id": "rewind", "previous_revision_id": "initial",
                "turn_id": "edit", "restore_through_seq": cutoff})
            log.flush()
            assert agent.accepted_input(first) is not None
            assert agent.accepted_input(discarded) is None
            agent.restore_session_projection(log.replay())
            await agent.aadd_user_input(UserInput.text("replacement", input_id=discarded.input_id))
            assert agent.messages[-1].content == "replacement"
        finally:
            await agent.aclose()


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_direct_agent_remembers_injected_input_after_receipts_and_surface_rotate(tmp_path, asynchronous):
    agent = make_agent(tmp_path)
    queue = InjectionManager()
    value = UserInput.text("supplement", input_id="supplement-id")
    try:
        if asynchronous:
            await asubmit_user_input(value, agent=agent, queue=queue)
            await queue.aapply_next(agent.messages)
        else:
            submit_user_input(value, agent=agent, queue=queue)
            queue.apply_next(agent.messages)
        queue.end_run()
        queue.begin_run()
        agent.messages[:] = agent.messages[:1]
        if asynchronous:
            receipt = await asubmit_user_input(value, agent=agent, queue=queue)
        else:
            receipt = submit_user_input(value, agent=agent, queue=queue)
        assert receipt["deduplicated"] and receipt["status"] == "injected" and queue.empty()
        agent.clear_history()
        assert agent.accepted_input(value) is None
        replacement = UserInput.text("replacement supplement", input_id=value.input_id)
        if asynchronous:
            receipt = await asubmit_user_input(replacement, agent=agent, queue=queue)
        else:
            receipt = submit_user_input(replacement, agent=agent, queue=queue)
        assert receipt["status"] == "pending" and not receipt.get("deduplicated")
        agent.restore_session_projection(SessionProjection([], None, None, [], []))
        assert queue.empty() and queue.status(value.input_id) is None
    finally:
        await agent.aclose()


async def test_restoring_direct_agent_replaces_in_memory_accepted_inputs(tmp_path):
    agent = make_agent(tmp_path)
    value = UserInput.text("old input", input_id="restored-input")
    try:
        await agent.aadd_user_input(value)
        assert agent.accepted_input(value) is not None
        agent.restore_session_projection(SessionProjection([], None, None, [], []))
        assert agent.accepted_input(value) is None
        await agent.aadd_user_input(UserInput.text("new input", input_id=value.input_id))
        assert agent.messages[-1].content == "new input"
    finally:
        await agent.aclose()


async def prepare_resource_agent(tmp_path, monkeypatch, *, log=None, blob=False):
    agent = make_agent(tmp_path, log=log)
    await agent._ensure_project_services()
    raw = b"frozen resource body"

    async def read_resource(server, uri):
        content = {"blob": base64.b64encode(raw).decode(), "mimeType": "application/octet-stream"} if blob else {
            "text": raw.decode(), "mimeType": "text/plain"}
        return {"contents": [{"uri": uri, **content}]}

    monkeypatch.setattr(agent.project_mcp, "read_resource", read_resource)
    return agent, UserInput.text("Read @docs:fixture://body", input_id="resource-input"), sha256(raw).hexdigest()


@pytest.mark.parametrize("blob", [False, True])
@pytest.mark.parametrize("close_session", [False, True])
async def test_direct_agent_close_joins_published_input_cleanup_without_joining_caller(
    tmp_path, monkeypatch, blob, close_session,
):
    agent, value, digest = await prepare_resource_agent(tmp_path, monkeypatch, blob=blob)
    owner = AgentSession(agent) if close_session else agent
    end_states = []
    if close_session:
        await owner._ensure_project_service_bindings()
        dispatch = owner.command_hooks.dispatch

        async def observe_end(event, payload, **kwargs):
            if event == "SessionEnd":
                end_states.append((agent.input_resource_store.closed, agent._input_preparation_task))
            return await dispatch(event, payload, **kwargs)

        monkeypatch.setattr(owner.command_hooks, "dispatch", observe_end)
    published, cleaning, release, caller_finally = (asyncio.Event() for _ in range(4))
    original_publish = PreparedResourceBatch.publish

    async def pause_after_publish(batch):
        await original_publish(batch)
        published.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await release.wait()

    monkeypatch.setattr(PreparedResourceBatch, "publish", pause_after_publish)

    async def submit():
        try:
            await agent.aadd_user_input(value)
        finally:
            caller_finally.set()
            await agent.aclose()

    pending = asyncio.create_task(submit())
    closer = None
    try:
        await asyncio.wait_for(published.wait(), 2)
        closer = asyncio.create_task(owner.aclose())
        await asyncio.wait_for(cleaning.wait(), 2)
        assert agent._closing and not agent.input_resource_store.closed and not closer.done()
        assert not caller_finally.is_set()
        release.set()
        result = await asyncio.wait_for(asyncio.gather(pending, closer, return_exceptions=True), 3)
        assert isinstance(result[0], asyncio.CancelledError) and result[1] is None
        assert agent._closed and agent.input_resource_store.closed
        assert end_states == ([(False, None)] if close_session else [])
        assert agent.accepted_input(value) is None and not agent.input_resource_store._accepted
        assert not agent.input_resource_store.path(digest).exists()
        assert agent._input_preparation_task is None and agent._input_preparation_finished is None
        with pytest.raises(RuntimeError, match="agent is closed"):
            await agent.aadd_user_input("late input")
        with pytest.raises(RuntimeError, match="agent is closed"):
            agent.add_user_input("late input")
        with pytest.raises(RuntimeError, match="agent is closed"):
            await asubmit_user_input(value, agent=agent, queue=InjectionManager())
        with pytest.raises(RuntimeError, match="agent is closed"):
            submit_user_input(value, agent=agent, queue=InjectionManager())
        if close_session:
            with pytest.raises(RuntimeError, match="session is not available"):
                await owner.add_user_input("late input")
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, *([closer] if closer else []), return_exceptions=True)
        await owner.aclose()


async def test_direct_agent_close_waits_for_durable_acceptance_before_resource_release(tmp_path, monkeypatch):
    with closing(SessionLog.create(tmp_path / "logs", session_id="accepted-resource", cwd=tmp_path)) as log:
        agent, value, digest = await prepare_resource_agent(tmp_path, monkeypatch, log=log, blob=True)
        committed, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        original_add = agent.add_user_message

        def pause_after_commit(*args, **kwargs):
            original_add(*args, **kwargs)
            loop.call_soon_threadsafe(committed.set)
            assert release.wait(4)

        monkeypatch.setattr(agent, "add_user_message", pause_after_commit)
        pending = asyncio.create_task(agent.aadd_user_input(value))
        closer = None
        try:
            await asyncio.wait_for(committed.wait(), 2)
            closer = asyncio.create_task(agent.aclose())
            await asyncio.sleep(0)
            assert agent._closing and not agent.input_resource_store.closed and not closer.done()
            release.set()
            result = await asyncio.wait_for(asyncio.gather(pending, closer, return_exceptions=True), 3)
            assert isinstance(result[0], asyncio.CancelledError) and result[1] is None
            assert agent._closed and digest in agent.input_resource_store._accepted
            assert agent.input_resource_store.path(digest).is_file()
            accepted = [message for _, message, _ in log.history_messages()
                        if (message.input_facts or {}).get("id") == value.input_id]
            assert len(accepted) == 1
        finally:
            release.set()
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending, *([closer] if closer else []), return_exceptions=True)
            await agent.aclose()


async def test_failed_input_commit_does_not_accept_published_resource(tmp_path, monkeypatch):
    with closing(SessionLog.create(tmp_path / "logs", session_id="failed-resource", cwd=tmp_path)) as log:
        agent, value, digest = await prepare_resource_agent(tmp_path, monkeypatch, log=log, blob=True)

        def fail_commit(*args, **kwargs):
            raise OSError("fixture append failed")

        monkeypatch.setattr(log, "append_unlogged_messages", fail_commit)
        try:
            with pytest.raises(OSError, match="fixture append failed"):
                await agent.aadd_user_input(value)
            assert agent.accepted_input(value) is None
            assert not any(message.role == "user" for message in agent.messages)
            assert digest not in agent.input_resource_store._accepted
            path = agent.input_resource_store.path(digest)
            assert not path.exists()
            assert agent.input_resource_store.grant_store.input_resource_access(path, "read") is not True
        finally:
            await agent.aclose()


async def test_idle_agent_close_joins_concurrent_injection_preparations_and_waiting_duplicate(tmp_path, monkeypatch):
    agent, value, _ = await prepare_resource_agent(tmp_path, monkeypatch, blob=True)
    entered, cleaning, release = (asyncio.Event() for _ in range(3))
    started = []
    cleaned = []
    original_read = agent.project_mcp.read_resource

    async def paused_read(server, uri):
        started.append(uri)
        if len(started) == 2:
            entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.append(uri)
            if len(cleaned) == 2:
                cleaning.set()
            await release.wait()
        return await original_read(server, uri)

    monkeypatch.setattr(agent.project_mcp, "read_resource", paused_read)

    async def submit(identifier):
        try:
            return await agent.ainject(UserInput(value.blocks, value.context, identifier))
        finally:
            await agent.aclose()

    pending = [asyncio.create_task(submit(identifier)) for identifier in ("one", "two", "one")]
    closer = None
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert len(agent._input_preparations) == 3
        closer = asyncio.create_task(agent.aclose())
        await asyncio.wait_for(cleaning.wait(), 2)
        assert not agent.input_resource_store.closed and not closer.done()
        release.set()
        result = await asyncio.wait_for(asyncio.gather(*pending, closer, return_exceptions=True), 3)
        assert all(isinstance(error, asyncio.CancelledError) for error in result[:-1]) and result[-1] is None
        assert agent._closed and not agent._input_preparations
        assert agent.inject_queue.empty() and not agent.inject_queue._prepared_inputs
        assert not any(message.role == "user" for message in agent.messages)
    finally:
        release.set()
        for task in pending:
            if not task.done():
                task.cancel()
        await asyncio.gather(*pending, *([closer] if closer else []), return_exceptions=True)
        await agent.aclose()


async def test_idle_agent_close_discards_prequeued_resource_before_publication(tmp_path, monkeypatch):
    agent, value, digest = await prepare_resource_agent(tmp_path, monkeypatch, blob=True)
    try:
        receipt = await agent.ainject(value)
        assert receipt["status"] == "pending"
        prepared = agent.inject_queue._prepared_inputs[value.input_id]
        assert not prepared.resources._published
        await agent.aclose()
        assert agent.inject_queue.empty() and not agent.inject_queue._prepared_inputs
        assert agent.inject_queue.status(value.input_id) is InjectionStatus.DISCARDED
        assert not prepared.resources._accepted and not prepared.resources._published
        assert agent.accepted_input(value) is None and not agent.input_resource_store.path(digest).exists()
    finally:
        await agent.aclose()
