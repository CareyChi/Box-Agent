import asyncio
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


def test_control_sequences_are_removed_without_changing_hyperlink_text_or_line_endings():
    assert utilities._plain_text(
        "\x1b]8;;https://example.test\x1b\\链接\x1b]8;;\x1b\\\r\n"
        "\x1bPprivate\x1b\\\x9b31m正文\x9b0m\x9d52;c;private\x9c\x07"
    ) == "链接\r\n正文"
