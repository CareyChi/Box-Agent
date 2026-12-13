import asyncio
import ctypes
import os
import signal
import sys
from types import SimpleNamespace

import pytest

from box_agent.schema import Message
from box_agent import terminal_utilities as utilities


def session_with(*messages, log=None):
    return SimpleNamespace(agent=SimpleNamespace(messages=list(messages), session_log=log))


def fixture_command(monkeypatch, code, *arguments, encoding="utf-8", name="fixture"):
    command = utilities._ClipboardCommand(name, (sys.executable, "-c", code, *arguments), encoding)
    monkeypatch.setattr(utilities, "_clipboard_command", lambda *_: command)
    return command


@pytest.mark.parametrize(("platform", "environment", "installed", "expected", "encoding"), [
    ("win32", {}, {"clip.exe"}, ("clip.exe",), "utf-16-le"),
    ("darwin", {}, {"pbcopy"}, ("pbcopy",), "utf-8"),
    ("linux", {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, {"wl-copy", "xclip"},
     ("wl-copy", "--type", "text/plain;charset=utf-8"), "utf-8"),
    ("linux", {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, {"xclip"},
     ("xclip", "-selection", "clipboard", "-in"), "utf-8"),
    ("linux", {"DISPLAY": ":0"}, {"xsel"}, ("xsel", "--clipboard", "--input"), "utf-8"),
    ("linux", {"WSL_DISTRO_NAME": "Ubuntu"}, {"clip.exe"}, ("clip.exe",), "utf-16-le"),
    ("freebsd", {"DISPLAY": ":0"}, {"xclip"}, ("xclip", "-selection", "clipboard", "-in"), "utf-8"),
])
def test_clipboard_provider_selection(monkeypatch, platform, environment, installed, expected, encoding):
    monkeypatch.setattr(utilities.shutil, "which", lambda name: f"/installed/{name}" if name in installed else None)
    command = utilities._clipboard_command(platform, environment)
    assert command.arguments == (f"/installed/{expected[0]}", *expected[1:])
    assert command.encoding == encoding


@pytest.mark.parametrize(("platform", "environment"), [
    ("win32", {}), ("darwin", {}), ("linux", {}), ("linux", {"WAYLAND_DISPLAY": "wayland-0"}),
])
def test_missing_provider_is_explicit(monkeypatch, platform, environment):
    monkeypatch.setattr(utilities.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="No system clipboard provider"):
        utilities._clipboard_command(platform, environment)


def test_headless_linux_does_not_use_installed_x11_or_wayland_tools(monkeypatch):
    monkeypatch.setattr(utilities.shutil, "which", lambda name: f"/installed/{name}")
    with pytest.raises(RuntimeError, match="No system clipboard provider"):
        utilities._clipboard_command("linux", {})


@pytest.mark.asyncio
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le"])
async def test_copy_uses_stdin_and_preserves_visible_unicode_and_multiline(monkeypatch, tmp_path, encoding):
    destination = tmp_path / "clipboard"
    fixture_command(monkeypatch, "import pathlib, sys; pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())",
                    str(destination), encoding=encoding)
    text = "  第一行 😀\r\n第二行\t中文\n$(literal) `literal`  "
    decorated = "<think>private</think>\x1b[31m" + text + "\x1b[0m\x1b]52;c;private\x07\x00"
    session = session_with(
        Message(role="assistant", content="earlier"),
        Message(role="assistant", content=decorated, thinking="hidden reasoning"),
        Message(role="tool", content="tool output"),
        Message(role="assistant", content="", thinking="last thinking only"),
        Message(role="assistant", content="runtime status", source="runtime", runtime_kind="local_reply"),
    )
    result = await utilities.copy_last_response(session)
    expected = text.encode(encoding)
    if encoding == "utf-16-le":
        expected = b"\xff\xfe" + expected
    assert destination.read_bytes() == expected
    assert result == {"copied": True, "characters": len(text)}


@pytest.mark.asyncio
async def test_pbcopy_receives_utf8_locale_without_modifying_host(monkeypatch, tmp_path):
    monkeypatch.setenv("LC_ALL", "C")
    destination = tmp_path / "clipboard"
    fixture_command(monkeypatch,
                    "import os, pathlib, sys; assert os.environ['LC_ALL'] == 'en_US.UTF-8'; "
                    "pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())",
                    str(destination), name="pbcopy")
    assert await utilities.copy_last_response(session_with(Message(role="assistant", content="中文"))) == {
        "copied": True, "characters": 2,
    }
    assert destination.read_bytes() == "中文".encode("utf-8")
    assert utilities.os.environ["LC_ALL"] == "C"


@pytest.mark.asyncio
async def test_copy_uses_original_active_history_after_compaction(monkeypatch, tmp_path):
    from box_agent.session_log import SessionLog, run_session_write

    destination = tmp_path / "clipboard"
    fixture_command(monkeypatch, "import pathlib, sys; pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())",
                    str(destination))
    log = SessionLog.create(tmp_path / "session", session_id="copy-history", cwd=str(tmp_path))
    try:
        await run_session_write(log, log.append_unlogged_messages, [
            Message(role="user", content="a question"), Message(role="assistant", content="original answer"),
        ], turn=1, step=1)
        session = session_with(Message(role="assistant", content="context summary", compaction_node="summary_head"), log=log)
        assert await utilities.copy_last_response(session) == {"copied": True, "characters": 15}
        assert destination.read_text() == "original answer"
    finally:
        log.close()


@pytest.mark.asyncio
async def test_text_blocks_exclude_thinking_tool_and_image_blocks(monkeypatch, tmp_path):
    destination = tmp_path / "clipboard"
    fixture_command(monkeypatch, "import pathlib, sys; pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())",
                    str(destination))
    session = session_with(Message(role="assistant", content=[
        {"type": "thinking", "text": "private"}, {"type": "text", "text": "甲"},
        {"type": "tool_result", "text": "tool output"}, {"type": "image", "text": "image payload"},
        {"type": "text", "text": "乙"},
    ]))
    assert await utilities.copy_last_response(session) == {"copied": True, "characters": 3}
    assert destination.read_text(encoding="utf-8") == "甲\n乙"


@pytest.mark.asyncio
@pytest.mark.parametrize("messages", [
    [], [Message(role="user", content="user text")],
    [Message(role="assistant", content="<think>only reasoning</think>\x1b[0m\x07")],
    [Message(role="assistant", content=" \n\t")],
])
async def test_no_visible_response_does_not_start_a_provider(monkeypatch, messages):
    def unexpected(*_):
        pytest.fail("Provider selection must follow visible response validation")
    monkeypatch.setattr(utilities, "_clipboard_command", unexpected)
    with pytest.raises(ValueError, match="No visible assistant response"):
        await utilities.copy_last_response(session_with(*messages))


@pytest.mark.asyncio
async def test_copy_propagates_provider_unavailability(monkeypatch):
    monkeypatch.setattr(utilities.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="No system clipboard provider"):
        await utilities.copy_last_response(session_with(Message(role="assistant", content="answer")))


@pytest.mark.asyncio
async def test_provider_nonzero_never_reports_success(monkeypatch):
    fixture_command(monkeypatch, "import sys; sys.stdin.buffer.read(); sys.exit(3)")
    with pytest.raises(RuntimeError, match="exited with status 3"):
        await utilities.copy_last_response(session_with(Message(role="assistant", content="answer")))


@pytest.mark.asyncio
async def test_provider_launch_error_is_explicit(monkeypatch, tmp_path):
    command = utilities._ClipboardCommand("missing", (str(tmp_path / "missing-provider"),))
    monkeypatch.setattr(utilities, "_clipboard_command", lambda *_: command)
    with pytest.raises(RuntimeError, match="Could not start clipboard provider missing"):
        await utilities.copy_last_response(session_with(Message(role="assistant", content="answer")))


async def capture_process(monkeypatch):
    created = asyncio.Future()
    original = asyncio.create_subprocess_exec

    async def create(*args, **kwargs):
        process = await original(*args, **kwargs)
        created.set_result(process)
        return process

    monkeypatch.setattr(utilities.asyncio, "create_subprocess_exec", create)
    return created


@pytest.mark.asyncio
async def test_timeout_kills_and_reaps_provider(monkeypatch):
    fixture_command(monkeypatch, "import sys, time; sys.stdin.buffer.read(); time.sleep(30)")
    monkeypatch.setattr(utilities, "_CLIPBOARD_TIMEOUT", 0.05)
    created = await capture_process(monkeypatch)
    with pytest.raises(RuntimeError, match="timed out"):
        await utilities.copy_last_response(session_with(Message(role="assistant", content="answer")))
    assert created.result().returncode is not None


@pytest.mark.asyncio
async def test_cancellation_kills_and_reaps_provider(monkeypatch):
    fixture_command(monkeypatch, "import sys, time; sys.stdin.buffer.read(); time.sleep(30)")
    created = await capture_process(monkeypatch)
    operation = asyncio.create_task(utilities.copy_last_response(session_with(Message(role="assistant", content="answer"))))
    process = await asyncio.wait_for(created, 2)
    operation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await operation
    assert process.returncode is not None


_CLIPBOARD_CHILD = """import os, pathlib, sys, time
root = pathlib.Path(sys.argv[1])
(root / 'child.pid').write_text(str(os.getpid()), encoding='ascii')
deadline = time.monotonic() + 15
while not (root / 'request').exists() and time.monotonic() < deadline:
    time.sleep(0.01)
if (root / 'request').exists():
    (root / 'served').write_bytes((root / 'payload').read_bytes())
"""
_CLIPBOARD_PROVIDER = """import pathlib, subprocess, sys, time
root, mode, child_code = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
if mode == 'backpressure':
    (root / 'payload').write_bytes(b'blocked')
else:
    (root / 'payload').write_bytes(sys.stdin.buffer.read())
subprocess.Popen([sys.executable, '-c', child_code, str(root)],
                 stdin=None if mode == 'backpressure' else subprocess.DEVNULL,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
while not (root / 'child.pid').exists():
    time.sleep(0.01)
(root / 'ready').touch()
if mode == 'nonzero':
    sys.exit(7)
if mode == 'success':
    sys.exit(0)
time.sleep(30)
"""


async def wait_for_file(path, timeout=5.0):
    async def wait():
        while not path.exists():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), timeout)


