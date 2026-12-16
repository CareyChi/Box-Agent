"""Terminal commands that call the existing session and capability services."""

from __future__ import annotations

import getpass
import asyncio
import argparse
import json
import shlex
import sys
import os
import re
from contextlib import nullcontext
from copy import copy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4
from urllib.parse import urlsplit

import yaml

from box_agent.api import ControlCommand
from box_agent.cli_input import (
    KEYBINDINGS,
    ModelSelection,
    SEND_QUEUED_NOW,
    _context_remaining,
    file_reference,
    format_footer_line,
    prepare_input,
)
from box_agent.cli_panels import (
    CONFIG_KEYS,
    EXPORT_CHOICES,
    THEMES,
    UsageAccumulator,
    config_rows,
    SUMMARY_MODEL_LABELS,
    context_view,
    copy_receipt,
    interactive_panels,
    stats_lines,
    status_lines,
    theme_choices,
    usage_lines,
)
from box_agent.cli_settings import (
    COMPACT_MODES,
    EDITOR_MODES,
    NOTIFICATION_CHANNELS,
    PERMISSION_MODES,
    TUI_MODES,
    CLISettings,
    SettingsActivation,
    cyclable_permission_modes as _cyclable_permission_modes,
    declared_values,
    setting_key,
    switch_permission_mode,
    validate_settings,
)
from box_agent.cli_renderer import visible_command
from box_agent.cli_screen import suspend_screen
from box_agent.runtime import invoke_tool_with_permissions
from box_agent.terminal_commands import COMMANDS, canonical_command, command_entries, command_label, split_command


_CONTEXT_SETTINGS = ("auto_compact", "compact_mode", "compact_threshold", "token_budget")

_INLINE_CONFIG_ENUMS = frozenset({
    "agent", "permission_mode", "default_permission_mode", "execution_profile", "theme",
    "compact_mode", "summary_model", "tui", "editor_mode", "notification_channel",
})


def _step_config_value(values: list[str], current: str | None, direction: int) -> str | None:
    if len(values) < 2:
        return None
    if current not in values:
        return values[0 if direction > 0 else -1]
    return values[(values.index(current) + direction) % len(values)]


WORKFLOWS = {
    "/review": "Review the current workspace changes. Identify concrete correctness, behavior, security and maintainability issues with file references and reproducible evidence. Report findings without editing files unless asked.",
    "/security-review": "Review the selected code or current changes for exploitable security issues. Trace trust boundaries, permissions and data flow, and report concrete evidence and impact without editing files unless asked.",
    "/commit": "Inspect git status and the relevant diff, verify the requested changes, stage only the task's files, and create a descriptive local commit. Preserve unrelated work. Do not push unless the user explicitly requests it.",
    "/test": "Identify and run the relevant tests for this project and report actual commands, results and failures.",
    "/lint": "Identify and run the project's configured linter. Report concrete output and fix issues only when requested.",
    "/build": "Identify and run the project's documented build command. Report the resulting artifacts and any failures.",
    "/explain": "Read the selected code and explain its behavior, design and important tradeoffs with precise source references.",
    "/fix": "Investigate and fix the described issue. Reproduce it where practical, implement a focused correction and verify the resulting behavior.",
    "/refactor": "Read the relevant code and refactor the requested area while preserving observable behavior. Run the relevant verification and explain the changes.",
    "/docs": "Inspect the project and create or update the requested documentation. Keep commands and descriptions consistent with the actual implementation.",
    "/pr": "Prepare a reviewable pull request draft for the current changes. Inspect repository guidance, git status, branch and the relevant base diff. Draft a clear title and Markdown body covering the concrete problem, changes, actual verification, and remaining limitations with source evidence. Follow an existing PR template where present. Save the completed draft as a Markdown file in the workspace and report its path. Do not create, submit or publish a remote pull request or push commits unless the user explicitly requests that separate action.",
    "/issue": "Investigate the described issue and prepare a reviewable issue draft. Inspect relevant code, existing issue templates and reproducible evidence. Write a clear title, environment, minimal reproduction, expected and observed behavior, impact, and supporting logs or source references. State which claims were reproduced and which remain unverified. Save the completed draft as a Markdown file in the workspace and report its path. Do not submit or publish a remote issue unless the user explicitly requests that separate action.",
}


@dataclass(frozen=True)
class CommandOutcome:
    handled: bool = True
    prompt: str | None = None
    resume: str | None = None
    config_file: Path | None = None
    workspace: Path | None = None
    exit: bool = False
    command_invocation: dict[str, Any] | None = None
    explicit_skill_invocation: bool = False
    settings_reopen: SettingsReopen | None = None
    replay_history: bool = False
    reload_tools: bool = False


@dataclass(frozen=True)
class PendingTerminalState:
    session_id: str
    workspace: Path
    queued: tuple[str, ...]
    attachments: tuple[str, ...]
    draft: str
    last_prompt: str | None
    last_attachments: tuple[str, ...]
    reopen_notice: str | None = None


@dataclass
class SettingsReopen:
    activation: SettingsActivation
    session_id: str
    workspace: Path
    sessions: Any
    previous_metadata: dict[str, Any]
    pending_input: PendingTerminalState | None = None
    settled: bool = False
    _metadata_events: dict[int, dict[str, Any]] = field(default_factory=dict, repr=False)

    _keys = ("model", "model_profile_revision", "effort", "model_reset_pending")

    def _changed_metadata(self, log) -> set[str]:
        from .settings_store import SettingsConflictError

        if not self._metadata_events:
            return set()
        events = log.events
        for seq, event in self._metadata_events.items():
            if seq >= len(events) or events[seq] != event:
                raise SettingsConflictError("Session model settings no longer belong to this reset; newer metadata kept")
        changed = {key for event in events[min(self._metadata_events):]
                   if event["type"] == "cli/metadata" and event["seq"] not in self._metadata_events
                   for key in self._keys if key in event["data"]}
        if changed.intersection({"model", "model_profile_revision"}):
            changed.update(("model", "model_profile_revision"))
        return changed

    def check_metadata(self, log) -> None:
        from .settings_store import SettingsConflictError

        if self._changed_metadata(log):
            raise SettingsConflictError("Session model settings changed while reopening; newer metadata kept")

    def record_metadata(self, log, values: dict[str, Any]) -> None:
        self.check_metadata(log)
        start = log.event_count
        self.sessions.record_metadata(log, values)
        self._metadata_events.update({
            event["seq"]: event for event in log.events[start:]
            if event["type"] == "cli/metadata" and any(key in event["data"] for key in self._keys)
        })

    def commit(self) -> None:
        self.activation.commit()
        self.settled = True

    def _restore_metadata(self, log) -> None:
        from .settings_store import SettingsConflictError

        changed = self._changed_metadata(log)
        self.sessions.record_metadata(log, {
            key: self.previous_metadata.get(key) for key in self._keys if key not in changed
        })
        if changed:
            raise SettingsConflictError("Session model settings changed while reopening; newer metadata kept")

    def rollback(self, *, log=None) -> None:
        if self.settled:
            return
        failures = []
        try:
            if log is None:
                owned_log = self.sessions.open(self.session_id, cwd=self.workspace)
                try:
                    self._restore_metadata(owned_log)
                finally:
                    owned_log.close()
            else:
                self._restore_metadata(log)
        except BaseException as error:
            failures.append(error)
        try:
            self.activation.rollback()
        except BaseException as error:
            failures.append(error)
        self.settled = True
        if failures:
            failures[0].settings_cleanup_errors = tuple(failures)
            raise failures[0]

    async def arollback(self, error: BaseException, *, log=None) -> None:
        from .cli_settings import _settle_settings_rollback

        try:
            await _settle_settings_rollback(lambda: self.rollback(log=log), error)
        except BaseException as cleanup_error:
            cleanup_error.settings_reopen = self
            raise


@dataclass(frozen=True)
class FreshConversation:
    """同一工作区内新建会话时，可以跨会话交接的终端状态。"""

    command: str
    settings: dict[str, Any]
    sandbox_id: str | None
    account: tuple[int, str] | None


class SessionSwitch(Exception):
    def __init__(self, session_id: str, config_file: Path | None = None, workspace: Path | None = None,
                 *, previous_session=None, settings_reopen: SettingsReopen | None = None,
                 replay_history: bool = False, fresh: FreshConversation | None = None,
                 reload_tools: bool = False) -> None:
        self.reload_tools = reload_tools
        self.fresh = fresh
        self.session_id = session_id
        self.replay_history = replay_history
        self.config_file = config_file
        self.workspace = workspace
        self.pending_input: PendingTerminalState | None = None
        self.permission_mode: str | None = None
        self.settings_reopen = settings_reopen
        self.project_services = None
        self.extra_allowed_directories = ()
        self.same_session = (
            previous_session is not None and previous_session.agent.session_id == session_id
            and (workspace is None or workspace.resolve() == previous_session.agent.workspace_dir.resolve())
        )
        if self.same_session:
            from .session_control import project_service_snapshot
            from .terminal_directories import session_directories
            self.project_services = project_service_snapshot(previous_session)
            self.extra_allowed_directories = session_directories(previous_session)
            previous_session._close_reason = "reconfigure"
        super().__init__(session_id)


