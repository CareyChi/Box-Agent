"""Real Windows PowerShell output across the shared shell consumers."""

from __future__ import annotations

import asyncio
import subprocess
import sys

import pytest

from box_agent.tools.bash_tool import (
    BackgroundShellManager,
    BashOutputTool,
    BashTool,
    run_foreground_command,
)
from box_agent.tools import bash_tool


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell stream encoding")

_OUTPUT_COMMAND = (
    "Write-Output '目录内容'; Write-Output 'second line'; "
    "[Console]::Error.WriteLine('错误内容')"
)
_POWERSHELL_ENV = {"BOX_AGENT_BUNDLED_BASH": ""}


async def _shared_consumer(tmp_path, consumer, command):
    if consumer == "host_foreground":
        exit_code, output, timed_out = await run_foreground_command(
            command, cwd=tmp_path, timeout=30, runtime_env=_POWERSHELL_ENV,
        )
        assert not timed_out
        return exit_code, output
    owner = f"powershell-parser-{consumer}"
    tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True,
                    runtime_env=_POWERSHELL_ENV, process_owner_id=owner)
    if consumer == "foreground":
        result = await tool.execute(command=command, timeout=30)
        return result.exit_code, result.stdout + result.stderr
    started = await tool.execute(command=command, run_in_background=True)
    assert started.success and started.bash_id, started.content
    try:
        shell = BackgroundShellManager.get(started.bash_id, owner)

        async def wait_for_output():
            while shell.status == "running":
                await asyncio.sleep(0.01)
        await asyncio.wait_for(wait_for_output(), timeout=30)
        result = await BashOutputTool(process_owner_id=owner).execute(bash_id=started.bash_id)
        assert result.success, result.content
        return result.exit_code, result.stdout
    finally:
        await BackgroundShellManager.terminate(started.bash_id, owner)


