"""Control files writable by host configuration services, not model file tools."""

from __future__ import annotations

import os
from pathlib import Path

from ..user_paths import box_agent_home


def host_control_paths() -> tuple[Path, ...]:
    home = Path(box_agent_home()).expanduser().absolute()
    return (home / "settings.json", home / "config" / "cli-settings.json", home / "host-control")


def control_write_error(path: str | Path, *, ancestors: bool = False) -> str | None:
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

    if error := builtin_skill_command_write_error(command, workspace, environment=environment, posix=posix,
                                                  _path_guard=check):
        return error

    for change in mutations("bash", {"command": command}, workspace, posix=posix):
        if error := control_write_error(change.path, ancestors=True):
            return error
    paths = extract_relative_shell_paths(command, workspace, environment=environment or os.environ, posix=posix)
    for path, writing in paths.items():
        if writing and (error := control_write_error(path)):
            return error
    return None
