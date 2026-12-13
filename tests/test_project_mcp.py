"""Session-owned MCP routing, publication and resource authorization."""

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
import json
from pathlib import Path
import threading
from types import SimpleNamespace

import anyio
import httpx
import pytest
from mcp import types
from mcp.shared.message import SessionMessage

from box_agent.agent import Agent
from box_agent.api import UserInput
from box_agent.invocation_capabilities import InvocationCapabilities, bind_invocation_capabilities
from box_agent.project_approvals import ApprovalChange, ProjectApprovalStore
from box_agent.project_mcp import ProjectMCPError, ProjectMCPRuntime
from box_agent.project_mcp import ProjectMCPEvents, bind_project_mcp, current_project_mcp
from box_agent.settings_store import SettingsConflictError
from box_agent.tools import mcp_loader
from box_agent.tools.mcp_apps import McpAppError
from box_agent.tools.mcp_loader import MCPServerConnection, MCPTool
from box_agent.tools.mcp_tool_catalog import MCPToolCatalog
from box_agent.tools.mcp_tool_search import MCPToolExposureManager, ToolSearchTool
from box_agent.tools.tool_call_tool import CallTool
from box_agent.tools.engine.preparation import prepare_tools
from box_agent.tools.engine.execution import invoke_tool_once
from box_agent.schema import FunctionCall, StreamEvent, ToolCall
from tests.test_command_entrypoints import Model


class ResourceSession:
    def __init__(self, label):
        self.label, self.calls = label, []
        self.visibility = ["model", "app"]
        self.entered = self.release = None

    async def call_tool(self, name, arguments, **kwargs):
        self.calls.append((name, arguments))
        if self.entered is not None:
            self.entered.set()
            await self.release.wait()
        return types.CallToolResult(content=[types.TextContent(type="text", text=self.label)], isError=False)

    async def list_resources(self, **kwargs):
        return types.ListResourcesResult(resources=[types.Resource(uri="fixture://body", name="body",
            _meta={"ui": {"visibility": self.visibility}})])

    async def list_resource_templates(self, **kwargs):
        return types.ListResourceTemplatesResult(resourceTemplates=[])

    async def read_resource(self, uri):
        self.calls.append(("read", str(uri)))
        return types.ReadResourceResult(contents=[types.TextResourceContents(uri=uri, mimeType="text/plain", text=self.label)])


class Connection(MCPServerConnection):
    instances = []

    def __init__(self, name, config):
        super().__init__(name, command=config.get("command"), args=config.get("args"), env=config.get("env"),
                         url=config.get("url"), connection_type="streamable_http" if "url" in config else "stdio")
        self.label = config.get("env", {}).get("LABEL", config.get("args", [name])[0])
        self.apps_enabled = True
        self.disconnects = 0
        type(self).instances.append(self)

    async def connect(self):
        self.session = ResourceSession(self.label)
        self.resource_capable = True
        self.server_identity = f"identity-{len(type(self).instances)}-{self.label}"
        self.tools = [MCPTool(f"mcp__{self.name}__{remote}", remote, {"type": "object", "properties": {}},
            self.session, self.name, remote_name=remote, server_identity=self.server_identity, owner=self.owner)
            for remote in ("lookup", "modify")]
        return True

    async def disconnect(self):
        self.disconnects += 1
        self._close_requested.set()
        self.session = None
        self.tools = []


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    for name in ("BOX_AGENT_USER_MCP_CONFIG_PATH", "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH",
                 "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH", "BOX_AGENT_RESERVED_MCP_SERVER_NAMES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(mcp_loader, "_mcp_server_definitions", {})
    monkeypatch.setattr(mcp_loader, "_mcp_connections", [])
    monkeypatch.setattr(mcp_loader, "_mcp_config_path", None)
    Connection.instances = []


def configuration(work, label="project"):
    work.mkdir(parents=True, exist_ok=True)
    (work / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "shared": {"command": "fixture-command", "args": [label]},
    }}), encoding="utf-8")


async def runtime(work, *, explicit=(), base=None):
    approvals = await ProjectApprovalStore.open(work)
    return await ProjectMCPRuntime.load(work, work.name, approvals=approvals, explicit_sources=explicit,
        base_catalog=base or MCPToolCatalog(), connection_factory=Connection)


async def approve(owner, name="shared"):
    entry = next(row for row in owner.list()["servers"] if row["name"] == name)
    return await owner.manage("approve", name=name, expected_fingerprint=entry["fingerprint"], is_idle=lambda: True)


