"""目录授权的项目边界、配置一致性和事务收束。"""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from box_agent.directory_permissions import (
    bind_directory_permissions, directory_diagnostics, directory_entries,
    manage_directory_permission, save_directory_permission,
)
from box_agent.permission_rules import PermissionRulesRuntime
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.settings_store import (
    SettingsConflictError, read_settings_file, settings_path, update_settings,
)
from box_agent.tools.permissions import GrantStore


async def _session(workspace, home, *, snapshot=None):
    approvals = await ProjectApprovalStore.open(workspace, home=home)
    session = SimpleNamespace(
        project_approvals=approvals, grant_store=GrantStore(),
        turn_active=False, run_handle=SimpleNamespace(is_active=False),
    )
    await bind_directory_permissions(session, snapshot=snapshot)
    return session


def _configure(workspace, directories, *, scope="local", home=None):
    update_settings(
        lambda raw: {**raw, "permissions": {**raw.get("permissions", {}), "additionalDirectories": directories}},
        workspace=workspace, scope=scope, home=home,
    )


async def test_directory_and_exact_rule_updates_preserve_each_other_and_other_settings(tmp_path):
    work, home, first, second = [tmp_path / name for name in ("work", "home", "one", "two")]
    first.mkdir()
    second.mkdir()
    update_settings(lambda _: {"theme": "dark", "permissions": {"deny": ["Write"], "ask": ["Bash"]}},
                    workspace=work, scope="local")
    _configure(work, [str(first), str(first)])
    session = await _session(work, home)
    assert len(directory_entries(session)) == 1
    assert not session.grant_store.has_session_grants
    await save_directory_permission(session.grant_store, second)
    await save_directory_permission(session.grant_store, second)
    rules = await PermissionRulesRuntime.load(work, home=home, approvals=session.project_approvals)
    assert not rules.snapshot.diagnostics
    assert await rules.save_rule("Read(example)", rules.snapshot.generation)
    assert read_settings_file(settings_path(work, scope="local")) == {
        "theme": "dark",
        "permissions": {"deny": ["Write"], "ask": ["Bash"], "allow": ["Read(example)"],
                        "additionalDirectories": [str(first), str(second)]},
    }
    reopened = await _session(work, home)
    assert not reopened.grant_store.has_filesystem_dir_grant(first)
    assert reopened.grant_store.has_filesystem_dir_grant(second / "example")
    assert [e.approved for e in directory_entries(reopened)] == [False, True]
    await manage_directory_permission(reopened, "delete", directory_entries(reopened)[1])
    assert not reopened.grant_store.has_session_grants
    assert read_settings_file(settings_path(work, scope="local"))["permissions"]["additionalDirectories"] == [str(first)]
    remaining = read_settings_file(session.project_approvals.path)["entries"]
    assert [r["kind"] for r in remaining] == ["permission"]


async def test_project_directory_approval_is_local_and_bound_to_exact_workspace_source_and_revision(tmp_path):
    work, home, other, directory = [tmp_path / name for name in ("a", "home", "b", "extra")]
    directory.mkdir()
    _configure(work, [str(directory)], scope="user", home=home)
    _configure(work, [str(directory)], scope="project")
    session = await _session(work, home)
    assert not directory_entries(session)
    assert not session.grant_store.has_session_grants
    await save_directory_permission(session.grant_store, directory)
    entry, = directory_entries(session)
    _configure(other, [str(directory)])
    isolated = await _session(other, home, snapshot=session.directory_permissions.snapshot)
    assert not isolated.grant_store.has_session_grants
    assert not directory_entries(isolated)[0].approved

    approvals = session.project_approvals
    await approvals.set_approved(replace(entry.target(), fingerprint="0" * 64), True)
    await approvals.set_approved(replace(entry.target(), source_path=str(settings_path(work, scope="project"))), True)
    reopened = await _session(work, home)
    assert not reopened.grant_store.has_session_grants
    pending, = directory_entries(reopened)
    assert not pending.approved
    await manage_directory_permission(reopened, "approve", pending)
    assert reopened.grant_store.has_filesystem_dir_grant(directory)
    await manage_directory_permission(reopened, "delete", directory_entries(reopened)[0])
    _configure(work, [str(directory)])
    assert not (await _session(work, home)).grant_store.has_session_grants


