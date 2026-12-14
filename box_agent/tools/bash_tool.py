"""Shell command execution tool with background process management.

Supports both bash (Unix/Linux/macOS) and PowerShell (Windows).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import math
import ntpath
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import Field, model_validator

from ..config import ToolsConfig
from ..payload_privacy import redact_diagnostic_text
from .chat_references import bash_chat_mutation_error
from .base import Tool, ToolResult, current_tool_cancel_checker, current_tool_run_control, tool_cancellation_requested
from .process_cleanup import await_cleanup, start_cleanup
from .bash_windows_job import create_owned_windows_subprocess
from .argument_limits import MAX_BASH_COMMAND_CHARS
from .pptx_safety import (
    detect_pptx_image_status_command_bypass,
    detect_pptx_self_check_bypass,
)
from .runtime import bundled_win_bash, managed_python_shell_command
from .shell_inspection import inspect_shell_command
from .owned_file_cleanup import OwnedFileCleanup
from .model_tool_context import current_tool_turn_context
from .skill_scratch import (
    SKILL_SCRATCH_ENV,
    SessionSkillScratch,
    SkillScratchUnavailable,
    try_prepare_scratch,
)
from .safety import (
    backup_file,
    builtin_skill_command_write_error,
    detect_dangerous_command,
    detect_invalid_runtime_executable_syntax,
    detect_scope_escape,
    extract_rm_targets,
    is_safe_scratch_cleanup,
    trusted_runtime_executable_references,
)

if TYPE_CHECKING:
    from .permissions import PermissionEngine

log = logging.getLogger(__name__)

# Maximum stdout+stderr payload retained in a single bash tool result. Beyond
# this we keep the beginning and end and add a marker guiding the model to
# narrow the command. Motivated by a live incident where two `rg` full-tree
# searches returned 3.7M chars combined and the next LLM request exceeded its
# context limit. The marker itself is intentionally additional to this payload
# budget. This mirrors Hermes terminal's 50K, 40%-head/60%-tail policy.
MAX_BASH_OUTPUT_CHARS = 50_000
_BACKGROUND_READ_CHUNK_BYTES = 64 * 1024
_BACKGROUND_MEMORY_BYTES = 256 * 1024
_MAX_RETAINED_COMPLETED_SHELLS = 128
_DEFAULT_TOOLS_CONFIG = ToolsConfig()
BASH_LIFETIME_TURN = "turn"
BASH_LIFETIME_RUNTIME = "runtime"
_BASH_LIFETIMES = frozenset({BASH_LIFETIME_TURN, BASH_LIFETIME_RUNTIME})
_FOREGROUND_PROCESS_TREE_MEMORY_LIMIT_BYTES = 2 * 1024 * 1024 * 1024
_FOREGROUND_RESOURCE_POLL_SECONDS = 0.5
_PROCESS_CLEANUP_TIMEOUT = 5.0
_BACKGROUND_NO_PROGRESS_GUIDANCE = (
    "Three consecutive checks found no new bytes or process-state change. "
    "Wait before checking this bash_id again, or continue independent work. "
    "Every bash_output call still checks the real output and status. "
    "filter_str consumes unread lines, including nonmatching lines; changing it cannot recover old output. "
    "Use bash_kill only when you intend to stop the process."
)
_BACKGROUND_NO_PROGRESS_RECEIPT = (
    "No new output; the shell is still running. Wait before calling bash_output again."
)


def _truncate_bash_output(text: str, label: str, limit: int = MAX_BASH_OUTPUT_CHARS) -> tuple[str, int]:
    """Truncate bash output to ``limit`` payload chars using head 40% + tail 60%.

    Returns ``(truncated_text, dropped_chars)``. Empty / short-enough text is
    returned unchanged with ``dropped_chars == 0``.

    The middle marker embeds an actionable hint (use narrower patterns,
    ``head -N``, ``rg -m N``, ...) so the model sees the guidance in the
    same visual position where it would otherwise conclude "no more matches
    beyond here" mid-scroll.
    """
    if not text or len(text) <= limit:
        return text, 0
    head_n = limit * 2 // 5
    tail_n = limit - head_n
    dropped = len(text) - limit
    head, tail = text[:head_n], text[-tail_n:]
    marker = (
        f"\n\n...[{label} truncated: dropped {dropped:,} chars "
        f"(showing first {head_n:,} + last {tail_n:,} of {len(text):,}). "
        f"Tip: use narrower search patterns, `rg -m N`, or restrict the "
        f"search path; cap displayed lines with `head -N` on POSIX or "
        f"`Select-Object -First N` on PowerShell.]...\n\n"
    )
    return head + marker + tail, dropped


def _truncate_bash_streams(
    stdout: str,
    stderr: str,
    limit: int = MAX_BASH_OUTPUT_CHARS,
) -> tuple[str, str, int]:
    """Apply one shared payload budget to a command's stdout and stderr.

    Small outputs preserve the structured streams. Oversized output is first
    formatted exactly as the model would see it, then truncated as one unit so
    stdout and stderr cannot each consume a separate 50K allowance. The
    bounded combined representation is returned in ``stdout``; ``raw_output``
    metadata tells hosts that the original streams were combined.
    """
    combined = stdout
    if stderr:
        combined += f"\n[stderr]:\n{stderr}"
    if len(combined) <= limit:
        return stdout, stderr, 0
    truncated, dropped = _truncate_bash_output(combined, "combined stdout/stderr", limit)
    return truncated, "", dropped


def _format_bash_result_content(
    stdout: str,
    stderr: str,
    *,
    bash_id: str | None = None,
    lifetime: str | None = None,
    exit_code: int = 0,
) -> str:
    """Format Bash streams once for host display or shared persistence."""

    output = stdout
    if stderr:
        output += f"\n[stderr]:\n{stderr}"
    if bash_id:
        output += f"\n[bash_id]:\n{bash_id}"
    if lifetime:
        output += f"\n[lifetime]:\n{lifetime}"
        output += (
            "\n[will_survive_turn_end]:\n"
            f"{'true' if lifetime == BASH_LIFETIME_RUNTIME else 'false'}"
        )
    if exit_code:
        output += f"\n[exit_code]:\n{exit_code}"
    return output or "(no output)"


# Shells supporting the explicit pipeline failure contract.
_PIPEFAIL_SHELLS = frozenset({"bash", "zsh", "ksh"})


def _query_exit_outcome(command: str, exit_code: int, stderr: str) -> str | None:
    """Recognize exit 1 only when it belongs to one unambiguous query.

    Pipelines, wrappers and conditionals can fail for unrelated reasons. Keep
    their native failure status rather than guessing from the last command.
    """
    if exit_code != 1 or stderr:
        return None
    inspected = inspect_shell_command(command.strip(), posix=True)
    if (
        inspected.has_control_operators
        or inspected.substitutions
        or inspected.redirections
        or inspected.ambiguous_regions
        or len(inspected.invocations) != 1
    ):
        return None
    invocation = inspected.invocations[0]
    if invocation.prefix or invocation.indirect or invocation.dynamic_executable_sources:
        return None
    name = invocation.executable
    if name in {"grep", "rg"}:
        return "no_matches"
    if name == "diff":
        return "differences"
    return None


_LARK_CLI_RE = re.compile(
    r"(?:\blark-cli(?:\.(?:cmd|exe))?\b|\$BOX_AGENT_LARK_CLI\b|\$\{BOX_AGENT_LARK_CLI\}|%BOX_AGENT_LARK_CLI%)",
    re.IGNORECASE,
)
_LARK_USER_FLAG_RE = re.compile(r"--as(?:=|\s+)user\b", re.IGNORECASE)
_LARK_BOT_FLAG_RE = re.compile(r"--as(?:=|\s+)bot\b", re.IGNORECASE)
_LARK_BOT_ONLY_RE = re.compile(r"--(?:identity|auth)(?:=|\s+)bot-only\b", re.IGNORECASE)
_LARK_USER_DEFAULT_RE = re.compile(r"--identity(?:=|\s+)user-default\b", re.IGNORECASE)
_LARK_CONFIG_BIND_RE = re.compile(r"\bconfig\s+bind\b", re.IGNORECASE)
_LARK_STRICT_MODE_RE = re.compile(r"\bconfig\s+strict-mode\b", re.IGNORECASE)
_LARK_COMMAND_SEPARATOR_RE = re.compile(r"&&|\|\||[;\n|]")
_LARK_CLI_ENV_ASSIGNMENT_RE = re.compile(
    r"^(?:export\s+|set\s+)BOX_AGENT_LARK_CLI\s*=",
    re.IGNORECASE,
)
_DINGTALK_DWS_RE = re.compile(
    r"(?:\bdws(?:\.(?:cmd|exe))?\b|\$BOX_AGENT_DINGTALK_CLI\b|\$\{BOX_AGENT_DINGTALK_CLI\}|%BOX_AGENT_DINGTALK_CLI%)",
    re.IGNORECASE,
)
_DINGTALK_DWS_EXECUTABLE_NAMES = frozenset({"dws", "dws.exe", "dws.cmd"})
_DINGTALK_CONTROL_FLAGS = frozenset({
    "--profile",
    "--client-id",
    "--client-secret",
    "--client_id",
    "--client_secret",
})
_DINGTALK_CONTROL_ENV_ASSIGNMENT_RE = re.compile(
    r"^(?:DWS|DINGTALK)_(?:PROFILE|CLIENT_ID|CLIENT_SECRET)=",
    re.IGNORECASE,
)
_OBSIDIAN_COMMAND_SEPARATOR_RE = re.compile(r"&&|\|\||[;\n|]")
_OBSIDIAN_CLI_NAMES = frozenset({"obsidian", "obsidian.exe", "obsidian.cmd"})
_OBSIDIAN_WRITE_COMMANDS = frozenset({
    "create",
    "append",
    "prepend",
    "open",
    "daily",
    "daily:read",
    "daily:append",
    "daily:prepend",
    "delete",
    "move",
    "rename",
    "property:set",
})
_SAFETY_SCOPE = "safety"
_DANGEROUS_COMMAND_SCOPE = "dangerous_command"


def _is_shell_output_redirect_path(command: str, path: str) -> bool:
    """Return whether *path* is the target of a shell output redirect."""
    # A space in the extracted path may be written as a shell-escaped `\ `.
    escaped = re.escape(path).replace(r"\ ", r"(?: |\\ )")
    return (
        re.search(
            rf"(?:^|[\s;|&])\d*>{{1,2}}\s*['\"]?{escaped}"
            rf"(?:['\"]|(?=\s|;|\||&|$))",
            command,
        )
        is not None
    )


def _path_requires_write_permission(command: str, path: str, *, posix: bool = True) -> bool:
    """Classify one extracted path instead of upgrading the whole command.

    File-descriptor redirects such as ``2>&1`` have no filesystem target and
    therefore never turn a referenced script into a write. Mutating utilities
    remain conservative because their source/destination grammar varies by
    platform and flags.
    """
    from .permissions import prepare_shell_path_command, shell_mutates

    command, posix = prepare_shell_path_command(command, posix=posix)
    inspection = inspect_shell_command(command, posix=posix)
    return any(map(shell_mutates, inspection.invocations)) or _is_shell_output_redirect_path(command, path)


def _resolve_login_shell() -> str:
    """Resolve Bash regardless of the user's interactive shell.

    The tool and bundled Skills advertise Bash syntax. In particular, zsh's
    equals expansion and glob rules must not change that execution contract.
    The inherited environment still supplies the user's prepared PATH.
    """
    shell = os.environ.get("SHELL", "")
    candidates = (shell, "/bin/bash", "/usr/bin/bash", shutil.which("bash") or "")
    for candidate in candidates:
        if candidate and os.path.basename(candidate) == "bash" and os.access(candidate, os.X_OK):
            return candidate
    raise RuntimeError("BASH_NOT_FOUND: the bash tool requires Bash on Unix")


def _detect_lark_user_mode_violation(command: str) -> str | None:
    """Reject lark-cli calls that can switch away from user identity.

    officev3 treats Feishu as a user-authorized integration.  The agent may
    receive bundled ``lark-cli`` through PATH, but it must not mutate the
    user's global CLI workspace into bot-only/strict bot mode.
    """
    for raw_part in _LARK_COMMAND_SEPARATOR_RE.split(command):
        part = raw_part.strip()
        if _LARK_CLI_ENV_ASSIGNMENT_RE.match(part):
            continue
        cli_match = _LARK_CLI_RE.search(part)
        if not cli_match:
            continue
        lowered = part.lower()
        cli_args = part[cli_match.end() :].lstrip()
        # A quoted absolute executable path leaves its closing quote immediately
        # after the regex match, for example `"C:\\...\\lark-cli.cmd" auth login`.
        # Normalize only that boundary so setup/OAuth commands are classified by
        # their real first argument on Windows as well as POSIX hosts.
        cli_args = cli_args.lstrip("'\"").lstrip()

        if _LARK_BOT_FLAG_RE.search(part):
            return "lark-cli bot identity is disabled in officev3 local-agent sessions; use `--as user`."
        if _LARK_BOT_ONLY_RE.search(part):
            return "lark-cli bot-only binding is disabled; officev3 requires user identity."
        if _LARK_STRICT_MODE_RE.search(part):
            return "lark-cli strict-mode changes are disabled; the product owns Feishu identity policy."
        if _LARK_CONFIG_BIND_RE.search(part) and not _LARK_USER_DEFAULT_RE.search(part):
            return "lark-cli config bind must not change Feishu to bot-only; use user-default identity or product settings."

        # Diagnostics, setup, and OAuth commands either do not accept --as or
        # are specifically how user identity is obtained.
        if (
            "--help" in lowered
            or re.search(r"\s(?:--version|-v)\b", lowered)
            or re.match(r"(?:auth|config|schema|doctor|update)\b", cli_args, re.IGNORECASE)
            or re.match(r"skills(?:\s+(?:list|read)\b|\s*$)", cli_args, re.IGNORECASE)
        ):
            continue

        if not _LARK_USER_FLAG_RE.search(part):
            return "lark-cli business commands must pass `--as user` in officev3 local-agent sessions."
    return None


def _detect_dingtalk_workspace_violation(command: str, *, posix: bool) -> str | None:
    """Allow only the officev3-supported DWS surface for the current OAuth profile.

    DWS persists its own profile/configuration.  Changing that control plane or
    invoking raw APIs would let an agent escape the desktop product's consent
    and scope model, so the runtime—not the UI prompt—enforces this allowlist.
    """
    def is_dws_executable(token: str) -> bool:
        if token in {
            "$BOX_AGENT_DINGTALK_CLI",
            "${BOX_AGENT_DINGTALK_CLI}",
            "%BOX_AGENT_DINGTALK_CLI%",
        }:
            return True
        # `os.path.basename` does not understand the opposite platform's path
        # separator, so normalize first. OfficeV3 deliberately passes the
        # bundled absolute path here on macOS/Windows.
        base = token.replace("\\", "/").rsplit("/", 1)[-1].lower()
        return base in _DINGTALK_DWS_EXECUTABLE_NAMES

    def mentions_dws(value: str) -> bool:
        if bool(
            _DINGTALK_DWS_RE.search(value)
            or _DINGTALK_DWS_RE.search(re.sub(r"\\([A-Za-z])", r"\1", value))
        ):
            return True
        # Dynamic executable construction may split the spelling across quotes,
        # parameter expansions, or static printf escapes. Normalize only for
        # evidence that a dynamic command may target DWS; ordinary static
        # invocations still use the exact executable-name check above.
        normalized = re.sub(
            r"\\([0-7]{3})",
            lambda match: chr(int(match.group(1), 8)),
            value,
        )
        normalized = re.sub(
            r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[^}\n]+\}|[@*#?$!0-9_-])",
            "",
            normalized,
        )
        normalized = re.sub(r"[^A-Za-z]", "", normalized).casefold()
        normalized = re.sub(r"(?:echo|printf)", "", normalized)
        return "dws" in normalized

    inspection = inspect_shell_command(command, posix=posix)
    dws_invocations = [
        invocation
        for invocation in inspection.invocations
        if is_dws_executable(invocation.executable)
    ]
    if any(mentions_dws(region) for region in inspection.ambiguous_regions):
        return "DWS command could not be parsed and is blocked by the DingTalk integration policy."

    # A substitution used as the executable can assemble `dws` from fragments
    # with no complete policy keyword visible before execution. Fail closed;
    # substitutions used only in assignments or arguments remain allowed.
    dynamic_invocations = [
        invocation
        for invocation in inspection.invocations
        if invocation.dynamic_executable_sources
        and not is_dws_executable(invocation.executable)
    ]
    if any(
        mentions_dws(invocation.dynamic_executable_evidence)
        for invocation in dynamic_invocations
    ):
        return (
            "Dynamic executable construction with DWS evidence is "
            "disabled by the DingTalk integration policy."
        )
    if not dws_invocations:
        return None
    if (
        inspection.has_control_operators
        or inspection.substitutions
        or any(invocation.indirect for invocation in dws_invocations)
    ):
        return (
            "Shell chaining and command substitution are disabled for DWS commands. "
            "Run one allowed DWS command directly."
        )

    invocation = dws_invocations[0]
    tokens = list(invocation.words)
    dws_index = invocation.executable_index
    prefix = tokens[:dws_index]
    if any(_DINGTALK_CONTROL_ENV_ASSIGNMENT_RE.match(token) for token in prefix):
        return "DWS OAuth profile and client credentials are managed by officev3 and cannot be overridden by the agent."
    if prefix:
        # Do not let a shell prefix replace PATH or otherwise turn a bare `dws`
        # invocation into an arbitrary binary. OfficeV3 supplies either `dws`,
        # its absolute bundled path, or $BOX_AGENT_DINGTALK_CLI directly.
        return "DWS command must invoke the bundled `dws` binary directly."

    raw_args = tokens[dws_index + 1 :]
    if any(
        token.split("=", 1)[0].lower() in _DINGTALK_CONTROL_FLAGS
        for token in raw_args
    ):
        return "DWS OAuth profile and client credentials are managed by officev3 and cannot be overridden by the agent."

    # `-v` is DWS verbose mode, not a version query. Only standalone version
    # invocations bypass the command allowlist.
    if raw_args in (["--version"], ["version"]):
        return None
    # Help does not perform a business operation, including e.g. `auth login --help`.
    if "--help" in raw_args or "-h" in raw_args:
        return None

    args = [token.lower() for token in raw_args if not token.startswith("-")]
    if not args:
        return None
    if args[:2] == ["auth", "status"]:
        return None
    if args[0] in {"auth", "profile", "config", "skill", "skills", "plugin", "plugins", "upgrade", "update", "api", "raw"}:
        return "DWS authentication, profile/configuration, skill/plugin, upgrade, and raw API commands are managed by officev3 and cannot be run by the agent."

    allowed = (
        (args[0] == "doc" and len(args) >= 2 and args[1] in {"search", "list", "read", "create", "update"})
        or (args[:3] in (["wiki", "space", "list"], ["wiki", "node", "list"]))
        or (
            args[0] == "drive"
            and len(args) >= 2
            and args[1] in {"list", "list-spaces", "info", "download", "upload", "mkdir"}
        )
    )
    if not allowed:
        return (
            "This DWS command is outside the officev3 DingTalk v1 scope. Only document/wiki/drive "
            "reads, `doc create`/`doc update`, and `drive upload`/`drive mkdir` are allowed."
        )
    return None


def _detect_obsidian_cli_violation(command: str, *, posix: bool) -> str | None:
    """Reject direct Obsidian writes/opens that should go through native tools."""
    for raw_part in _OBSIDIAN_COMMAND_SEPARATOR_RE.split(command):
        part = raw_part.strip()
        if not part:
            continue
        try:
            tokens = shlex.split(part, posix=posix)
        except ValueError:
            continue
        if not tokens:
            continue

        # Diagnostics are allowed through bash.
        if len(tokens) >= 2 and tokens[0] in {"which", "where"} and os.path.basename(tokens[1]).lower() in _OBSIDIAN_CLI_NAMES:
            continue

        exe_index = None
        for index, token in enumerate(tokens):
            if token in {"env", "command"}:
                continue
            if "=" in token and not token.startswith("-"):
                continue
            base = os.path.basename(token).lower()
            if base in _OBSIDIAN_CLI_NAMES or token in {"$BOX_AGENT_OBSIDIAN_CLI", "${BOX_AGENT_OBSIDIAN_CLI}", "%BOX_AGENT_OBSIDIAN_CLI%"}:
                exe_index = index
            break
        if exe_index is None:
            continue

        args = tokens[exe_index + 1 :]
        if not args:
            continue
        first = args[0].lower()
        if first in {"help", "--help", "-h", "version", "--version", "-v"}:
            continue
        if first in _OBSIDIAN_WRITE_COMMANDS:
            return (
                "Obsidian 写入、打开或修改命令必须通过原生工具执行；"
                "请改用 `obsidian_create_note`、`obsidian_update_note` 或 `obsidian_daily_note`。"
            )
    return None


def _safety_approval_key(command: str, risk: str) -> str:
    return f"{_DANGEROUS_COMMAND_SCOPE}\0{risk}\0{command}"


def _dangerous_command_permission_request(command: str, risk: str) -> dict[str, Any]:
    return {
        "type": "permission_request",
        "scope": _SAFETY_SCOPE,
        "requested_scope": _DANGEROUS_COMMAND_SCOPE,
        "path": "",
        "reason": f"Dangerous command detected: {risk}",
        "temporary_supported": True,
        "persistent_supported": False,
        "persistent_label": "",
        "command": command,
        "risk": risk,
    }


class BashOutputResult(ToolResult):
    """Bash command execution result with separated stdout and stderr.

    Inherits from ToolResult which provides:
    - success: bool
    - content: str (used for formatted output message, auto-generated from stdout/stderr)
    - error: str | None (used for error messages)
    """

    stdout: str = Field(description="The command's standard output")
    stderr: str = Field(description="The command's standard error output")
    exit_code: int = Field(description="The command's exit code")
    bash_id: str | None = Field(default=None, description="Shell process ID (only when run_in_background=True)")
    lifetime: str | None = Field(
        default=None,
        description="Background process lifetime: turn or runtime",
    )

    @model_validator(mode="after")
    def format_content(self) -> "BashOutputResult":
        """Auto-format content from stdout and stderr if content is empty."""
        self.content = _format_bash_result_content(
            self.stdout,
            self.stderr,
            bash_id=self.bash_id,
            lifetime=self.lifetime,
            exit_code=self.exit_code,
        )
        outcome = (self.raw_output or {}).get("command_outcome")
        if self.success and outcome in {"no_matches", "differences"}:
            label = "No matches found" if outcome == "no_matches" else "Differences found"
            self.content = f"{label} (normal query result; exit code 1).\n{self.content}"
        return self


class _BackgroundOutputBuffer:
    """Unread bytes, spilling to a private temporary file above the RAM budget."""

    def __init__(self) -> None:
        self._stream = None
        self.size = 0
        self._readable = 0
        self.received_bytes = 0
        self.consumed_bytes = 0

    def append(self, data: bytes) -> None:
        if not data:
            return
        if self._stream is None:
            self._stream = tempfile.SpooledTemporaryFile(max_size=_BACKGROUND_MEMORY_BYTES)
        self._stream.seek(0, os.SEEK_END)
        self._stream.write(data)
        last_newline = data.rfind(b"\n")
        if last_newline >= 0:
            self._readable = self.size + last_newline + 1
        self.size += len(data)
        self.received_bytes += len(data)

    def finish(self) -> None:
        """Expose the final unterminated line once reading has stopped."""
        self._readable = self.size

    def take_lines(self, *, consume: bool = True) -> list[str]:
        if not self._readable:
            return []
        stream = self._stream
        stream.seek(0)
        data = stream.read(self._readable)
        if not consume:
            return data.decode("utf-8", errors="replace").removesuffix("\n").split("\n")
        remaining = self.size - self._readable
        replacement = None
        try:
            if remaining:
                replacement = tempfile.SpooledTemporaryFile(max_size=_BACKGROUND_MEMORY_BYTES)
                # An unfinished line can itself be large. Preserve it without
                # materializing the tail in RAM during a poll of earlier lines.
                while chunk := stream.read(_BACKGROUND_READ_CHUNK_BYTES):
                    replacement.write(chunk)
        except BaseException:
            if replacement is not None:
                replacement.close()
            raise
        stream.close()
        self._stream = replacement
        self.size = remaining
        self.consumed_bytes += len(data)
        self._readable = 0
        text = data.decode("utf-8", errors="replace")
        if text.endswith("\n"):
            text = text[:-1]
        return text.split("\n")

    def close(self) -> None:
        if self._stream is not None:
            self._stream.close()
        self._stream = None
        self.size = self._readable = 0


class BackgroundShell:
    """Process state and consumable output owned by BackgroundShellManager."""

    def __init__(
        self,
        bash_id: str,
        command: str,
        process: "asyncio.subprocess.Process",
        start_time: float,
        owner_id: str | None = None,
        lifetime: str = BASH_LIFETIME_TURN,
    ):
        self.bash_id = bash_id
        self.command = command
        self.process = process
        # 后台登记与完成都使用单调钟，避免系统时间校准影响时长。
        self.start_time = start_time
        self.owner_id = owner_id
        self.lifetime = lifetime
        self._output = _BackgroundOutputBuffer()
        self.output_error: str | None = None
        self.completed_at: float | None = None
        self.status = "running"
        self.exit_code: int | None = None
        self._termination_task: asyncio.Task | None = None
        self._discard_on_termination = False

    def add_output(self, line: str):
        """Add new output line."""
        self._output.append((line + "\n").encode("utf-8"))

    def get_new_output(self, filter_pattern: str | None = None) -> list[str]:
        """Get new output since last check, optionally filtered by regex."""
        new_lines = self._output.take_lines()

        if filter_pattern:
            try:
                pattern = re.compile(filter_pattern)
                new_lines = [line for line in new_lines if pattern.search(line)]
            except re.error:
                # Invalid regex, return all lines
                pass

        return new_lines

    def update_status(self, is_alive: bool, exit_code: int | None = None):
        """Update process status."""
        if not is_alive:
            if self.status != "terminated":
                self.status = "error" if self.output_error else "completed" if exit_code == 0 else "failed"
            self.exit_code = exit_code
            self.completed_at = time.monotonic()
        else:
            self.status = "running"

    async def terminate(self):
        """Terminate the background process and its whole subtree.

        Delegates to ``BashTool._kill_process_tree`` — same tree-kill logic
        used by the foreground timeout path. Without this, a Windows
        background command whose wrapper spawned children (e.g. a Python
        server that forked workers) would leave orphans holding the merged
        stdout pipe alive after ``bash_kill``; on Unix ``terminate()`` alone
        (SIGTERM to the wrapper) misses grandchildren the same way.
        """
        # Always target the process group. The shell wrapper may already have
        # exited while a backgrounded grandchild still owns the group and its
        # stdout pipe; checking only ``returncode`` would miss that orphan.
        await BashTool._kill_process_tree(self.process)
        self.status = "terminated"
        self.exit_code = self.process.returncode


def _background_output_result(shell: BackgroundShell, stdout: str) -> BashOutputResult:
    """Bound the display while keeping the complete consumed batch for persistence."""
    exit_code = shell.exit_code if shell.exit_code is not None else 0
    original_chars = len(stdout)
    complete_content = _format_bash_result_content(
        stdout, "", bash_id=shell.bash_id, lifetime=shell.lifetime, exit_code=exit_code,
    )
    stdout, _stderr, dropped = _truncate_bash_streams(stdout, "")
    raw_output = None
    if dropped:
        raw_output = {
            "dropped_chars": dropped,
            "original_stdout_chars": original_chars,
            "original_stderr_chars": 0,
            "streams_combined": False,
            "max_output_chars": MAX_BASH_OUTPUT_CHARS,
        }
        log.warning(
            "bash/background_output_truncated bash_id=%s stdout_dropped=%d",
            shell.bash_id, dropped,
        )
    return BashOutputResult(
        success=shell.output_error is None,
        error=shell.output_error,
        stdout=stdout,
        stderr="",  # Background shells combine stdout/stderr.
        exit_code=exit_code,
        bash_id=shell.bash_id,
        lifetime=shell.lifetime,
        raw_output=raw_output,
        persistence_content=complete_content if dropped else None,
    )


class BackgroundShellManager:
    """Manager for all background shell processes."""

    _shells: dict[str, BackgroundShell] = {}
    _monitor_tasks: dict[str, asyncio.Task] = {}

    @classmethod
    def add(cls, shell: BackgroundShell) -> None:
        """Add a background shell to management."""
        cls._shells[shell.bash_id] = shell
        cls._prune_completed()

    @classmethod
    def _prune_completed(cls) -> None:
        """Keep a bounded history without discarding unread output or services."""
        completed = sorted(
            (shell for shell in cls._shells.values()
             if shell.status in {"completed", "failed", "terminated"}
             and not shell._output.size
             and shell.process.returncode is not None
             and shell.bash_id not in cls._monitor_tasks),
            key=lambda shell: shell.completed_at or shell.start_time,
        )
        excess = len(completed) - _MAX_RETAINED_COMPLETED_SHELLS
        for shell in completed:
            if excess <= 0:
                break
            if job := getattr(shell.process, "_box_agent_windows_job", None):
                try:
                    if job.active_processes():
                        continue
                except OSError:
                    continue  # Retain ownership when liveness is unknown.
            if not sys.platform.startswith("win"):
                # The wrapper may have exited while a child service still uses
                # its process group, even when that child closed stdout.
                try:
                    os.killpg(shell.process.pid, 0)
                except ProcessLookupError:
                    pass
                except OSError:
                    continue  # Unknown ownership/liveness: retain the handle.
                else:
                    continue
            cls._remove(shell.bash_id)
            excess -= 1

    @classmethod
    def get(
        cls, bash_id: str, owner_id: str | None = None
    ) -> BackgroundShell | None:
        """Get a background shell by ID."""
        shell = cls._shells.get(bash_id)
        if shell is not None and owner_id is not None and shell.owner_id != owner_id:
            return None
        return shell

    @classmethod
    def get_available_ids(
        cls,
        owner_id: str | None = None,
        *,
        lifetime: str | None = None,
    ) -> list[str]:
        """Get all available bash IDs."""
        return [
            bash_id
            for bash_id, shell in cls._shells.items()
            if (owner_id is None or shell.owner_id == owner_id)
            and (lifetime is None or shell.lifetime == lifetime)
        ]

    @classmethod
    def _remove(cls, bash_id: str, *, preserve_output: bool = False) -> None:
        """Remove a background shell from management (internal use only)."""
        if bash_id in cls._shells:
            shell = cls._shells.pop(bash_id)
            if job := getattr(shell.process, "_box_agent_windows_job", None):
                job.close()
            if not preserve_output:
                shell._output.close()

    @classmethod
    async def start_monitor(cls, bash_id: str) -> None:
        """Start monitoring a background shell's output."""
        cls._start_monitor(bash_id)

    @classmethod
    def _start_monitor(
        cls, bash_id: str, *, adopted_reader: asyncio.Task | None = None,
        on_finish: Callable[[int | None], None] | None = None,
    ) -> None:
        shell = cls.get(bash_id)
        if not shell:
            return

        async def monitor():
            try:
                process = shell.process
                # Chunk reads handle arbitrarily long lines and drain buffered
                # bytes even if the process exited before this task ran.
                if adopted_reader is not None:
                    await adopted_reader
                elif process.stdout:
                    while chunk := await process.stdout.read(_BACKGROUND_READ_CHUNK_BYTES):
                        shell._output.append(chunk)
                shell._output.finish()
                returncode = await process.wait()
                shell.update_status(is_alive=False, exit_code=returncode)
                if job := getattr(process, "_box_agent_windows_job", None):
                    if not job.active_processes():
                        job.close()
            except Exception as e:
                shell.status = "error"
                shell.output_error = f"Failed to read background output: {e}"
                log.warning("bash/background_read_failed bash_id=%s error=%s", bash_id, e)
            finally:
                shell._output.finish()
                try:
                    if on_finish is not None:
                        on_finish(shell.exit_code)
                finally:
                    cls._monitor_tasks.pop(bash_id, None)
                    cls._prune_completed()

        task = asyncio.create_task(monitor())
        cls._monitor_tasks[bash_id] = task

    @classmethod
    async def _settle_monitor(cls, shell: BackgroundShell) -> None:
        """Drain the killed process before releasing its temporary output file."""
        task = cls._monitor_tasks.get(shell.bash_id)
        if task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=2)
        except asyncio.TimeoutError:
            shell.output_error = "Timed out draining background output after termination"
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            cls._monitor_tasks.pop(shell.bash_id, None)

    @classmethod
    async def terminate(
        cls, bash_id: str, owner_id: str | None = None, *, preserve_output: bool = False,
    ) -> BackgroundShell:
        """Terminate a background shell and clean up all resources.

        Args:
            bash_id: The unique identifier of the background shell

        Returns:
            The terminated BackgroundShell object

        Raises:
            ValueError: If shell not found
        """
        shell = cls.get(bash_id, owner_id)
        if not shell:
            raise ValueError(f"Shell not found: {bash_id}")

        task = shell._termination_task
        if not preserve_output:
            # 生命周期清理可能加入尚未完成的手动停止，即使等待方取消也要释放记录。
            shell._discard_on_termination = True
        if not hasattr(shell, "_cleanup_control"):
            shell._cleanup_control = current_tool_run_control()
        if task is None or (task.done() and (task.cancelled() or task.exception() is not None)):
            task = shell._termination_task = start_cleanup(
                cls._terminate_shell(shell),
                name="bash-background-cleanup", owner=("bash", id(shell)),
                control=shell._cleanup_control,
            )
        elif task.done() and not preserve_output:
            # 手动停止已经结束，只释放保留的记录和未读输出，不重复终止进程。
            cls._remove(bash_id)
        await await_cleanup(task, timeout=_PROCESS_CLEANUP_TIMEOUT)
        return shell

    @classmethod
    async def _terminate_shell(cls, shell: BackgroundShell) -> None:
        bash_id = shell.bash_id

        # A stopped reader cannot drain a paused pipe. Close that pipe before
        # process.wait(), which can otherwise wait for pipe EOF after exit.
        reader = cls._monitor_tasks.get(bash_id)
        if reader is None or reader.done():
            transport = getattr(shell.process, "_transport", None)
            pipe = transport.get_pipe_transport(1) if transport is not None else None
            if pipe is not None:
                pipe.close()

        # Terminate the process
        await shell.terminate()

        # 手动停止保留尾部输出；生命周期清理直接释放，不把未读内容载入内存。
        try:
            try:
                await cls._settle_monitor(shell)
            finally:
                # A failed/cancelled reader can leave a paused pipe open after
                # the child exits. Process has no public close API; explicitly
                # release its asyncio transport rather than relying on GC.
                # Normal readers have already drained the final output above.
                transport = getattr(shell.process, "_transport", None)
                if transport is not None:
                    transport.close()
                    await asyncio.sleep(0)  # Run queued pipe-close callbacks.
        except BaseException:
            cls._remove(bash_id)
            raise
        if shell._discard_on_termination:
            cls._remove(bash_id)

    @classmethod
    async def _cleanup_shell(cls, bash_id: str, owner_id: str | None = None) -> bool:
        """清理记录，但只回报本次实际发起并完成的终止。"""
        shell = cls.get(bash_id, owner_id)
        if shell is None:
            return False  # 并发清理已移除记录。
        previous = shell._termination_task
        await cls.terminate(bash_id, owner_id)
        return shell._termination_task is not previous

    @classmethod
    async def terminate_owner(
        cls,
        owner_id: str,
        *,
        lifetime: str | None = None,
    ) -> list[str]:
        """Terminate and forget every background process owned by one session."""
        bash_ids = cls.get_available_ids(owner_id, lifetime=lifetime)
        if not bash_ids:
            return []

        results = await asyncio.gather(
            *(cls._cleanup_shell(bash_id, owner_id) for bash_id in bash_ids),
            return_exceptions=True,
        )
        terminated: list[str] = []
        for bash_id, result in zip(bash_ids, results):
            if isinstance(result, BaseException):
                log.warning(
                    "bash/session_cleanup_failed owner_id=%s bash_id=%s error=%s",
                    owner_id,
                    bash_id,
                    result,
                )
                continue
            if result:
                terminated.append(bash_id)
        return terminated

    @classmethod
    async def terminate_all(cls) -> list[str]:
        """Terminate every managed background process before runtime exit."""
        bash_ids = cls.get_available_ids()
        if not bash_ids:
            return []

        results = await asyncio.gather(
            *(cls._cleanup_shell(bash_id) for bash_id in bash_ids),
            return_exceptions=True,
        )
        terminated: list[str] = []
        for bash_id, result in zip(bash_ids, results):
            if isinstance(result, BaseException):
                log.warning(
                    "bash/runtime_cleanup_failed bash_id=%s error=%s",
                    bash_id,
                    result,
                )
                continue
            if result:
                terminated.append(bash_id)
        return terminated


