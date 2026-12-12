"""Local clipboard actions and terminal capability reports."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
import os
import re
import shutil
import sys
from typing import Any


_CLIPBOARD_TIMEOUT = 5.0
_TERMINAL_SEQUENCE = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c|$)"
    r"|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])[^\x1b\x9c]*(?:\x1b\\|\x9c|$)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*(?:[@-~]|$)"
    r"|\x1b[ -/]*[@-~]"
)
_CONTROL_CHARACTER = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]|\r(?!\n)")


def _plain_text(content: str | list[dict[str, Any]]) -> str:
    from .llm.think_tag_splitter import split_inline_think

    text = content if isinstance(content, str) else "\n".join(
        block["text"] for block in content
        if block.get("type") == "text" and isinstance(block.get("text"), str)
    )
    text, _ = split_inline_think(text)
    return _CONTROL_CHARACTER.sub("", _TERMINAL_SEQUENCE.sub("", text))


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
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await process.wait()


async def copy_last_response(session: Any) -> dict[str, Any]:
    """Copy the latest visible answer without placing its text in command arguments."""
    text = await _last_response(session)
    command = _clipboard_command(sys.platform, os.environ)
    payload = text.encode(command.encoding)
    if command.encoding == "utf-16-le":
        payload = b"\xff\xfe" + payload
    process_environment = {**os.environ, "LC_ALL": "en_US.UTF-8"} if command.name == "pbcopy" else None
    try:
        process = await asyncio.create_subprocess_exec(
            *command.arguments, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            env=process_environment,
        )
    except OSError as error:
        raise RuntimeError(f"Could not start clipboard provider {command.name}: {error}") from error
    try:
        await asyncio.wait_for(process.communicate(payload), timeout=_CLIPBOARD_TIMEOUT)
    except asyncio.CancelledError:
        await _stop_clipboard_process(process)
        raise
    except asyncio.TimeoutError as error:
        await _stop_clipboard_process(process)
        raise RuntimeError(
            f"Clipboard provider {command.name} timed out after {_CLIPBOARD_TIMEOUT:g} seconds."
        ) from error
    except OSError as error:
        await _stop_clipboard_process(process)
        raise RuntimeError(f"Clipboard provider {command.name} failed: {error}") from error
    if process.returncode != 0:
        raise RuntimeError(f"Clipboard provider {command.name} exited with status {process.returncode}.")
    return {"copied": True, "characters": len(text)}


def terminal_setup_report(
    *, environment: Mapping[str, str] | None = None, platform: str | None = None,
) -> dict[str, Any]:
    """Report known application bindings without changing the terminal emulator."""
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
            for keys in ("\\ + Enter", "Ctrl+J", "Alt+Enter")
        ] + [{"keys": "Shift+Enter", "action": "newline", "availability": "host_binding_unknown"}],
        "reason": reason + " No terminal settings were changed.",
    }