def print_value(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def parse_setting(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def parse_settings_assignment(arguments: list[str]) -> tuple[str, Any, str]:
    flags = [value for value in arguments if value in {"--project", "--local"}]
    if len(flags) > 1:
        raise ValueError("--project and --local are mutually exclusive and may appear only once")
    scope = flags[0][2:] if flags else "user"
    if flags and arguments[-1] != flags[0]:
        raise ValueError("Put --project or --local after the setting value")
    values = arguments[:-1] if flags else arguments
    if len(values) < 2:
        raise ValueError("settings set KEY VALUE [--project|--local]")
    return values[0], parse_setting(" ".join(values[1:])), scope


def split_command_arguments(value: str) -> list[str]:
    lexer = shlex.shlex(value, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    if os.name == "nt":
        lexer.escape = ""
    return list(lexer)


def parse_interactive_mcp_arguments(value: str, *, workspace: Path) -> dict[str, Any]:
    from .mcp_configuration import parse_mcp_server_json

    usage = "Usage: /mcp [status|list|get NAME|add NAME JSON|remove NAME|enable NAME|disable NAME|reconnect NAME] [--scope user|project]"
    parts = value.split(maxsplit=2)
    implicit_status = not parts or parts[0] == "--scope"
    action = "status" if implicit_status else parts[0]
    config_text = None
    if action == "add":
        if len(parts) != 3:
            raise ValueError(usage)
        name, payload = parts[1], parts[2]
        if payload.startswith("{"):
            _, end = json.JSONDecoder().raw_decode(payload)
            config_text, options = payload[:end], split_command_arguments(payload[end:])
        else:
            arguments = split_command_arguments(payload)
            if not arguments or not arguments[0].startswith("@"):
                raise ValueError(usage)
            config_text, options = arguments[0], arguments[1:]
    else:
        arguments = split_command_arguments(value)
        arity = {"status": 1, "list": 1, "get": 2, "remove": 2,
                 "enable": 2, "disable": 2, "reconnect": 2}.get(action)
        if implicit_status:
            arity = 0
        if arity is None or arguments and len(arguments) < arity:
            raise ValueError(usage)
        name = arguments[1] if arity == 2 else ""
        options = arguments[arity:]
    scope = "user"
    if options:
        if len(options) != 2 or options[0] != "--scope" or options[1] not in {"user", "project"}:
            raise ValueError(usage)
        scope = options[1]
    return {"action": action, "name": name, "scope": scope,
            "server_config": parse_mcp_server_json(config_text, workspace=workspace)
            if config_text is not None else None}


class _CommandParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message + "\n" + self.format_usage().strip())


async def search_workspace(workspace: Path, args: list[str]) -> dict[str, Any]:
    from box_agent.tools.ripgrep_tool import GlobTool, GrepTool, resolve_ripgrep_executable

    parser = _CommandParser(prog="/teleport", add_help=False)
    parser.add_argument("pattern")
    parser.add_argument("--path", default=".")
    parser.add_argument("--include")
    parser.add_argument("--limit", type=int, default=20)
    selected = parser.parse_args(args)
    if not 1 <= selected.limit <= 200:
        raise ValueError("--limit must be between 1 and 200")
    executable = resolve_ripgrep_executable()
    if executable is None:
        raise ValueError("ripgrep is unavailable; install rg or configure BOX_AGENT_RG")
    configuration = dict(workspace_dir=str(workspace), executable=executable,
                         allow_full_access=False, timeout_seconds=15)
    literal = re.sub(r"([\\*?{}\[\],])", r"\\\1", selected.pattern)
    paths, content = await asyncio.gather(
        GlobTool(**configuration).execute(pattern="{*" + literal + "*,**/*" + literal + "*/**}",
                                          path=selected.path, limit=selected.limit),
        GrepTool(**configuration).execute(pattern=selected.pattern, path=selected.path,
                                          include=selected.include, limit=selected.limit),
    )
    return {"pattern": selected.pattern, "workspace": str(workspace), "path": selected.path,
            "limit": selected.limit,
            "files": paths.raw_output if paths.success else {"error": paths.error},
            "content": content.raw_output if content.success else {"error": content.error},
            "next_query": "Narrow --path DIR or --include GLOB; refine PATTERN, or raise --limit up to 200."}


def last_tool_call(session) -> dict[str, Any]:
    from box_agent.session_history import effective_events

    latest = next(((index, call) for index, message in reversed(list(enumerate(session.agent.messages)))
                   for call in reversed(message.tool_calls or [])), None)
    if latest is None:
        raise ValueError("No tool call remains in the active conversation")
    index, call = latest
    message = next((message for message in reversed(session.agent.messages[index + 1:])
                    if message.role == "tool" and message.tool_call_id == call.id), None)
    result = None
    log = session.agent.session_log
    if message is not None and log is not None:
        result = next((event["data"].get("result") for event in reversed(effective_events(log.events))
                       if event["type"] == "tool/result"
                       and event["data"].get("message", {}).get("tool_call_id") == call.id), None)
    status = ("missing" if message is None else "error" if result and result.get("success") is False
              else "success" if result and result.get("success") is True else "recorded")
    return {"call_id": call.id, "name": call.function.name, "arguments": call.function.arguments,
            "status": status, "result_name": message.name if message is not None else None,
            "output": message.content if message is not None else None,
            "error": result.get("error") if result else None,
            "raw_output": result.get("rawOutput") if result else None}


def extension_arguments(kind: str, args: list[str]):
    parser = _CommandParser(prog="/" + kind, add_help=False)
    parser.add_argument("action", nargs="?", default="list")
    parser.add_argument("target", nargs="?")
    parser.add_argument("--scope", choices=("user", "project"), default="user")
    if kind == "plugins":
        parser.add_argument("--ref")
    return parser.parse_args(args)


async def manage_extension(workspace: Path, kind: str, args: list[str], *, session=None) -> dict[str, Any]:
    from box_agent.terminal_extensions import ExtensionRegistry

    registry = ExtensionRegistry(workspace)
    selected = extension_arguments(kind, args)
    source = selected.target if selected.action == "install" else None
    if source is not None:
        prefix = "git+" if kind == "plugins" and source.startswith("git+") else ""
        location = source[len(prefix):]
        remote = (urlsplit(location).scheme in {"https", "http", "ssh", "git", "file"}
                  or location.startswith("git@")) if kind == "plugins" else False
        if not remote:
            path = Path(location).expanduser()
            source = prefix + str((path if path.is_absolute() else workspace / path).resolve())
    if kind == "plugins":
        if selected.action == "list" and selected.target is None:
            return {"packages": registry.list_plugins()}
        if selected.action == "show" and selected.target:
            return registry.show_plugin(selected.target, scope=selected.scope)
        if selected.action not in {"install", "enable", "disable", "update", "uninstall"} or not selected.target:
            raise ValueError("plugins: list | show NAME | install SOURCE | enable NAME | disable NAME | update NAME | uninstall NAME [--scope user|project] [--ref REF]")
        return await registry.manage_plugin(selected.action, name=selected.target if selected.action != "install" else "",
                                            source=source,
                                            scope=selected.scope, ref=selected.ref, session=session)
    if selected.action not in {"list", "show", "install", "uninstall", "reload"}:
        raise ValueError("skills: list | show NAME | install DIRECTORY | uninstall NAME | reload [--scope user|project]")
    if selected.action in {"show", "install", "uninstall"} and not selected.target:
        raise ValueError("This skill operation requires a name or local directory")
    return await registry.manage_skill(selected.action, name=selected.target if selected.action != "install" else "",
                                       source=source,
                                       scope=selected.scope, session=session)


def _write_yaml_value(path: Path, key: str, value: Any) -> None:
    from box_agent.config import dump_terminal_config

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data[key] = value
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(dump_terminal_config(data), encoding="utf-8")
    temporary.replace(path)


def initialize_project(workspace: Path) -> dict[str, Any]:
    """Create local guidance from declared project scripts without replacing existing files."""
    from box_agent.cli_settings import write_json
    workspace.mkdir(parents=True, exist_ok=True)
    commands = []
    package = workspace / "package.json"
    if package.is_file():
        manifest = json.loads(package.read_text(encoding="utf-8"))
        manager = str(manifest.get("packageManager", "npm")).split("@", 1)[0]
        if manager not in {"npm", "pnpm", "yarn", "bun"}:
            manager = "npm"
        commands.extend(f"{manager} run {name}" for name in ("test", "lint", "build", "typecheck")
                        if name in manifest.get("scripts", {}))
    if (workspace / "Cargo.toml").is_file():
        commands.extend(("cargo test", "cargo check"))
    if (workspace / "go.mod").is_file():
        commands.append("go test ./...")
    if (workspace / "pytest.ini").is_file() or (workspace / "pyproject.toml").is_file():
        declared_pytest = (workspace / "pytest.ini").is_file()
        if (workspace / "pyproject.toml").is_file():
            pyproject = (workspace / "pyproject.toml").read_text(encoding="utf-8")
            declared_pytest |= bool(re.search(r"(?m)^\s*\[tool\.pytest(?:\.ini_options)?\]\s*(?:#.*)?$", pyproject))
        if declared_pytest:
            commands.append("uv run pytest" if (workspace / "uv.lock").is_file() else "python -m pytest")
    settings = workspace / ".box-agent" / "settings.json"
    instructions = workspace / "AGENTS.md"
    created, preserved = [], []
    if settings.exists():
        preserved.append(str(settings.relative_to(workspace)))
    else:
        write_json(settings, {})
        created.append(str(settings.relative_to(workspace)))
    if instructions.exists():
        preserved.append("AGENTS.md")
    else:
        checks = "\n".join(f"- `{command}`" for command in commands)
        body = ("# Project instructions\n\n"
                "Read the relevant project files before changing them. Preserve unrelated work.\n\n"
                "## Verification\n\n" + (checks or "Identify the project-specific verification commands before making changes.")
                + "\n\nRecord the commands actually run and their results. Keep changes focused on the requested task.\n")
        with instructions.open("x", encoding="utf-8") as handle:
            handle.write(body)
        created.append("AGENTS.md")
    return {"workspace": str(workspace), "created": created, "preserved": preserved,
            "detected_checks": commands}


class CommandController:
    # 切换工作区前的信任确认回调；未接入时直接读取目标目录的项目设置（ui.md §5.7）。
    confirm_workspace_trust: Callable[[Path], Any] | None = None
    _reopen_notice: str | None = None

    def __init__(self, *, session, workspace: Path, settings, terminal,
                 renderer, config_path: Path, session_id: str,
                 pending_input: PendingTerminalState | None = None,
                 notify_pending: Callable[[str], None] = print,
                 confirm_workspace_trust: Callable[[Path], Any] | None = None) -> None:
        from box_agent.agent_profiles import AgentRegistry
        from box_agent.session_control import SessionService

        self.session = session
        self.workspace = workspace
        self.settings = settings
        self._picker_efforts: dict[tuple[str, str | None], str | None] = {}
        self.terminal = terminal
        self.renderer = renderer
        self.config_path = config_path
        self.session_id = session_id
        if confirm_workspace_trust is not None:
            self.confirm_workspace_trust = confirm_workspace_trust
        self.registry = AgentRegistry(workspace)
        self.sessions = SessionService()
        self.attachments: list[str] = []
        self.queued: list[str] = []
        self.last_prompt: str | None = None
        self.last_attachments: tuple[str, ...] = ()
        self._todos: list[dict[str, Any]] = []
        self.usage = UsageAccumulator()
        self._context_cache_key = None
        self._context_cache = None
        self._permission_cycle_lock = asyncio.Lock()
        if pending_input is not None:
            if (pending_input.session_id == session_id
                    and pending_input.workspace == workspace.resolve()):
                self.queued = list(pending_input.queued)
                self.attachments = list(pending_input.attachments)
                self.last_prompt = pending_input.last_prompt
                self.last_attachments = pending_input.last_attachments
                terminal.restore_draft(pending_input.draft)
                if pending_input.reopen_notice:
                    notify_pending(pending_input.reopen_notice)
            elif (pending_input.queued or pending_input.attachments
                  or pending_input.draft or pending_input.last_prompt is not None):
                notify_pending("Opened a different session or workspace; cleared "
                               f"{len(pending_input.queued)} queued messages, "
                               f"{len(pending_input.attachments)} pending attachments, and draft/retry state.")

    @staticmethod
    def _report_reopen(text: str) -> str | None:
        """重开前没有下一次重绘；全屏回执只移交给同一会话的新屏。"""
        from .cli_screen import ScreenTranscript

        if isinstance(sys.stdout, ScreenTranscript):
            return text
        print(text)
        return None

    def new_conversation(self, command: str, *, account: tuple[int, str] | None = None) -> SessionSwitch:
        from .tools.jupyter_tool import JupyterSandboxTool

        # 只交接配置，不能复制旧日志的标题、待批计划、目录授权或轮次数据。
        settings = self.settings.to_dict()
        settings["agent_profile"] = self.session.agent_profile.to_dict()
        if settings["permission_mode"] == "full":
            # 新会话从启动参数与用户配置重新确定权限，不沿用临时全权许可。
            settings.pop("permission_mode")
        sandbox = next((tool.session_id for tool in self.session.agent.tools.values()
                        if isinstance(tool, JupyterSandboxTool)), None)
        return SessionSwitch(f"cli-{uuid4().hex}", self.config_path,
                             fresh=FreshConversation(str(command), settings, sandbox, account))

    def take_pending_input(self) -> PendingTerminalState:
        state = PendingTerminalState(
            session_id=self.session_id, workspace=self.workspace.resolve(),
            queued=tuple(self.queued), attachments=tuple(self.attachments),
            draft=self.terminal.take_draft(), last_prompt=self.last_prompt,
            last_attachments=self.last_attachments, reopen_notice=self._reopen_notice,
        )
        self._reopen_notice = None
        self.queued.clear()
        self.attachments.clear()
        self.last_prompt = None
        self.last_attachments = ()
        return state

    @property
    def log(self):
        return self.session.agent.session_log

    def remember(self, **values) -> None:
        updated = validate_settings(values, current=self.settings)
        self.sessions.record_metadata(self.log, values)
        self.settings = updated

    @staticmethod
    def model_settings(result: dict[str, Any]) -> dict[str, Any]:
        return {"model": result["model"], "model_profile_revision": result["profile_revision"],
                "effort": None if result["effort"] == "default" else result["effort"]}

    def remember_model(self, result: dict[str, Any]) -> None:
        self.remember(**self.model_settings(result))

    async def command_filter(self, *, legacy: bool = False) -> Callable[[bool], set[str]]:
        """会话打开时检查本地依赖；补全每次只读取内存中的会话状态。"""

        from shutil import which

        from .custom_commands import load_command_catalog
        from .terminal_utilities import _clipboard_command
        from .tools.ripgrep_tool import resolve_ripgrep_executable

        def local_exclusions() -> set[str]:
            hidden = set()
            if not which("git"):
                hidden.update(("/git", "/diff"))
            if resolve_ripgrep_executable() is None:
                hidden.add("/teleport")
            try:
                _clipboard_command(sys.platform, os.environ)
            except RuntimeError:
                hidden.add("/copy")
            # 例如自定义的 /st 不能在按回车时被联想成 /status；实际提交仍按最新定义解析。
            catalog = load_command_catalog(self.workspace)
            hidden.update("/" + entry.name for entry in catalog.definitions)
            return hidden

        excluded = await asyncio.to_thread(local_exclusions)
        if self.session.skill_loader is not None:
            excluded.update("/" + name.casefold() for name in self.session.skill_loader.list_skills()
                            if "/" + name.casefold() not in COMMANDS)
        if legacy:
            excluded.add("/tui")

        def unavailable(busy: bool) -> set[str]:
            hidden = excluded.copy()
            if not busy:
                hidden.update(("/stop", "/steer"))
                if not self.queued:
                    hidden.add("/queue")
            if self.session.pending_plan_approval is None:
                hidden.update(("/approve", "/deny"))
            if self.last_prompt is None:
                hidden.add("/retry")
            if not self.attachments:
                hidden.update(("/files", "/detach"))
            agent = self.session.agent
            if "sandbox_status" not in agent.tools:
                hidden.update(("/sandbox", "/clear_all"))
            if "plan_read" not in agent.tools:
                hidden.add("/plan")
            if legacy and "todo_read" not in agent.tools:
                hidden.add("/tasks")
            if not any(message.tool_calls for message in reversed(agent.messages)):
                hidden.add("/debug-tool-call")
            if not any(message.role == "assistant" and message.source != "runtime"
                       and message.runtime_kind is None and message.compaction_node is None and message.content
                       for message in reversed(agent.messages)):
                hidden.add("/copy")
            return hidden

        return unavailable

    def choices(self, command: str):
        command = canonical_command(command)
        if command in {"/agent", "/agents"}:
            return [profile.name for profile in self.registry.list()]
        if command == "/model":
            from box_agent.terminal_models import model_completion_ids
            return model_completion_ids(self.session.config, self.session)
        if command == "/effort":
            return [entry["id"] for entry in self._config_options("effort")[1]]
        return {
            "/permissions": [*PERMISSION_MODES, *(f"default {mode}" for mode in PERMISSION_MODES)],
            "/context": ["all", "auto on", "auto off", "threshold ", "budget "],
            "/mcp": ["list", "status", "add ", "remove ", "enable ", "disable ", "reconnect "],
            "/session": ["list", "new", "use ", "rename ", "fork", "rewind", "export ", "exists ", "delete ", "trash", "restore ", "purge "],
            "/rewind": ["list", "code", "conversation", "both"],
            "/skills": ["list", "show ", "reload", "install ", "uninstall ", "use "],
            "/hooks": ["list", "add ", "remove ", "reload"],
            "/plugins": ["list", "show ", "configure ", "install ", "enable ", "disable ", "update ", "uninstall "],
            "/tui": list(TUI_MODES),
            "/output-style": ["compact", "verbose"],
            "/plan": ["on", "off"], "/theme": ["auto", "dark", "light", "plain"],
            "/auth": ["status", "refresh"], "/queue": ["clear", "remove "],
        }.get(command, ())

    def cyclable_permission_modes(self) -> list[str]:
        """从终端宿主服务获取当前会话可循环切换的权限模式列表。"""

        return _cyclable_permission_modes(self.session)

    async def cycle_permission_mode(self) -> str:
        """按宿主服务提供的模式列表循环切换权限模式并立即生效。"""

        async with self._permission_cycle_lock:
            modes = self.cyclable_permission_modes()
            current = self.session.permission_mode
            if not modes:
                return current
            try:
                next_index = (modes.index(current) + 1) % len(modes)
            except ValueError:
                next_index = 0
            next_mode = modes[next_index]
            if current == "plan" and getattr(self.terminal, "input_mode", None) == "modern":
                if self.session.turn_active or self.session.run_handle.is_active:
                    # 运行中仅能在三个受限模式间切换，不能弹出提权选择器或进入 full。
                    next_mode = "default"
                elif "full" not in modes:
                    selected = await self.terminal.choose(
                        "Bypass permissions?",
                        [("default", "No, switch to default permissions"),
                         ("full", "Yes, bypass permissions for this session")],
                        current="default", numbered=False, filterable=False, border_style="class:error",
                        description=("Full access allows unrestricted local files and commands without approval.",),
                    )
                    if selected is None:
                        return current
                    next_mode = selected
            await self.apply_setting("permission_mode", next_mode)
            return next_mode

    def pop_queued_message(self) -> str | None:
        """取回最后一条排队消息供输入框编辑。"""

        return self.queued.pop() if self.queued else None

    def _record_todos(self, raw_output: Any) -> None:
        """同步记录最近一次 todo_write/todo_read 的待办快照。"""

        if not isinstance(raw_output, dict) or not isinstance(raw_output.get("items"), list):
            return
        snapshot = [dict(item) for item in raw_output["items"] if isinstance(item, dict)]
        self._todos = snapshot
        if hasattr(self.renderer, "_todos"):
            self.renderer._todos = [dict(item) for item in snapshot]

    async def sync_todos(self) -> None:
        """同步待办快照：会话恢复后 store 里已有任务项，读取一次让面板与 Ctrl+T 可见。"""

        if self.session.agent.tools.get("todo_read") is None:
            # 关闭工具只影响可调用的能力，不抹去 /todos 和 Ctrl+T 的历史快照。
            self._record_todos({"items": getattr(self.session.agent, "restored_todos", [])})
            return
        await self._tool("todo_read", {}, display=False)

    def todo_snapshot(self) -> list[dict[str, Any]]:
        """返回同步的待办快照，供 Ctrl+T 任务列表面板读取。"""

        source = self.renderer._todos if hasattr(self.renderer, "_todos") else self._todos
        return [dict(item) for item in source]

    def todo_panel_lines(self) -> list[str]:
        """用渲染器的 format_todo_panel 格式化当前待办面板。"""

        return self.renderer.format_todo_panel(self.todo_snapshot())

    def context_info(self) -> dict[str, Any]:
        """返回缓存的上下文状态，供输入框下方状态行消费。"""

        from box_agent.context_control import context_status, terminal_context_meter

        agent = self.session.agent
        llm = getattr(self.session, "session_llm", None) or getattr(agent, "llm", None)
        latest_message = agent.messages[-1] if agent.messages else None
        cache_key = (id(agent), id(llm), getattr(llm, "model", None), len(agent.messages), id(latest_message),
                     agent.api_total_tokens, agent.token_limit, getattr(self.session, "_terminal_window", None),
                     self.settings.auto_compact, self.settings.compact_threshold, self.settings.token_budget,
                     self.settings.conservative_compaction_reserve)
        if cache_key != self._context_cache_key:
            self._context_cache = context_status(self.session)
            self._context_cache_key = cache_key
        return {
            **self._context_cache,
            "footer_meter": terminal_context_meter(self.session, self._context_cache["estimated_tokens"]),
        }

    def footer(self) -> list[tuple[str, str]]:
        info = self.context_info()
        remaining, auto_compact = _context_remaining(info)
        width = self.terminal.columns() if hasattr(self.terminal, "columns") else 80
        return format_footer_line(
            self.settings.permission_mode,
            context=info,
            context_remaining_percent=remaining,
            auto_compact=auto_compact,
            width=width,
        )

    async def _pick(self, title: str, options: list[dict], current: str | None = None) -> str | None:
        return await self.terminal.choose(title, [(item["id"], item.get("label", item["id"])) for item in options], current)

    def _panels_available(self) -> bool:
        """面板只接在现代输入宿主上；兼容循环的输入与非交互环境保持文本输出。"""

        return interactive_panels() and self.terminal.input_mode == "modern"

    def _report_switch(self, label: str, value: Any, result: dict[str, Any], selection: Any = None) -> None:
        """模型与 effort 切换结果：现代输入的交互终端只输出一行，其余环境保持结构化结果（ui.md §5.5）。"""

        if not self._panels_available():
            print_value(result)
            return
        suffix = ""
        if selection is not None:
            suffix = (" and saved as your default for new sessions" if selection.save_default
                      else " for this session only")
        print(f"{label} {value}{suffix}")

    def _status_lines(self) -> list[str]:
        """Status 标签的内容：会话、模型、权限、工具、MCP 与生效的设置文件。"""

        from box_agent import __version__
        from box_agent.context_control import terminal_relative_budget
        from box_agent.settings_store import read_settings_layers
        from box_agent.terminal_mcp import mcp_status

        files = list(dict.fromkeys(
            layer.path for layer in read_settings_layers(self.workspace) if layer.path.exists()
        ))
        servers = mcp_status(self.session.config)
        project = getattr(self.session, "project_mcp", None)
        if project is not None:
            # 项目 MCP 是本会话自有连接，同名时覆盖全局服务器。
            servers = [row for row in servers if row["name"] not in project.shadowed_names] + [
                {"name": row["name"], "state": row["state"], "tool_count": row["toolCount"]}
                for row in project.list()["servers"]
            ]
        lines = status_lines(
            version=__version__, session_id=self.session_id, workspace=str(self.workspace),
            agent=self.settings.agent, model=self.session.config.llm.model,
            provider=self.session.config.llm.provider,
            effort=self.settings.effort or "default", permission_mode=self.settings.permission_mode,
            tool_count=len(self.session.agent.tools), mcp_servers=servers,
            settings_files=files,
        )
        budget, unavailable = terminal_relative_budget(self.session)
        if budget is not None:
            hard = max(0, budget.input_limit())
            auto = getattr(self.session, "context_policy", {}).get("auto_compact", True)
            soft = f"{budget.soft_limit(hard):,}" if auto else "已关闭自动压缩"
            lines.append(f"90% 自动压缩：实际触发参考 {soft}；"
                         f"当前安全输入上限 {hard:,}（仅按真实窗口及配置；允许越过软线）")
        elif unavailable is not None:
            lines.append(f"90% 自动压缩未生效，使用原有预算：{unavailable}")
        return lines

    def _config_options(self, key: str) -> tuple[str, list[dict[str, str]], str | None]:
        """Config 标签里枚举项的选择器标题、选项与当前值。"""

        current = getattr(self.settings, key)
        if key == "effort":
            from box_agent.terminal_models import effort_options, picker_effort_options

            options = effort_options(self.session)
            visible = picker_effort_options(options, enable_default_effort=self.settings.enable_default_effort)
            return "Reasoning effort", visible, current
        if key == "agent":
            return ("Main-session agent",
                    [{"id": profile.name, "label": f"{profile.name} — {profile.description}"}
                     for profile in self.registry.list()], current)
        if key == "permission_mode":
            modes = self.cyclable_permission_modes()
            return ("Permissions", [option for option in [
                {"id": "default", "label": "Default — workspace permissions and approvals"},
                {"id": "acceptEdits", "label": "Accept edits — approve workspace file edits automatically"},
                {"id": "plan", "label": "Plan — require plan approval before execution"},
                {"id": "full", "label": "Full — unrestricted local tools and commands"},
            ] if option["id"] in modes], current)
        if key == "execution_profile":
            return ("Execution profile",
                    [{"id": name, "label": name} for name in ("fast", "standard", "deep")], current)
        if key == "summary_model":
            return "摘要模型", [{"id": name, "label": label} for name, label in SUMMARY_MODEL_LABELS.items()], current
        if key == "compact_mode":
            descriptions = {
                "normal": "Box-Agent original",
                "hybrid": "Combined strategy",
                "claude": "Claude Code compatible",
                "codex": "Codex compatible",
            }
            return ("Compact mode", [{"id": mode, "label": f"{mode} — {descriptions[mode]}"}
                                     for mode in COMPACT_MODES], current)
        if key == "tui":
            return ("终端显示模式", [{"id": mode, "label": mode} for mode in TUI_MODES], current)
        if key == "theme":
            return ("Theme", [{"id": name, "label": name} for name in THEMES], current)
        if key == "editor_mode":
            return ("Editor mode", [{"id": name, "label": name} for name in EDITOR_MODES], current)
        if key == "notification_channel":
            return ("Local notifications",
                    [{"id": name, "label": name} for name in NOTIFICATION_CHANNELS], current)
        raise ValueError(f"Unknown setting: {key}")

    async def _save_config_model(self, key: str, value: str | None, scope: str) -> Path:
        from box_agent.cli_settings import asaved_settings
        from box_agent.terminal_models import prepare_model_selection
        model = value if key == "model" else self.session.config.llm.model
        revision = value if key == "model_profile_revision" else None
        prepared = await prepare_model_selection(self.session, model, profile_revision=revision)
        try:
            async with asaved_settings(self.model_settings(prepared.receipt),
                                      workspace=self.workspace, scope=scope) as path:
                result = prepared.commit()
                self.remember_model(result)
        finally:
            await prepared.aclose()
        return path

    def _user_defaults(self) -> dict:
        """用户启动默认与当前有效值分开，项目或恢复会话的权限不当作用户选择。"""
        from box_agent.settings_store import legacy_settings_path, read_settings_file, settings_path

        user = read_settings_file(settings_path(self.workspace))
        legacy = read_settings_file(legacy_settings_path())
        return {
            "default_permission": (user.get("permission_mode") or legacy.get("permission_mode")),
            "status_line": "statusLine" in user,
        }

    async def _default_permission_panel(self, direction: int = 0) -> None:
        from box_agent.cli_config_panel import confirm_save
        from box_agent.cli_settings import asave_settings, reset_user_permission_default

        choices = [
            ("default", "default · 常规审批"),
            ("acceptEdits", "acceptEdits · 自动批准工作区编辑"),
            ("plan", "plan · 先批准计划"),
            ("full", "full · 绕过文件与命令审批"),
            ("inherit", "恢复继承 · 移除用户设置覆盖"),
        ]
        current = self._user_defaults()["default_permission"] or "inherit"
        mode = (_step_config_value([key for key, _ in choices], current, direction) if direction
                else await self.terminal.choose("默认权限模式 · 下次启动时使用，不改变当前会话", choices, current))
        if mode is None:
            return
        if mode == "inherit":
            if await confirm_save(self.terminal, "移除用户覆盖？将重新使用下层默认权限，可能包含 full"):
                await reset_user_permission_default(self.workspace)
            return
        if mode == "full" and not await confirm_save(self.terminal, "下次启动将默认绕过文件与命令审批，确认启用？"):
            return
        await asave_settings({"permission_mode": mode}, workspace=self.workspace)

    def _inline_config_keys(self) -> frozenset[str]:
        keys = _INLINE_CONFIG_ENUMS | {key for key in CONFIG_KEYS if isinstance(getattr(self.settings, key), bool)}
        # 未知模型能力仍由专用选择器按需加载，不为浏览设置发网络请求。
        if hasattr(self.session, "reasoning_effort") and len(self._config_options("effort")[1]) > 1:
            keys |= {"effort"}
        return frozenset(keys)

    async def _save_effort_selection(self, selection: ModelSelection) -> None:
        from box_agent.cli_settings import asaved_settings
        from box_agent.terminal_models import set_effort

        activation = (asaved_settings(
            {"effort": None if selection.value == "default" else selection.value}, workspace=self.workspace,
        ) if selection.save_default else nullcontext())
        async with activation:
            result = set_effort(self.session, selection.value)
        self._report_switch("Set effort level to", result["effort"], result, selection)
        self.remember(effort=selection.value)

    async def _change_config(self, key: str, *, direction: int = 0) -> None:
        """Config 标签：←/→ 调整离散值，回车沿用开关或原有编辑器。

        修改立即保存为用户设置并生效；选择仅本会话时不保存，取消时不做改动。
        """

        from box_agent.cli_settings import asaved_settings

        if direction and key not in self._inline_config_keys():
            return
        if key == "default_permission_mode":
            return await self._default_permission_panel(direction)
        if key == "statusLine":
            from box_agent.cli_config_panel import status_line_panel

            return await status_line_panel(self.terminal, self.workspace)
        if key == "advanced":
            from box_agent.cli_config_panel import advanced_settings

            return await advanced_settings(self.terminal, self.config_path)
        if key == "effort" and direction:
            from box_agent.terminal_models import ensure_effort_catalog, picker_effort_focus

            await ensure_effort_catalog(self.session)
            _, options, current = self._config_options(key)
            current = picker_effort_focus(
                [item for item in options if item["id"] != "default"],
                current, enable_default_effort=self.settings.enable_default_effort,
            )
            selected = _step_config_value([item["id"] for item in options], current, direction)
            if selected is not None:
                await self._save_effort_selection(ModelSelection(selected))
            return
        if key in {"model", "effort"}:
            # 复用档位轨道的默认焦点，避免通用列表误选首档。
            await self.dispatch(f"/{key}")
            return
        value = getattr(self.settings, key)
        if key in {"compact_threshold", "token_budget", "model_profile_revision"}:
            titles = {
                "compact_threshold": "自动压缩阈值（大于 0 且不超过 1）",
                "token_budget": "上下文 Token 预算（正整数）",
                "model_profile_revision": "当前模型的配置版本",
            }
            text = await self.terminal.prompt_panel_text(
                titles[key] + " · 留空恢复默认", initial="" if value is None else str(value),
            )
            if text is None:
                return
            try:
                parse = {"compact_threshold": float, "token_budget": int, "model_profile_revision": str}
                selected = parse[key](text.strip()) if text.strip() else None
                validate_settings({key: selected}, current=self.settings)
            except ValueError:
                await self.terminal.choose("未保存，请检查：" + titles[key], [("ok", "返回")])
                return
            if key == "model_profile_revision":
                await self._save_config_model(key, selected, "user")
                return
        elif isinstance(value, bool):
            selected = not value
        elif direction:
            if key == "agent":
                # 快捷循环不隐式启用用户从未授权的全权限 Agent 档案。
                allow_full = "full" in self.cyclable_permission_modes()
                choices = [profile.name for profile in self.registry.list()
                           if profile.permission_mode != "full" or allow_full]
            else:
                choices = [item["id"] for item in self._config_options(key)[1]]
            selected = _step_config_value(choices, value, direction)
        else:
            selected = await self._pick(*self._config_options(key))
        if selected is None and key not in {"compact_threshold", "token_budget"}:
            return
        if key == "permission_mode":
            await self.apply_setting(key, selected)
            return
        if key == "agent":
            await self._select_agent(selected, scope="user")
            return
        activation = SettingsActivation()
        async with asaved_settings({key: selected}, workspace=self.workspace, activation=activation):
            await self.apply_setting(key, selected, activation=activation)

    def _reload_outcome(self, previous: CLISettings) -> CommandOutcome:
        if (previous.enable_todo == self.settings.enable_todo
                and previous.reduce_test_tasks == self.settings.reduce_test_tasks):
            return CommandOutcome()
        # 复用原会话的重载边界，一起更新工具注册、延迟搜索、提示词和子代理权限。
        return CommandOutcome(resume=self.session_id, reload_tools=True)

    async def _settings_panel(self, initial: int) -> CommandOutcome:
        """只有首次打开 Stats 时才读取会话；修改 Config 后保留该次快照。"""

        from box_agent.cli_input import PanelListView, PanelTab
        from box_agent.session_stats import collect_session_stats

        previous_settings = self.settings
        config_view = PanelListView()
        stats = None

        async def load_stats() -> list[str]:
            nonlocal stats
            if stats is None:
                stats = stats_lines(await asyncio.to_thread(collect_session_stats, self.workspace))
            return stats

        if initial == 3:
            await load_stats()
        while True:
            tabs = [
                PanelTab("Status", lines=self._status_lines(), fit_text=True),
                PanelTab(
                    "Config", values=config_rows(self.settings, **self._user_defaults()),
                    list_view=config_view, adjustable=self._inline_config_keys(),
                ),
                PanelTab("Usage", lines=usage_lines(self.usage)),
                PanelTab("Stats", lines=stats or (), load_lines=load_stats if stats is None else None),
            ]
            selected = await self.terminal.show_panel("Settings", tabs, initial=initial)
            if selected is None:
                return self._reload_outcome(previous_settings)
            initial = selected[0]
            direction = {"left": -1, "right": 1}.get(getattr(self.terminal, "last_panel_key", None), 0)
            if direction:
                await self._change_config(selected[1], direction=direction)
            else:
                await self._change_config(selected[1])

    async def run_manual_compaction(self, **options) -> bool:
        """手动压缩与回退菜单的部分摘要共用指示器、取消与结果渲染。"""

        from box_agent.context_control import compact_session
        from box_agent.events import DoneEvent, ErrorEvent, StopReason, SummarizationEvent
        from box_agent.payload_privacy import redact_diagnostic_text

        self.renderer.activity = "compacting"
        try:
            operation = asyncio.create_task(compact_session(self.session, **options))
            interrupt = asyncio.create_task(self.terminal.wait_for_interrupt())
            try:
                done, _ = await asyncio.wait({operation, interrupt}, return_when=asyncio.FIRST_COMPLETED)
                interrupted = operation not in done and interrupt.result()
                if not interrupted and not operation.done():
                    await operation
            finally:
                # 等待宿主完成取消收尾和指示器退出，再把输入与屏幕交还给主循环。
                for task in (operation, interrupt):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(operation, interrupt, return_exceptions=True)
            if interrupted and operation.cancelled():
                self.renderer.render(DoneEvent(stop_reason=StopReason.INTERRUPTED, final_content=""))
                return False
            result = operation.result()
            # 摘要节点可能恰好替换一个原节点，按条目数缓存的占用量此时也已失效。
            self._context_cache_key = None
            self.renderer.render(SummarizationEvent(
                estimated_tokens=result["before_tokens"], api_tokens=0,
                token_limit=self.session.agent.token_limit,
                estimated_after=result["after_tokens"], mode=result["mode"],
                summary_calls=result["summary_calls"],
                trigger_source="manual" if options.get("turns") is None else "none",
                head_truncated=result.get("head_truncated", False),
            ))
            return result["mode"] != "unchanged"
        except (OSError, RuntimeError, ValueError) as error:
            self.renderer.render(ErrorEvent(message=redact_diagnostic_text(str(error))))
            return False
        finally:
            self.renderer.activity = "ready"

    async def _help_panel(self) -> None:
        """打开 /help 面板（ui.md §5.5）：general、commands 与可用 Skill 时的 custom-commands。"""

        from box_agent import __version__
        from box_agent.cli_help import help_tabs

        tabs = help_tabs(commands=COMMANDS, skills=self._custom_commands(), width=self._panel_width())
        await self.terminal.show_panel(f"Box Agent {__version__}", tabs)

    async def _todos_panel(self) -> None:
        """打开只读的 Todos 面板：按 §4.7 的状态符号列出全部任务项（ui.md §5.5）。"""

        from box_agent.cli_help import todos_tab

        tab = todos_tab(self.todo_snapshot(), width=self._panel_width())
        await self.terminal.show_panel("Todos", [tab])

    def _custom_commands(self) -> list[dict[str, Any]]:
        """列出当前会话可用 /<名称> 直接调用的 Skill。"""

        loader = self.session.skill_loader
        if loader is None:
            return []
        return [skill for skill in loader.list_skills_metadata()
                if not skill["broken"] and skill.get("user_visible", True)]

    def _panel_width(self) -> int:
        """面板边框内的可用宽度，用于折行避免丢字。"""

        return max(10, self.terminal.columns() - 4)

    async def _print_context_grid(self, *, expanded: bool = False) -> None:
        """冻结本次 /context 数据，只在终端尺寸变化时重新排版。"""
        from . import cli_theme
        from .cli_screen import ScreenTranscript
        from .terminal_context import context_model, context_report

        profiles = await asyncio.to_thread(self.registry.list)
        breakdown, resources, deferred = context_report(self.session, profiles)
        display_name, model = context_model(self.session)
        if not self._panels_available():
            print_value({"model": model, "categories": breakdown, "resources": resources})
            return
        theme = cli_theme.resolve_theme(self.settings.theme, stream=sys.stdout)

        def render(width: int) -> str:
            return "\n".join(context_view(breakdown, model=model, display_name=display_name, width=width,
                                          theme=theme, resources=resources, expanded=expanded, deferred=deferred))

        if isinstance(sys.stdout, ScreenTranscript):
            sys.stdout.add_user_message(render)
        else:
            print(render(self.terminal.columns()))

    async def _autocompact(self) -> None:
        from .cli_panels import token_label
        from .context_control import autocompact_options, set_autocompact_window
        from .terminal_context import context_model
        from .terminal_models import ensure_context_window

        await ensure_context_window(self.session)
        options = autocompact_options(self.session)
        if not self._panels_available():
            print_value(options)
            return
        display_name, _ = context_model(self.session)
        choice = await self.terminal.choose_autocompact(display_name, options)
        if choice is not None:
            saved = await set_autocompact_window(self.session, None if choice == "auto" else int(choice))
            self._context_cache_key = None
            label = token_label(saved["window"], exact=True)
            window = f"auto ({label})" if choice == "auto" else f"{label} tokens"
            print(f"  ⎿  Auto-compact window for {display_name}: {window}")

    async def _select_agent(self, name: str, *, scope: str | None = None) -> Path | None:
        from box_agent.agent_profiles import apply_agent_profile, validate_permission_mode
        from box_agent.cli_settings import asaved_settings, validate_agent_settings_scope
        from box_agent.terminal_models import prepare_model_selection

        profile = self.registry.get(name)
        if scope is not None:
            validate_agent_settings_scope(profile.to_dict(), scope=scope)
        prepared = None
        if profile.model is not None or profile.effort is not None:
            prepared = await prepare_model_selection(self.session, profile.model,
                effort=profile.effort, effort_explicit=profile.effort is not None)
        try:
            if profile.permission_mode is not None:
                validate_permission_mode(self.session, profile.permission_mode)

            async def activate() -> None:
                values = {}
                if profile.permission_mode is not None:
                    permission = await switch_permission_mode(self.session, profile.permission_mode)
                    values["permission_mode"] = permission["permission_mode"]
                if prepared is not None:
                    values.update(self.model_settings(prepared.commit()))
                await apply_agent_profile(self.session, profile, apply_permissions=False)
                self.remember(**values, agent=profile.name, execution_profile=profile.execution_profile,
                              **self.session.context_policy)

            if scope is not None:
                async with asaved_settings({"agent": profile.name}, workspace=self.workspace, scope=scope) as path:
                    await activate()
                return path
            await activate()
            return None
        finally:
            if prepared is not None:
                await prepared.aclose()

    async def _reset_model(self, scope: str) -> CommandOutcome:
        from .cli_settings import asaved_settings, load_settings
        from .settings_store import SettingsConflictError
        from .terminal_models import prepare_model_selection

        previous = self.sessions.metadata(self.log)
        inherited_metadata = {key: value for key, value in previous.items()
                              if key not in {"model", "model_profile_revision"}}
        profile = self.session.agent_profile.to_dict()
        inherited = load_settings(self.workspace, session=inherited_metadata, profile=profile,
                                  _layer_updates={scope: {"model": None}})
        baseline = copy(self.session)
        baseline.agent = copy(self.session.agent)
        baseline.agent.llm = self.session._terminal_base_client
        baseline._terminal_model_profile_revision = None
        prepared = await prepare_model_selection(
            baseline, inherited.model, profile_revision=inherited.model_profile_revision,
            effort=inherited.effort or "default",
            previous_selection={"model": self.session.config.llm.model,
                                "profile_revision": self.settings.model_profile_revision},
        )
        try:
            receipt = prepared.receipt
        finally:
            await prepared.aclose()
        values = {"model": None if inherited.model is None else receipt["model"],
                  "model_profile_revision": receipt["profile_revision"],
                  "effort": None if receipt["effort"] == "default" else receipt["effort"]}
        activation = SettingsActivation()
        async with asaved_settings({"model": None}, workspace=self.workspace, scope=scope,
                                   activation=activation) as path:
            current = load_settings(self.workspace, session=inherited_metadata, profile=profile)
            if any(getattr(current, key) != getattr(inherited, key)
                   for key in ("model", "model_profile_revision", "effort")):
                raise SettingsConflictError("Inherited model settings changed during preparation; retry the reset")
            reopening = SettingsReopen(
                activation, self.session_id, self.workspace, self.sessions,
                {key: previous.get(key) for key in SettingsReopen._keys},
            )
            # 直出失败仍走设置事务回滚；全屏只在元数据写入成功后移交回执。
            notice = self._report_reopen(f"Saved {path}; reopening the session with inherited model settings")
            reopening.record_metadata(self.log, {**values, "model_reset_pending": True})
        self._reopen_notice = notice
        return CommandOutcome(resume=self.session_id, settings_reopen=reopening)

    async def apply_setting(self, key: str, value: Any, *,
                            activation: SettingsActivation | None = None) -> None:
        from box_agent.agent_profiles import set_execution_profile
        from box_agent.context_control import configure_context
        from box_agent.terminal_models import set_effort, set_model

        if key == "agent":
            await self._select_agent(value)
            return
        if key == "model":
            result = set_model(self.session, value)
            self.remember_model(result)
            return
        elif key == "model_profile_revision":
            self.remember_model(set_model(self.session, self.session.config.llm.model, profile_revision=value))
            return
        elif key == "effort":
            from box_agent.terminal_models import ensure_effort_catalog
            if value and value != "default":
                await ensure_effort_catalog(self.session)
            result = set_effort(self.session, value or "default")
            if value:
                value = result["effort"]
        elif key == "permission_mode":
            def committed(permission: dict) -> None:
                if activation is not None:
                    activation.commit()
                if permission[key] == "full":
                    self.session._terminal_confirmed_full_permissions = True
                self.settings = validate_settings({key: permission[key]}, current=self.settings)

            await switch_permission_mode(self.session, value, _on_committed=committed)
            return
        elif key in _CONTEXT_SETTINGS:
            context = {name: getattr(self.settings, name) for name in _CONTEXT_SETTINGS}
            context[key] = value
            configure_context(self.session, **context, before_bind=lambda: self.remember(**{key: value}))
            return
        elif key == "execution_profile":
            set_execution_profile(self.session, value)
        elif key == "tui":
            validate_settings({key: value}, current=self.settings)
            if self.terminal.input_mode == "modern":
                display = self.terminal.display
                previous = display.mode
                display.switch(value)
                try:
                    self.remember(tui=value)
                except BaseException:
                    display.switch(previous)
                    raise
                return
        elif key == "theme":
            self.renderer.set_theme(value)
            self.terminal.set_theme(value)
        elif key == "verbose":
            self.renderer.verbose = value
        elif key == "editor_mode":
            # vim 键位只在现代输入的交互终端生效（ui.md §5.7）
            if self.terminal.input_mode == "modern":
                self.terminal.set_editor_mode(value)
        elif key in {"enable_todo", "enable_enhanced_logging", "reduce_test_tasks"}:
            from .cli_settings import load_settings

            if key == "enable_todo" and value and not getattr(self.session, "_terminal_todo_allowed", True):
                raise ValueError("Todo tools are disabled by tools.enable_todo in config.yaml")
            # 项目及本机设置优先于用户层；关闭面板时只为有效值的变化重载一次。
            effective = await asyncio.to_thread(load_settings, self.workspace)
            self.settings = validate_settings({key: getattr(effective, key)}, current=self.settings)
            if key == "enable_enhanced_logging":
                self.session._terminal_settings = self.settings
            return
        elif key in {"summary_model", "conservative_compaction_reserve"}:
            if self.session.turn_active or self.session.run_handle.is_active:
                raise RuntimeError("Change context settings after the active turn has finished")
            if key == "conservative_compaction_reserve":
                from .cli_settings import load_settings

                # 以实际配置层为准，不向可恢复的会话写入该全局开关的旧值。
                effective = await asyncio.to_thread(load_settings, self.workspace)
                self.settings = validate_settings({key: effective.conservative_compaction_reserve}, current=self.settings)
                self.session._terminal_settings = self.settings
                self._context_cache_key = None
                return
        elif key in {"notification_channel", "enable_default_effort", "enable_raccoon_auto_route"}:
            # 通知、选择器和模型校验在下次使用时读取当前值。
            pass
        else:
            raise ValueError(f"Unknown setting: {key}")
        self.remember(**{key: value})
        if key in {"enable_raccoon_auto_route", "summary_model"}:
            self.session._terminal_settings = self.settings
            self._context_cache_key = None

    async def _tool(self, name: str, arguments: dict, *, display: bool = True) -> Any:
        tool = self.session.agent.tools.get(name)
        if tool is None:
            if name in {"todo_read", "todo_write"}:
                if not getattr(self.session, "_terminal_todo_allowed", True):
                    raise ValueError("Todo tools are disabled by tools.enable_todo in config.yaml")
                if not self.settings.enable_todo:
                    raise ValueError("Todo tools are disabled; use /config set enable_todo true")
                raise ValueError("Todo tools are unavailable; check tools.enable_todo and session tool restrictions")
            raise ValueError(f"{name} is not enabled in this session")
        result, _ = await invoke_tool_with_permissions(tool, arguments,
                                                       permission_negotiator=self.session.agent._permission_negotiator)
        if not result.success:
            raise ValueError(result.error or result.content)
        if name in {"todo_write", "todo_read"}:
            self._record_todos(result.raw_output)
        if display:
            print(result.content)
        return result

    async def dispatch(self, text: str) -> CommandOutcome:
        try:
            return await self._dispatch(text)
        finally:
            # 命令可重载工具、记忆与项目规则而不改变消息数和累计用量。仅在命令结束时
            # 失效，下次读取重新投影；输入中逐帧重绘仍复用同一份估算。
            self._context_cache_key = None

    async def _dispatch(self, text: str) -> CommandOutcome:
        command, tail = split_command(text)
        if command not in COMMANDS:
            from .custom_commands import aload_command_catalog
            from .cli_input import prepare_input
            loader = self.session.skill_loader
            catalog = await aload_command_catalog(self.workspace,
                skill_names=loader.list_skills() if loader is not None else ())
            value = prepare_input(text, self.workspace, self.attachments,
                extra_allowed_directories=getattr(self.session.agent, "_input_allowed_directories", ()))
            invocation = catalog.resolve(value)
            if invocation is not None:
                from .llm.invocation_policy import bind_invocation_model
                bind_invocation_model(self.session.agent.llm, model=invocation.model,
                    thinking_enabled=self.session.agent.thinking_enabled,
                    default_thinking_enabled=self.session.agent.default_thinking_enabled,
                    tools=tuple(self.session.agent.tools.values()))
                return CommandOutcome(prompt=text, command_invocation=invocation.snapshot())
            return CommandOutcome(handled=False)
        if command == "/init":
            if tail:
                raise ValueError("/init initializes the current workspace and takes no arguments")
            print_value(initialize_project(self.workspace))
            return CommandOutcome()
        if command == "/setup":
            from box_agent.cli import run_setup_wizard
            async with self.terminal.pause():
                with suspend_screen(exclusive=True):
                    selected_config = await asyncio.to_thread(run_setup_wizard, self.config_path)
            if selected_config is not None:
                self.remember(model=None, model_profile_revision=None, effort=None)
                return CommandOutcome(resume=self.session_id, config_file=selected_config)
            return CommandOutcome()
        if command in WORKFLOWS:
            return CommandOutcome(prompt=WORKFLOWS[command] + (f"\n\nUser details:\n{tail}" if tail else ""))
        if command == "/version":
            from box_agent import __version__
            print(f"Box Agent {__version__}")
            return CommandOutcome()
        if command == "/doctor":
            from box_agent.cli import cmd_doctor
            await cmd_doctor(json_output=False, config_file=self.config_path)
            return CommandOutcome()
        if command == "/sandbox":
            return CommandOutcome(prompt=None, handled=False)
        if command == "/memory" and (tail == "instructions" or tail.startswith("instructions ")):
            return await self._instructions(split_command_arguments(tail)[1:])
        if command == "/memory" and not tail and self._panels_available():
            from box_agent.cli_memory_panel import memory_panel

            await memory_panel(self)
            return CommandOutcome()
        if command == "/stats" and not tail and self._panels_available():
            return await self._settings_panel(3)
        if command in {"/clear", "/clear_all", "/history", "/stats", "/log", "/goal", "/memory", "/exit"}:
            return CommandOutcome(handled=False)
        args = [] if command == "/mcp" else split_command_arguments(tail)
        if command == "/add-dir":
            from box_agent.terminal_directories import add_session_directories
            print_value(await add_session_directories(self.session, args))
        elif command == "/copy":
            from box_agent.terminal_utilities import copy_last_response, copy_response_for_terminal
            if args:
                raise ValueError("/copy takes no arguments")
            if self._panels_available():
                try:
                    print(copy_receipt(await copy_response_for_terminal(self.session)))
                except asyncio.CancelledError:
                    print("Copy cancelled")
                    raise
            else:
                print_value(await copy_last_response(self.session))
        elif command == "/terminal-setup":
            from box_agent.terminal_utilities import terminal_setup_report
            if args:
                raise ValueError("/terminal-setup takes no arguments")
            print_value(terminal_setup_report(input_mode=self.terminal.input_mode))
        elif command == "/teleport":
            print_value(await search_workspace(self.workspace, args))
        elif command == "/debug-tool-call":
            if args:
                raise ValueError("/debug-tool-call takes no arguments and only inspects the latest tool call")
            print_value(last_tool_call(self.session))
        elif command == "/help":
            if not args and self._panels_available():
                await self._help_panel()
            else:
                print("\nBox Agent commands")
                for entry in command_entries():
                    print(f"  {command_label(entry.name):18} {entry.description}")
                print("\nInput: @file or @\"path with spaces\" · Ctrl+J newline · Esc interrupt · Ctrl+O details")
        elif command == "/keybindings":
            for key, action in KEYBINDINGS.items():
                print(f"  {key:30} {action}")
        elif command == "/autocompact":
            if args:
                raise ValueError("/autocompact takes no arguments")
            await self._autocompact()
        elif command in {"/status", "/context", "/tokens", "/cost", "/usage", "/cache"}:
            from box_agent.context_control import context_status

            if command == "/context" and (not args or args == ["all"]):
                from .terminal_models import ensure_context_window

                await ensure_context_window(self.session)
                if args or self._panels_available():
                    await self._print_context_grid(expanded=bool(args))
                    return CommandOutcome()
            elif command == "/context":
                if len(args) != 2:
                    raise ValueError("Usage: /context all, auto on|off, threshold 0.8, or budget TOKENS")
                if args[0] == "auto" and args[1] in {"on", "off"}:
                    await self.apply_setting("auto_compact", args[1] == "on")
                elif args[0] == "threshold":
                    await self.apply_setting("compact_threshold", float(args[1]))
                elif args[0] == "budget":
                    await self.apply_setting("token_budget", int(args[1]))
                else:
                    raise ValueError("Usage: /context all, auto on|off, threshold 0.8, or budget TOKENS")
            if not args and command in {"/status", "/cost", "/usage"} and self._panels_available():
                return await self._settings_panel(0 if command == "/status" else 2)
            status = context_status(self.session)
            if command == "/status":
                from box_agent import __version__

                status.update(session_id=self.session_id, workspace=str(self.workspace),
                              settings=asdict(self.settings), model=self.session.config.llm.model,
                              tools=len(self.session.agent.tools), version=__version__)
            if command in {"/cost", "/usage", "/cache"}:
                status = {"usage": status.get("usage", {}), "last_response": self.renderer.usage,
                          "cost": None, "cost_note": "The configured provider has not supplied a price catalog."}
            print_value(status)
        elif command == "/compact":
            if self._panels_available():
                await self.run_manual_compaction(instructions=tail)
            else:
                from box_agent.context_control import compact_session

                print_value(await compact_session(self.session, instructions=tail))
        elif command == "/budget":
            if len(args) != 1:
                raise ValueError("Usage: /budget TOKENS")
            await self.apply_setting("token_budget", int(args[0]))
            print(f"Context token budget: {self.settings.token_budget}")
        elif command == "/fast":
            selected = "standard" if self.settings.execution_profile == "fast" else "fast"
            await self.apply_setting("execution_profile", selected)
            print(f"Execution profile: {selected}")
        elif command == "/output-style":
            if len(args) != 1 or args[0] not in {"compact", "verbose"}:
                raise ValueError("Usage: /output-style compact|verbose")
            await self.apply_setting("verbose", args[0] == "verbose")
            print(f"Output style: {args[0]}")
        elif command == "/model":
            from box_agent.cli_settings import asaved_settings
            from box_agent.terminal_models import (
                gateway_model_options, model_options, model_picker_efforts, model_picker_order, prepare_model_selection,
                RACCOON_ROUTE_DISABLED, set_model, uses_model_catalog,
            )
            revision = args[1] if len(args) > 1 else None
            if args:
                result = set_model(self.session, args[0], profile_revision=revision)
                self._report_switch("Set model to", result["model"], result)
                self.remember_model(result)
            else:
                gateway = uses_model_catalog(self.session)
                if gateway:
                    options = await gateway_model_options(self.session)
                else:
                    options = model_options(self.session.config, self.session)
                if not options:
                    raise ValueError(RACCOON_ROUTE_DISABLED)
                options = model_picker_order(options)
                current = next((str(index) for index, item in enumerate(options) if item["selected"]), None)
                # 设置文件只保存一对模型与档位；会话内切回旧模型时恢复它自己的选择。
                # 网关只在当前行附带本地档案号，切走后仍须按真实模型 ID 找回它。
                keys = [(item["id"], None if gateway else item.get("profile_revision")) for item in options]
                if current is not None:
                    self._picker_efforts[keys[int(current)]] = self.settings.effort
                focus = {str(i): self._picker_efforts.get(key) for i, key in enumerate(keys)}
                effort_choices = await model_picker_efforts(
                    self.session, options, enable_default_effort=self.settings.enable_default_effort,
                    focus=focus,
                )
                rates = {str(index): item["rate"] for index, item in enumerate(options) if item.get("rate")}
                selection = await self.terminal.choose_model(
                    "Model",
                    [(str(index), item["label"] + (" ✔" if item["selected"] else ""))
                     for index, item in enumerate(options)],
                    current=current,
                    effort_options=effort_choices,
                    current_effort=focus if effort_choices else None,
                    **({"model_rates": rates} if rates else {}),
                )
                if selection is not None:
                    chosen = options[int(selection.value)]
                    # 目录可能刚撤掉当前模型的档位；此时传 None 会让同一路由继续校验旧档位。
                    effort = "default" if chosen["selected"] and selection.value not in effort_choices else selection.effort
                    prepared = await prepare_model_selection(
                        self.session,
                        chosen["id"],
                        profile_revision=chosen.get("profile_revision"),
                        effort=effort,
                        effort_explicit=False,
                    )
                    try:
                        activation = (asaved_settings(self.model_settings(prepared.receipt), workspace=self.workspace)
                                      if selection.save_default else nullcontext())
                        async with activation:
                            result = prepared.commit()
                            self.remember_model(result)
                    finally:
                        await prepared.aclose()
                    self._report_switch("Set model to", result["model"], result, selection)
        elif command == "/effort":
            from box_agent.terminal_models import ensure_effort_catalog, picker_effort_focus, set_effort
            if not args or args[0] != "default":
                await ensure_effort_catalog(self.session)
            title, options, current = self._config_options("effort")
            if not args and not options:
                print("This model has no declared adjustable effort controls.")
                return CommandOutcome()
            if not args and len(options) == 1 and options[0]["id"] == "default":
                print("This model has no declared adjustable effort controls; provider default remains available.")
            if args or not self._panels_available():
                selected = args[0] if args else await self._pick(title, options, current or "default")
                if selected:
                    result = set_effort(self.session, selected)
                    self._report_switch("Set effort level to", result["effort"], result)
                    self.remember(effort=result["effort"])
            else:
                focus = picker_effort_focus(
                    [item for item in options if item["id"] != "default"], current,
                    enable_default_effort=self.settings.enable_default_effort,
                )
                selection = await self.terminal.choose_effort(
                    title, [(item["id"], item["label"]) for item in options], current=focus,
                )
                if selection is not None:
                    await self._save_effort_selection(selection)
        elif command in {"/agent", "/agents"}:
            return await self._agents(command, args)
        elif command in {"/settings", "/config"}:
            from box_agent.cli_settings import asaved_settings
            if not args and self._panels_available():
                return await self._settings_panel(1)
            if not args or args == ["show"]:
                print_value(declared_values(self.settings))
            elif args[0] == "get" and len(args) == 2:
                # get 接受与 set 相同的键写法：声明键名与 CLISettings 属性名都可以。
                key = setting_key(args[1])
                values = declared_values(self.settings)
                if key in values:
                    print_value(values[key])
                elif key in self.settings.to_dict():
                    print_value(getattr(self.settings, key))
                else:
                    raise ValueError(f"Unknown terminal settings: {args[1]}")
            elif args[0] == "set" and len(args) >= 3:
                key, value, scope = parse_settings_assignment(args[1:])
                validate_settings({key: value}, current=self.settings)
                key = setting_key(key)
                if key == "agent":
                    path = await self._select_agent(value, scope=scope)
                    print(f"Saved {path}")
                    return CommandOutcome()
                if key == "model_profile_revision" or key == "model" and value is not None:
                    path = await self._save_config_model(key, value, scope)
                    print(f"Saved {path}")
                    return CommandOutcome()
                if key == "model" and value is None:
                    return await self._reset_model(scope)
                previous_settings = self.settings
                activation = SettingsActivation()
                async with asaved_settings({key: value}, workspace=self.workspace, scope=scope,
                                           activation=activation) as path:
                    if key == "permission_mode":
                        await self.apply_setting(key, value, activation=activation)
                    else:
                        await self.apply_setting(key, value)
                print(f"Saved {path}")
                if key in {"enable_todo", "reduce_test_tasks"}:
                    return self._reload_outcome(previous_settings)
            else:
                raise ValueError("Usage: /settings [get KEY | set KEY VALUE [--project|--local]]")
        elif command == "/permissions":
            if args and args[0] == "rules":
                return await self._project_rules("permissions", args[1:])
            if not args and self._panels_available():
                from box_agent.cli_rules_panel import permissions_panel

                await permissions_panel(self)
                return CommandOutcome()
            from box_agent.cli_settings import asaved_settings
            persist = bool(args and args[0] == "default") and len(args) > 1
            selected = (args[-1] if args else await self._pick("Permissions", [
                {"id": "default", "label": "Default — workspace permissions and approvals"},
                {"id": "acceptEdits", "label": "Accept edits — approve workspace file edits automatically"},
                {"id": "plan", "label": "Plan — require plan approval before execution"},
                {"id": "full", "label": "Full — unrestricted local tools and commands"},
            ], self.settings.permission_mode))
            if selected:
                if persist:
                    activation = SettingsActivation()
                    async with asaved_settings({"permission_mode": selected}, workspace=self.workspace,
                                               activation=activation):
                        await self.apply_setting("permission_mode", selected, activation=activation)
                else:
                    await self.apply_setting("permission_mode", selected)
                print(f"Permissions: {selected}" + (" (saved as default)" if persist else ""))
        elif command in {"/session", "/resume", "/continue", "/rename", "/branch", "/rewind", "/export"}:
            return await self._session(command, args)
        elif command == "/mcp":
            if not tail and self._panels_available():
                from box_agent.cli_mcp_panel import mcp_panel

                await mcp_panel(self)
                return CommandOutcome()
            from box_agent.terminal_mcp import manage_mcp
            selected = parse_interactive_mcp_arguments(tail, workspace=self.session.agent.workspace_dir)
            print_value(await manage_mcp(self.session.config, session=self.session, **selected))
        elif command in {"/computer-use", "/cua"}:
            from box_agent.terminal_mcp import computer_use
            print_value(await computer_use(self.session.config, args[0] if args else "status", session=self.session, config_path=self.config_path))
        elif command == "/tools":
            print_value([{"name": tool.name, "description": tool.description}
                         for tool in self.session.agent.tools.values()])
        elif command == "/skills":
            return await self._skills(args)
        elif command == "/hooks":
            return await self._hooks(args)
        elif command in {"/plugins", "/plugin"}:
            return await self._plugins(args, tail)
        elif command == "/tasks":
            if not args and self._panels_available():
                # /todos 是 /tasks 的别名，按用户实际输入的命令名决定面板（ui.md §5.5、§5.7）
                if text.strip().split(maxsplit=1)[0].lower() == "/todos":
                    await self._todos_panel()
                else:
                    from box_agent.cli_tasks_panel import tasks_panel

                    await tasks_panel(self)
            elif not args or args[0] in {"list", "show"}:
                await self._tool("todo_read", {"todo_id": args[1]} if len(args) > 1 else {})
            elif args[0] == "add" and len(args) > 1:
                current = await self._tool("todo_read", {}, display=False)
                items = [{key: value for key, value in item.items() if key in {"id", "task", "status", "priority"}}
                         for item in current.raw_output["items"]]
                status = "pending" if any(item["status"] != "completed" for item in items) else "in_progress"
                await self._tool("todo_write", {"action": "set", "todos": [*items, {"task": " ".join(args[1:]), "status": status}]})
            elif args[0] == "done" and len(args) == 2:
                await self._tool("todo_write", {"action": "transition", "todo_id": args[1]})
            elif args[0] == "set" and len(args) > 1:
                await self._tool("todo_write", {"action": "set", "todos": json.loads(tail.split(maxsplit=1)[1])})
            else:
                raise ValueError("Usage: /tasks [list | add TEXT | done ID | set JSON]")
        elif command == "/plan":
            if not args:
                await self._tool("plan_read", {})
            elif args[0] in {"on", "off"}:
                await self.apply_setting("permission_mode", "plan" if args[0] == "on" else "default")
                print(f"Plan approval {'enabled' if args[0] == 'on' else 'disabled'}")
            else:
                await self.apply_setting("permission_mode", "plan")
                return CommandOutcome(prompt=tail)
        elif command in {"/approve", "/deny"}:
            pending = self.session.pending_plan_approval
            if pending is None:
                raise ValueError("There is no pending plan approval")
            if command == "/approve":
                self.session._terminal_plan_response = {
                    "decision": "approved", "request_id": pending.get("request_id"),
                    "plan_id": pending.get("plan_id"), "source": "terminal",
                }
                return CommandOutcome(prompt="Execute the approved plan." + (f"\n{tail}" if tail else ""))
            self.session.pending_plan_approval = None
            self.session._terminal_plan_response = None
            self.sessions.record_metadata(self.log, {"pending_plan_approval": None})
            print("Plan rejected. Provide revised instructions or use /plan to start a new plan.")
        elif command in {"/login", "/logout", "/auth"}:
            async with self.terminal.pause():
                with suspend_screen(exclusive=True):
                    result = await auth_command(self.config_path, command[1:], args)
                print_value(result)
            if command == "/login" and args != ["discover"]:
                self.remember(model=None, model_profile_revision=None, effort=None)
                return CommandOutcome(resume=self.session_id, config_file=Path(result.get("config_path", self.config_path)))
            if command == "/logout":
                from box_agent.cli_settings import asaved_settings
                cleared = {"model": None, "model_profile_revision": None, "effort": None}
                async with asaved_settings(cleared, workspace=self.workspace):
                    self.remember(**cleared)
                return CommandOutcome(exit=True)
        elif command in {"/attach", "/image"}:
            if not args:
                raise ValueError(f"Usage: {command} PATH")
            for path in args:
                reference = file_reference(path, self.workspace,
                    extra_allowed_directories=getattr(self.session.agent, "_input_allowed_directories", ()))
                if command == "/image" and not reference["mimeType"].startswith("image/"):
                    raise ValueError(f"Not an image: {path}")
                if path not in self.attachments:
                    self.attachments.append(path)
            print_value({"attachments": self.attachments})
        elif command == "/files":
            print_value({"attachments": self.attachments})
        elif command == "/detach":
            self.attachments.clear()
            print("Attachments cleared")
        elif command == "/tui":
            if args:
                if len(args) != 1 or args[0] not in TUI_MODES:
                    raise ValueError("Usage: /tui [fullscreen|default]")
                await self.apply_setting("tui", args[0])
            print(self.terminal.display.mode if self.terminal.input_mode == "modern" else "default")
        elif command == "/theme":
            if args:
                if len(args) != 1 or args[0] not in THEMES:
                    raise ValueError("Usage: /theme auto|dark|light|plain")
                await self.apply_setting("theme", args[0])
            elif self._panels_available():
                from box_agent.cli_settings import asaved_settings

                selected = await self.terminal.choose("Theme", theme_choices(self.settings.theme), self.settings.theme)
                if selected is not None:
                    async with asaved_settings({"theme": selected}, workspace=self.workspace):
                        await self.apply_setting("theme", selected)
            else:
                raise ValueError("Usage: /theme auto|dark|light|plain")
        elif command == "/tool-details":
            self.renderer.toggle_details()
            self.remember(verbose=self.renderer.verbose)
        elif command in {"/workspace", "/diff", "/git"}:
            if command == "/workspace":
                if args:
                    if len(args) != 1:
                        raise ValueError('/workspace PATH accepts one directory; quote paths containing spaces')
                    destination = Path(args[0]).expanduser()
                    if not destination.is_absolute():
                        destination = self.workspace / destination
                    destination = destination.resolve(strict=True)
                    if not destination.is_dir():
                        raise ValueError(f"Workspace is not a directory: {destination}")
                    if destination != self.workspace.resolve():
                        # 先确认信任；拒绝就保持原工作区，不读取目标目录（ui.md §5.7）。
                        confirm = self.confirm_workspace_trust
                        if confirm is not None and not await confirm(destination):
                            return CommandOutcome()
                        from box_agent.agent_profiles import AgentRegistry
                        from box_agent.cli_settings import load_settings
                        selected = load_settings(destination)
                        profile = AgentRegistry(destination).get(selected.agent)
                        load_settings(destination, profile=profile.to_dict())
                        return CommandOutcome(resume=f"cli-{uuid4().hex}", workspace=destination)
                print(str(self.workspace))
                git_args = ["status", "--short", "--branch"]
            else:
                git_args = (["diff"] + args) if command == "/diff" else (args or ["status", "--short", "--branch"])
            from box_agent.terminal_git import read_git

            result = await read_git(self.workspace, git_args)
            print(result.stdout or result.stderr, end="")
        elif command == "/retry":
            if self.last_prompt is None:
                raise ValueError("No previous user request")
            self.attachments = list(self.last_attachments)
            return CommandOutcome(prompt=self.last_prompt)
        elif command == "/queue":
            if args == ["clear"]:
                self.queued.clear()
            elif len(args) == 2 and args[0] == "remove":
                position = int(args[1])
                if not 1 <= position <= len(self.queued):
                    raise ValueError(f"Queue position must be between 1 and {len(self.queued)}; the queue has {len(self.queued)} messages")
                self.queued.pop(position - 1)
            elif args:
                raise ValueError("Usage: /queue [clear | remove POSITION]")
            print_value([{"position": index + 1, "text": visible_command(item)}
                         for index, item in enumerate(self.queued)])
        elif command in {"/stop", "/steer"}:
            print("No active run")
        return CommandOutcome()

    async def during_run(self, text: str) -> None:
        if text == SEND_QUEUED_NOW:
            await self._send_queued_now()
            return
        command, tail = split_command(text)
        if command == "/add-dir":
            if tail:
                raise RuntimeError("Change directories after the active turn has finished")
            await self.dispatch(text)
        elif command == "/stop" and not tail:
            await self.session.run_handle.cancel()
        elif command == "/steer" and tail:
            value = prepare_input(tail, self.workspace,
                extra_allowed_directories=getattr(self.session.agent, "_input_allowed_directories", ()))
            await self.session.run_handle.send(ControlCommand.inject_message(value))
        elif command == "/queue":
            await self.dispatch(text)
        elif text.startswith("!"):
            print("Wait for the current run to finish before running shell commands.")
        elif text.strip():
            # 排队消息显示在输入框上方，不另打印提示行（ui.md §4.2）
            self.queued.append(text)

    async def _send_queued_now(self) -> None:
        """Ctrl+X Ctrl+S：把排队消息立即注入当前运行，等同 `/steer`（ui.md §3.1）。"""

        messages = list(self.queued)
        self.queued.clear()
        for message in messages:
            self.renderer.render_user_echo(visible_command(message))
            value = prepare_input(message, self.workspace,
                extra_allowed_directories=getattr(self.session.agent, "_input_allowed_directories", ()))
            await self.session.run_handle.send(ControlCommand.inject_message(value))

    async def _agents(self, command, args):
        from box_agent.agent_profiles import AgentProfile
        from box_agent.cli_settings import asave_settings

        if command == "/agents" and not args and self._panels_available():
            from box_agent.cli_agents_panel import agents_panel

            return await agents_panel(self)
        if command == "/agents" and (not args or args == ["list"]):
            print_value([asdict(profile) for profile in self.registry.list()])
        elif args and args[0] == "show" and len(args) == 2:
            print_value(asdict(self.registry.get(args[1])))
        elif args and args[0] == "default" and len(args) == 2:
            profile = self.registry.get(args[1])
            print(f"Saved {await asave_settings({'agent': profile.name}, workspace=self.workspace)}")
        elif args and args[0] == "create" and len(args) == 3:
            instructions = (self.workspace / args[2]).read_text(encoding="utf-8")
            print(self.registry.save(AgentProfile(name=args[1], description=args[1], instructions=instructions)))
        elif args and args[0] == "import" and len(args) == 2:
            print_value(asdict(self.registry.import_file(self.workspace / args[1])))
        elif args and args[0] == "export" and len(args) == 3:
            print(self.registry.export(args[1], self.workspace / args[2]))
        else:
            if args and len(args) != 1:
                raise ValueError("Usage: /agents list|show NAME|default NAME|create NAME FILE|import FILE|export NAME FILE")
            selected = args[0] if args else await self._pick("Main-session agent", [
                {"id": profile.name, "label": f"{profile.name} — {profile.description}"}
                for profile in self.registry.list()], self.settings.agent)
            if selected:
                await self.apply_setting("agent", selected)
                print(f"Agent: {self.settings.agent}")
        return CommandOutcome()

    async def _session(self, command, args):
        action = {"/resume": "use", "/continue": "latest", "/rename": "rename", "/branch": "fork", "/rewind": "rewind", "/export": "export"}.get(command)
        if action is None:
            action, args = (args[0], args[1:]) if args else ("list", [])
        if action == "list":
            print_value([asdict(item) for item in self.sessions.list(workspace=self.workspace, query=" ".join(args))])
        elif action == "new":
            return CommandOutcome(resume=f"cli-{uuid4().hex}")
        elif action in {"use", "latest"}:
            if action == "latest":
                selected = self.sessions.latest(self.workspace)
            elif args:
                selected = args[0]
            elif self._panels_available():
                from box_agent.cli_resume import choose_session

                def rename(session_id: str, title: str) -> None:
                    self.sessions.rename(self.log if session_id == self.session_id else session_id, title)

                selected = await choose_session(
                    self.terminal, self.sessions, workspace=self.workspace,
                    current=self.session_id, rename=rename,
                )
            else:
                choices = [{"id": item.session_id, "label": f"{item.title or item.session_id} · {item.turns} turns · {item.updated_at}"}
                           for item in self.sessions.list(workspace=self.workspace)]
                selected = await self._pick("Resume session", choices, self.session_id)
            if selected:
                info = self.sessions.info(selected)
                return CommandOutcome(resume=info.session_id, workspace=Path(info.cwd),
                                      replay_history=info.session_id != self.session_id)
            print("No saved session selected")
        elif action == "rename" and args:
            self.sessions.rename(self.log, " ".join(args))
            print("Session renamed")
        elif action == "fork":
            selected = self.sessions.fork(self.log, new_id=args[0] if args else None)
            return CommandOutcome(resume=selected)
        elif action == "rewind":
            # 无参数的 /rewind（含 Esc Esc 发出的）打开回退菜单；带参数与 /session rewind 保持现状
            if command == "/rewind" and not args and self._panels_available():
                from box_agent.cli_rewind import rewind_menu

                outcome, prompt = await rewind_menu(self)
                if prompt:
                    # 草稿随会话重开交接（PendingTerminalState），重开后的输入框里仍是这条提示
                    self.terminal.restore_draft(prompt)
                return outcome
            if args and args[0] == "list":
                if len(args) != 1:
                    raise ValueError("Usage: /rewind list")
                print_value(await self.sessions.checkpoints(self.session, action="list"))
                return CommandOutcome()
            if args and args[0] in {"code", "conversation", "both"}:
                if len(args) > 2:
                    raise ValueError("Usage: /rewind code|conversation|both [TURNS]")
                print_value(await self.sessions.checkpoints(
                    self.session, action="restore", mode=args[0],
                    turns=int(args[1]) if len(args) == 2 else 1,
                ))
                return CommandOutcome()
            if len(args) > 1:
                raise ValueError("Usage: /rewind [TURNS] | list | code|conversation|both [TURNS]")
            await self.sessions.rewind(self.session, turns=int(args[0]) if args else 1)
            print("Conversation rewound; workspace files are unchanged")
            return CommandOutcome(resume=self.session_id)
        elif command == "/export" and not args and self._panels_available():
            from box_agent.terminal_utilities import copy_text

            selected = await self.terminal.choose("Export conversation", EXPORT_CHOICES)
            if selected == "copy":
                transcript = await asyncio.to_thread(self.sessions.export_text, self.log)
                await copy_text(transcript)
                print("  ⎿  Conversation copied to clipboard")
            elif selected == "save":
                path = self.workspace / f"box-agent-{uuid4().hex[:12]}.md"
                print(await asyncio.to_thread(self.sessions.export, self.log, path))
        elif action == "export" and args:
            path = self.workspace / args[0]
            format = args[1] if len(args) > 1 else ("json" if path.suffix == ".json" else "markdown")
            print(self.sessions.export(self.log, path, format=format))
        elif action == "exists" and len(args) == 1:
            print_value({"session_id": args[0], "exists": self.sessions.exists(args[0]),
                         "exists_including_deleted": self.sessions.exists(args[0], include_deleted=True)})
        elif action == "delete" and len(args) == 1:
            print_value(asdict(self.sessions.delete(args[0], active_session_id=self.session_id)))
        elif action in {"trash", "deleted"}:
            print_value([asdict(item) for item in self.sessions.deleted(workspace=self.workspace, query=" ".join(args))])
        elif action == "restore" and len(args) == 1:
            print_value(asdict(self.sessions.restore(args[0])))
        elif action == "purge" and len(args) == 1:
            info = self.sessions.info(args[0], deleted=True)
            decision = await self.terminal.choose("Permanently remove recycled session", [
                ("cancel", "Keep the recycled session"),
                ("purge", f"Delete {info.title} · {info.session_id} · {info.turns} turns and session artifacts"),
            ], "cancel")
            if decision == "purge":
                self.sessions.purge(info.session_id)
                print(f"Purged session: {info.session_id}")
            else:
                print("Session retained")
        else:
            raise ValueError("Usage: /session list|new|use ID|rename TITLE|fork [ID]|rewind [TURNS|list|code|conversation|both]|export PATH [FORMAT]|exists ID|delete ID|trash|restore ID|purge ID")
        return CommandOutcome()

    async def _skills(self, args):
        loader = self.session.skill_loader
        action = args[0] if args else "list"
        if action == "use" and len(args) >= 2:
            if loader is None or loader.get_skill(args[1]) is None:
                raise ValueError(f"Unavailable skill: {args[1]}")
            return CommandOutcome(prompt="/" + " ".join(args[1:]), explicit_skill_invocation=True)
        result = await manage_extension(self.workspace, "skills", args, session=self.session)
        print_value(result)
        if action in {"install", "uninstall", "reload"}:
            return CommandOutcome(resume=self.session_id)
        return CommandOutcome()

    async def _hooks(self, args):
        if not args and self._panels_available():
            from box_agent.cli_rules_panel import hooks_panel

            await hooks_panel(self)
            return CommandOutcome()
        if args and args[0] == "commands":
            return await self._project_rules("hooks", args[1:])
        from box_agent.hooks import load_hooks
        configured = list(self.session.config.hooks.hooks)
        action = args[0] if args else "list"
        if action == "list":
            print_value({"configured": configured, "loaded": [f"{type(hook).__module__}.{type(hook).__qualname__}" for hook in (self.session.agent._hooks or [])]})
            return CommandOutcome()
        if self.session.turn_active or self.session.run_handle.is_active:
            raise RuntimeError("Change hooks after the active turn has finished")
        if action == "add" and len(args) == 2:
            if args[1] not in configured:
                configured.append(args[1])
        elif action == "remove" and len(args) == 2:
            configured.remove(args[1])
        elif action != "reload":
            raise ValueError("Usage: /hooks list|add MODULE.CLASS|remove MODULE.CLASS|reload")
        hooks = load_hooks(configured)
        if len(hooks) != len(configured):
            raise ValueError("At least one hook could not be imported; configuration was not saved")
        _write_yaml_value(self.config_path, "hooks", configured)
        if action == "reload":
            import importlib
            importlib.invalidate_caches()
            for class_path in configured:
                module_name = class_path.rsplit(".", 1)[0]
                if module_name in sys.modules:
                    importlib.reload(sys.modules[module_name])
        self._reopen_notice = self._report_reopen(
            f"Saved {len(hooks)} configured lifecycle hooks; reopening the session to activate them")
        return CommandOutcome(resume=self.session_id)

    async def _project_rules(self, namespace, args):
        from .session_control import manage_session_rules
        action = args[0] if args else "list"
        entry_id = args[1] if len(args) == 2 else None
        if action not in {"list", "reload", "approve", "revoke"} or len(args) > 2:
            raise ValueError("Usage: list | reload | approve ID | revoke ID")
        fingerprint = None
        if action in {"approve", "revoke"}:
            current = await manage_session_rules(self.session, namespace)
            entry = next((item for item in current["entries"] if item["id"] == entry_id), None)
            if entry is None:
                raise ValueError("Unknown entry ID; list the current configuration first")
            fingerprint = entry["fingerprint"]
        elif entry_id is not None:
            raise ValueError("This command takes no entry ID")
        print_value(await manage_session_rules(self.session, namespace, action, entry_id=entry_id,
                                              expected_fingerprint=fingerprint))
        return CommandOutcome()

    async def _instructions(self, args):
        from .session_control import manage_project_instructions
        from .regular_files import open_regular_file
        from .session_log import run_session_io
        action = args[0] if args else "list"
        if action == "list" and len(args) <= 1:
            result = await manage_project_instructions(self.session)
        elif action == "show" and len(args) == 2:
            result = await manage_project_instructions(self.session, "read", source_id=args[1])
        elif action == "set" and len(args) == 3:
            path = Path(args[2]).expanduser()
            if not path.is_absolute():
                path = self.workspace / path
            def read_content():
                with open_regular_file(path) as stream:
                    content = stream.read(64 * 1024 + 1)
                if len(content) > 64 * 1024:
                    raise ValueError("Project instruction input exceeds 64 KiB")
                return content.decode("utf-8")
            content = await run_session_io(read_content)
            current = await manage_project_instructions(self.session, "read", source_id=args[1])
            result = await manage_project_instructions(self.session, "write", source_id=args[1], content=content,
                                                       expected_revision=current["revision"])
        else:
            raise ValueError("Usage: /memory instructions list | show ID | set ID FILE")
        print_value(result)
        return CommandOutcome()

    async def _plugins(self, args, tail):
        action = args[0] if args else "list"
        plugins = self.session.plugin_session.runtime.host.discover()
        if action == "list":
            print_value([{"id": item.plugin_id, "version": item.version, "scope": item.scope.value,
                          "active": item.plugin_id in self.session.plugin_session.plan.plugin_ids}
                         for item in plugins])
            print_value(await manage_extension(self.workspace, "plugins", args, session=self.session))
        elif action == "show" and len(args) == 2 and args[1] in {"cua", "repl"}:
            print_value(self.session.config.plugins.get(args[1], {}))
        elif action == "configure" and len(args) >= 3:
            name = args[1]
            value = json.loads(tail.split(maxsplit=2)[2])
            if name == "cua":
                from box_agent.plugins.cua.config import CuaConfig
                value = CuaConfig.model_validate(value).model_dump(exclude_none=True)
            elif name == "repl":
                from box_agent.plugins.repl.config import ReplConfig
                value = ReplConfig.model_validate(value).model_dump(exclude_none=True)
            else:
                raise ValueError("Configurable bundled plugins: cua, repl")
            plugins_config = {**self.session.config.plugins, name: value}
            _write_yaml_value(self.config_path, "plugins", plugins_config)
            print(f"Saved {name}; reopening the session to activate it")
            return CommandOutcome(resume=self.session_id)
        else:
            result = await manage_extension(self.workspace, "plugins", args, session=self.session)
            if result.get("restart_required"):
                self._reopen_notice = self._report_reopen(json.dumps(result, ensure_ascii=False, indent=2, default=str))
                return CommandOutcome(resume=self.session_id)
            print_value(result)
        return CommandOutcome()


async def auth_command(config_path: Path, command: str, args: list[str]) -> dict:
    from box_agent.terminal_auth import (
        auth_status, discover_office_auth, load_login_config, login, login_office_default, logout, refresh_login,
    )
    config = load_login_config(config_path)
    if command == "logout":
        return logout(config, config_path=config_path)
    if command == "auth":
        return await refresh_login(config) if args == ["refresh"] else auth_status(config)
    if not args or args == ["office"]:
        return login_office_default(config, config_path=config_path)
    if args == ["discover"]:
        return {"office_auth": discover_office_auth()}
    if args and args[0] in {"office", "--office-auth"}:
        if len(args) != 2:
            raise ValueError("Usage: login --office-auth PATH")
        return login(config, office_auth=args[1], config_path=config_path)
    if args and args[0] not in {"token", "--token"}:
        raise ValueError("Usage: login [discover | --office-auth PATH | --token]")
    token = getpass.getpass("Access token: ").strip()
    refresh = getpass.getpass("Refresh token (optional): ").strip() or None
    return login(config, access_token=token, refresh_token=refresh, config_path=config_path)
