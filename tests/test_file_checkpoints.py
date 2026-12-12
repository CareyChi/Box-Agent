from __future__ import annotations

import asyncio
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from box_agent.agent import Agent
from box_agent.file_checkpoints import CheckpointError, FileCheckpointStore
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.tools.file_tools import WriteTool, AppendTool
from box_agent.tools import file_change_receipts as receipts


@pytest.fixture
async def checkpoint_env(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="checkpoint-fixture", cwd=workspace)
    store = FileCheckpointStore(log, workspace)
    await store.load()
    try:
        yield workspace, log, store
    finally:
        log.close()


async def begin(log, store, turn):
    log.append("user/message", {"role": "user", "content": f"turn {turn}"}, surface_op="append")
    log.append("turn/start", {"turn": turn})
    log.flush()
    return await store.begin_turn(turn)


async def finish(log, store, capture):
    log.append("turn/end", {"turn": capture.row["turn"], "reason": "completed"})
    log.flush()
    return await store.end_turn(capture)


async def write(workspace, path, content):
    result = await WriteTool(workspace_dir=str(workspace)).invoke({"path": path, "content": content})
    assert result.success, result.error
    return result


async def test_code_restore_captures_existing_created_and_empty_files(checkpoint_env):
    workspace, log, store = checkpoint_env
    (workspace / "old.txt").write_bytes(b"old")
    (workspace / "empty.txt").write_bytes(b"")
    capture = await begin(log, store, 1)
    with capture.bind():
        await write(workspace, "old.txt", "new")
        await write(workspace, "created.txt", "created")
        await write(workspace, "empty.txt", "full")
    assert (await finish(log, store, capture))["state"] == "ready"
    agent = Agent(None, "system", [], workspace_dir=str(workspace), session_log=log, enable_builtin_tools=False)
    before_user = [message.content for message in log.replay().messages if message.source == "user"]
    plan = await store.prepare_restore(agent=agent)
    result = await store.restore(plan, agent=agent)
    assert result["state"] == "restored"
    assert (workspace / "old.txt").read_bytes() == b"old"
    assert not (workspace / "created.txt").exists()
    assert (workspace / "empty.txt").read_bytes() == b""
    assert [message.content for message in log.replay().messages if message.source == "user"] == before_user
    notices = [message for message in log.replay().messages if message.name == "file_restore"]
    assert len(notices) == 1 and notices[0].source == "runtime"
    assert agent.messages[-1].content == notices[0].content
    retry = await store.restore(await store.prepare_restore(agent=agent), agent=agent)
    assert retry["operation_id"] == result["operation_id"]
    assert len([event for event in log.events if event["data"].get("name") == "file_restore"]) == 1


async def test_both_restore_continuous_writes_across_turns(checkpoint_env):
    workspace, log, store = checkpoint_env
    target = workspace / "a.txt"
    target.write_bytes(b"zero")
    first = await begin(log, store, 1)
    with first.bind():
        await write(workspace, "a.txt", "one")
        assert (await AppendTool(workspace_dir=str(workspace)).invoke({"path": "a.txt", "content": "+"})).success
    await finish(log, store, first)
    second = await begin(log, store, 2)
    with second.bind():
        await write(workspace, "a.txt", "two")
    await finish(log, store, second)
    agent = Agent(None, "system", [], workspace_dir=str(workspace), session_log=log, enable_builtin_tools=False)
    original_system = agent.messages[0].content
    plan = await store.prepare_restore(mode="both", turns=2, agent=agent)
    result = await store.restore(plan, agent=agent)
    assert result["state"] == "restored"
    assert target.read_bytes() == b"zero"
    assert log.replay().messages == []
    assert len(agent.messages) == 1 and agent.messages[0].content == original_system
    assert log.events[-1]["type"] == "history/revise"


async def test_empty_recorded_turn_can_rewind_both_without_claiming_shell_coverage(checkpoint_env):
    workspace, log, store = checkpoint_env
    capture = await begin(log, store, 1)
    row = await finish(log, store, capture)
    assert row["state"] == "ready" and row["files"] == []
    result = await store.restore(await store.prepare_restore(mode="both"))
    assert result["state"] == "restored" and result["files"] == []
    assert "shell" in result["coverage"]["uncovered"]
    assert log.replay().messages == []


