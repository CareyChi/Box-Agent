from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.kernel.tool_messages import validate_tool_history
from box_agent.events import DoneEvent, ErrorEvent, StopReason
from box_agent.image_store import SessionImageStore
from box_agent.schema import FunctionCall, Message, StreamEvent, ToolCall
from box_agent import session_control
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog, SessionLogCorrupted, SessionLogInUseError, SessionLogWorkspaceMismatch


def add_turn(log, number, text, *, paired=False):
    log.append("user/message", {"role": "user", "content": text}, surface_op="append")
    log.append("turn/start", {"turn": number})
    if paired:
        call = ToolCall(id=f"call-{number}", type="function", function=FunctionCall(name="read", arguments={}))
        messages = [Message(role="assistant", content="", tool_calls=[call]),
                    Message(role="tool", content="evidence", name="read", tool_call_id=call.id)]
        for message in messages:
            kind = "assistant/message" if message.role == "assistant" else "tool/result"
            log.append(kind, {"turn": number, "step": 1, "message": message.model_dump(mode="json")}, surface_op="append")
    log.append("assistant/message", {"turn": number, "step": 1, "message": {"role": "assistant", "content": "done"}}, surface_op="append")
    log.append("turn/end", {"turn": number, "reason": "completed"})
    log.flush()


def test_inventory_search_rename_and_metadata_use_one_log(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="visible", cwd=tmp_path)) as log:
        add_turn(log, 1, "Find context evidence")
        service.rename(log, "Research session")
        service.record_metadata(log, {"agent": "hybrid", "model": "fixture"})
        info, = service.list(workspace=tmp_path)
        assert service.info("visible") == info
        assert service.info("visi") == info
        assert (info.title, info.turns, info.agent, info.model) == ("Research session", 1, "hybrid", "fixture")
        assert service.search("context")[0].session_id == "visible"
        assert service.latest() == "visible"
        assert service.resolve("visi") == "visible"
        count = log.event_count
        service.record_metadata(log, {"agent": "hybrid"})
        assert log.event_count == count
    with closing(service.open("visible", cwd=tmp_path)) as log:
        assert service.metadata(log)["title"] == "Research session"
    with pytest.raises(SessionLogWorkspaceMismatch):
        service.open("visible", cwd=tmp_path / "other")


def test_entries_add_message_count_and_bounded_preview_without_changing_info(tmp_path):
    service = SessionService(tmp_path / "sessions")
    long_prompt = "Third prompt " + "x" * 300
    with closing(SessionLog.create(service.root, session_id="listed", cwd=tmp_path)) as log:
        add_turn(log, 1, "First prompt")
        add_turn(log, 2, "Second prompt")
        log.append("user/message", {"role": "user", "content": "runtime note", "source": "runtime"},
                   surface_op="append")
        add_turn(log, 3, long_prompt)
        service.rename(log, "Named session")
        entry, = service.entries(workspace=tmp_path)
    # SessionInfo 字段与 /session list 输出不变
    assert service.list(workspace=tmp_path) == [entry.info]
    assert entry.info == service.info("listed")
    # 消息数只计用户与助手消息；预览取最近 6 条，单条截断到固定长度
    assert entry.message_count == 6
    assert entry.preview == (
        ("user", "First prompt"), ("assistant", "done"),
        ("user", "Second prompt"), ("assistant", "done"),
        ("user", long_prompt[:200]), ("assistant", "done"),
    )
    # 搜索文本是标题与用户消息正文，不含运行时注入的消息
    assert entry.search_text == "\n".join(("Named session", "First prompt", "Second prompt", long_prompt))


def test_entries_cover_every_session_while_session_list_keeps_its_limit(tmp_path):
    """选择器条目覆盖范围内全部会话；`/session list` 的条数行为不变。"""

    service = SessionService(tmp_path / "sessions")
    base = 1_700_000_000_000
    for index in range(55):
        with closing(SessionLog.create(
                service.root, session_id=f"many-{index:02d}", cwd=tmp_path)) as log:
            timestamp = base - index * 1000
            log.append("user/message", {"role": "user", "content": f"prompt {index}"},
                       surface_op="append", timestamp_ms=timestamp)
            log.append("turn/start", {"turn": 1}, timestamp_ms=timestamp)
            log.append("assistant/message",
                       {"turn": 1, "step": 1, "message": {"role": "assistant", "content": "done"}},
                       surface_op="append", timestamp_ms=timestamp)
            log.append("turn/end", {"turn": 1, "reason": "completed"}, timestamp_ms=timestamp)
            log.flush()
    entries = service.entries(workspace=tmp_path)
    assert len(entries) == 55
    assert entries[0].info.session_id == "many-00"
    assert entries[-1].info.session_id == "many-54"
    # /session list 仍按 50 条截断
    assert len(service.list(workspace=tmp_path)) == 50