@pytest.fixture
async def clipboard_descendants():
    children = []
    if sys.platform == "linux":
        api = ctypes.CDLL(None, use_errno=True)
        previous = ctypes.c_int()
        assert api.prctl(37, ctypes.byref(previous), 0, 0, 0) == 0
        assert api.prctl(36, 1, 0, 0, 0) == 0
    try:
        yield children
    finally:
        if sys.platform == "linux":
            try:
                for pid in children:
                    try:
                        reaped, _ = os.waitpid(pid, os.WNOHANG)
                    except ChildProcessError:
                        continue
                    if not reaped:
                        os.kill(pid, signal.SIGKILL)
                        deadline = asyncio.get_running_loop().time() + 2
                        while not os.waitpid(pid, os.WNOHANG)[0]:
                            assert asyncio.get_running_loop().time() < deadline
                            await asyncio.sleep(0.01)
            finally:
                assert api.prctl(36, previous.value, 0, 0, 0) == 0


@pytest.mark.parametrize("mode", [
    "timeout", "nonzero", "cancel", "repeat_cancel", "backpressure", "io_error",
    pytest.param("release_error", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows Job release")),
])
async def test_failed_copy_reclaims_owned_descendants_without_late_writes(
    monkeypatch, tmp_path, clipboard_descendants, mode,
):
    sibling = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "import time; time.sleep(30)",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    provider_mode = "success" if mode == "release_error" else mode
    fixture_command(monkeypatch, _CLIPBOARD_PROVIDER, str(tmp_path), provider_mode, _CLIPBOARD_CHILD)
    timeout = 3.0 if sys.platform == "win32" else 0.8
    monkeypatch.setattr(utilities, "_CLIPBOARD_TIMEOUT", timeout)
    created = await capture_process(monkeypatch)
    if mode == "io_error":
        communicate = asyncio.subprocess.Process.communicate

        async def failed_communication(process, payload):
            pending = asyncio.create_task(communicate(process, payload))
            try:
                await wait_for_file(tmp_path / "ready")
                raise OSError("fixture input failure")
            finally:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        monkeypatch.setattr(asyncio.subprocess.Process, "communicate", failed_communication)
    elif mode == "release_error":
        from box_agent.tools.bash_windows_job import WindowsCommandJob

        release_job = WindowsCommandJob.release

        def fail_release(job):
            original = job.api.SetInformationJobObject
            job.api.SetInformationJobObject = lambda *_: False
            try:
                ctypes.set_last_error(5)
                release_job(job)
            finally:
                job.api.SetInformationJobObject = original
        monkeypatch.setattr(WindowsCommandJob, "release", fail_release)
    entered, release = asyncio.Event(), asyncio.Event()
    stop = utilities._stop_clipboard_process
    if mode == "repeat_cancel":
        async def delayed_cleanup(process):
            entered.set()
            await release.wait()
            await stop(process)
        monkeypatch.setattr(utilities, "_stop_clipboard_process", delayed_cleanup)
    text = "x" * 2_000_000 if mode == "backpressure" else "第一行\n第二行"
    started = asyncio.get_running_loop().time()
    operation = asyncio.create_task(utilities.copy_last_response(
        session_with(Message(role="assistant", content=text)),
    ))
    try:
        await wait_for_file(tmp_path / "ready")
        clipboard_descendants.append(int((tmp_path / "child.pid").read_text(encoding="ascii")))
        if mode in {"cancel", "repeat_cancel"}:
            operation.cancel()
            if mode == "repeat_cancel":
                await asyncio.wait_for(entered.wait(), timeout=2)
                for _ in range(3):
                    operation.cancel()
                    await asyncio.sleep(0)
                release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(operation, timeout=3)
        else:
            reason = {"nonzero": "status 7", "io_error": "fixture input failure",
                      "release_error": "SetInformationJobObject release"}.get(mode, "timed out")
            with pytest.raises(RuntimeError, match=reason):
                await asyncio.wait_for(operation, timeout=timeout + 3)
        assert created.result().returncode is not None
        assert asyncio.get_running_loop().time() - started < timeout + 2
        (tmp_path / "request").touch()
        await asyncio.sleep(0.2)
        assert not (tmp_path / "served").exists(), "Failed copy served its payload after returning"
        assert sibling.returncode is None, "A separate process must not belong to the copy operation"
    finally:
        release.set()
        if not operation.done():
            operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)
        try:
            if created.done():
                await stop(created.result())
        finally:
            (tmp_path / "request").touch()
            sibling.kill()
            await asyncio.wait_for(sibling.wait(), timeout=2)