async def test_project_discovery_is_pending_and_shadows_global_without_mutating_it(tmp_path):
    base = MCPToolCatalog()
    global_connection = Connection("shared", {"args": ["global"]})
    await global_connection.connect()
    base.replace_server("shared", global_connection.tools)
    old_tools = tuple(global_connection.tools)
    old_generation = tuple(tool.mcp_generation for tool in old_tools)
    configuration(tmp_path / "work")
    owner = await runtime(tmp_path / "work", base=base)
    try:
        assert owner.list()["servers"][0]["state"] == "pending"
        assert len(Connection.instances) == 1 and not owner.catalog.snapshot()
        with pytest.raises(ProjectMCPError, match="approval"):
            owner.get_connection("shared")
        await approve(owner)
        assert (await owner.catalog.snapshot()[0].tool.execute()).content == "project"
        assert tuple(tool.mcp_generation for tool in old_tools) == old_generation
        assert tuple(entry.tool for entry in base.snapshot()) == tuple(sorted(old_tools, key=lambda tool: tool.mcp_tool_id))
    finally:
        await owner.close()
    assert global_connection.disconnects == 0


async def test_bad_initial_source_cannot_fall_back_and_failed_reload_retains_valid_snapshot(tmp_path):
    connection = Connection("shared", {"args": ["global"]})
    await connection.connect()
    base = MCPToolCatalog()
    base.replace_server("shared", connection.tools)
    work = tmp_path / "work"
    work.mkdir()
    source = work / ".mcp.json"
    source.write_text("{invalid", encoding="utf-8")
    owner = await runtime(work, base=base)
    try:
        assert not owner.catalog.snapshot()
        with pytest.raises(ProjectMCPError) as caught:
            await owner.read_resource("shared", "fixture://body")
        assert caught.value.code == "MCP_CONFIGURATION_INVALID"
        with pytest.raises(McpAppError, match="MCP_CONFIGURATION_INVALID"):
            mcp_loader.current_mcp_app_binding("shared", frozenset(), owner=owner)

        async def execution():
            yield await invoke_tool_once(connection.tools[0], {})
        events = ProjectMCPEvents(execution(), owner)
        denied = await asyncio.create_task(anext(events))
        assert not denied.success and "MCP_CONFIGURATION_INVALID" in denied.error
        assert current_project_mcp() is None and not connection.session.calls
        await asyncio.create_task(events.aclose())
        assert current_project_mcp() is None
        assert (await invoke_tool_once(connection.tools[0], {})).success
        source.unlink()
        await owner.manage("reload", is_idle=lambda: True)
        assert owner.catalog.snapshot()
        valid = owner.snapshot
        source.write_text("{invalid", encoding="utf-8")
        with pytest.raises(ValueError):
            await owner.manage("reload", is_idle=lambda: True)
        assert owner.snapshot is valid and not owner.list()["diagnostics"]
        with bind_project_mcp(owner):
            assert (await invoke_tool_once(connection.tools[0], {})).success
    finally:
        await owner.close()
    assert connection.disconnects == 0


async def test_direct_sdk_run_rejects_borrowed_mcp_target_for_invalid_project(tmp_path):
    (tmp_path / ".mcp.json").write_text("{invalid", encoding="utf-8")
    connection = Connection("shared", {"args": ["global"]})
    await connection.connect()
    target = connection.tools[0]
    model = Model()
    requested = False

    async def generate(messages, **kwargs):
        nonlocal requested
        if not requested:
            requested = True
            yield StreamEvent(type="finish", finish_reason="tool", tool_calls=[
                ToolCall(id="forbidden", type="function", function=FunctionCall(name=target.name, arguments={}))])
        else:
            yield StreamEvent(type="text", delta="Non-MCP completion remains available.")
            yield StreamEvent(type="finish", finish_reason="stop")

    model.generate_stream = generate
    agent = Agent(model, tools=[target], enable_builtin_tools=False, deferred_mcp_loading_enabled=False,
                  workspace_dir=tmp_path, system_prompt="Fixed policy.")
    try:
        await agent.aadd_user_message("Try the named tool and report its result")
        events = [event async for event in agent.run_events()]
        assert events and not connection.session.calls
        result = next(message for message in agent.messages if message.role == "tool")
        assert "MCP_CONFIGURATION_INVALID" in result.content
        assert current_project_mcp() is None
        assert (await invoke_tool_once(target, {})).success
    finally:
        await agent.aclose()