def test_entries_tolerate_assistant_events_without_message_field(tmp_path):
    """会话日志是外部输入：助手事件缺少 message 字段时按无文本消息处理。"""

    service = SessionService(tmp_path / "sessions")
    cwd = os.path.normcase(os.path.abspath(str(tmp_path)))
    directory = service.root / sha256(b"broken").hexdigest()
    directory.mkdir(parents=True)
    records = [
        {"type": "session", "id": "broken", "cwd": cwd, "createdAt": 1},
        {"type": "user/message", "time": 2, "data": {"content": "hello", "source": "user"}},
        {"type": "assistant/message", "time": 3, "data": {"turn": 1, "step": 1}},
        {"type": "assistant/message", "time": 4,
         "data": {"turn": 1, "step": 2, "message": "not a mapping"}},
    ]
    (directory / "session.jsonl").write_text(
        "\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    entry, = service.entries(workspace=tmp_path)
    assert entry.info.session_id == "broken"
    assert entry.message_count == 1
    assert entry.preview == (("user", "hello"),)
    assert service.list(workspace=tmp_path) == [entry.info]


def test_session_list_does_not_read_message_content(tmp_path, monkeypatch):
    """`/session list` 路径只读摘要信息，不提取消息正文。"""

    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="plain", cwd=tmp_path)) as log:
        add_turn(log, 1, "First prompt")

    def forbidden(active):
        raise AssertionError("会话列表不应读取消息正文")

    monkeypatch.setattr(session_control, "_messages", forbidden)
    info, = service.list(workspace=tmp_path)
    assert info.session_id == "plain"
    assert info.title == "First prompt"
    assert service.search("First")[0].session_id == "plain"

    monkeypatch.undo()
    assert service.entries(workspace=tmp_path)[0].message_count == 2


def test_fork_preserves_pairing_sequence_references_and_skill_assets(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="parent", cwd=tmp_path)) as source:
        add_turn(source, 1, "First", paired=True)
        reference = source.store_skill_reference("# A durable skill")
        add_turn(source, 2, "Second")
        before = source.path.read_bytes()
        child_id = service.fork(source, new_id="child", through_turn=1)
        assert source.path.read_bytes() == before
        assert child_id == "child"
    with closing(service.open(child_id)) as child:
        assert child.header["parentSession"] == "parent"
        validate_tool_history(child.replay().messages)
        assert [message.content for message in child.replay().messages if message.role == "user"] == ["First"]
        assert child.read_skill_reference(reference) == "# A durable skill"


async def test_rewind_removes_the_prompt_written_before_turn_start(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="rewind", cwd=tmp_path)) as log:
        service.record_metadata(log, {"agent": "original"})
        add_turn(log, 1, "First", paired=True)
        add_turn(log, 2, "Second", paired=True)
        before = log.path.read_bytes()
        projection = await service.rewind(log)
        assert [message.content for message in projection.messages if message.role == "user"] == ["First"]
        validate_tool_history(projection.messages)
        assert log.path.read_bytes().startswith(before)
        assert log.events[-1]["type"] == "history/revise"
        assert service.list()[0].turns == 1
        await service.rewind(log)
        assert not log.replay().messages
        assert service.metadata(log)["agent"] == "original"


async def test_live_rewind_restores_agent_without_replacing_system(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="live", cwd=tmp_path)) as log:
        add_turn(log, 1, "First")
        add_turn(log, 2, "Second")
        agent = Agent(object(), "Original Box-Agent", [], workspace_dir=str(tmp_path),
                      session_log=log, session_projection=log.replay(), enable_builtin_tools=False)
        original_system = agent.messages[0].content
        session = AgentSession(agent)
        await service.rewind(session)
        assert agent.messages[0].content == original_system
        assert [message.content for message in agent.messages if message.role == "user"] == ["First"]


