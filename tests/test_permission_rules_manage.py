"""Host management reads current approvals without changing other live components."""

import asyncio
import json
import threading
from types import SimpleNamespace

import pytest

from box_agent.command_hooks import CommandHookRuntime
from box_agent.permission_rules import PermissionRulesRuntime
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.project_mcp import ProjectMCPRuntime
from box_agent.settings_store import SettingsConflictError, update_settings
from box_agent.tools.mcp_tool_catalog import MCPToolCatalog


async def components(tmp_path, monkeypatch, *, approved=True):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    for name in ("BOX_AGENT_MCP_CONFIG_PATH", "BOX_AGENT_USER_MCP_CONFIG_PATH",
                 "BOX_AGENT_SYSTEM_MCP_CONFIG_PATH", "BOX_AGENT_CONNECTOR_MCP_CONFIG_PATH",
                 "BOX_AGENT_RESERVED_MCP_SERVER_NAMES"):
        monkeypatch.delenv(name, raising=False)
    from box_agent.tools import mcp_loader
    monkeypatch.setattr(mcp_loader, "_mcp_server_definitions", {})
    monkeypatch.setattr(mcp_loader, "_mcp_config_path", None)
    update_settings(lambda raw: {
        "permissions": {"allow": ["Write"]},
        "hooks": {"Notification": [{"hooks": [{"type": "command", "command": "echo fixture"}]}]},
    }, workspace=work, scope="project", home=home)
    (work / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "fixture": {"command": "fixture-unused", "disabled": True},
    }}), encoding="utf-8")
    store = await ProjectApprovalStore.open(work, home=home)
    result = {
        "permissions": await PermissionRulesRuntime.load(work, approvals=store, home=home),
        "hooks": await CommandHookRuntime.load(work, "fixture", approvals=store, home=home),
        "mcp": await ProjectMCPRuntime.load(work, "fixture", approvals=store, home=home,
                                           base_catalog=MCPToolCatalog()),
    }
    if approved:
        for kind, runtime in result.items():
            await store.set_approved(target(kind, runtime), True)
        for runtime in result.values():
            await runtime.manage("reload", is_idle=lambda: True)
    return result, store, home, work


def target(kind, runtime):
    entry = runtime.snapshot.entries[0]
    return entry.target if kind == "hooks" else entry.target()


async def close_components(result):
    await result["hooks"].close()
    await result["mcp"].close()


def block_candidate(monkeypatch, kind, runtime, entered, release, *, at=1):
    calls = 0

    if kind == "hooks":
        import box_agent.command_hooks as module
        original = module._entries
    else:
        original = runtime._candidate

    def held(*args, **kwargs):
        nonlocal calls
        value = original(*args, **kwargs)
        calls += 1
        if calls == at:
            entered.set()
            assert release.wait(5)
        return value

    if kind == "hooks":
        monkeypatch.setattr(module, "_entries", held)
    else:
        monkeypatch.setattr(runtime, "_candidate", held)


async def test_explicit_refresh_is_component_local_and_rebind_keeps_frozen_snapshot(tmp_path, monkeypatch):
    result, store, home, work = await components(tmp_path, monkeypatch)
    original = {kind: runtime.snapshot for kind, runtime in result.items()}
    external = await ProjectApprovalStore.open(work, home=home)
    try:
        for kind, runtime in result.items():
            await external.set_approved(target(kind, runtime), False)
        assert json.loads(store.path.read_text(encoding="utf-8"))["entries"] == []
        for runtime in result.values():
            assert runtime.snapshot.entries[0].approved
        rebound = result["permissions"].rebind(store.rebind())
        assert rebound.snapshot is original["permissions"]
        await result["permissions"].manage("reload", is_idle=lambda: True)
        assert not result["permissions"].snapshot.entries[0].approved
        assert rebound.snapshot is original["permissions"] and rebound.snapshot.entries[0].approved
        assert result["hooks"].snapshot is original["hooks"]
        assert result["mcp"].snapshot is original["mcp"]
        await result["hooks"].manage("reload", is_idle=lambda: True)
        assert not result["hooks"].snapshot.entries[0].approved
        assert result["mcp"].snapshot is original["mcp"]
        await result["mcp"].manage("reload", is_idle=lambda: True)
        assert not result["mcp"].snapshot.entries[0].approved
        for kind, runtime in result.items():
            await external.set_approved(target(kind, runtime), True)
            assert not runtime.snapshot.entries[0].approved
            await runtime.manage("reload", is_idle=lambda: True)
            assert runtime.snapshot.entries[0].approved
    finally:
        await close_components(result)