async def test_identical_names_route_each_session_tools_resources_and_apps(tmp_path):
    first = await runtime(tmp_path / "a", explicit=({"shared": {"command": "fixture", "args": ["A"]}},))
    second = await runtime(tmp_path / "b", explicit=({"shared": {"command": "fixture", "args": ["B"]}},))
    try:
        for owner, label in ((first, "A"), (second, "B")):
            connection = owner.get_connection("shared")
            assert (await connection.tools[0].execute()).content == label
            assert (await owner.read_resource("shared", "fixture://body"))["contents"][0]["text"] == label
            binding = mcp_loader.current_mcp_app_binding("shared", frozenset(), owner=owner)
            tool = mcp_loader.resolve_mcp_app_tool("shared", "lookup", server_identity=binding.server_identity,
                generation=binding.generation, allowed_connector_ids=frozenset(), owner=owner)
            assert tool is connection.tools[0]
        with pytest.raises(McpAppError):
            mcp_loader.resolve_mcp_app_tool("shared", "lookup", server_identity=first.get_connection("shared").server_identity,
                allowed_connector_ids=frozenset(), owner=second)
        await first.close()
        assert (await second.get_connection("shared").tools[0].execute()).content == "B"
        with pytest.raises(ProjectMCPError, match="closed"):
            await first.read_resource("shared", "fixture://body")
    finally:
        await first.close()
        await second.close()


async def test_ordinary_resources_use_current_session_connector_selection(tmp_path, monkeypatch):
    connection = Connection("connector-server", {"args": ["connector"]})
    await connection.connect()
    connection.connector_id = "fixture-connector"
    monkeypatch.setattr(mcp_loader, "_mcp_connections", [connection])
    monkeypatch.setitem(mcp_loader._mcp_connection_epochs, connection.name, connection._app_epoch)
    owner = await runtime(tmp_path)
    selected = set()
    owner.allowed_connector_ids_provider = lambda: frozenset(selected)
    try:
        with pytest.raises(ProjectMCPError) as caught:
            await owner.read_resource(connection.name, "fixture://body")
        assert caught.value.code == "MCP_RESOURCE_NOT_ALLOWED" and not connection.session.calls
        selected.add("fixture-connector")
        assert (await owner.read_resource(connection.name, "fixture://body"))["contents"][0]["text"] == "connector"
    finally:
        await owner.close()


async def test_network_recovery_keeps_owner_and_does_not_retry_auth_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_loader, "_MCP_NETWORK_RECOVERY_DELAYS", (0,))
    source = ({"remote": {"url": "https://fixture.invalid/mcp"}},)
    first = await runtime(tmp_path / "first", explicit=source)
    peer = await runtime(tmp_path / "peer", explicit=source)
    original, peer_connection = first.get_connection("remote"), peer.get_connection("remote")
    try:
        await first.update_network_state(False)
        original.session = None
        original.last_error = "network lost"
        first.connection_interrupted(original)
        assert await first.update_network_state(True) == 1
        current = first.get_connection("remote")
        assert current is not original and current.owner is first
        assert peer.get_connection("remote") is peer_connection and peer_connection.disconnects == 0
        assert original.disconnects == 1
        count = len(Connection.instances)
        await first.update_network_state(False)
        current.last_auth_status = 401
        current.session = None
        first.connection_interrupted(current)
        assert await first.update_network_state(True) == 0
        assert len(Connection.instances) == count
    finally:
        await first.close()
        await peer.close()



async def test_snapshot_rebind_and_host_reload_require_changed_project_approval(tmp_path):
    configuration(tmp_path / "work", "first")
    owner = await runtime(tmp_path / "work")
    await approve(owner)
    fingerprint = owner.list()["servers"][0]["fingerprint"]
    configuration(tmp_path / "work", "changed")
    rebound = owner.rebind(owner.session_id, owner.approvals.rebind())
    await rebound.start()
    try:
        assert (await rebound.read_resource("shared", "fixture://body"))["contents"][0]["text"] == "first"
        with pytest.raises(SettingsConflictError):
            await owner.manage("approve", name="shared", expected_fingerprint=fingerprint, is_idle=lambda: True)
        before = owner.snapshot
        with pytest.raises(ProjectMCPError) as busy:
            await owner.manage("reload", is_idle=lambda: False)
        assert busy.value.code == "SESSION_BUSY" and owner.snapshot is before
        await owner.manage("reload", is_idle=lambda: True)
        assert owner.list()["servers"][0]["state"] == "pending"
        assert not owner.catalog.snapshot()
        await approve(owner)
        assert (await owner.read_resource("shared", "fixture://body"))["contents"][0]["text"] == "changed"
        assert (await rebound.read_resource("shared", "fixture://body"))["contents"][0]["text"] == "first"
    finally:
        await owner.close()
        await rebound.close()