def test_export_is_original_effective_conversation_and_handles_active_log(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="export", cwd=tmp_path)) as log:
        add_turn(log, 1, "Keep this source", paired=True)
        log.append("request/header", {"header": {"secret": "never-export-request-header"}})
        service.rename(log, "Conversation export")
        result = service.export(log, tmp_path / "conversation.json", format="json")
        document = json.loads(result.read_text())
        assert document["messages"][0]["content"] == "Keep this source"
        assert "never-export-request-header" not in result.read_text()
        markdown = service.export(log, tmp_path / "conversation.md")
        assert markdown.read_text().startswith("# Conversation export")
        assert "call-1" in markdown.read_text()


def test_unfinished_turn_cannot_be_forked(tmp_path):
    service = SessionService(tmp_path)
    with closing(SessionLog.create(service.root, session_id="active", cwd=tmp_path)) as log:
        log.append("turn/start", {"turn": 1})
        with pytest.raises(RuntimeError, match="active turn"):
            service.fork(log)


def session_files(directory):
    return {str(path.relative_to(directory)): path.read_bytes()
            for path in directory.rglob("*") if path.is_file() and path.name != ".writer.lock"}


def test_deleted_inventory_exists_and_restore_preserve_original_bytes(tmp_path):
    service = SessionService(tmp_path / "sessions")
    assert not service.exists("saved")
    assert not service.exists("saved", include_deleted=True)
    with closing(SessionLog.create(service.root, session_id="saved", cwd=tmp_path)) as log:
        add_turn(log, 1, "Preserve every decision", paired=True)
        service.rename(log, "Saved decisions")
        service.record_metadata(log, {"agent": "hybrid", "model": "gateway", "effort": "high"})
        path = log.path
    with path.open("ab") as handle:
        handle.write(b'{"seq":')
    original = path.read_bytes()
    deleted = service.delete("sav")
    assert deleted.session_id == "saved" and deleted.title == "Saved decisions"
    assert deleted.path.read_bytes() == original
    assert not path.exists() and not service.exists("saved")
    assert service.exists("saved", include_deleted=True)
    assert not service.list()
    assert service.deleted(workspace=tmp_path, query="decision") == [deleted]
    assert service.info("sav", deleted=True) == deleted
    assert not service.deleted(workspace=tmp_path / "elsewhere")
    restored = service.restore("sav")
    assert restored.path == path and restored.path.read_bytes() == original
    assert service.exists("saved") and not service.deleted()


async def test_fork_attachments_survive_delete_restore_and_actual_continuation(tmp_path):
    from tests.test_image_store import image_block

    service = SessionService(tmp_path / "sessions")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    external = workspace / "source.txt"
    external.write_text("workspace stays intact")
    with closing(SessionLog.create(service.root, session_id="source", cwd=workspace)) as log:
        store = SessionImageStore(log.path.parent / "images")
        image = {**store.persist_block(image_block()), "imageId": "user-image", "source": "user_upload"}
        user = Message(role="user", content="Continue TASK-RESTORE with its attached evidence")
        log.queue_message_images(user, [image])
        log.append_unlogged_messages([user], turn=1, step=0)
        add_turn(log, 1, "Read the evidence", paired=True)
        reference = log.store_skill_reference("# Preserve restored acceptance criteria")
        child_id = service.fork(log, new_id="branch")
        source_bytes = log.path.read_bytes()
    with closing(service.open(child_id)) as child:
        original = session_files(child.path.parent)
        child_path = child.path
    archived = service.delete(child_id)
    assert session_files(archived.path.parent) == original
    service.restore(child_id)
    assert session_files(child_path.parent) == original

    class ContinuationModel:
        model = "offline-restored-session"
        context_window = 200_000
        max_output_tokens = 8_000
        capabilities = {"image_input": True}

        @staticmethod
        def estimate_text_tokens(text):
            return (len(text) + 3) // 4

        async def generate_stream(self, messages, **kwargs):
            assert any("TASK-RESTORE" in str(message.content) for message in messages)
            assert image_block()["data"] in str([message.content for message in messages])
            yield StreamEvent(type="text", delta="The restored task is complete.")
            yield StreamEvent(type="finish", finish_reason="stop")

    with closing(service.open(child_id, cwd=workspace)) as restored:
        assert restored.header["parentSession"] == "source"
        assert restored.read_skill_reference(reference) == "# Preserve restored acceptance criteria"
        loaded = SessionImageStore(restored.path.parent / "images").load_block(restored.replay().images[0])
        assert {key: loaded[key] for key in image_block()} == image_block()
        validate_tool_history(restored.replay().messages)
        agent = Agent(ContinuationModel(), "Original Box-Agent identity", [], workspace_dir=str(workspace),
                      session_log=restored, session_projection=restored.replay(), enable_builtin_tools=False)
        original_system = agent.messages[0].content
        session = AgentSession(agent)
        try:
            await session.add_user_input("Finish the saved task after restoring it.")
            events = [event async for event in session.run_events()]
            assert not [event for event in events if isinstance(event, ErrorEvent)]
            assert [event.stop_reason for event in events if isinstance(event, DoneEvent)] == [StopReason.END_TURN]
            assert agent.messages[0].content == original_system
            assert restored.path.read_bytes().startswith(original["session.jsonl"])
        finally:
            await session.aclose()
    with closing(service.open("source")) as source:
        assert source.path.read_bytes() == source_bytes
    assert external.read_text() == "workspace stays intact"


