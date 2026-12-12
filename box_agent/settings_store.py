"""Shared settings files, source layers and reversible atomic updates."""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .session_log import SessionLogInUseError, _acquire_writer_lock, _release_writer_lock
from .user_paths import box_agent_home


@dataclass(frozen=True)
class SettingsLayer:
    scope: str
    path: Path
    values: dict[str, Any]


class SettingsConflictError(RuntimeError):
    """A newer settings write prevents restoring an earlier version."""


def settings_path(workspace: str | Path, *, scope: str = "user", home: Path | None = None) -> Path:
    if scope == "user":
        return Path(home or box_agent_home()) / "settings.json"
    if scope in {"project", "local"}:
        name = "settings.local.json" if scope == "local" else "settings.json"
        return Path(workspace) / ".box-agent" / name
    raise ValueError("scope must be user, project or local")


def legacy_settings_path(*, home: Path | None = None) -> Path:
    return Path(home or box_agent_home()) / "config" / "cli-settings.json"


def read_settings_file(path: Path) -> dict[str, Any]:
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return {}
    return _decode(path, content)


def _decode(path: Path, content: bytes) -> dict[str, Any]:
    value = json.loads(content.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Settings must be a JSON object: {path}")
    return value


def read_settings_layers(workspace: str | Path, *, home: Path | None = None) -> tuple[SettingsLayer, ...]:
    paths = [("legacy_user", legacy_settings_path(home=home))]
    paths.extend((scope, settings_path(workspace, scope=scope, home=home))
                 for scope in ("user", "project", "local"))
    return tuple(SettingsLayer(scope, path, read_settings_file(path)) for scope, path in paths)


def _file_identity(stat: os.stat_result) -> tuple[int, ...]:
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size


def _write_bytes(path: Path, content: bytes) -> tuple[int, ...]:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        identity = _file_identity(os.stat(temporary))
        os.replace(temporary, path)
        return identity
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_json(path: Path, value: Any) -> None:
    _write_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8"))


@contextmanager
def _settings_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 10
    while True:
        try:
            handle = _acquire_writer_lock(path.with_name(path.name + ".lock"))
            break
        except SessionLogInUseError as error:
            if time.monotonic() >= deadline:
                raise SettingsConflictError(f"Settings are being updated: {path}") from error
            time.sleep(0.01)
    try:
        yield
    finally:
        _release_writer_lock(handle)


def _snapshot(path: Path) -> tuple[bytes | None, tuple[int, ...] | None]:
    try:
        with path.open("rb") as handle:
            content = handle.read()
            stat = os.fstat(handle.fileno())
    except FileNotFoundError:
        return None, None
    return content, _file_identity(stat)


@dataclass(frozen=True)
class SettingsWrite:
    path: Path
    _previous: bytes | None = field(repr=False)
    _written: bytes = field(repr=False)
    _identity: tuple[int, ...] = field(repr=False)

    def rollback(self) -> None:
        """Restore this write only while its exact file version is still current."""
        with _settings_lock(self.path):
            if _snapshot(self.path) != (self._written, self._identity):
                raise SettingsConflictError(f"Settings changed after activation started; newer contents kept: {self.path}")
            if self._previous is None:
                self.path.unlink()
            else:
                _write_bytes(self.path, self._previous)


def update_settings(
    update: Callable[[dict[str, Any]], dict[str, Any]], *, workspace: str | Path,
    scope: str = "user", home: Path | None = None,
) -> SettingsWrite:
    """Run a field update under the destination lock, preserving legacy first-write values."""
    path = settings_path(workspace, scope=scope, home=home)
    path = path.parent.resolve() / path.name
    with _settings_lock(path):
        previous, _ = _snapshot(path)
        current = (_decode(path, previous) if previous is not None else
                   read_settings_file(legacy_settings_path(home=home)) if scope == "user" else {})
        values = update(current)
        if not isinstance(values, dict):
            raise ValueError("Settings update must return a JSON object")
        written = (json.dumps(values, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
        identity = _write_bytes(path, written)
        return SettingsWrite(path, previous, written, identity)
