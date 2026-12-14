"""Host-owned approval records for exact project configuration revisions."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

from .session_log import run_session_io
from .settings_store import SettingsConflictError, SettingsWrite, _decode, _link_cleanup_diagnostics, _settings_lock, _snapshot, _write_bytes
from .user_paths import box_agent_home


def config_fingerprint(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ApprovalTarget:
    kind: str
    scope: str
    source_path: str
    entry_id: str
    fingerprint: str

    def record(self, workspace: Path) -> dict[str, str]:
        return {"workspace": str(workspace.resolve()), **asdict(self),
                "source_path": str(Path(self.source_path).resolve())}


@dataclass
class ApprovalChange:
    store: ProjectApprovalStore
    write: SettingsWrite
    previous: tuple[dict[str, str], ...]
    published: tuple[dict[str, str], ...]

    def __post_init__(self) -> None:
        self._previous_owner = self.store._records_owner
        self._published_owner = object()

    async def rollback(self) -> None:
        async with self.store._lock:
            if self.store._records_owner is not self._published_owner:
                raise SettingsConflictError(
                    f"Project approvals changed after activation started; newer snapshot kept: {self.store.path}"
                )
            try:
                await run_session_io(self.write.rollback)
            finally:
                if self.store._records_owner is self._published_owner:
                    self.store._records = self.previous
                    self.store._records_owner = self._previous_owner


class ProjectApprovalStore:
    def __init__(self, workspace: Path, path: Path, records: tuple[dict[str, str], ...]):
        self.workspace = workspace.resolve()
        self.path = path
        self._records = records
        self._records_owner = object()
        self._lock = asyncio.Lock()

    @staticmethod
    def _records_from(value: dict) -> tuple[dict[str, str], ...]:
        if value.get("version") != 1 or not isinstance(value.get("entries"), list):
            raise ValueError("Invalid project approval store: expected version 1 and entries array")
        fields = {"workspace", "kind", "scope", "source_path", "entry_id", "fingerprint"}
        records = []
        for row in value["entries"]:
            if (not isinstance(row, dict) or row.keys() != fields
                    or any(not isinstance(v, str) or not v for v in row.values())
                    or row["kind"] not in {"permission", "hook", "mcp", "directory"}
                    or (row["kind"] == "directory" and row["scope"] != "local")
                    or len(row["fingerprint"]) != 64
                    or any(c not in "0123456789abcdef" for c in row["fingerprint"])):
                raise ValueError("Invalid project approval entry")
            if row not in records:
                records.append(dict(row))
        return tuple(records)

    @classmethod
    def _read_records(cls, path: Path) -> tuple[dict[str, str], ...]:
        content, _ = _snapshot(path)
        return cls._records_from(_decode(path, content)) if content is not None else ()

    @classmethod
    def load(cls, workspace: str | Path, *, home: Path | None = None) -> ProjectApprovalStore:
        path = Path(home or box_agent_home()) / "host-control" / "project-approvals.json"
        return cls(Path(workspace), path, cls._read_records(path))

    @classmethod
    async def open(cls, workspace: str | Path, *, home: Path | None = None) -> ProjectApprovalStore:
        return await run_session_io(cls.load, workspace, home=home)

    @asynccontextmanager
    async def refreshed(self):
        async with self._lock:
            records = await run_session_io(self._read_records, self.path)
            yield ProjectApprovalStore(self.workspace, self.path, records)
            self._records = records
            self._records_owner = object()

    def is_approved(self, target: ApprovalTarget) -> bool:
        return target.record(self.workspace) in self._records

    def rebind(self) -> ProjectApprovalStore:
        return ProjectApprovalStore(self.workspace, self.path, self._records)

    async def set_approved(self, target: ApprovalTarget, approved: bool) -> ApprovalChange:
        if target.kind == "directory":
            if target.scope != "local":
                raise ValueError("Only local directories can be approved")
        elif target.kind not in {"permission", "hook", "mcp"} or target.scope not in {"project", "local"}:
            raise ValueError("Only project/local permission, hook and MCP entries require approval")
        return await self._update((target,), approved)

    async def revoke_hooks(self, targets: tuple[ApprovalTarget, ...]) -> ApprovalChange:
        """一次撤销删除和下标移动涉及的旧批准；共用一张可回滚的写入回执。"""
        if not targets or any(t.kind != "hook" or t.scope not in {"project", "local"} for t in targets):
            raise ValueError("Only project and local command Hooks require approval")
        return await self._update(targets, False)

    async def _update(self, targets: tuple[ApprovalTarget, ...], approved: bool) -> ApprovalChange:
        def entry_key(row):
            return tuple(row[key] for key in ("workspace", "kind", "scope", "source_path", "entry_id"))

        changes = [target.record(self.workspace) for target in targets]
        replaced = {entry_key(row) for row in changes}
        written = None
        records = ()

        def persist():
            nonlocal written, records
            path = self.path.parent.resolve() / self.path.name
            with _settings_lock(path):
                previous, _ = _snapshot(path)
                current = self._records_from(_decode(path, previous)) if previous is not None else ()
                retained = [row for row in current if entry_key(row) not in replaced]
                if approved:
                    retained.extend(changes)
                records = tuple(retained)
                content = (json.dumps({"version": 1, "entries": retained}, ensure_ascii=False,
                                     sort_keys=True, indent=2) + "\n").encode("utf-8")
                identity = _write_bytes(path, content)
                written = SettingsWrite(path, previous, content, identity)
                path.chmod(0o600)

        async with self._lock:
            previous = self._records
            try:
                await run_session_io(persist)
            except asyncio.CancelledError as error:
                cancellation = error
                previous_links = (error.__cause__, error.__context__)
            except BaseException:
                if written is not None:
                    await run_session_io(written.rollback)
                raise
            else:
                change = ApprovalChange(self, written, previous, records)
                self._records = records
                self._records_owner = change._published_owner
                return change

            if written is not None:
                try:
                    await run_session_io(written.rollback)
                except BaseException as cleanup_error:
                    _link_cleanup_diagnostics(cancellation, cleanup_error, previous_links)
                    raise cancellation from cleanup_error
            raise cancellation
