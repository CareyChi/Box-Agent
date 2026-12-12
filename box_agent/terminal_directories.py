"""Session-scoped filesystem grants shared by terminal command adapters."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any


def normalize_directories(paths: list[str] | tuple[str, ...], workspace: Path) -> tuple[str, ...]:
    if not isinstance(paths, (list, tuple)):
        raise ValueError("Session directories must be a list of paths")
    directories: dict[str, str] = {}
    for value in paths:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("A session directory must be a nonempty path")
        try:
            path = Path(value).expanduser()
            if not path.is_absolute():
                path = workspace / path
            path = path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError(f"Session directory is unavailable: {value}") from exc
        if not path.is_dir():
            raise ValueError(f"Session directory is not a directory: {value}")
        normalized = str(path)
        directories.setdefault(os.path.normcase(normalized), normalized)
    return tuple(directories.values())


def session_directories(session: Any) -> tuple[str, ...]:
    plugin_session = session.plugin_session
    if plugin_session is not None:
        return tuple(plugin_session.resources.context.options.extra_allowed_directories)
    return getattr(session, "_extra_allowed_directories", ())


def directory_change_blocked(session: Any) -> bool:
    return bool(session.turn_active or session.run_handle.is_active
                or getattr(session, "_active_run_task", None)
                or getattr(session, "_preparing_input", False))


async def add_session_directories(session: Any, paths: list[str] | tuple[str, ...]) -> dict[str, list[str]]:
    from .agent_profiles import _set_permission_mode

    if not isinstance(paths, (list, tuple)):
        raise ValueError("Session directories must be a list of paths")
    if not paths:
        return {"directories": list(session_directories(session))}
    if directory_change_blocked(session):
        raise RuntimeError("Change directories after the active turn has finished")
    if not hasattr(session, "_permission_switch_lock"):
        session._permission_switch_lock = asyncio.Lock()
    async with session._permission_switch_lock:
        directories = await asyncio.to_thread(
            normalize_directories, [*session_directories(session), *paths], Path(session.agent.workspace_dir),
        )
        plugin_session = session.plugin_session
        interactive = plugin_session is not None and not plugin_session.resources.context.options.non_interactive
        await _set_permission_mode(session, getattr(session, "permission_mode", "default"),
                                   interactive_terminal=interactive, extra_allowed_directories=directories)
        return {"directories": list(directories)}