@pytest.mark.parametrize("damage", ["edit", "delete", "snapshot", "symlink"])
async def test_complete_preflight_rejects_conflicts_before_any_file_changes(checkpoint_env, damage):
    workspace, log, store = checkpoint_env
    for name in ("a.txt", "z.txt"):
        (workspace / name).write_bytes(b"old")
    capture = await begin(log, store, 1)
    with capture.bind():
        for name in ("a.txt", "z.txt"):
            await write(workspace, name, "new")
    await finish(log, store, capture)
    target = workspace / "z.txt"
    if damage == "edit":
        target.write_bytes(b"external")
    elif damage == "delete":
        target.unlink()
    elif damage == "snapshot":
        store._blob(capture.row["files"]["z.txt"]["before_blob"]).write_bytes(b"damaged")
    else:
        target.unlink()
        try:
            target.symlink_to(workspace / "a.txt")
        except OSError as error:
            if getattr(error, "winerror", None) == 1314:
                pytest.skip("Windows runner lacks symlink privilege")
            raise
    event_count = log.event_count
    with pytest.raises(CheckpointError):
        await store.prepare_restore(mode="both")
    assert (workspace / "a.txt").read_bytes() == b"new"
    assert log.event_count == event_count


async def test_unknown_before_and_unconfirmed_completion_are_unavailable(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    (workspace / "a.txt").write_bytes(b"old")
    capture = await begin(log, store, 1)
    monkeypatch.setattr(receipts, "_hash_and_capture_before", lambda *args: (_ for _ in ()).throw(OSError("read unavailable")))
    with capture.bind():
        result = await write(workspace, "a.txt", "new")
    assert result.success and "file_changes" not in result.raw_output
    assert (await finish(log, store, capture))["state"] == "unavailable"
    with pytest.raises(CheckpointError, match="unavailable"):
        await store.prepare_restore()


async def test_child_tasks_and_thread_writes_keep_the_capturing_turn_owner(checkpoint_env):
    workspace, log, store = checkpoint_env
    capture = await begin(log, store, 1)
    with capture.bind():
        task = asyncio.create_task(write(workspace, "child.txt", "child"))
        thread = asyncio.to_thread(lambda: asyncio.run(write(workspace, "thread.txt", "thread")))
        await asyncio.gather(task, thread)
    row = await finish(log, store, capture)
    assert row["state"] == "ready"
    assert {entry["path"] for entry in row["files"]} == {"child.txt", "thread.txt"}
    await store.restore(await store.prepare_restore())
    assert not (workspace / "child.txt").exists()
    assert not (workspace / "thread.txt").exists()


async def test_existing_host_checkpoint_owner_is_preserved(checkpoint_env, tmp_path):
    workspace, log, store = checkpoint_env
    external = tmp_path / "external"
    external.mkdir()
    target = receipts.ChangeCheckpointTarget(external, workspace)
    token = receipts.set_change_checkpoint(target)
    try:
        capture = await begin(log, store, 1)
        with capture.bind():
            await write(workspace, "a.txt", "new")
            assert receipts.get_change_checkpoint() is target
        assert (await finish(log, store, capture))["state"] == "unavailable"
        assert capture.row["reasons"] == ["external-checkpoint"]
    finally:
        receipts.reset_change_checkpoint(token)


async def test_file_failure_compensates_owned_changes_before_reporting(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    capture = await begin(log, store, 1)
    with capture.bind():
        await write(workspace, "a.txt", "a")
        await write(workspace, "b.txt", "b")
    await finish(log, store, capture)
    original = store._replace

    def fail_second(journal, entry, *, compensate=False):
        if entry["path"] == "b.txt" and not compensate:
            raise OSError("second replacement failed")
        return original(journal, entry, compensate=compensate)

    monkeypatch.setattr(store, "_replace", fail_second)
    result = await store.restore(await store.prepare_restore(mode="both"))
    assert result["state"] == "aborted"
    assert (workspace / "a.txt").read_text() == "a"
    assert (workspace / "b.txt").read_text() == "b"
    assert not any(event["type"] == "history/revise" for event in log.events)


async def test_legacy_and_fork_history_do_not_borrow_code_snapshots(checkpoint_env):
    workspace, log, store = checkpoint_env
    capture = await begin(log, store, 1)
    with capture.bind():
        await write(workspace, "a.txt", "a")
    await finish(log, store, capture)
    service = SessionService(log.path.parent.parent)
    child_id = service.fork(log, new_id="fork-fixture")
    with closing(service.open(child_id)) as child:
        child_store = FileCheckpointStore(child, workspace)
        await child_store.load()
        with pytest.raises(CheckpointError, match="No owned"):
            await child_store.prepare_restore()
        assert (await service.rewind(child)).messages == []
