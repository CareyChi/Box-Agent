from __future__ import annotations

import asyncio
from contextlib import closing
from copy import deepcopy
import errno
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


def _exception_graph(error):
    pending, found = [error], {}
    while pending:
        item = pending.pop()
        if item is not None and id(item) not in found:
            found[id(item)] = item
            pending.extend((item.__cause__, item.__context__))
    return found


@pytest.mark.parametrize("stage", ["prepare", "commit"])
@pytest.mark.parametrize("repeat_cancel", [False, True])
async def test_cancelled_checkpoint_io_keeps_original_cancel_and_diagnostics(
        checkpoint_env, monkeypatch, stage, repeat_cancel):
    import errno

    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    plan = await store.prepare_restore() if stage == "commit" else None
    entered, release = threading.Event(), threading.Event()
    cancel_cause, cancel_context = RuntimeError("cancel cause"), ValueError("cancel context")
    io_cause, io_context = RuntimeError("I/O cause"), ValueError("I/O context")
    failure = OSError(errno.ENOSPC, "late checkpoint I/O failure")
    failure.__cause__, failure.__context__ = io_cause, io_context
    cancellations, deliveries = [], []
    task = None
    original_shield, original_wait = asyncio.shield, asyncio.wait

    def observe(error):
        if asyncio.current_task() is task and not cancellations:
            error.__cause__, error.__context__ = cancel_cause, cancel_context
            cancellations.append(error)

    async def shield(*args, **kwargs):
        try:
            return await original_shield(*args, **kwargs)
        except asyncio.CancelledError as error:
            observe(error)
            raise

    async def wait(*args, **kwargs):
        try:
            return await original_wait(*args, **kwargs)
        except asyncio.CancelledError as error:
            observe(error)
            raise

    def fail_write(*args):
        entered.set()
        assert release.wait(5)
        raise failure

    monkeypatch.setattr(asyncio, "shield", shield)
    monkeypatch.setattr(asyncio, "wait", wait)
    monkeypatch.setattr(store, "_put_blob" if stage == "prepare" else "_save_journal", fail_write)
    count = log.event_count

    async def invoke():
        try:
            return await (store.prepare_restore() if stage == "prepare" else store.restore(plan))
        except asyncio.CancelledError as error:
            deliveries.append(error)
            raise

    task = asyncio.create_task(invoke())
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        assert task.cancel("original checkpoint cancellation")
        await asyncio.sleep(0)
        if repeat_cancel:
            assert task.cancel("later cancellation")
            await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError) as caught:
            await asyncio.wait_for(task, 5)
    finally:
        release.set()
    assert task.cancelled()
    assert deliveries == cancellations and len(deliveries) == 1
    assert deliveries[0].args == ("original checkpoint cancellation",)
    reachable = _exception_graph(caught.value)
    assert all(id(error) in reachable for error in (
        cancellations[0], cancel_cause, cancel_context, failure, io_cause, io_context))
    assert (workspace / "a.txt").read_text() == "new"
    assert log.event_count == count


@pytest.mark.parametrize("stage", ["prepare", "commit"])
async def test_checkpoint_io_without_cancellation_keeps_original_error(checkpoint_env, monkeypatch, stage):
    import errno

    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    plan = await store.prepare_restore() if stage == "commit" else None
    failure = OSError(errno.ENOSPC, "checkpoint I/O failure")
    cause, context = RuntimeError("I/O cause"), ValueError("I/O context")
    failure.__cause__, failure.__context__ = cause, context

    def fail_write(*args):
        raise failure

    monkeypatch.setattr(store, "_put_blob" if stage == "prepare" else "_save_journal", fail_write)
    count = log.event_count
    with pytest.raises(OSError) as caught:
        await (store.prepare_restore() if stage == "prepare" else store.restore(plan))
    assert caught.value is failure
    assert failure.__cause__ is cause and failure.__context__ is context
    assert (workspace / "a.txt").read_text() == "new"
    assert log.event_count == count


def _legacy_checkpoint_layout(store):
    root = store.log.path.parent / "code-checkpoints"
    for path in list(store.root.iterdir()):
        path.rename(root / path.name)
    store.root.rmdir()
    manifest = root / "manifest.json"
    value = json.loads(manifest.read_text())
    value.pop("log_identity")
    manifest.write_text(json.dumps(value), encoding="utf-8")
    for path in (root / "journals").glob("*.json"):
        value = json.loads(path.read_text())
        value.pop("log_identity")
        path.write_text(json.dumps(value), encoding="utf-8")
    return root