@pytest.fixture
async def powershell_using_command(tmp_path):
    module = tmp_path / "fixture's module.psm1"
    module.write_text("class SelectionFixture { [string] Value() { return 'module loaded' } }\n",
                      encoding="utf-8-sig")
    tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True, runtime_env=_POWERSHELL_ENV)
    assembly = await asyncio.to_thread(
        subprocess.run,
        [tool._powershell_executable, "-NoProfile", "-Command",
         "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
         "[System.Xml.XmlDocument].Assembly.Location"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=30, check=True,
    )
    assembly_path = assembly.stdout.decode("utf-8").strip().replace("'", "''")
    return (
        "# original leading comment\r\n"
        "using namespace System.Text\r\n"
        "using module './fixture''s module.psm1'\r\n"
        f"using assembly '{assembly_path}'\r\n"
        "param([string] $Value = '目录')\r\n"
        "[StringBuilder]::new($Value).ToString()\r\n"
        "[SelectionFixture]::new().Value()\r\n"
        "[System.Xml.XmlDocument]::new().CreateElement('元素').Name\r\n"
        "$literal = @'\r\n"
        "‘smart quotes’ 'single quotes' \"double quotes\" $literal `backtick\r\n"
        "using namespace literal.content\r\n"
        "'@\r\n"
        "[Console]::Out.WriteLine($literal)\r\n"
        "[Console]::Error.WriteLine('错误内容')\r\n"
    )


@pytest.mark.parametrize("consumer", ["foreground", "background", "host_foreground"])
@pytest.mark.parametrize(("ending", "exit_code"), [
    ("exit 0", 0), ("exit 7", 7), ("throw 'fixture failure'", 1),
])
async def test_windows_powershell_using_and_original_tokens_keep_their_parse_boundary(
    tmp_path, powershell_using_command, consumer, ending, exit_code,
):
    actual, output = await _shared_consumer(tmp_path, consumer, powershell_using_command + ending)

    assert actual == exit_code, output
    for expected in ("目录", "module loaded", "元素", "错误内容",
                     "‘smart quotes’ 'single quotes' \"double quotes\" $literal `backtick",
                     "using namespace literal.content"):
        assert expected in output
    assert "\ufffd" not in output and "\ufeff" not in output
    if exit_code == 1:
        assert "fixture failure" in output


@pytest.mark.parametrize("consumer", ["foreground", "background", "host_foreground"])
@pytest.mark.parametrize("ending", ["native_failure", "nonterminating_error"])
async def test_windows_powershell_keeps_implicit_last_command_failure(tmp_path, consumer, ending):
    executable = sys.executable.replace("'", "''")
    last_command = (f"& '{executable}' -c 'import sys; sys.exit(7)'" if ending == "native_failure"
                    else "Write-Error 'fixture failure'")
    command = "using namespace System.Text\nWrite-Output ([StringBuilder]::new('目录').ToString())\n" + last_command

    exit_code, output = await _shared_consumer(tmp_path, consumer, command)

    assert exit_code == 1, output
    assert "目录" in output


@pytest.mark.parametrize("consumer", ["foreground", "background", "host_foreground"])
async def test_windows_powershell_using_cancellation_reaps_its_job(tmp_path, monkeypatch, consumer):
    ready, request, late = (tmp_path / name for name in ("ready", "request", "late"))
    child_code = (
        "import pathlib, time\n"
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(request)!r}).exists(): time.sleep(0.01)\n"
        f"pathlib.Path({str(late)!r}).touch()\n"
    )
    parent = tmp_path / "parent.py"
    parent.write_text(
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "time.sleep(30)\n", encoding="utf-8",
    )
    executable, script = (str(path).replace("'", "''") for path in (sys.executable, parent))
    command = f"using namespace System.Text\n& '{executable}' '{script}'"
    original = bash_tool._ShellProcessRunner._spawn_subprocess
    created = asyncio.get_running_loop().create_future()

    async def capture(runner, *args, **kwargs):
        process = await original(runner, *args, **kwargs)
        created.set_result(process)
        return process

    monkeypatch.setattr(bash_tool._ShellProcessRunner, "_spawn_subprocess", capture)
    owner = f"powershell-cancel-{consumer}"
    tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True,
                    runtime_env=_POWERSHELL_ENV, process_owner_id=owner)
    operation = None
    bash_id = None
    handles = []
    job = None
    try:
        if consumer == "background":
            started = await tool.execute(command=command, run_in_background=True)
            assert started.success and started.bash_id, started.content
            bash_id = started.bash_id
        elif consumer == "foreground":
            operation = asyncio.create_task(tool.execute(command=command, timeout=30))
        else:
            operation = asyncio.create_task(run_foreground_command(
                command, cwd=tmp_path, timeout=30, runtime_env=_POWERSHELL_ENV,
            ))
        process = await asyncio.wait_for(created, timeout=10)
        job = process._box_agent_windows_job

        async def wait_for_child():
            while not ready.exists():
                await asyncio.sleep(0.01)
        await asyncio.wait_for(wait_for_child(), timeout=10)
        handles = job._retain_members()
        assert len(handles) >= 3, "The shell, Python parent and child must share this command's job"
        if operation is not None:
            operation.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(operation, timeout=10)
        else:
            await asyncio.wait_for(BackgroundShellManager.terminate(bash_id, owner), timeout=10)
        assert all(job.api.WaitForSingleObject(handle, 0) == 0 for handle in handles)
        assert job.handle is None
        request.touch()
        await asyncio.sleep(0.2)
        assert not late.exists()
    finally:
        if operation is not None:
            if not operation.done():
                operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)
        if bash_id is not None:
            await BackgroundShellManager.terminate(bash_id, owner)
        if created.done() and not created.cancelled():
            await BashTool._kill_process_tree(created.result())
        if job is not None:
            for handle in handles:
                job.api.CloseHandle(handle)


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
            assert result.success, result.content
            exit_code, output = result.exit_code, result.stdout
        finally:
            await BackgroundShellManager.terminate(started.bash_id, owner)

    assert exit_code == 7
    assert "目录内容" in output and "second line" in output and "错误内容" in output
    assert "\ufffd" not in output and "\ufeff" not in output


async def test_windows_powershell_keeps_default_file_decoding(tmp_path):
    target = tmp_path / "legacy.txt"
    encoded = "ANSI café 目录".encode("mbcs", errors="replace")
    expected = encoded.decode("mbcs")
    target.write_bytes(encoded)
    escaped = str(target).replace("'", "''")
    command = f"Get-Content -LiteralPath '{escaped}' -Raw"
    tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True, runtime_env=_POWERSHELL_ENV)

    result = await tool.execute(command=command, timeout=30)

    assert result.success, result.content
    assert result.stdout.rstrip("\r\n") == expected
    assert target.read_bytes() == encoded
