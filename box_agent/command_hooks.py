"""Session snapshots and host management for settings-backed command Hooks."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, replace
import logging
import math
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from typing import Any

from .command_hook_process import CommandProcessResult, run_command_hook
from .kernel.hook_types import (
    BeforeCompactDecision, BeforeFinishDecision, BeforeToolDecision, HookContext,
    ResultTextDecision, copy_data,
)
from .plugins.hooks import HookSpec
from .project_approvals import ApprovalTarget, ProjectApprovalStore, config_fingerprint
from .session_log import run_session_io
from .settings_store import (
    SettingsConflictError, SettingsLayer, _link_cleanup_diagnostics, read_settings_file,
    read_settings_layers, update_settings,
)
from .tools.tool_rules import ToolRule, matching_denied_tool_rule, parse_tool_rules
from .user_paths import box_agent_home


EVENTS = frozenset({
    "PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop", "SubagentStop",
    "SessionStart", "SessionEnd", "PreCompact", "Notification",
})
_TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
_GATE_EVENTS = frozenset({"PreToolUse", "UserPromptSubmit", "SessionStart", "PreCompact", "Stop", "SubagentStop"})
_log = logging.getLogger("box_agent.command_hooks")


@dataclass(frozen=True, slots=True)
class CommandHookEntry:
    id: str
    event: str
    matcher: str
    command: str
    timeout: float
    scope: str
    source_path: str
    fingerprint: str
    approved: bool
    rules: tuple[ToolRule, ...] = ()

    @property
    def target(self) -> ApprovalTarget:
        return ApprovalTarget("hook", self.scope, self.source_path, self.id, self.fingerprint)


@dataclass(frozen=True, slots=True)
class CommandHookSnapshot:
    generation: int
    entries: tuple[CommandHookEntry, ...]


@dataclass(frozen=True, slots=True)
class CommandHookOutcome:
    allowed: bool
    code: str | None = None
    reason: str | None = None
    results: tuple[CommandProcessResult, ...] = ()


class CommandHookError(RuntimeError):
    def __init__(self, outcome: CommandHookOutcome):
        self.code = outcome.code
        self.outcome = outcome
        super().__init__(f"{outcome.code}: {outcome.reason}")


def parse_command_hook_entries(layers: Iterable[SettingsLayer]) -> tuple[CommandHookEntry, ...]:
    """Select and parse active namespaces without consulting approval storage."""
    result = []
    layers = tuple(layers)
    user_has_hooks = any(layer.scope == "user" and "hooks" in layer.values for layer in layers)
    for layer in layers:
        if layer.scope == "legacy_user" and user_has_hooks:
            continue
        namespace = layer.values.get("hooks", {})
        if not isinstance(namespace, dict) or namespace.keys() - EVENTS:
            raise ValueError(f"Invalid command Hook event mapping: {layer.path}")
        for event, groups in namespace.items():
            if not isinstance(groups, list):
                raise ValueError(f"Hook {event} must contain a group array: {layer.path}")
            for group_index, group in enumerate(groups):
                if not isinstance(group, dict) or group.keys() - {"matcher", "hooks"}:
                    raise ValueError(f"Invalid Hook {event} group: {layer.path}")
                matcher = group.get("matcher", "*")
                commands = group.get("hooks")
                if not isinstance(matcher, str) or not matcher or not isinstance(commands, list):
                    raise ValueError(f"Invalid Hook {event} matcher or command array: {layer.path}")
                if event not in _TOOL_EVENTS and matcher != "*":
                    raise ValueError(f"Hook {event} only supports matcher '*': {layer.path}")
                rules = () if matcher == "*" else parse_tool_rules((matcher,))
                for index, item in enumerate(commands):
                    if (not isinstance(item, dict) or item.keys() - {"type", "command", "timeout"}
                            or item.get("type") != "command"):
                        raise ValueError(f"Invalid command Hook entry for {event}: {layer.path}")
                    command, timeout = item.get("command"), item.get("timeout", 5)
                    if not isinstance(command, str) or not command.strip() or "\0" in command:
                        raise ValueError(f"Hook command must be nonempty text: {layer.path}")
                    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 5:
                        raise ValueError(f"Hook timeout must be greater than 0 and at most 5 seconds: {layer.path}")
                    source = str(layer.path.resolve())
                    entry_id = config_fingerprint([layer.scope, source, event, group_index, index])[:24]
                    fingerprint = config_fingerprint({"event": event, "matcher": matcher,
                                                      "command": command, "timeout": timeout})
                    approved = layer.scope in {"legacy_user", "user"}
                    result.append(CommandHookEntry(entry_id, event, matcher, command, float(timeout),
                                                   layer.scope, source, fingerprint, approved, rules))
    return tuple(result)


def _entries(workspace: Path, home: Path, approvals: ProjectApprovalStore) -> tuple[CommandHookEntry, ...]:
    entries = parse_command_hook_entries(read_settings_layers(workspace, home=home))
    return tuple(replace(entry, approved=True) if not entry.approved and approvals.is_approved(entry.target) else entry
                 for entry in entries)


class CommandHookRuntime:
    def __init__(self, workspace: Path, session_id: str, *, home: Path,
                 approvals: ProjectApprovalStore, snapshot: CommandHookSnapshot):
        self.workspace = workspace.resolve()
        self.session_id = session_id
        self.home = home
        self.approvals = approvals
        self.snapshot = snapshot
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._closed = False
        self._diagnostics: deque[dict[str, Any]] = deque(maxlen=64)

    @classmethod
    async def load(cls, workspace: str | Path, session_id: str, *,
                   approvals: ProjectApprovalStore, home: Path | None = None) -> CommandHookRuntime:
        workspace, home = Path(workspace).resolve(), Path(home or box_agent_home()).resolve()
        entries = await run_session_io(_entries, workspace, home, approvals)
        return cls(workspace, session_id, home=home, approvals=approvals,
                   snapshot=CommandHookSnapshot(1, entries))

    def rebind(self, session_id: str) -> CommandHookRuntime:
        return type(self)(self.workspace, session_id, home=self.home, approvals=self.approvals,
                          snapshot=self.snapshot)

    def list(self) -> dict[str, Any]:
        return {"generation": self.snapshot.generation, "entries": [{
            "id": entry.id, "event": entry.event, "matcher": entry.matcher, "command": entry.command,
            "timeout": entry.timeout, "scope": entry.scope,
            "sourcePath": entry.source_path, "fingerprint": entry.fingerprint,
            "approved": entry.approved, "active": entry.approved,
        } for entry in self.snapshot.entries], "diagnostics": list(self._diagnostics)}

    async def manage(self, action: str = "list", *, entry_id: str | None = None,
                     expected_fingerprint: str | None = None,
                     is_idle: Callable[[], bool] | None = None) -> dict[str, Any]:
        if action == "list":
            return self.list()
        if action not in {"reload", "approve", "revoke", "delete"}:
            raise ValueError("Hook action must be list, reload, approve, revoke or delete")
        if action != "reload" and (not isinstance(entry_id, str) or not entry_id
                                   or not isinstance(expected_fingerprint, str)
                                   or len(expected_fingerprint) != 64
                                   or any(char not in "0123456789abcdef" for char in expected_fingerprint)):
            raise ValueError("Hook change requires an entry ID and valid fingerprint")

        def check_idle() -> None:
            if self._closed or is_idle is None or not is_idle():
                raise RuntimeError("Finish the active turn before changing command Hooks")

        async with self._lock:
            check_idle()
            if action == "reload":
                async with self.approvals.refreshed() as approvals:
                    entries = await run_session_io(_entries, self.workspace, self.home, approvals)
                    check_idle()
                    self.snapshot = CommandHookSnapshot(self.snapshot.generation + 1, entries)
                return self.list()
            if action == "delete":
                target = next((e for e in self.snapshot.entries if e.id == entry_id), None)
                if target is None or target.fingerprint != expected_fingerprint:
                    raise SettingsConflictError("Hook configuration changed; reload before deleting")
                return await self._delete(target, check_idle)
            entries = await run_session_io(_entries, self.workspace, self.home, self.approvals)
            check_idle()
            change = None
            try:
                if action != "reload":
                    old = next((e for e in self.snapshot.entries if e.id == entry_id), None)
                    current = next((e for e in entries if e.id == entry_id), None)
                    if (old is None or current is None or old.fingerprint != expected_fingerprint
                            or current.fingerprint != expected_fingerprint):
                        raise SettingsConflictError("Hook configuration changed; reload and use its current fingerprint")
                    if current.scope not in {"project", "local"}:
                        raise ValueError("Only project and local command Hooks require approval")
                    change = await self.approvals.set_approved(current.target, action == "approve")
                    checked = await run_session_io(_entries, self.workspace, self.home, self.approvals)
                    if [(e.id, e.fingerprint) for e in checked] != [(e.id, e.fingerprint) for e in entries]:
                        raise SettingsConflictError("Hook configuration changed during approval; reload before retrying")
                    # Approving one entry must not load unrelated new commands.
                    entries = tuple(replace(e, approved=action == "approve") if e.id == entry_id else e
                                    for e in self.snapshot.entries)
                check_idle()
                self.snapshot = CommandHookSnapshot(self.snapshot.generation + 1, entries)
            except asyncio.CancelledError as error:
                cancellation = error
                previous_links = (error.__cause__, error.__context__)
            except BaseException:
                if change is not None:
                    await change.rollback()
                raise
            else:
                return self.list()

            if change is not None:
                try:
                    await change.rollback()
                except BaseException as cleanup_error:
                    _link_cleanup_diagnostics(cancellation, cleanup_error, previous_links)
                    raise cancellation from cleanup_error
            raise cancellation

    def _prepare_delete(self, target: CommandHookEntry):
        """只投影本次删除与移位，磁盘上其他命令的改动仍等显式 reload。"""
        layers = read_settings_layers(self.workspace, home=self.home)
        source = next(layer for layer in layers if layer.scope == target.scope)
        scope = "user" if target.scope == "legacy_user" else target.scope
        destination = next(layer.path for layer in layers if layer.scope == scope)
        before = [item for item in parse_command_hook_entries(layers) if item.scope == target.scope]
        same_event = [item for item in before if item.event == target.event]
        index = next((i for i, item in enumerate(same_event)
                      if item.id == target.id and item.fingerprint == target.fingerprint), None)
        if index is None:
            raise SettingsConflictError("Hook configuration changed; reload before deleting")

        hooks = deepcopy(source.values["hooks"])
        groups = hooks[target.event]
        for group in groups:
            commands = group["hooks"]
            if index < len(commands):
                del commands[index]
                break
            index -= len(commands)
        # 组下标是条目 ID 的一部分。保留中间空组，避免其他组的批准失效。
        if not any(group["hooks"] for group in groups):
            del hooks[target.event]
        path = destination.parent.resolve() / destination.name
        after = parse_command_hook_entries((SettingsLayer(scope, path, {"hooks": hooks}),))
        remaining = (item for item in before if item.id != target.id)
        moved = {old.id: new for old, new in zip(remaining, after, strict=True) if old.id != new.id}
        # 新位置的项目/本机命令一律待批；相同命令也不能借用旧位置的批准。
        revoked = tuple(item.target for item in before if item.id == target.id or item.id in moved)
        entries = []
        for item in self.snapshot.entries:
            if item.id == target.id:
                continue
            new = moved.get(item.id, item)
            if new.fingerprint != item.fingerprint:
                raise SettingsConflictError("Hook configuration changed; reload before deleting")
            entries.append(new)

        def update(raw):
            # update_settings 在目标文件锁内调用。旧用户层只读，删除写到新用户层。
            if target.scope == "legacy_user":
                if destination.exists() and "hooks" in raw:
                    raise SettingsConflictError("User Hook source changed; reload before deleting")
                current = read_settings_file(source.path)
            else:
                if not destination.exists():
                    raise SettingsConflictError("Hook source disappeared; reload before deleting")
                current = raw
            if (str(source.path.resolve()) != target.source_path or
                    config_fingerprint(current.get("hooks")) != config_fingerprint(source.values["hooks"])):
                raise SettingsConflictError("Hook configuration changed; reload before deleting")
            return {**raw, "hooks": hooks}

        return scope, revoked, tuple(entries), update, hooks

    async def _delete(self, target: CommandHookEntry, check_idle: Callable[[], None]) -> dict[str, Any]:
        if target.scope not in {"project", "local", "user", "legacy_user"}:
            raise ValueError("Only saved command Hooks can be deleted")
        scope, revoked, entries, update, hooks = await run_session_io(self._prepare_delete, target)
        check_idle()
        written = change = None

        def persist():
            nonlocal written
            written = update_settings(update, workspace=self.workspace, scope=scope, home=self.home)
            if config_fingerprint(read_settings_file(written.path).get("hooks")) != config_fingerprint(hooks):
                raise SettingsConflictError("Hook configuration changed during deletion; reload before retrying")

        try:
            if scope in {"project", "local"}:
                change = await self.approvals.revoke_hooks(revoked)
            await run_session_io(persist)
            check_idle()
            self.snapshot = CommandHookSnapshot(self.snapshot.generation + 1, entries)
        except BaseException as error:
            failure = error
            previous_links = (error.__cause__, error.__context__)
        else:
            return self.list()

        try:
            # 先还原命令，只有原文件仍归本次操作所有时才恢复其批准。
            if written is not None:
                await run_session_io(written.rollback)
            if change is not None:
                await change.rollback()
        except BaseException as cleanup_error:
            _link_cleanup_diagnostics(failure, cleanup_error, previous_links)
            raise failure from cleanup_error
        raise failure

    def provider(self, *, parent_tool_call_id: str | None = None, sub_agent_id: str | None = None,
                 tool_resolver: Callable[[str], Any] | None = None) -> CommandHookProvider:
        return CommandHookProvider(self, self.snapshot, parent_tool_call_id, sub_agent_id, tool_resolver)

    async def _execute(self, entry: CommandHookEntry, payload: Mapping[str, Any], *, run_id: str,
                       deadline: float, is_cancelled: Callable[[], bool],
                       parent_tool_call_id: str | None = None, sub_agent_id: str | None = None) -> CommandProcessResult:
        if self._closed:
            raise RuntimeError("Command Hook runtime is closed")
        document = {"event": entry.event, "workspace": str(self.workspace),
                    "sessionId": self.session_id, "runId": run_id, "payload": copy_data(payload)}
        if parent_tool_call_id is not None:
            document["parentToolCallId"] = parent_tool_call_id
        if sub_agent_id is not None:
            document["subAgentId"] = sub_agent_id
        task = asyncio.create_task(run_command_hook(entry.command, document, workspace=self.workspace,
                                  timeout=entry.timeout, deadline=deadline, is_cancelled=is_cancelled))
        self._tasks.add(task)
        try:
            result = await task
            if result.error is not None or result.returncode != 0 or result.stdout_truncated or result.stderr_truncated:
                self._diagnostics.append({"event": entry.event, "entryId": entry.id,
                    "returncode": result.returncode, "error": result.error,
                    "stdout": result.stdout, "stderr": result.stderr,
                    "stdoutTruncated": result.stdout_truncated, "stderrTruncated": result.stderr_truncated})
            return result
        finally:
            self._tasks.discard(task)

    @staticmethod
    def _outcome(entry: CommandHookEntry, result: CommandProcessResult) -> CommandHookOutcome:
        if result.error is None and result.returncode == 0:
            return CommandHookOutcome(True, results=(result,))
        blocked = result.error is None and result.returncode == 2
        code = "HOOK_DENIED" if blocked else "HOOK_EXECUTION_FAILED"
        reason = (result.error or result.stderr.strip() or result.stdout.strip()
                  or f"Hook {entry.id} exited with status {result.returncode}")
        _log.warning("command_hook event=%s id=%s code=%s detail=%s", entry.event, entry.id, code, reason)
        return CommandHookOutcome(False, code, reason, (result,))

    async def dispatch(self, event: str, payload: Mapping[str, Any], *, run_id: str = "",
                       is_cancelled: Callable[[], bool] | None = None,
                       deadline: float | None = None) -> CommandHookOutcome:
        if event not in EVENTS:
            raise ValueError(f"Unknown command Hook event: {event}")
        end = min(deadline, monotonic() + 10) if deadline is not None else monotonic() + 10
        results = []
        failure = None
        for entry in self.snapshot.entries:
            if entry.event != event or not entry.approved:
                continue
            if entry.rules:
                tool = SimpleNamespace(name=payload.get("tool_name", ""),
                                       server_name=payload.get("server_name"), remote_name=payload.get("remote_name"))
                if not matching_denied_tool_rule(tool, payload.get("arguments", {}), self.workspace, entry.rules):
                    continue
            result = await self._execute(entry, payload, run_id=run_id, deadline=end,
                                         is_cancelled=is_cancelled or (lambda: False))
            results.append(result)
            outcome = self._outcome(entry, result)
            if not outcome.allowed:
                failure = outcome
                if event in _GATE_EVENTS:
                    break
        if failure is not None:
            return replace(failure, results=tuple(results))
        return CommandHookOutcome(True, results=tuple(results))

    async def require(self, event: str, payload: Mapping[str, Any], **kwargs: Any) -> CommandHookOutcome:
        outcome = await self.dispatch(event, payload, **kwargs)
        if not outcome.allowed:
            raise CommandHookError(outcome)
        return outcome

    async def before_compact(self, payload: Mapping[str, Any], *, run_id: str = "") -> BeforeCompactDecision:
        outcome = await self.dispatch("PreCompact", payload, run_id=run_id)
        return BeforeCompactDecision(outcome.allowed, outcome.reason, outcome.code)

    async def close(self) -> None:
        self._closed = True
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            done = asyncio.gather(*tasks, return_exceptions=True)
            interrupted = False
            while not done.done():
                try:
                    await asyncio.shield(done)
                except asyncio.CancelledError:
                    interrupted = True
            done.result()
            if interrupted:
                raise asyncio.CancelledError


class CommandHookProvider:
    def __init__(self, runtime: CommandHookRuntime, snapshot: CommandHookSnapshot,
                 parent_tool_call_id: str | None, sub_agent_id: str | None,
                 tool_resolver: Callable[[str], Any] | None):
        self.runtime, self.snapshot = runtime, snapshot
        self.parent_tool_call_id, self.sub_agent_id = parent_tool_call_id, sub_agent_id
        self.tool_resolver = tool_resolver

    def get_hooks(self) -> tuple[HookSpec, ...]:
        mapping = {"PreToolUse": ("tool.before_execution", "before_tool"),
                   "PostToolUse": ("tool.after_execution", "result_text"),
                   "PreCompact": ("context.before_compact", "before_compact"),
                   "Notification": ("permission.requested", "observer"),
                   "SubagentStop" if self.sub_agent_id is not None else "Stop": ("run.before_finish", "before_finish")}
        return tuple(HookSpec(entry.id, (mapping[entry.event][0],), mapping[entry.event][1],
                              _CommandHandler(self, entry), timeout_ms=5000)
                     for entry in self.snapshot.entries if entry.approved and entry.event in mapping)


class _CommandHandler:
    wait_on_cancel = True
    failure_keeps_result = True

    def __init__(self, provider: CommandHookProvider, entry: CommandHookEntry):
        self.provider, self.entry = provider, entry

    async def handle(self, context: HookContext):
        provider, entry = self.provider, self.entry
        if entry.rules:
            name = context.payload.get("tool_name", "")
            tool = provider.tool_resolver(name) if provider.tool_resolver else SimpleNamespace(name=name)
            matched = tool is not None and matching_denied_tool_rule(
                tool, context.payload.get("arguments", {}), provider.runtime.workspace, entry.rules,
            ) is not None
            if not matched:
                return BeforeToolDecision.allow() if entry.event == "PreToolUse" else ResultTextDecision.keep()
        result = await provider.runtime._execute(entry, context.payload, run_id=context.run_id,
            deadline=context.deadline or monotonic() + 10, is_cancelled=context.is_cancelled,
            parent_tool_call_id=provider.parent_tool_call_id, sub_agent_id=provider.sub_agent_id)
        outcome = provider.runtime._outcome(entry, result)
        if entry.event == "PreToolUse":
            return BeforeToolDecision.allow() if outcome.allowed else BeforeToolDecision.deny(outcome.reason, outcome.code)
        if entry.event == "PostToolUse":
            return ResultTextDecision.keep()
        if entry.event == "Notification":
            return None
        if entry.event == "PreCompact":
            return BeforeCompactDecision(outcome.allowed, outcome.reason, outcome.code)
        if outcome.allowed:
            return BeforeFinishDecision.allow()
        if outcome.code == "HOOK_DENIED":
            return BeforeFinishDecision.continue_run(outcome.reason)
        return BeforeFinishDecision.deny(outcome.reason, outcome.code)