def _checkpoint_evidence(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _rebuild_log(log, workspace, monkeypatch):
    from box_agent import session_log

    log.close()
    with log.path.open("ab") as stream:
        stream.write(b"invalid committed JSON\n")
    with monkeypatch.context() as patch:
        patch.setattr(session_log.time, "time", lambda: log.header["createdAt"] / 1000)
        recovered = SessionLog.open(log.path.parent.parent, session_id=log.header["id"], cwd=workspace, recover=True)
    assert recovered.header["createdAt"] == log.header["createdAt"]
    assert recovered.header["recoverySource"] and recovered.events == ()
    return recovered


@pytest.mark.parametrize("legacy", [False, True])
async def test_rebuilt_log_empty_turn_cannot_borrow_old_checkpoint(checkpoint_env, monkeypatch, legacy):
    workspace, log, store = checkpoint_env
    old = await recorded_change(checkpoint_env, before="old-history-" * 64, after="current-file")
    old_root = _legacy_checkpoint_layout(store) if legacy else store.root
    evidence = _checkpoint_evidence(old_root)
    recovered = _rebuild_log(log, workspace, monkeypatch)
    with closing(recovered):
        fresh = FileCheckpointStore(recovered, workspace)
        listed = await fresh.load()
        assert listed["state"] == "ready" and listed["checkpoints"] == [] and listed["operations"] == []
        if legacy:
            old_root, = log.path.parent.glob("code-checkpoints.isolated-*")
        assert _checkpoint_evidence(old_root) == evidence
        empty = await begin(recovered, fresh, 1)
        assert old.row["start_seq"] == empty.row["start_seq"] == 1
        assert (await finish(recovered, fresh, empty))["files"] == []
        plan = await fresh.prepare_restore()
        assert plan.checkpoint_ids == [empty.row["id"]] and plan.files == []
        assert (await fresh.restore(plan))["state"] == "restored"
        assert (workspace / "a.txt").read_text() == "current-file"
        monkeypatch.setattr(checkpoints, "MAX_BODY_BYTES", 64)
        new = await begin(recovered, fresh, 2)
        with new.bind():
            await write(workspace, "a.txt", "fresh-after")
        assert (await finish(recovered, fresh, new))["state"] == "ready"
        assert (await fresh.restore(await fresh.prepare_restore()))["state"] == "restored"
        assert (workspace / "a.txt").read_text() == "current-file"
        assert fresh._body_bytes() <= 64
        assert _checkpoint_evidence(old_root) == evidence
        manifest = json.loads(fresh.manifest.read_text())
        assert manifest["log_identity"]["recoverySource"] == recovered.header["recoverySource"]
        assert fresh.root.name != store.root.name
        assert all("log_identity" not in operation for operation in (await fresh.list())["operations"])


class _InterruptedCheckpointProcess(BaseException):
    pass


async def _interrupt_checkpoint_restore(store, monkeypatch):
    plan = await store.prepare_restore()
    original = store._replace

    def interrupted(journal, entry, **kwargs):
        original(journal, entry, **kwargs)
        raise _InterruptedCheckpointProcess()

    with monkeypatch.context() as patch:
        patch.setattr(store, "_replace", interrupted)
        with pytest.raises(_InterruptedCheckpointProcess):
            await store.restore(plan)
    return plan


async def test_rebuilt_log_ignores_old_journal_and_recovers_its_new_generation(checkpoint_env, monkeypatch):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    old_plan = await _interrupt_checkpoint_restore(store, monkeypatch)
    old_root = store.root
    evidence = _checkpoint_evidence(old_root)
    assert (workspace / "a.txt").read_text() == "old"
    recovered = _rebuild_log(log, workspace, monkeypatch)
    with closing(recovered):
        fresh = FileCheckpointStore(recovered, workspace)
        assert (await fresh.load())["state"] == "ready"
        assert fresh.rows == [] and fresh.journals == {}
        assert (workspace / "a.txt").read_text() == "old"
        assert _checkpoint_evidence(old_root) == evidence
        capture = await begin(recovered, fresh, 1)
        with capture.bind():
            await write(workspace, "a.txt", "new-generation")
        await finish(recovered, fresh, capture)
        plan = await _interrupt_checkpoint_restore(fresh, monkeypatch)
        assert (workspace / "a.txt").read_text() == "old"
        active_root = fresh.root
    with closing(SessionLog.open(log.path.parent.parent, session_id=store.session_id, cwd=workspace)) as reopened:
        fresh = FileCheckpointStore(reopened, workspace)
        assert (await fresh.load())["state"] == "ready"
        assert fresh.root == active_root and set(fresh.journals) == {plan.operation_id}
        assert fresh.journals[plan.operation_id]["state"] == "aborted"
        assert old_plan.operation_id not in fresh.journals
        assert (workspace / "a.txt").read_text() == "new-generation"
        assert _checkpoint_evidence(old_root) == evidence


@pytest.mark.parametrize("foreign", ["manifest", "journal", "unbound_journal"])
async def test_foreign_checkpoint_identity_isolates_the_complete_store(checkpoint_env, monkeypatch, foreign):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    plan = await _interrupt_checkpoint_restore(store, monkeypatch)
    path = store.manifest if foreign == "manifest" else store.root / "journals" / (plan.operation_id + ".json")
    value = json.loads(path.read_text())
    if foreign == "unbound_journal":
        value.pop("log_identity")
    else:
        value["log_identity"]["recoverySource"] = "session.recovery-other.jsonl"
    path.write_text(json.dumps(value), encoding="utf-8")
    root = store.root
    evidence = _checkpoint_evidence(root)
    fresh = FileCheckpointStore(log, workspace)
    listed = await fresh.load()
    isolated, = root.parent.glob(root.name + ".isolated-*")
    assert _checkpoint_evidence(isolated) == evidence
    assert listed["state"] == "ready" and listed["checkpoints"] == [] and listed["operations"] == []
    assert listed["warnings"] and (workspace / "a.txt").read_text() == "old"
    capture = await begin(log, fresh, 2)
    with capture.bind():
        await write(workspace, "a.txt", "new-owned")
    assert (await finish(log, fresh, capture))["state"] == "ready"
    assert (await fresh.restore(await fresh.prepare_restore()))["state"] == "restored"
    assert (workspace / "a.txt").read_text() == "old"
    assert _checkpoint_evidence(isolated) == evidence


@pytest.mark.parametrize("interrupted", [False, True])
async def test_legacy_checkpoint_identity_migration_resumes_before_journal_recovery(
        checkpoint_env, monkeypatch, interrupted):
    workspace, log, store = checkpoint_env
    old = await recorded_change(checkpoint_env)
    plan = await _interrupt_checkpoint_restore(store, monkeypatch)
    legacy_root = _legacy_checkpoint_layout(store)
    log.close()
    if interrupted:
        with closing(SessionLog.open(log.path.parent.parent, session_id=store.session_id, cwd=workspace)) as reopened:
            migrating = FileCheckpointStore(reopened, workspace)

            def unavailable_manifest():
                raise OSError("interrupted manifest migration")

            with monkeypatch.context() as patch:
                patch.setattr(migrating, "_save", unavailable_manifest)
                assert (await migrating.load())["state"] == "unavailable"
            assert "log_identity" not in json.loads((legacy_root / "manifest.json").read_text())
            journal = json.loads((legacy_root / "journals" / (plan.operation_id + ".json")).read_text())
            assert journal["log_identity"] == migrating.log_identity
            assert journal["state"] == "restoring"
            assert (workspace / "a.txt").read_text() == "old"
    with closing(SessionLog.open(log.path.parent.parent, session_id=store.session_id, cwd=workspace)) as reopened:
        migrated = FileCheckpointStore(reopened, workspace)
        listed = await migrated.load()
        assert listed["state"] == "ready" and migrated.root == legacy_root
        assert [row["id"] for row in migrated.rows] == [old.row["id"]]
        assert migrated.journals[plan.operation_id]["state"] == "aborted"
        assert (workspace / "a.txt").read_text() == "new"
        assert json.loads(migrated.manifest.read_text())["log_identity"] == migrated.log_identity
        assert (await migrated.restore(await migrated.prepare_restore()))["state"] == "restored"
        assert (workspace / "a.txt").read_text() == "old"


@pytest.mark.parametrize("phase", ["prepare", "commit"])
@pytest.mark.parametrize("cancel", [False, True], ids=["ordinary-error", "cancelled"])
async def test_checkpoint_io_failure_preserves_cancellation_and_diagnostics(
    checkpoint_env, monkeypatch, phase, cancel,
):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    entered, release = threading.Event(), threading.Event()
    io_error = OSError(errno.ENOSPC, "checkpoint fixture write failed")
    io_cause, io_context = ValueError("IO cause"), RuntimeError("IO context")
    io_error.__cause__, io_error.__context__ = io_cause, io_context
    cancel_cause, cancel_context = ValueError("cancel cause"), RuntimeError("cancel context")
    cancellations = []
    task = None
    original_shield, original_wait = asyncio.shield, asyncio.wait

    async def observed_shield(awaitable):
        try:
            return await original_shield(awaitable)
        except asyncio.CancelledError as error:
            if asyncio.current_task() is task:
                error.__cause__, error.__context__ = cancel_cause, cancel_context
                cancellations.append(error)
            raise

    async def observed_wait(awaitables):
        try:
            return await original_wait(awaitables)
        except asyncio.CancelledError as error:
            if asyncio.current_task() is task and not cancellations:
                error.__cause__, error.__context__ = cancel_cause, cancel_context
                cancellations.append(error)
            raise

    def fail_write(*args):
        entered.set()
        assert release.wait(5)
        raise io_error

    if phase == "prepare":
        monkeypatch.setattr(store, "_put_blob", fail_write)
        operation = store.prepare_restore()
    else:
        plan = await store.prepare_restore()
        monkeypatch.setattr(store, "_save_journal", fail_write)
        operation = store.restore(plan)
    monkeypatch.setattr(asyncio, "shield", observed_shield)
    monkeypatch.setattr(asyncio, "wait", observed_wait)
    count = log.event_count
    task = asyncio.create_task(operation)
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        if cancel:
            assert task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError if cancel else OSError) as caught:
            await task
        assert task.cancelled() is cancel
        if cancel:
            pending, reachable = [caught.value], {}
            while pending:
                error = pending.pop()
                if id(error) in reachable:
                    continue
                reachable[id(error)] = error
                pending.extend(link for link in (error.__cause__, error.__context__) if link is not None)
            assert cancellations
            assert all(id(error) in reachable for error in (
                *cancellations, cancel_cause, cancel_context, io_error, io_cause, io_context,
            ))
        else:
            assert caught.value is io_error
            assert caught.value.__cause__ is io_cause and caught.value.__context__ is io_context
        assert (workspace / "a.txt").read_text() == "new"
        assert log.event_count == count
        assert store.journals == {}
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("legacy", [False, True], ids=["bound", "legacy"])
async def test_rebuilt_log_cannot_borrow_old_checkpoints_and_new_generation_reopens(checkpoint_env, monkeypatch, legacy):
    workspace, log, store = checkpoint_env
    old = await recorded_change(checkpoint_env)
    old_root = _legacy_checkpoint_layout(store) if legacy else store.root
    old_bytes = _checkpoint_evidence(old_root)
    with closing(_rebuild_log(log, workspace, monkeypatch)) as recovered:
        current = FileCheckpointStore(recovered, workspace)
        assert (await current.load())["state"] == "ready"
        assert current.root != old_root and not current.rows and not current.journals
        if legacy:
            old_root, = log.path.parent.glob("code-checkpoints.isolated-*")
        fresh = await begin(recovered, current, 1)
        row = await finish(recovered, current, fresh)
        assert old.row["start_seq"] == fresh.row["start_seq"]
        assert row["files"] == [] and row["state"] == "ready"
        assert [item["id"] for item in (await current.list())["checkpoints"] if item["active"]] == [fresh.row["id"]]
        plan = await current.prepare_restore()
        assert plan.checkpoint_ids == [fresh.row["id"]] and plan.files == []
        assert (await current.restore(plan))["state"] == "restored"
        assert (workspace / "a.txt").read_text() == "new"
        await recorded_change((workspace, recovered, current), turn=2, path="fresh.txt", before="fresh old", after="fresh new")
        result = await current.restore(await current.prepare_restore())
        assert result["state"] == "restored"
        assert (workspace / "fresh.txt").read_text() == "fresh old"
        current_root, current_identity = current.root, current.log_identity
        assert _checkpoint_evidence(old_root) == old_bytes
    with closing(SessionLog.open(log.path.parent.parent, session_id=log.header["id"], cwd=workspace)) as reopened:
        current = FileCheckpointStore(reopened, workspace)
        assert (await current.load())["state"] == "ready"
        assert current.root == current_root and current.log_identity == current_identity
        assert old.row["id"] not in {row["id"] for row in current.rows}
        assert (await current.restore(await current.prepare_restore()))["operation_id"] == result["operation_id"]
        assert _checkpoint_evidence(old_root) == old_bytes