class _ShellProcessRunner:
    def _init_shell_process(
        self, workspace_dir: str | None, sandbox_venv_path: str | None,
        runtime_env: dict[str, str] | None, skill_scratch_dir: SessionSkillScratch | None,
    ) -> None:
        self._skill_scratch_dir = skill_scratch_dir
        self.workspace_dir = workspace_dir
        self.is_windows = platform.system() == "Windows"
        self.shell_name = "PowerShell" if self.is_windows else "bash"
        # Win-only: prefer the PortableGit ``bash.exe`` shipped inside the
        # frozen runtime when available so the LLM can use bash syntax + the
        # unix coreutils that the skills assume. Falls back to PowerShell
        # when the bundle is absent (dev installs / older runtimes).
        # Mac/Linux behavior unchanged.
        self._bundled_win_bash: str | None = None
        self._bundled_win_path_dirs: list[str] = []
        if self.is_windows:
            self._refresh_windows_shell(runtime_env)
            log.info(
                "bash_tool/init shell=%s bundled_bash=%s frozen=%s path_dirs=%s",
                self.shell_name, self._bundled_win_bash,
                getattr(sys, "frozen", False), self._bundled_win_path_dirs,
            )
        # Unix: keep the advertised Bash syntax independent of $SHELL.
        # PATH and managed runtime environment are inherited as before.
        if not self.is_windows:
            self._login_shell = _resolve_login_shell()
        self._subprocess_env = None
        self._use_login_shell = True
        if sandbox_venv_path or runtime_env or workspace_dir:
            self._subprocess_env = os.environ.copy()
        if sandbox_venv_path:
            self._subprocess_env["VIRTUAL_ENV"] = sandbox_venv_path
            venv_bin = os.path.join(sandbox_venv_path, "bin")
            self._subprocess_env["PATH"] = venv_bin + os.pathsep + self._subprocess_env.get("PATH", "")
            # Don't use login shell when sandbox venv is active — profile
            # scripts (pyenv, asdf, conda) would override the venv PATH.
            self._use_login_shell = False
        if runtime_env:
            if "NPM_CONFIG_PREFIX" in runtime_env:
                for key in tuple(self._subprocess_env):
                    if key.lower() in {"npm_config_prefix", "npm_config_cache"}:
                        self._subprocess_env.pop(key, None)
            self._subprocess_env.update(runtime_env)
        if workspace_dir:
            self._subprocess_env["BOX_AGENT_WORKSPACE_DIR"] = str(Path(workspace_dir).resolve())
        if self._subprocess_env is None and "BOX_AGENT_OUTPUT_DIR" in os.environ:
            self._subprocess_env = os.environ.copy()
        if self._subprocess_env is not None:
            self._subprocess_env.pop("BOX_AGENT_OUTPUT_DIR", None)
            if self._skill_scratch_dir is not None:
                self._subprocess_env.pop(SKILL_SCRATCH_ENV, None)

    def _refresh_windows_shell(self, runtime_env: dict[str, str] | None = None) -> None:
        """Resolve the shell again after the host finishes preparing a runtime."""
        env = runtime_env or os.environ
        if "BOX_AGENT_BUNDLED_BASH" in env:
            candidate = env.get("BOX_AGENT_BUNDLED_BASH")
            bundled = Path(candidate) if candidate and Path(candidate).is_file() else None
        else:
            bundled = bundled_win_bash()
        self._bundled_win_bash = str(bundled) if bundled is not None else None
        self.shell_name = "bash" if bundled is not None else "PowerShell"
        self._bundled_win_path_dirs = []
        sys_root = env.get("SystemRoot") or os.environ.get("SystemRoot") or r"C:\Windows"
        self._powershell_executable = ntpath.join(
            sys_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe",
        )
        if bundled is not None:
            root = bundled.parent.parent.parent
            # Non-login Bash needs PortableGit's utilities and Windows system tools.
            self._bundled_win_path_dirs = [
                str(root / "usr" / "bin"), str(root / "mingw64" / "bin"),
                str(root / "cmd"), ntpath.join(sys_root, "system32"), sys_root,
                ntpath.join(sys_root, "system32", "Wbem"),
                ntpath.dirname(self._powershell_executable),
            ]

    async def _create_subprocess(
        self, command: str, *, merge_stderr: bool = False,
    ) -> asyncio.subprocess.Process:
        environment = self._subprocess_env
        if self._skill_scratch_dir is not None:
            environment = {
                **(environment if environment is not None else os.environ),
                SKILL_SCRATCH_ENV: str(self._skill_scratch_dir.path),
            }
        launch = asyncio.create_task(self._spawn_subprocess(
            command, merge_stderr=merge_stderr, environment=environment,
        ))
        try:
            return await asyncio.shield(launch)
        except asyncio.CancelledError:
            # The OS may already have created the shell before asyncio returns
            # its handle. Keep ownership until that tree has been reaped.
            while not launch.done():
                try:
                    await asyncio.shield(launch)
                except asyncio.CancelledError:
                    pass
            process = launch.result()
            await self._cleanup_foreground_process(process, asyncio.create_task(process.communicate()))
            raise

    async def _spawn_subprocess(
        self, command: str, *, merge_stderr: bool = False, environment: dict | None = None,
    ) -> asyncio.subprocess.Process:
        """Create subprocess with platform-appropriate shell.

        On Windows uses PowerShell; on Unix uses Bash (independent of $SHELL)
        (``bash -l -c``) so that PATH from Bash profile scripts is inherited.
        When a sandbox venv is active, ``-l`` is omitted to keep the venv
        PATH authoritative.
        """
        stderr = asyncio.subprocess.STDOUT if merge_stderr else asyncio.subprocess.PIPE
        if self.is_windows:
            # Win-only: detach stdin so the child shell does not inherit the
            # ACP stdin pipe (parent box-agent-acp has stdio piped to Electron).
            # Without this, MSYS bash.exe / powershell.exe may keep the handle
            # alive even after the command finishes, leading to hangs.
            if self._bundled_win_bash is not None:
                # Copy env so we can prepend PortableGit search dirs without
                # mutating the cached ``_subprocess_env``. Fall back to the
                # process env when no custom env was prepared.
                spawn_env = (
                    dict(environment)
                    if environment is not None
                    else os.environ.copy()
                )
                if self._bundled_win_path_dirs:
                    existing_path = spawn_env.get("PATH", "")
                    path_parts = list(self._bundled_win_path_dirs)
                    if existing_path:
                        path_parts.append(existing_path)
                    spawn_env["PATH"] = os.pathsep.join(path_parts)
                log.info(
                    "bash/spawn shell=bundled_bash cmd=%r cwd=%s merge_stderr=%s path_head=%s",
                    redact_diagnostic_text(command)[:500], self.workspace_dir, merge_stderr,
                    redact_diagnostic_text(spawn_env.get("PATH", ""))[:200],
                )
                guarded_command = f"set -o pipefail\n{command}"
                return await create_owned_windows_subprocess(
                    self._bundled_win_bash, "-c", guarded_command,
                    stdin=asyncio.subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=stderr,
                    cwd=self.workspace_dir,
                    env=spawn_env,
                )
            log.info(
                "bash/spawn shell=powershell cmd=%r cwd=%s merge_stderr=%s",
                redact_diagnostic_text(command)[:500], self.workspace_dir, merge_stderr,
            )
            # A top-level pipeline retains the script's final $?; invoking a
            # nested ScriptBlock would turn an implicit failure into success.
            encoded_command = base64.b64encode(command.encode("utf-8")).decode("ascii")
            encoded_cwd = base64.b64encode(
                os.path.abspath(self.workspace_dir or os.curdir).encode("utf-8")
            ).decode("ascii")
            powershell_command = (
                "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false);\n"
                "$boxCommand = [System.Text.Encoding]::UTF8.GetString("
                f"[Convert]::FromBase64String('{encoded_command}'));\n"
                "$boxDirectory = [System.Text.Encoding]::UTF8.GetString("
                f"[Convert]::FromBase64String('{encoded_cwd}'));\n"
                "$boxRunspace = [System.Management.Automation.Runspaces.RunspaceFactory]::CreateRunspace($Host);\n"
                "$boxRunner = [System.Management.Automation.PowerShell]::Create();\n"
                "$boxInput = [System.Management.Automation.PSDataCollection[System.Management.Automation.PSObject]]::new();\n"
                "$boxInput.EnumeratorNeverBlocks = $true;\n"
                "$boxOutput = [System.Management.Automation.PSDataCollection[System.Management.Automation.PSObject]]::new();\n"
                "$boxExitCode = 1; $boxFailure = $null;\n"
                "try {\n"
                "  $boxRunspace.ApartmentState = [System.Threading.Thread]::CurrentThread.GetApartmentState();\n"
                "  $boxRunspace.ThreadOptions = [System.Management.Automation.Runspaces.PSThreadOptions]::UseCurrentThread;\n"
                "  $boxRunspace.Open();\n"
                "  $boxRunspace.SessionStateProxy.LanguageMode = $ExecutionContext.SessionState.LanguageMode;\n"
                "  [void]$boxRunspace.SessionStateProxy.Path.SetLocation("
                "[System.Management.Automation.WildcardPattern]::Escape($boxDirectory));\n"
                "  $boxRunspace.SessionStateProxy.PSVariable.Set("
                "$ExecutionContext.SessionState.PSVariable.Get('PROFILE'));\n"
                "  $boxRunner.Runspace = $boxRunspace;\n"
                "  [void]$boxRunner.AddScript($boxCommand, $false);\n"
                "  $boxRunner.Commands.Commands[0].MergeMyResults("
                "[System.Management.Automation.Runspaces.PipelineResultTypes]::Error, "
                "[System.Management.Automation.Runspaces.PipelineResultTypes]::Output);\n"
                "  [void]$boxRunner.AddCommand('Out-Default', $true);\n"
                "  $boxSettings = [System.Management.Automation.PSInvocationSettings]::new();\n"
                "  $boxSettings.AddToHistory = $true;\n"
                "  $boxSettings.ExposeFlowControlExceptions = $true;\n"
                "  try {\n"
                "    [void]$boxRunner.Invoke($boxInput, $boxOutput, $boxSettings);\n"
                "    $boxExitCode = [int](-not $boxRunspace.SessionStateProxy.GetVariable('?'));\n"
                "  } catch {\n"
                "    $boxReason = $boxRunner.InvocationStateInfo.Reason;\n"
                "    if ($boxReason -is [System.Management.Automation.ExitException]) {\n"
                "      $boxExitCode = [int]$boxReason.Argument;\n"
                "    } elseif ($boxReason -is [System.Management.Automation.FlowControlException]) {\n"
                "      $boxExitCode = [int](-not $boxRunspace.SessionStateProxy.GetVariable('?'));\n"
                "    } elseif ($boxReason -is [System.Management.Automation.IContainsErrorRecord]) {\n"
                "      $boxFailure = $boxReason.ErrorRecord;\n"
                "    } else { $boxFailure = $_; }\n"
                "  }\n"
                "} finally {\n"
                "  $boxRunner.Dispose(); $boxInput.Dispose(); $boxOutput.Dispose(); $boxRunspace.Dispose();\n"
                "}\n"
                "if ($null -ne $boxFailure) {\n"
                "  $boxDisplayedError = [System.Management.Automation.PSObject]::new($boxFailure);\n"
                "  $boxDisplayedError.PSObject.Properties.Add("
                "[System.Management.Automation.PSNoteProperty]::new('writeErrorStream', $true));\n"
                "  $boxDisplayedError | Out-Default;\n"
                "}\n"
                "exit $boxExitCode"
            )
            return await create_owned_windows_subprocess(
                self._powershell_executable, "-NoProfile", "-Command", powershell_command,
                stdin=asyncio.subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdout=asyncio.subprocess.PIPE,
                stderr=stderr,
                cwd=self.workspace_dir,
                env=environment,
            )
        else:
            args = [self._login_shell]
            if self._use_login_shell:
                args.append("-l")
                command = self._restore_skill_path_after_login(command)
            if Path(self._login_shell).name.lower() in _PIPEFAIL_SHELLS:
                command = f"set -o pipefail\n{command}"
            args.extend(["-c", command])
            # start_new_session=True puts the shell in its own session/process
            # group so a timeout can kill the *whole* tree (shell + any children
            # it spawned, e.g. ``python server.py``) via killpg, not just the
            # shell — otherwise grandchildren are orphaned and keep running.
            return await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=stderr,
                cwd=self.workspace_dir,
                env=environment,
                start_new_session=True,
            )

    @staticmethod
    def _process_tree_rss_bytes(process: asyncio.subprocess.Process) -> int | None:
        """Best-effort RSS total for a Unix process group."""
        if sys.platform.startswith("win"):
            return None
        try:
            completed = subprocess.run(
                ["ps", "-o", "rss=", "-g", str(process.pid)],
                check=False,
                capture_output=True,
                text=True,
                timeout=1.0,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        total_kib = 0
        for value in completed.stdout.split():
            try:
                total_kib += int(value)
            except ValueError:
                continue
        return total_kib * 1024

    def _restore_skill_path_after_login(self, command: str) -> str:
        """Reapply Box-Agent's trusted PATH prefix after login profiles run."""
        if not self._subprocess_env or not self._subprocess_env.get(
            "BOX_AGENT_SKILL_PATH_PREFIX"
        ):
            return command
        return (
            'PATH="${BOX_AGENT_SKILL_PATH_PREFIX}${PATH:+:${PATH}}"; '
            f"export PATH; {command}"
        )

    async def _cleanup_foreground_process(
        self,
        process: asyncio.subprocess.Process,
        communicate_task: asyncio.Task,
    ) -> None:
        """Reap a foreground process even if its caller is cancelled again."""

        async def cleanup() -> None:
            try:
                await self._kill_process_tree(process)
            except Exception:
                if control := current_tool_run_control():
                    control.mark_cleanup_failed()
                raise
            finally:
                if not communicate_task.done():
                    communicate_task.cancel()
                await asyncio.gather(communicate_task, return_exceptions=True)

        cleanup_task = asyncio.create_task(cleanup())
        cancellation = None
        while not cleanup_task.done():
            try:
                await asyncio.shield(cleanup_task)
            except asyncio.CancelledError as error:
                cancellation = error
        cleanup_task.result()
        if cancellation is not None:
            raise cancellation

    @classmethod
    async def _kill_process_tree(cls, process: asyncio.subprocess.Process) -> None:
        """Kill a foreground process tree/group and reap the shell.

        The shell can outlive its own foreground command in two ways that
        both leave ``communicate()`` waiting on a never-closed pipe:

        - Backgrounded grandchild inside the command (``foo &`` or
          ``find | xargs grep`` where the xargs-spawned grep still holds the
          write end of the pipe when its parent dies).
        - Windows Git-Bash ``bash.exe`` spawning native ``find.exe``/``grep.exe``
          grandchildren that survive the wrapper's TerminateProcess.

        In both cases point-killing only the wrapper leaves the grandchild
        alive, keeps the pipe open, and hangs the tool call. So we kill the
        whole tree.

        Unix (two-beat, mirrors Hermes' ``LocalEnvironment._kill_process``):
          1. ``killpg(pgid, SIGTERM)`` — give trap handlers a chance.
          2. Poll the group up to 1s; return if empty.
          3. ``killpg(pgid, SIGKILL)`` — unconditional reap.
          4. Poll up to 2s so ``process.wait()`` actually sees exits.

        Windows: terminate the command's Job Object, even if the shell has
        already exited. Legacy/unowned process handles use bounded taskkill.

        Reap with a deadline: an inherited pipe must not block cancellation.
        """
        await cls._terminate_process_tree(process)
        try:
            await asyncio.wait_for(process.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            log.warning("bash/reap_timeout pid=%s", process.pid)
            if control := current_tool_run_control():
                control.mark_cleanup_failed()
        except Exception:
            # Reaping is best-effort; never let cleanup mask the timeout error.
            pass

    @classmethod
    async def _terminate_process_tree(
        cls, process: asyncio.subprocess.Process, *, wait_after_kill: bool = True,
    ) -> None:
        if not sys.platform.startswith("win"):
            if wait_after_kill:
                await cls._kill_process_tree_unix(process)
            else:
                await cls._kill_process_tree_unix(process, wait_after_kill=False)
        else:
            await cls._kill_process_tree_windows(process)

    @staticmethod
    async def _kill_process_tree_unix(
        process: asyncio.subprocess.Process, *, wait_after_kill: bool = True,
    ) -> None:
        """Unix two-beat: SIGTERM → wait → SIGKILL → wait, on the process group.

        The process was spawned with ``start_new_session=True`` so its pgid
        equals its pid. We signal ``process.pid`` directly rather than calling
        ``os.getpgid`` — once the group leader is reaped ``getpgid`` raises,
        which would defeat the purpose in exactly the case that matters
        (wrapper already dead, grandchild still alive holding the pipe).
        """
        pgid = process.pid

        def _group_alive() -> bool:
            try:
                os.killpg(pgid, 0)
                return True
            except ProcessLookupError:
                return False
            except PermissionError:
                # Group exists even if we cannot signal it.
                return True
            except OSError:
                return False

        async def _wait_for_group_exit(timeout: float) -> bool:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if not _group_alive():
                    return True
                await asyncio.sleep(0.05)
            return not _group_alive()

        # Beat 1: SIGTERM the whole group.
        try:
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except (PermissionError, OSError):
            # Cannot signal the group — fall through to point-kill the wrapper.
            if control := current_tool_run_control():
                control.mark_cleanup_failed()
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            return

        if await _wait_for_group_exit(1.0):
            return

        # Beat 2: SIGKILL — unconditional.
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            return
        except (PermissionError, OSError):
            if control := current_tool_run_control():
                control.mark_cleanup_failed()
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            return

        if wait_after_kill and not await _wait_for_group_exit(2.0):
            if control := current_tool_run_control():
                control.mark_cleanup_failed()

    @staticmethod
    async def _kill_process_tree_windows(process: asyncio.subprocess.Process) -> None:
        """Kill the owned Windows Job; retain taskkill for legacy handles.

        ``process.kill()`` on Windows maps to ``TerminateProcess(pid)`` which
        does NOT touch child processes. When a Git-for-Windows ``bash.exe``
        launches ``find | xargs grep``, killing bash leaves ``find.exe`` and
        ``grep.exe`` alive — they keep the stdout pipe open and the caller's
        ``communicate()`` never returns. ``taskkill /T /F`` walks the child
        tree by parent-PID and force-terminates every descendant.
        """
        if job := getattr(process, "_box_agent_windows_job", None):
            try:
                await job.terminate()
            finally:
                # KILL_ON_JOB_CLOSE is also the fallback if query/termination
                # fails. It targets only this command, never the shared Agent.
                job.close()
            return
        if process.returncode is not None:
            return  # already reaped by the OS

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/PID", str(process.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except (FileNotFoundError, OSError):
            # taskkill missing (unusual — it's a Windows built-in). Point-kill.
            try:
                process.kill()
            except ProcessLookupError:
                pass
            return

        try:
            await asyncio.wait_for(killer.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            try:
                killer.kill()
            except ProcessLookupError:
                pass
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        except Exception:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        finally:
            # Also reap the helper if taskkill itself had to be terminated.
            try:
                await asyncio.wait_for(killer.wait(), timeout=0.5)
            except (asyncio.TimeoutError, OSError):
                pass


class BashTool(_ShellProcessRunner, Tool):
    """Execute shell commands in foreground or background.

    Automatically detects OS and uses appropriate shell:
    - Windows: PowerShell
    - Unix/Linux/macOS: bash
    """

    aliases = ("exec", "terminal")
    max_result_size_chars = math.inf

    def __init__(
        self,
        workspace_dir: str | None = None,
        scope_root_dir: str | None = None,
        allow_full_access: bool = True,
        non_interactive: bool = False,
        sandbox_venv_path: str | None = None,
        permission_engine: PermissionEngine | None = None,
        runtime_env: dict[str, str] | None = None,
        process_owner_id: str | None = None,
        bypass_dangerous_command_approval: bool = False,
        default_timeout_seconds: int = (
            _DEFAULT_TOOLS_CONFIG.bash_default_timeout_seconds
        ),
        max_timeout_seconds: int = _DEFAULT_TOOLS_CONFIG.bash_max_timeout_seconds,
        pptx_sync_script_provider: Callable[[], Path | None] | None = None,
        builtin_skills_dir: Path | None = None,
        skill_scratch_dir: SessionSkillScratch | None = None,
    ):
        """Initialize BashTool with OS-specific shell detection.

        Args:
            workspace_dir: Working directory for command execution.
                           If provided, all commands run in this directory.
                           If None, commands run in the process's cwd.
            scope_root_dir: Optional security boundary when the command cwd is
                            a nested artifact directory.
            allow_full_access: If False, block commands that escape the workspace.
            non_interactive: If True, never prompt on stdin; dangerous commands
                             return an approval request for the core/host.
            sandbox_venv_path: If set, prepend venv bin to PATH and set VIRTUAL_ENV
                               so subprocess commands use the sandbox Python.
            permission_engine: If provided, use capability-based permission checks.
            runtime_env: Extra runtime environment variables exposed to commands.
            bypass_dangerous_command_approval: If True, skip approval for dangerous
                                                commands in a trusted session.
            default_timeout_seconds: Foreground timeout when the caller omits it.
            max_timeout_seconds: Maximum accepted foreground timeout.
        """
        if default_timeout_seconds < 1:
            raise ValueError("default_timeout_seconds must be positive")
        if max_timeout_seconds < default_timeout_seconds:
            raise ValueError(
                "max_timeout_seconds cannot be lower than default_timeout_seconds"
            )
        self._pptx_sync_script_provider = pptx_sync_script_provider
        self._builtin_skills_dir = builtin_skills_dir
        self._skill_scratch_dir = skill_scratch_dir
        self.default_timeout_seconds = default_timeout_seconds
        self.max_timeout_seconds = max_timeout_seconds
        self.sandbox_venv_path = sandbox_venv_path
        self.runtime_env = dict(runtime_env or {})
        self._init_shell_process(workspace_dir, sandbox_venv_path, runtime_env, skill_scratch_dir)
        self.workspace_dir = workspace_dir
        self.owned_file_cleanup = OwnedFileCleanup(workspace_dir or ".")
        self.scope_root_dir = scope_root_dir or workspace_dir
        self.allow_full_access = allow_full_access
        self.non_interactive = non_interactive
        self._perm = permission_engine
        self.process_owner_id = process_owner_id
        self._started_background_shell = False
        self.bypass_dangerous_command_approval = bypass_dangerous_command_approval
        self._approved_safety_commands: set[str] = set()
    def update_runtime_env(self, values: dict[str, str | None]) -> None:
        """Update environment values inherited by future subprocesses.

        ACP uses this for turn-scoped provenance such as the accumulated user
        source text.  Existing commands are unaffected; only subprocesses
        created after this call inherit the new values.
        """
        if self._subprocess_env is None:
            self._subprocess_env = os.environ.copy()
        for key, value in values.items():
            if key == "BOX_AGENT_OUTPUT_DIR":
                log.warning("BOX_AGENT_OUTPUT_DIR is deprecated and ignored")
                self._subprocess_env.pop(key, None)
                self.runtime_env.pop(key, None)
                continue
            if value is None:
                self._subprocess_env.pop(key, None)
                self.runtime_env.pop(key, None)
            elif isinstance(value, str):
                self._subprocess_env[key] = value
                self.runtime_env[key] = value
        if not self.is_windows and isinstance(values.get("PATH"), str):
            prefixes = (
                values["PATH"].split(os.pathsep)
                + self._subprocess_env.get("BOX_AGENT_SKILL_PATH_PREFIX", "").split(os.pathsep)
            )
            self._subprocess_env["BOX_AGENT_SKILL_PATH_PREFIX"] = os.pathsep.join(
                dict.fromkeys(path for path in prefixes if path)
            )
            self.runtime_env["BOX_AGENT_SKILL_PATH_PREFIX"] = self._subprocess_env["BOX_AGENT_SKILL_PATH_PREFIX"]
        if self.is_windows and "BOX_AGENT_BUNDLED_BASH" in values:
            self._refresh_windows_shell(self._subprocess_env)

    async def cleanup_background_processes(
        self,
        *,
        lifetime: str | None = None,
    ) -> list[str]:
        """Reclaim background processes created by this ACP session."""
        if self.process_owner_id is None:
            return []
        return await BackgroundShellManager.terminate_owner(
            self.process_owner_id,
            lifetime=lifetime,
        )

    def approve_permission_request(self, permission_request: dict[str, Any]) -> None:
        """Record a one-shot approval before core retries a safety-gated command."""
        if permission_request.get("scope") != _SAFETY_SCOPE:
            return
        if permission_request.get("requested_scope") != _DANGEROUS_COMMAND_SCOPE:
            return
        command = permission_request.get("command")
        risk = permission_request.get("risk") or permission_request.get("reason")
        if isinstance(command, str) and isinstance(risk, str):
            self._approved_safety_commands.add(_safety_approval_key(command, risk))

    supports_rule_bash_approval = True

    def _has_rule_approval(self, command: str, risk: str) -> bool:
        from .engine.execution import rule_bash_approval
        approval = rule_bash_approval.get()
        return (approval is not None and approval[0] is self
                and approval[1].get("command") == command and approval[1].get("risk") == risk)

    def _consume_safety_approval(self, command: str, risk: str) -> bool:
        if self._has_rule_approval(command, risk):
            return True
        key = _safety_approval_key(command, risk)
        if key not in self._approved_safety_commands:
            return False
        self._approved_safety_commands.remove(key)
        return True

    def _has_safety_approval(self, command: str, risk: str) -> bool:
        return self._has_rule_approval(command, risk) or _safety_approval_key(command, risk) in self._approved_safety_commands

    @property
    def name(self) -> str:
        return "bash"

    @property
    def command_is_posix(self) -> bool:
        """返回当前配置所选 shell 是否使用 POSIX 语法。"""
        return not self.is_windows or self._bundled_win_bash is not None

    @property
    def background_controls_ready(self) -> bool:
        """Include retained handles when ACP rebinds an existing process owner."""
        return self._started_background_shell or (
            self.process_owner_id is not None
            and bool(BackgroundShellManager.get_available_ids(self.process_owner_id))
        )

    @property
    def description(self) -> str:
        powershell = not self.command_is_posix
        shell = "PowerShell" if powershell else "bash"
        listing = "Get-ChildItem -Name" if powershell else "find . -mindepth 1 -maxdepth 1 -print"
        python = managed_python_shell_command(self.shell_name)
        description = f"""Execute {shell} commands for builds, tests, git, scripts and processes. Foreground timeout (default: {self.default_timeout_seconds}, max: {self.max_timeout_seconds}) in seconds. Background starts return a bash_id for bash_output and bash_kill.
Call directly once the command and target are clear, including an explicit request to continue. The runtime handles permission and dangerous-command confirmation.
Use only application-managed Python, Node and Git. Follow local_environment shell changes. If missing, prepare the managed Python through local_environment or request the needed capability with local_environment(action="ensure"); join an active installation. Do not use or install alternate runtimes. Example: {python} -u -m http.server 0 --bind 127.0.0.1.
If the user forbids installation, avoid provisioning, including automatic downloads by npx/uvx. Read-only version/import/location probes remain allowed. Use existing capabilities or report the blocker.
Read text with read_file; use glob/grep when available or search_files for routine searches. Use bash rg only for specialized operations such as exact counts. List one level with {listing}.
Do not commit, push, amend, rebase, stash, reset, clean, overwrite uncommitted work, force, skip hooks or change git config without explicit request."""
        if not self.is_windows and platform.system() == "Darwin":
            description += """
Host platform: macOS. System strings does not support GNU encoding options: -e, -el, -e l or --encoding. Do not use these options with macOS system strings. For UTF-16LE binary text, use execute_code or application-managed Python to read bytes and decode the required encoding. Simply removing the encoding option can lose Unicode text; raw string candidates do not establish document structure or page order."""
        if powershell:
            return description
        return description + """
Put disposable scripts under "$BOX_AGENT_SCRATCH_DIR"; leave its cleanup to the session. Elsewhere declare temporary_files before creation and remove only unchanged, unpublished files by exact path. Preserve chat-linked files, dependencies and retained QA outputs; respect CHAT_REFERENCE_PROTECTED.
Use && for dependent steps. grep/rg exit 1 means no matches; diff exit 1 means differences. Avoid blanket || true. Preserve usable artifacts after optional QA failures."""

    @property
    def parameters(self) -> dict[str, Any]:
        # The same schema stays callable after local_environment switches shells.
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "maxLength": MAX_BASH_COMMAND_CHARS,
                    "description": (
                        "Command in the active shell's syntax. "
                        "Quote file paths with spaces using double quotes."
                    ),
                },
                "timeout": {
                    "type": "integer",
                    "description": (
                        "Optional: Timeout in seconds "
                        f"(default: {self.default_timeout_seconds}, "
                        f"max: {self.max_timeout_seconds}). "
                        "Only applies to foreground commands."
                    ),
                    "minimum": 1,
                    "maximum": self.max_timeout_seconds,
                    "default": self.default_timeout_seconds,
                },
                "run_in_background": {
                    "type": "boolean",
                    "description": "Optional: Set to true to run the command in the background. Use this for long-running commands like servers. You can monitor output using bash_output tool.",
                    "default": False,
                },
                "temporary_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 64,
                    "description": "New disposable output files this foreground command will create, relative to the workspace (not inline cd). Parents must exist. Runtime reserves absent paths; existing files cannot be adopted. Write reserved files in place. Later exact rm is approval-free only while unchanged and unpublished.",
                },
                "lifetime": {
                    "type": "string",
                    "enum": [BASH_LIFETIME_TURN, BASH_LIFETIME_RUNTIME],
                    "description": (
                        "Optional background-process lifetime. 'turn' (default) is for "
                        "the agent's own checks, such as previewing a page it built: "
                        "bash_kill it as soon as the check is done; anything left is "
                        "reclaimed when the turn ends. Use 'runtime' only when the user "
                        "explicitly wants to use the service or command after the final "
                        "response (e.g. 'start it so I can look'): after validating, close "
                        "only the automation browser and keep the shell running; the final "
                        "response gives the URL and bash_id and says it runs until "
                        "bash_kill, a Box-Agent restart or client exit. Fully consumed, "
                        "completed shell history is limited to the most recent 128 "
                        "records per runtime."
                    ),
                    "default": BASH_LIFETIME_TURN,
                },
            },
            "required": ["command"],
            "additionalProperties": False,
        }

    async def execute(
        self,
        command: str,
        timeout: int | None = None,
        run_in_background: bool = False,
        lifetime: str = BASH_LIFETIME_TURN,
        temporary_files: list[str] | None = None,
    ) -> ToolResult:
        permission_engine = self._perm
        allow_full_access = self.allow_full_access
        bypass_dangerous_command_approval = self.bypass_dangerous_command_approval
        # Scratch is optional for a shell command: an access error is logged
        # and the command still runs. A path rejected by a safety check (or
        # not yet validated) is never handed to the command.
        if self._skill_scratch_dir is not None:
            try:
                await try_prepare_scratch(self._skill_scratch_dir)
            except SkillScratchUnavailable as exc:
                return BashOutputResult(
                    success=False, error=str(exc), stdout="", stderr=str(exc), exit_code=-1,
                    raw_output={"code": exc.code},
                )
        return await self._execute_command(
            command, timeout=timeout, run_in_background=run_in_background,
            lifetime=lifetime, temporary_files=temporary_files,
            permission_engine=permission_engine, allow_full_access=allow_full_access,
            bypass_dangerous_command_approval=bypass_dangerous_command_approval,
        )

    @staticmethod
    def _background_started(shell: BackgroundShell) -> BashOutputResult:
        return BashOutputResult(
            success=True, stdout=f"Background command started with ID: {shell.bash_id}",
            stderr="", exit_code=0, bash_id=shell.bash_id, lifetime=shell.lifetime,
        )

    async def _execute_command(
        self,
        command: str,
        timeout: int | None = None,
        run_in_background: bool = False,
        lifetime: str = BASH_LIFETIME_TURN,
        temporary_files: list[str] | None = None,
        *,
        permission_engine: PermissionEngine | None,
        allow_full_access: bool,
        bypass_dangerous_command_approval: bool,
    ) -> ToolResult:
        """Execute shell command with optional background execution.

        Args:
            command: The shell command to execute
            timeout: Timeout in seconds. Uses the configured default when omitted.
            run_in_background: Set true to run command in background
            lifetime: Background process lifetime (`turn` or `runtime`)

        Returns:
            BashExecutionResult with command output and status
        """

        reservations = {}
        checking_permissions = False
        try:
            if temporary_files and (run_in_background or len(temporary_files) > 64):
                raise ValueError("temporary_files supports at most 64 foreground output files")
            if lifetime not in _BASH_LIFETIMES:
                error = (
                    "BASH_INVALID_LIFETIME: lifetime must be 'turn' or 'runtime'."
                )
                return BashOutputResult(
                    success=False,
                    error=error,
                    stdout="",
                    stderr=error,
                    exit_code=1,
                )
            if lifetime == BASH_LIFETIME_RUNTIME and not run_in_background:
                error = (
                    "BASH_INVALID_LIFETIME: lifetime='runtime' requires "
                    "run_in_background=true."
                )
                return BashOutputResult(
                    success=False,
                    error=error,
                    stdout="",
                    stderr=error,
                    exit_code=1,
                )
            if len(command) > MAX_BASH_COMMAND_CHARS:
                error = (
                    "BASH_ARGUMENT_TOO_LARGE: bash.command is "
                    f"{len(command)} characters; limit is {MAX_BASH_COMMAND_CHARS}. "
                    "Do not put generated file bodies, heredocs, or base64 payloads in bash. "
                    "Use ordered write_file chunks for large text artifacts."
                )
                return BashOutputResult(
                    success=False,
                    error=error,
                    stdout="",
                    stderr=error,
                    exit_code=1,
                )
            runtime_syntax_error = detect_invalid_runtime_executable_syntax(command)
            if runtime_syntax_error:
                return BashOutputResult(
                    success=False,
                    error=runtime_syntax_error,
                    stdout="",
                    stderr=runtime_syntax_error,
                    exit_code=1,
                )
            # --- Safety checks ---
            checking_permissions = True
            posix = self.command_is_posix
            # 只实现 check 的宿主适配器不一定暴露策略对象，仍由本次调用捕获的引擎判权。
            policy = getattr(permission_engine, "policy", None)
            skills_dir = self._builtin_skills_dir or getattr(policy, "builtin_skills_dir", None)
            skills_root = Path(skills_dir) if skills_dir else None
            if source_error := builtin_skill_command_write_error(
                command, self.workspace_dir, skills_root,
                environment=self._subprocess_env,
                posix=posix,
            ):
                result = BashOutputResult(
                    success=False, error=source_error, stdout="", stderr=source_error,
                    exit_code=1,
                )
                result._invocation_rejected = True
                return result
            bypass_error = detect_pptx_self_check_bypass(None, command)
            if bypass_error:
                result = BashOutputResult(
                    success=False,
                    error=bypass_error,
                    stdout="",
                    stderr=bypass_error,
                    exit_code=1,
                )
                result._invocation_rejected = True
                return result
            # 仅目标同步命令查询当前会话的技能资源，不缓存可能已失效的路径。
            expert_sync_script = (
                self._pptx_sync_script_provider()
                if self._pptx_sync_script_provider is not None
                and "sync_image_manifest_status.js" in command else None
            )
            image_status_error = detect_pptx_image_status_command_bypass(
                command,
                workspace_dir=self.workspace_dir,
                runtime_env=self._subprocess_env,
                expert_sync_script=expert_sync_script,
                builtin_skills_dir=self._builtin_skills_dir,
                shell_style="posix" if posix else "powershell",
            )
            if image_status_error:
                result = BashOutputResult(
                    success=False,
                    error=image_status_error,
                    stdout="",
                    stderr=image_status_error,
                    exit_code=1,
                )
                result._invocation_rejected = True
                return result

            lark_identity_error = _detect_lark_user_mode_violation(command)
            if lark_identity_error:
                result = BashOutputResult(
                    success=False,
                    error=f"Blocked: {lark_identity_error}\nCommand: {command}",
                    stdout="",
                    stderr=f"Blocked: {lark_identity_error}",
                    exit_code=1,
                )
                result._invocation_rejected = True
                return result

            dingtalk_workspace_error = _detect_dingtalk_workspace_violation(command, posix=posix)
            if dingtalk_workspace_error:
                result = BashOutputResult(
                    success=False,
                    error=f"Blocked: {dingtalk_workspace_error}\nCommand: {command}",
                    stdout="",
                    stderr=f"Blocked: {dingtalk_workspace_error}",
                    exit_code=1,
                )
                result._invocation_rejected = True
                return result

            obsidian_cli_error = _detect_obsidian_cli_violation(command, posix=posix)
            if obsidian_cli_error:
                result = BashOutputResult(
                    success=False,
                    error=f"Blocked: {obsidian_cli_error}\nCommand: {command}",
                    stdout="",
                    stderr=f"Blocked: {obsidian_cli_error}",
                    exit_code=1,
                )
                result._invocation_rejected = True
                return result

            denied = await asyncio.to_thread(
                bash_chat_mutation_error, command, Path(self.workspace_dir or "."), posix=posix,
            )
            if denied is not None:
                error = denied.error
                result = BashOutputResult(
                    success=False, error=error, stdout="", stderr=error, exit_code=1,
                )
                result._invocation_rejected = True
                return result

            # 1. Only an explicitly trusted full-access session may bypass the
            # approval prompt. Hard product blocks above and deletion backups remain.
            if not allow_full_access:
                from .control_paths import command_control_write_error
                control_error = command_control_write_error(
                    command, Path(self.workspace_dir or "."), environment=self._subprocess_env, posix=posix,
                )
                if control_error:
                    result = BashOutputResult(success=False, error=control_error, stdout="", stderr=control_error, exit_code=1)
                    result._invocation_rejected = True
                    return result
            danger_reason = detect_dangerous_command(
                command,
                trusted_executable_references=trusted_runtime_executable_references(
                    self._subprocess_env
                ),
                environment=self._subprocess_env,
                posix=posix,
            )
            if danger_reason:
                if self._skill_scratch_dir is None:
                    scratch_root = (self._subprocess_env or {}).get(SKILL_SCRATCH_ENV)
                else:
                    prepared = self._skill_scratch_dir.prepared
                    scratch_root = prepared.path if prepared is not None else None
                if is_safe_scratch_cleanup(command, scratch_root, posix=posix):
                    danger_reason = None
            owned_cleanup_targets = (
                self.owned_file_cleanup.targets(command, posix=posix)
                if danger_reason == "rm: removes files/directories" else []
            )
            if owned_cleanup_targets:
                danger_reason = None
            if danger_reason:
                if (
                    not bypass_dangerous_command_approval
                    and not self._has_safety_approval(command, danger_reason)
                ):
                    result = BashOutputResult(
                        success=False,
                        error=(
                            f"Dangerous command requires approval: {danger_reason}. "
                            f"Command: {command}"
                        ),
                        stdout="",
                        stderr=f"Approval required: {danger_reason}",
                        exit_code=-1,
                        permission_request=_dangerous_command_permission_request(
                            command,
                            danger_reason,
                        ),
                    )
                    result._invocation_rejected = True
                    return result
            # 2. Scope control (capability-based or legacy)
            permission_env = {
                **(os.environ if self._subprocess_env is None else self._subprocess_env),
                "PWD": str(self.workspace_dir or Path.cwd()),
            }
            if self._skill_scratch_dir is not None:
                permission_env = {
                    **(permission_env if permission_env is not None else os.environ),
                    SKILL_SCRATCH_ENV: str(self._skill_scratch_dir.path),
                }
            if permission_engine:
                from .permissions import (
                    FILESYSTEM_READ,
                    FILESYSTEM_WRITE,
                    _SYSTEM_ROOT_NOISE,
                    expand_inline_shell_path_variables,
                    extract_absolute_paths,
                    extract_relative_shell_paths,
                )

                permission_command = expand_inline_shell_path_variables(
                    command,
                    environment=permission_env,
                    posix=posix,
                )
                escape_reason = detect_scope_escape(
                    permission_command,
                    workspace_dir=self.scope_root_dir,
                    environment=permission_env,
                    posix=posix,
                )

                abs_paths = extract_absolute_paths(
                    permission_command,
                    environment=permission_env,
                    posix=posix,
                )
                # Keep original quotes and assignment order for operand roles.
                # The legacy absolute-path scan rewrites variable references
                # without preserving the shell's expansion context.
                relative_paths = extract_relative_shell_paths(
                    command, self.workspace_dir, environment=permission_env, posix=posix,
                    skills_root=skills_root,
                )
                log.debug(
                    "bash/perm/extracted paths=%s reason=%s cmd=%r",
                    abs_paths, escape_reason, redact_diagnostic_text(command)[:200],
                    extra={"permission_diagnostic": True},
                )

                # CONSERVATIVE: if an escape pattern has no extractable path,
                # deny it rather than silently allowing an unverifiable command.
                if escape_reason and not abs_paths and all(
                    path in _SYSTEM_ROOT_NOISE for path in relative_paths
                ):
                    result = BashOutputResult(
                        success=False,
                        error=(
                            f"Command blocked (phase 1 permission engine): {escape_reason}. "
                            f"Cannot verify path permissions for this command pattern. "
                            f"Use absolute paths or request broader access."
                        ),
                        stdout="",
                        stderr=f"Blocked: {escape_reason}",
                        exit_code=1,
                    )
                    result._invocation_rejected = True
                    return result

                for p in dict.fromkeys([*abs_paths, *relative_paths]):
                    # Classify each concrete path separately. A redirect to
                    # another path (or 2>&1) must not make this path writable.
                    cap = (
                        FILESYSTEM_WRITE
                        if (
                            relative_paths[p] if p in relative_paths
                            else _path_requires_write_permission(permission_command, p, posix=posix)
                        )
                        else FILESYSTEM_READ
                    )
                    # A repaired managed executable may need a fresh content
                    # fingerprint. Only the check runs in this disk worker;
                    # cancellation must never leave command execution behind.
                    decision = await asyncio.to_thread(
                        permission_engine.check,
                        capability=cap,
                        resource={"path": p},
                        tool_name="bash",
                    )
                    if not decision.allowed:
                        log.warning(
                            "bash/perm/denied path=%s cap=%s extracted=%s cmd=%r",
                            p, cap, abs_paths, redact_diagnostic_text(command)[:200],
                            extra={"permission_diagnostic": True},
                        )
                        extracted_summary = (
                            f" Extracted paths from command: {abs_paths}."
                            if len(abs_paths) > 1
                            else ""
                        )
                        result = BashOutputResult(
                            success=False,
                            error=(decision.reason or "Permission denied") + extracted_summary,
                            stdout="",
                            stderr=decision.reason or "Permission denied",
                            exit_code=1,
                            permission_request=decision.permission_request,
                        )
                        result._invocation_rejected = True
                        return result
            elif not allow_full_access:
                from .permissions import extract_relative_shell_paths

                escape_reason = detect_scope_escape(
                    command,
                    workspace_dir=self.scope_root_dir,
                    environment=permission_env,
                    posix=posix,
                )
                boundary = Path(self.scope_root_dir or Path.cwd()).resolve()
                for path in extract_relative_shell_paths(
                    command, self.workspace_dir, environment=permission_env, posix=posix,
                ):
                    if not Path(path).resolve().is_relative_to(boundary):
                        escape_reason = "relative path is outside workspace"
                        break
                if escape_reason:
                    result = BashOutputResult(
                        success=False,
                        error=(
                            f"Command blocked: {escape_reason}. "
                            f"Tools are restricted to workspace ({self.scope_root_dir}). "
                            f"Set 'allow_full_access: true' in config to allow full system access."
                        ),
                        stdout="",
                        stderr=f"Blocked: {escape_reason}",
                        exit_code=-1,
                    )
                    result._invocation_rejected = True
                    return result

            # --- End safety checks ---
            checking_permissions = False
            if temporary_files or owned_cleanup_targets:
                if permission_engine:
                    from .permissions import FILESYSTEM_WRITE
                    paths = owned_cleanup_targets + [
                        self.owned_file_cleanup.path(value) for value in (temporary_files or [])
                    ]
                    for path in paths:
                        decision = permission_engine.check(
                            capability=FILESYSTEM_WRITE, resource={"path": str(path)}, tool_name="bash",
                        )
                        if not decision.allowed:
                            result = BashOutputResult(
                                success=False, error=decision.reason or "Permission denied",
                                stdout="", stderr=decision.reason or "Permission denied", exit_code=1,
                                permission_request=decision.permission_request,
                            )
                            result._invocation_rejected = True
                            return result
            if temporary_files:
                reservations = self.owned_file_cleanup.reserve(temporary_files)

            # Consume the one-shot approval only after every other permission
            # gate has passed. Otherwise a filesystem denial between approval
            # and execution would discard the user's decision and prompt for
            # the same dangerous command again on the next retry.
            if danger_reason:
                if not bypass_dangerous_command_approval:
                    self._consume_safety_approval(command, danger_reason)
                # Backups also belong after scope authorization; probing or
                # copying an out-of-scope target before filesystem approval
                # would cross the very boundary being enforced.
                if "rm" in command or "rmdir" in command:
                    for target in extract_rm_targets(command, self.workspace_dir, posix=posix):
                        backup_file(target)

            # Validate timeout against the configured foreground bounds.
            if timeout is None or timeout < 1:
                timeout = self.default_timeout_seconds
            elif timeout > self.max_timeout_seconds:
                timeout = self.max_timeout_seconds

            if tool_cancellation_requested():
                error = "Command cancelled before launch."
                return BashOutputResult(
                    success=False, error=error, stdout="", stderr=error, exit_code=-1,
                )

            if run_in_background:
                # Background execution: Create isolated process
                bash_id = str(uuid.uuid4())[:8]

                process = await self._create_subprocess(command, merge_stderr=True)

                # Create background shell and add to manager
                bg_shell = BackgroundShell(
                    bash_id=bash_id,
                    command=command,
                    process=process,
                    start_time=time.monotonic(),
                    owner_id=self.process_owner_id,
                    lifetime=lifetime,
                )
                BackgroundShellManager.add(bg_shell)

                # Start monitoring task
                await BackgroundShellManager.start_monitor(bash_id)
                self._started_background_shell = True

                return self._background_started(bg_shell)

            else:
                # Foreground execution: Create isolated process
                process = await self._create_subprocess(command, merge_stderr=False)

                control = current_tool_run_control()
                turn_context = current_tool_turn_context()
                if turn_context is not None and turn_context.is_subagent:
                    control = None
                background_requested = asyncio.Event()
                output: list[tuple[int, bytes]] = []
                adopted = None
                wait_background = None
                foreground_scope = None

                async def capture(stream, channel: int) -> None:
                    while chunk := await stream.read(_BACKGROUND_READ_CHUNK_BYTES):
                        if adopted is None:
                            output.append((channel, chunk))
                        else:
                            adopted._output.append(chunk)

                async def read_both() -> tuple[bytes, bytes]:
                    readers = [asyncio.create_task(capture(stream, channel))
                               for channel, stream in ((1, process.stdout), (2, process.stderr))]
                    try:
                        await asyncio.gather(*readers)
                    finally:
                        for reader in readers:
                            if not reader.done():
                                reader.cancel()
                        await asyncio.gather(*readers, return_exceptions=True)
                    await process.wait()
                    return tuple(b"".join(chunk for kind, chunk in output if kind == channel)
                                 for channel in (1, 2))

                communicate_task = asyncio.create_task(read_both() if control is not None else process.communicate())
                deadline = time.monotonic() + timeout
                # move 在宿主任务中执行，必须查询这次工具调用自己的取消状态。
                is_cancelled = current_tool_cancel_checker()

                def move() -> bool:
                    nonlocal adopted, reservations
                    if (adopted is not None or communicate_task.done() or (is_cancelled is not None and is_cancelled())
                            or process.returncode is not None or time.monotonic() >= deadline):
                        return False
                    shell = BackgroundShell(
                        bash_id=str(uuid.uuid4())[:8], command=command, process=process,
                        start_time=time.monotonic(), owner_id=self.process_owner_id, lifetime=BASH_LIFETIME_RUNTIME,
                    )
                    for _, chunk in output:
                        shell._output.append(chunk)
                    output.clear()
                    background_reservations = reservations

                    def finish_background(exit_code):
                        if exit_code == 0:
                            self.owned_file_cleanup.finish(background_reservations)
                        self.owned_file_cleanup.discard_empty(background_reservations)

                    BackgroundShellManager.add(shell)
                    adopted = shell
                    reservations = {}
                    BackgroundShellManager._start_monitor(
                        shell.bash_id, adopted_reader=communicate_task, on_finish=finish_background,
                    )
                    self._started_background_shell = True
                    background_requested.set()
                    return True

                try:
                    if control is not None:
                        foreground_scope = control.own_foreground_command(move)
                        foreground_scope.__enter__()
                        wait_background = asyncio.create_task(background_requested.wait())
                    resource_error: str | None = None
                    while not communicate_task.done() and adopted is None:
                        if tool_cancellation_requested():
                            # The finally block reaps the foreground tree before the
                            # tool returns. Earlier external effects may still exist.
                            error = "Foreground command interrupted. Verify any partial effects before retrying."
                            return BashOutputResult(
                                success=False, error=error, stdout="", stderr=error, exit_code=-1,
                            )
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        waits = (communicate_task, wait_background) if (
                            wait_background is not None and not background_requested.is_set()
                        ) else (communicate_task,)
                        finished, _ = await asyncio.wait(
                            waits, timeout=min(_FOREGROUND_RESOURCE_POLL_SECONDS, remaining),
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if not finished:
                            rss_bytes = self._process_tree_rss_bytes(process)
                            if (
                                rss_bytes is not None
                                and rss_bytes > _FOREGROUND_PROCESS_TREE_MEMORY_LIMIT_BYTES
                            ):
                                resource_error = (
                                    "BASH_RESOURCE_LIMIT: command process tree exceeded "
                                    f"{_FOREGROUND_PROCESS_TREE_MEMORY_LIMIT_BYTES // (1024 ** 2)} MiB RSS; "
                                    "it was stopped to protect the client. Preserve existing artifacts, "
                                    "fix or skip this step, and continue with a warning."
                                )
                                break
                    if adopted is not None:
                        return self._background_started(adopted)
                    if resource_error is not None or not communicate_task.done():
                        # 统一在 finally 先注销转后台入口，再回收进程树和读取任务。
                        error_msg = resource_error or (
                            f"Command timed out after {timeout} seconds and its process "
                            "tree was stopped. Preserve existing artifacts, skip or fix "
                            "this step, and continue with a warning when possible."
                        )
                        return BashOutputResult(
                            success=False,
                            error=error_msg,
                            stdout="",
                            stderr=error_msg,
                            exit_code=-1,
                        )
                    stdout, stderr = communicate_task.result()

                    # Decode output
                    stdout_text = stdout.decode("utf-8", errors="replace")
                    stderr_text = stderr.decode("utf-8", errors="replace")

                    original_stdout_chars = len(stdout_text)
                    original_stderr_chars = len(stderr_text)
                    complete_content = _format_bash_result_content(
                        stdout_text,
                        stderr_text,
                        exit_code=process.returncode or 0,
                    )
                    stdout_text, stderr_text, dropped = _truncate_bash_streams(
                        stdout_text, stderr_text
                    )
                    raw_output: dict | None = None
                    if dropped:
                        raw_output = {
                            "dropped_chars": dropped,
                            "original_stdout_chars": original_stdout_chars,
                            "original_stderr_chars": original_stderr_chars,
                            "streams_combined": True,
                            "max_output_chars": MAX_BASH_OUTPUT_CHARS,
                        }
                        log.warning(
                            "bash/output_truncated command=%r dropped=%d stdout_chars=%d stderr_chars=%d",
                            redact_diagnostic_text(command)[:120], dropped, original_stdout_chars, original_stderr_chars,
                        )

                    # Create result (content auto-formatted by model_validator)
                    outcome = None
                    if not original_stderr_chars and posix:
                        outcome = _query_exit_outcome(command, process.returncode, stderr_text)
                    is_success = process.returncode == 0 or outcome is not None
                    if outcome:
                        raw_output = {**(raw_output or {}), "command_outcome": outcome}
                    if is_success:
                        self.owned_file_cleanup.finish(reservations)
                    error_msg = None
                    if not is_success:
                        error_msg = f"Command failed with exit code {process.returncode}"
                        if stdout_text or stderr_text:
                            # Failed tool messages use ``error`` in model history.
                            # Preserve both streams, including short diff/patch
                            # output, within the existing diagnostic budget.
                            diagnostic, _ = _truncate_bash_output(
                                _format_bash_result_content(stdout_text, stderr_text),
                                "error context", limit=8_000,
                            )
                            error_msg += f"\n{diagnostic.strip()}"

                    return BashOutputResult(
                        success=is_success,
                        error=error_msg,
                        stdout=stdout_text,
                        stderr=stderr_text,
                        exit_code=process.returncode or 0,
                        raw_output=raw_output,
                        persistence_content=complete_content if dropped else None,
                    )

                finally:
                    if foreground_scope is not None:
                        foreground_scope.__exit__(None, None, None)
                    if wait_background is not None:
                        wait_background.cancel()
                    if adopted is None:
                        if (process.returncode is None or not communicate_task.done()
                                or getattr(process, "_box_agent_windows_job", None)):
                            await self._cleanup_foreground_process(process, communicate_task)

        except Exception as e:
            if checking_permissions and isinstance(e, (OSError, RuntimeError, ValueError)):
                error = "Access denied: cannot verify shell path permissions"
                result = BashOutputResult(success=False, error=error, stdout="", stderr=error, exit_code=-1)
                result._invocation_rejected = True
                return result
            return BashOutputResult(
                success=False,
                error=str(e),
                stdout="",
                stderr=str(e),
                exit_code=-1,
            )
        finally:
            self.owned_file_cleanup.discard_empty(reservations)



async def run_foreground_command(
    command: str, *, cwd: str | Path, timeout: float,
    sandbox_venv_path: str | None = None,
    runtime_env: dict[str, str] | None = None,
) -> tuple[int | None, str, bool]:
    """直接执行命令，合并输出并在超时或取消时回收进程树。"""
    runner = _ShellProcessRunner()
    runner._init_shell_process(str(cwd), sandbox_venv_path, runtime_env, None)
    process = await runner._create_subprocess(command, merge_stderr=True)
    chunks: list[bytes] = []

    async def read_output() -> None:
        while data := await process.stdout.read(65536):
            chunks.append(data)

    reader = asyncio.create_task(read_output())
    waiter = asyncio.create_task(process.wait())

    terminated = False

    async def stop_and_drain() -> None:
        nonlocal terminated
        deadline = asyncio.get_running_loop().time() + 2.0
        await runner._terminate_process_tree(process, wait_after_kill=False)
        terminated = True
        try:
            remaining = max(0.0, deadline - asyncio.get_running_loop().time())
            await asyncio.wait_for(asyncio.shield(reader), timeout=remaining)
        except asyncio.TimeoutError:
            # StreamReader 没有公开的关闭接口；关闭对应子进程管道传输。
            process._transport.get_pipe_transport(1).close()
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        remaining = max(0.0, deadline - asyncio.get_running_loop().time())
        _, pending = await asyncio.wait({waiter}, timeout=remaining)
        if pending:
            process._transport.close()
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
        else:
            waiter.result()

    async def finish_cleanup() -> None:
        cleanup = asyncio.create_task(stop_and_drain())
        cancellation = None
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError as error:
                cancellation = error
        cleanup.result()
        if cancellation is not None:
            raise cancellation

    timed_out = False
    try:
        await asyncio.wait_for(
            asyncio.gather(asyncio.shield(reader), asyncio.shield(waiter)), timeout=timeout,
        )
    except asyncio.TimeoutError:
        timed_out = True
        await finish_cleanup()
    except asyncio.CancelledError:
        await finish_cleanup()
        raise
    finally:
        if not terminated and getattr(process, "_box_agent_windows_job", None):
            await runner._kill_process_tree(process)

    return (None if timed_out else process.returncode, b"".join(chunks).decode("utf-8", errors="replace"), timed_out)


@dataclass(frozen=True, slots=True)
class _BackgroundPollState:
    key: tuple[Any, ...]
    cursor: tuple[int, int]
    status: tuple[str, int | None, str | None]
    filter_str: str | None
    empty_count: int


class BashOutputTool(Tool):
    """Retrieve output from background bash shells."""

    max_result_size_chars = math.inf

    def __init__(self, process_owner_id: str | None = None):
        self.process_owner_id = process_owner_id
        self._poll_state: _BackgroundPollState | None = None

    def _record_poll(self, shell: BackgroundShell, filter_str: str | None, *, had_unread_bytes: bool) -> int:
        context = current_tool_turn_context()
        key = (self.process_owner_id, context.session_id if context else "",
               context.turn_id if context else "", shell.bash_id, id(shell))
        cursor = (shell._output.received_bytes, shell._output.consumed_bytes)
        status = (shell.status, shell.exit_code, shell.output_error)
        previous = self._poll_state
        if shell.status != "running" or shell.output_error is not None:
            count = 0
        elif previous is None or previous.key != key or previous.filter_str != filter_str:
            count = 0 if had_unread_bytes else 1
        elif cursor != previous.cursor or status != previous.status:
            count = 0
        else:
            count = previous.empty_count + 1
        self._poll_state = _BackgroundPollState(key, cursor, status, filter_str, count)
        return count

    @property
    def name(self) -> str:
        return "bash_output"

    @property
    def description(self) -> str:
        return """Retrieves output from a running or completed background bash shell.

        - Takes a bash_id parameter identifying the shell
        - Always returns only new output since the last check
        - Returns stdout and stderr output along with shell status
        - Supports optional regex filtering to show only lines matching a pattern
        - Use this tool when you need to monitor or check the output of a long-running shell
        - Shell IDs can be found using the bash tool with run_in_background=true
        - A `turn` shell is reclaimed when its turn ends; active or unread `runtime` shells remain available until bash_kill or Box-Agent exit
        - Already read output is released; unread output remains available, spilling to a temporary file when large
        - Fully consumed, completed shell history is limited to 128 records per runtime; expired IDs return Shell not found

        Process status values:
          - "running": Still executing
          - "completed": Finished successfully
          - "failed": Finished with error
          - "terminated": Was terminated
          - "error": Error occurred

        Example: bash_output(bash_id="abc12345")"""

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "bash_id": {
                    "type": "string",
                    "description": "The ID of the background shell to retrieve output from. Shell IDs are returned when starting a command with run_in_background=true.",
                },
                "filter_str": {
                    "type": "string",
                    "description": "Optional regular expression to filter the output lines. Only lines matching this regex will be included in the result. Any lines that do not match will no longer be available to read.",
                },
            },
            "required": ["bash_id"],
        }

    async def execute(
        self,
        bash_id: str,
        filter_str: str | None = None,
    ) -> BashOutputResult:
        """Retrieve output from background shell.

        Args:
            bash_id: The unique identifier of the background shell
            filter_str: Optional regex pattern to filter output lines

        Returns:
            BashOutputResult with shell output including stdout, stderr, status, and success flag
        """

        try:
            # Let the existing reader publish bytes/status; never wait for new output.
            await asyncio.sleep(0)
            # Get background shell from manager
            bg_shell = BackgroundShellManager.get(bash_id, self.process_owner_id)
            if not bg_shell:
                available_ids = BackgroundShellManager.get_available_ids(
                    self.process_owner_id
                )
                return BashOutputResult(
                    success=False,
                    error=f"Shell not found: {bash_id}. Available: {available_ids or 'none'}",
                    stdout="",
                    stderr="",
                    exit_code=-1,
                )

            had_unread_bytes = bg_shell._output.size > 0
            new_lines = bg_shell.get_new_output(filter_pattern=filter_str)
            result = _background_output_result(bg_shell, "\n".join(new_lines))
            empty_count = self._record_poll(bg_shell, filter_str, had_unread_bytes=had_unread_bytes)
            if empty_count == 3:
                result.content = _BACKGROUND_NO_PROGRESS_GUIDANCE
            elif empty_count > 3:
                result.content = _BACKGROUND_NO_PROGRESS_RECEIPT
            BackgroundShellManager._prune_completed()
            return result

        except Exception as e:
            return BashOutputResult(
                success=False,
                error=f"Failed to get bash output: {str(e)}",
                stdout="",
                stderr=str(e),
                exit_code=-1,
            )


