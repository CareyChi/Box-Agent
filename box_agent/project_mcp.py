"""Session-owned MCP sources layered over the unchanged host registry."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
from typing import Any

from .mcp_configuration import mcp_configuration_path, read_mcp_configuration
from .project_approvals import ApprovalTarget, ProjectApprovalStore, config_fingerprint
from .session_log import run_session_io
from .settings_store import SettingsConflictError, _link_cleanup_diagnostics
from .tools import mcp_loader as loader
from .tools.mcp_apps import McpAppError, tool_visibility
from .tools.mcp_config_format import expand_mcp_config, redact_mcp_diagnostic, validate_server_config, validate_server_name
from .tools.mcp_tool_catalog import MCPToolCatalog, MCPToolEntry


_current_owner = ContextVar("session_mcp_owner", default=None)


def current_project_mcp():
    return _current_owner.get()


@contextmanager
def bind_project_mcp(owner):
    token = _current_owner.set(owner)
    try:
        yield
    finally:
        _current_owner.reset(token)


class ProjectMCPEvents:
    def __init__(self, events, owner):
        self.events, self.owner = events.__aiter__(), owner

    def __aiter__(self):
        return self

    async def __anext__(self):
        with bind_project_mcp(self.owner):
            return await self.events.__anext__()

    async def aclose(self):
        if close := getattr(self.events, "aclose", None):
            with bind_project_mcp(self.owner):
                await close()


class ProjectMCPError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class MCPSourceEntry:
    name: str
    scope: str
    source_path: str
    configuration: str
    fingerprint: str
    approved: bool

    @property
    def config(self):
        return json.loads(self.configuration)

    def target(self):
        return ApprovalTarget("mcp", "project", self.source_path, self.name, self.fingerprint)


@dataclass(frozen=True)
class ProjectMCPSnapshot:
    generation: int
    entries: tuple[MCPSourceEntry, ...]


class _ExistingToolCatalog(MCPToolCatalog):
    def __init__(self, tools):
        super().__init__()
        self._snapshot = tuple(MCPToolEntry(
            tool_id=tool.mcp_tool_id, model_name=tool.name, server_name=tool.server_name,
            description=getattr(tool, "mcp_search_description", tool.description), tool=tool,
            generation=tool.mcp_generation, always_load=tool.mcp_always_load,
            connector_id=tool.mcp_connector_id, connector_name=tool.mcp_connector_name,
            remote_name=tool.remote_name) for tool in tools if getattr(tool, "mcp_tool_id", None) is not None)

    def snapshot(self):
        return self._snapshot

    def get(self, tool_id):
        return next((entry for entry in self._snapshot if entry.tool_id == tool_id), None)


class SessionMCPCatalog(MCPToolCatalog):
    """A read-only view; base tools retain their original generation and owner."""
    read_only = True

    def __init__(self, runtime, base):
        super().__init__()
        self.runtime, self.base = runtime, base

    def snapshot(self):
        if self.runtime.closed or self.runtime._diagnostics:
            return ()
        names = self.runtime.shadowed_names
        entries = [entry for entry in self.base.snapshot() if entry.server_name not in names]
        entries.extend(self.runtime.owned_catalog.snapshot())
        return tuple(sorted(entries, key=lambda entry: entry.tool_id))

    def get(self, tool_id):
        return next((entry for entry in self.snapshot() if entry.tool_id == tool_id), None)

    @property
    def initial_loading(self):
        return self.base.initial_loading or self.runtime.owned_catalog.initial_loading

    @property
    def loading(self):
        return self.base.loading or self.runtime.owned_catalog.loading

    async def wait_until_ready(self, timeout):
        async def ready():
            return all(await asyncio.gather(self.base.wait_until_ready(timeout),
                                           self.runtime.owned_catalog.wait_until_ready(timeout)))
        try:
            return await asyncio.wait_for(ready(), timeout)
        except asyncio.TimeoutError:
            return False

    def replace_server(self, *args, **kwargs):
        raise TypeError("Session MCP catalog is read-only")

    def remove_server(self, *args, **kwargs):
        raise TypeError("Session MCP catalog is read-only")


class ProjectMCPRuntime:
    def __init__(self, workspace, session_id, *, approvals, home=None, explicit_sources=(), snapshot=None,
                 base_catalog=None, connection_factory=None):
        self.workspace, self.session_id = Path(workspace).resolve(), session_id
        self.approvals, self.home = approvals, home
        self.explicit_sources = tuple(json.dumps(value, ensure_ascii=False, sort_keys=True) for value in explicit_sources)
        self.snapshot = snapshot or ProjectMCPSnapshot(0, ())
        self.owned_catalog = MCPToolCatalog()
        self.catalog = SessionMCPCatalog(self, base_catalog or loader.get_mcp_tool_catalog())
        self.connections = {}
        self._errors: dict[str, str] = {}
        self._diagnostics: list[dict[str, str]] = []
        self._locks: dict[str, asyncio.Lock] = {}
        self._lock = asyncio.Lock()
        self._retiring: set[asyncio.Task] = set()
        self._recoveries: dict[str, asyncio.Task] = {}
        self._interrupted: dict[str, str] = {}
        self._network_online = None
        self._network_epoch = 0
        self.on_tools_changed = None
        self.allowed_connector_ids_provider = None
        self._eager_base_bound = isinstance(self.catalog.base, _ExistingToolCatalog)
        self.closed = False
        self.connection_factory = connection_factory or loader.build_session_mcp_connection

    @classmethod
    async def load(cls, workspace, session_id, *, approvals, home=None, explicit_sources=(), **kwargs):
        runtime = cls(workspace, session_id, approvals=approvals, home=home, explicit_sources=explicit_sources, **kwargs)
        try:
            runtime.snapshot = await run_session_io(runtime._candidate, 1)
        except (ValueError, OSError) as error:
            runtime._diagnostics.append({"code": "MCP_CONFIGURATION_INVALID", "message": type(error).__name__})
        await runtime.start()
        return runtime

    @property
    def shadowed_names(self):
        return frozenset(entry.name for entry in self.snapshot.entries)

    def bind_existing_tools(self, tools):
        self.catalog.base = _ExistingToolCatalog(tools)
        self._eager_base_bound = True

    @staticmethod
    def protected_names():
        names = {name for name, definition in loader._mcp_server_definitions.items()
                 if definition.owner in {"system", "connector"}}
        primary_path = loader.get_mcp_config_path() or str(mcp_configuration_path(Path("."), "user"))
        for source in loader.configured_mcp_sources(primary_path):
            if source.owner in {"system", "connector"}:
                names.update(read_mcp_configuration(source.path)["mcpServers"])
        import os
        raw = os.environ.get("BOX_AGENT_RESERVED_MCP_SERVER_NAMES", "")
        if raw:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                names.update(item for item in parsed if isinstance(item, str))
        return frozenset(names)

    def _candidate(self, generation, *, approvals=None):
        approvals = self.approvals if approvals is None else approvals
        protected = self.protected_names()
        project_path = mcp_configuration_path(self.workspace, "project", home=self.home)
        sources = [("project", str(project_path), read_mcp_configuration(project_path)["mcpServers"])]
        sources.extend(("session", f"<session:{index}>", json.loads(raw))
                       for index, raw in enumerate(self.explicit_sources))
        entries = {}
        for scope, path, servers in sources:
            if not isinstance(servers, dict):
                raise ValueError("MCP session source must be a server object")
            for name, config in servers.items():
                validate_server_name(name)
                if name in protected:
                    raise ValueError("MCP source uses a protected server name")
                config = validate_server_config(config)
                fingerprint = config_fingerprint(config)
                entry = MCPSourceEntry(name, scope, path, json.dumps(config, ensure_ascii=False, sort_keys=True),
                                       fingerprint, scope == "session")
                entries[name] = replace(entry, approved=scope == "session" or approvals.is_approved(entry.target()))
        return ProjectMCPSnapshot(generation, tuple(entries.values()))

    def rebind(self, session_id, approvals):
        runtime = type(self)(self.workspace, session_id, approvals=approvals, home=self.home,
                             explicit_sources=tuple(json.loads(raw) for raw in self.explicit_sources),
                             snapshot=self.snapshot, base_catalog=self.catalog.base,
                             connection_factory=self.connection_factory)
        runtime._diagnostics = list(self._diagnostics)
        runtime.allowed_connector_ids_provider = self.allowed_connector_ids_provider
        return runtime

    def _entry(self, name):
        return next((entry for entry in self.snapshot.entries if entry.name == name), None)

    def list(self):
        rows = []
        for entry in self.snapshot.entries:
            connection = self.connections.get(entry.name)
            state = ("closed" if self.closed else "disabled" if entry.config.get("disabled") else
                     "pending" if not entry.approved else "failed" if entry.name in self._errors else
                     "connected" if connection and (connection.session is not None or connection.session_pool is not None)
                     else "configured")
            rows.append({"name": entry.name, "sourcePath": entry.source_path, "fingerprint": entry.fingerprint,
                         "approved": entry.approved, "state": state,
                         "toolCount": len(connection.tools) if connection and state == "connected" else 0})
        return {"generation": self.snapshot.generation, "servers": rows,
                "diagnostics": [*self._diagnostics, *({"name": name, "code": "MCP_CONNECTION_FAILED", "message": error}
                                                     for name, error in sorted(self._errors.items()))]}

    async def start(self):
        try:
            for entry in self.snapshot.entries:
                if entry.approved and not entry.config.get("disabled"):
                    await self.reconnect(entry.name)
        except BaseException:
            await self.close()
            raise

    def require_tool_binding(self, tool):
        if self.closed:
            raise ProjectMCPError("MCP_OWNER_CLOSED", "The session MCP owner is closed")
        if self._diagnostics:
            raise ProjectMCPError("MCP_CONFIGURATION_INVALID", "Repair and reload this session's MCP configuration before using MCP")
        if tool.server_name in self.shadowed_names:
            connection = self.get_connection(tool.server_name)
            if tool not in connection.tools:
                raise ProjectMCPError("MCP_BINDING_EXPIRED", "The tool does not belong to this session's selected MCP source")

    def get_connection(self, name, *, completed_call=False):
        if self.closed:
            raise ProjectMCPError("MCP_OWNER_CLOSED", "The session MCP owner is closed")
        if self._diagnostics:
            raise ProjectMCPError("MCP_CONFIGURATION_INVALID", "Repair and reload this session's MCP configuration before using MCP")
        if name in self.shadowed_names:
            entry = self._entry(name)
            if not entry.approved:
                raise ProjectMCPError("MCP_APPROVAL_REQUIRED", "The project MCP server requires host approval")
            connection = self.connections.get(name)
        else:
            connection = next((item for item in loader._mcp_connections if item.name == name), None)
        if connection is None or not completed_call and (connection._close_requested.is_set()
                or connection.session is None and connection.session_pool is None):
            raise ProjectMCPError("MCP_SERVER_UNAVAILABLE", "The selected MCP server is not connected")
        return connection

    def is_connection_current(self, connection):
        if self.closed:
            return False
        if connection.name in self.shadowed_names:
            entry = self._entry(connection.name)
            return bool(entry.approved and not entry.config.get("disabled") and self.connections.get(connection.name) is connection)
        return connection in loader._mcp_connections and connection._app_epoch is loader._mcp_connection_epochs.get(connection.name)

    def redact(self, name, message):
        entry = self._entry(name)
        return redact_mcp_diagnostic(message, entry.config) if entry else str(message)

    def connection_interrupted(self, connection):
        if self.connections.get(connection.name) is connection:
            self.owned_catalog.remove_server(connection.name)
            self._errors[connection.name] = self.redact(connection.name, connection.last_error or "MCP connection closed")
            if connection.is_remote_http and connection.last_auth_status not in {401, 403}:
                self._interrupted[connection.name] = self._entry(connection.name).fingerprint
                if connection._on_network_loss is not None:
                    connection._on_network_loss()
            if self.on_tools_changed is not None:
                self.on_tools_changed()

    def _start_network_recovery(self, name, epoch):
        task = self._recoveries.get(name)
        if task is not None and not task.done():
            return task
        fingerprint = self._interrupted.get(name)
        if fingerprint is None:
            return None

        async def recover():
            for delay in loader._MCP_NETWORK_RECOVERY_DELAYS:
                if delay:
                    await asyncio.sleep(delay)
                entry = self._entry(name)
                if (self.closed or epoch != self._network_epoch or entry is None or not entry.approved
                        or entry.config.get("disabled") or entry.fingerprint != fingerprint
                        or self._interrupted.get(name) != fingerprint):
                    return False
                result = await self.reconnect(name)
                if result.get("success"):
                    return True
                connection = self.connections.get(name)
                if connection is None or connection.last_auth_status in {401, 403}:
                    return False
            return False

        task = asyncio.create_task(recover(), name=f"session-mcp-recovery:{self.session_id}:{name}")
        self._recoveries[name] = task
        def finished(done):
            if self._recoveries.get(name) is done:
                self._recoveries.pop(name, None)
            if not done.cancelled():
                done.exception()
        task.add_done_callback(finished)
        return task

    async def update_network_state(self, online, *, initial=False):
        if self._network_online is online or initial and self._network_online is None:
            self._network_online = online
            return 0
        self._network_online = online
        self._network_epoch += 1
        epoch = self._network_epoch
        if not online or self.closed:
            return 0
        for connection in self.connections.values():
            if connection.is_remote_http and not connection._close_requested.is_set():
                connection._on_network_loss = lambda name=connection.name: self._start_network_recovery(name, epoch)
        tasks = [task for name in tuple(self._interrupted)
                 if (task := self._start_network_recovery(name, epoch)) is not None]
        if not tasks:
            return 0
        done, _ = await asyncio.wait(tasks, timeout=15)
        return sum(bool(task.result()) for task in done if not task.cancelled())

    async def _retire(self, connection):
        async def close():
            try:
                await asyncio.wait_for(connection._tool_calls_drained.wait(), loader._MCP_CONNECTION_CLOSE_TIMEOUT)
            finally:
                await connection.disconnect()
        task = asyncio.create_task(close())
        self._retiring.add(task)
        task.add_done_callback(self._retiring.discard)
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.shield(task)
            raise

    async def reconnect(self, name, *, expected_session=None):
        if name not in self.shadowed_names:
            if self.closed:
                raise ProjectMCPError("MCP_OWNER_CLOSED", "The session MCP owner is closed")
            return await loader.reconnect_mcp_server(name, expected_session=expected_session)
        async with self._locks.setdefault(name, asyncio.Lock()):
            entry = self._entry(name)
            if self.closed or entry is None or not entry.approved or entry.config.get("disabled"):
                raise ProjectMCPError("MCP_APPROVAL_REQUIRED", "The selected MCP source is not enabled")
            current = self.connections.get(name)
            if expected_session is not None and current is not None and current.session is not expected_session:
                return {"success": current.session is not None}
            self.owned_catalog.mark_server_loading(name)
            try:
                if current is not None:
                    self.connections.pop(name, None)
                    self.owned_catalog.remove_server(name)
                    await self._retire(current)
                config = expand_mcp_config(entry.config)
                validate_server_config(config)
                connection = self.connection_factory(name, config)
                connection.owner = self
                connection._diagnostic_config = entry.config
                self.connections[name] = connection
                with loader.quiet_mcp_output(), loader.filter_mcp_diagnostics(lambda value: self.redact(name, value)):
                    connected = await connection.connect()
                if not connected:
                    self._errors[name] = self.redact(name, connection.last_error or "MCP connection failed")
                    return {"success": False, "code": "MCP_CONNECTION_FAILED", "error": self._errors[name]}
                if self.closed or self._entry(name) is not entry:
                    self.connections.pop(name, None)
                    await self._retire(connection)
                    raise ProjectMCPError("MCP_SOURCE_CHANGED", "MCP source changed during connection")
                connection._app_epoch = object()
                connection.app_generation = self.owned_catalog.replace_server(name, connection.tools)
                self._errors.pop(name, None)
                self._interrupted.pop(name, None)
                if self.on_tools_changed is not None:
                    self.on_tools_changed()
                return {"success": True, "connected": True, "toolCount": len(connection.tools)}
            except asyncio.CancelledError:
                connection = self.connections.pop(name, None)
                if connection is not None:
                    await self._retire(connection)
                raise
            except (ValueError, OSError, RuntimeError) as error:
                self._errors[name] = self.redact(name, error)
                return {"success": False, "code": getattr(error, "code", "MCP_CONNECTION_FAILED"), "error": self._errors[name]}
            finally:
                self.owned_catalog.mark_server_ready(name)

    async def manage(self, action="status", *, name=None, expected_fingerprint=None, is_idle):
        if action == "status":
            return self.list()
        if action not in {"reload", "approve", "revoke"}:
            raise ValueError("MCP project action must be status, reload, approve or revoke")
        async with self._lock:
            if self.closed or not is_idle():
                raise ProjectMCPError("SESSION_BUSY", "Finish the active turn before changing MCP sources")
            change = None
            published = False

            def publish(candidate):
                nonlocal published
                if not is_idle() or self.closed:
                    raise ProjectMCPError("SESSION_BUSY", "Session became active before MCP publication")
                self.snapshot = candidate
                self._diagnostics.clear()
                published = True

            try:
                if action == "reload":
                    async with self.approvals.refreshed() as approvals:
                        candidate = await run_session_io(
                            self._candidate, self.snapshot.generation + 1, approvals=approvals,
                        )
                        publish(candidate)
                else:
                    candidate = await run_session_io(self._candidate, self.snapshot.generation + 1)
                    current = self._entry(name)
                    proposed = next((entry for entry in candidate.entries if entry.name == name), None)
                    if (current is None or proposed is None or current.scope != "project" or proposed.scope != "project"
                            or current.fingerprint != expected_fingerprint or proposed.fingerprint != expected_fingerprint):
                        raise SettingsConflictError("MCP configuration changed; reload before approving it")
                    change = await self.approvals.set_approved(proposed.target(), action == "approve")
                    checked = await run_session_io(self._candidate, candidate.generation)
                    if checked.entries != replace(candidate, entries=tuple(replace(entry, approved=action == "approve")
                            if entry.name == name else entry for entry in candidate.entries)).entries:
                        raise SettingsConflictError("MCP configuration changed during approval")
                    candidate = ProjectMCPSnapshot(candidate.generation, tuple(
                        replace(entry, approved=action == "approve") if entry.name == name else entry
                        for entry in self.snapshot.entries))
                    publish(candidate)
                for key, connection in tuple(self.connections.items()):
                    entry = self._entry(key)
                    if entry is None or not entry.approved or entry.config.get("disabled") or action == "reload" or key == name:
                        self.connections.pop(key, None)
                        self.owned_catalog.remove_server(key)
                        await self._retire(connection)
                for entry in self.snapshot.entries:
                    if entry.approved and not entry.config.get("disabled") and entry.name not in self.connections:
                        await self.reconnect(entry.name)
                return self.list()
            except asyncio.CancelledError as error:
                cancellation = error
                previous_links = (error.__cause__, error.__context__)
            except BaseException:
                if change is not None and not published:
                    await change.rollback()
                raise

            if change is not None and not published:
                try:
                    await change.rollback()
                except BaseException as cleanup_error:
                    _link_cleanup_diagnostics(cancellation, cleanup_error, previous_links)
                    raise cancellation from cleanup_error
            raise cancellation

    async def call_tool(self, tool, arguments, options, *, on_dispatch=None):
        connection = self.get_connection(tool.server_name)
        if tool not in connection.tools or tool._session is not connection.session:
            raise ProjectMCPError("MCP_BINDING_EXPIRED", "MCP tool belongs to an earlier connection")

        async def call(session):
            loader.check_mcp_app_dispatch()
            if on_dispatch is not None:
                on_dispatch(session)
            return await session.call_tool(tool.remote_name, arguments=arguments, **options)

        connection._active_tool_calls += 1
        connection._tool_calls_drained.clear()
        rejected = None
        try:
            if tool._session_lease is not None:
                async with tool._session_lease() as session:
                    return await call(session)
            return await call(connection.session)
        except loader.SessionRejected as error:
            rejected = error
        finally:
            connection._active_tool_calls -= 1
            if connection._active_tool_calls == 0:
                connection._tool_calls_drained.set()
        if rejected is not None:
            if loader.is_mcp_app_interaction():
                raise rejected
            await self.reconnect(tool.server_name, expected_session=tool._session)
            raise ProjectMCPError("MCP_SESSION_REINITIALIZED", "MCP session was reinitialized; the rejected call was not executed") from rejected

    async def read_resource(self, name, uri):
        if not isinstance(uri, str) or not uri or uri.startswith("ui://"):
            raise ProjectMCPError("MCP_RESOURCE_NOT_ALLOWED", "UI resources cannot be attached as ordinary input")
        connection = self.get_connection(name)
        if (connection.connector_id is not None and self.allowed_connector_ids_provider is not None
                and connection.connector_id not in self.allowed_connector_ids_provider()):
            raise ProjectMCPError("MCP_RESOURCE_NOT_ALLOWED", "The connector is not selected for this session")
        if not connection.resource_capable:
            raise ProjectMCPError("MCP_RESOURCES_UNSUPPORTED", "The MCP server does not declare resources")
        session = connection.session
        if session is None:
            raise ProjectMCPError("MCP_RESOURCES_UNSUPPORTED", "The MCP server has no ordinary resource session")
        connection._active_tool_calls += 1
        connection._tool_calls_drained.clear()
        try:
            async with loader._timeout(30):
                cursor = None
                seen = set()
                while True:
                    listing = await session.list_resources() if cursor is None else await session.list_resources(
                        params=loader.types.PaginatedRequestParams(cursor=cursor))
                    for resource in listing.resources:
                        if str(resource.uri) == uri and "model" not in tool_visibility(resource.model_dump(mode="json", by_alias=True)):
                            raise ProjectMCPError("MCP_RESOURCE_NOT_ALLOWED", "The resource is reserved for MCP Apps")
                    cursor = listing.nextCursor
                    if cursor is None:
                        break
                    if cursor in seen:
                        raise ProjectMCPError("MCP_RESOURCE_INVALID", "Resource listing contains a cursor cycle")
                    seen.add(cursor)
                if list_templates := getattr(session, "list_resource_templates", None):
                    cursor, seen = None, set()
                    while True:
                        try:
                            templates = await list_templates() if cursor is None else await list_templates(
                                params=loader.types.PaginatedRequestParams(cursor=cursor))
                        except loader.McpError as error:
                            if error.error.code == -32601:
                                break
                            raise
                        for template in templates.resourceTemplates:
                            descriptor = template.model_dump(mode="json", by_alias=True)
                            if "model" in tool_visibility(descriptor):
                                continue
                            pattern = ".*".join(re.escape(part) for part in re.split(r"\{[^{}]+\}", template.uriTemplate))
                            if re.fullmatch(pattern, uri):
                                raise ProjectMCPError("MCP_RESOURCE_NOT_ALLOWED", "The resource template is reserved for MCP Apps")
                        cursor = templates.nextCursor
                        if cursor is None:
                            break
                        if cursor in seen:
                            raise ProjectMCPError("MCP_RESOURCE_INVALID", "Resource template listing contains a cursor cycle")
                        seen.add(cursor)
                response = await session.read_resource(uri)
                value = response.model_dump(mode="json", by_alias=True, exclude_none=True)
                if not isinstance(value.get("contents"), list) or not value["contents"]:
                    raise ProjectMCPError("MCP_RESOURCE_INVALID", "The resource returned no contents")
                for content in value["contents"]:
                    if not isinstance(content, dict) or "model" not in tool_visibility(content) or str(content.get("uri", "")).startswith("ui://"):
                        raise ProjectMCPError("MCP_RESOURCE_NOT_ALLOWED", "The resource is reserved for MCP Apps")
                if not self.is_connection_current(connection):
                    raise ProjectMCPError("MCP_BINDING_EXPIRED", "MCP resource owner changed during preparation")
                return value
        except (ProjectMCPError, asyncio.CancelledError):
            raise
        except Exception as error:
            message = redact_mcp_diagnostic(error, connection._diagnostic_config)
            raise ProjectMCPError("MCP_RESOURCE_READ_FAILED", message) from None
        finally:
            connection._active_tool_calls -= 1
            if connection._active_tool_calls == 0:
                connection._tool_calls_drained.set()

    async def close(self):
        self.closed = True
        recoveries = tuple(self._recoveries.values())
        for task in recoveries:
            task.cancel()
        await asyncio.gather(*recoveries, return_exceptions=True)
        connections, self.connections = self.connections, {}
        self.owned_catalog.clear()
        for connection in connections.values():
            await self._retire(connection)
        if self._retiring:
            await asyncio.gather(*tuple(self._retiring))