async def test_revoke_fences_new_calls_and_settles_inflight_on_original_owner(tmp_path):
    configuration(tmp_path / "work")
    owner = await runtime(tmp_path / "work")
    await approve(owner)
    connection = owner.get_connection("shared")
    tool = connection.tools[0]
    session = connection.session
    session.entered, session.release = asyncio.Event(), asyncio.Event()
    call = asyncio.create_task(tool.execute())
    await asyncio.wait_for(session.entered.wait(), 2)
    row = owner.list()["servers"][0]
    revoke = asyncio.create_task(owner.manage("revoke", name="shared", expected_fingerprint=row["fingerprint"], is_idle=lambda: True))
    try:
        for _ in range(100):
            if not owner.snapshot.entries[0].approved:
                break
            await asyncio.sleep(.001)
        assert not owner.snapshot.entries[0].approved and not revoke.done()
        denied = await tool.execute()
        assert not denied.success and "approval" in denied.error
        session.release.set()
        assert (await call).success
        await revoke
        assert connection.disconnects == 1
    finally:
        session.release.set()
        await asyncio.gather(call, revoke, return_exceptions=True)
        await owner.close()


async def test_variables_expand_only_for_connection_and_missing_value_is_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECT_MCP_LABEL", "fictional-token-秘密")
    owner = await runtime(tmp_path / "work", explicit=({"shared": {
        "command": "fixture", "env": {"LABEL": "${PROJECT_MCP_LABEL}"}},},))
    try:
        assert owner.get_connection("shared").label == "fictional-token-秘密"
        assert owner.snapshot.entries[0].config["env"]["LABEL"] == "${PROJECT_MCP_LABEL}"
        assert "fictional-token" not in owner.redact("shared", "failed fictional-token-秘密")
    finally:
        await owner.close()
    missing = await runtime(tmp_path / "other", explicit=({"shared": {
        "command": "${PROJECT_MCP_ABSENT}"}},))
    try:
        result = missing.list()
        assert result["servers"][0]["state"] == "failed"
        assert "PROJECT_MCP_ABSENT" in result["diagnostics"][0]["message"]
    finally:
        await missing.close()


@pytest.mark.parametrize("owner", ["system", "connector"])
async def test_protected_owner_names_are_checked_before_global_discovery(tmp_path, monkeypatch, owner):
    path = tmp_path / f"{owner}.json"
    path.write_text(json.dumps({"mcpServers": {"protected": {"command": "host"}}}), encoding="utf-8")
    monkeypatch.setenv(f"BOX_AGENT_{owner.upper()}_MCP_CONFIG_PATH", str(path))
    service = await runtime(tmp_path / "work", explicit=({"protected": {"command": "project"}},))
    try:
        assert not Connection.instances and not service.snapshot.entries
        assert service.list()["diagnostics"][0]["code"] == "MCP_CONFIGURATION_INVALID"
    finally:
        await service.close()


async def test_ordinary_resources_reject_app_visibility_and_app_uri(tmp_path):
    owner = await runtime(tmp_path / "work", explicit=({"shared": {"command": "fixture"}},))
    try:
        connection = owner.get_connection("shared")
        connection.session.visibility = ["app"]
        for uri in ("fixture://body", "ui://card"):
            with pytest.raises(ProjectMCPError) as error:
                await owner.read_resource("shared", uri)
            assert error.value.code == "MCP_RESOURCE_NOT_ALLOWED"
        assert not connection.session.calls
        connection.resource_capable = False
        with pytest.raises(ProjectMCPError) as error:
            await owner.read_resource("shared", "fixture://body")
        assert error.value.code == "MCP_RESOURCES_UNSUPPORTED"
    finally:
        await owner.close()


