"""目录授权：原子替换设置链接与延迟发布。"""

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from box_agent.directory_permissions import bind_directory_permissions
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.settings_store import SettingsConflictError, read_settings_file, settings_path, update_settings
from box_agent.tools.permissions import GrantStore


async def _start(root):
    session = SimpleNamespace(
        project_approvals=await ProjectApprovalStore.open(root / "work", home=root / "state"),
        grant_store=GrantStore(),
    )
    await bind_directory_permissions(session)
    return session.directory_permissions


def _linked_settings(root, monkeypatch, directories, *, native=False):
    local = settings_path(root / "work", scope="local")
    local.parent.mkdir(parents=True, exist_ok=True)
    template = root / "template.json"
    raw = {"theme": "plain", "permissions": {"additionalDirectories": [str(p) for p in directories]}}
    original = json.dumps(raw).encode()
    template.write_bytes(original)
    if native:
        try:
            local.symlink_to(template)
        except OSError as error:
            if getattr(error, "winerror", None) != 1314:
                raise
        else:
            assert local.is_symlink()
            return local, template, original

    # 无创建链接权限时，只模拟原节点的来源；文件读写、原子替换和批准均走实际服务。
    local.write_bytes(original)
    before = local.stat()
    resolve = Path.resolve

    def source(path, *args, **kwargs):
        if path == local and os.path.samestat(path.stat(), before):
            return template
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", source)
    return local, template, original


