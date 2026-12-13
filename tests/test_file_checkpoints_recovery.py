from __future__ import annotations

import asyncio
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import json
import threading
import time

import pytest

from box_agent.agent import Agent
from box_agent import file_checkpoints as checkpoints
from box_agent.file_checkpoints import CheckpointError, FileCheckpointStore
from box_agent.session_log import SessionLog
from tests.test_file_checkpoints import checkpoint_env, begin, finish, write


async def recorded_change(environment, *, turn=1, path="a.txt", before="old", after="new"):
    workspace, log, store = environment
    if before is not None:
        (workspace / path).write_text(before, encoding="utf-8")
    capture = await begin(log, store, turn)
    with capture.bind():
        await write(workspace, path, after)
    await finish(log, store, capture)
    return capture


async def test_reopen_does_not_turn_incomplete_capture_into_empty_ready(checkpoint_env):
    workspace, log, store = checkpoint_env
    capture = await begin(log, store, 1)
    with capture.bind():
        await write(workspace, "a.txt", "new")
    log.close()
    with closing(SessionLog.open(log.path.parent.parent, session_id=store.session_id, cwd=workspace)) as reopened:
        recovered = FileCheckpointStore(reopened, workspace)
        state = await recovered.load()
        row, = state["checkpoints"]
        assert row["state"] == "unavailable"
        assert row["reasons"] == ["interrupted-capture"]
        assert row["files"][0]["path"] == "a.txt"
        with pytest.raises(CheckpointError):
            await recovered.prepare_restore()


