"""Control files writable by host configuration services, not model file tools."""

from __future__ import annotations

import os
from pathlib import Path

from ..user_paths import box_agent_home


def host_control_paths() -> tuple[Path, ...]:
    home = Path(box_agent_home()).expanduser().absolute()
    paths = [home / "settings.json", home / "config" / "cli-settings.json", home / "host-control",
             home / "config" / "mcp.json"]
    for name in ("BOX_AGENT_MCP_CONFIG_PATH", "BOX_AGENT_USER_MCP_CONFIG_PATH",
                 "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH", "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH"):
        if value := os.environ.get(name):
            paths.append(Path(value).expanduser().absolute())
    from .mcp_loader import get_mcp_config_path, get_mcp_config_paths
    paths.extend(Path(value).expanduser().absolute() for value in get_mcp_config_paths().values()
                 if value and not value.startswith("<runtime:"))
    if value := get_mcp_config_path():
        paths.append(Path(value).expanduser().absolute())
    return tuple(dict.fromkeys(paths))


def control_write_error(path: str | Path, *, ancestors: bool = False) -> str | None:
    try:
        return _control_write_error(path, ancestors=ancestors)
    except (OSError, RuntimeError, ValueError):
        return "Access denied: cannot resolve host control path"


def _control_write_error(path: str | Path, *, ancestors: bool) -> str | None:
    from ..mcp_input_resources import input_resource_access
    if input_resource_access(path, "write") is False:
        return "MCP_RESOURCE_READ_ONLY: attached resources are immutable; write a copy in the workspace"
    target = Path(path).expanduser().absolute()
    candidates = (target, target.resolve())
    for protected in host_control_paths():
        for root in (protected, protected.resolve()):
            for candidate in candidates:
                if candidate == root or candidate.is_relative_to(root) or (ancestors and root.is_relative_to(candidate)):
                    return f"HOST_CONTROL_PROTECTED: {path} contains host settings or approval state; use the host configuration interface"
    return None


def command_control_write_error(command: str, workspace: Path, *, environment=None, posix=True) -> str | None:
    from .chat_references import mutations
    from .permissions import extract_relative_shell_paths
    from .safety import builtin_skill_command_write_error

    def check(path, _root=None, *, include_ancestors=False):
        return control_write_error(path, ancestors=include_ancestors)

    try:
        if error := builtin_skill_command_write_error(
            command, workspace, environment=environment, posix=posix, _path_guard=check,
        ):
            return error
        for change in mutations("bash", {"command": command}, workspace, posix=posix, environment=environment):
            if error := control_write_error(change.path, ancestors=True):
                return error
        paths = extract_relative_shell_paths(command, workspace, environment=environment, posix=posix)
        for path, writing in paths.items():
            if writing and (error := control_write_error(path)):
                return error
    except (OSError, RuntimeError, ValueError):
        return "Access denied: cannot resolve shell path"
    return None
