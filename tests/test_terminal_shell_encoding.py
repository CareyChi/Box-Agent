"""Real Windows PowerShell output across the shared shell consumers."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import shutil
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


async def _shared_consumer(tmp_path, consumer, command, *, approve_fixture=False):
    if consumer == "host_foreground":
        exit_code, output, timed_out = await run_foreground_command(
            command, cwd=tmp_path, timeout=30, runtime_env=_POWERSHELL_ENV,
        )
        assert not timed_out
        return exit_code, output
    owner = f"powershell-parser-{consumer}"
    tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True,
                    runtime_env=_POWERSHELL_ENV, process_owner_id=owner)
    execution = {"command": command, "timeout": 30, "run_in_background": consumer == "background"}
    result = await tool.execute(**execution)
    if approve_fixture and result.permission_request is not None:
        request = result.permission_request
        assert not result.success and result.bash_id is None
        assert request["scope"] == "safety" and request["requested_scope"] == "dangerous_command"
        assert request["command"] == command
        assert request["risk"] == "Dynamically constructed shell executable"
        tool.approve_permission_request(request)
        result = await tool.execute(**execution)
    if consumer == "foreground":
        return result.exit_code, result.stdout + result.stderr
    started = result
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


async def _native_command(tmp_path, command):
    tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True, runtime_env=_POWERSHELL_ENV)
    return await asyncio.to_thread(
        subprocess.run, [tool._powershell_executable, "-NoProfile", "-Command", command],
        cwd=tmp_path, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=30,
    )


@pytest.fixture
async def powershell_using_command(tmp_path):
    module = tmp_path / "SelectionFixture.psm1"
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
    assembly_source = Path(assembly.stdout.decode("utf-8").strip())
    assembly_file = tmp_path / "FixtureAssembly.dll"
    await asyncio.to_thread(shutil.copyfile, assembly_source, assembly_file)
    assembly_path = str(assembly_file).replace("'", "''")
    return (
        "# original leading comment\r\n"
        "using namespace System.Text\r\n"
        "using module './SelectionFixture.psm1'\r\n"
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
    command = powershell_using_command + ending
    native = await _native_command(tmp_path, command)
    assert native.returncode == exit_code, native.stderr.decode("utf-8", errors="replace")
    assert b"module loaded" in native.stdout
    actual, output = await _shared_consumer(tmp_path, consumer, command, approve_fixture=True)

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

    native = await _native_command(tmp_path, command)
    assert native.returncode == 1, native.stderr.decode("utf-8", errors="replace")

    exit_code, output = await _shared_consumer(tmp_path, consumer, command)

    assert exit_code == 1, output
    assert "目录" in output


@pytest.mark.parametrize(("body", "exit_code", "lines"), [
    ("Write-Output 'first'; return 'returned'; throw 'unreachable'", 0, ["first", "returned"]),
    ("begin { 'begin' } process { 'process' } end { Write-Error 'fixture failure' }", 1,
     ["begin"]),
    ("Write-Output 'before break'; break; throw 'unreachable'", 0, ["before break"]),
])
async def test_windows_powershell_preserves_complete_script_control_flow(tmp_path, body, exit_code, lines):
    command = "using namespace System.Text\n" + body
    native = await _native_command(tmp_path, command)
    assert native.returncode == exit_code, native.stderr.decode("utf-8", errors="replace")
    native_lines = native.stdout.decode("ascii").splitlines()
    assert native_lines == lines

    actual, output = await _shared_consumer(tmp_path, "host_foreground", command)

    assert actual == native.returncode, output
    assert output.splitlines()[:len(lines)] == lines
    assert output.splitlines().count("process") == native_lines.count("process")
    assert "unreachable" not in output


async def test_windows_powershell_retains_native_host_location_environment_and_apartment(tmp_path, monkeypatch):
    workspace = tmp_path / "working [copy]'s 目录"
    workspace.mkdir()
    monkeypatch.setenv("BOX_AGENT_NATIVE_FIXTURE", "inherited 目录")
    command = """using namespace System.Text
$state = [ordered]@{
    location = (Get-Location).ProviderPath
    hostName = $Host.Name
    apartment = [System.Threading.Thread]::CurrentThread.GetApartmentState().ToString()
    language = $ExecutionContext.SessionState.LanguageMode.ToString()
    profile = [string]$PROFILE
    profileAllHosts = $PROFILE.AllUsersAllHosts
    profileAllUsersCurrentHost = $PROFILE.AllUsersCurrentHost
    profileCurrentUserAllHosts = $PROFILE.CurrentUserAllHosts
    profileCurrentUserCurrentHost = $PROFILE.CurrentUserCurrentHost
    environment = $env:BOX_AGENT_NATIVE_FIXTURE
    bootstrapPresent = $null -ne (Get-Variable boxRunner -ErrorAction SilentlyContinue)
}
[Convert]::ToBase64String([Encoding]::UTF8.GetBytes(($state | ConvertTo-Json -Compress)))
"""
    native = await _native_command(workspace, command)
    assert native.returncode == 0, native.stderr.decode("utf-8", errors="replace")
    expected = json.loads(base64.b64decode(native.stdout))

    exit_code, output = await _shared_consumer(workspace, "host_foreground", command)

    assert exit_code == 0, output
    actual = json.loads(base64.b64decode(output))
    assert actual.pop("location") == str(workspace)
    expected.pop("location")
    assert actual == expected
    assert expected["environment"] == "inherited 目录" and expected["bootstrapPresent"] is False


async def test_windows_powershell_streams_objects_before_the_command_finishes(tmp_path):
    owner = "powershell-live-output"
    tool = BashTool(workspace_dir=str(tmp_path), non_interactive=True,
                    runtime_env=_POWERSHELL_ENV, process_owner_id=owner)
    command = (
        "using namespace System.Text\n"
        "Write-Output ([StringBuilder]::new('stream 目录').ToString())\n"
        "while (-not (Test-Path -LiteralPath './release')) { Start-Sleep -Milliseconds 20 }\n"
        "exit 0"
    )
    started = await tool.execute(command=command, run_in_background=True)
    assert started.success and started.bash_id, started.content
    output_tool = BashOutputTool(process_owner_id=owner)
    shell = BackgroundShellManager.get(started.bash_id, owner)
    try:
        async def read_until_visible():
            output = ""
            while "stream 目录" not in output:
                result = await output_tool.execute(bash_id=started.bash_id)
                assert result.success, result.content
                output += result.stdout
                await asyncio.sleep(0.01)
        await asyncio.wait_for(read_until_visible(), timeout=10)
        assert shell.status == "running"
        (tmp_path / "release").touch()

        async def wait_for_exit():
            while shell.status == "running":
                await asyncio.sleep(0.01)
        await asyncio.wait_for(wait_for_exit(), timeout=10)
        assert shell.exit_code == 0
    finally:
        await BackgroundShellManager.terminate(started.bash_id, owner)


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
            bash_id = None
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
