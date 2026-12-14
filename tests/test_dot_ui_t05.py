"""前台 Bash 向宿主开放的交接窗口。"""

import asyncio
from unittest.mock import AsyncMock

import pytest

from box_agent.run_control import RunControl
from box_agent.tools import bash_tool
from box_agent.tools.base import bind_tool_cancellation
from box_agent.tools.model_tool_context import scoped_model_tool_context


class _Process:
    def __init__(self):
        self.stdout = self.stderr = self
        self.returncode = None
        self.started = asyncio.Event()
        self.cleanup = asyncio.Event()
        self.release = asyncio.Event()
        self.exited = asyncio.Event()

    async def read(self, _size):
        self.started.set()
        await self.exited.wait()
        return b""

    async def communicate(self):
        self.started.set()
        await self.exited.wait()
        return b"child output", b""

    async def wait(self):
        await self.exited.wait()
        return self.returncode

    def exit(self, code):
        self.returncode = code
        self.exited.set()


@pytest.fixture
def foreground(tmp_path, monkeypatch):
    process = _Process()
    tool = bash_tool.BashTool(str(tmp_path), process_owner_id="t05")

    async def kill(target):
        target.cleanup.set()
        await target.release.wait()
        target.exit(-9)

    monkeypatch.setattr(tool, "_create_subprocess", AsyncMock(return_value=process))
    monkeypatch.setattr(tool, "_kill_process_tree", kill)
    monkeypatch.setattr(tool, "_process_tree_rss_bytes", lambda _: 0)
    monkeypatch.setattr(bash_tool, "_FOREGROUND_RESOURCE_POLL_SECONDS", 0.01)
    return tool, process, RunControl()


async def test_child_bash_stays_in_foreground(foreground):
    tool, process, control = foreground

    async def invoke():
        yield await tool.execute("echo child")

    events = scoped_model_tool_context(invoke(), model="fixture", max_output_tokens=100, is_subagent=True)
    with bind_tool_cancellation(lambda: False, control):
        task = asyncio.create_task(anext(events))
    try:
        await asyncio.wait_for(process.started.wait(), 2)
        assert not control.request_background()
    finally:
        process.exit(0)
        result = await asyncio.wait_for(task, 2)
        await events.aclose()
    assert result.success and not result.bash_id and result.stdout == "child output"


@pytest.mark.parametrize("stop", ["rss", "timeout", "tool", "batch"])
async def test_stopping_command_never_transfers_to_background(foreground, monkeypatch, stop):
    tool, process, control = foreground
    cancelled = asyncio.Event()
    if stop == "rss":
        monkeypatch.setattr(tool, "_process_tree_rss_bytes", lambda _: 3 * 1024**3)
    with bind_tool_cancellation(cancelled.is_set, control):
        task = asyncio.create_task(tool.execute("echo fixture", timeout=1 if stop == "timeout" else 30))
    try:
        await asyncio.wait_for(process.started.wait(), 2)
        if stop == "tool":
            cancelled.set()
            assert not control.request_background()
        if stop == "batch":
            control.cancel_task(task)
            assert not control.request_background()
        await asyncio.wait_for(process.cleanup.wait(), 3)
        assert not control.cancelled and process.returncode is None
        assert not control.request_background()
        assert not bash_tool.BackgroundShellManager.get_available_ids("t05")
    finally:
        process.release.set()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 2)
    assert process.returncode == -9 and not control.request_background()
    if stop == "batch":
        assert task.cancelled()
    else:
        result = task.result()
        expected = {"rss": "BASH_RESOURCE_LIMIT", "timeout": "timed out", "tool": "interrupted"}
        assert not result.success and not result.bash_id and expected[stop] in result.error
