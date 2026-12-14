import asyncio
from dataclasses import fields
import inspect
import json
import threading

import pytest

from box_agent.permission_rules import PermissionRuleEvents, PermissionRulesRuntime
from box_agent.project_approvals import ApprovalChange, ProjectApprovalStore
from box_agent.settings_store import SettingsConflictError, SettingsWrite, settings_path, update_settings
from box_agent.tools.engine.execution import invocation_tool_rules


async def runtime_at(tmp_path, *, permissions=None):
    home, workspace = tmp_path / "home", tmp_path / "work"
    home.mkdir(exist_ok=True)
    workspace.mkdir(exist_ok=True)
    if permissions is not None:
        update_settings(lambda raw: {**raw, "permissions": permissions}, workspace=workspace, scope="local", home=home)
    store = await ProjectApprovalStore.open(workspace, home=home)
    runtime = await PermissionRulesRuntime.load(workspace, home=home, approvals=store)
    return runtime, store, home, workspace


@pytest.mark.asyncio
async def test_project_allows_are_pending_while_deny_and_ask_are_active(tmp_path):
    runtime, _, _, _ = await runtime_at(tmp_path, permissions={"allow": ["Write"], "ask": ["Bash"], "deny": ["Read(secret)"]})
    by_kind = {item["decision"]: item for item in runtime.list()["entries"]}
    assert by_kind["allow"]["active"] is False
    assert by_kind["ask"]["active"] is by_kind["deny"]["active"] is True
    assert runtime.invocation_rules().allowed == ()


@pytest.mark.asyncio
async def test_approve_revoke_and_fingerprint_recheck(tmp_path):
    runtime, store, home, workspace = await runtime_at(tmp_path, permissions={"allow": ["Write"]})
    original = runtime.snapshot
    entry = runtime.list()["entries"][0]
    with pytest.raises(RuntimeError, match="active turn"):
        await runtime.manage("approve", entry_id=entry["id"], expected_fingerprint=entry["fingerprint"], is_idle=lambda: False)
    assert runtime.snapshot is original
    await runtime.manage("approve", entry_id=entry["id"], expected_fingerprint=entry["fingerprint"], is_idle=lambda: True)
    assert runtime.list()["entries"][0]["active"] is True
    assert json.loads(store.path.read_text(encoding="utf-8"))["entries"][0]["workspace"] == str(workspace.resolve())
    await runtime.manage("revoke", entry_id=entry["id"], expected_fingerprint=entry["fingerprint"], is_idle=lambda: True)
    assert runtime.list()["entries"][0]["active"] is False
    update_settings(lambda raw: {**raw, "permissions": {"allow": ["Bash"]}}, workspace=workspace, scope="local", home=home)
    with pytest.raises(SettingsConflictError):
        await runtime.manage("approve", entry_id=entry["id"], expected_fingerprint=entry["fingerprint"], is_idle=lambda: True)


@pytest.mark.asyncio
async def test_disk_edits_list_and_rebind_do_not_expand_live_snapshot(tmp_path):
    runtime, store, home, workspace = await runtime_at(tmp_path)
    original = runtime.snapshot
    update_settings(lambda raw: {**raw, "permissions": {"allow": ["Bash"]}}, workspace=workspace, home=home)
    assert runtime.list()["entries"] == []
    inherited = runtime.rebind(store.rebind())
    assert inherited.snapshot is original
    await runtime.manage("reload", is_idle=lambda: True)
    assert len(runtime.invocation_rules().allowed) == 1
    assert inherited.snapshot is original


@pytest.mark.asyncio
async def test_persistent_rule_saves_local_and_approval_before_publication(tmp_path):
    runtime, store, home, workspace = await runtime_at(tmp_path, permissions={"ask": ["Read(secret)"]})
    generation = runtime.snapshot.generation
    assert await runtime.save_rule("Bash(echo exact)", generation)
    data = json.loads(settings_path(workspace, scope="local", home=home).read_text(encoding="utf-8"))
    assert data["permissions"] == {"ask": ["Read(secret)"], "allow": ["Bash(echo exact)"]}
    assert runtime.invocation_rules().allowed[0].text == "Bash(echo exact)"
    assert store.is_approved(next(entry for entry in runtime.snapshot.entries if entry.decision == "allow").target())
    with pytest.raises(SettingsConflictError):
        await runtime.save_rule("Bash(echo stale)", generation)