async def test_successful_copy_hands_off_service_child(monkeypatch, tmp_path, clipboard_descendants):
    fixture_command(monkeypatch, _CLIPBOARD_PROVIDER, str(tmp_path), "success", _CLIPBOARD_CHILD)
    created = await capture_process(monkeypatch)
    text = "服务仍可读取\nselection"
    operation = asyncio.create_task(utilities.copy_last_response(
        session_with(Message(role="assistant", content=text)),
    ))
    try:
        await wait_for_file(tmp_path / "ready")
        clipboard_descendants.append(int((tmp_path / "child.pid").read_text(encoding="ascii")))
        assert await asyncio.wait_for(operation, 5) == {"copied": True, "characters": len(text)}
        assert created.result().returncode == 0
        if sys.platform == "win32":
            assert created.result()._box_agent_windows_job.handle is None
        (tmp_path / "request").touch()
        await wait_for_file(tmp_path / "served")
        assert (tmp_path / "served").read_bytes() == text.encode("utf-8")
    finally:
        (tmp_path / "request").touch()
        if not operation.done():
            operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)
        if created.done():
            await utilities._stop_clipboard_process(created.result())


@pytest.mark.parametrize("cancel_count", [1, 3])
async def test_copy_cancel_during_spawn_keeps_the_owned_handle(monkeypatch, tmp_path, cancel_count):
    marker = tmp_path / "late"
    fixture_command(monkeypatch,
                    "import pathlib, sys, time; time.sleep(1); pathlib.Path(sys.argv[1]).touch()",
                    str(marker))
    original = asyncio.create_subprocess_exec
    ready, release = asyncio.Event(), asyncio.Event()
    processes = []

    async def delayed_spawn(*args, **kwargs):
        process = await original(*args, **kwargs)
        processes.append(process)
        ready.set()
        await release.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed_spawn)
    operation = asyncio.create_task(utilities.copy_last_response(
        session_with(Message(role="assistant", content="cancelled")),
    ))
    try:
        await asyncio.wait_for(ready.wait(), timeout=5)
        for _ in range(cancel_count):
            operation.cancel()
            await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(operation, timeout=3)
        assert processes[0].returncode is not None
        assert not marker.exists()
    finally:
        release.set()
        if not operation.done():
            operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)
        for process in processes:
            await utilities._stop_clipboard_process(process)