def test_current_or_owned_session_cannot_be_deleted(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="active", cwd=tmp_path)) as owner:
        add_turn(owner, 1, "Keep current work")
        before = owner.path.read_bytes()
        with pytest.raises(SessionLogInUseError, match="current session"):
            service.delete("active", active_session_id="active")
        with pytest.raises(SessionLogInUseError, match="active writer"):
            service.delete("active")
        assert owner.path.read_bytes() == before
    assert not service.deleted()


def test_another_process_writer_prevents_delete_until_it_closes(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="writer", cwd=tmp_path)) as log:
        add_turn(log, 1, "Writer ownership survives between processes")
    script = """
import sys
from box_agent.session_log import SessionLog
log = SessionLog.open(sys.argv[1], session_id="writer", cwd=sys.argv[2])
print("ready", flush=True)
sys.stdin.readline()
log.close()
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(service.root), str(tmp_path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        assert process.stdout.readline() == "ready\n"
        with pytest.raises(SessionLogInUseError):
            service.delete("writer")
        process.stdin.write("close\n")
        process.stdin.flush()
        assert process.wait(timeout=15) == 0
        assert service.delete("writer").path.is_file()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=15)


@pytest.mark.parametrize("operation", ["restore", "purge"])
def test_deleted_writer_prevents_restore_and_purge(tmp_path, operation):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="archived", cwd=tmp_path)) as log:
        add_turn(log, 1, "Do not touch a live archived writer")
    archived = service.delete("archived")
    with closing(SessionLog.open(service.trash_root, session_id="archived", cwd=tmp_path)):
        with pytest.raises(SessionLogInUseError):
            getattr(service, operation)("archived")
    assert archived.path.is_file()


def test_restore_never_overwrites_a_reused_session_id_and_purge_only_removes_archive(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="reused", cwd=tmp_path)) as log:
        add_turn(log, 1, "Old archived task")
    archived = service.delete("reused")
    old = archived.path.read_bytes()
    with closing(SessionLog.create(service.root, session_id="reused", cwd=tmp_path)) as log:
        add_turn(log, 1, "New task at the original ID")
        active, new = log.path, log.path.read_bytes()
        with pytest.raises(SessionLogInUseError):
            service.restore("reused")
        with pytest.raises(SessionLogInUseError):
            service.purge("reused")
    with pytest.raises(FileExistsError, match="already contains session data"):
        service.restore("reused")
    assert active.read_bytes() == new and archived.path.read_bytes() == old
    service.purge("reused")
    assert active.read_bytes() == new and not archived.path.exists()
    assert service.exists("reused") and not service.deleted()


def test_purge_requires_an_archive_and_does_not_follow_external_resource_links(tmp_path):
    service = SessionService(tmp_path / "sessions")
    external = tmp_path / "external"
    external.mkdir()
    important = external / "user-work.txt"
    important.write_text("keep")
    with closing(SessionLog.create(service.root, session_id="purge", cwd=external)) as log:
        add_turn(log, 1, "Keep external files")
        try:
            (log.path.parent / "external-reference").symlink_to(external, target_is_directory=True)
        except OSError:
            pytest.skip("symbolic links require permission on this platform")
    with pytest.raises(ValueError, match="Unknown deleted session"):
        service.purge("purge")
    archived = service.delete("purge")
    assert (archived.path.parent / "external-reference").is_symlink()
    service.purge("purge")
    assert important.read_text() == "keep"
    assert not service.exists("purge", include_deleted=True)
    assert not service.deleted()
    assert [entry.name for entry in archived.path.parent.iterdir()] == [".writer.lock"]


def test_session_directory_links_cannot_redirect_lifecycle_to_workspace(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="linked", cwd=tmp_path)) as log:
        add_turn(log, 1, "Preserve outside directory")
        directory, original = log.path.parent, log.path.read_bytes()
    external = tmp_path / "workspace-data"
    directory.rename(external)
    try:
        directory.symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links require permission on this platform")
    with pytest.raises(ValueError, match="symbolic link or junction"):
        service.delete("linked")
    assert (external / "session.jsonl").read_bytes() == original


def test_move_failure_restores_all_original_session_content(tmp_path, monkeypatch):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="failed-move", cwd=tmp_path)) as log:
        add_turn(log, 1, "Keep partial moves recoverable")
        log.store_skill_reference("# Original skill")
        original, source = session_files(log.path.parent), log.path.parent
    rename = Path.rename

    def fail_publication(path, target):
        if path == source / "session.jsonl":
            raise OSError("simulated cross-platform move failure")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_publication)
    with pytest.raises(OSError, match="move failure"):
        service.delete("failed-move")
    assert session_files(source) == original
    assert service.exists("failed-move") and not service.deleted()
    with closing(service.open("failed-move")) as restored:
        assert restored.replay().messages[0].content == "Keep partial moves recoverable"


def test_lifecycle_keeps_locked_markers_in_place_for_windows_sharing_semantics(tmp_path, monkeypatch):
    import box_agent.session_control as control

    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="portable", cwd=tmp_path)) as log:
        add_turn(log, 1, "Cross-platform lifecycle")
        log.store_skill_reference("# Reference")
    acquire, release = control._acquire_writer_lock, control._release_writer_lock
    held = {}

    def tracked_acquire(path):
        handle = acquire(path)
        held[id(handle)] = path
        return handle

    def tracked_release(handle):
        release(handle)
        held.pop(id(handle))

    rename, unlink = Path.rename, Path.unlink

    def assert_not_open(path):
        assert held, "filesystem mutation must retain both native writer locks"
        assert len(held) == 2
        for marker in held.values():
            if path == marker or path in marker.parents:
                raise PermissionError("Windows cannot move or remove a locked marker")

    def checked_rename(path, target):
        assert_not_open(path)
        return rename(path, target)

    def checked_unlink(path, *args, **kwargs):
        assert_not_open(path)
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(control, "_acquire_writer_lock", tracked_acquire)
    monkeypatch.setattr(control, "_release_writer_lock", tracked_release)
    monkeypatch.setattr(Path, "rename", checked_rename)
    monkeypatch.setattr(Path, "unlink", checked_unlink)
    service.delete("portable")
    service.restore("portable")
    service.delete("portable")
    service.purge("portable")
    assert not held and not service.exists("portable", include_deleted=True)


def test_open_or_create_reuses_only_purged_id_without_old_history(tmp_path):
    service = SessionService(tmp_path / "sessions")
    opened = service.open_or_create("reused", cwd=tmp_path, origin="cli", prepare_resume=False)
    with closing(opened.log) as log:
        assert not opened.resumed and log.header["origin"] == "cli"
        add_turn(log, 1, "Old task must stay archived until purge", paired=True)
        log.store_skill_reference("# Old skill resource")
        active = log.path.parent
    archived = service.delete("reused")
    original = session_files(archived.path.parent)
    with pytest.raises(SessionLogCorrupted):
        service.open_or_create("reused", cwd=tmp_path, origin="cli", prepare_resume=False)
    assert session_files(archived.path.parent) == original
    service.purge("reused")
    markers = [directory / ".writer.lock" for directory in (active, archived.path.parent)]
    inodes = [marker.stat().st_ino for marker in markers]
    opened = service.open_or_create("reused", cwd=tmp_path, origin="cli", prepare_resume=False)
    with closing(opened.log) as log:
        assert not opened.resumed and not log.events and not log.replay().messages
        assert log.header["id"] == "reused" and log.header["origin"] == "cli"
        assert sorted(path.name for path in active.iterdir()) == [".writer.lock", "session.jsonl"]
        add_turn(log, 1, "New task")
    assert [marker.stat().st_ino for marker in markers] == inodes
    reopened = service.open_or_create("reused", cwd=tmp_path, prepare_resume=False)
    with closing(reopened.log) as log:
        assert reopened.resumed
        assert [message.content for message in log.replay().messages if message.role == "user"] == ["New task"]
    assert not service.deleted()


@pytest.mark.parametrize("damage", ["empty", "orphan-lock", "active-data", "deleted-data", "log"])
def test_open_or_create_does_not_treat_unknown_or_damaged_directories_as_purged(tmp_path, damage):
    service = SessionService(tmp_path / "sessions")
    active = service._path("damaged").parent
    deleted = service._path("damaged", deleted=True).parent
    active.mkdir(parents=True)
    if damage != "empty":
        (active / ".writer.lock").write_bytes(b"\x00")
    if damage in {"active-data", "deleted-data", "log"}:
        deleted.mkdir(parents=True)
        (deleted / ".writer.lock").write_bytes(b"\x00")
        directory = deleted if damage == "deleted-data" else active
        (directory / ("session.jsonl" if damage == "log" else "evidence.txt")).write_text("preserve")
    before = session_files(service.root)
    with pytest.raises(SessionLogCorrupted):
        service.open_or_create("damaged", cwd=tmp_path)
    assert session_files(service.root) == before


@pytest.mark.parametrize("slot", ["active", "deleted"])
def test_recreating_purged_id_obeys_both_native_writer_locks(tmp_path, slot):
    from box_agent.session_log import _acquire_writer_lock, _release_writer_lock

    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="owned", cwd=tmp_path)):
        pass
    service.delete("owned")
    service.purge("owned")
    marker = service._path("owned", deleted=slot == "deleted").parent / ".writer.lock"
    handle = _acquire_writer_lock(marker)
    try:
        with pytest.raises(SessionLogInUseError):
            service.open_or_create("owned", cwd=tmp_path)
        assert not service.exists("owned", include_deleted=True)
    finally:
        _release_writer_lock(handle)
    opened = service.open_or_create("owned", cwd=tmp_path)
    opened.log.close()
    assert not opened.resumed


def test_purged_slot_cannot_redirect_creation_through_a_directory_link(tmp_path):
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="linked-slot", cwd=tmp_path)):
        pass
    service.delete("linked-slot")
    service.purge("linked-slot")
    deleted = service._path("linked-slot", deleted=True).parent
    external = tmp_path / "external-slot"
    deleted.rename(external)
    try:
        deleted.symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links require permission on this platform")
    with pytest.raises(ValueError, match="symbolic link or junction"):
        service.open_or_create("linked-slot", cwd=tmp_path)
    assert not service.exists("linked-slot")
    assert [entry.name for entry in external.iterdir()] == [".writer.lock"]


@pytest.mark.parametrize("version", [1, 2])
async def test_native_strict_rewind_still_rejects_removed_skill_without_writing_history(tmp_path, version):
    from box_agent.skill_dependencies import SkillDependencyError
    from box_agent.skill_runtime import SkillRuntime
    from box_agent.tools.skill_loader import SkillLoader

    source = tmp_path / "skills" / "method" / "SKILL.md"
    source.parent.mkdir(parents=True)
    source.write_text("---\nname: method\ndescription: Historical method\n---\nKeep this original method.\n")
    loader = SkillLoader(str(source.parent.parent))
    loader.discover_skills()
    service = SessionService(tmp_path / "sessions")
    with closing(SessionLog.create(service.root, session_id="strict", cwd=tmp_path)) as log:
        runtime = SkillRuntime(loader, session_log=log)
        assert runtime.allow_partial_restore is False
        assert runtime.read("method").success
        add_turn(log, 1, "First", paired=True)
        records = runtime.log_records()
        assert records[0]["name"] == "method"
        log.append("skill/change", {"skills": records})
        add_turn(log, 2, "Second", paired=True)
        agent = Agent(object(), "Original Box-Agent", [], workspace_dir=str(tmp_path),
                      session_log=log, skill_runtime=runtime, enable_builtin_tools=False,
                      tool_interface_version=version)
        session = AgentSession(agent)
        source.unlink()
        loader.discover_skills()
        before = log.path.read_bytes()
        history = [message.model_dump() for message in agent.messages]
        with pytest.raises(SkillDependencyError, match="Required Skill 'method' is not found"):
            await service.rewind(session)
        assert log.path.read_bytes() == before
        assert [message.model_dump() for message in agent.messages] == history
        assert not any(event["type"] == "history/revise" for event in log.events)
