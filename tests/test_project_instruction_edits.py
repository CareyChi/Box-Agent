from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

import box_agent.project_instructions as instructions
from box_agent.project_instructions import ProjectInstructionConflict, ProjectInstructionError, ProjectInstructionRuntime


def _status_with(status, **updates):
    fields = ("st_mode", "st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
    return SimpleNamespace(**{**{name: getattr(status, name) for name in fields}, **updates})


def test_source_read_accepts_different_stat_and_fstat_ctime_semantics(tmp_path, monkeypatch):
    path = tmp_path / "AGENTS.md"
    path.write_bytes(b"unchanged instruction\r\n")
    status = path.stat()
    original_fstat = os.fstat

    def windows_style_fstat(descriptor):
        opened = original_fstat(descriptor)
        return _status_with(opened, st_ctime_ns=status.st_ctime_ns + 100)

    monkeypatch.setattr(instructions.os, "fstat", windows_style_fstat)
    assert instructions._read_source_bytes(path, status) == b"unchanged instruction\r\n"


@pytest.mark.parametrize("channel", ["descriptor", "path"])
def test_source_read_still_rejects_metadata_change_within_each_stat_api(tmp_path, monkeypatch, channel):
    path = tmp_path / "AGENTS.md"
    path.write_bytes(b"instruction")
    status = path.stat()
    original_fstat, original_stat = os.fstat, Path.stat
    calls = 0

    def changed_fstat(descriptor):
        nonlocal calls
        calls += 1
        opened = original_fstat(descriptor)
        return _status_with(opened, st_ctime_ns=status.st_ctime_ns + 100 + (calls if channel == "descriptor" else 0))

    def changed_stat(target, *args, **kwargs):
        current = original_stat(target, *args, **kwargs)
        return _status_with(current, st_ctime_ns=current.st_ctime_ns + 1) if target == path else current

    monkeypatch.setattr(instructions.os, "fstat", changed_fstat)
    if channel == "path":
        monkeypatch.setattr(Path, "stat", changed_stat)
    with pytest.raises(ProjectInstructionConflict, match="while it was being read"):
        instructions._read_source_bytes(path, status)


@pytest.mark.parametrize("moment", ["before_open", "after_read"])
def test_source_read_rejects_replacement_even_when_size_and_mtime_match(tmp_path, monkeypatch, moment):
    path, replacement = tmp_path / "AGENTS.md", tmp_path / "replacement.md"
    path.write_bytes(b"old rule")
    status = path.stat()
    replacement.write_bytes(b"new rule")
    os.utime(replacement, ns=(status.st_atime_ns, status.st_mtime_ns))
    if moment == "before_open":
        os.replace(replacement, path)
    else:
        original_stat = Path.stat

        def replaced_path(target, *args, **kwargs):
            current = original_stat(target, *args, **kwargs)
            return _status_with(current, st_ino=current.st_ino + 1) if target == path else current

        monkeypatch.setattr(Path, "stat", replaced_path)
    with pytest.raises(ProjectInstructionConflict):
        instructions._read_source_bytes(path, status)


def _runtime(tmp_path: Path) -> ProjectInstructionRuntime:
    workspace, home = tmp_path / "project", tmp_path / "user"
    workspace.mkdir()
    home.mkdir()
    return ProjectInstructionRuntime(workspace, home=home)


async def _source(runtime, path):
    snapshot = await runtime.refresh()
    return next(source for source in snapshot.sources if source.path == path)


async def test_host_can_create_fixed_missing_sources_and_requires_exact_revision(tmp_path):
    runtime = _runtime(tmp_path)
    listing = await runtime.list_sources()
    path = runtime.workspace / "AGENTS.md"
    source = next(source for source in listing["sources"] if Path(source["path"]) == path)
    assert source["revision"] is None and source["editable"] and not source["active"]
    created = await runtime.write_source(source["id"], "first rule\n", expected_revision=None)
    assert created["content"] == "first rule\n"
    assert created["revision"] == hashlib.sha256(b"first rule\n").hexdigest()
    assert path.read_bytes() == b"first rule\n"
    with pytest.raises(ProjectInstructionConflict):
        await runtime.write_source(source["id"], "stale overwrite", expected_revision=None)
    read = await runtime.read_source(source["id"])
    updated = await runtime.write_source(source["id"], "replacement", expected_revision=read["revision"])
    assert updated["revision"] != created["revision"]
    assert "replacement" in (await runtime.snapshot_for_request()).prompt


async def test_source_ids_are_stable_and_binary_revisions_preserve_crlf(tmp_path):
    runtime = _runtime(tmp_path)
    path = runtime.user_root / "AGENTS.md"
    original = b"line one\r\nline two\r\n"
    path.write_bytes(original)
    source = await _source(runtime, path)
    assert source.revision == hashlib.sha256(original).hexdigest()
    read = await runtime.read_source(source.id)
    assert read["content"] == original.decode("utf-8")
    await runtime.write_source(source.id, "replacement\n", expected_revision=source.revision)
    assert (await _source(runtime, path)).id == source.id
    assert path.read_bytes() == b"replacement\n"


async def test_invalid_encoding_keeps_diagnostics_and_can_be_repaired_by_cas(tmp_path):
    runtime = _runtime(tmp_path)
    path = runtime.workspace / "AGENTS.md"
    invalid = b"prefix\n\xff"
    path.write_bytes(invalid)
    listing = await runtime.list_sources()
    source = next(source for source in listing["sources"] if Path(source["path"]) == path)
    assert source["revision"] == hashlib.sha256(invalid).hexdigest()
    assert source["editable"]
    read = await runtime.read_source(source["id"])
    assert read["content"] is None
    assert read["diagnostics"][0]["code"] == "PROJECT_INSTRUCTION_ENCODING"
    assert read["diagnostics"][0]["revision"] == source["revision"]
    with pytest.raises(ProjectInstructionError):
        await runtime.snapshot_for_request()
    await runtime.write_source(source["id"], "valid replacement", expected_revision=source["revision"])
    assert "valid replacement" in (await runtime.snapshot_for_request()).prompt


async def test_missing_import_can_be_created_through_its_managed_id(tmp_path):
    runtime = _runtime(tmp_path)
    (runtime.workspace / "AGENTS.md").write_text("@rules/new.md", encoding="utf-8")
    imported = runtime.workspace / "rules" / "new.md"
    source = await _source(runtime, imported)
    assert source.editable and source.revision is None
    await runtime.write_source(source.id, "created imported rule", expected_revision=None)
    snapshot = await runtime.snapshot_for_request()
    assert "created imported rule" in snapshot.prompt
    assert imported in snapshot.pinned_paths


async def test_ancestor_is_read_only_and_unknown_path_cannot_be_added_by_host(tmp_path):
    runtime = _runtime(tmp_path)
    ancestor = tmp_path / "AGENTS.md"
    ancestor.write_text("read-only ancestor", encoding="utf-8")
    source = await _source(runtime, ancestor.resolve())
    assert not source.editable
    with pytest.raises(ProjectInstructionError) as read_only:
        await runtime.write_source(source.id, "changed", expected_revision=source.revision)
    assert read_only.value.code == "PROJECT_INSTRUCTION_READ_ONLY"
    with pytest.raises(ProjectInstructionError) as unknown:
        await runtime.write_source("arbitrary-path", "changed", expected_revision=None)
    assert unknown.value.code == "PROJECT_INSTRUCTION_UNKNOWN_SOURCE"
    assert ancestor.read_text(encoding="utf-8") == "read-only ancestor"


async def test_explicit_ancestor_root_grants_editability_without_implicit_grant(tmp_path):
    runtime = _runtime(tmp_path)
    path = tmp_path / "AGENTS.md"
    path.write_text("ancestor", encoding="utf-8")
    source = await _source(runtime, path.resolve())
    assert not source.editable
    await runtime.set_extra_allowed_directories((tmp_path,))
    source = await _source(runtime, path.resolve())
    assert source.editable
    await runtime.write_source(source.id, "explicitly allowed", expected_revision=source.revision)
    assert path.read_text(encoding="utf-8") == "explicitly allowed"


async def test_two_runtime_writers_cannot_both_commit_same_revision(tmp_path):
    runtime = _runtime(tmp_path)
    path = runtime.workspace / "AGENTS.md"
    path.write_text("original", encoding="utf-8")
    source = await _source(runtime, path)
    other = ProjectInstructionRuntime(runtime.workspace, home=runtime.user_root)
    await other.refresh()
    results = await asyncio.gather(
        runtime.write_source(source.id, "writer one", expected_revision=source.revision),
        other.write_source(source.id, "writer two", expected_revision=source.revision),
        return_exceptions=True,
    )
    assert sum(isinstance(result, dict) for result in results) == 1
    assert sum(isinstance(result, ProjectInstructionConflict) for result in results) == 1
    winner = next(result for result in results if isinstance(result, dict))
    assert path.read_text(encoding="utf-8") == winner["content"]


async def test_atomic_write_failure_preserves_original_and_cleans_temporary_file(tmp_path, monkeypatch):
    import box_agent.settings_store as store

    runtime = _runtime(tmp_path)
    path = runtime.workspace / "AGENTS.md"
    path.write_bytes(b"original\r\n")
    source = await _source(runtime, path)

    def reject_replace(*args):
        raise PermissionError("fixture replace denied")

    monkeypatch.setattr(store.os, "replace", reject_replace)
    with pytest.raises(ProjectInstructionError) as failed:
        await runtime.write_source(source.id, "replacement", expected_revision=source.revision)
    assert failed.value.code == "PROJECT_INSTRUCTION_WRITE_FAILED"
    assert path.read_bytes() == b"original\r\n"
    assert list(path.parent.glob(".AGENTS.md.*")) == []


async def test_cancelled_atomic_write_settles_and_rolls_back_without_blocking_loop(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    path = runtime.workspace / "AGENTS.md"
    path.write_bytes(b"original")
    source = await _source(runtime, path)
    committed, release = Event(), Event()
    write_bytes = instructions._write_bytes

    def held_write(target, content):
        identity = write_bytes(target, content)
        committed.set()
        assert release.wait(5)
        return identity

    monkeypatch.setattr(instructions, "_write_bytes", held_write)
    task = asyncio.create_task(runtime.write_source(source.id, "replacement", expected_revision=source.revision))
    try:
        assert await asyncio.to_thread(committed.wait, 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert await asyncio.wait_for(asyncio.sleep(0, result="responsive"), timeout=0.2) == "responsive"
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert path.read_bytes() == b"original"
    assert "original" in (await runtime.snapshot_for_request()).prompt


@pytest.mark.parametrize("external", [b"external editor", b"our change"], ids=["different-bytes", "same-bytes"])
async def test_cancelled_write_never_rolls_back_an_external_edit(tmp_path, monkeypatch, external):
    from box_agent.settings_store import SettingsConflictError, SettingsWrite

    runtime = _runtime(tmp_path)
    path = runtime.workspace / "AGENTS.md"
    path.write_bytes(b"original")
    source = await _source(runtime, path)
    committed, release = Event(), Event()
    write_bytes = instructions._write_bytes
    run_io = instructions.run_session_io
    rollback = SettingsWrite.rollback
    cancellations = []
    prior_diagnostic = ValueError("original operation diagnostic")
    prior_context = LookupError("original operation context")
    rollback_diagnostic = OSError("rollback diagnostic")
    rollback_context = RuntimeError("rollback context")

    async def record_cancellation(function, *args, **kwargs):
        try:
            return await run_io(function, *args, **kwargs)
        except asyncio.CancelledError as error:
            cancellations.append(error)
            error.__cause__, error.__context__ = prior_diagnostic, prior_context
            raise

    def record_rollback(write):
        try:
            rollback(write)
        except SettingsConflictError as error:
            error.__cause__, error.__context__ = rollback_diagnostic, rollback_context
            raise

    def held_write(target, content):
        identity = write_bytes(target, content)
        committed.set()
        assert release.wait(5)
        return identity

    monkeypatch.setattr(instructions, "run_session_io", record_cancellation)
    monkeypatch.setattr(SettingsWrite, "rollback", record_rollback)
    monkeypatch.setattr(instructions, "_write_bytes", held_write)
    task = asyncio.create_task(runtime.write_source(source.id, "our change", expected_revision=source.revision))
    try:
        assert await asyncio.to_thread(committed.wait, 5)
        await asyncio.to_thread(write_bytes, path, external)
        replacement_inode = path.stat().st_ino
        task.cancel()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError) as failed:
        await task
    assert task.cancelled() and len(cancellations) == 1
    pending, reachable = [failed.value], {}
    while pending:
        error = pending.pop()
        if id(error) in reachable:
            continue
        reachable[id(error)] = error
        pending.extend(link for link in (error.__cause__, error.__context__) if link is not None)
    assert id(cancellations[0]) in reachable
    assert all(id(error) in reachable for error in (
        prior_diagnostic, prior_context, rollback_diagnostic, rollback_context,
    ))
    assert any(isinstance(error, SettingsConflictError) and "newer contents kept" in str(error)
               for error in reachable.values())
    assert path.read_bytes() == external and path.stat().st_ino == replacement_inode


@pytest.mark.parametrize("cleanup_failure", ["conflict", "io"])
async def test_cancelled_write_retains_cleanup_failure_and_external_content(tmp_path, monkeypatch, cleanup_failure):
    runtime = _runtime(tmp_path)
    path = runtime.workspace / "AGENTS.md"
    path.write_bytes(b"original")
    source = await _source(runtime, path)
    committed, release = Event(), Event()
    write_bytes = instructions._write_bytes

    def held_write(target, content):
        identity = write_bytes(target, content)
        committed.set()
        assert release.wait(5)
        return identity

    monkeypatch.setattr(instructions, "_write_bytes", held_write)
    if cleanup_failure == "io":
        def failed_rollback(self):
            raise OSError("fixture rollback IO failure")
        monkeypatch.setattr(instructions.SettingsWrite, "rollback", failed_rollback)
    task = asyncio.create_task(runtime.write_source(source.id, "our change", expected_revision=source.revision))
    try:
        assert await asyncio.to_thread(committed.wait, 5)
        await asyncio.to_thread(write_bytes, path, b"external editor")
        task.cancel()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError) as cancelled:
        await task
    assert task.cancelled()
    pending, seen, diagnostics = [cancelled.value], set(), []
    while pending:
        error = pending.pop()
        if id(error) in seen:
            continue
        seen.add(id(error))
        diagnostics.append(error)
        pending.extend(cause for cause in (error.__cause__, error.__context__) if cause is not None)
    expected_type = instructions.SettingsConflictError if cleanup_failure == "conflict" else OSError
    expected_message = "newer contents kept" if cleanup_failure == "conflict" else "fixture rollback IO failure"
    assert any(isinstance(error, expected_type) and expected_message in str(error) for error in diagnostics)
    assert path.read_bytes() == b"external editor"


async def test_symlink_inside_root_edits_canonical_source_and_blocks_retarget(tmp_path):
    runtime = _runtime(tmp_path)
    real = runtime.workspace / "rules.md"
    real.write_text("original", encoding="utf-8")
    alias = runtime.workspace / "AGENTS.md"
    try:
        alias.symlink_to(real)
    except OSError as error:
        pytest.skip(f"OS does not permit symlinks: {error}")
    source = await _source(runtime, alias)
    await runtime.write_source(source.id, "updated through alias", expected_revision=source.revision)
    assert alias.is_symlink() and real.read_text(encoding="utf-8") == "updated through alias"
    source = await _source(runtime, alias)
    external = tmp_path / "external.md"
    external.write_text("untouched external", encoding="utf-8")
    alias.unlink()
    alias.symlink_to(external)
    with pytest.raises(ProjectInstructionConflict):
        await runtime.write_source(source.id, "forbidden", expected_revision=source.revision)
    assert external.read_text(encoding="utf-8") == "untouched external"


async def test_nonregular_instruction_does_not_block_on_fifo_or_allow_edit(tmp_path):
    runtime = _runtime(tmp_path)
    path = runtime.workspace / "AGENTS.md"
    if hasattr(os, "mkfifo"):
        os.mkfifo(path)
    else:
        path.mkdir()
    listing = await asyncio.wait_for(runtime.list_sources(), timeout=2)
    source = next(source for source in listing["sources"] if Path(source["path"]) == path)
    assert not source["editable"]
    assert listing["diagnostics"][0]["code"] == "PROJECT_INSTRUCTION_NOT_FILE"
    with pytest.raises(ProjectInstructionError, match="read-only"):
        await runtime.write_source(source["id"], "replacement", expected_revision=None)


async def test_replacement_between_stat_and_read_is_reported_not_mixed(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    path = runtime.workspace / "AGENTS.md"
    path.write_bytes(b"original")
    original_read = instructions._read_source_bytes
    replaced = False

    def concurrent_editor(target, status):
        nonlocal replaced
        if target == path and not replaced:
            replaced = True
            replacement = target.with_suffix(".new")
            replacement.write_bytes(b"external replacement")
            os.replace(replacement, target)
        return original_read(target, status)

    monkeypatch.setattr(instructions, "_read_source_bytes", concurrent_editor)
    snapshot = await runtime.refresh()
    assert snapshot.prompt == ""
    assert snapshot.diagnostics[0].code == "PROJECT_INSTRUCTION_CONFLICT"
    assert not any(source.content == "external replacement" for source in snapshot.sources)
    assert "external replacement" in (await runtime.snapshot_for_request()).prompt


@pytest.mark.parametrize("invalid", ["x" * (64 * 1024 + 1), "\ud800"], ids=["oversized", "invalid-utf8"])
async def test_invalid_host_content_fails_before_creating_target(tmp_path, invalid):
    runtime = _runtime(tmp_path)
    path = runtime.workspace / "AGENTS.md"
    source = await _source(runtime, path)
    with pytest.raises(ProjectInstructionError):
        await runtime.write_source(source.id, invalid, expected_revision=None)
    assert not path.exists()