async def test_snapshot_rebind_and_reload_keep_independent_session_grants(tmp_path):
    work, home, saved, transient = [tmp_path / name for name in ("work", "home", "saved", "transient")]
    session = await _session(work, home)
    await save_directory_permission(session.grant_store, saved)
    _configure(work, [])
    rebound = await _session(work, home, snapshot=session.directory_permissions.snapshot)
    assert rebound.grant_store.has_filesystem_dir_grant(saved)
    rebound.grant_store.add_filesystem_dir_grant(transient, "session")
    await rebound.directory_permissions.reload()
    assert not rebound.grant_store.has_filesystem_dir_grant(saved)
    assert rebound.grant_store.has_filesystem_dir_grant(transient)
    assert not directory_entries(rebound)


@pytest.mark.parametrize("invalid", ["not an array", [7], ["relative"]])
async def test_invalid_local_configuration_has_diagnostics_and_cannot_publish(tmp_path, invalid):
    work, home = tmp_path / "work", tmp_path / "home"
    _configure(work, invalid)
    session = await _session(work, home)
    assert "additionalDirectories" in directory_diagnostics(session)[0]
    with pytest.raises(ValueError, match="additionalDirectories"):
        await save_directory_permission(session.grant_store, tmp_path / "extra")
    assert not session.grant_store.has_session_grants
    assert not session.project_approvals.path.exists()
    assert read_settings_file(settings_path(work, scope="local"))["permissions"]["additionalDirectories"] == invalid


@pytest.mark.parametrize("action", ["approve", "delete"])
async def test_pending_panel_entry_must_still_match_and_session_must_be_idle(tmp_path, action):
    work, home = tmp_path / "work", tmp_path / "home"
    _configure(work, [str(tmp_path / "one")])
    session = await _session(work, home)
    entry, = directory_entries(session)
    session.turn_active = True
    with pytest.raises(RuntimeError, match="active turn"):
        await manage_directory_permission(session, action, entry)
    session.turn_active = False
    _configure(work, [str(tmp_path / "another")])
    with pytest.raises(SettingsConflictError):
        await manage_directory_permission(session, action, entry)
    assert not session.grant_store.has_session_grants
    assert not session.project_approvals.path.exists()


async def test_cancel_after_approval_restores_disk_and_session(tmp_path, monkeypatch):
    work, home, selected = tmp_path / "work", tmp_path / "home", tmp_path / "selected"
    _configure(work, [str(tmp_path / "pending")])
    session = await _session(work, home)
    source = settings_path(work, scope="local")
    before = source.read_bytes()
    original = session.project_approvals.set_approved

    async def cancel_after_approval(*args):
        change = await original(*args)
        asyncio.current_task().cancel()
        return change

    monkeypatch.setattr(session.project_approvals, "set_approved", cancel_after_approval)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.create_task(save_directory_permission(session.grant_store, selected))
    assert not session.grant_store.has_session_grants
    assert not session.project_approvals.path.exists()
    assert source.read_bytes() == before
    assert directory_entries(session) == directory_entries(await _session(work, home))


async def test_failed_approval_keeps_later_settings_writer_and_original_error(tmp_path, monkeypatch):
    work, home = tmp_path / "work", tmp_path / "home"
    session = await _session(work, home)

    async def fail(*args):
        update_settings(lambda _: {"theme": "light"}, workspace=work, scope="local")
        raise OSError("fixture approval failure")

    monkeypatch.setattr(session.project_approvals, "set_approved", fail)
    with pytest.raises(OSError, match="fixture approval failure") as caught:
        await save_directory_permission(session.grant_store, tmp_path / "extra")
    assert isinstance(caught.value.__cause__, SettingsConflictError)
    assert read_settings_file(settings_path(work, scope="local")) == {"theme": "light"}
    assert not session.grant_store.has_session_grants
    assert not directory_entries(session)