@pytest.mark.asyncio
async def test_save_failure_rolls_back_local_and_never_publishes(tmp_path, monkeypatch):
    runtime, store, home, workspace = await runtime_at(tmp_path)
    original = runtime.snapshot
    async def fail(*args):
        raise OSError("fixture approval failure")
    monkeypatch.setattr(store, "set_approved", fail)
    with pytest.raises(OSError, match="approval failure"):
        await runtime.save_rule("Bash(echo exact)", original.generation)
    assert runtime.snapshot is original
    assert not settings_path(workspace, scope="local", home=home).exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["add", "delete", "save"])
async def test_rule_write_keeps_publication_error_when_rollback_fails(tmp_path, monkeypatch, action):
    runtime, _, _, _ = await runtime_at(tmp_path, permissions={"ask": ["Read(example)"]})
    original = runtime.snapshot
    failure = ValueError("fixture publication failure")
    conflict = SettingsConflictError("fixture rollback conflict")

    def reject_candidate(*args, **kwargs):
        raise failure

    def reject_rollback(self):
        raise conflict

    monkeypatch.setattr(runtime, "_candidate", reject_candidate)
    monkeypatch.setattr(SettingsWrite, "rollback", reject_rollback)
    with pytest.raises(ValueError) as caught:
        if action == "save":
            await runtime.save_rule("Bash(echo exact)", original.generation)
        elif action == "add":
            await runtime.manage("add", rule_action="ask", rule_text="Write", scope="local", is_idle=lambda: True)
        else:
            entry = original.entries[0]
            await runtime.manage("delete", entry_id=entry.id, expected_fingerprint=entry.fingerprint, is_idle=lambda: True)
    assert caught.value is failure
    assert failure.__cause__ is conflict
    assert runtime.snapshot is original


@pytest.mark.asyncio
async def test_cancel_during_owned_write_settles_and_rolls_back(tmp_path, monkeypatch):
    import box_agent.permission_rules as module
    runtime, store, home, workspace = await runtime_at(tmp_path)
    original = runtime.snapshot
    entered, release = threading.Event(), threading.Event()
    update = module.update_settings
    def blocked(*args, **kwargs):
        receipt = update(*args, **kwargs)
        entered.set()
        assert release.wait(5)
        return receipt
    monkeypatch.setattr(module, "update_settings", blocked)
    task = asyncio.create_task(runtime.save_rule("Bash(echo exact)", original.generation))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert runtime.snapshot is original
    assert not settings_path(workspace, scope="local", home=home).exists()
    assert not store.path.exists()


def test_approval_receipt_keeps_public_constructor_and_fields():
    names = ["store", "write", "previous", "published"]
    assert list(inspect.signature(ApprovalChange).parameters) == names
    assert [item.name for item in fields(ApprovalChange)] == names


@pytest.mark.asyncio
@pytest.mark.parametrize("first_approved", [False, True])
@pytest.mark.parametrize("later_approved", [False, True])
async def test_approval_rollback_preserves_later_live_publication(tmp_path, first_approved, later_approved):
    runtime, store, _, _ = await runtime_at(tmp_path, permissions={"allow": ["Write"]})
    target = runtime.snapshot.entries[0].target()
    if not first_approved:
        await store.set_approved(target, True)
    earlier = await store.set_approved(target, first_approved)
    await store.set_approved(target, later_approved)
    later_records = store._records
    content, identity = store.path.read_bytes(), store.path.stat()

    with pytest.raises(SettingsConflictError):
        await earlier.rollback()

    assert store._records is later_records
    assert store.is_approved(target) is later_approved
    assert store.path.read_bytes() == content
    current = store.path.stat()
    assert (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) == (
        identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
    )