async def test_linked_settings_save_restart_and_delete(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    local, template, original = _linked_settings(root, monkeypatch, [], native=True)
    notes = root / "notes"
    notes.mkdir()
    runtime = await _start(root)
    assert local.resolve() == template
    await runtime.save(notes)
    assert not local.is_symlink() and local.resolve() == local
    assert template.read_bytes() == original
    assert read_settings_file(local) == {"theme": "plain", "permissions": {"additionalDirectories": [str(notes)]}}
    record, = read_settings_file(runtime.approvals.path)["entries"]
    assert record["source_path"] == str(local)
    assert runtime.store.has_filesystem_dir_grant(notes)

    restarted = await _start(root)
    assert restarted.store.has_filesystem_dir_grant(notes / "note.md")
    entry, = restarted.snapshot.entries
    await restarted.manage("delete", entry, lambda: True)
    assert not restarted.store.has_filesystem_dir_grant(notes)
    assert not (await _start(root)).store.has_filesystem_dir_grant(notes)
    assert read_settings_file(local) == {"theme": "plain", "permissions": {"additionalDirectories": []}}
    assert read_settings_file(runtime.approvals.path)["entries"] == []
    assert template.read_bytes() == original


@pytest.mark.parametrize("action", ["save", "delete"])
async def test_replacing_source_does_not_migrate_other_approvals(tmp_path, monkeypatch, action):
    root = tmp_path.resolve()
    other, selected = root / "other", root / "selected"
    local, template, original = _linked_settings(root, monkeypatch, [other, selected])
    runtime = await _start(root)
    for pending in runtime.snapshot.entries:
        await runtime.manage("approve", pending, lambda: True)
    assert runtime.store.has_filesystem_dir_grant(other)
    assert runtime.store.has_filesystem_dir_grant(selected)
    old, chosen = runtime.snapshot.entries
    assert old.source_path == chosen.source_path == str(template)

    if action == "save":
        await runtime.save(selected)
    else:
        await runtime.manage("delete", chosen, lambda: True)
    assert template.read_bytes() == original
    assert local.resolve() == local
    assert not runtime.store.has_filesystem_dir_grant(other)
    assert runtime.store.has_filesystem_dir_grant(selected) == (action == "save")
    assert runtime.snapshot == (await _start(root)).snapshot
    pending = runtime.snapshot.entries[0]
    assert pending.directory == other and not pending.approved and pending.source_path == str(local)
    records = read_settings_file(runtime.approvals.path)["entries"]
    assert [record for record in records if record["entry_id"] == old.id] == [old.target().record(root / "work")]
    if action == "delete":
        assert len(records) == 1


async def test_delete_pending_directory_after_return_to_previously_approved_source(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    other, selected = root / "prior", root / "selected"
    initial = await _start(root)
    await initial.save(other)
    prior, = initial.snapshot.entries
    local, template, original = _linked_settings(root, monkeypatch, [other])
    runtime = await _start(root)
    linked, = runtime.snapshot.entries
    assert not linked.approved and linked.source_path == str(template)
    await runtime.save(selected)
    pending, active = runtime.snapshot.entries
    assert pending.target() == prior.target() and not pending.approved
    assert runtime.approvals.is_approved(pending.target())
    assert not runtime.store.has_filesystem_dir_grant(other)

    for stale in (prior, linked):
        with pytest.raises(SettingsConflictError):
            await runtime.manage("delete", stale, lambda: True)
    with pytest.raises(SettingsConflictError):
        await runtime.manage("approve", pending, lambda: True)
    await runtime.manage("delete", pending, lambda: True)
    assert not runtime.approvals.is_approved(pending.target())
    assert not runtime.store.has_filesystem_dir_grant(other)
    assert runtime.store.has_filesystem_dir_grant(selected)
    assert read_settings_file(local)["permissions"]["additionalDirectories"] == [str(selected)]
    assert read_settings_file(runtime.approvals.path)["entries"] == [active.target().record(root / "work")]
    assert template.read_bytes() == original
    assert runtime.snapshot == (await _start(root)).snapshot


async def test_delete_still_rejects_lost_approval_or_changed_source(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    notes = root / "notes"
    runtime = await _start(root)
    await runtime.save(notes)
    approved, = runtime.snapshot.entries
    await runtime.approvals.set_approved(approved.target(), False)
    with pytest.raises(SettingsConflictError):
        await runtime.manage("delete", approved, lambda: True)
    await runtime.reload()
    pending, = runtime.snapshot.entries
    local, template, original = _linked_settings(root, monkeypatch, [notes])
    with pytest.raises(SettingsConflictError):
        await runtime.manage("delete", pending, lambda: True)
    assert local.read_bytes() == template.read_bytes() == original


async def test_source_change_before_settings_update_still_conflicts(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    local, template, original = _linked_settings(root, monkeypatch, [])
    runtime = await _start(root)
    newer = root / "new.json"
    newer.write_bytes(b'{"theme":"dark"}')

    def change_before_update(*args, **kwargs):
        newer.replace(local)
        return update_settings(*args, **kwargs)

    monkeypatch.setattr("box_agent.directory_permissions.update_settings", change_before_update)
    with pytest.raises(SettingsConflictError, match="changed before saving"):
        await runtime.save(root / "extra")
    assert read_settings_file(local) == {"theme": "dark"}
    assert template.read_bytes() == original
    assert not runtime.approvals.path.exists()
    assert not runtime.store.has_session_grants


async def test_cancelled_prepare_reload_keeps_directory_and_approval_views(tmp_path):
    root = tmp_path.resolve()
    runtime = await _start(root)
    await runtime.save(root / "notes")
    previous = runtime.snapshot
    entry, = previous.entries
    external = await ProjectApprovalStore.open(root / "work", home=root / "state")
    await external.set_approved(entry.target(), False)

    async def cancel():
        async with runtime.prepare_reload():
            asyncio.current_task().cancel()
            await asyncio.sleep(0)

    with pytest.raises(asyncio.CancelledError):
        await asyncio.create_task(cancel())
    assert runtime.snapshot is previous
    assert runtime.store.has_filesystem_dir_grant(entry.directory)
    assert runtime.approvals.is_approved(entry.target())
    await runtime.reload()
    assert not runtime.store.has_filesystem_dir_grant(entry.directory)
    assert not runtime.approvals.is_approved(entry.target())
