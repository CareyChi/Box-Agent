"""R5：Agent 与命令 Hook 删除、信任记录并发写入。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import cli_input, cli_trust, command_hooks, settings_store
from box_agent.agent_profiles import AgentProfile, AgentRegistry
from box_agent.cli_agents_panel import agents_panel
from box_agent.cli_rules_panel import hooks_panel
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.session_log import SessionLogInUseError
from box_agent.settings_store import SettingsConflictError, read_settings_file, settings_path, write_json
from tests.test_command_hooks import definition, runtime_at, save_hooks


async def test_agent_delete_protects_nested_references_and_surfaces_names(tmp_path):
    registry = AgentRegistry(tmp_path / "work", home=tmp_path / "home")
    root = registry.save(AgentProfile("base"))
    registry.save(AgentProfile("middle", extends="base"), "project")
    registry.save(AgentProfile("leaf", extends="middle"), "project")
    registry.save(AgentProfile("peer", extends="base"))
    registry.save(AgentProfile("unrelated"))
    before = registry.list()
    with pytest.raises(ValueError) as error:
        registry.delete("base")
    assert all(name in str(error.value) for name in ("middle", "leaf", "peer"))
    assert "unrelated" not in str(error.value)
    terminal = SimpleNamespace(choose=AsyncMock(side_effect=["base", "delete", None]),
                               show_panel=AsyncMock(side_effect=[(1, "delete"), None]))
    await agents_panel(SimpleNamespace(terminal=terminal, registry=registry,
                                      settings=SimpleNamespace(agent="original")))
    assert terminal.show_panel.await_args.args[1][0].lines[0] == f"Error: {error.value}"
    assert root.is_file() and registry.list() == before
    for name in ("peer", "leaf", "middle", "base"):
        registry.delete(name)
    assert not root.exists()


def test_agent_delete_respects_shadowed_user_inheritance(tmp_path):
    registry = AgentRegistry(tmp_path / "work", home=tmp_path / "home")
    root = registry.save(AgentProfile("base"))
    registry.save(AgentProfile("worker", extends="base"))
    registry.save(AgentProfile("nested", extends="worker"))
    registry.save(AgentProfile("worker"), "project")
    with pytest.raises(ValueError) as error:
        registry.delete("base")
    assert "nested" in str(error.value) and "worker" in str(error.value)
    assert root.is_file()
    assert AgentRegistry(tmp_path / "other", registry.home).get("nested").name == "nested"


def test_trust_writer_reads_only_after_other_file_writer_committed(tmp_path, monkeypatch):
    home = tmp_path / "home"
    path = cli_trust.trusted_folders_path(home)
    first, second = tmp_path / "one", tmp_path / "two"
    for folder in (first, second):
        (folder / ".git").mkdir(parents=True)
    observed = Event()
    acquire = settings_store._acquire_writer_lock

    def observe(lock_path):
        try:
            return acquire(lock_path)
        except SessionLogInUseError:
            observed.set()
            raise

    # 持有真实进程锁，第二个写入方必须等前者发布后再读，不依赖调度速度。
    with ThreadPoolExecutor(max_workers=1) as pool:
        with settings_store._settings_lock(path):
            monkeypatch.setattr(settings_store, "_acquire_writer_lock", observe)
            pending = pool.submit(cli_trust.record_trust, home, second)
            pending.add_done_callback(lambda _: observed.set())
            assert observed.wait(5) and not pending.done()
            write_json(path, {"version": 1, "folders": [str(first.resolve())]})
        pending.result(timeout=5)
    cli_trust.record_trust(home, second)
    assert read_settings_file(path)["folders"] == [str(first.resolve()), str(second.resolve())]


async def _delete(runtime, entry, is_idle=lambda: True):
    return await runtime.manage("delete", entry_id=entry.id, expected_fingerprint=entry.fingerprint,
                                is_idle=is_idle)


@pytest.mark.parametrize("scope", ["project", "local", "user", "legacy_user"])
async def test_hooks_panel_deletes_in_exact_scope_and_preserves_other_settings(tmp_path, scope):
    hooks = {**definition("Stop", "first"), **definition("Notification", "unrelated")}
    runtime = await runtime_at(tmp_path, hooks, scope)
    path = settings_path(runtime.workspace, home=runtime.home,
                         scope="user" if scope == "legacy_user" else scope)
    legacy = runtime.home / "config" / "cli-settings.json"
    if scope == "legacy_user":
        original = legacy.read_bytes()
    write_json(path, {**read_settings_file(path), "extra": {"preserve": True}})
    entry = runtime.snapshot.entries[0]
    session = SimpleNamespace(command_hooks=runtime, turn_active=False, run_handle=SimpleNamespace(is_active=False),
                              agent=SimpleNamespace(_bind_project_hook_options=Mock()))
    show = AsyncMock(side_effect=[(0, entry.id), (1, "delete"), None])
    await hooks_panel(SimpleNamespace(session=session, terminal=SimpleNamespace(show_panel=show)))
    assert ("delete", "Delete") in show.await_args_list[1].args[1][1].values
    assert [item.command for item in runtime.snapshot.entries] == ["unrelated"]
    session.agent._bind_project_hook_options.assert_called_once_with()
    assert read_settings_file(path) == {"extra": {"preserve": True},
                                        "hooks": definition("Notification", "unrelated")}
    if scope == "legacy_user":
        assert legacy.read_bytes() == original
        assert runtime.snapshot.entries[0].scope == "user"
    await _delete(runtime, runtime.snapshot.entries[0])
    assert read_settings_file(path)["hooks"] == {}
    assert not (await runtime.manage("reload", is_idle=lambda: True))["entries"]
    await runtime.close()


@pytest.mark.parametrize("scope", ["project", "local"])
async def test_hook_delete_does_not_transfer_approval_or_activate_disk_edits(tmp_path, scope):
    hooks = definition("Stop", "same")
    hooks["Stop"][0]["hooks"] *= 3
    hooks["Stop"] += definition("Stop", "other-group")["Stop"]
    runtime = await runtime_at(tmp_path, hooks, scope)
    first, second, third, other = runtime.snapshot.entries
    for entry in (first, second, other):
        await runtime.manage("approve", entry_id=entry.id, expected_fingerprint=entry.fingerprint,
                             is_idle=lambda: True)
    hooks.update(definition("Notification", "added-later"))
    path = save_hooks(runtime.home, runtime.workspace, hooks, scope)
    result = await _delete(runtime, first)
    assert [(item["command"], item["approved"]) for item in result["entries"]] == [
        ("same", False), ("same", False), ("other-group", True)]
    assert len(read_settings_file(path)["hooks"]["Stop"][0]["hooks"]) == 2
    assert read_settings_file(path)["hooks"]["Notification"] == hooks["Notification"]
    approvals = ProjectApprovalStore.load(runtime.workspace, home=runtime.home)
    assert not any(approvals.is_approved(item.target) for item in (first, second, third))
    assert approvals.is_approved(other.target)
    assert [e["approved"] for e in (await runtime.manage("reload", is_idle=lambda: True))["entries"]] == [
        False, False, True, False]
    await runtime.close()


async def test_delete_hook_rejects_changed_target_and_busy_session(tmp_path):
    runtime = await runtime_at(tmp_path, definition("Stop", "before"))
    entry, = runtime.snapshot.entries
    with pytest.raises(RuntimeError, match="active turn"):
        await _delete(runtime, entry, is_idle=lambda: False)
    path = save_hooks(runtime.home, runtime.workspace, definition("Stop", "after"))
    original = path.read_bytes()
    with pytest.raises(SettingsConflictError):
        await _delete(runtime, entry)
    assert path.read_bytes() == original
    assert runtime.snapshot.entries == (entry,)
    await runtime.close()


@pytest.mark.parametrize("failure", ["busy", "cancel", "race"])
async def test_failed_hook_delete_keeps_snapshot_and_rolls_back_only_owned_versions(tmp_path, monkeypatch, failure):
    runtime = await runtime_at(tmp_path, definition("Stop", "original"), "project")
    entry, = runtime.snapshot.entries
    await runtime.manage("approve", entry_id=entry.id, expected_fingerprint=entry.fingerprint, is_idle=lambda: True)
    before = runtime.snapshot
    path = settings_path(runtime.workspace, scope="project", home=runtime.home)
    original = path.read_bytes()
    replaced = {"hooks": definition("Stop", "newer")}
    idle = True
    run_io = command_hooks.run_session_io

    async def interrupt(operation, *args, **kwargs):
        nonlocal idle
        value = await run_io(operation, *args, **kwargs)
        if operation.__name__ == "persist":
            idle = False
            if failure == "race":
                write_json(path, replaced)
            if failure != "busy":
                raise asyncio.CancelledError()
        return value

    monkeypatch.setattr(command_hooks, "run_session_io", interrupt)
    with pytest.raises(RuntimeError if failure == "busy" else asyncio.CancelledError) as error:
        await _delete(runtime, entry, is_idle=lambda: idle)
    assert runtime.snapshot is before
    reopened = ProjectApprovalStore.load(runtime.workspace, home=runtime.home)
    if failure == "race":
        assert isinstance(error.value.__cause__, SettingsConflictError)
        assert read_settings_file(path) == replaced
        assert not reopened.is_approved(entry.target)
    else:
        assert path.read_bytes() == original
        assert reopened.is_approved(entry.target) and runtime.approvals.is_approved(entry.target)
    await runtime.close()


async def test_hooks_delete_with_pipe_input(tmp_path, monkeypatch):
    runtime = await runtime_at(tmp_path, definition("Stop", "fixture"), "local")
    session = SimpleNamespace(command_hooks=runtime, turn_active=False, run_handle=SimpleNamespace(is_active=False),
                              agent=SimpleNamespace(_bind_project_hook_options=Mock()))
    frames = asyncio.Queue()
    render = cli_input.format_selector_fragments

    def capture(*args, **kwargs):
        result = render(*args, **kwargs)
        frames.put_nowait("".join(text for _, text in result))
        return result

    async def wait_for(label):
        while label not in (view := await frames.get()):
            pass
        return view

    class Narrow(DummyOutput):
        def get_size(self):
            return Size(rows=24, columns=60)

    monkeypatch.setattr(cli_input, "format_selector_fragments", capture)
    with create_pipe_input() as pipe:
        terminal = cli_input.TerminalInput(workspace=tmp_path, history_path=tmp_path / "history", commands={},
                                           theme="plain", input=pipe, output=Narrow(), todo_panel_formatter=lambda _: [])
        task = asyncio.create_task(hooks_panel(SimpleNamespace(session=session, terminal=terminal)))
        try:
            await asyncio.wait_for(wait_for("pending approval"), 5)
            pipe.send_text("\r")
            await asyncio.wait_for(wait_for("Command: fixture"), 5)
            pipe.send_text("\t")
            actions = await asyncio.wait_for(wait_for("Delete"), 5)
            assert actions.index("Approve") < actions.index("Delete")
            pipe.send_text("\x1b[B\r")
            await asyncio.wait_for(wait_for("no hooks yet"), 5)
            pipe.send_text("\x03")
            await asyncio.wait_for(task, 5)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await runtime.close()
    assert not runtime.snapshot.entries
