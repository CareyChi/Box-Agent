"""Terminal controls for the native MCP catalog and computer-use runtime."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import yaml

from .agent_session import AgentSession
from .agent_profiles import sync_profile_mcp_tools, sync_profile_native_tools
from .config import Config
from .session_log import SessionLogInUseError, _acquire_writer_lock, _release_writer_lock
from .terminal_auth import _write_private, _yaml
from .tools import mcp_loader as loader
from .tools.mcp_config_tool import _ALLOWED_SERVER_FIELDS
from .tools.mcp_sources import configured_mcp_sources, resolve_mcp_sources
from .user_paths import state_path


_management_lock = asyncio.Lock()


def _primary_path(config: Config) -> Path:
    active = loader.get_mcp_config_path()
    configured = Path(config.tools.mcp_config_path).expanduser()
    path = Path(active) if active else (
        configured if configured.is_absolute() else Config.find_config_file(config.tools.mcp_config_path)
        or state_path("config/mcp.json")
    )
    return path


def _sources(config: Config):
    return configured_mcp_sources(str(_primary_path(config)))


def _user_path(config: Config) -> Path:
    return state_path("config/mcp.json", next(source.path for source in _sources(config) if source.owner == "user"))


def _read(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"mcpServers": {}}
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise ValueError("MCP configuration must contain an mcpServers object")
    data.setdefault("mcpServers", {})
    return data


def _config_transaction(
    path: Path, mutate: Callable[[dict[str, Any]], Any], *, yaml_format: bool = False,
) -> Any:
    """Serialize fresh read/mutate/write across terminals without holding a network lock."""
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 10
    while True:
        try:
            lock = _acquire_writer_lock(path.with_name(path.name + ".lock"))
            break
        except SessionLogInUseError:
            if time.monotonic() >= deadline:
                raise ValueError("Another terminal is still updating this configuration; retry the command")
            time.sleep(.01)
    try:
        data = _yaml(path) if yaml_format else _read(path)
        result = mutate(data)
        contents = (yaml.safe_dump(data, allow_unicode=True, sort_keys=False) if yaml_format
                    else json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        _write_private(path, contents)
        return result
    finally:
        _release_writer_lock(lock)


def _redact_error(error: Any, definitions: dict[str, Any]) -> str | None:
    if not error:
        return None
    result = str(error)
    secrets = [value for definition in definitions.values()
               for field in ("env", "headers")
               for value in (definition.config.get(field) or {}).values()
               if isinstance(value, str) and value]
    for value in sorted(secrets, key=len, reverse=True):
        result = result.replace(value, "[redacted]")
    def clean_url(match):
        url = urlsplit(match.group())
        return urlunsplit((url.scheme, url.netloc.rsplit("@", 1)[-1], url.path, "", ""))
    return re.sub(r"https?://[^\s'\"<>]+", clean_url, result)


def mcp_status(config: Config) -> list[dict[str, Any]]:
    """Describe configured and live servers without exporting their credentials."""
    resolved = resolve_mcp_sources(_sources(config))
    runtime = {item["name"]: item for item in loader.get_mcp_status()}
    rows = []
    for name in sorted(set(resolved.servers) | set(runtime)):
        definition = resolved.servers.get(name)
        live = runtime.get(name, {})
        settings = definition.config if definition else {}
        enabled = config.tools.enable_mcp and not settings.get("disabled", False)
        rows.append({
            "name": name, "owner": live.get("owner") or (definition.owner if definition else "system"),
            "state": live.get("state") or ("configured" if enabled else "disabled"),
            "enabled": bool(enabled), "tool_count": live.get("toolCount", 0),
            "tools": live.get("tools", []),
            "transport": settings.get("type") or settings.get("transport") or ("streamable_http" if settings.get("url") else "stdio"),
            "auth_status": live.get("authStatus"),
            "error": _redact_error(live.get("error"), resolved.servers),
        })
    return rows


def _idle(session: AgentSession | None) -> None:
    if session is not None and (session.turn_active or session.run_handle.is_active):
        raise ValueError("Finish or interrupt the current turn before changing tools")


def _sync(config: Config, session: AgentSession | None) -> None:
    if session is None:
        return
    if not config.tools.mcp.deferred_loading_enabled:
        sync_profile_mcp_tools(session, loader.get_all_mcp_tools())
    if session.plugin_session is not None:
        from .plugins.cua.tools import NativeCuaTool

        service = loader._cua_service
        host = _cua_host_runtime()
        enabled = (config.tools.enable_mcp and service is not None and service.config.enabled
                   and not service.mcp_disabled and not service.uses_driver_tools
                   and (host is None or host.enabled))
        native_tools = [tool for tool in session.plugin_session.resources.tools
                        if isinstance(tool, NativeCuaTool)] if enabled else []
        sync_profile_native_tools(session, native_tools, managed_type=NativeCuaTool)


async def _ensure_loaded(config: Config, session: AgentSession | None) -> None:
    if session is not None and session.plugin_session is not None:
        task = session.plugin_session.resources.mcp_task
        if task is not None:
            await asyncio.shield(task)
    if loader.get_mcp_config_path() is None:
        path = _primary_path(config)
        if not path.exists():
            await asyncio.to_thread(_config_transaction, path, lambda data: None)
        await loader.load_mcp_tools_async(str(path), auth_file=config.llm.auth_file)


def _server_config(settings: dict[str, Any] | None) -> dict[str, Any]:
    from .tools.mcp_config_format import validate_server_config
    return validate_server_config(settings)


async def manage_mcp(
    config: Config, action: str, *, name: str = "",
    server_config: dict[str, Any] | None = None, session: AgentSession | None = None, scope: str = "user",
) -> dict[str, Any]:
    if scope not in {"user", "project"}:
        raise ValueError("MCP scope must be user or project")
    if scope == "project":
        if session is None:
            raise ValueError("Project MCP connection management requires a session")
        from .session_control import manage_session_mcp_config, manage_session_mcp_project, session_configuration_change, session_configuration_idle
        if action in {"list", "get", "add", "remove"}:
            return await manage_session_mcp_config(session, action, scope=scope, name=name, config=server_config)
        if action == "status":
            return session.project_mcp.list()
        if action in {"enable", "disable"}:
            if action == "enable":
                await manage_session_mcp_project(session, "reload")
            entry = next((item for item in session.project_mcp.list()["servers"] if item["name"] == name), None)
            if entry is None:
                raise ValueError("Project MCP server is not configured; reload its sources")
            return await manage_session_mcp_project(session, "approve" if action == "enable" else "revoke",
                                                    name=name, expected_fingerprint=entry["fingerprint"])
        if action == "reconnect":
            if name not in session.project_mcp.shadowed_names:
                raise ValueError("MCP server is not owned by this session")
            async with session_configuration_change(session):
                result = await session.project_mcp.reconnect(name)
                session.agent._bind_project_mcp()
                return result
        raise ValueError("MCP project action must be list, get, status, add, remove, enable, disable or reconnect")
    if action == "get":
        from .mcp_configuration import amanage_mcp_configuration
        return await amanage_mcp_configuration(session.agent.workspace_dir if session else Path.cwd(), action, scope=scope, name=name)
    if action in {"list", "status"}:
        return {"success": True, "servers": mcp_status(config)}
    if action not in {"add", "remove", "enable", "disable", "reconnect"}:
        raise ValueError(f"Unknown MCP action: {action}")
    name = name.strip()
    if not name or any(char.isspace() for char in name):
        raise ValueError("MCP server name must not be empty or contain whitespace")
    _idle(session)
    from .session_control import session_configuration_change
    async with _management_lock, (session_configuration_change(session) if session is not None else nullcontext()):
        path = _user_path(config)
        if action == "reconnect":
            resolved = resolve_mcp_sources(_sources(config))
        else:
            def mutate(data):
                resolved = resolve_mcp_sources(_sources(config))
                definition = resolved.servers.get(name)
                if definition is not None and definition.owner != "user":
                    raise ValueError("This MCP server is managed by its host; change its host settings")
                servers = data["mcpServers"]
                if action == "add":
                    if name in servers:
                        raise ValueError("An MCP server with this name already exists")
                    servers[name] = _server_config(server_config)
                else:
                    if name not in servers:
                        raise ValueError("This user MCP server is not configured")
                    if action == "remove":
                        del servers[name]
                    else:
                        servers[name]["disabled"] = action == "disable"
                return resolved

            resolved = await asyncio.to_thread(_config_transaction, path, mutate)
        if not config.tools.enable_mcp:
            return {"success": True, "action": action, "name": name, "connected": False,
                    "reason": "MCP is disabled in configuration", "servers": mcp_status(config)}
        await _ensure_loaded(config, session)
        result = await (loader.reconnect_mcp_server(name) if action == "reconnect" else loader.reconcile_mcp_sources("user"))
        _sync(config, session)
        rows = mcp_status(config)
        current = next((row for row in rows if row["name"] == name), None)
        success = bool(result.get("success"))
        if action in {"add", "enable", "reconnect"} and current is not None and current["enabled"]:
            success = success and current["state"] == "connected"
        return {"success": success, "action": action, "name": name,
                "config_path": str(path), "server": current,
                "error": _redact_error(result.get("error"), resolved.servers), "servers": rows}


def _cua_host_runtime():
    from .plugins.cua.config import CuaRuntimeConfig
    from .plugins.cua.runtime.connection import HOST_RUNTIME_ENV

    raw = os.environ.get(HOST_RUNTIME_ENV, "").strip()
    return CuaRuntimeConfig.model_validate(json.loads(raw)) if raw else None


def _cua_status(config: Config, service) -> dict[str, Any]:
    from .plugins.cua.driver import installed_driver
    from .plugins.cua.config import CuaConfig
    from .plugins.cua.pinned_release import installed_pinned_driver
    settings = CuaConfig.model_validate(config.plugins.get("cua") or {}) if service is None else service.settings
    host = _cua_host_runtime()
    host_allowed = host is None or host.enabled
    enabled = settings.runtime is None or settings.runtime.enabled
    if service is not None:
        enabled = service.config.enabled and not service.mcp_disabled
    enabled = enabled and host_allowed
    driver = service.config.driver_path if service is not None else (settings.runtime.driver_path if settings.runtime else None) or installed_pinned_driver() or installed_driver()
    driver_installed = bool(driver and (Path(driver).is_file() or shutil.which(driver)))
    health = getattr(service, "_terminal_readiness", None)
    platform_supported = settings.tool_interface == "driver" or sys.platform == "darwin"
    reason = None
    if not host_allowed:
        reason = "Computer use is disabled by its host; enable it in the host settings first"
    elif not config.tools.enable_mcp:
        reason = "MCP is disabled in configuration"
    elif not enabled:
        reason = "Computer use is disabled"
    elif not platform_supported:
        reason = "The native app interface requires macOS; use the driver interface on this platform"
    elif not driver_installed:
        reason = "Install a trusted CuaDriver with box-agent install-cua, then probe readiness"
    state = "disabled" if not enabled or not config.tools.enable_mcp else "unavailable" if reason else "not_probed"
    return {
        "enabled": bool(enabled and config.tools.enable_mcp), "state": state if reason else (health or {}).get("state", state),
        "available": bool(not reason and health and health.get("state") == "ready"),
        "platform": sys.platform, "interface": settings.tool_interface,
        "driver_installed": driver_installed, "os_permissions": (health or {}).get("os_permissions", "not_checked"),
        "reason": reason or (health or {}).get("reason"),
        "server_name": service.name if service is not None else settings.server_name,
        "verification": "last_probe" if health else "configuration_only",
        "host_allowed": host_allowed,
    }


async def computer_use(
    config: Config, action: str = "status", *, session: AgentSession | None = None,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    if action not in {"status", "probe", "start", "enable", "disable"}:
        raise ValueError(f"Unknown computer-use action: {action}")
    service = loader._cua_service
    if action == "status":
        return _cua_status(config, service)
    _idle(session)
    async with _management_lock:
        from .plugins.cua.ready_tool import create_cua_service
        from .plugins.cua.lifecycle import CuaRuntimeManager
        if not config.tools.enable_mcp:
            return {**_cua_status(config, service), "success": False}
        if service is None:
            service = loader.register_cua_service(create_cua_service(config), str(_primary_path(config)))
        host = _cua_host_runtime()
        if action != "disable" and host is not None and not host.enabled:
            return {**_cua_status(config, service), "success": False}
        if action in {"enable", "disable"}:
            enabled = action == "enable"
            if config_path is not None:
                path = Path(config_path)
                def preference(data):
                    data.setdefault("plugins", {}).setdefault("cua", {}).setdefault("runtime", {})["enabled"] = enabled
                await asyncio.to_thread(_config_transaction, path, preference, yaml_format=True)
            path = _user_path(config)
            def availability(data):
                data["mcpServers"].setdefault(service.name, {})["disabled"] = not enabled
            await asyncio.to_thread(_config_transaction, path, availability)
            service.config.enabled = service.settings.runtime.enabled = enabled
            config.plugins.setdefault("cua", {}).setdefault("runtime", {})["enabled"] = enabled
            if enabled and service.manager._closed:
                service.manager = CuaRuntimeManager(service.config, probe=service.adapter.ready, start=service.adapter.start)
            service.manager.config.enabled = enabled
        if action != "probe":
            await _ensure_loaded(config, session)
        if action == "disable":
            result = await loader.reconcile_mcp_sources("user")
            await service.manager.close()
            await service.adapter.close_pending()
            service._terminal_readiness = {"state": "disabled"}
            _sync(config, session)
            return {**_cua_status(config, service), "success": bool(result.get("success"))}
        if action == "enable":
            # Source resolution applies administrator disable aliases before any readiness call.
            loader._resolve_registered_sources(str(_primary_path(config)))
        current = _cua_status(config, service)
        if (not current["enabled"] or not service.config.driver_path
                or (not service.uses_driver_tools and sys.platform != "darwin")):
            return {**current, "success": False}
        try:
            if action == "probe":
                ready = await service.adapter.ready(service.adapter.endpoint)
                result = {"success": ready, "error": None if ready else "The driver endpoint is not ready"}
            elif service.uses_driver_tools:
                result = await loader.reconnect_mcp_server(service.name)
            else:
                await service.prepare(require_pinned=False)
                result = {"success": True}
                if session is not None and session.plugin_session is not None:
                    from .plugins.cua.tools import NativeCuaTool, prepare_native_tools
                    resources = session.plugin_session.resources
                    if not any(isinstance(tool, NativeCuaTool) for tool in resources.tools):
                        prepare_native_tools(resources, cua_service=service)
        except (OSError, RuntimeError, ValueError) as error:
            result = {"success": False, "error": str(error)}
        service._terminal_readiness = {
            "state": "ready" if result.get("success") else "unavailable",
            "reason": result.get("error"),
            "os_permissions": "verified" if result.get("success") and sys.platform == "darwin" else "not_checked",
        }
        _sync(config, session)
        return {**_cua_status(config, service), "success": bool(result.get("success"))}