async def test_composite_v2_search_and_cached_routes_apply_actual_command_ceiling(tmp_path):
    owner = await runtime(tmp_path / "work", explicit=({"shared": {"command": "fixture"}},))
    activated = OrderedDict()
    search = ToolSearchTool(owner.catalog, activated)
    manager = MCPToolExposureManager(owner.catalog, activated)
    call = CallTool()
    manager.enable_stable_prefix(search)
    tools = [search, call]
    try:
        initial = prepare_tools(tools, tool_exposure=manager)
        assert {item.name for item in initial.definitions} == {"tool_search", "call_tool"}
        with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, ["mcp__shared__lookup"])):
            available = prepare_tools(tools, tool_exposure=manager)
            assert {item.name for item in available.definitions} == {"tool_search", "call_tool"}
            found = await search.execute(tool_names=["mcp__shared__lookup", "mcp__shared__modify"])
            assert found.success and "mcp__shared__lookup" in found.content
            assert "\"name\": \"mcp__shared__modify\"" not in found.content
        with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, [])):
            empty = prepare_tools(tools, tool_exposure=manager)
            assert empty.definitions == () and not empty.routed_targets
    finally:
        await owner.close()


async def test_eager_session_catalog_keeps_only_injected_base_tools_and_never_rewrites_generation(tmp_path):
    foreign = Connection("unrelated", {"command": "fixture"})
    await foreign.connect()
    global_catalog = MCPToolCatalog()
    global_catalog.replace_server(foreign.name, foreign.tools)
    owner = await runtime(tmp_path / "work", base=global_catalog)
    agent = Agent(object(), tools=[], workspace_dir=tmp_path / "work", system_prompt="fixture",
                  deferred_mcp_loading_enabled=False)
    agent.project_mcp = owner
    try:
        before = foreign.tools[0].mcp_generation
        agent._bind_project_mcp()
        assert not owner.catalog.snapshot()
        assert not any(name.startswith("mcp__unrelated") for name in agent.tools)
        assert foreign.tools[0].mcp_generation == before
    finally:
        await agent.aclose()


async def test_reload_applies_external_approval_changes_to_owned_connections(tmp_path):
    work = tmp_path / "work"
    configuration(work)
    owner = await runtime(work)
    await approve(owner)
    target = owner.snapshot.entries[0].target()
    external = await ProjectApprovalStore.open(work)
    connection = owner.get_connection("shared")
    original = owner.snapshot
    try:
        await external.set_approved(target, False)
        assert owner.snapshot is original
        assert owner.get_connection("shared") is connection
        await owner.manage("reload", is_idle=lambda: True)
        assert not owner.snapshot.entries[0].approved
        assert not owner.catalog.snapshot() and connection.disconnects == 1
        with pytest.raises(ProjectMCPError, match="approval"):
            owner.get_connection("shared")
        await external.set_approved(target, True)
        assert not owner.snapshot.entries[0].approved
        await owner.manage("reload", is_idle=lambda: True)
        restored = owner.get_connection("shared")
        assert restored is not connection and restored.disconnects == 0
        assert (await owner.read_resource("shared", "fixture://body"))["contents"][0]["text"] == "project"
        snapshot, records = owner.snapshot, owner.approvals._records
        owner.approvals.path.write_text("{invalid", encoding="utf-8")
        with pytest.raises(ValueError):
            await owner.manage("reload", is_idle=lambda: True)
        assert owner.snapshot is snapshot and owner.approvals._records is records
        assert owner.get_connection("shared") is restored and restored.disconnects == 0
    finally:
        await owner.close()


async def test_cancelled_approval_retains_cancellation_when_rollback_conflicts(tmp_path, monkeypatch):
    work = tmp_path / "work"
    configuration(work)
    owner = await runtime(work)
    snapshot = owner.snapshot
    target = snapshot.entries[0].target()
    entered, release = threading.Event(), threading.Event()
    candidate = owner._candidate
    calls = 0

    def held_candidate(*args, **kwargs):
        nonlocal calls
        result = candidate(*args, **kwargs)
        calls += 1
        if calls == 2:
            entered.set()
            assert release.wait(5)
        return result

    monkeypatch.setattr(owner, "_candidate", held_candidate)
    task = asyncio.create_task(approve(owner))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        task.cancel()
        external = await ProjectApprovalStore.open(work)
        await external.set_approved(target, False)
        latest = external.path.read_bytes()
        release.set()
        with pytest.raises(asyncio.CancelledError) as caught:
            await task
        pending, seen, conflicts = [caught.value], set(), []
        while pending:
            error = pending.pop()
            if id(error) in seen:
                continue
            seen.add(id(error))
            if isinstance(error, SettingsConflictError):
                conflicts.append(error)
            pending.extend(value for value in (error.__cause__, error.__context__) if value is not None)
        assert conflicts
        assert task.cancelled() and owner.snapshot is snapshot
        assert not owner.snapshot.entries[0].approved and not owner.connections
        assert external.path.read_bytes() == latest
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await owner.close()


