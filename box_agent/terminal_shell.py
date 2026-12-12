"""终端宿主的直接 shell 命令执行。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .session_control import append_shell_message
from .tools.bash_tool import run_foreground_command


@dataclass(frozen=True)
class ShellCommandResult:
    command: str
    exit_code: int | None
    output: str
    timed_out: bool
    truncated: bool


async def run_shell_command(
    session: Any, command: str, *, timeout: float = 120.0,
) -> ShellCommandResult:
    if session.turn_active or session.run_handle.is_active:
        raise RuntimeError(
            "A turn is running; wait for it to finish before running a shell command."
        )

    bash_tool = session.agent.tools.get("bash")
    exit_code, output, timed_out = await run_foreground_command(
        command, cwd=session.agent.workspace_dir, timeout=timeout,
        sandbox_venv_path=bash_tool.sandbox_venv_path if bash_tool else None,
        runtime_env=bash_tool.runtime_env if bash_tool else None,
    )
    truncated = len(output) > 30000
    if truncated:
        dropped = len(output) - 30000
        output = f"{output[:15000]}\n… [{dropped} characters truncated] …\n{output[-15000:]}"
    status = f"(timed out after {timeout:g}s)" if timed_out else f"(exit code {exit_code})"
    await append_shell_message(session, f"$ {command}\n{output}\n{status}")
    return ShellCommandResult(command, exit_code, output, timed_out, truncated)