@pytest.mark.parametrize("state", ["ready", "restoring", "restored"])
async def test_legacy_checkpoint_namespace_migrates_only_on_unrebuilt_log(checkpoint_env, monkeypatch, state):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    operation_id = None
    if state == "restoring":
        operation_id = (await _interrupt_checkpoint_restore(store, monkeypatch)).operation_id
    elif state == "restored":
        operation_id = (await store.restore(await store.prepare_restore()))["operation_id"]
    legacy = _legacy_checkpoint_layout(store)
    log.close()
    with closing(SessionLog.open(log.path.parent.parent, session_id=log.header["id"], cwd=workspace)) as reopened:
        assert not reopened.header.get("recoverySource")
        current = FileCheckpointStore(reopened, workspace)
        listed = await current.load()
        assert listed["state"] == "ready" and not listed["warnings"]
        assert current.root == legacy and legacy.exists()
        assert json.loads(current.manifest.read_text())["log_identity"] == current.log_identity
        if operation_id is not None:
            journal = json.loads((current.root / "journals" / (operation_id + ".json")).read_text())
            assert journal["log_identity"] == current.log_identity
            assert journal["state"] == ("aborted" if state == "restoring" else "restored")
        assert all("log_identity" not in operation for operation in listed["operations"])
        result = await current.restore(await current.prepare_restore())
        assert result["state"] == "restored"
        assert (workspace / "a.txt").read_text() == "old"
        if state == "restored":
            assert result["operation_id"] == operation_id


