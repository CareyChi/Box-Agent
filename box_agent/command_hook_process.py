"""Bounded command Hook processes with owned descendant cleanup."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
from time import monotonic
from typing import Any, Callable


_OUTPUT_LIMIT = 32 * 1024


@dataclass(frozen=True, slots=True)
class CommandProcessResult:
    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    error: str | None = None


async def _settle(task: asyncio.Task, *, propagate_cancel: bool = False) -> Any:
    """Finish cleanup even if the caller receives another cancellation."""
    interrupted = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            interrupted = True
    result = task.result()
    if interrupted and propagate_cancel:
        raise asyncio.CancelledError
    return result


async def _spawn(command: str, workspace: Path) -> asyncio.subprocess.Process:
    options = dict(cwd=str(workspace), stdin=asyncio.subprocess.PIPE,
                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    if sys.platform == "win32":
        from .tools.bash_windows_job import create_owned_windows_subprocess

        return await create_owned_windows_subprocess(
            command, _spawn=asyncio.create_subprocess_shell, executable=os.environ.get("COMSPEC"), **options,
        )
    return await asyncio.create_subprocess_exec("/bin/sh", "-c", command, start_new_session=True, **options)


async def run_command_hook(
    command: str, payload: dict[str, Any], *, workspace: Path, timeout: float,
    deadline: float, is_cancelled: Callable[[], bool],
) -> CommandProcessResult:
    """Send one UTF-8 JSON document on stdin and retain bounded output per stream."""
    if is_cancelled():
        raise asyncio.CancelledError
    end = min(deadline, monotonic() + timeout)
    if end <= monotonic():
        return CommandProcessResult(None, error="Command Hook chain timed out")
    wire = (json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    process = None
    launch = asyncio.create_task(_spawn(command, workspace))
    collectors: list[asyncio.Task] = []
    buffers = [bytearray(), bytearray()]
    truncated = [False, False]
    combined = None

    async def read(stream: asyncio.StreamReader, index: int) -> None:
        while chunk := await stream.read(8192):
            remaining = _OUTPUT_LIMIT - len(buffers[index])
            buffers[index].extend(chunk[:remaining])
            truncated[index] |= len(chunk) > remaining

    async def feed() -> None:
        try:
            process.stdin.write(wire)
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            process.stdin.close()
            try:
                await process.stdin.wait_closed()
            except (BrokenPipeError, ConnectionResetError):
                pass

    async def cleanup() -> None:
        if process is None:
            return
        from .tools.bash_tool import BashTool

        await BashTool._terminate_process_tree(process)
        try:
            await asyncio.wait_for(process.wait(), timeout=2)
        finally:
            if combined is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(combined), timeout=2)
                except (asyncio.TimeoutError, BrokenPipeError, ConnectionResetError):
                    combined.cancel()
                except asyncio.CancelledError:
                    pass
            for task in collectors:
                if not task.done():
                    task.cancel()
            if collectors:
                await asyncio.gather(*collectors, return_exceptions=True)

    error = None
    try:
        try:
            process = await asyncio.shield(launch)
        except asyncio.CancelledError:
            process = await _settle(launch)
            raise
        collectors = [asyncio.create_task(read(process.stdout, 0)),
                      asyncio.create_task(read(process.stderr, 1)), asyncio.create_task(feed())]
        combined = asyncio.gather(*collectors, process.wait())
        while not combined.done():
            if is_cancelled():
                raise asyncio.CancelledError
            remaining = end - monotonic()
            if remaining <= 0:
                error = "Command Hook timed out"
                break
            await asyncio.wait({combined}, timeout=min(remaining, 0.05))
        if combined.done():
            combined.result()
            if monotonic() > end:
                error = "Command Hook timed out"
    except OSError as exc:
        error = f"Could not execute command Hook: {exc}"
    finally:
        await _settle(asyncio.create_task(cleanup()), propagate_cancel=True)
    return CommandProcessResult(
        process.returncode if process is not None else None,
        buffers[0].decode("utf-8", errors="replace"), buffers[1].decode("utf-8", errors="replace"),
        truncated[0], truncated[1], error,
    )
