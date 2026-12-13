"""Offline, scoped MCP configuration management without starting a server."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from .session_log import run_session_io
from .settings_store import _settings_lock, _write_bytes
from .tools.mcp_config_format import redact_mcp_config, validate_server_config, validate_server_name
from .user_paths import box_agent_home


def mcp_configuration_path(workspace: str | Path, scope="user", *, home=None) -> Path:
    if scope == "project":
        return Path(workspace).resolve() / ".mcp.json"
    if scope == "user":
        import os
        override = os.environ.get("BOX_AGENT_USER_MCP_CONFIG_PATH") if home is None else None
        return Path(override).expanduser().resolve() if override else Path(home or box_agent_home()).resolve() / "config" / "mcp.json"
    raise ValueError("MCP scope must be user or project")


def read_mcp_configuration(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"mcpServers": {}}
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise ValueError("MCP configuration must contain an mcpServers object")
    data.setdefault("mcpServers", {})
    for name, config in data["mcpServers"].items():
        validate_server_name(name)
        if not isinstance(config, dict):
            raise ValueError("MCP server configuration must be an object")
    return data


def parse_mcp_server_json(value: str, *, workspace: str | Path) -> dict[str, Any]:
    if value.startswith("@"):
        path = Path(value[1:]).expanduser()
        value = (path if path.is_absolute() else Path(workspace) / path).read_text(encoding="utf-8")
    return validate_server_config(json.loads(value))


def manage_mcp_configuration(workspace: str | Path, action="list", *, scope="user", name=None,
                             config=None, home=None, protected_names=()) -> dict[str, Any]:
    if action not in {"list", "get", "add", "remove"}:
        raise ValueError("MCP configuration action must be list, get, add or remove")
    path = mcp_configuration_path(workspace, scope, home=home)
    if action != "list":
        validate_server_name(name)
    if action in {"add", "remove"} and name in protected_names:
        raise ValueError("This MCP server name is managed by its host")
    validated = validate_server_config(config) if action == "add" else None

    def process(data):
        servers = data["mcpServers"]
        if action in {"get", "remove"} and name not in servers:
            raise ValueError("MCP server is not configured in this scope")
        if action == "add":
            if name in servers:
                raise ValueError("An MCP server with this name already exists")
            servers[name] = deepcopy(validated)
        if action == "remove":
            del servers[name]
        result = {"success": True, "scope": scope, "path": str(path)}
        if action == "get":
            result.update(name=name, config=redact_mcp_config(servers[name]))
        elif action == "list":
            result["servers"] = [{"name": key, "config": redact_mcp_config(value)}
                                 for key, value in sorted(servers.items())]
        else:
            result.update(action=action, name=name, saved=True, connected=False)
        return result

    if action in {"list", "get"}:
        return process(read_mcp_configuration(path))
    with _settings_lock(path):
        data = read_mcp_configuration(path)
        result = process(data)
        _write_bytes(path, (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8"))
    return result


async def amanage_mcp_configuration(*args, **kwargs):
    return await run_session_io(manage_mcp_configuration, *args, **kwargs)


def parse_mcp_cli_arguments(arguments, *, workspace):
    values = list(arguments)
    scope = "user"
    if "--scope" in values:
        position = values.index("--scope")
        if position + 1 >= len(values) or values.count("--scope") != 1:
            raise ValueError("--scope requires user or project")
        scope = values[position + 1]
        del values[position:position + 2]
    if scope not in {"user", "project"}:
        raise ValueError("MCP scope must be user or project")
    action = values[0] if values else "list"
    expected = {"list": 1, "get": 2, "add": 3, "remove": 2}
    if action not in expected or len(values) != expected[action] and values:
        raise ValueError("mcp: list | get NAME | add NAME JSON | remove NAME [--scope user|project]")
    return {"action": action, "scope": scope, "name": values[1] if len(values) > 1 else None,
            "config": parse_mcp_server_json(values[2], workspace=workspace) if action == "add" else None}