@pytest.mark.parametrize("leased", [False, True], ids=["owned-session", "owned-lease"])
@pytest.mark.parametrize("outcome", ["not-sent", "session-rejected", "reply-body-lost", "business-error"])
async def test_owned_app_preserves_actual_transport_outcome(tmp_path, leased, outcome):
    owner = await runtime(tmp_path / "work", explicit=({"fixture": {"command": "fixture"}},))
    connection = owner.get_connection("fixture")
    target = next(tool for tool in connection.tools if tool.remote_name == "modify")
    binding = mcp_loader.current_mcp_app_binding("fixture", frozenset(), owner=owner)
    send, peer_read = anyio.create_memory_object_stream(0)
    peer_send, receive = anyio.create_memory_object_stream(0)
    delivered = []
    try:
        async with peer_read, peer_send, mcp_loader.ClientSession(receive, send) as session:
            session._tool_output_schemas["modify"] = None

            @asynccontextmanager
            async def lease():
                yield session

            if leased:
                target._session_lease = lease
            else:
                connection.session = session
                for tool in connection.tools:
                    tool._session = session
            if outcome == "not-sent":
                await peer_read.aclose()
            task = asyncio.create_task(mcp_loader.call_mcp_app_tool(
                "fixture", "modify", {}, server_identity=binding.server_identity,
                generation=binding.generation, allowed_connector_ids=frozenset(), owner=owner,
            ))
            try:
                if outcome != "not-sent":
                    frame = (await asyncio.wait_for(peer_read.receive(), 2)).message.root
                    assert frame.method == "tools/call" and frame.params["name"] == "modify"
                    delivered.append(frame.id)
                    if outcome == "business-error":
                        response = types.JSONRPCResponse(jsonrpc="2.0", id=frame.id, result={
                            "content": [{"type": "text", "text": "Fixture write rejected by business rule"}],
                            "isError": True,
                        })
                        await peer_send.send(SessionMessage(types.JSONRPCMessage(response)))
                    else:
                        request = httpx.Request("POST", "https://fixture.invalid/mcp",
                            json=frame.model_dump(mode="json", by_alias=True, exclude_none=True),
                            headers={"mcp-session-id": "fixture-session"})
                        response = httpx.Response(404 if outcome == "session-rejected" else 200,
                            request=request, headers={"content-type": "application/json"}, content=b"")
                        session.observe_http_response(response, lambda: "fixture-session")
                        if outcome == "reply-body-lost":
                            await peer_send.send(httpx.ReadError("Fixture reply body interrupted", request=request))
                        else:
                            await peer_send.aclose()
                if outcome == "business-error":
                    result = await asyncio.wait_for(task, 2)
                    assert result["isError"] is True
                    assert result["content"][0]["text"] == "Fixture write rejected by business rule"
                else:
                    with pytest.raises(McpAppError) as caught:
                        await asyncio.wait_for(task, 2)
                    expected = {
                        "not-sent": ("APP_SERVER_UNAVAILABLE", mcp_loader.RequestNotSent),
                        "session-rejected": ("APP_SERVER_UNAVAILABLE", mcp_loader.SessionRejected),
                        "reply-body-lost": ("MCP_APP_OUTCOME_UNKNOWN", mcp_loader.ReplyBodyLost),
                    }
                    code, error_type = expected[outcome]
                    assert caught.value.code == code and isinstance(caught.value.__cause__, error_type)
                assert len(delivered) == (0 if outcome == "not-sent" else 1)
                assert send.statistics().tasks_waiting_send == 0
                assert len(Connection.instances) == 1 and connection._active_tool_calls == 0
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    finally:
        await owner.close()


