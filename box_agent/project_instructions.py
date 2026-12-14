"""Bounded, versioned project instructions shared by all session adapters."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import stat
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .session_log import run_session_io
from .settings_store import SettingsConflictError, SettingsWrite, _link_cleanup_diagnostics, _settings_lock, _write_bytes
from .user_paths import box_agent_home

if TYPE_CHECKING:
    from .schema import Message


INSTRUCTION_FILENAMES = ("AGENTS.md", "CLAUDE.md")
MAX_IMPORT_DEPTH = 8
MAX_ACTIVE_DIRECTORIES = 1024
MAX_INSTRUCTION_FILES = 64
MAX_INSTRUCTION_FILE_BYTES = 64 * 1024
MAX_INSTRUCTION_TOTAL_BYTES = 512 * 1024
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _key(path: Path) -> str:
    return os.path.normcase(str(path))


def _source_id(path: Path) -> str:
    return "instruction-" + _digest(_key(path).encode("utf-8"))[:24]


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _ancestor_import_spelling(path: Path) -> Path:
    # 大小写规则由卷决定。只合并指向同一固定文件的拼写，不跟随符号链接。
    for name in INSTRUCTION_FILENAMES:
        if path.name == name or path.name.casefold() != name.casefold():
            continue
        fixed = path.with_name(name)
        try:
            if os.path.samestat(path.lstat(), fixed.lstat()):
                return fixed
        except FileNotFoundError:
            # 不存在的拼写不享有固定文件豁免，仍按原目标检查边界。
            return path
    return path


def _file_content_version(status: os.stat_result) -> tuple[int, ...]:
    return status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns


def _file_version(status: os.stat_result) -> tuple[int, ...]:
    return (*_file_content_version(status), status.st_ctime_ns)


def _read_source_bytes(path: Path, status: os.stat_result) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0)
                         | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as stream:
        opened = os.fstat(stream.fileno())
        # Windows stat/fstat can expose birth/change time respectively as ctime.
        # Retain ctime checks within each API instead of comparing those meanings.
        if not stat.S_ISREG(opened.st_mode) or _file_content_version(opened) != _file_content_version(status):
            raise ProjectInstructionConflict("Instruction source changed before it could be read")
        raw = stream.read(MAX_INSTRUCTION_FILE_BYTES + 1)
        if (_file_version(os.fstat(stream.fileno())) != _file_version(opened)
                or _file_version(path.stat()) != _file_version(status)):
            raise ProjectInstructionConflict("Instruction source changed while it was being read")
        return raw


@dataclass(frozen=True)
class InstructionDiagnostic:
    code: str
    message: str
    source_id: str
    path: Path
    revision: str | None = None
    line: int | None = None
    target: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "sourceId": self.source_id,
                "path": str(self.path), "revision": self.revision,
                **({"line": self.line} if self.line is not None else {}),
                **({"target": self.target} if self.target is not None else {})}


class ProjectInstructionError(ValueError):
    def __init__(self, code: str, message: str,
                 diagnostics: Sequence[InstructionDiagnostic] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.diagnostics = tuple(diagnostics)


class ProjectInstructionConflict(ProjectInstructionError):
    def __init__(self, message: str) -> None:
        super().__init__("PROJECT_INSTRUCTION_CONFLICT", message)


@dataclass(frozen=True)
class InstructionSource:
    id: str
    scope: str
    path: Path
    revision: str | None
    editable: bool
    active: bool
    content: str | None
    canonical_path: Path | None = None

    def to_dict(self, *, include_content: bool = False) -> dict[str, Any]:
        result = {"id": self.id, "scope": self.scope, "path": str(self.path),
                  "revision": self.revision, "editable": self.editable, "active": self.active}
        if include_content:
            result["content"] = self.content
        return result


@dataclass(frozen=True)
class InstructionImport:
    source_id: str
    target_id: str
    line: int

    def to_dict(self) -> dict[str, Any]:
        return {"sourceId": self.source_id, "targetId": self.target_id, "line": self.line}


@dataclass(frozen=True)
class InstructionSnapshot:
    revision: str
    sources: tuple[InstructionSource, ...]
    imports: tuple[InstructionImport, ...]
    active_directories: tuple[Path, ...]
    diagnostics: tuple[InstructionDiagnostic, ...]
    pinned_paths: frozenset[Path]
    prompt: str

    def require_valid(self) -> InstructionSnapshot:
        if self.diagnostics:
            first = self.diagnostics[0]
            raise ProjectInstructionError(first.code, first.message, self.diagnostics)
        return self

    def to_dict(self) -> dict[str, Any]:
        return {"revision": self.revision, "sources": [source.to_dict() for source in self.sources],
                "diagnostics": [diagnostic.to_dict() for diagnostic in self.diagnostics]}


@dataclass(frozen=True)
class InstructionActivation:
    snapshot: InstructionSnapshot
    changed: bool
    retry_required: bool


def _imports(content: str) -> dict[int, str]:
    found: dict[int, str] = {}
    fence: tuple[str, int] | None = None
    for number, line in enumerate(content.splitlines(), 1):
        marker = _FENCE.match(line)
        if marker:
            token, suffix = marker.groups()
            if fence is None:
                fence = token[0], len(token)
            elif token[0] == fence[0] and len(token) >= fence[1] and not suffix.strip():
                fence = None
            continue
        if fence is not None:
            continue
        text = line.strip()
        if not text.startswith("@"):
            continue
        target = text[1:]
        if len(target) >= 2 and target[0] in {'"', "'"} and target[-1] == target[0]:
            quote = target[0]
            target = target[1:-1]
            if not target or quote in target:
                continue
        elif not target or any(char.isspace() for char in target):
            continue
        found[number] = target
    return found


class _InstructionLoader:
    def __init__(self, workspace: Path, user_root: Path, roots: tuple[Path, ...],
                 active_directories: tuple[Path, ...]) -> None:
        self.workspace, self.user_root, self.roots = workspace, user_root, roots
        self.active_directories = active_directories
        self.sources: dict[str, InstructionSource] = {}
        self.edges: list[InstructionImport] = []
        self.diagnostics: list[InstructionDiagnostic] = []
        self.visited: dict[tuple[int, int] | str, str] = {}
        self.total_bytes = 0
        self.file_count = 0
        self.exhausted = False
        self.import_targets: set[str] = set()

    def _editable(self, path: Path, scope: str) -> bool:
        if scope == "user":
            return _within(path, self.user_root)
        return any(_within(path, root) for root in self.roots)

    def _error(self, source: InstructionSource, code: str, message: str, *,
               line: int | None = None, target: str | None = None) -> None:
        self.diagnostics.append(InstructionDiagnostic(code, message, source.id, source.path,
                                                      source.revision, line, target))

    def _load(self, path: Path, *, scope: str, required: bool, depth: int = 0,
              stack: tuple[tuple[int, int] | str, ...] = (), parent: InstructionSource | None = None,
              line: int | None = None, target_text: str | None = None) -> str:
        if self.exhausted:
            return ""
        path = Path(os.path.abspath(path))
        if required and _key(path) not in self.import_targets:
            if len(self.import_targets) >= MAX_INSTRUCTION_FILES:
                self.exhausted = True
                assert parent is not None
                self._error(parent, "PROJECT_INSTRUCTION_FILE_LIMIT", "Instruction graph exceeds 64 import targets",
                            line=line, target=str(path))
                return ""
            self.import_targets.add(_key(path))
        source = self.sources.setdefault(_source_id(path), InstructionSource(
            _source_id(path), scope, path, None, self._editable(path, scope), False, None,
        ))
        if parent is not None:
            self.edges.append(InstructionImport(parent.id, source.id, line or 0))
        try:
            canonical = path.resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as error:
            self._error(parent or source, "PROJECT_INSTRUCTION_PATH_ERROR",
                        f"Cannot resolve instruction source: {error}", line=line, target=target_text)
            return ""
        allowed = (_within(canonical, self.user_root) if scope == "user" else
                   any(_within(canonical, root) for root in self.roots))
        # 同一祖先目录的两份固定指令本来就会被发现；互引不额外授权其目录。
        if scope == "ancestor" and canonical == path and (
            parent is None or (
                path.parent == parent.path.parent and path.parent in self.workspace.parents
                and path.name in INSTRUCTION_FILENAMES
            )
        ):
            allowed = True
        if not allowed:
            self.sources[source.id] = replace(source, editable=False)
            self._error(source, "PROJECT_INSTRUCTION_OUTSIDE_ROOT", "Instruction target is outside its allowed roots",
                        line=line, target=str(canonical))
            return ""
        source = replace(source, canonical_path=canonical,
                         editable=source.editable and self._editable(canonical, scope))
        self.sources[source.id] = source
        if depth > MAX_IMPORT_DEPTH:
            self._error(parent or source, "PROJECT_INSTRUCTION_DEPTH_LIMIT", "Instruction import depth exceeds 8",
                        line=line, target=str(canonical))
            return ""
        try:
            status = canonical.stat()
        except FileNotFoundError:
            if required:
                self._error(parent or source, "PROJECT_INSTRUCTION_MISSING", "Imported instruction file does not exist",
                            line=line, target=str(path))
            return ""
        except OSError as error:
            self._error(source, "PROJECT_INSTRUCTION_READ_FAILED", f"Cannot inspect instruction source: {error}")
            return ""
        if not stat.S_ISREG(status.st_mode):
            self.sources[source.id] = replace(source, editable=False)
            self._error(source, "PROJECT_INSTRUCTION_NOT_FILE", "Instruction source must be a regular file")
            return ""
        identity = (status.st_dev, status.st_ino) if status.st_ino else _key(canonical)
        if identity in stack:
            self._error(parent or source, "PROJECT_INSTRUCTION_CYCLE", "Instruction import cycle detected",
                        line=line, target=str(canonical))
            return ""
        if identity in self.visited:
            existing = self.sources[self.visited[identity]]
            self.sources[source.id] = replace(source, revision=existing.revision, active=existing.active,
                                              editable=source.editable and existing.editable,
                                              content=existing.content)
            return ""
        if self.file_count >= MAX_INSTRUCTION_FILES:
            self.exhausted = True
            self._error(parent or source, "PROJECT_INSTRUCTION_FILE_LIMIT", "Instruction graph exceeds 64 files",
                        line=line, target=str(path))
            return ""
        self.file_count += 1
        self.visited[identity] = source.id
        try:
            raw = _read_source_bytes(canonical, status)
        except ProjectInstructionConflict as error:
            self._error(source, error.code, str(error))
            return ""
        except OSError as error:
            self._error(source, "PROJECT_INSTRUCTION_READ_FAILED", f"Cannot read instruction source: {error}")
            return ""
        if len(raw) > MAX_INSTRUCTION_FILE_BYTES:
            source = replace(source, editable=False, active=True)
            self.sources[source.id] = source
            self._error(source, "PROJECT_INSTRUCTION_SIZE_LIMIT",
                        "Instruction source exceeds 64 KiB (65536 bytes); full content and revision were not read")
            return ""
        source = replace(source, revision=_digest(raw), active=True)
        self.sources[source.id] = source
        self.total_bytes += len(raw)
        if self.total_bytes > MAX_INSTRUCTION_TOTAL_BYTES:
            self.exhausted = True
            self._error(source, "PROJECT_INSTRUCTION_TOTAL_LIMIT", "Instruction graph exceeds 512 KiB")
            return ""
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            self._error(source, "PROJECT_INSTRUCTION_ENCODING", "Instruction source must contain valid UTF-8")
            return ""
        source = replace(source, content=content)
        self.sources[source.id] = source
        imports = _imports(content)
        body: list[str] = []
        for number, text in enumerate(content.splitlines(), 1):
            if number not in imports:
                body.append(text)
                continue
            target_text = imports[number]
            try:
                target = Path(target_text).expanduser()
                if not target.is_absolute():
                    target = canonical.parent / target
                if scope == "ancestor" and canonical.parent in self.workspace.parents:
                    target = Path(os.path.abspath(target))
                    if target.parent == canonical.parent:
                        target = _ancestor_import_spelling(target)
            except (OSError, RuntimeError, ValueError) as error:
                self._error(source, "PROJECT_INSTRUCTION_PATH_ERROR",
                            f"Cannot expand instruction import: {error}", line=number, target=target_text)
                continue
            body.append(self._load(target, scope=scope, required=True, depth=depth + 1,
                                   stack=(*stack, identity), parent=source, line=number, target_text=target_text))
        rendered = "\n".join(body)
        if not rendered.strip():
            return ""
        return (f'<instruction-source id="{source.id}" scope="{scope}" path={json.dumps(str(path), ensure_ascii=False)}>\n'
                f"{rendered}\n</instruction-source>")

    def load(self) -> InstructionSnapshot:
        blocks: list[str] = []
        directories = [("user", self.user_root)]
        directories.extend(("ancestor", path) for path in reversed(self.workspace.parents))
        directories.append(("workspace", self.workspace))
        directories.extend(("directory", path) for path in self.active_directories if path != self.workspace)
        seen_seeds: set[str] = set()
        for scope, directory in directories:
            for name in INSTRUCTION_FILENAMES:
                path = directory / name
                if _key(path) in seen_seeds:
                    continue
                seen_seeds.add(_key(path))
                if scope == "ancestor" and not path.exists() and not path.is_symlink():
                    continue
                block = self._load(path, scope=scope, required=False)
                if block:
                    blocks.append(block)
        sources = tuple(self.sources.values())
        diagnostics = tuple(self.diagnostics)
        version = {"sources": [source.to_dict() for source in sources],
                   "imports": [edge.to_dict() for edge in self.edges],
                   "diagnostics": [error.to_dict() for error in diagnostics]}
        revision = _digest(json.dumps(version, ensure_ascii=False, sort_keys=True).encode("utf-8"))
        prompt = ""
        if not diagnostics and blocks:
            prompt = ("## Project Instructions\n"
                      "These scoped repository and user instructions apply within the existing system, runtime, and permission boundaries.\n\n"
                      + "\n\n".join(blocks))
        return InstructionSnapshot(revision, sources, tuple(self.edges), self.active_directories,
                                   diagnostics, frozenset(source.canonical_path for source in sources
                                                          if source.active and source.content is not None
                                                          and source.canonical_path is not None), prompt)


class ProjectInstructionRuntime:
    def __init__(self, workspace: str | Path, *, home: Path | None = None,
                 extra_allowed_directories: Iterable[str | Path] = ()) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.user_root = Path(home or box_agent_home()).expanduser().resolve()
        self._extra_roots = tuple(dict.fromkeys(Path(path).expanduser().resolve() for path in extra_allowed_directories))
        self._active_directories: set[Path] = set()
        self._lock = asyncio.Lock()
        self._dirty = True
        self._snapshot = InstructionSnapshot("", (), (), (), (
            InstructionDiagnostic("PROJECT_INSTRUCTIONS_NOT_LOADED", "Project instructions have not been loaded",
                                  "", self.workspace),
        ), frozenset(), "")

    @property
    def snapshot(self) -> InstructionSnapshot:
        return self._snapshot

    @property
    def allowed_roots(self) -> tuple[Path, ...]:
        return tuple(dict.fromkeys((self.workspace, *self._extra_roots)))

    def rebind(self) -> ProjectInstructionRuntime:
        runtime = ProjectInstructionRuntime(self.workspace, home=self.user_root,
                                            extra_allowed_directories=self._extra_roots)
        runtime._active_directories = set(self._active_directories)
        runtime._snapshot = self._snapshot
        return runtime

    def _build(self) -> InstructionSnapshot:
        active = tuple(sorted(self._active_directories, key=lambda path: (len(path.parts), _key(path))))
        return _InstructionLoader(self.workspace, self.user_root, self.allowed_roots, active).load()

    async def _refresh_locked(self) -> InstructionSnapshot:
        snapshot = await run_session_io(self._build)
        self._snapshot, self._dirty = snapshot, False
        return snapshot

    async def refresh(self) -> InstructionSnapshot:
        async with self._lock:
            return await self._refresh_locked()

    async def snapshot_for_request(self) -> InstructionSnapshot:
        async with self._lock:
            snapshot = (await self._refresh_locked()).require_valid()
            _REQUEST_INSTRUCTIONS.set((self, snapshot.prompt))
            return snapshot

    @asynccontextmanager
    async def prepare_extra_allowed_directories(
        self, paths: Iterable[str | Path],
    ) -> AsyncIterator[tuple[InstructionSnapshot, Callable[[], None]]]:
        async with self._lock:
            def prepare():
                roots = tuple(dict.fromkeys(Path(path).expanduser().resolve() for path in paths))
                allowed_roots = tuple(dict.fromkeys((self.workspace, *roots)))
                active = tuple(sorted((path for path in self._active_directories
                                       if any(_within(path, root) for root in allowed_roots)),
                                      key=lambda path: (len(path.parts), _key(path))))
                snapshot = _InstructionLoader(self.workspace, self.user_root, allowed_roots, active).load()
                return roots, active, snapshot

            roots, active, snapshot = await run_session_io(prepare)

            def publish() -> None:
                self._extra_roots = roots
                self._active_directories = set(active)
                self._snapshot, self._dirty = snapshot, False

            yield snapshot, publish

    async def set_extra_allowed_directories(self, paths: Iterable[str | Path]) -> InstructionSnapshot:
        async with self.prepare_extra_allowed_directories(paths) as (snapshot, publish):
            publish()
            return snapshot

    async def activate_authorized_path(self, path: str | Path, *, is_directory: bool = False,
                                      for_write: bool = False) -> InstructionActivation:
        async with self._lock:
            actual = await run_session_io(lambda: Path(path).expanduser().resolve())
            roots = [root for root in self.allowed_roots if _within(actual, root)]
            if not roots:
                snapshot = await self._refresh_locked() if self._dirty else self._snapshot
                return InstructionActivation(snapshot.require_valid(), False, False)
            root = min(roots, key=lambda candidate: len(candidate.parts))
            directory = actual if is_directory else actual.parent
            active = set(self._active_directories)
            while _within(directory, root):
                active.add(directory)
                if directory == root:
                    break
                directory = directory.parent
            if len(active) > MAX_ACTIVE_DIRECTORIES:
                message = (f"Instruction activation requires {len(active)} directories; "
                           f"the limit is {MAX_ACTIVE_DIRECTORIES}")
                diagnostic = InstructionDiagnostic("PROJECT_INSTRUCTION_DIRECTORY_LIMIT", message, "", actual)
                raise ProjectInstructionError(diagnostic.code, message, (diagnostic,))
            previous = self._snapshot
            delivered = _REQUEST_INSTRUCTIONS.get()
            self._active_directories = active
            self._dirty = True
            snapshot = (await self._refresh_locked()).require_valid()
            prior_prompt = delivered[1] if delivered is not None and delivered[0] is self else previous.prompt
            return InstructionActivation(snapshot, snapshot.revision != previous.revision,
                                         for_write and snapshot.prompt != prior_prompt)

    async def list_sources(self) -> dict[str, Any]:
        return (await self.refresh()).to_dict()

    def _source(self, source_id: str) -> InstructionSource:
        source = next((item for item in self._snapshot.sources if item.id == source_id), None)
        if source is None:
            raise ProjectInstructionError("PROJECT_INSTRUCTION_UNKNOWN_SOURCE", "Unknown instruction source ID")
        return source

    async def read_source(self, source_id: str) -> dict[str, Any]:
        async with self._lock:
            await self._refresh_locked()
            source = self._source(source_id)
            return {**source.to_dict(include_content=True), "diagnostics": [error.to_dict()
                    for error in self._snapshot.diagnostics if error.source_id == source_id
                    or error.target in {str(source.path), str(source.canonical_path)}]}

    async def write_source(self, source_id: str, content: str, *, expected_revision: str | None) -> dict[str, Any]:
        if not isinstance(content, str):
            raise ProjectInstructionError("PROJECT_INSTRUCTION_CONTENT", "Instruction content must be text")
        try:
            raw = content.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ProjectInstructionError("PROJECT_INSTRUCTION_ENCODING", "Instruction source must contain valid UTF-8") from error
        if len(raw) > MAX_INSTRUCTION_FILE_BYTES:
            raise ProjectInstructionError("PROJECT_INSTRUCTION_SIZE_LIMIT", "Instruction source exceeds 64 KiB")
        async with self._lock:
            if self._dirty:
                await self._refresh_locked()
            source = self._source(source_id)
            if not source.editable:
                raise ProjectInstructionError("PROJECT_INSTRUCTION_READ_ONLY", "Instruction source is read-only")
            written: SettingsWrite | None = None

            def persist() -> None:
                nonlocal written
                path = source.canonical_path or source.path
                roots = (self.user_root,) if source.scope == "user" else self.allowed_roots

                def check_target() -> None:
                    if (source.path.resolve() != path or path.parent.resolve() != path.parent
                            or not any(_within(path, root) for root in roots)):
                        raise ProjectInstructionConflict("Instruction source target changed or left its allowed roots")

                check_target()
                with _settings_lock(path):
                    check_target()
                    try:
                        status = path.stat()
                        if not stat.S_ISREG(status.st_mode):
                            raise ProjectInstructionConflict("Instruction source is no longer a regular file")
                        previous = _read_source_bytes(path, status)
                    except FileNotFoundError:
                        previous = None
                    if previous is not None and len(previous) > MAX_INSTRUCTION_FILE_BYTES:
                        raise ProjectInstructionConflict("Instruction source exceeded its size limit")
                    revision = _digest(previous) if previous is not None else None
                    if revision != expected_revision:
                        raise ProjectInstructionConflict("Instruction source changed; reload before editing")
                    check_target()
                    identity = _write_bytes(path, raw)
                    written = SettingsWrite(path, previous, raw, identity)

            self._dirty = True
            try:
                await run_session_io(persist)
            except asyncio.CancelledError as error:
                cancellation = error
                previous_links = (error.__cause__, error.__context__)
            except BaseException as error:
                if written is not None:
                    try:
                        await run_session_io(written.rollback)
                    except SettingsConflictError as cleanup_error:
                        raise ProjectInstructionConflict(str(cleanup_error)) from cleanup_error
                if isinstance(error, SettingsConflictError):
                    raise ProjectInstructionConflict(str(error)) from error
                if isinstance(error, OSError):
                    raise ProjectInstructionError("PROJECT_INSTRUCTION_WRITE_FAILED", str(error)) from error
                raise
            else:
                return replace(source, revision=_digest(raw), active=True, content=content).to_dict(include_content=True)

            if written is not None:
                try:
                    await run_session_io(written.rollback)
                except BaseException as cleanup_error:
                    _link_cleanup_diagnostics(cancellation, cleanup_error, previous_links)
                    raise cancellation from cleanup_error
            raise cancellation


_CURRENT_INSTRUCTIONS: ContextVar[ProjectInstructionRuntime | None] = ContextVar("project_instructions", default=None)
_REQUEST_INSTRUCTIONS: ContextVar[tuple[ProjectInstructionRuntime, str] | None] = ContextVar(
    "project_instruction_request", default=None,
)


@contextmanager
def bind_project_instructions(runtime: ProjectInstructionRuntime | None) -> Iterator[None]:
    token = _CURRENT_INSTRUCTIONS.set(runtime)
    try:
        yield
    finally:
        _CURRENT_INSTRUCTIONS.reset(token)


def current_project_instructions() -> ProjectInstructionRuntime | None:
    return _CURRENT_INSTRUCTIONS.get()


async def activate_project_instructions(path: str | Path, *, is_directory: bool = False,
                                        for_write: bool = False) -> InstructionActivation | None:
    runtime = current_project_instructions()
    if runtime is None:
        return None
    return await runtime.activate_authorized_path(path, is_directory=is_directory, for_write=for_write)


async def project_request_messages(messages: Sequence[Message], *,
                                   runtime: ProjectInstructionRuntime | None = None) -> list[Message]:
    runtime = runtime or current_project_instructions()
    if runtime is None:
        return list(messages)
    snapshot = await runtime.snapshot_for_request()
    return project_instruction_messages(messages, snapshot.prompt)


def project_instruction_messages(messages: Sequence[Message], prompt: str, *,
                                 preserve_positions: bool = False) -> list[Message]:
    """Project one instruction block across the complete system-message group."""
    from .project_context import PROJECT_INSTRUCTIONS_START, replace_project_instruction_block
    from .schema import Message

    result = list(messages)
    system_indices = [index for index, message in enumerate(result) if message.role == "system"]
    if not system_indices:
        return ([Message(role="system", content=replace_project_instruction_block("", prompt)), *result]
                if prompt and not preserve_positions else result)

    def texts(message: Message) -> list[str]:
        if isinstance(message.content, str):
            return [message.content]
        return [block["text"] for block in message.content
                if block.get("type") == "text" and isinstance(block.get("text"), str)]

    target = next((index for index in system_indices
                   if any(PROJECT_INSTRUCTIONS_START in text for text in texts(result[index]))), system_indices[0])
    removed: set[int] = set()
    for index in system_indices:
        message = result[index]
        if isinstance(message.content, str):
            content = replace_project_instruction_block(message.content, prompt if index == target else None)
        else:
            content = list(message.content)
            text_indices = [position for position, block in enumerate(content)
                            if block.get("type") == "text" and isinstance(block.get("text"), str)]
            block_target = next((position for position in text_indices
                                 if PROJECT_INSTRUCTIONS_START in content[position]["text"]),
                                text_indices[0] if text_indices else None)
            if block_target is None and index == target and prompt:
                content.append({"type": "text", "text": replace_project_instruction_block("", prompt)})
            for position in text_indices:
                content[position] = {**content[position], "text": replace_project_instruction_block(
                    content[position]["text"], prompt if index == target and position == block_target else None,
                )}
            if not prompt:
                content = [projected for original, projected in zip(message.content, content)
                           if not (original.get("type") == "text"
                                   and PROJECT_INSTRUCTIONS_START in original.get("text", "")
                                   and projected.get("text") == "")]
        if not preserve_positions and not content and any(
            PROJECT_INSTRUCTIONS_START in text for text in texts(message)
        ):
            removed.add(index)
            continue
        if content != message.content:
            result[index] = message.model_copy(update={"content": content})
    return [message for index, message in enumerate(result) if index not in removed]
