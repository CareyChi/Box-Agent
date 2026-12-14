"""Local clipboard actions and terminal capability reports."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import tempfile
from typing import Any


_CLIPBOARD_TIMEOUT = 5.0
_CLIPBOARD_CLEANUP_TIMEOUT = 2.0
_TERMINAL_SEQUENCE = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c|$)"
    r"|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])[^\x1b\x9c]*(?:\x1b\\|\x9c|$)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*(?:[@-~]|$)"
    r"|\x1b[ -/]*[@-~]"
)
_CONTROL_CHARACTER = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]|\r(?!\n)")


def strip_terminal_controls(text: str) -> str:
    """Remove terminal commands from untrusted text before adding our own styling."""
    return _CONTROL_CHARACTER.sub("", _TERMINAL_SEQUENCE.sub("", text))


def _plain_text(content: str | list[dict[str, Any]]) -> str:
    from .llm.think_tag_splitter import split_inline_think

    text = content if isinstance(content, str) else "\n".join(
        block["text"] for block in content
        if block.get("type") == "text" and isinstance(block.get("text"), str)
    )
    text, _ = split_inline_think(text)
    return strip_terminal_controls(text)


async def _last_response(session: Any) -> str:
    agent = session.agent
    log = getattr(agent, "session_log", None)
    if log is not None:
        from .session_log import run_session_write

        history = await run_session_write(log, log.history_messages)
        messages = [message for _, message, _ in history]
    else:
        messages = agent.messages
    for message in reversed(messages):
        if (message.role != "assistant" or message.source == "runtime"
                or message.runtime_kind is not None or message.compaction_node is not None):
            continue
        text = _plain_text(message.content)
        if text.strip():
            return text
    raise ValueError("No visible assistant response is available to copy.")


@dataclass(frozen=True)
class _ClipboardCommand:
    name: str
    arguments: tuple[str, ...]
    encoding: str = "utf-8"


def _clipboard_command(
    platform: str, environment: Mapping[str, str],
) -> _ClipboardCommand:
    if platform == "win32":
        candidates = [("clip.exe", (), "utf-16-le")]
    elif platform == "darwin":
        candidates = [("pbcopy", (), "utf-8")]
    else:
        candidates = []
        if environment.get("WAYLAND_DISPLAY"):
            candidates.append(("wl-copy", ("--type", "text/plain;charset=utf-8"), "utf-8"))
        if environment.get("DISPLAY"):
            candidates.extend([
                ("xclip", ("-selection", "clipboard", "-in"), "utf-8"),
                ("xsel", ("--clipboard", "--input"), "utf-8"),
            ])
        if environment.get("WSL_INTEROP") or environment.get("WSL_DISTRO_NAME"):
            candidates.append(("clip.exe", (), "utf-16-le"))
    for name, arguments, encoding in candidates:
        executable = shutil.which(name)
        if executable is not None:
            return _ClipboardCommand(name, (executable, *arguments), encoding)
    raise RuntimeError("No system clipboard provider is available for this terminal session.")


async def _stop_clipboard_process(process: asyncio.subprocess.Process) -> None:
    deadline = asyncio.get_running_loop().time() + _CLIPBOARD_CLEANUP_TIMEOUT
    # Drop buffered input even when an inherited read handle outlives the parent.
    if process.stdin is not None and (
        not process.stdin.is_closing() or process.stdin.transport.get_write_buffer_size()
    ):
        process.stdin.transport.abort()
    job = getattr(process, "_box_agent_windows_job", None)
    try:
        if job is not None:
            await job.terminate(timeout=_CLIPBOARD_CLEANUP_TIMEOUT)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if process.returncode is None:
            await asyncio.wait_for(
                process.wait(), timeout=max(0.0, deadline - asyncio.get_running_loop().time()),
            )
    finally:
        if job is not None:
            job.close()


async def _cleanup_clipboard_process(process: asyncio.subprocess.Process) -> None:
    cleanup = asyncio.create_task(_stop_clipboard_process(process))
    try:
        await asyncio.shield(cleanup)
    except asyncio.CancelledError:
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                pass
        cleanup.result()
        raise


async def _start_clipboard_process(
    command: _ClipboardCommand, environment: Mapping[str, str] | None,
) -> asyncio.subprocess.Process:
    options = {
        "stdin": asyncio.subprocess.PIPE, "stdout": asyncio.subprocess.DEVNULL,
        "stderr": asyncio.subprocess.DEVNULL, "env": environment,
    }
    if sys.platform == "win32":
        from .tools.bash_windows_job import create_owned_windows_subprocess

        launch = asyncio.create_task(create_owned_windows_subprocess(*command.arguments, **options))
    else:
        launch = asyncio.create_task(asyncio.create_subprocess_exec(
            *command.arguments, start_new_session=True, **options,
        ))
    try:
        return await asyncio.shield(launch)
    except asyncio.CancelledError:
        while not launch.done():
            try:
                await asyncio.shield(launch)
            except asyncio.CancelledError:
                pass
        await _cleanup_clipboard_process(launch.result())
        raise


async def copy_last_response(session: Any) -> dict[str, Any]:
    """Copy the latest visible answer without placing its text in command arguments."""
    return await copy_text(await _last_response(session))


def _save_response(text: str) -> Path:
    """在私有目录原子替换副本，既不跟随已有文件链接，也不转换原文换行。"""

    from .log_files import make_private_log_dir

    folder = Path(tempfile.gettempdir()) / "box-agent"
    make_private_log_dir(folder)
    path = folder / "response.md"
    output = tempfile.NamedTemporaryFile(dir=folder, delete=False)
    temporary = Path(output.name)
    try:
        with output:
            output.write(text.encode("utf-8"))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


async def copy_response_for_terminal(session: Any) -> dict[str, Any]:
    """交互终端复制成功后，用同一份可见正文写出 Markdown 副本。"""

    text = await _last_response(session)
    result = await copy_text(text)
    try:
        path = str(await asyncio.to_thread(_save_response, text))
    except (OSError, UnicodeError):
        # 剪贴板已写入，副本失败不应把整个命令报告成失败。
        path = None
    return {**result, "lines": len(text.splitlines()), "path": path}


async def copy_text(text: str) -> dict[str, Any]:
    """复制给定的纯文本；剪贴板子进程只经标准输入接收正文。"""
    command = _clipboard_command(sys.platform, os.environ)
    payload = text.encode(command.encoding)
    if command.encoding == "utf-16-le":
        payload = b"\xff\xfe" + payload
    process_environment = {**os.environ, "LC_ALL": "en_US.UTF-8"} if command.name == "pbcopy" else None
    try:
        process = await _start_clipboard_process(command, process_environment)
    except OSError as error:
        raise RuntimeError(f"Could not start clipboard provider {command.name}: {error}") from error
    succeeded = False
    try:
        await asyncio.wait_for(process.communicate(payload), timeout=_CLIPBOARD_TIMEOUT)
        if process.returncode != 0:
            raise RuntimeError(f"Clipboard provider {command.name} exited with status {process.returncode}.")
        job = getattr(process, "_box_agent_windows_job", None)
        if job is not None:
            job.release()
        succeeded = True
    except asyncio.TimeoutError as error:
        raise RuntimeError(
            f"Clipboard provider {command.name} timed out after {_CLIPBOARD_TIMEOUT:g} seconds."
        ) from error
    except OSError as error:
        raise RuntimeError(f"Clipboard provider {command.name} failed: {error}") from error
    finally:
        if not succeeded:
            await _cleanup_clipboard_process(process)
    return {"copied": True, "characters": len(text)}


def terminal_setup_report(
    *, environment: Mapping[str, str] | None = None, platform: str | None = None,
    input_mode: str = "modern",
) -> dict[str, Any]:
    """Report known application bindings without changing the terminal emulator."""
    if input_mode not in ("modern", "legacy"):
        raise ValueError("input_mode must be 'modern' or 'legacy'.")
    environment = os.environ if environment is None else environment
    platform = sys.platform if platform is None else platform
    program = environment.get("TERM_PROGRAM", "")
    known_programs = {
        "apple_terminal": "Apple Terminal", "iterm.app": "iTerm2", "vscode": "Visual Studio Code",
        "wezterm": "WezTerm", "ghostty": "Ghostty", "kitty": "kitty", "alacritty": "Alacritty",
    }
    terminal = known_programs.get(program.lower())
    source = "TERM_PROGRAM"
    if not program:
        for variable, name in (
            ("WT_SESSION", "Windows Terminal"), ("KITTY_WINDOW_ID", "kitty"),
            ("WEZTERM_PANE", "WezTerm"),
        ):
            if environment.get(variable):
                terminal, source = name, variable
                break
        if terminal is None and environment.get("TERM") == "xterm-kitty":
            terminal, source = "kitty", "TERM"
    supported = terminal is not None
    if supported:
        reason = f"{terminal} was identified by {source}. The current Shift+Enter host binding is unknown."
    elif program:
        reason = f"TERM_PROGRAM identifies {program!r}, whose terminal capabilities are unknown."
    else:
        reason = f"The terminal emulator and its host key bindings are unknown on {platform}."
        if environment.get("TERM"):
            reason += f" TERM={environment['TERM']!r} describes a terminal type, not the emulator."
    return {
        "terminal": terminal or "unknown", "supported": supported, "changed": False,
        "bindings": [
            {"keys": keys, "action": "newline", "availability": "bound_in_application"}
            for keys in (("\\ + Enter", "Ctrl+J", "Alt+Enter") if input_mode == "modern" else ("Ctrl+J",))
        ] + [{"keys": "Shift+Enter", "action": "newline", "availability": "host_binding_unknown"}],
        "reason": reason + " No terminal settings were changed.",
    }