class BashKillTool(Tool):
    """Terminate a running background bash shell."""

    max_result_size_chars = math.inf

    def __init__(self, process_owner_id: str | None = None):
        self.process_owner_id = process_owner_id

    @property
    def name(self) -> str:
        return "bash_kill"

    @property
    def description(self) -> str:
        return """Kills a running background bash shell by its ID.

        - Takes a bash_id parameter identifying the shell to kill
        - Attempts graceful termination (SIGTERM) first, then forces (SIGKILL) if needed
        - Returns the final status and any remaining output before termination
        - Cleans up all resources associated with the shell
        - Use this tool when you need to terminate a long-running shell
        - Shell IDs can be found using the bash tool with run_in_background=true
        - Both `turn` and `runtime` shells remain explicitly stoppable by their owning session

        Example: bash_kill(bash_id="abc12345")"""

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "bash_id": {
                    "type": "string",
                    "description": "The ID of the background shell to terminate. Shell IDs are returned when starting a command with run_in_background=true.",
                },
            },
            "required": ["bash_id"],
        }

    async def execute(self, bash_id: str) -> BashOutputResult:
        """Terminate a background shell process.

        Args:
            bash_id: The unique identifier of the background shell to terminate

        Returns:
            BashOutputResult with termination status and remaining output
        """

        try:
            bg_shell = await BackgroundShellManager.terminate(
                bash_id, self.process_owner_id, preserve_output=True,
            )
            return _background_output_result(bg_shell, "\n".join(bg_shell._output.take_lines(consume=False)))

        except ValueError as e:
            # Shell not found
            available_ids = BackgroundShellManager.get_available_ids(
                self.process_owner_id
            )
            return BashOutputResult(
                success=False,
                error=f"{str(e)}. Available: {available_ids or 'none'}",
                stdout="",
                stderr=str(e),
                exit_code=-1,
            )
        except Exception as e:
            return BashOutputResult(
                success=False,
                error=f"Failed to terminate bash shell: {str(e)}",
                stdout="",
                stderr=str(e),
                exit_code=-1,
            )
