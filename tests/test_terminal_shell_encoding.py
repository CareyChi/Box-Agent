"""Real Windows PowerShell output across the shared shell consumers."""

from __future__ import annotations

import asyncio
import sys

import pytest

from box_agent.tools.bash_tool import (
    BackgroundShellManager,
    BashOutputTool,
    BashTool,
    run_foreground_command,
)


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell stream encoding")

_OUTPUT_COMMAND = (
    "Write-Output '目录内容'; Write-Output 'second line'; "
    "[Console]::Error.WriteLine('错误内容')"
)
_POWERSHELL_ENV = {"BOX_AGENT_BUNDLED_BASH": ""}


@pytest.mark.parametrize(("ending", "exit_code"), [
    ("exit 0", 0), ("exit 7", 7), ("throw 'fixture failure'", 1),
])
async def test_windows_powershell_unicode_streams_preserve_exit_status(tmp_path, ending, exit_code):
    tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True, runtime_env=_POWERSHELL_ENV)

    result = await tool.execute(command=f"{_OUTPUT_COMMAND}; {ending}", timeout=30)

    assert result.exit_code == exit_code, result.content
    assert result.success is (exit_code == 0)
    assert result.stdout.splitlines() == ["目录内容", "second line"]
    assert "错误内容" in result.stderr
    assert "\ufffd" not in result.stdout + result.stderr
    assert "\ufeff" not in result.stdout + result.stderr


@pytest.mark.parametrize("consumer", ["background", "host_foreground"])
async def test_windows_powershell_combined_output_uses_utf8(tmp_path, consumer):
    command = f"{_OUTPUT_COMMAND}; exit 7"
    if consumer == "host_foreground":
        exit_code, output, timed_out = await run_foreground_command(
            command, cwd=tmp_path, timeout=30, runtime_env=_POWERSHELL_ENV,
        )
        assert not timed_out
    else:
        owner = "powershell-encoding-fixture"
        tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True,
                        runtime_env=_POWERSHELL_ENV, process_owner_id=owner)
        started = await tool.execute(command=command, run_in_background=True)
        assert started.success and started.bash_id, started.content
        try:
            shell = BackgroundShellManager.get(started.bash_id, owner)

            async def wait_for_output():
                while shell.status == "running":
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(wait_for_output(), timeout=30)
            result = await BashOutputTool(process_owner_id=owner).execute(bash_id=started.bash_id)
            assert result.status == "failed", result.content
            exit_code, output = result.exit_code, result.stdout
        finally:
            await BackgroundShellManager.terminate(started.bash_id, owner)

    assert exit_code == 7
    assert "目录内容" in output and "second line" in output and "错误内容" in output
    assert "\ufffd" not in output and "\ufeff" not in output


async def test_windows_powershell_keeps_default_file_decoding(tmp_path):
    target = tmp_path / "legacy.txt"
    target.write_bytes(b"\xe9 A")
    escaped = str(target).replace("'", "''")
    command = (
        f"$path = '{escaped}'; "
        "$expected = [System.IO.File]::ReadAllText($path, [System.Text.Encoding]::Default); "
        "$actual = Get-Content -LiteralPath $path -Raw; "
        "if ($actual -cne $expected) { throw 'File decoding changed' }; "
        "Write-Output 'DEFAULT_ENCODING_OK'"
    )
    tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True, runtime_env=_POWERSHELL_ENV)

    result = await tool.execute(command=command, timeout=30)

    assert result.success, result.content
    assert result.stdout.strip() == "DEFAULT_ENCODING_OK"
    assert target.read_bytes() == b"\xe9 A"
