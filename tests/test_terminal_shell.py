import asyncio
from contextlib import closing
import ctypes
import os
import shlex
import sys
import time

import pytest

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.events import DoneEvent, ErrorEvent, StopReason
from box_agent.schema import StreamEvent
from box_agent.session_log import SessionLog
from box_agent.terminal_shell import run_shell_command
from box_agent.tools import bash_tool


def python_command(code):
    if sys.platform == "win32":
        quote = lambda value: "'" + value.replace("'", "''") + "'"
        return f"& {quote(sys.executable)} -c {quote(code)}; exit $LASTEXITCODE"
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"


@pytest.fixture
def shell_session(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "home" / "sessions", session_id="shell-test", cwd=workspace)
    agent = Agent(object(), "Test agent", [], workspace_dir=str(workspace),
                  session_log=log, enable_builtin_tools=False)
    session = AgentSession(agent)
    yield session, log, workspace
    log.close()


async def test_success_combines_output_and_uses_workspace(shell_session):
    session, log, workspace = shell_session
    command = python_command("import os,sys; print(os.getcwd(),flush=True); sys.stderr.write('stderr\\n'); sys.stderr.flush(); print('stdout',flush=True)")
    result = await run_shell_command(session, command)
    assert result.command == command
    assert result.exit_code == 0 and not result.timed_out and not result.truncated
    assert result.output.splitlines() == [str(workspace), "stderr", "stdout"]
    assert session.agent.messages[-1].content == f"$ {command}\n{result.output}\n(exit code 0)"
    assert log.events[-1]["data"]["content"] == session.agent.messages[-1].content


async def test_nonzero_exit_is_recorded(shell_session):
    session, log, _ = shell_session
    command = python_command("import sys; print('failure'); sys.exit(7)")
    result = await run_shell_command(session, command)
    assert result.exit_code == 7 and not result.timed_out
    assert "failure" in result.output
    assert log.events[-1]["data"]["content"].endswith("(exit code 7)")


async def test_timeout_stops_process_and_records_output(shell_session, monkeypatch):
    session, log, workspace = shell_session
    command = python_command(
        "import time; print('started', flush=True); open('started.flag', 'x').close(); time.sleep(30)"
    )
    # 命令计时从启动器返回开始。等真实子进程已刷新输出再交给计时器，
    # 不把高负载下 PowerShell 和 Python 的冷启动时间计入这 3 秒。
    spawn = bash_tool._ShellProcessRunner._create_subprocess
    ready = workspace / "started.flag"

    async def wait_for_output():
        while not ready.exists():
            await asyncio.sleep(0.02)

    async def start_ready(self, command, *, merge_stderr):
        process = await spawn(self, command, merge_stderr=merge_stderr)
        try:
            await asyncio.wait_for(wait_for_output(), timeout=10)
        except BaseException:
            await self._terminate_process_tree(process)
            raise
        return process

    monkeypatch.setattr(bash_tool._ShellProcessRunner, "_create_subprocess", start_ready)
    result = await run_shell_command(session, command, timeout=3.0)
    assert result.exit_code is None and result.timed_out
    assert "started" in result.output
    assert log.events[-1]["data"]["content"].endswith("(timed out after 3s)")


async def test_shell_works_without_bash_tool(shell_session):
    session, _, _ = shell_session
    assert "bash" not in session.agent.tools
    result = await run_shell_command(session, python_command("print('no bash tool')"))
    assert result.exit_code == 0
    assert result.output.strip() == "no bash tool"


async def test_shell_uses_current_bash_runtime_environment(shell_session, tmp_path):
    session, _, workspace = shell_session
    tool = bash_tool.BashTool(
        workspace_dir=str(workspace), sandbox_venv_path=str(tmp_path / "venv"),
        runtime_env={"BOX_AGENT_TEST_FLAG": "1"},
    )
    session.agent.tools["bash"] = tool
    command = python_command("import os; print(os.environ.get('BOX_AGENT_TEST_FLAG')); print(os.environ.get('VIRTUAL_ENV'))")
    result = await run_shell_command(session, command)
    assert result.exit_code == 0
    assert result.output.splitlines() == ["1", str(tmp_path / "venv")]

    tool.update_runtime_env({"BOX_AGENT_TEST_FLAG": "2"})
    result = await run_shell_command(session, command)
    assert result.exit_code == 0
    assert result.output.splitlines() == ["2", str(tmp_path / "venv")]

    tool.update_runtime_env({"BOX_AGENT_TEST_FLAG": None})
    result = await run_shell_command(session, command)
    assert result.exit_code == 0
    assert result.output.splitlines() == ["None", str(tmp_path / "venv")]


async def test_timeout_returns_when_grandchild_keeps_pipe_open(shell_session, monkeypatch):
    session, _, workspace = shell_session
    child_code = "import time; time.sleep(90)"
    code = (
        "import subprocess,sys,time; "
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        "print('child started', flush=True); time.sleep(90)"
    )
    captured = []
    original_terminate = bash_tool._ShellProcessRunner._terminate_process_tree

    async def leave_descendants_holding_pipe(process, *, wait_after_kill):
        captured.append(process)
        if process.returncode is None:
            process.kill()

    timeout = 9.0
    start = time.monotonic()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(bash_tool._ShellProcessRunner, "_terminate_process_tree", staticmethod(leave_descendants_holding_pipe))
            result = await asyncio.wait_for(run_shell_command(session, python_command(code), timeout=timeout), timeout=timeout + 9)
        elapsed = time.monotonic() - start
        assert result.timed_out and "child started" in result.output
        assert elapsed < timeout + 9
    finally:
        if captured:
            await original_terminate(captured[0])


