"""Session-owned file checkpoints built from actual Box write receipts."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import stat
import tempfile
import threading
from typing import Any
from uuid import uuid4

from .session_history import effective_events, rewind_revision, is_code_restore_fact
from .session_log import SessionLog, run_session_io, run_session_write
from .settings_store import _link_cleanup_diagnostics, _write_bytes


MAX_TURNS = 100
MAX_BODY_BYTES = 512 * 1024 * 1024
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_PATHS = 2048
MAX_DIAGNOSTICS = 32
_PROTECTED = {"restoring", "recovery_required"}
_COVERAGE = {"tools": "Box file writers with before/commit receipts", "scope": "workspace",
             "excluded": [".box-agent", ".box-agent-scratch", ".box-agent-staging"],
             "uncovered": ["shell", "external programs", "unsupported writers", "outside workspace"]}


class CheckpointError(ValueError):
    def __init__(self, code: str, message: str, *, paths=()):
        self.code = code
        self.paths = list(paths)
        super().__init__(message)


def _add_reason(row, reason, *, warning=False):
    key = "warnings" if warning else "reasons"
    if reason not in row[key] and len(row[key]) < MAX_DIAGNOSTICS:
        row[key].append(reason)
    if not warning:
        row["state"] = "unavailable"


def _identity(value):
    return [value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns]


def _sync_directory(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write_state(path, data):
    _write_bytes(path, data)
    _sync_directory(path.parent)


def _valid_digest(value):
    return value is None or (isinstance(value, str) and len(value) == 64
                             and all(character in "0123456789abcdef" for character in value))


def _valid_identity(value):
    return value is None or (isinstance(value, list) and len(value) == 4
                             and all(type(part) is int for part in value))


def _read_regular(path: Path, *, limit=None, cancelled=None):
    if limit is None:
        limit = MAX_FILE_BYTES
    if cancelled is not None and cancelled.is_set():
        raise asyncio.CancelledError()
    try:
        before = path.lstat()
    except FileNotFoundError:
        return None, None, None
    if not stat.S_ISREG(before.st_mode) or path.is_symlink():
        raise CheckpointError("UNSAFE_PATH", "Checkpoint target is not a regular file", paths=[str(path)])
    if before.st_size > limit:
        raise CheckpointError("FILE_LIMIT", "Checkpoint file exceeds the size limit", paths=[str(path)])
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if _identity(before) != _identity(opened) or not stat.S_ISREG(opened.st_mode):
            raise CheckpointError("FILE_CHANGED", "File changed while opening", paths=[str(path)])
        data = bytearray()
        while chunk := stream.read(min(1024 * 1024, limit + 1 - len(data))):
            if cancelled is not None and cancelled.is_set():
                raise asyncio.CancelledError()
            data.extend(chunk)
            if len(data) > limit:
                raise CheckpointError("FILE_LIMIT", "Checkpoint file exceeds the size limit", paths=[str(path)])
        closed = os.fstat(stream.fileno())
    final = path.lstat()
    if (_identity(opened) != _identity(closed) or opened.st_ctime_ns != closed.st_ctime_ns
            or _identity(before) != _identity(final) or before.st_ctime_ns != final.st_ctime_ns):
        raise CheckpointError("FILE_CHANGED", "File changed while reading", paths=[str(path)])
    return bytes(data), _identity(final), stat.S_IMODE(final.st_mode)


def _digest(data):
    return sha256(data).hexdigest() if data is not None else None


async def _settle(task, *, cancellation=None):
    previous_links = (cancellation.__cause__, cancellation.__context__) if cancellation is not None else None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as error:
            if cancellation is None:
                cancellation = error
                previous_links = (error.__cause__, error.__context__)
    failure = None
    try:
        result = task.result()
    except BaseException as error:
        if cancellation is None:
            raise
        failure = error
    if cancellation is not None:
        if failure is not None and failure is not cancellation:
            _link_cleanup_diagnostics(cancellation, failure, previous_links)
            raise cancellation from failure
        raise cancellation
    return result


async def _prepare_io(callback):
    cancelled = threading.Event()
    task = asyncio.create_task(run_session_io(callback, cancelled))
    cancellation = None
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError as error:
        cancellation = error
        cancelled.set()
    return await _settle(task, cancellation=cancellation)


@dataclass
class RestorePlan:
    operation_id: str
    mode: str
    checkpoint_ids: list[str]
    target_turn: int
    revision: dict
    files: list[dict]
    source_revision: str
    source_seq: int
    prepared_history: Any = None
    prior_result: dict | None = None
    owner: Any = field(default=None, repr=False)
    source_operations: list[str] = field(default_factory=list)


class CheckpointCapture:
    def __init__(self, store, row, *, external=False):
        from .tools.file_change_receipts import ChangeCheckpointTarget, _is_case_insensitive_dir
        self.store = store
        self.row = row
        self.closed = False
        self.external = external
        self._reservations: dict[str, int] = {}
        self.target = None if external else ChangeCheckpointTarget(
            store.root / "captures" / row["id"], store.workspace,
            max_file_bytes=MAX_FILE_BYTES, case_insensitive=_is_case_insensitive_dir(store.workspace),
            recorder=self)

    @contextmanager
    def bind(self):
        from .tools.file_change_receipts import get_change_checkpoint, set_change_checkpoint, reset_change_checkpoint
        existing = get_change_checkpoint()
        if self.row["state"] == "expired":
            yield
            return
        if self.external or existing is not None and existing is not self.target:
            if not self.external:
                with self.store._lock:
                    _add_reason(self.row, "external-checkpoint")
            yield
            return
        token = set_change_checkpoint(self.target)
        try:
            yield
        finally:
            reset_change_checkpoint(token)

    def _relative(self, target):
        from .tools.file_change_receipts import _checkpoint_relative_path
        relative = _checkpoint_relative_path(self.target, Path(target))
        if relative is None:
            _add_reason(self.row, "write-outside-checkpoint-coverage", warning=True)
        elif self.target.case_insensitive:
            relative = next((key for key in self.row["files"] if key.casefold() == relative.casefold()), relative)
        return relative

    def accepts(self, target):
        with self.store._lock:
            relative = self._relative(target)
            if relative is None:
                return False
            if self.closed:
                _add_reason(self.row, "write-after-turn-closed")
                return False
            if relative not in self.row["files"] and relative not in self._reservations and (
                    len(set(self.row["files"]) | set(self._reservations)) >= MAX_PATHS):
                _add_reason(self.row, "capture-limit")
                return False
            if relative not in self.row["files"] and relative not in self._reservations:
                try:
                    size = Path(target).stat().st_size
                except FileNotFoundError:
                    size = 0
                except OSError:
                    size = 0
                if size > MAX_FILE_BYTES:
                    _add_reason(self.row, "FILE_LIMIT")
                    return False
                self._reservations[relative] = size
            return True

    def before(self, target, before):
        from .tools.file_change_receipts import _UNKNOWN_BEFORE
        with self.store._lock:
            relative = self._relative(target)
            if relative is None:
                return
            self._reservations.pop(relative, None)
            if self.closed:
                _add_reason(self.row, "write-after-turn-closed")
            entry = self.row["files"].get(relative)
            if entry is None and len(self.row["files"]) >= MAX_PATHS:
                _add_reason(self.row, "capture-limit")
                return
            if entry is not None:
                if entry["pending"] or before is _UNKNOWN_BEFORE or entry["after_sha256"] != before:
                    _add_reason(self.row, "write-continuity-lost")
                entry["pending"] += 1
                entry["pending_before"] = None if before is _UNKNOWN_BEFORE else before
                return
            entry = {"path": relative, "before_sha256": None if before is _UNKNOWN_BEFORE else before,
                     "before_blob": None, "before_size": 0, "before_mode": None,
                     "after_sha256": None, "after_size": None, "writes": 0, "pending": 1,
                     "pending_before": None if before is _UNKNOWN_BEFORE else before}
            self.row["files"][relative] = entry
            snapshot = self.target.checkpoint_dir / "before" / relative
            try:
                if before is _UNKNOWN_BEFORE:
                    raise CheckpointError("BEFORE_UNAVAILABLE", "Unknown before version")
                if before is not None:
                    content, _, _ = _read_regular(snapshot)
                    if content is None or _digest(content) != before:
                        raise CheckpointError("SNAPSHOT_UNAVAILABLE", "Before snapshot is missing or damaged")
                    entry["before_blob"] = self.store._put_blob(content)
                    entry["before_size"] = len(content)
                    entry["before_mode"] = stat.S_IMODE(Path(target).stat().st_mode)
                self.store._save()
            except (OSError, ValueError, RuntimeError) as error:
                _add_reason(self.row, getattr(error, "code", "capture-storage-failed"))
            finally:
                try:
                    snapshot.unlink(missing_ok=True)
                except OSError:
                    _add_reason(self.row, "capture-cleanup-failed")

    def after(self, target, before, after, *, confirmed):
        with self.store._lock:
            relative = self._relative(target)
            if relative is None:
                return
            entry = self.row["files"].get(relative)
            if self.closed:
                _add_reason(self.row, "write-after-turn-closed")
            if entry is None or not entry["pending"]:
                _add_reason(self.row, "commit-without-before")
                return
            if (not confirmed or before != entry["pending_before"]
                    or not isinstance(after, str) or len(after) != 64):
                _add_reason(self.row, "commit-unconfirmed")
            entry["pending"] -= 1
            entry["writes"] += 1
            entry["after_sha256"] = after


class FileCheckpointEvents:
    def __init__(self, events, capture: CheckpointCapture):
        self.events = events.__aiter__()
        self.capture = capture

    def __aiter__(self):
        return self

    async def __anext__(self):
        with self.capture.bind():
            return await self.events.__anext__()

    async def aclose(self):
        with self.capture.bind():
            await self.events.aclose()


class FileCheckpointStore:
    def __init__(self, session_log: SessionLog, workspace_dir):
        if not isinstance(session_log, SessionLog):
            raise ValueError("Code checkpoints require a persistent SessionLog")
        self.log = session_log
        self.workspace = Path(workspace_dir).resolve()
        if self.workspace != Path(session_log.header["cwd"]).resolve():
            raise ValueError("Checkpoint workspace does not match the session")
        self.log_identity = {key: session_log.header[key] for key in ("version", "id", "createdAt", "cwd")}
        self.log_identity["recoverySource"] = session_log.header.get("recoverySource")
        identity = json.dumps(self.log_identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self._storage_root = session_log.path.parent / "code-checkpoints"
        self._generation_root = self._storage_root / "generations" / sha256(identity).hexdigest()
        self.root = self._generation_root
        self.manifest = self.root / "manifest.json"
        self.session_id = session_log.header["id"]
        self.rows: list[dict] = []
        self.journals: dict[str, dict] = {}
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self._lock = threading.RLock()
        self._operation_lock = asyncio.Lock()
        self._capture: CheckpointCapture | None = None

    def _directory(self, path):
        if path.is_symlink():
            raise CheckpointError("UNSAFE_STORE", "Checkpoint storage is a symlink")
        existed = path.exists()
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not existed:
            _sync_directory(path.parent)

    def _save(self):
        with self._lock:
            if self.errors:
                raise CheckpointError("STORE_UNAVAILABLE", self.errors[0])
            self._directory(self.root)
            _write_state(self.manifest, (json.dumps({"version": 1, "session_id": self.session_id,
                "workspace": str(self.workspace), "log_identity": self.log_identity,
                "checkpoints": self.rows}, ensure_ascii=False) + "\n").encode())

    def _save_journal(self, journal):
        self._directory(self.root / "journals")
        _write_state(self.root / "journals" / (journal["operation_id"] + ".json"),
                     (json.dumps(journal, ensure_ascii=False) + "\n").encode())
        self.journals[journal["operation_id"]] = journal

    def _blob(self, digest):
        if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise CheckpointError("SNAPSHOT_INVALID", "Invalid checkpoint snapshot reference")
        if self.root.is_symlink() or (self.root / "blobs").is_symlink():
            raise CheckpointError("UNSAFE_STORE", "Checkpoint snapshot directory is a symlink")
        return self.root / "blobs" / digest

    def _put_blob(self, content):
        digest = _digest(content)
        path = self._blob(digest)
        self._directory(path.parent)
        if path.exists():
            existing, _, _ = _read_regular(path)
            if _digest(existing) != digest:
                raise CheckpointError("SNAPSHOT_INVALID", "Checkpoint snapshot hash differs")
            return digest
        used = self._body_bytes()
        if used + len(content) > MAX_BODY_BYTES:
            raise CheckpointError("STORAGE_LIMIT", "Checkpoint storage quota reached")
        _write_state(path, content)
        return digest

    def _body_bytes(self):
        directory = self.root / "blobs"
        if not directory.exists():
            return 0
        return sum(item.stat().st_size for item in directory.iterdir() if item.is_file())

    def _read_blob(self, digest, *, cancelled=None):
        if digest is None:
            return None
        content, _, _ = _read_regular(self._blob(digest), cancelled=cancelled)
        if content is None or _digest(content) != digest:
            raise CheckpointError("SNAPSHOT_INVALID", "Checkpoint snapshot is missing or damaged")
        return content

    def _target(self, relative):
        if (not isinstance(relative, str) or not relative or "\\" in relative
                or PurePosixPath(relative).is_absolute() or PureWindowsPath(relative).drive
                or any(part in {"", ".", ".."} for part in relative.split("/"))):
            raise CheckpointError("UNSAFE_PATH", "Invalid checkpoint relative path")
        parts = relative.split("/")
        if any(part in {".box-agent", ".box-agent-scratch"} for part in parts) or parts[0] == ".box-agent-staging":
            raise CheckpointError("UNSAFE_PATH", "Excluded checkpoint path", paths=[relative])
        target = self.workspace
        for part in parts:
            target = target / part
            if target.is_symlink():
                raise CheckpointError("UNSAFE_PATH", "Checkpoint path contains a symlink", paths=[relative])
        if not target.resolve().is_relative_to(self.workspace):
            raise CheckpointError("UNSAFE_PATH", "Checkpoint path escapes workspace", paths=[relative])
        return target

    async def begin_turn(self, turn: int):
        from .tools.file_change_receipts import get_change_checkpoint
        async with self._operation_lock:
            starts = [event for event in self.log.events if event["type"] == "turn/start" and event["data"].get("turn") == turn]
            if not starts:
                raise ValueError("Checkpoint begin requires an existing turn/start")
            if self._capture is not None and not self._capture.closed:
                raise RuntimeError("A checkpoint turn is already active")
            row = {"id": uuid4().hex, "turn": turn, "start_seq": starts[-1]["seq"],
                   "history_revision": self.log.current_revision(), "state": "open", "files": {},
                   "reasons": [], "warnings": [], "restore_operation": None}
            external = get_change_checkpoint() is not None
            if external:
                _add_reason(row, "external-checkpoint")
            self.rows.append(row)
            capture = CheckpointCapture(self, row, external=external)
            self._capture = capture

            def persist():
                try:
                    if capture.target is not None:
                        self._directory(capture.target.checkpoint_dir)
                    self._expire()
                    self._save()
                except (OSError, ValueError, RuntimeError) as error:
                    _add_reason(row, "manifest-save-failed")
                    _add_reason(row, str(error)[:300], warning=True)

            try:
                await run_session_io(persist)
            except asyncio.CancelledError:
                await _settle(asyncio.create_task(self.end_turn(capture)))
                raise
            return capture

    async def end_turn(self, capture):
        if capture.store is not self:
            raise ValueError("Checkpoint belongs to another session")

        def finish():
            with self._lock:
                capture.closed = True
                if self.log.failed:
                    _add_reason(capture.row, "history-unavailable")
                if capture._reservations:
                    _add_reason(capture.row, "write-completion-unknown")
                for entry in capture.row["files"].values():
                    if entry["pending"] or not entry["writes"]:
                        _add_reason(capture.row, "write-completion-unknown")
                        continue
                    try:
                        data, _, _ = _read_regular(self._target(entry["path"]))
                        if data is None or _digest(data) != entry["after_sha256"]:
                            raise CheckpointError("AFTER_UNCONFIRMED", "Committed version cannot be confirmed")
                        entry["after_size"] = len(data)
                    except (OSError, ValueError) as error:
                        _add_reason(capture.row, getattr(error, "code", "after-read-failed"))
                if capture.row["state"] == "open":
                    capture.row["state"] = "ready"
                try:
                    if capture.target is not None and capture.target.checkpoint_dir.exists():
                        shutil.rmtree(capture.target.checkpoint_dir)
                    capture._reservations.clear()
                    self._expire()
                    self._save()
                except (OSError, ValueError, RuntimeError):
                    _add_reason(capture.row, "manifest-save-failed")
                return self._row(capture.row)

        return await run_session_io(finish)

    def _expire(self):
        retained = [row for row in self.rows if row["state"] != "expired"]
        remaining = len(retained)
        for row in retained:
            if remaining <= MAX_TURNS:
                break
            if row["state"] not in _PROTECTED:
                row["state"] = "expired"
                row["files"] = {}
                row["reasons"] = ["retention-limit"]
                remaining -= 1
        refs = {entry["before_blob"] for row in self.rows for entry in row["files"].values()
                if entry.get("before_blob")}
        for journal in self.journals.values():
            if journal["state"] not in {"restored", "aborted"}:
                refs.update(entry[key] for entry in journal["files"] for key in ("before_blob", "rollback_blob")
                            if entry.get(key))
        directory = self.root / "blobs"
        if directory.is_dir() and not directory.is_symlink():
            for path in directory.iterdir():
                if path.name not in refs and path.is_file() and not path.is_symlink():
                    path.unlink()

    def _row(self, row):
        return {**deepcopy(row), "files": list(deepcopy(row["files"]).values())}

    async def list(self):
        with self._lock:
            active = {event["seq"] for event in effective_events(list(self.log.events)) if event["type"] == "turn/start"}
            rows = [dict(self._row(row), active=row["start_seq"] in active) for row in self.rows]
            pending = {journal["state"] for journal in self.journals.values()}
            state = "unavailable" if self.errors else "recovery_required" if "recovery_required" in pending else (
                "restoring" if "restoring" in pending else "ready")
            return {"session_id": self.session_id, "mode": "list", "state": state,
                    "coverage": deepcopy(_COVERAGE), "checkpoints": rows, "warnings": [*self.warnings, *self.errors],
                    "operations": [{key: value for key, value in journal.items() if key not in {"files", "log_identity"}}
                                   for journal in self.journals.values()]}

    def _isolate_storage(self):
        isolated = self.root.with_name(self.root.name + ".isolated-" + uuid4().hex)
        os.replace(self.root, isolated)
        _sync_directory(self.root.parent)
        self.warnings.append("checkpoint-generation-isolated: " + str(isolated.relative_to(self.log.path.parent)))
        self.root = self._generation_root
        self.manifest = self.root / "manifest.json"
        self._directory(self._storage_root)
        self._directory(self._generation_root.parent)
        self._directory(self.root)

    def _load_storage(self):
        self._directory(self._storage_root)
        legacy_manifest = self._storage_root / "manifest.json"
        self.root = self._storage_root if not self._generation_root.exists() and legacy_manifest.exists() else self._generation_root
        self.manifest = self.root / "manifest.json"
        if self.root != self._storage_root:
            self._directory(self._generation_root.parent)
        self._directory(self.root)
        if self.root == self._storage_root and self.log_identity["recoverySource"] is not None:
            self._isolate_storage()
            return None, [], False
        value = None
        migrate = False
        if self.manifest.exists():
            raw, _, _ = _read_regular(self.manifest, limit=32 * 1024 * 1024)
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("Invalid checkpoint manifest")
            migrate = (self.root == self._storage_root and self.log_identity["recoverySource"] is None
                       and "log_identity" not in value)
            if not migrate and value.get("log_identity") != self.log_identity:
                self._isolate_storage()
                return None, [], False
        records = []
        directory = self.root / "journals"
        if directory.exists():
            self._directory(directory)
            for path in sorted(directory.glob("*.json")):
                raw, _, _ = _read_regular(path, limit=32 * 1024 * 1024)
                journal = json.loads(raw)
                if not isinstance(journal, dict):
                    raise ValueError("Invalid checkpoint journal")
                if (journal.get("log_identity") != self.log_identity
                        and not (migrate and "log_identity" not in journal)):
                    self._isolate_storage()
                    return None, [], False
                records.append((path, journal))
        return value, records, migrate

    async def load(self, *, agent=None):
        def read():
            try:
                value, records, migrate = self._load_storage()
                self.rows = []
                self.journals = {}
                if value is not None:
                    if (value["version"] != 1 or value["session_id"] != self.session_id
                            or value["workspace"] != str(self.workspace) or not isinstance(value["checkpoints"], list)):
                        raise ValueError("Checkpoint manifest belongs to another session or format")
                    for row in value["checkpoints"]:
                        if (not isinstance(row, dict) or not isinstance(row["id"], str)
                                or type(row["start_seq"]) is not int or not isinstance(row["files"], dict)
                                or len(row["files"]) > MAX_PATHS
                                or row["state"] not in {"open", "ready", "unavailable", "restoring", "restored",
                                                        "expired", "conflicted", "recovery_required"}):
                            raise ValueError("Invalid checkpoint record")
                        for relative, entry in row["files"].items():
                            if (relative != entry["path"] or any(not _valid_digest(entry[key])
                                    for key in ("before_sha256", "before_blob", "after_sha256"))
                                    or type(entry["pending"]) is not int or entry["pending"] < 0
                                    or type(entry["writes"]) is not int or entry["writes"] < 0):
                                raise ValueError("Inconsistent checkpoint file path")
                            self._target(relative)
                        if row["state"] == "open":
                            _add_reason(row, "interrupted-capture")
                    self.rows = value["checkpoints"]
                for path, journal in records:
                    if (journal["version"] != 1 or journal["session_id"] != self.session_id
                            or journal["workspace"] != str(self.workspace)
                            or path.stem != journal["operation_id"] or len(journal["operation_id"]) != 32
                            or any(ch not in "0123456789abcdef" for ch in journal["operation_id"])
                            or journal["state"] not in {"restoring", "restored", "aborted", "recovery_required"}
                            or journal["mode"] not in {"code", "both"}
                            or journal["revision"]["revision_id"] != journal["operation_id"]
                            or not isinstance(journal["checkpoint_ids"], list)
                            or not set(journal["checkpoint_ids"]).issubset({row["id"] for row in self.rows})
                            or not isinstance(journal["files"], list) or len(journal["files"]) > MAX_PATHS * MAX_TURNS):
                        raise ValueError("Invalid checkpoint journal")
                    for entry in journal["files"]:
                        if (any(not _valid_digest(entry[key]) for key in (
                                "before_sha256", "before_blob", "after_sha256", "rollback_blob"))
                                or entry["before_blob"] != entry["before_sha256"]
                                or entry["rollback_blob"] != entry["after_sha256"]
                                or not _valid_identity(entry["original_identity"])
                                or not _valid_identity(entry["prepared_identity"])
                                or type(entry["applied"]) is not bool):
                            raise ValueError("Invalid checkpoint journal file plan")
                        self._target(entry["path"])
                    self.journals[journal["operation_id"]] = journal
                if migrate:
                    for journal in self.journals.values():
                        if "log_identity" not in journal:
                            journal["log_identity"] = deepcopy(self.log_identity)
                            self._save_journal(journal)
                self._save()
            except (OSError, ValueError, TypeError, KeyError) as error:
                self.errors.append("checkpoint-storage-unavailable: " + str(error)[:300])

        await run_session_io(read)
        if not self.errors:
            for journal in list(self.journals.values()):
                if journal["state"] not in {"restored", "aborted"}:
                    await self._recover(journal)
            await run_session_io(self._expire)
            if agent is not None:
                paths = [self._target(entry["path"]) for journal in self.journals.values()
                         if journal["state"] == "restored" for entry in journal["files"]]
                self._invalidate(agent, paths)
        return await self.list()

    async def prepare_restore(self, *, mode="code", turns=1, agent=None):
        from .session_history import prepare_agent_history_revision, PreparedHistoryRevision
        if mode not in {"code", "both"}:
            raise ValueError("File restore mode must be code or both")
        async with self._operation_lock:
            if self.errors:
                raise CheckpointError("STORE_UNAVAILABLE", self.errors[0])
            if self._capture is not None and not self._capture.closed:
                raise CheckpointError("CHECKPOINT_BUSY", "Finish the active checkpoint turn")
            if any(journal["state"] in {"restoring", "recovery_required"} for journal in self.journals.values()):
                raise CheckpointError("RECOVERY_REQUIRED", "A previous restore requires recovery")
            events = list(self.log.events)
            operation_id = uuid4().hex
            revision = rewind_revision(events, turns, operation_id)
            starts = [event for event in effective_events(events) if event["type"] == "turn/start"][-turns:]
            rows = []
            for event in starts:
                row = next((row for row in self.rows if row["start_seq"] == event["seq"]), None)
                if row is None:
                    raise CheckpointError("CHECKPOINT_UNAVAILABLE", "No owned code checkpoint for the selected history")
                if row["state"] not in {"ready", "restored", "conflicted"}:
                    raise CheckpointError("CHECKPOINT_UNAVAILABLE", "Selected code checkpoint is " + row["state"])
                rows.append(deepcopy(row))
            selected_ids = {row["id"] for row in rows}
            restored_groups = {}
            for row in rows:
                if row["state"] != "restored":
                    continue
                prior = self.journals.get(row["restore_operation"])
                if (prior is None or prior["state"] != "restored"
                        or not set(prior["checkpoint_ids"]).issubset(selected_ids)):
                    raise CheckpointError("RESTORE_GROUP_INCOMPLETE", "Select the complete previously restored checkpoint group")
                restored_groups[prior["operation_id"]] = prior
            if len(restored_groups) == 1:
                prior = next(iter(restored_groups.values()))
                if mode == prior["mode"] and selected_ids == set(prior["checkpoint_ids"]):
                    await _prepare_io(lambda cancelled: [self._check_current(entry, restored=True, cancelled=cancelled)
                                                          for entry in prior["files"]])
                    return RestorePlan(prior["operation_id"], mode, list(selected_ids), rows[0]["turn"], revision, [],
                                       self.log.current_revision(), len(events) - 1,
                                       prior_result=self._result(prior), owner=self)
            if mode == "both":
                if agent is not None:
                    history = await prepare_agent_history_revision(agent, revision)
                else:
                    from .kernel.tool_messages import validate_tool_history
                    projection = await run_session_write(self.log, self.log.replay,
                                                         through_seq=revision["restore_through_seq"])
                    validate_tool_history(projection.messages)
                    history = PreparedHistoryRevision(revision, projection, projection.messages, False)
            else:
                history = None

            def inspect(cancelled):
                files = {}
                included_groups = set()
                for row in rows:
                    if row["state"] == "restored":
                        group = restored_groups[row["restore_operation"]]
                        if group["operation_id"] in included_groups:
                            continue
                        included_groups.add(group["operation_id"])
                        entries = [{**entry, "after_sha256": entry["before_sha256"], "pending": 0, "writes": 1,
                                    "required_identity": entry["prepared_identity"]} for entry in group["files"]]
                    else:
                        entries = row["files"].values()
                    for entry in entries:
                        relative = entry["path"]
                        if entry["pending"] or not entry["writes"]:
                            raise CheckpointError("CAPTURE_INCOMPLETE", "Incomplete write capture", paths=[relative])
                        self._read_blob(entry["before_blob"], cancelled=cancelled)
                        if entry["before_sha256"] != entry["before_blob"]:
                            raise CheckpointError("SNAPSHOT_INVALID", "Before snapshot reference differs", paths=[relative])
                        if relative in files:
                            if files[relative]["after_sha256"] != entry["before_sha256"]:
                                raise CheckpointError("WRITE_CONTINUITY_CONFLICT", "Writes cross an unrecorded version", paths=[relative])
                            files[relative]["after_sha256"] = entry["after_sha256"]
                            files[relative]["required_identity"] = entry.get("required_identity", "any")
                        else:
                            files[relative] = dict(entry)
                for relative, entry in files.items():
                    content, identity, mode_bits = _read_regular(self._target(relative), cancelled=cancelled)
                    if _digest(content) != entry["after_sha256"]:
                        raise CheckpointError("EXTERNAL_MODIFICATION", "Current file differs from the committed version", paths=[relative])
                    if entry.get("required_identity", "any") != "any" and identity != entry["required_identity"]:
                        raise CheckpointError("EXTERNAL_MODIFICATION", "Restored file identity changed", paths=[relative])
                    entry.update(original_identity=identity, rollback_mode=mode_bits,
                                 rollback_blob=self._put_blob(content) if content is not None else None,
                                 applied=False, prepared_identity=None)
                return list(files.values())

            try:
                files = await _prepare_io(inspect)
            except CheckpointError as error:
                for row in self.rows:
                    if row["id"] in selected_ids:
                        if row["state"] == "ready":
                            row["state"] = "conflicted"
                        row["last_conflict"] = {"code": error.code, "paths": error.paths}
                try:
                    await run_session_io(self._save)
                except OSError:
                    pass
                raise
            return RestorePlan(operation_id, mode, [row["id"] for row in rows], starts[0]["data"]["turn"],
                               revision, files, self.log.current_revision(), len(events) - 1, history, owner=self,
                               source_operations=list(restored_groups))

    def _result(self, journal):
        return {"session_id": self.session_id, "operation_id": journal["operation_id"], "mode": journal["mode"],
                "state": journal["state"], "checkpoint_ids": list(journal["checkpoint_ids"]),
                "target_turn": journal["target_turn"], "revision_id": journal["revision"]["revision_id"]
                if journal["mode"] == "both" and journal["state"] == "restored" else self.log.current_revision(),
                "files": [{"path": entry["path"], "before_sha256": entry["after_sha256"],
                           "after_sha256": entry["before_sha256"],
                           "applied": entry["applied"] and not entry.get("compensated", False),
                           "compensated": entry.get("compensated", False)}
                          for entry in journal["files"]],
                "conflicts": list(journal.get("conflicts", [])), "warnings": list(journal.get("warnings", [])),
                "coverage": deepcopy(_COVERAGE)}

    def _history_operation(self, operation_id):
        return next((event for event in self.log.events if is_code_restore_fact(event, operation_id)), None)

    def _journal_state(self, journal, state):
        journal["state"] = state
        for row in self.rows:
            if row["id"] in journal["checkpoint_ids"]:
                previous = journal.get("previous_checkpoints", {}).get(row["id"], {"state": "ready", "restore_operation": None})
                row["state"] = previous["state"] if state == "aborted" else state
                row["restore_operation"] = previous["restore_operation"] if state == "aborted" else journal["operation_id"]
        self._save_journal(journal)
        self._save()

    def _check_current(self, entry, *, restored=False, cancelled=None):
        content, identity, mode = _read_regular(self._target(entry["path"]), cancelled=cancelled)
        expected = entry["before_sha256"] if restored else entry["after_sha256"]
        if _digest(content) != expected:
            raise CheckpointError("EXTERNAL_MODIFICATION", "File changed outside this restore", paths=[entry["path"]])
        expected_identity = entry.get("prepared_identity") if restored else entry["original_identity"]
        if identity != expected_identity:
            raise CheckpointError("EXTERNAL_MODIFICATION", "File identity changed outside this restore", paths=[entry["path"]])
        return content, identity, mode

    def _replace(self, journal, entry, *, compensate=False):
        target = self._target(entry["path"])
        if not compensate and entry["before_sha256"] == entry["after_sha256"]:
            self._check_current(entry)
            entry.update(prepared_identity=entry["original_identity"], applied=True, intent=True, already_satisfied=True)
            self._save_journal(journal)
            return
        blob = entry["rollback_blob"] if compensate else entry["before_blob"]
        content = self._read_blob(blob)
        mode = entry["rollback_mode"] if compensate else entry["before_mode"]
        temporary = None
        try:
            if content is not None:
                fd, name = tempfile.mkstemp(prefix=".box-rewind-", dir=target.parent)
                temporary = Path(name)
                with os.fdopen(fd, "wb") as output:
                    output.write(content)
                    if mode is not None:
                        temporary.chmod(mode)
                    output.flush()
                    os.fsync(output.fileno())
                identity = _identity(temporary.stat())
            else:
                identity = None
            if not compensate:
                entry["prepared_identity"] = identity
                entry["intent"] = True
                self._save_journal(journal)
                self._check_current(entry)
            else:
                entry["compensated_identity"] = identity
                entry["compensation_intent"] = True
                self._save_journal(journal)
                self._check_current(entry, restored=True)
            if temporary is None:
                target.unlink()
            elif compensate and entry["before_sha256"] is None:
                os.link(temporary, target)
                temporary.unlink()
                temporary = None
            else:
                os.replace(temporary, target)
                temporary = None
            _sync_directory(target.parent)
            entry["compensated" if compensate else "applied"] = True
            if compensate:
                entry["compensated_identity"] = identity
            self._save_journal(journal)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _compensate(self, journal):
        for entry in reversed(journal["files"]):
            try:
                content, identity, _ = _read_regular(self._target(entry["path"]))
                if (_digest(content) == entry["after_sha256"]
                        and identity in (entry["original_identity"], entry.get("compensated_identity"))):
                    continue
                if not entry.get("intent") or (entry["before_sha256"] is None and not entry["applied"]):
                    raise CheckpointError("COMMIT_OWNERSHIP_UNKNOWN", "Cannot establish ownership of interrupted restore")
                self._check_current(entry, restored=True)
                self._replace(journal, entry, compensate=True)
            except (OSError, ValueError) as error:
                conflict = {"path": entry["path"], "code": getattr(error, "code", "COMPENSATION_FAILED")}
                if conflict not in journal["conflicts"]:
                    journal["conflicts"].append(conflict)
        if not journal["conflicts"]:
            for operation_id in journal.get("source_operations", []):
                prior = self.journals[operation_id]
                for prior_entry in prior["files"]:
                    current = next((entry for entry in journal["files"] if entry["path"] == prior_entry["path"]), None)
                    if (current is not None and current.get("compensated")
                            and current["after_sha256"] == prior_entry["before_sha256"]):
                        prior_entry["prepared_identity"] = current["compensated_identity"]
                        prior_entry["identity_rebased_by"] = journal["operation_id"]
                self._save_journal(prior)
        self._journal_state(journal, "recovery_required" if journal["conflicts"] else "aborted")

    async def _locked_files(self, stack, files):
        from .tools.file_change_receipts import destination_lock, _destination_lock_keys
        targets = [self._target(entry["path"]) for entry in files]
        targets.sort(key=lambda path: _destination_lock_keys(path))
        for target in targets:
            await stack.enter_async_context(destination_lock(target))

    async def _recover(self, journal):
        try:
            async with AsyncExitStack() as stack:
                await self._locked_files(stack, journal["files"])

                def recover():
                    if self._history_operation(journal["operation_id"]) is not None:
                        for entry in journal["files"]:
                            try:
                                self._check_current(entry, restored=True)
                            except (OSError, ValueError) as error:
                                journal["conflicts"].append({"path": entry["path"], "code": getattr(error, "code", "RECOVERY_CONFLICT")})
                        self._journal_state(journal, "recovery_required" if journal["conflicts"] else "restored")
                    else:
                        self._compensate(journal)

                await _settle(asyncio.create_task(run_session_io(recover)))
        except (OSError, ValueError) as error:
            self.errors.append("recovery-required: " + str(error)[:300])

    def _invalidate(self, agent, paths):
        if paths:
            agent.context_resource_ledger.invalidate_paths(paths)

    async def restore(self, plan: RestorePlan, *, agent=None):
        from .session_history import commit_history_revision, activate_agent_history_revision
        from .schema import Message
        async with self._operation_lock:
            if plan.owner is not self:
                raise CheckpointError("CHECKPOINT_OWNER_CONFLICT", "Restore plan belongs to another checkpoint store")
            if self._capture is not None and not self._capture.closed:
                raise CheckpointError("CHECKPOINT_BUSY", "Finish the active checkpoint turn")
            if self.log.current_revision() != plan.source_revision or len(self.log.events) - 1 != plan.source_seq:
                raise CheckpointError("HISTORY_CONFLICT", "History changed after restore preparation")
            async with AsyncExitStack() as stack:
                files = self.journals[plan.operation_id]["files"] if plan.prior_result is not None else plan.files
                await self._locked_files(stack, files)

                def preflight(cancelled):
                    for entry in files:
                        self._read_blob(entry["before_blob"], cancelled=cancelled)
                        if plan.prior_result is None:
                            self._read_blob(entry["rollback_blob"], cancelled=cancelled)
                        self._check_current(entry, restored=plan.prior_result is not None, cancelled=cancelled)

                await _prepare_io(preflight)
                if plan.prior_result is not None:
                    return deepcopy(plan.prior_result)
                facts = {"operation_id": plan.operation_id, "mode": plan.mode,
                         "paths": [entry["path"] for entry in plan.files]}
                plan.revision["code_checkpoint_restore"] = facts
                if plan.prepared_history is not None:
                    plan.prepared_history.revision["code_checkpoint_restore"] = facts
                journal = {"version": 1, "operation_id": plan.operation_id, "session_id": self.session_id,
                           "workspace": str(self.workspace), "log_identity": deepcopy(self.log_identity),
                           "state": "restoring", "mode": plan.mode,
                           "checkpoint_ids": plan.checkpoint_ids, "target_turn": plan.target_turn,
                           "revision": plan.revision, "source_operations": plan.source_operations,
                           "previous_checkpoints": {row["id"]: {"state": row["state"],
                               "restore_operation": row["restore_operation"]} for row in self.rows
                               if row["id"] in plan.checkpoint_ids},
                           "files": deepcopy(plan.files), "conflicts": [], "warnings": []}
                names = ", ".join(facts["paths"]) or "(none)"
                if len(names) > 2000:
                    names = names[:1900] + "… (see the checkpoint list for all paths)"
                notice = Message(role="user", source="runtime", name="file_restore",
                    content="Box restored these recorded workspace files: " + names
                            + ". Re-read affected files before relying on earlier tool results. Shell and external changes were not restored.")

                async def commit():
                    def write_files():
                        if self.log.current_revision() != plan.source_revision or self.log.event_count - 1 != plan.source_seq:
                            raise CheckpointError("HISTORY_CONFLICT", "History changed before file restore")
                        self._journal_state(journal, "restoring")
                        try:
                            for entry in journal["files"]:
                                self._replace(journal, entry)
                        except (OSError, ValueError) as error:
                            journal["warnings"].append(getattr(error, "code", "FILE_RESTORE_FAILED"))
                            self._compensate(journal)
                            return False
                        return True

                    if not await run_session_io(write_files):
                        return self._result(journal)

                    def write_history():
                        if self._history_operation(plan.operation_id) is None:
                            if self.log.current_revision() != plan.source_revision or self.log.event_count - 1 != plan.source_seq:
                                raise CheckpointError("HISTORY_CONFLICT", "History changed during file restore")
                            if plan.mode == "both":
                                commit_history_revision(self.log, plan.prepared_history)
                            else:
                                self.log.append("user/message", {**notice.model_dump(mode="json", exclude_none=True),
                                                                 "source": notice.source,
                                                                 "code_checkpoint_restore": facts}, surface_op="append")
                                self.log.flush()

                    try:
                        await run_session_write(self.log, write_history)
                    except (OSError, ValueError, RuntimeError) as error:
                        journal["warnings"].append("HISTORY_COMMIT_FAILED: " + str(error)[:200])
                        if self.log.has_committed_code_restore(plan.operation_id):
                            pass
                        elif self._history_operation(plan.operation_id) is not None or self.log.failed:
                            await run_session_io(self._journal_state, journal, "recovery_required")
                            return self._result(journal)
                        else:
                            await run_session_io(self._compensate, journal)
                            return self._result(journal)
                    try:
                        await run_session_io(self._journal_state, journal, "restored")
                    except OSError as error:
                        journal["warnings"].append("CHECKPOINT_FINALIZE_FAILED: " + str(error)[:200])
                    if agent is not None:
                        try:
                            if plan.mode == "both":
                                activate_agent_history_revision(agent, plan.prepared_history)
                            else:
                                agent.messages.append(notice)
                            self._invalidate(agent, [self._target(entry["path"]) for entry in plan.files])
                        except (OSError, ValueError, RuntimeError) as error:
                            agent._session_surface_replay_failed = True
                            journal["warnings"].append("LIVE_RESTORE_FAILED: " + str(error)[:200])
                            await run_session_io(self._journal_state, journal, "recovery_required")
                    return self._result(journal)

                return await _settle(asyncio.create_task(commit()))
