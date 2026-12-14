"""Standalone Driver lifecycle, without a GUI or system-wide daemon."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from box_agent.plugins.cua import driver as module
from box_agent.plugins.cua.config import CuaRuntimeConfig
from box_agent.plugins.cua.lifecycle import CuaRuntimeManager


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    process = SimpleNamespace(returncode=None, terminate=Mock(), kill=Mock(), wait=AsyncMock())
    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
    result = module.DriverAdapter(str(tmp_path / "cua-driver"))
    yield result, process
    assert result._pending_handle is None
    result.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("retry", [True, False])
async def test_cancelled_probe_reaps_owned_process_and_retries_failed_cleanup(adapter, retry):
    instance, process = adapter
    waiting = asyncio.Event()

    async def probe(endpoint):
        waiting.set()
        await asyncio.Event().wait()

    if retry:
        process.terminate.side_effect = [PermissionError("fixture"), None]
    instance.probe = probe
    task = asyncio.create_task(instance.start(CuaRuntimeConfig(enabled=True)))
    await asyncio.wait_for(waiting.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    if retry:
        assert instance._pending_handle is not None
        with pytest.raises(RuntimeError, match="preserving private endpoint"):
            instance.cleanup()
        assert Path(instance.directory.name).exists()
        await instance.close_pending()
    assert instance._pending_handle is None
    process.wait.assert_awaited_once()
    assert process.terminate.call_count == (2 if retry else 1)


@pytest.mark.asyncio
async def test_daemon_exit_allows_readiness_to_launch_a_replacement(adapter):
    instance, process = adapter
    instance.probe = AsyncMock(side_effect=[True, True, False, True, True])
    manager = CuaRuntimeManager(
        CuaRuntimeConfig(enabled=True, driver_path=instance.driver),
        probe=instance.ready, start=instance.start,
    )
    try:
        assert (await manager.ensure_ready()).owned
        first = manager._owned
        process.returncode = 1
        replacement = SimpleNamespace(returncode=None, terminate=Mock(), kill=Mock(), wait=AsyncMock())
        module.asyncio.create_subprocess_exec.return_value = replacement
        assert (await manager.ensure_ready()).owned
        assert manager._owned is not first
        assert module.asyncio.create_subprocess_exec.await_count == 2
        for call in module.asyncio.create_subprocess_exec.await_args_list:
            assert call.args == (instance.driver, "serve", "--socket", instance.endpoint)
        process.terminate.assert_not_called()
    finally:
        await manager.close()
    replacement.terminate.assert_called_once()
    replacement.wait.assert_awaited_once()


@pytest.mark.asyncio
async def test_driver_probes_failures_and_never_replaces_shared_endpoint(monkeypatch):
    instance = module.DriverAdapter("driver", endpoint="shared")
    command = AsyncMock(side_effect=[(0, "daemon not running"), (1, "running"), (0, "running")])
    monkeypatch.setattr(module, "command", command)
    assert not await instance.ready(instance.endpoint)
    assert not await instance.ready(instance.endpoint)
    assert await instance.ready(instance.endpoint)
    with pytest.raises(RuntimeError, match="shared daemon"):
        await instance.start(CuaRuntimeConfig(enabled=True, endpoint=instance.endpoint))
    for call in command.await_args_list:
        assert call.args == ("driver", "status", "--socket", instance.endpoint)
    instance.cleanup()