async def test_unix_termination_does_not_wait_for_zombie_group(monkeypatch):
    signals = []
    monkeypatch.setattr(bash_tool.os, "killpg", lambda pid, sig: signals.append(sig), raising=False)
    monkeypatch.setattr(bash_tool.signal, "SIGKILL", 9, raising=False)
    process = type("Process", (), {"pid": 1234, "returncode": None})()
    start = time.monotonic()
    await bash_tool._ShellProcessRunner._kill_process_tree_unix(process, wait_after_kill=False)
    assert time.monotonic() - start < 2.0
    assert bash_tool.signal.SIGTERM in signals and bash_tool.signal.SIGKILL in signals


async def test_timeout_bounds_wait_for_process_after_pipe_close(shell_session, monkeypatch):
    session, _, _ = shell_session

    class Pipe:
        closed = False

        def close(self):
            self.closed = True

    class Transport:
        closed = False

        def __init__(self):
            self.pipe = Pipe()

        def get_pipe_transport(self, fd):
            assert fd == 1
            return self.pipe

        def close(self):
            self.closed = True

    class Process:
        returncode = None

        def __init__(self):
            self.stdout = asyncio.StreamReader()
            self._transport = Transport()

        async def wait(self):
            await asyncio.Event().wait()

    process = Process()

    async def spawn(self, command, *, merge_stderr):
        return process

    async def terminate(process, *, wait_after_kill):
        pass

    monkeypatch.setattr(bash_tool._ShellProcessRunner, "_create_subprocess", spawn)
    monkeypatch.setattr(bash_tool._ShellProcessRunner, "_terminate_process_tree", staticmethod(terminate))
    start = time.monotonic()
    result = await asyncio.wait_for(run_shell_command(session, "test", timeout=0.05), timeout=3)
    assert result.timed_out and time.monotonic() - start < 3
    assert process._transport.pipe.closed and process._transport.closed


def process_running(pid):
    if sys.platform == "win32":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x100000, False, pid)
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


async def test_cancel_ends_process_and_does_not_record(shell_session):
    session, log, workspace = shell_session
    command = python_command("import os,time; open('pid.txt','w').write(str(os.getpid())); time.sleep(30)")
    task = asyncio.create_task(run_shell_command(session, command))
    pid_file = workspace / "pid.txt"
    async def wait_for_pid():
        while not pid_file.exists() or not pid_file.read_text():
            await asyncio.sleep(0.05)

    await asyncio.wait_for(wait_for_pid(), timeout=10)
    pid = int(pid_file.read_text())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not process_running(pid)
    assert not log.events


async def test_long_output_truncates_characters(shell_session):
    session, _, _ = shell_session
    command = python_command("import sys; sys.stdout.write('a'*15000+'b'*123+'c'*15000)")
    result = await run_shell_command(session, command)
    assert result.truncated
    assert result.output == "a" * 15000 + "\n… [123 characters truncated] …\n" + "c" * 15000
    assert result.output in session.agent.messages[-1].content


async def test_message_persists_and_is_sent_in_next_request(shell_session):
    session, log, workspace = shell_session
    command = python_command("print('shell evidence')")
    result = await run_shell_command(session, command)
    expected = f"$ {command}\n{result.output}\n(exit code 0)"
    event = log.events[-1]
    assert event["type"] == "user/message" and event["surfaceOp"] == "append"
    assert event["data"]["role"] == "user" and event["data"]["content"] == expected
    path_root = log.path.parent.parent
    log.close()

    class Model:
        model = "offline-shell-test"
        context_window = 200_000
        max_output_tokens = 8_000
        capabilities = {"image_input": True}
        received = None

        @staticmethod
        def estimate_text_tokens(text):
            return (len(text) + 3) // 4

        async def generate_stream(self, messages, **kwargs):
            self.received = list(messages)
            yield StreamEvent(type="text", delta="done")
            yield StreamEvent(type="finish", finish_reason="stop")

    model = Model()
    with closing(SessionLog.open(path_root, session_id="shell-test", cwd=workspace)) as reopened:
        assert [m.content for m in reopened.replay().messages] == [expected]
        agent = Agent(model, "Test agent", [], workspace_dir=str(workspace), session_log=reopened,
                      session_projection=reopened.replay(), enable_builtin_tools=False)
        resumed = AgentSession(agent)
        try:
            await resumed.add_user_input("Continue")
            events = [event async for event in resumed.run_events()]
            assert not [event for event in events if isinstance(event, ErrorEvent)]
            assert [event.stop_reason for event in events if isinstance(event, DoneEvent)] == [StopReason.END_TURN]
            assert any(message.role == "user" and message.content == expected for message in model.received)
        finally:
            await resumed.aclose()


@pytest.mark.parametrize("active", ["turn_active", "run_handle"])
async def test_running_turn_is_rejected(shell_session, monkeypatch, active):
    session, log, _ = shell_session
    if active == "turn_active":
        session.turn_active = True
    else:
        monkeypatch.setattr(type(session.run_handle), "is_active", property(lambda self: True))
    with pytest.raises(RuntimeError, match="^A turn is running; wait for it to finish before running a shell command\\.$"):
        await run_shell_command(session, python_command("print('not run')"))
    assert not log.events

