"""Terminal navigation over the canonical append-only SessionLog."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import shutil
import stat
from typing import Any, Iterator
from uuid import uuid4

from .session_history import effective_events, revise_agent_history
from .session_log import (
    SessionLog, SessionLogCorrupted, SessionLogInUseError, SessionOpenResult,
    _acquire_writer_lock, _release_writer_lock,
    default_session_root, run_session_write,
)
from .session_projection import SessionProjection
from .settings_store import _link_cleanup_diagnostics


class SessionConfigurationBusyError(RuntimeError):
    code = "SESSION_BUSY"


def session_configuration_idle(session) -> bool:
    return not (session.turn_active or session.run_handle.is_active
                or getattr(session, "_preparing_input", False)
                or getattr(session, "_prompt_in_progress", False)
                or getattr(session, "_history_edit_in_progress", False)
                or getattr(session, "_closed", False) or getattr(session, "_closing", False))


@asynccontextmanager
async def session_configuration_change(session):
    if not hasattr(session, "_host_configuration_lock"):
        session._host_configuration_lock = asyncio.Lock()
    async with session._host_configuration_lock:
        if not session_configuration_idle(session):
            raise SessionConfigurationBusyError("Change session configuration after the active turn has finished")
        session._host_configuration_busy = True
        try:
            yield
        finally:
            session._host_configuration_busy = False


async def manage_session_rules(session, namespace: str, action="list", *,
                               entry_id=None, expected_fingerprint=None,
                               rule_action=None, rule_text=None, scope=None):
    if namespace not in {"permissions", "hooks"}:
        raise ValueError("Unknown project configuration component")
    runtime = session.permission_rules if namespace == "permissions" else session.command_hooks
    if action == "list":
        return runtime.list()
    async with session_configuration_change(session):
        arguments = {"entry_id": entry_id, "expected_fingerprint": expected_fingerprint,
                     "is_idle": lambda: session_configuration_idle(session)}
        if namespace == "permissions" and action in {"add", "delete"}:
            arguments.update(rule_action=rule_action, rule_text=rule_text, scope=scope)
        result = await runtime.manage(action, **arguments)
        if namespace == "hooks":
            session.agent._bind_project_hook_options()
        return result


def project_service_snapshot(session):
    approvals = session.project_approvals.rebind()
    hooks = session.command_hooks.rebind(session.agent.session_id)
    hooks.approvals = approvals
    snapshot = {"workspace": str(session.agent.workspace_dir.resolve()), "approvals": approvals,
                "permissions": session.permission_rules.rebind(approvals), "hooks": hooks,
                "instructions": session.project_instructions.rebind(),
                "mcp": session.project_mcp.rebind(session.agent.session_id, approvals) if session.project_mcp else None}
    if directories := getattr(session, "directory_permissions", None):
        snapshot["directories"] = directories.snapshot
    return snapshot


async def manage_project_instructions(session, action="list", *, source_id=None, content=None,
                                      expected_revision=None):
    runtime = session.project_instructions
    if action == "list":
        return await runtime.list_sources()
    if action == "read":
        return await runtime.read_source(source_id)
    if action != "write":
        raise ValueError("Unknown project instruction operation")
    async with session_configuration_change(session):
        return await runtime.write_source(source_id, content, expected_revision=expected_revision)


async def manage_session_mcp_project(session, action="status", *, name=None, expected_fingerprint=None):
    if action == "status":
        return session.project_mcp.list()
    async with session_configuration_change(session):
        result = await session.project_mcp.manage(action, name=name, expected_fingerprint=expected_fingerprint,
                                                is_idle=lambda: session_configuration_idle(session))
        session.agent._bind_project_mcp()
        return result


async def manage_session_mcp_config(session, action="list", *, scope="user", name=None, config=None):
    from .mcp_configuration import amanage_mcp_configuration
    arguments = {"scope": scope, "name": name, "config": config,
                 "protected_names": session.project_mcp.protected_names()}
    if action in {"list", "get"}:
        return await amanage_mcp_configuration(session.agent.workspace_dir, action, **arguments)
    async with session_configuration_change(session):
        return await amanage_mcp_configuration(session.agent.workspace_dir, action, **arguments)


@dataclass(frozen=True)
class SessionInfo:
    session_id: str
    title: str
    cwd: str
    created_at: int
    updated_at: int
    turns: int
    agent: str
    model: str | None
    path: Path

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "path": str(self.path)}


# 会话列表预览的固定上限：最近的消息条数与单条消息的字符数
PREVIEW_MESSAGE_LIMIT = 6
PREVIEW_TEXT_LIMIT = 200


@dataclass(frozen=True)
class SessionEntry:
    """会话列表条目：现有 SessionInfo、消息数、最近的用户与助手消息预览，以及标题与用户消息正文。"""

    info: SessionInfo
    message_count: int
    preview: tuple[tuple[str, str], ...]
    search_text: str


def _metadata(events: list[dict[str, Any]]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for event in effective_events(events):
        if event["type"] == "cli/metadata":
            values.update(event["data"])
    return values


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(block.get("text", "") for block in content if isinstance(block, dict))
    return ""


def normalized_cwd(workspace: str | Path) -> str:
    """会话目录的比较键：与日志头中的 cwd 同一形式。"""

    return os.path.normcase(os.path.abspath(os.fspath(workspace)))


def _user_texts(active: list[dict[str, Any]]) -> list[str]:
    """生效事件中的用户提示正文；运行时注入的消息不计。"""

    texts: list[str] = []
    for event in active:
        if event.get("type") != "user/message":
            continue
        data = event.get("data")
        if not isinstance(data, dict) or data.get("source") == "runtime":
            continue
        texts.append(_text(data.get("content")))
    return texts


def _title(metadata: dict[str, Any], user_texts: list[str], session_id: str) -> str:
    """标题取元数据或首条用户提示摘要。"""

    return metadata.get("title") or next((text[:80] for text in user_texts if text), session_id)


def _messages(active: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """生效事件中的用户与助手消息文本，按时间顺序；运行时注入的用户消息与空文本不计。"""

    messages: list[tuple[str, str]] = []
    for event in active:
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        if event.get("type") == "user/message" and data.get("source") != "runtime":
            role, content = "user", data.get("content")
        elif event.get("type") == "assistant/message":
            # 会话日志是外部输入：助手事件缺少 message 字段时按无文本消息处理
            message = data.get("message")
            role = "assistant"
            content = message.get("content") if isinstance(message, dict) else None
        else:
            continue
        text = _text(content)
        if text:
            messages.append((role, text))
    return messages


class SessionService:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_session_root()
        self.trash_root = self.root / ".trash"

    def _path(self, session_id: str, *, deleted: bool = False) -> Path:
        root = self.trash_root if deleted else self.root
        return root / sha256(session_id.encode("utf-8")).hexdigest() / "session.jsonl"

    @staticmethod
    def _snapshot(path: Path, *, cwd: str | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with path.open("rb") as handle:
            try:
                header = json.loads(handle.readline())
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise SessionLogCorrupted(f"Invalid session header: {path.parent.name!r}") from error
            if (not isinstance(header, dict) or header.get("type") != "session"
                    or not isinstance(header.get("id"), str) or not isinstance(header.get("cwd"), str)):
                raise SessionLogCorrupted(f"Invalid session header: {path.parent.name!r}")
            if cwd is not None and header["cwd"] != cwd:
                return header, []
            events = []
            for number, line in enumerate(handle, start=2):
                if not line.endswith(b"\n"):
                    break
                try:
                    events.append(json.loads(line))
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise SessionLogCorrupted(
                        f"Cannot read session {header['id']!r}: invalid JSON at line {number}"
                    ) from error
        return header, events

    @staticmethod
    def _info(path: Path, header: dict[str, Any], events: list[dict[str, Any]]) -> SessionInfo:
        """会话摘要：标题取元数据或首条用户提示；不读取助手消息正文。"""

        active = effective_events(events)
        metadata = _metadata(events)
        user_texts = _user_texts(active)
        return SessionService._session_info(
            path, header, events, active, metadata, _title(metadata, user_texts, header["id"]))

    @staticmethod
    def _session_info(
        path: Path, header: dict[str, Any], events: list[dict[str, Any]],
        active: list[dict[str, Any]], metadata: dict[str, Any], title: str,
    ) -> SessionInfo:
        return SessionInfo(
            session_id=header["id"], title=title, cwd=header["cwd"],
            created_at=header["createdAt"],
            updated_at=events[-1]["time"] if events else header["createdAt"],
            turns=sum(event["type"] == "turn/start" for event in active),
            agent=metadata.get("agent", "original"), model=metadata.get("model"), path=path,
        )

    @staticmethod
    def _entry(
        path: Path, header: dict[str, Any], events: list[dict[str, Any]], *, with_preview: bool,
    ) -> SessionEntry:
        """列表条目：摘要之外给出消息数、最近消息预览与搜索文本。"""

        active = effective_events(events)
        metadata = _metadata(events)
        if with_preview:
            messages = _messages(active)
            user_texts = [text for role, text in messages if role == "user"]
            message_count = len(messages)
            preview = tuple((role, text[:PREVIEW_TEXT_LIMIT])
                            for role, text in messages[-PREVIEW_MESSAGE_LIMIT:])
        else:
            user_texts = _user_texts(active)
            message_count = 0
            preview = ()
        title = _title(metadata, user_texts, header["id"])
        return SessionEntry(
            info=SessionService._session_info(path, header, events, active, metadata, title),
            message_count=message_count,
            preview=preview,
            search_text="\n".join((title, *user_texts)),
        )

    def _entries(
        self, root: Path, *, workspace: str | Path | None, query: str, limit: int | None,
        with_preview: bool,
    ) -> list[SessionEntry]:
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("Session list limit must be positive")
        cwd = normalized_cwd(workspace) if workspace is not None else None
        matches = []
        needle = query.casefold()
        for path in root.glob("*/session.jsonl"):
            try:
                header, events = self._snapshot(path, cwd=cwd)
            except FileNotFoundError:
                continue
            except SessionLogCorrupted as error:
                # 仅在枚举时跳过整份坏日志；直接打开和生命周期操作仍须严格失败。
                logging.getLogger(__name__).warning("%s", error)
                continue
            if cwd is not None and header["cwd"] != cwd:
                continue
            entry = self._entry(path, header, events, with_preview=with_preview)
            if needle and needle not in "\n".join((entry.info.session_id, entry.search_text)).casefold():
                continue
            matches.append(entry)
        matches.sort(key=lambda entry: (entry.info.updated_at, entry.info.session_id), reverse=True)
        return matches if limit is None else matches[:limit]

    def entries(
        self, *, workspace: str | Path | None = None, query: str = "", limit: int | None = None,
    ) -> list[SessionEntry]:
        """会话列表条目：在 SessionInfo 之外提供消息数、最近消息预览与搜索文本；默认不限条数。"""

        return self._entries(self.root, workspace=workspace, query=query, limit=limit,
                             with_preview=True)

    def list(
        self, *, workspace: str | Path | None = None, query: str = "", limit: int = 50,
    ) -> list[SessionInfo]:
        """会话列表：只读摘要信息，不提取消息正文。"""

        return [entry.info for entry in self._entries(self.root, workspace=workspace, query=query,
                                                      limit=limit, with_preview=False)]

    def deleted(
        self, *, workspace: str | Path | None = None, query: str = "", limit: int = 50,
    ) -> list[SessionInfo]:
        """回收站会话列表：只读摘要信息，不提取消息正文。"""

        return [entry.info for entry in self._entries(self.trash_root, workspace=workspace,
                                                      query=query, limit=limit, with_preview=False)]

    def exists(self, session_id: str, *, include_deleted: bool = False) -> bool:
        return self._path(session_id).is_file() or include_deleted and self._path(session_id, deleted=True).is_file()

    def search(self, query: str, *, workspace: str | Path | None = None, limit: int = 50) -> list[SessionInfo]:
        return self.list(workspace=workspace, query=query, limit=limit)

    def latest(self, workspace: str | Path | None = None) -> str | None:
        sessions = self.list(workspace=workspace, limit=1)
        return sessions[0].session_id if sessions else None

    def resolve(self, value: str, *, workspace: str | Path | None = None) -> str:
        if self._path(value).is_file():
            return value
        matches = [info.session_id for info in self.list(workspace=workspace, limit=10000)
                   if info.session_id.startswith(value)]
        if len(matches) != 1:
            raise ValueError("Session prefix is ambiguous" if matches else f"Unknown session: {value}")
        return matches[0]

    def _resolve_deleted(self, value: str) -> str:
        if self._path(value, deleted=True).is_file():
            return value
        matches = [info.session_id for info in self.deleted(limit=10000) if info.session_id.startswith(value)]
        if len(matches) != 1:
            raise ValueError("Deleted session prefix is ambiguous" if matches else f"Unknown deleted session: {value}")
        return matches[0]

    def info(self, session_id: str, *, deleted: bool = False) -> SessionInfo:
        session_id = self._resolve_deleted(session_id) if deleted else self.resolve(session_id)
        path = self._path(session_id, deleted=deleted)
        header, events = self._snapshot(path)
        if header["id"] != session_id:
            raise ValueError("Session log id does not match requested session")
        return self._info(path, header, events)

    @staticmethod
    def _reject_link(path: Path) -> None:
        try:
            attributes = path.lstat()
        except FileNotFoundError:
            return
        if (stat.S_ISLNK(attributes.st_mode)
                or getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f"Session lifecycle cannot traverse a symbolic link or junction: {path}")

    @contextmanager
    def _lifecycle_locks(self, session_id: str) -> Iterator[tuple[Path, Path]]:
        self._reject_link(self.trash_root)
        directories = (self._path(session_id).parent, self._path(session_id, deleted=True).parent)
        with ExitStack() as locks:
            for directory in directories:
                self._reject_link(directory)
                directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                self._reject_link(directory / ".writer.lock")
                handle = _acquire_writer_lock(directory / ".writer.lock")
                locks.callback(_release_writer_lock, handle)
            yield directories

    @staticmethod
    def _contents(directory: Path) -> list[Path]:
        return sorted((entry for entry in directory.iterdir() if entry.name != ".writer.lock"),
                      key=lambda entry: (entry.name == "session.jsonl", entry.name))

    def _move_session(self, source: Path, target: Path, session_id: str) -> SessionInfo:
        path = source / "session.jsonl"
        self._reject_link(path)
        header, events = self._snapshot(path)
        if header["id"] != session_id:
            raise ValueError("Session log id does not match requested session")
        if self._contents(target):
            raise FileExistsError(f"The target already contains session data: {session_id}")
        moved: list[Path] = []
        try:
            for entry in self._contents(source):
                entry.rename(target / entry.name)
                moved.append(entry)
        except BaseException:
            for entry in reversed(moved):
                (target / entry.name).rename(entry)
            raise
        return replace(self._info(path, header, events), path=target / "session.jsonl")

    def delete(self, session_id: str, *, active_session_id: str | None = None) -> SessionInfo:
        session_id = self.resolve(session_id)
        if session_id == active_session_id:
            raise SessionLogInUseError("Cannot delete the current session; open a new session first")
        with self._lifecycle_locks(session_id) as (active, deleted):
            return self._move_session(active, deleted, session_id)

    def restore(self, session_id: str) -> SessionInfo:
        session_id = self._resolve_deleted(session_id)
        with self._lifecycle_locks(session_id) as (active, deleted):
            return self._move_session(deleted, active, session_id)

    def purge(self, session_id: str) -> None:
        session_id = self._resolve_deleted(session_id)
        with self._lifecycle_locks(session_id) as (_, deleted):
            self._reject_link(deleted / "session.jsonl")
            header, _ = self._snapshot(deleted / "session.jsonl")
            if header["id"] != session_id:
                raise ValueError("Session log id does not match requested session")
            for entry in self._contents(deleted):
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()

    def open(self, session_id: str, *, cwd: str | Path | None = None) -> SessionLog:
        session_id = self.resolve(session_id)
        if cwd is None:
            header, _ = self._snapshot(self._path(session_id))
            cwd = header["cwd"]
        return SessionLog.open(self.root, session_id=session_id, cwd=cwd)

    def open_or_create(
        self, session_id: str, *, cwd: str | Path, origin: str | None = None,
        prepare_resume: bool = True,
    ) -> SessionOpenResult:
        try:
            return SessionLog.open_or_create(
                self.root, session_id=session_id, cwd=cwd, origin=origin,
                prepare_resume=prepare_resume,
            )
        except SessionLogCorrupted:
            active = self._path(session_id).parent
            deleted = self._path(session_id, deleted=True).parent
            self._reject_link(self.trash_root)
            for directory in (active, deleted):
                self._reject_link(directory)
                self._reject_link(directory / ".writer.lock")
                if not (directory / ".writer.lock").is_file() or self._contents(directory):
                    raise
            # Purge leaves both lock inodes in place. Keep the archive slot
            # locked while native creation obtains the active writer lock.
            handle = _acquire_writer_lock(deleted / ".writer.lock")
            try:
                if self._contents(active) or self._contents(deleted):
                    raise
                log = SessionLog.create(self.root, session_id=session_id, cwd=cwd, origin=origin)
            finally:
                _release_writer_lock(handle)
            return SessionOpenResult(log=log, resumed=False)

    load = open

    @contextmanager
    def _opened(self, value: str | SessionLog) -> Iterator[SessionLog]:
        if isinstance(value, SessionLog):
            yield value
        else:
            log = self.open(value)
            try:
                yield log
            finally:
                log.close()

    @staticmethod
    def metadata(log: SessionLog) -> dict[str, Any]:
        return _metadata(list(log.events))

    @staticmethod
    def record_metadata(log: SessionLog, values: dict[str, Any]) -> None:
        current = SessionService.metadata(log)
        changed = {key: value for key, value in values.items() if current.get(key) != value}
        if changed:
            log.append("cli/metadata", changed, ignorable=True)
            log.flush()

    def rename(self, session_id: str | SessionLog, title: str) -> None:
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Session title cannot be empty")
        with self._opened(session_id) as log:
            self.record_metadata(log, {"title": title.strip()})

    def fork(
        self, session_id: str | SessionLog, *, new_id: str | None = None,
        through_turn: int | None = None,
    ) -> str:
        with self._opened(session_id) as source:
            source.flush()
            events = list(source.events)
            active = effective_events(events)
            starts = [event for event in active if event["type"] == "turn/start"]
            if through_turn is not None:
                if type(through_turn) is not int or through_turn < 0:
                    raise ValueError("through_turn must be a nonnegative turn number")
                if through_turn == 0:
                    end = starts[0]["seq"] if starts else len(events)
                else:
                    ended = [event for event in active if event["type"] == "turn/end"
                             and event["data"].get("turn") == through_turn]
                    if not ended:
                        raise ValueError(f"No completed turn {through_turn}")
                    end = ended[-1]["seq"] + 1
                    # 终端在收到已落盘的 turn/end 后追加展示数据，指定末轮的分支也要保留。
                    if end < len(events) and events[end]["type"] == "cli/turn-metrics":
                        end += 1
                events = events[:end]
            elif starts and not any(event["type"] == "turn/end"
                                    and event["data"].get("turn") == starts[-1]["data"].get("turn")
                                    for event in active):
                raise RuntimeError("Finish or resume the active turn before forking")
            target_id = new_id or uuid4().hex
            target = SessionLog.create(
                self.root, session_id=target_id, cwd=source.header["cwd"],
                parent_session=source.header["id"], origin="cli-fork",
            )
            try:
                from .mcp_input_resources import copy_session_resources
                events = copy_session_resources(source, target, events)
                for event in events:
                    target.append(
                        event["type"], event["data"], surface_op=event.get("surfaceOp"),
                        source_event_seqs=event.get("sourceEventSeqs"),
                        ignorable=event.get("ignorable", False), timestamp_ms=event["time"],
                    )
                for directory in ("images", "skill-references"):
                    original = source.path.parent / directory
                    if original.is_dir():
                        shutil.copytree(original, target.path.parent / directory)
                target.replay()
                self.record_metadata(target, {"forked_from": source.header["id"], "extra_allowed_directories": []})
                target.flush()
            finally:
                target.close()
        return target_id

    async def rewind(self, log_or_session: Any, turns: int = 1) -> SessionProjection:
        if isinstance(log_or_session, (str, SessionLog)):
            return await self._rewind(log_or_session, turns)
        if type(turns) is not int or turns < 1:
            raise ValueError("Rewind turns must be positive")
        if log_or_session.turn_active or log_or_session.run_handle.is_active:
            raise RuntimeError("Finish the active turn before rewinding")
        await self.checkpoints(log_or_session, action="restore", mode="conversation", turns=turns)
        return log_or_session.agent.session_log.replay()

    async def _rewind(self, log_or_session: Any, turns: int, *, on_activated=None) -> SessionProjection:
        if type(turns) is not int or turns < 1:
            raise ValueError("Rewind turns must be positive")
        session = None if isinstance(log_or_session, (str, SessionLog)) else log_or_session
        if session is not None and (session.turn_active or session.run_handle.is_active):
            raise RuntimeError("Finish the active turn before rewinding")
        value = session.agent.session_log if session is not None else log_or_session
        with self._opened(value) as log:
            active = effective_events(list(log.events))
            starts = [event for event in active if event["type"] == "turn/start"]
            if turns > len(starts):
                raise ValueError(f"Only {len(starts)} turns are available to rewind")
            target = starts[-turns]
            target_index = active.index(target)
            previous_end = next((index for index in reversed(range(target_index))
                                 if active[index]["type"] == "turn/end"), -1)
            target_index = next((index for index in range(previous_end + 1, target_index)
                                 if active[index]["type"] == "turn/binding"
                                 or active[index]["type"] == "user/message"
                                 and active[index]["data"].get("source", "user") == "user"), target_index)
            cutoff = active[target_index - 1]["seq"] if target_index else -1
            revision_id = uuid4().hex
            revision = {
                "revision_id": revision_id, "previous_revision_id": log.current_revision(),
                "restore_through_seq": cutoff, "target_turn_id": str(target["data"].get("turn", "")),
                "turn_id": revision_id, "prompt_fingerprint": "", "reason": "cli-rewind",
            }
            if session is not None:
                await revise_agent_history(session.agent, revision, on_activated=on_activated)
            else:
                from .kernel.tool_messages import validate_tool_history

                projection = log.replay(through_seq=cutoff)
                validate_tool_history(projection.messages)

                def commit() -> None:
                    log.append("history/revise", revision)
                    log.flush()

                await run_session_write(log, commit)
            projection = log.replay()
        return projection

    async def checkpoints(self, log_or_session: Any, action="list", *, mode="code", turns=1) -> dict[str, Any]:
        from .file_checkpoints import FileCheckpointStore, CheckpointError

        if action not in {"list", "restore"} or mode not in {"code", "conversation", "both"}:
            raise ValueError("Invalid checkpoint action or mode")
        session = None if isinstance(log_or_session, (str, SessionLog)) else log_or_session
        value = session.agent.session_log if session is not None else log_or_session
        source_attempted_revision = None

        def restore_sources():
            nonlocal source_attempted_revision
            source_attempted_revision = session.agent.session_log.current_revision()
            session._restore_user_source_text()

        async def operate(log):
            if action == "restore" and mode == "conversation":
                await self._rewind(session if session is not None else log, turns,
                                   on_activated=restore_sources if session is not None else None)
                return {"session_id": log.header["id"], "mode": mode, "state": "restored",
                        "revision_id": log.current_revision(), "checkpoint_ids": [], "target_turn": None,
                        "files": [], "conflicts": [], "warnings": []}
            store = getattr(session, "code_checkpoints", None) if session is not None else None
            if store is None:
                store = FileCheckpointStore(log, log.header["cwd"])
                await store.load(agent=session.agent if session is not None else None)
            if action == "list":
                return await store.list()
            try:
                plan = await store.prepare_restore(mode=mode, turns=turns,
                                                   agent=session.agent if session is not None else None)
                if session is not None and plan.prepared_history is not None:
                    plan.prepared_history.on_activated = restore_sources
                return await store.restore(plan, agent=session.agent if session is not None else None)
            except CheckpointError as error:
                state = "conflicted" if error.paths or error.code == "HISTORY_CONFLICT" else "unavailable"
                return {"session_id": log.header["id"], "mode": mode,
                        "state": "recovery_required" if error.code == "RECOVERY_REQUIRED" else state,
                        "code": error.code, "checkpoint_ids": [], "target_turn": None,
                        "revision_id": log.current_revision(), "files": [],
                        "conflicts": [{"path": path, "code": error.code} for path in error.paths],
                        "warnings": [str(error)]}

        if session is not None and action == "restore":
            async with session_configuration_change(session):
                with self._opened(value) as log:
                    previous_revision = log.current_revision()
                    primary_error = None
                    try:
                        result = await operate(log)
                    except BaseException as error:
                        primary_error = error
                        previous_links = (error.__cause__, error.__context__)
                    if (mode != "code" and not log.failed and log.current_revision() != previous_revision
                            and source_attempted_revision != log.current_revision()):
                        try:
                            restore_sources()
                        except BaseException as source_error:
                            if primary_error is not None:
                                if isinstance(primary_error, Exception) and not isinstance(source_error, Exception):
                                    _link_cleanup_diagnostics(source_error, primary_error,
                                                              (source_error.__cause__, source_error.__context__))
                                    raise source_error from primary_error
                                _link_cleanup_diagnostics(primary_error, source_error, previous_links)
                                raise primary_error from source_error
                            if isinstance(source_error, Exception) and result["state"] == "recovery_required":
                                result["warnings"].append("USER_SOURCE_RESTORE_FAILED: " + str(source_error)[:200])
                            else:
                                raise
                    if primary_error is not None:
                        raise primary_error
                    return result
        with self._opened(value) as log:
            return await operate(log)

    def export_text(self, session_id: str | SessionLog) -> str:
        """文件与剪贴板使用相同的 Markdown 导出，不将剪贴板副本落盘。"""

        with self._opened(session_id) as log:
            metadata = self.metadata(log)
            lines = [f"# {metadata.get('title') or log.header['id']}", "",
                     f"Session: `{log.header['id']}`", f"Workspace: `{log.header['cwd']}`", ""]
            for _, message, _ in log.history_messages():
                label = f"{message.role}: {message.name}" if message.name else message.role
                lines.extend((f"## {label}", "", _text(message.content), ""))
                if message.tool_calls:
                    calls = [call.model_dump(mode="json") for call in message.tool_calls]
                    lines.extend(("```json", json.dumps(calls, ensure_ascii=False, indent=2), "```", ""))
        return "\n".join(lines)

    def export(
        self, session_id: str | SessionLog, destination: str | Path, *, format: str = "markdown",
    ) -> Path:
        if format not in ("markdown", "json"):
            raise ValueError("Session export format must be markdown or json")
        destination = Path(destination)
        if format == "markdown":
            markdown = self.export_text(session_id)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(markdown, encoding="utf-8")
            return destination
        from .cli_settings import write_json

        with self._opened(session_id) as log:
            metadata = self.metadata(log)
            messages = [message for _, message, _ in log.history_messages()]
            document = {
                "session_id": log.header["id"], "cwd": log.header["cwd"],
                "metadata": metadata,
                "messages": [message.model_dump(mode="json", exclude_none=True) for message in messages],
            }
        write_json(destination, document)
        return destination


async def append_shell_message(session: Any, content: str) -> None:
    """把 shell 结果作为普通用户消息写入会话历史。"""
    from .schema import Message

    agent = session.agent
    message = Message(role="user", content=content)

    def append() -> None:
        agent._restore_session_surface_after_replay_failure()
        original_messages = list(agent.messages)
        agent.messages.append(message)
        if agent.session_log is not None:
            try:
                agent._persist_unlogged_messages(turn=agent._next_session_turn(), step=None)
                agent.session_log.flush()
            except BaseException:
                agent.messages[:] = original_messages
                agent._session_surface_replay_failed = True
                raise

    await run_session_write(agent.session_log, append)
