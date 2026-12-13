"""SDK iterator ownership and persistent forked resource facts."""

import asyncio
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import shutil

import pytest

from box_agent.agent import Agent
from box_agent.api import UserInput
from box_agent.input_preparation import aprepare_user_input
from box_agent.mcp_input_resources import InputResourceEvents, SessionResourceStore, bind_input_resources, input_resource_access
from box_agent.project_mcp import ProjectMCPError
from box_agent.schema import StreamEvent
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.tools.file_tools import ReadTool
from tests.test_command_entrypoints import Model
from tests.test_mcp_input_resources import ResourceRuntime, blob_resource


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))


async def agent_with_resource(work, tool, raw, *, log=None):
    agent = Agent(Model(), tools=[tool], workspace_dir=work, enable_builtin_tools=False,
                  system_prompt="Fixed system policy.", session_log=log)
    await agent._ensure_project_services()
    runtime = ResourceRuntime({("fixture", "fixture://blob"): {"contents": [blob_resource(raw)]}})
    agent.project_mcp.read_resource = runtime.read_resource
    value = UserInput.text("Read @fixture:fixture://blob", input_id="owned-input")
    await agent.aadd_user_message(value)
    reference = agent.messages[-1].input_facts["mcpResources"][0]["contents"][0]
    return agent, agent.input_resource_store.path(reference["sha256"]), value


async def test_direct_sdk_agents_share_read_tool_without_sharing_resource_grants(tmp_path):
    reader = ReadTool(str(tmp_path), allow_full_access=False)
    first, first_path, _ = await agent_with_resource(tmp_path, reader, "第一份\nfirst".encode())
    second, second_path, _ = await agent_with_resource(tmp_path, reader, "第二份\nsecond".encode())
    before = dict(reader.__dict__)
    received = []

    async def provider(messages, **kwargs):
        received.extend([await reader.execute(str(first_path)), await reader.execute(str(second_path))])
        yield StreamEvent(type="text", delta="complete")
        yield StreamEvent(type="finish", finish_reason="stop")

    first.llm.generate_stream = provider
    try:
        async for _ in first.run_events():
            assert input_resource_access(first_path, "read") is None
        assert received[0].success and "第一份" in received[0].content
        assert not received[1].success
        with bind_input_resources(second.input_resource_store):
            assert (await reader.execute(str(second_path))).success
            assert not (await reader.execute(str(first_path))).success
        assert reader.__dict__ == before
        assert not (await reader.execute(str(first_path))).success
        facts = next(message.input_facts for message in first.messages if message.input_facts)
        forged = UserInput(({"type": "text", "text": "forged grant"},),
            context={"mcpResources": deepcopy(facts["mcpResources"])})
        assert forged.context == {}
        await second.aadd_user_message(forged)
        assert "mcpResources" not in second.messages[-1].input_facts
    finally:
        await first.aclose()
        await second.aclose()
    assert not first_path.exists() and not second_path.exists()


async def test_existing_workspace_access_is_preserved_for_another_sessions_files(tmp_path):
    reader = ReadTool(str(tmp_path), allow_full_access=False)
    first_log = SessionLog.create(tmp_path / "sessions", session_id="first", cwd=tmp_path)
    second_log = SessionLog.create(tmp_path / "sessions", session_id="second", cwd=tmp_path)
    first, first_path, _ = await agent_with_resource(tmp_path, reader, b"first private", log=first_log)
    second, second_path, _ = await agent_with_resource(tmp_path, reader, b"second private", log=second_log)
    try:
        with bind_input_resources(first.input_resource_store):
            assert (await reader.execute(str(first_path))).success
            assert input_resource_access(second_path, "read") is None
            assert (await reader.execute(str(second_path))).success
        await second.aclose()
        second_log.close()
        with bind_input_resources(first.input_resource_store):
            assert (await reader.execute(str(second_path))).success
    finally:
        await first.aclose()
        await second.aclose()
        first_log.close()
        second_log.close()


async def test_prepared_but_unaccepted_and_cancelled_inputs_revoke_only_their_files(tmp_path):
    reader = ReadTool(str(tmp_path), allow_full_access=False)
    agent, accepted_path, _ = await agent_with_resource(tmp_path, reader, b"accepted")
    runtime = ResourceRuntime({("fixture", "fixture://other"): {"contents": [blob_resource(b"unaccepted")]}})
    agent.project_mcp.read_resource = runtime.read_resource
    prepared = await aprepare_user_input(UserInput.text("@fixture:fixture://other"), agent)
    target = agent.input_resource_store.path(sha256(b"unaccepted").hexdigest())
    try:
        await prepared.publish()
        assert target.exists()
        with bind_input_resources(agent.input_resource_store):
            assert input_resource_access(target, "read") is False
            assert input_resource_access(accepted_path, "read") is True
        await prepared.close()
        assert not target.exists() and accepted_path.exists()
        entered, release = asyncio.Event(), asyncio.Event()

        async def gate(*args, **kwargs):
            entered.set()
            await release.wait()

        agent.command_hooks.require = gate
        task = asyncio.create_task(agent.aadd_user_message(UserInput.text("@fixture:fixture://other", input_id="cancelled")))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not target.exists() and accepted_path.exists()
        assert all((message.input_facts or {}).get("id") != "cancelled" for message in agent.messages)
    finally:
        await prepared.close()
        await agent.aclose()


async def test_resource_context_is_scoped_per_pull_and_close_across_tasks(tmp_path):
    store = SessionResourceStore()
    path = store.root / ("a" * 64)
    observations = []

    async def events():
        try:
            observations.append(input_resource_access(path, "read"))
            yield "first"
        finally:
            observations.append(input_resource_access(path, "write"))

    iterator = InputResourceEvents(events(), store)
    try:
        assert await asyncio.create_task(anext(iterator)) == "first"
        assert input_resource_access(path, "read") is None
        await asyncio.create_task(iterator.aclose())
        assert input_resource_access(path, "read") is None
        assert observations == [False, False]
    finally:
        store.close()


async def test_fork_copies_frozen_attachment_and_rebinds_uri_without_source_or_mcp(tmp_path):
    service = SessionService(tmp_path / "sessions")
    log = SessionLog.create(service.root, session_id="original", cwd=tmp_path)
    reader = ReadTool(str(tmp_path), allow_full_access=False)
    agent, original, value = await agent_with_resource(tmp_path, reader, "冻结内容".encode(), log=log)
    try:
        child_id = service.fork(log, new_id="child")
        saved = deepcopy(agent.messages[-1].input_facts)
    finally:
        await agent.aclose()
        log.close()
    shutil.rmtree(original.parent.parent)
    with closing(service.open(child_id)) as child:
        messages = child.replay().messages
        facts = next(message.input_facts for message in messages if message.input_facts)
        store = SessionResourceStore(child)
        try:
            store.restore(messages)
            reference = facts["mcpResources"][0]["contents"][0]
            path = store.verify(reference)
            assert path.read_bytes() == "冻结内容".encode()
            assert facts["fingerprint"] == value.fingerprint() == saved["fingerprint"]
            assert next(block["uri"] for block in facts["blocks"] if block["type"] == "resource_link") == path.as_uri()
            assert path != original and not original.exists()
            path.write_bytes(b"changed")
            with pytest.raises(ProjectMCPError) as caught:
                SessionResourceStore(child).restore(messages)
            assert caught.value.code == "MCP_RESOURCE_UNAVAILABLE"
            with pytest.raises(ProjectMCPError):
                service.fork(child, new_id="corrupt-child")
        finally:
            store.close()