@pytest.mark.parametrize("kind", ["permissions", "hooks", "mcp"])
@pytest.mark.parametrize("approved", [False, True], ids=["empty", "approved"])
async def test_successful_reload_adopts_disk_version_before_stale_receipt_rollback(tmp_path, monkeypatch, kind, approved):
    result, store, _, _ = await components(tmp_path, monkeypatch, approved=False)
    runtime = result[kind]
    selected = target(kind, runtime)
    original_snapshots = {key: component.snapshot for key, component in result.items()}
    try:
        if not approved:
            await store.set_approved(selected, True)
        receipt = await store.set_approved(selected, approved)
        previous_owner = store._records_owner
        content, identity = store.path.read_bytes(), store.path.stat()

        await runtime.manage("reload", is_idle=lambda: True)
        records = store._records
        assert store._records_owner is not previous_owner
        assert runtime.snapshot.entries[0].approved is approved
        assert all(component.snapshot is original_snapshots[key]
                   for key, component in result.items() if key != kind)
        if not approved:
            assert records is receipt.published
            assert records == ()

        writes = []
        rollback = type(receipt.write).rollback

        def record_rollback(write):
            writes.append(write)
            return rollback(write)

        monkeypatch.setattr(type(receipt.write), "rollback", record_rollback)
        with pytest.raises(SettingsConflictError, match="newer snapshot kept"):
            await receipt.rollback()
        assert writes == []
        assert store._records is records and store.is_approved(selected) is approved
        assert store.path.read_bytes() == content
        current = store.path.stat()
        assert (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) == (
            identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
        )
    finally:
        await close_components(result)


@pytest.mark.parametrize("kind", ["permissions", "hooks", "mcp"])
async def test_deleted_approval_file_is_an_explicit_revocation_on_reload(tmp_path, monkeypatch, kind):
    result, store, _, _ = await components(tmp_path, monkeypatch)
    try:
        store.path.unlink()
        await result[kind].manage("reload", is_idle=lambda: True)
        assert not result[kind].snapshot.entries[0].approved
        assert not store.path.exists()
        assert all(runtime.snapshot.entries[0].approved for key, runtime in result.items() if key != kind)
    finally:
        await close_components(result)


@pytest.mark.parametrize("kind", ["permissions", "hooks", "mcp"])
@pytest.mark.parametrize("failure", ["approval_json", "approval_io", "configuration"])
async def test_failed_reload_keeps_approval_and_runtime_snapshots(tmp_path, monkeypatch, kind, failure):
    result, store, home, work = await components(tmp_path, monkeypatch)
    runtime = result[kind]
    snapshot, records, owner = runtime.snapshot, store._records, store._records_owner
    try:
        if failure == "approval_json":
            store.path.write_text("{invalid", encoding="utf-8")
            expected = ValueError
        elif failure == "approval_io":
            store.path.unlink()
            store.path.mkdir()
            expected = OSError
        else:
            external = await ProjectApprovalStore.open(work, home=home)
            await external.set_approved(target(kind, runtime), False)
            path = work / ".mcp.json" if kind == "mcp" else work / ".box-agent/settings.json"
            path.write_text("{invalid", encoding="utf-8")
            expected = ValueError
        with pytest.raises(expected):
            await runtime.manage("reload", is_idle=lambda: True)
        assert runtime.snapshot is snapshot and store._records is records
        assert store._records_owner is owner
    finally:
        await close_components(result)


