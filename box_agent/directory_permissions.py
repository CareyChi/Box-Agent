"""终端项目目录：本机配置、宿主批准和会话授权快照。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
import os
from pathlib import Path

from .permission_rules import _namespace, _rollback_rule_writes
from .project_approvals import ApprovalTarget, ProjectApprovalStore, config_fingerprint
from .session_control import session_configuration_change, session_configuration_idle
from .session_log import run_session_io
from .settings_store import SettingsConflictError, read_settings_file, settings_path, update_settings
from .tools.permissions import GrantStore


def permission_directory(request: Mapping[str, object]) -> Path | None:
    """展示和保存使用同一目录；编辑确认、单次授权等不产生持久目录。"""
    path = request.get("path")
    if (request.get("scope") != "filesystem" or request.get("requested_scope") == "workspace_edit"
            or request.get("persistent_supported", True) is False or not path):
        return None
    try:
        resolved = Path(str(path)).expanduser().resolve()
        return resolved if resolved.is_dir() else resolved.parent
    except (OSError, RuntimeError, ValueError):
        return None


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    directory: Path
    source_path: str
    approved: bool = False

    @property
    def fingerprint(self) -> str:
        return config_fingerprint(os.path.normcase(str(self.directory)))

    @property
    def id(self) -> str:
        return self.fingerprint[:24]

    def target(self) -> ApprovalTarget:
        return ApprovalTarget("directory", "local", self.source_path, self.id, self.fingerprint)


@dataclass(frozen=True, slots=True)
class DirectorySnapshot:
    workspace: Path
    entries: tuple[DirectoryEntry, ...] = ()
    diagnostics: tuple[str, ...] = ()


def _local_directories(raw: dict) -> dict[Path, str]:
    _namespace(raw)
    values = raw.get("permissions", {}).get("additionalDirectories", [])
    if not isinstance(values, list):
        raise ValueError("permissions.additionalDirectories must be a string array")
    directories = {}
    for value in values:
        if not isinstance(value, str) or not Path(value).is_absolute() or "\0" in value:
            raise ValueError("permissions.additionalDirectories must contain absolute directory paths")
        try:
            directory = Path(value).resolve()
        except RuntimeError as error:
            raise ValueError("Cannot resolve permissions.additionalDirectories") from error
        if directory.exists() and not directory.is_dir():
            raise ValueError(f"Not a directory in permissions.additionalDirectories: {value}")
        directories.setdefault(directory, value)
    return directories


class DirectoryPermissions:
    def __init__(self, approvals: ProjectApprovalStore, store: GrantStore):
        self.approvals = approvals
        self.store = store
        self.path = settings_path(approvals.workspace, scope="local")
        self._lock = asyncio.Lock()
        self.snapshot = DirectorySnapshot(approvals.workspace)

    def _candidate(self, approvals: ProjectApprovalStore) -> DirectorySnapshot:
        source_path = str(self.path.resolve())
        entries = []
        for directory in _local_directories(read_settings_file(self.path)):
            target = DirectoryEntry(directory, source_path).target()
            entries.append(DirectoryEntry(directory, source_path, approvals.is_approved(target)))
        return DirectorySnapshot(approvals.workspace, tuple(entries))

    def _publish(self, snapshot: DirectorySnapshot) -> None:
        self.store.publish_project_directories(frozenset(e.directory for e in snapshot.entries if e.approved))
        self.snapshot = snapshot

    @asynccontextmanager
    async def prepare_reload(self) -> AsyncIterator[None]:
        """先验证候选；调用方操作成功后才同步发布目录及批准视图。"""
        async with self._lock, self.approvals.refreshed() as approvals:
            candidate = await run_session_io(self._candidate, approvals)
            yield
            self._publish(candidate)

    async def reload(self) -> None:
        async with self.prepare_reload():
            pass

    async def save(self, directory: Path) -> None:
        if not directory.is_absolute():
            raise ValueError("A project directory must be absolute")
        async with self._lock:
            entry = DirectoryEntry(directory, str(await run_session_io(self.path.resolve)))
            await self._change("save", entry)

    async def manage(self, action: str, entry: DirectoryEntry, is_idle: Callable[[], bool]) -> None:
        if action not in {"approve", "delete"} or (action == "approve" and entry.approved):
            raise ValueError("Approve a pending directory or delete a saved one")
        async with self._lock:
            if entry not in self.snapshot.entries:
                raise SettingsConflictError("Project directory changed before approval or deletion")
            candidate = await run_session_io(self._candidate, self.approvals)
            current = next((item for item in candidate.entries if item.directory == entry.directory), None)
            # 替换链接后，快照可能仍将原来源已批准的目录列为待批准。只允许删除时收紧该授权。
            deleting_pending = action == "delete" and not entry.approved
            if (candidate.workspace != self.snapshot.workspace or current is None
                    or current.target() != entry.target()
                    or (current.approved != entry.approved and not deleting_pending)):
                raise SettingsConflictError("Project directory changed before approval or deletion")
            await self._change(action, entry, is_idle)

    async def _change(self, action: str, entry: DirectoryEntry, is_idle: Callable[[], bool] | None = None) -> None:
        written = change = None
        deleting = action == "delete"

        def persist():
            nonlocal written

            def update(raw):
                directories = _local_directories(raw)
                if str(self.path.resolve()) != entry.source_path or entry.directory.resolve() != entry.directory:
                    raise SettingsConflictError("Project directory changed before saving")
                if deleting:
                    if entry.directory not in directories:
                        raise SettingsConflictError("Project directory changed before deletion")
                    del directories[entry.directory]
                else:
                    directories[entry.directory] = str(entry.directory)
                permissions = {**raw.get("permissions", {}), "additionalDirectories": list(directories.values())}
                return {**raw, "permissions": permissions}

            written = update_settings(update, workspace=self.approvals.workspace, scope="local")

        try:
            if action != "approve":
                await run_session_io(persist)
            # 原子写会替换末段链接。保存绑定回执中的实际路径，删除仍撤销原来源的批准。
            target = (DirectoryEntry(entry.directory, str(written.path)).target()
                      if action == "save" else entry.target())
            change = await self.approvals.set_approved(target, not deleting)
            candidate = await run_session_io(self._candidate, self.approvals)
            selected = next((e for e in candidate.entries if e.directory == entry.directory), None)
            if (deleting and selected is not None) or (not deleting and (
                    selected is None or not selected.approved or selected.target() != target)):
                raise SettingsConflictError("Project directory changed before publication")
            if is_idle is not None and not is_idle():
                raise RuntimeError("Session became active before directory publication")
            # 仅发布这次操作的目录，不顺带激活磁盘上其他改动。
            entries = {item.directory: item for item in self.snapshot.entries}
            if deleting:
                del entries[entry.directory]
            if written is not None and str(written.path) != entry.source_path:
                # 旧来源的其他批准不迁移；仅保留原快照中仍在新文件内的目录，等待重新批准。
                entries = {item.directory: DirectoryEntry(item.directory, item.source_path)
                           for item in candidate.entries if item.directory in entries}
            if not deleting:
                entries[entry.directory] = selected
            self._publish(DirectorySnapshot(self.approvals.workspace, tuple(entries.values())))
        except BaseException as error:
            failure = error
        else:
            return
        await _rollback_rule_writes(failure, change, written)
        raise failure


async def bind_directory_permissions(session, *, snapshot: DirectorySnapshot | None = None) -> None:
    """仅由终端会话装配调用；同一工作区同 ID 重开沿用原快照。"""
    runtime = DirectoryPermissions(session.project_approvals, session.grant_store)
    if snapshot is None or snapshot.workspace != runtime.approvals.workspace:
        try:
            snapshot = await run_session_io(runtime._candidate, runtime.approvals)
        except (OSError, ValueError) as error:
            snapshot = DirectorySnapshot(runtime.approvals.workspace, diagnostics=(str(error),))
    runtime._publish(snapshot)
    session.directory_permissions = runtime
    session.grant_store.save_project_directory = runtime.save


async def save_directory_permission(store: GrantStore, directory: Path) -> bool:
    if store.save_project_directory is None:
        return False
    await store.save_project_directory(directory)
    return True


def directory_entries(session) -> tuple[DirectoryEntry, ...]:
    runtime = getattr(session, "directory_permissions", None)
    return runtime.snapshot.entries if runtime is not None else ()


def directory_diagnostics(session) -> tuple[str, ...]:
    runtime = getattr(session, "directory_permissions", None)
    return runtime.snapshot.diagnostics if runtime is not None else ()


async def manage_directory_permission(session, action: str, entry: DirectoryEntry) -> None:
    async with session_configuration_change(session):
        await session.directory_permissions.manage(action, entry, lambda: session_configuration_idle(session))
