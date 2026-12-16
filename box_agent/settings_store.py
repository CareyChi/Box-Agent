"""Shared settings files, source layers and reversible atomic updates."""

from __future__ import annotations

import errno
import json
import os
import stat
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .regular_files import NonRegularFileError, open_regular_file
from .session_log import SessionLogInUseError, _acquire_writer_lock, _release_writer_lock
from .user_paths import box_agent_home


@dataclass(frozen=True)
class SettingsLayer:
    scope: str
    path: Path
    values: dict[str, Any]


class SettingsConflictError(RuntimeError):
    """A newer settings write prevents restoring an earlier version."""


def _link_cleanup_diagnostics(
    error: BaseException,
    cleanup_error: BaseException,
    previous_links: tuple[BaseException | None, BaseException | None],
) -> None:
    """Keep cleanup and earlier diagnostics reachable after cancellation is re-raised."""
    pending = list(reversed((cleanup_error, *previous_links, error.__cause__, error.__context__)))
    diagnostics = []
    seen = {id(error)}
    while pending:
        diagnostic = pending.pop()
        if diagnostic is None or id(diagnostic) in seen:
            continue
        seen.add(id(diagnostic))
        diagnostics.append(diagnostic)
        pending.extend((diagnostic.__context__, diagnostic.__cause__))
    for index, diagnostic in enumerate(diagnostics):
        diagnostic.__context__ = diagnostics[index + 1] if index + 1 < len(diagnostics) else None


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
    content, _ = _snapshot(path)
    return {} if content is None else _decode(path, content)


def _decode(path: Path, content: bytes) -> dict[str, Any]:
    value = json.loads(content.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Settings must be a JSON object: {path}")
    return value


def read_settings_layers(workspace: str | Path, *, home: Path | None = None) -> tuple[SettingsLayer, ...]:
    user = settings_path(workspace, home=home)
    project = settings_path(workspace, scope="project", home=home)
    legacy = legacy_settings_path(home=home)
    local = settings_path(workspace, scope="local", home=home)
    # 主目录启动时同一份设置只属于用户层，项目层保留空位。
    # 只比较所在目录，其他项目中的文件链接仍须按项目权限校验。
    shared = project.parent.resolve() == user.parent.resolve()
    return (
        SettingsLayer("legacy_user", legacy, read_settings_file(legacy)),
        SettingsLayer("user", user, read_settings_file(user)),
        SettingsLayer("project", project, {} if shared else read_settings_file(project)),
        SettingsLayer("local", local, read_settings_file(local)),
    )


def settings_write_path(workspace: str | Path, *, scope: str, home: Path | None = None) -> Path:
    """预览与落盘共用边界，避免借项目层写入用户全局配置。"""
    path = settings_path(workspace, scope=scope, home=home)
    path = path.parent.resolve() / path.name
    if scope == "project":
        user = settings_path(workspace, home=home)
        if path.parent == user.parent.resolve() or path.resolve() == user.resolve():
            raise ValueError("Project settings overlap user settings; use user or local scope instead")
    return path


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


def _snapshot(
    path: Path, *, expected_identity: tuple[int, ...] | None = None,
) -> tuple[bytes | None, tuple[int, ...] | None]:
    def changed() -> OSError | SettingsConflictError:
        if expected_identity is not None:
            return SettingsConflictError(
                f"Settings changed after activation started; newer contents kept: {path}"
            )
        return OSError(errno.EAGAIN, "Settings changed while being read", str(path))

    if expected_identity is not None:
        try:
            current = path.lstat()
        except FileNotFoundError:
            return None, None
        if not stat.S_ISREG(current.st_mode) or _file_identity(current) != expected_identity:
            raise changed()
    try:
        handle = open_regular_file(path)
    except FileNotFoundError:
        return None, None
    except OSError as error:
        if expected_identity is not None:
            try:
                current = path.lstat()
            except FileNotFoundError:
                raise changed() from error
            if (isinstance(error, NonRegularFileError)
                    or not stat.S_ISREG(current.st_mode)
                    or _file_identity(current) != expected_identity):
                raise changed() from error
        raise
    with handle:
        opened = os.fstat(handle.fileno())
        identity = _file_identity(opened)
        if expected_identity is not None and identity != expected_identity:
            raise changed()
        content = handle.read(opened.st_size + 1)
        if len(content) != opened.st_size or _file_identity(os.fstat(handle.fileno())) != identity:
            raise changed()
        try:
            current = path.lstat() if expected_identity is not None else path.stat()
        except FileNotFoundError as error:
            raise changed() from error
        if not stat.S_ISREG(current.st_mode) or _file_identity(current) != identity:
            raise changed()
    return content, identity


@dataclass(frozen=True)
class SettingsWrite:
    path: Path
    _previous: bytes | None = field(repr=False)
    _written: bytes = field(repr=False)
    _identity: tuple[int, ...] = field(repr=False)

    def rollback(self) -> None:
        """Restore this write only while its exact file version is still current."""
        with _settings_lock(self.path):
            if _snapshot(self.path, expected_identity=self._identity) != (self._written, self._identity):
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
    path = settings_write_path(workspace, scope=scope, home=home)
    with _settings_lock(path):
        previous, _ = _snapshot(path)
        current = (_decode(path, previous) if previous is not None else
                   read_settings_file(legacy_settings_path(home=home)) if scope == "user" else {})
        if previous is None and scope == "user":
            # 旧文件中的状态行从来不执行。首次保存其余设置不能顺带启用它。
            current.pop("statusLine", None)
        values = update(current)
        if not isinstance(values, dict):
            raise ValueError("Settings update must return a JSON object")
        written = (json.dumps(values, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
        identity = _write_bytes(path, written)
        return SettingsWrite(path, previous, written, identity)


def replace_settings_bytes(path: Path, previous: bytes, new: bytes) -> None:
    """高级设置更新原文件；保存时不能覆盖面板打开后的其他编辑。"""
    with _settings_lock(path):
        current, _ = _snapshot(path)
        if current != previous or path.is_symlink():
            raise SettingsConflictError("Configuration changed or is a link; reopen settings before editing")
        _write_bytes(path, new)