@pytest.mark.parametrize("legacy", [False, True], ids=["bound", "legacy"])
async def test_rebuilt_log_preserves_old_pending_journal_without_compensation(checkpoint_env, monkeypatch, legacy):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    operation_id = (await _interrupt_checkpoint_restore(store, monkeypatch)).operation_id
    assert (workspace / "a.txt").read_text() == "old"
    assert store.journals[operation_id]["state"] == "restoring"
    old_root = _legacy_checkpoint_layout(store) if legacy else store.root
    old_bytes = _checkpoint_evidence(old_root)
    with closing(_rebuild_log(log, workspace, monkeypatch)) as recovered:
        current = FileCheckpointStore(recovered, workspace)
        listed = await current.load()
        assert listed["state"] == "ready" and not current.rows and not current.journals
        if legacy:
            old_root, = log.path.parent.glob("code-checkpoints.isolated-*")
        assert (workspace / "a.txt").read_text() == "old"
        assert _checkpoint_evidence(old_root) == old_bytes
        await recorded_change((workspace, recovered, current), before=None, after="current generation")
        assert (await current.restore(await current.prepare_restore()))["state"] == "restored"
        assert (workspace / "a.txt").read_text() == "old"
        assert _checkpoint_evidence(old_root) == old_bytes


@pytest.mark.parametrize("target", ["manifest", "journal"])
@pytest.mark.parametrize("same_store", [False, True], ids=["new-store", "same-store"])
async def test_explicit_log_identity_mismatch_isolates_before_journal_recovery(
    checkpoint_env, monkeypatch, target, same_store,
):
    workspace, log, store = checkpoint_env
    await recorded_change(checkpoint_env)
    operation_id = (await _interrupt_checkpoint_restore(store, monkeypatch)).operation_id
    path = store.manifest if target == "manifest" else store.root / "journals" / (operation_id + ".json")
    value = json.loads(path.read_text())
    value["log_identity"] = "foreign-log-identity"
    path.write_text(json.dumps(value), encoding="utf-8")
    old_bytes = _checkpoint_evidence(store.root)
    current = store if same_store else FileCheckpointStore(log, workspace)
    listed = await current.load()
    assert listed["state"] == "ready" and listed["warnings"]
    assert not current.rows and not current.journals
    isolated, = store.root.parent.glob(store.root.name + ".isolated-*")
    assert _checkpoint_evidence(isolated) == old_bytes
    assert (workspace / "a.txt").read_text() == "old"
    await recorded_change((workspace, log, current), turn=2, before=None, after="current generation")
    assert (await current.restore(await current.prepare_restore()))["state"] == "restored"
    assert (workspace / "a.txt").read_text() == "old"
    assert _checkpoint_evidence(isolated) == old_bytes