@pytest.mark.parametrize(("environment", "terminal"), [
    ({"TERM_PROGRAM": "iTerm.app"}, "iTerm2"), ({"TERM_PROGRAM": "Apple_Terminal"}, "Apple Terminal"),
    ({"TERM_PROGRAM": "vscode"}, "Visual Studio Code"), ({"TERM_PROGRAM": "WezTerm"}, "WezTerm"),
    ({"WT_SESSION": "session"}, "Windows Terminal"), ({"KITTY_WINDOW_ID": "1"}, "kitty"),
    ({"TERM": "xterm-kitty"}, "kitty"),
])
def test_terminal_report_identifies_known_environment_without_claiming_setup(environment, terminal):
    before = dict(environment)
    report = utilities.terminal_setup_report(environment=environment, platform="fixture")
    assert report["terminal"] == terminal and report["supported"] is True
    assert report["changed"] is False and environment == before
    assert {item["keys"] for item in report["bindings"]} == {"\\ + Enter", "Ctrl+J", "Alt+Enter", "Shift+Enter"}
    assert report["bindings"][-1]["availability"] == "host_binding_unknown"
    assert "unknown" in report["reason"] and "No terminal settings were changed" in report["reason"]


@pytest.mark.parametrize("environment", [{}, {"TERM": "xterm-256color"}, {"TERM_PROGRAM": "unrecognized"}])
def test_unknown_terminal_information_remains_unknown(environment):
    report = utilities.terminal_setup_report(environment=environment, platform="win32")
    assert report["terminal"] == "unknown" and report["supported"] is False and report["changed"] is False
    assert "unknown" in report["reason"]