@pytest.mark.asyncio
async def test_repeated_approval_rollback_preserves_new_empty_publication(tmp_path):
    runtime, store, _, _ = await runtime_at(tmp_path, permissions={"allow": ["Write"]})
    target = runtime.snapshot.entries[0].target()
    await store.set_approved(target, True)
    original_records = store._records
    earlier = await store.set_approved(target, False)
    await earlier.rollback()
    assert store._records is original_records
    assert store.is_approved(target)

    await store.set_approved(target, False)
    later_records = store._records
    content, identity = store.path.read_bytes(), store.path.stat()
    with pytest.raises(SettingsConflictError):
        await earlier.rollback()

    assert store._records is later_records
    assert not store.is_approved(target)
    assert store.path.read_bytes() == content
    current = store.path.stat()
    assert (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) == (
        identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("same_bytes", [False, True], ids=["different-bytes", "same-bytes"])
async def test_cancelled_approval_write_retains_both_diagnostic_branches(tmp_path, monkeypatch, same_bytes):
    import box_agent.project_approvals as module

    runtime, store, home, workspace = await runtime_at(tmp_path, permissions={"allow": ["Write"]})
    target = runtime.snapshot.entries[0].target()
    original_records = store._records
    entered, release = threading.Event(), threading.Event()
    run_io = module.run_session_io
    rollback = SettingsWrite.rollback
    held = False
    cancellations = []
    original_cause = ValueError("approval write cause")
    original_context = LookupError("approval write context")
    cleanup_cause = OSError("approval rollback cause")
    cleanup_context = RuntimeError("approval rollback context")

    async def hold_persist(operation, *args, **kwargs):
        nonlocal held
        if operation.__name__ == "persist" and not held:
            held = True

            def completed_write():
                value = operation(*args, **kwargs)
                entered.set()
                assert release.wait(5)
                return value

            try:
                return await run_io(completed_write)
            except asyncio.CancelledError as error:
                cancellations.append(error)
                error.__cause__, error.__context__ = original_cause, original_context
                raise
        return await run_io(operation, *args, **kwargs)

    def record_rollback(write):
        try:
            return rollback(write)
        except SettingsConflictError as error:
            error.__cause__, error.__context__ = cleanup_cause, cleanup_context
            raise

    monkeypatch.setattr(module, "run_session_io", hold_persist)
    monkeypatch.setattr(SettingsWrite, "rollback", record_rollback)
    task = asyncio.create_task(store.set_approved(target, True))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        later = await ProjectApprovalStore.open(workspace, home=home)
        await later.set_approved(target, same_bytes)
        content, identity = store.path.read_bytes(), store.path.stat()
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError) as caught:
            await asyncio.wait_for(task, 5)
        assert task.cancelled() and len(cancellations) == 1
        pending, seen = [caught.value], set()
        while pending:
            error = pending.pop()
            if id(error) in seen:
                continue
            seen.add(id(error))
            pending.extend(item for item in (error.__cause__, error.__context__) if item is not None)
        assert all(id(error) in seen for error in (
            cancellations[0], original_cause, original_context, cleanup_cause, cleanup_context,
        ))
        assert store._records is original_records
        assert store.path.read_bytes() == content
        current = store.path.stat()
        assert (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) == (
            identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
        )
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_event_binding_ends_at_yield_and_allows_other_task_close(tmp_path):
    runtime, _, _, _ = await runtime_at(tmp_path)
    seen = []
    async def events():
        try:
            seen.append(invocation_tool_rules.get())
            yield "first"
        finally:
            seen.append(invocation_tool_rules.get())
    wrapped = PermissionRuleEvents(events(), runtime)
    assert await wrapped.__anext__() == "first"
    assert invocation_tool_rules.get() is None
    await asyncio.create_task(wrapped.aclose())
    assert invocation_tool_rules.get() is None
    assert all(rule.workspace == runtime.workspace for rule in seen)


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict_at", ["leaf", "settings", "both"])
async def test_cancelled_rule_save_keeps_newer_settings_and_approval_writes(tmp_path, monkeypatch, conflict_at):
    import box_agent.permission_rules as rules_module
    import box_agent.project_approvals as approvals_module

    runtime, store, home, workspace = await runtime_at(tmp_path, permissions={"ask": ["Read(secret)"]})
    original = runtime.snapshot
    original_records = store._records
    path = settings_path(workspace, scope="local", home=home)
    before = path.read_bytes()
    entered, release = threading.Event(), threading.Event()
    candidate = runtime._candidate
    original_io = approvals_module.run_session_io
    held = False
    candidates = 0
    primary_cancellations = []
    original_cause = ValueError("rule save cause")
    original_context = LookupError("rule save context")
    cleanup_diagnostics = []
    rollback = SettingsWrite.rollback

    async def record_io(operation, *args, **kwargs):
        try:
            return await original_io(operation, *args, **kwargs)
        except asyncio.CancelledError as error:
            if not primary_cancellations:
                primary_cancellations.append(error)
                error.__cause__, error.__context__ = original_cause, original_context
            raise

    def record_rollback(write):
        try:
            return rollback(write)
        except SettingsConflictError as error:
            cause, context = OSError("rollback cause"), RuntimeError("rollback context")
            cleanup_diagnostics.extend((cause, context))
            error.__cause__, error.__context__ = cause, context
            raise

    async def hold_approval_receipt(operation, *args, **kwargs):
        nonlocal held
        if operation.__name__ == "persist" and not held:
            held = True

            def completed_write():
                value = operation(*args, **kwargs)
                entered.set()
                assert release.wait(5)
                return value

            return await record_io(completed_write)
        return await record_io(operation, *args, **kwargs)

    def hold_prepublication(generation):
        nonlocal candidates
        value = candidate(generation)
        candidates += 1
        if candidates == 2:
            entered.set()
            assert release.wait(5)
        return value

    monkeypatch.setattr(rules_module, "run_session_io", record_io)
    monkeypatch.setattr(SettingsWrite, "rollback", record_rollback)
    if conflict_at in {"leaf", "both"}:
        monkeypatch.setattr(approvals_module, "run_session_io", hold_approval_receipt)
    else:
        monkeypatch.setattr(approvals_module, "run_session_io", record_io)
        monkeypatch.setattr(runtime, "_candidate", hold_prepublication)
    cancellations = []

    async def save_rule():
        try:
            return await runtime.save_rule("Bash(echo exact)", original.generation)
        except asyncio.CancelledError as error:
            cancellations.append(error)
            raise

    task = asyncio.create_task(save_rule())
    newer = {}
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        settings_written, approvals_written = path.read_bytes(), store.path.read_bytes()
        task.cancel()
        if conflict_at in {"leaf", "both"}:
            target = next(entry.target() for entry in candidate(original.generation + 1).entries
                          if entry.decision == "allow")
            later_store = await ProjectApprovalStore.open(workspace, home=home)
            await later_store.set_approved(target, True)
            assert store.path.read_bytes() == approvals_written
            newer[store.path] = (approvals_written, store.path.stat())
        if conflict_at in {"settings", "both"}:
            await asyncio.to_thread(update_settings, lambda raw: dict(raw),
                                    workspace=workspace, scope="local", home=home)
            assert path.read_bytes() == settings_written
            newer[path] = (settings_written, path.stat())
        release.set()
        with pytest.raises(asyncio.CancelledError) as cancelled:
            await asyncio.wait_for(task, 5)
        assert task.cancelled()
        assert len(cancellations) == 1
        assert isinstance(cancellations[0].__cause__, SettingsConflictError)
        pending, seen, conflicts = [cancelled.value], set(), []
        while pending:
            error = pending.pop()
            if id(error) in seen:
                continue
            seen.add(id(error))
            if isinstance(error, SettingsConflictError):
                conflicts.append(error)
            pending.extend(item for item in (error.__cause__, error.__context__) if item is not None)
        assert id(cancellations[0]) in seen and id(primary_cancellations[0]) in seen
        assert id(original_cause) in seen and id(original_context) in seen
        assert len(cleanup_diagnostics) == 2 * len(newer)
        assert all(id(error) in seen for error in cleanup_diagnostics)
        assert len(conflicts) == len(newer)
        assert all(any(str(target) in str(error) for error in conflicts) for target in newer)
        for target, (content, identity) in newer.items():
            assert target.read_bytes() == content
            current = target.stat()
            assert (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) == (
                identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
            )
        assert runtime.snapshot is original and store._records is original_records
        if conflict_at == "leaf":
            assert path.read_bytes() == before
        if conflict_at == "settings":
            assert not store.path.exists()
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("newer", ["none", "same_bytes", "different_bytes"])
@pytest.mark.parametrize("cancel", [False, True])
async def test_manage_receipt_cleanup_preserves_cancel_and_newer_writer(tmp_path, monkeypatch, newer, cancel):
    import box_agent.permission_rules as module

    runtime, store, home, workspace = await runtime_at(tmp_path, permissions={"allow": ["Write"]})
    snapshot, records = runtime.snapshot, store._records
    entry = snapshot.entries[0]
    entered, release = asyncio.Event(), asyncio.Event()
    original_io = module.run_session_io
    candidates = 0
    original_cancel = []
    previous_cause = RuntimeError("earlier cancellation cause")
    previous_context = ValueError("earlier cancellation context")
    cleanup_cause = OSError("approval rollback cause")
    cleanup_context = LookupError("approval rollback context")
    rollback = ApprovalChange.rollback

    async def record_rollback(change):
        try:
            await rollback(change)
        except SettingsConflictError as error:
            error.__cause__, error.__context__ = cleanup_cause, cleanup_context
            raise

    monkeypatch.setattr(ApprovalChange, "rollback", record_rollback)

    async def hold_candidate(operation, *args, **kwargs):
        nonlocal candidates
        value = await original_io(operation, *args, **kwargs)
        if getattr(operation, "__self__", None) is runtime and getattr(operation, "__name__", "") == "_candidate":
            candidates += 1
            if candidates == 2:
                entered.set()
                try:
                    await release.wait()
                except asyncio.CancelledError as error:
                    error.__cause__ = previous_cause
                    error.__context__ = previous_context
                    original_cancel.append(error)
                    raise
                raise ValueError("candidate verification failed")
        return value

    monkeypatch.setattr(module, "run_session_io", hold_candidate)
    task = asyncio.create_task(runtime.manage("approve", entry_id=entry.id,
        expected_fingerprint=entry.fingerprint, is_idle=lambda: True))
    replacement = None
    try:
        await asyncio.wait_for(entered.wait(), 3)
        written = store.path.read_bytes()
        if newer != "none":
            later = await ProjectApprovalStore.open(workspace, home=home)
            await later.set_approved(entry.target(), newer == "same_bytes")
            replacement = (store.path.read_bytes(), store.path.stat())
            assert (replacement[0] == written) is (newer == "same_bytes")
        if cancel:
            task.cancel()
        else:
            release.set()
        expected = asyncio.CancelledError if cancel else (ValueError if newer == "none" else SettingsConflictError)
        with pytest.raises(expected) as caught:
            await asyncio.wait_for(task, 3)
        assert task.cancelled() is cancel
        assert runtime.snapshot is snapshot and store._records is records
        pending, seen, errors = [caught.value], set(), []
        while pending:
            error = pending.pop()
            if id(error) in seen:
                continue
            seen.add(id(error))
            errors.append(error)
            pending.extend(item for item in (error.__cause__, error.__context__) if item is not None)
        if cancel:
            assert len(original_cancel) == 1 and id(original_cancel[0]) in seen
            assert id(previous_cause) in seen and id(previous_context) in seen
            if replacement is not None:
                assert id(cleanup_cause) in seen and id(cleanup_context) in seen
        if replacement is not None:
            assert any(isinstance(error, SettingsConflictError) for error in errors)
            content, identity = replacement
            assert store.path.read_bytes() == content
            current = store.path.stat()
            assert (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) == (
                identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
            )
        else:
            assert not store.path.exists()
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
