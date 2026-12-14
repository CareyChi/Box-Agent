"""Installed-driver adapter. No downloading, shell execution, or global stop."""
from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
import sys
import tempfile
from uuid import uuid4

from .config import CuaRuntimeConfig


def installed_driver() -> str | None:
    from box_agent.tools.cua_install import shared_driver
    shared = shared_driver()
    if shared:
        return str(shared)
    candidates = [shutil.which("cua-driver"), str(Path.home() / ".local/bin/cua-driver")]
    return next((str(Path(p).resolve()) for p in candidates if p and Path(p).is_file()), None)


async def command(*args: str) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 5)
        return process.returncode or 0, (stdout + stderr).decode(errors="replace")
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


class DriverAdapter:
    def __init__(self, driver: str, endpoint: str | None = None):
        self.driver = driver
        self.directory = None if endpoint else tempfile.TemporaryDirectory(prefix="box-cua-")
        self.endpoint = endpoint or (
            rf"\\.\pipe\box-cua-{uuid4().hex}" if sys.platform == "win32"
            else str(Path(self.directory.name) / "driver.sock")
        )
        self._pending_handle = None

    async def probe(self, endpoint: str) -> bool:
        code, output = await command(self.driver, "status", "--socket", endpoint)
        return code == 0 and "not running" not in output.lower() and "running" in output.lower()

    async def ready(self, endpoint: str) -> bool:
        return await self.probe(endpoint)

    async def start(self, config: CuaRuntimeConfig):
        if config.endpoint:
            raise RuntimeError("Configured standalone endpoint is unavailable; refusing to replace a shared daemon")
        await self.close_pending()
        handle = DriverHandle(self)
        # Keep ownership until handoff; failed cleanup is retried on close.
        self._pending_handle = handle
        try:
            handle.process = await asyncio.create_subprocess_exec(
                self.driver, "serve", "--socket", self.endpoint,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            for _ in range(100):
                if await self.probe(self.endpoint):
                    self._pending_handle = None  # Transferred to CuaRuntimeManager.
                    return handle
                if handle.process and handle.process.returncode is not None:
                    raise RuntimeError("CUA daemon exited before readiness")
                await asyncio.sleep(.1)
            raise RuntimeError("CUA daemon did not become ready")
        except BaseException as error:
            try:
                await self.close_pending()
            except BaseException as cleanup_error:
                if hasattr(error, "add_note"):
                    error.add_note(f"CUA pending launch cleanup failed: {cleanup_error}")
            raise

    async def close_pending(self):
        if self._pending_handle is not None:
            await self._pending_handle.close()
            self._pending_handle = None

    def cleanup(self):
        if self._pending_handle is not None:
            raise RuntimeError("CUA launch cleanup is pending; preserving private endpoint")
        if self.directory:
            self.directory.cleanup()


class DriverHandle:
    def __init__(self, adapter: DriverAdapter):
        self.adapter = adapter
        self.endpoint = adapter.endpoint
        self.process = None

    async def close(self):
        if self.process:
            if self.process.returncode is None:
                self.process.terminate()
                try:
                    await asyncio.wait_for(self.process.wait(), 5)
                except asyncio.TimeoutError:
                    self.process.kill()
                    await self.process.wait()
        elif await self.adapter.probe(self.endpoint):
            # This endpoint is inside our fresh private directory; never stop the
            # default/global driver.
            code, output = await command(self.adapter.driver, "stop", "--socket", self.endpoint)
            if code or await self.adapter.probe(self.endpoint):
                raise RuntimeError(f"Owned CUA daemon did not stop: {output}")
        if self.adapter.directory is not None and sys.platform != "win32":
            # Keep the private address stable for MCP, but remove our confirmed
            # stopped instance's socket so a later ensure can reuse that address.
            Path(self.endpoint).unlink(missing_ok=True)