async def test_cancel_prepare_interrupts_long_read_without_changing_files_or_history(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    entered, release = threading.Event(), threading.Event()
    original = checkpoints._read_regular

    def blocked(path, **kwargs):
        if path == workspace / "a.txt" and kwargs.get("cancelled") is not None:
            entered.set()
            while not release.is_set() and not kwargs["cancelled"].is_set():
                time.sleep(0.002)
        return original(path, **kwargs)

    monkeypatch.setattr(checkpoints, "_read_regular", blocked)
    count = log.event_count
    task = asyncio.create_task(store.prepare_restore(mode="both"))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
    finally:
        release.set()
    assert log.event_count == count
    assert (workspace / "a.txt").read_text() == "new"
    assert store.journals == {}


async def test_cancel_commit_waits_for_file_history_and_live_ownership(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    agent = Agent(None, "system", [], workspace_dir=str(workspace), session_log=log, enable_builtin_tools=False)
    plan = await store.prepare_restore(agent=agent)
    entered, release = threading.Event(), threading.Event()
    original = store._replace

    def blocked(journal, entry, *, compensate=False):
        entered.set()
        assert release.wait(3)
        return original(journal, entry, compensate=compensate)

    monkeypatch.setattr(store, "_replace", blocked)
    task = asyncio.create_task(store.restore(plan, agent=agent))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        await asyncio.sleep(0.01)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    assert (workspace / "a.txt").read_text() == "old"
    assert log.has_committed_code_restore(plan.operation_id)
    assert agent.messages[-1].name == "file_restore"
    assert store.journals[plan.operation_id]["state"] == "restored"


async def test_cancel_begin_closes_its_capture_before_the_next_turn(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    entered, release = threading.Event(), threading.Event()
    original = store._save

    def blocked():
        entered.set()
        assert release.wait(3)
        return original()

    monkeypatch.setattr(store, "_save", blocked)
    task = asyncio.create_task(begin(log, store, 1))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    assert store._capture.closed
    second = await begin(log, store, 2)
    assert (await finish(log, store, second))["state"] == "ready"


async def test_compensation_preserves_an_external_edit_and_reports_recovery(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    capture = await begin(log, store, 1)
    with capture.bind():
        await write(workspace, "a.txt", "a")
        await write(workspace, "b.txt", "b")
    await finish(log, store, capture)
    original = store._replace

    def changed(journal, entry, *, compensate=False):
        if entry["path"] == "b.txt" and not compensate:
            (workspace / "a.txt").write_text("external", encoding="utf-8")
            raise OSError("later restore failed")
        return original(journal, entry, compensate=compensate)

    monkeypatch.setattr(store, "_replace", changed)
    result = await store.restore(await store.prepare_restore())
    assert result["state"] == "recovery_required"
    assert (workspace / "a.txt").read_text() == "external"
    assert (workspace / "b.txt").read_text() == "b"
    assert result["conflicts"][0]["path"] == "a.txt"
    assert not log.has_committed_code_restore(result["operation_id"])
    with pytest.raises(CheckpointError, match="requires recovery"):
        await store.prepare_restore()


@pytest.mark.parametrize("durable", [False, True])
async def test_history_flush_failure_does_not_undo_an_already_committed_revision(checkpoint_env, monkeypatch, durable):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    plan = await store.prepare_restore(mode="both")
    original = log.flush

    def failing_flush():
        if durable:
            original()
        raise OSError("history durability fault")

    monkeypatch.setattr(log, "flush", failing_flush)
    result = await store.restore(plan)
    assert (workspace / "a.txt").read_text() == "old"
    assert result["state"] == ("restored" if durable else "recovery_required")
    assert log.has_committed_code_restore(plan.operation_id) is durable
    monkeypatch.setattr(log, "flush", original)


async def test_reopen_finishes_journal_after_durable_history_without_repeating_fact(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    plan = await store.prepare_restore()
    original = store._save_journal

    def fail_finalize(journal):
        if journal["state"] == "restored":
            raise OSError("final journal write failed")
        return original(journal)

    monkeypatch.setattr(store, "_save_journal", fail_finalize)
    result = await store.restore(plan)
    assert result["state"] == "restored"
    count = log.event_count
    log.close()
    with closing(SessionLog.open(log.path.parent.parent, session_id=store.session_id, cwd=workspace)) as reopened:
        recovered = FileCheckpointStore(reopened, workspace)
        await recovered.load()
        assert reopened.event_count == count
        assert recovered.journals[plan.operation_id]["state"] == "restored"
        assert (workspace / "a.txt").read_text() == "old"
        assert len([event for event in reopened.events if event["data"].get("name") == "file_restore"]) == 1


async def test_reopen_compensates_interrupted_file_commit_without_history(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    plan = await store.prepare_restore()
    original = store._replace

    class InterruptedProcess(BaseException):
        pass

    def interrupted(journal, entry, **kwargs):
        original(journal, entry, **kwargs)
        raise InterruptedProcess()

    monkeypatch.setattr(store, "_replace", interrupted)
    with pytest.raises(InterruptedProcess):
        await store.restore(plan)
    assert (workspace / "a.txt").read_text() == "old"
    log.close()
    with closing(SessionLog.open(log.path.parent.parent, session_id=store.session_id, cwd=workspace)) as reopened:
        recovered = FileCheckpointStore(reopened, workspace)
        await recovered.load()
        assert (workspace / "a.txt").read_text() == "new"
        assert recovered.journals[plan.operation_id]["state"] == "aborted"
        assert not reopened.has_committed_code_restore(plan.operation_id)


async def test_complete_code_group_can_finish_both_with_a_distinct_operation(checkpoint_env):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    await recorded_change(checkpoint_env, turn=2, before=None, after="last")
    code = await store.restore(await store.prepare_restore(turns=2))
    assert (workspace / "a.txt").read_text() == "old"
    retry = await store.restore(await store.prepare_restore(turns=2))
    assert retry["operation_id"] == code["operation_id"]
    with pytest.raises(CheckpointError, match="complete previously restored"):
        await store.prepare_restore(mode="both", turns=1)
    both = await store.restore(await store.prepare_restore(mode="both", turns=2))
    assert both["state"] == "restored"
    assert both["operation_id"] != code["operation_id"]
    assert store.journals[both["operation_id"]]["source_operations"] == [code["operation_id"]]
    assert log.replay().messages == []
    assert (workspace / "a.txt").read_text() == "old"


async def test_restored_group_and_later_writes_require_actual_continuity(checkpoint_env):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    await store.restore(await store.prepare_restore())
    await recorded_change(checkpoint_env, turn=2, before=None, after="later")
    result = await store.restore(await store.prepare_restore(mode="both", turns=2))
    assert result["state"] == "restored"
    assert (workspace / "a.txt").read_text() == "old"
    assert log.replay().messages == []


async def test_retention_keeps_shared_blob_references(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    monkeypatch.setattr(checkpoints, "MAX_TURNS", 2)
    first = await recorded_change(checkpoint_env, before="A", after="B")
    shared = first.row["files"]["a.txt"]["before_blob"]
    second = await recorded_change(checkpoint_env, turn=2, before=None, after="A")
    unused = second.row["files"]["a.txt"]["before_blob"]
    await recorded_change(checkpoint_env, turn=3, before=None, after="C")
    assert first.row["state"] == "expired"
    assert store._blob(shared).exists()
    await recorded_change(checkpoint_env, turn=4, before=None, after="D")
    assert not store._blob(unused).exists()
    assert store._blob(shared).exists()


async def test_retention_keeps_recovery_evidence_within_the_turn_limit(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    monkeypatch.setattr(checkpoints, "MAX_TURNS", 2)
    first = await recorded_change(checkpoint_env, before="A", after="B")
    first.row["state"] = "recovery_required"
    second = await recorded_change(checkpoint_env, turn=2, before=None, after="C")
    third = await recorded_change(checkpoint_env, turn=3, before=None, after="D")
    assert first.row["state"] == "recovery_required"
    assert second.row["state"] == "expired"
    assert third.row["state"] == "ready"
    assert sum(row["state"] != "expired" for row in store.rows) == 2


@pytest.mark.parametrize("limit", ["paths", "bytes"])
async def test_capture_limits_do_not_change_file_writer_results(checkpoint_env, monkeypatch, limit):
    workspace, log, store = checkpoint_env
    if limit == "paths":
        monkeypatch.setattr(checkpoints, "MAX_PATHS", 2)
    else:
        monkeypatch.setattr(checkpoints, "MAX_BODY_BYTES", 1)
        (workspace / "a.txt").write_text("before")
    capture = await begin(log, store, 1)
    with capture.bind():
        for path in (["a.txt", "b.txt", "c.txt"] if limit == "paths" else ["a.txt"]):
            await write(workspace, path, "new")
    row = await finish(log, store, capture)
    assert row["state"] == "unavailable"
    assert "capture-limit" in row["reasons"] if limit == "paths" else "STORAGE_LIMIT" in row["reasons"]
    if limit == "paths":
        assert len(capture.target.recorded_paths) == 2
        assert len(row["files"]) == 2
    assert (workspace / "a.txt").read_text() == "new"


async def test_restore_plans_cannot_cross_store_ownership(checkpoint_env):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    plan = await store.prepare_restore()
    other = FileCheckpointStore(log, workspace)
    await other.load()
    with pytest.raises(CheckpointError, match="another checkpoint store"):
        await other.restore(plan)
    assert (workspace / "a.txt").read_text() == "new"


async def test_restore_rechecks_all_snapshots_before_committing_any_file(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    (workspace / "a.txt").write_text("old a")
    (workspace / "b.txt").write_text("old b")
    capture = await begin(log, store, 1)
    with capture.bind():
        await write(workspace, "a.txt", "new a")
        await write(workspace, "b.txt", "new b")
    await finish(log, store, capture)
    plan = await store.prepare_restore()
    store._blob(plan.files[1]["before_blob"]).write_bytes(b"damaged")
    replacements = []
    monkeypatch.setattr(store, "_replace", lambda *args, **kwargs: replacements.append(args))
    with pytest.raises(CheckpointError, match="missing or damaged"):
        await store.restore(plan)
    assert replacements == [] and store.journals == {}
    assert (workspace / "a.txt").read_text() == "new a"


async def test_restore_retry_rechecks_external_edits_after_preparation(checkpoint_env):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    await store.restore(await store.prepare_restore())
    retry = await store.prepare_restore()
    (workspace / "a.txt").write_text("external")
    with pytest.raises(CheckpointError, match="changed outside"):
        await store.restore(retry)
    assert (workspace / "a.txt").read_text() == "external"


async def test_history_change_during_files_is_compensated_before_history_commit(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    plan = await store.prepare_restore(mode="both")
    original = store._replace

    def changed(journal, entry, *, compensate=False):
        original(journal, entry, compensate=compensate)
        if not compensate:
            log.append("user/message", {"role": "user", "content": "concurrent history"}, surface_op="append")
            log.flush()

    monkeypatch.setattr(store, "_replace", changed)
    result = await store.restore(plan)
    assert result["state"] == "aborted"
    assert (workspace / "a.txt").read_text() == "new"
    assert log.replay().messages[-1].content == "concurrent history"
    assert not log.has_committed_code_restore(plan.operation_id)


async def test_capture_storage_error_never_changes_the_successful_tool_result(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    monkeypatch.setattr(store, "_save", lambda: (_ for _ in ()).throw(OSError("manifest unavailable")))
    capture = await begin(log, store, 1)
    with capture.bind():
        result = await write(workspace, "a.txt", "written")
    assert result.raw_output["file_changes_version"] == 2
    assert (await finish(log, store, capture))["state"] == "unavailable"
    assert (workspace / "a.txt").read_text() == "written"


async def test_missing_commit_receipt_is_not_a_zero_file_ready_checkpoint(checkpoint_env):
    from box_agent.tools.file_change_receipts import abefore_write
    workspace, log, store = checkpoint_env
    capture = await begin(log, store, 1)
    with capture.bind():
        await abefore_write(workspace / "a.txt")
        (workspace / "a.txt").write_text("write without completion")
    row = await finish(log, store, capture)
    assert row["state"] == "unavailable"
    assert row["reasons"] == ["write-completion-unknown"]
    assert len(row["files"]) == 1


def test_case_insensitive_destination_aliases_share_lock_keys(tmp_path, monkeypatch):
    from box_agent.tools import file_change_receipts as receipts
    monkeypatch.setattr(receipts, "_is_case_insensitive_dir", lambda path: True)
    assert receipts._destination_lock_keys(tmp_path / "Name.txt") == receipts._destination_lock_keys(tmp_path / "name.txt")


async def test_reopened_code_retry_does_not_require_discarded_compensation_blob(checkpoint_env):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    result = await store.restore(await store.prepare_restore())
    log.close()
    with closing(SessionLog.open(log.path.parent.parent, session_id=store.session_id, cwd=workspace)) as reopened:
        recovered = FileCheckpointStore(reopened, workspace)
        await recovered.load()
        retry = await recovered.restore(await recovered.prepare_restore())
        assert retry["operation_id"] == result["operation_id"]
        assert retry["state"] == "restored"


@pytest.mark.parametrize("corruption", ["identity", "digest", "owner"])
async def test_invalid_journal_is_diagnosed_without_touching_workspace(checkpoint_env, corruption):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    result = await store.restore(await store.prepare_restore())
    path = store.root / "journals" / (result["operation_id"] + ".json")
    journal = json.loads(path.read_text())
    if corruption == "identity":
        journal["files"][0]["prepared_identity"] = "not a file identity"
    elif corruption == "digest":
        journal["files"][0]["before_blob"] = "bad"
    else:
        journal["session_id"] = "another-session"
    path.write_text(json.dumps(journal), encoding="utf-8")
    reopened = FileCheckpointStore(log, workspace)
    listed = await reopened.load()
    assert listed["state"] == "unavailable"
    assert listed["warnings"]
    assert (workspace / "a.txt").read_text() == "old"
    assert json.loads(path.read_text()) == journal


def test_restore_fact_requires_runtime_origin_and_the_matching_revision():
    from box_agent.session_history import is_code_restore_fact
    event = {"type": "user/message", "data": {"source": "user", "name": "file_restore",
             "code_checkpoint_restore": {"operation_id": "restore-id", "mode": "code"}}}
    assert not is_code_restore_fact(event, "restore-id")
    event["data"]["source"] = "runtime"
    assert is_code_restore_fact(event, "restore-id")
    event["data"]["code_checkpoint_restore"] = None
    assert not is_code_restore_fact(event, "restore-id")
    event = {"type": "history/revise", "data": {"revision_id": "different",
             "code_checkpoint_restore": {"operation_id": "restore-id", "mode": "both"}}}
    assert not is_code_restore_fact(event, "restore-id")