@pytest.mark.parametrize(("input_mode", "application_keys"), [
    ("modern", {"\\ + Enter", "Ctrl+J", "Alt+Enter"}), ("legacy", {"Ctrl+J"}),
])
def test_terminal_report_uses_the_active_input_adapter(input_mode, application_keys):
    report = utilities.terminal_setup_report(environment={}, input_mode=input_mode)
    assert {
        binding["keys"] for binding in report["bindings"]
        if binding["action"] == "newline" and binding["availability"] == "bound_in_application"
    } == application_keys
    assert report["bindings"][-1] == {
        "keys": "Shift+Enter", "action": "newline", "availability": "host_binding_unknown",
    }
    assert report["changed"] is False


@pytest.mark.parametrize("input_mode", ["", "unknown", "Modern", None])
def test_terminal_report_rejects_an_unknown_input_adapter(input_mode):
    with pytest.raises(ValueError, match="input_mode"):
        utilities.terminal_setup_report(environment={}, input_mode=input_mode)


def test_control_sequences_are_removed_without_changing_hyperlink_text_or_line_endings():
    assert utilities._plain_text(
        "\x1b]8;;https://example.test\x1b\\链接\x1b]8;;\x1b\\\r\n"
        "\x1bPprivate\x1b\\\x9b31m正文\x9b0m\x9d52;c;private\x9c\x07"
    ) == "链接\r\n正文"
