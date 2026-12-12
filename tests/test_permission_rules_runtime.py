import asyncio
import json
import threading

import pytest

from box_agent.permission_rules import PermissionRuleEvents, PermissionRulesRuntime
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.settings_store import SettingsConflictError, settings_path, update_settings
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