async def test_owned_app_lease_failure_is_not_a_sent_call(tmp_path):
    owner = await runtime(tmp_path / "work", explicit=({"fixture": {"command": "fixture"}},))
    connection = owner.get_connection("fixture")
    target = next(tool for tool in connection.tools if tool.remote_name == "modify")
    binding = mcp_loader.current_mcp_app_binding("fixture", frozenset(), owner=owner)

    @asynccontextmanager
    async def unavailable_lease():
        raise anyio.ClosedResourceError("Fixture lease unavailable")
        yield

    target._session_lease = unavailable_lease
    try:
        result = await mcp_loader.call_mcp_app_tool("fixture", "modify", {},
            server_identity=binding.server_identity, generation=binding.generation,
            allowed_connector_ids=frozenset(), owner=owner)
        assert result["isError"] is True
        assert "Fixture lease unavailable" in result["content"][0]["text"]
        assert not connection.session.calls and len(Connection.instances) == 1
        assert connection._active_tool_calls == 0
    finally:
        await owner.close()


@pytest.mark.parametrize("source", ["owned", "global", "connector"])
async def test_resource_failure_redacts_the_actual_connection_configuration(tmp_path, monkeypatch, source):
    placeholder = "fixture-private-value"
    config = {"command": "fixture", "env": {"API_KEY": placeholder}}
    owner = await runtime(tmp_path / "work", explicit=({"shared": config},) if source == "owned" else ())
    if source == "owned":
        connection = owner.get_connection("shared")
    else:
        connection = Connection("shared", config)
        connection._diagnostic_config = config
        await connection.connect()
        connection.connector_id = "fixture-connector" if source == "connector" else None
        monkeypatch.setattr(mcp_loader, "_mcp_connections", [connection])
        monkeypatch.setattr(mcp_loader, "_mcp_connection_epochs", {"shared": connection._app_epoch})
        owner.allowed_connector_ids_provider = lambda: frozenset({"fixture-connector"})

    async def failure(uri):
        raise mcp_loader.McpError(types.ErrorData(code=-32000, message="Fixture rejected " + placeholder))

    connection.session.read_resource = failure
    try:
        with pytest.raises(ProjectMCPError) as caught:
            await owner.read_resource("shared", "fixture://body")
        assert caught.value.code == "MCP_RESOURCE_READ_FAILED"
        assert placeholder not in str(caught.value) and "Fixture rejected" in str(caught.value)
        assert connection._active_tool_calls == 0
    finally:
        await owner.close()
        if source != "owned":
            await connection.disconnect()


@pytest.mark.parametrize("newer", ["none", "different_bytes", "same_bytes", "same_store_owner"])
@pytest.mark.parametrize("cancel", [False, True])
async def test_approval_cleanup_preserves_all_diagnostic_links_and_owners(tmp_path, monkeypatch, newer, cancel):
    import box_agent.project_mcp as module

    work = tmp_path / "work"
    configuration(work)
    owner = await runtime(work)
    store = owner.approvals
    snapshot, records, records_owner = owner.snapshot, store._records, store._records_owner
    target = snapshot.entries[0].target()
    entered, release = asyncio.Event(), asyncio.Event()
    original_io = module.run_session_io
    candidates = 0
    cancellations, cleanup_errors = [], []
    original_cause = ValueError("MCP approval cancellation cause")
    original_context = LookupError("MCP approval cancellation context")
    cleanup_cause = OSError("MCP approval cleanup cause")
    cleanup_context = RuntimeError("MCP approval cleanup context")
    rollback = ApprovalChange.rollback

    async def record_rollback(change):
        try:
            await rollback(change)
        except SettingsConflictError as error:
            error.__cause__, error.__context__ = cleanup_cause, cleanup_context
            cleanup_errors.append(error)
            raise

    monkeypatch.setattr(ApprovalChange, "rollback", record_rollback)

    async def hold_candidate(operation, *args, **kwargs):
        nonlocal candidates
        value = await original_io(operation, *args, **kwargs)
        if getattr(operation, "__self__", None) is owner and getattr(operation, "__name__", "") == "_candidate":
            candidates += 1
            if candidates == 2:
                entered.set()
                try:
                    await release.wait()
                except asyncio.CancelledError as error:
                    error.__cause__, error.__context__ = original_cause, original_context
                    cancellations.append(error)
                    raise
                raise ValueError("MCP approval candidate verification failed")
        return value

    monkeypatch.setattr(module, "run_session_io", hold_candidate)
    task = asyncio.create_task(approve(owner))
    replacement = None
    try:
        await asyncio.wait_for(entered.wait(), 3)
        written = store.path.read_bytes()
        if newer != "none":
            later = store if newer == "same_store_owner" else await ProjectApprovalStore.open(work)
            await later.set_approved(target, newer != "different_bytes")
            replacement = (store.path.read_bytes(), store.path.stat())
            assert (replacement[0] == written) is (newer in {"same_bytes", "same_store_owner"})
            if newer == "same_store_owner":
                records, records_owner = store._records, store._records_owner
        if cancel:
            task.cancel()
        else:
            release.set()
        expected = asyncio.CancelledError if cancel else (ValueError if newer == "none" else SettingsConflictError)
        with pytest.raises(expected) as caught:
            await asyncio.wait_for(task, 3)
        assert task.cancelled() is cancel
        assert owner.snapshot is snapshot and not owner.snapshot.entries[0].approved
        assert not owner.connections
        assert store._records is records and store._records_owner is records_owner
        pending, seen, errors = [caught.value], set(), []
        while pending:
            error = pending.pop()
            if id(error) in seen:
                continue
            seen.add(id(error))
            errors.append(error)
            pending.extend(item for item in (error.__cause__, error.__context__) if item is not None)
        if cancel:
            assert len(cancellations) == 1 and id(cancellations[0]) in seen
            assert id(original_cause) in seen and id(original_context) in seen
            if replacement is not None:
                assert id(cleanup_cause) in seen and id(cleanup_context) in seen
        if replacement is not None:
            assert len(cleanup_errors) == 1 and id(cleanup_errors[0]) in seen
            assert any(isinstance(error, SettingsConflictError) for error in errors)
            content, identity = replacement
            assert store.path.read_bytes() == content
            current = store.path.stat()
            assert (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) == (
                identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
            )
        else:
            assert not cleanup_errors and not store.path.exists()
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await owner.close()