@pytest.mark.parametrize("kind", ["permissions", "hooks", "mcp"])
@pytest.mark.parametrize("phase", ["read", "candidate"])
async def test_cancelled_reload_never_publishes_a_partial_refresh(tmp_path, monkeypatch, kind, phase):
    result, store, home, work = await components(tmp_path, monkeypatch)
    runtime = result[kind]
    snapshot, records, owner = runtime.snapshot, store._records, store._records_owner
    external = await ProjectApprovalStore.open(work, home=home)
    await external.set_approved(target(kind, runtime), False)
    current = store.path.read_bytes()
    entered, release = threading.Event(), threading.Event()
    if phase == "read":
        read = store._read_records

        def held(path):
            value = read(path)
            entered.set()
            assert release.wait(5)
            return value

        monkeypatch.setattr(store, "_read_records", held)
    else:
        block_candidate(monkeypatch, kind, runtime, entered, release)
    task = asyncio.create_task(runtime.manage("reload", is_idle=lambda: True))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        assert task.cancelled()
        assert runtime.snapshot is snapshot and store._records is records
        assert store._records_owner is owner
        assert store.path.read_bytes() == current
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await close_components(result)


@pytest.mark.parametrize("kind", ["permissions", "hooks"])
@pytest.mark.parametrize("action", ["approve", "revoke"])
async def test_cancelled_management_preserves_cancellation_and_later_approval_writer(tmp_path, monkeypatch, kind, action):
    result, store, home, work = await components(tmp_path, monkeypatch, approved=action == "revoke")
    runtime = result[kind]
    snapshot = runtime.snapshot
    entry = snapshot.entries[0]
    entered, release = threading.Event(), threading.Event()
    block_candidate(monkeypatch, kind, runtime, entered, release, at=2)
    cancellations = []

    async def manage():
        try:
            await runtime.manage(action, entry_id=entry.id, expected_fingerprint=entry.fingerprint,
                                 is_idle=lambda: True)
        except asyncio.CancelledError as error:
            cancellations.append(error)
            raise

    task = asyncio.create_task(manage())
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        written = store.path.read_bytes()
        task.cancel()
        external = await ProjectApprovalStore.open(work, home=home)
        await external.set_approved(target(kind, runtime), action == "approve")
        identity = store.path.stat()
        assert store.path.read_bytes() == written
        release.set()
        with pytest.raises(asyncio.CancelledError) as cancelled:
            await asyncio.wait_for(task, 5)
        assert task.cancelled() and runtime.snapshot is snapshot
        assert len(cancellations) == 1
        assert isinstance(cancellations[0].__cause__, SettingsConflictError)
        pending, seen = [cancelled.value], set()
        while pending:
            error = pending.pop()
            if id(error) not in seen:
                seen.add(id(error))
                pending.extend(value for value in (error.__cause__, error.__context__) if value is not None)
        assert id(cancellations[0]) in seen
        assert store.path.read_bytes() == written
        current = store.path.stat()
        assert (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) == (
            identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
        )
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await close_components(result)


@pytest.mark.parametrize("stage", ["before_approval", "during_approval"])
async def test_acp_hook_fingerprint_conflict_keeps_configuration_conflict_code(tmp_path, monkeypatch, stage):
    from acp import RequestError
    from box_agent.acp import BoxACPAgent

    result, store, home, work = await components(tmp_path, monkeypatch, approved=False)
    hooks = result["hooks"]
    snapshot = hooks.snapshot
    entry = snapshot.entries[0]

    def change():
        update_settings(lambda raw: {**raw, "hooks": {"Notification": [{"hooks": [
            {"type": "command", "command": "echo changed"},
        ]}]}}, workspace=work, scope="project", home=home)

    if stage == "before_approval":
        change()
    else:
        persist = store.set_approved

        async def interrupted(*args):
            receipt = await persist(*args)
            change()
            return receipt

        monkeypatch.setattr(store, "set_approved", interrupted)
    state = SimpleNamespace(command_hooks=hooks, turn_active=False,
                            run_handle=SimpleNamespace(is_active=False),
                            agent=SimpleNamespace(_bind_project_hook_options=lambda: None))
    server = object.__new__(BoxACPAgent)
    server._closing = False
    server._sessions = {"fixture": state}
    try:
        with pytest.raises(RequestError) as caught:
            await server._dispatch_ext_method("hooks/commands", {"sessionId": "fixture", "action": "approve",
                "entryId": entry.id, "expectedFingerprint": entry.fingerprint})
        assert caught.value.code == -32000
        assert caught.value.data["code"] == "CONFIGURATION_CONFLICT"
        assert "changed" in caught.value.data["message"]
        assert hooks.snapshot is snapshot and not store.is_approved(entry.target)
        assert not (await ProjectApprovalStore.open(work, home=home)).is_approved(entry.target)
    finally:
        await close_components(result)