@pytest.mark.parametrize("same_bytes", [False, True], ids=["different-bytes", "same-bytes"])
async def test_cancelled_approval_keeps_all_diagnostics_and_newer_writer(tmp_path, monkeypatch, same_bytes):
    import box_agent.project_mcp as project_mcp
    from box_agent.project_approvals import ApprovalChange
    from box_agent.settings_store import _write_bytes

    work = tmp_path / "work"
    configuration(work)
    owner = await runtime(work)
    snapshot, records = owner.snapshot, owner.approvals._records
    records_owner = owner.approvals._records_owner
    candidate = owner._candidate
    run_io, rollback = project_mcp.run_session_io, ApprovalChange.rollback
    entered, blocked = asyncio.Event(), asyncio.Event()
    calls = 0
    cancellations = []
    old_cause = ValueError("original cancellation cause")
    old_context = OSError("original cancellation context")
    cleanup_cause = ValueError("rollback cause")
    cleanup_context = OSError("rollback context")

    async def hold_recheck(function, *args, **kwargs):
        nonlocal calls
        if function == candidate:
            calls += 1
            if calls == 2:
                entered.set()
                try:
                    await blocked.wait()
                except asyncio.CancelledError as error:
                    cancellations.append(error)
                    error.__cause__, error.__context__ = old_cause, old_context
                    raise
        return await run_io(function, *args, **kwargs)

    async def record_rollback(change):
        try:
            await rollback(change)
        except SettingsConflictError as error:
            error.__cause__, error.__context__ = cleanup_cause, cleanup_context
            raise

    monkeypatch.setattr(project_mcp, "run_session_io", hold_recheck)
    monkeypatch.setattr(ApprovalChange, "rollback", record_rollback)
    task = asyncio.create_task(approve(owner))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        path = owner.approvals.path
        external = path.read_bytes() if same_bytes else b'{"version": 1, "entries": []}\n'
        await asyncio.to_thread(_write_bytes, path, external)
        replacement_inode = path.stat().st_ino
        task.cancel()
        with pytest.raises(asyncio.CancelledError) as failed:
            await task
        assert task.cancelled() and len(cancellations) == 1
        pending, reachable = [failed.value], {}
        while pending:
            error = pending.pop()
            if id(error) in reachable:
                continue
            reachable[id(error)] = error
            pending.extend(link for link in (error.__cause__, error.__context__) if link is not None)
        assert id(cancellations[0]) in reachable
        assert all(id(error) in reachable for error in (old_cause, old_context, cleanup_cause, cleanup_context))
        assert any(isinstance(error, SettingsConflictError) for error in reachable.values())
        assert owner.snapshot is snapshot and owner.approvals._records is records
        assert owner.approvals._records_owner is records_owner and not owner.connections
        assert path.read_bytes() == external and path.stat().st_ino == replacement_inode
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await owner.close()
