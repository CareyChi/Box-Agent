"""Session permission snapshots and explicit host configuration changes."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from .project_approvals import ApprovalTarget, ProjectApprovalStore, config_fingerprint
from .session_log import run_session_io
from .settings_store import SettingsConflictError, _link_cleanup_diagnostics, read_settings_layers, update_settings
from .tools.engine.execution import InvocationToolRules
from .tools.tool_rules import ToolRule, parse_tool_rules


@dataclass(frozen=True, slots=True)
class PermissionRuleEntry:
    id: str
    rule: ToolRule
    decision: str
    scope: str
    source_path: str
    fingerprint: str
    approved: bool
    active: bool

    def target(self) -> ApprovalTarget:
        return ApprovalTarget("permission", self.scope, self.source_path, self.id, self.fingerprint)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "rule": self.rule.text, "decision": self.decision,
                "scope": self.scope, "sourcePath": self.source_path, "fingerprint": self.fingerprint,
                "approved": self.approved, "active": self.active}


@dataclass(frozen=True, slots=True)
class PermissionRulesSnapshot:
    generation: int
    entries: tuple[PermissionRuleEntry, ...]
    diagnostics: tuple[str, ...] = ()


def _namespace(raw: dict) -> dict[str, tuple[ToolRule, ...]]:
    value = raw.get("permissions", {})
    # 附加目录只由终端绑定的本机目录服务解析，不参与工具规则合并。
    if not isinstance(value, dict) or value.keys() - {"allow", "ask", "deny", "additionalDirectories"}:
        raise ValueError("permissions must contain only allow, ask, deny and additionalDirectories arrays")
    result = {}
    for decision in ("allow", "ask", "deny"):
        values = value.get(decision, [])
        if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
            raise ValueError(f"permissions.{decision} must be a string array")
        result[decision] = parse_tool_rules(values)
    return result


async def _rollback_rule_writes(failure: BaseException, change, written) -> None:
    # 离开原 except 后分别回滚批准和设置，后一次冲突不能覆盖前一次或发布错误。
    previous_links = (failure.__cause__, failure.__context__)
    if change is not None:
        try:
            await change.rollback()
        except BaseException as cleanup_error:
            _link_cleanup_diagnostics(failure, cleanup_error, previous_links)
            failure.__cause__ = cleanup_error
    if written is not None:
        try:
            await run_session_io(written.rollback)
        except BaseException as cleanup_error:
            _link_cleanup_diagnostics(failure, cleanup_error, previous_links)
            failure.__cause__ = cleanup_error


class PermissionRulesRuntime:
    def __init__(self, workspace: Path, approvals: ProjectApprovalStore, *, home=None,
                 allowed=(), denied=()):
        self.workspace = workspace.resolve()
        self.approvals = approvals
        self.home = home
        self.allowed = tuple(allowed)
        self.denied = tuple(denied)
        self.snapshot = PermissionRulesSnapshot(0, ())
        self._lock = asyncio.Lock()
        self.notify_permission = None

    @classmethod
    async def load(cls, workspace: str | Path, *, approvals: ProjectApprovalStore,
                   home: Path | None = None, allowed=(), denied=()) -> PermissionRulesRuntime:
        runtime = cls(Path(workspace), approvals, home=home, allowed=allowed, denied=denied)
        try:
            runtime.snapshot = await run_session_io(runtime._candidate, 1)
        except (ValueError, OSError) as error:
            runtime.snapshot = PermissionRulesSnapshot(1, (), (str(error),))
        return runtime

    def _candidate(self, generation: int, *, approvals=None) -> PermissionRulesSnapshot:
        approvals = self.approvals if approvals is None else approvals
        entries = []
        seen = set()
        layers = [(layer.scope, str(layer.path.resolve()), _namespace(layer.values))
                  for layer in read_settings_layers(self.workspace, home=self.home)]
        layers.append(("cli", "", {"allow": self.allowed, "ask": (), "deny": self.denied}))
        for scope, path, decisions in layers:
            for decision, rules in decisions.items():
                for rule in rules:
                    identity = (decision, scope, path, rule.text)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    entry_id = config_fingerprint(identity)[:24]
                    fingerprint = config_fingerprint({"decision": decision, "rule": rule.text})
                    target = ApprovalTarget("permission", scope, path, entry_id, fingerprint)
                    approved = scope not in {"project", "local"} or approvals.is_approved(target)
                    entries.append(PermissionRuleEntry(entry_id, rule, decision, scope, path,
                                                      fingerprint, approved, decision != "allow" or approved))
        return PermissionRulesSnapshot(generation, tuple(entries))

    def list(self) -> dict[str, Any]:
        snapshot = self.snapshot
        return {"generation": snapshot.generation, "entries": [entry.to_dict() for entry in snapshot.entries],
                "diagnostics": list(snapshot.diagnostics)}

    def rebind(self, approvals: ProjectApprovalStore) -> PermissionRulesRuntime:
        runtime = PermissionRulesRuntime(self.workspace, approvals, home=self.home,
                                         allowed=self.allowed, denied=self.denied)
        runtime.snapshot = self.snapshot
        return runtime

    def invocation_rules(self) -> InvocationToolRules:
        snapshot = self.snapshot
        def selected(decision):
            return tuple(entry.rule for entry in snapshot.entries if entry.decision == decision and entry.active)

        return InvocationToolRules(
            self.workspace, selected("allow"), selected("deny"), asked=selected("ask"),
            origins=tuple((entry.decision, entry.rule.text, entry.scope, entry.source_path)
                          for entry in snapshot.entries if entry.active),
            generation=snapshot.generation, save_rule=self.save_rule,
            error="; ".join(snapshot.diagnostics) or None,
            notify_permission=self.notify_permission,
        )

    @staticmethod
    def _entry(snapshot, entry_id, fingerprint):
        entry = next((item for item in snapshot.entries if item.id == entry_id), None)
        if entry is None or entry.fingerprint != fingerprint:
            raise SettingsConflictError("Permission entry changed; reload the rules before approving it")
        if entry.scope not in {"project", "local"} or entry.decision != "allow":
            raise ValueError("Only project/local allow entries can be approved or revoked")
        return entry

    async def manage(self, action="list", *, entry_id=None, expected_fingerprint=None,
                     rule_action=None, rule_text=None, scope=None,
                     is_idle: Callable[[], bool]) -> dict[str, Any]:
        if action == "list":
            return self.list()
        if action not in {"reload", "approve", "revoke", "add", "delete"}:
            raise ValueError("permissions rules: list | reload | approve ID | revoke ID | add | delete")
        async with self._lock:
            if not is_idle():
                raise RuntimeError("Change permission rules after the active turn has finished")
            if action in {"add", "delete"}:
                return await self._edit(action, entry_id, expected_fingerprint,
                                        rule_action, rule_text, scope, is_idle)
            if action == "reload":
                async with self.approvals.refreshed() as approvals:
                    candidate = await run_session_io(
                        self._candidate, self.snapshot.generation + 1, approvals=approvals,
                    )
                    if not is_idle():
                        raise RuntimeError("Session became active before rule publication")
                    self.snapshot = candidate
                return self.list()
            candidate = await run_session_io(self._candidate, self.snapshot.generation + 1)
            change = None
            try:
                if action != "reload":
                    entry = self._entry(candidate, entry_id, expected_fingerprint)
                    change = await self.approvals.set_approved(entry.target(), action == "approve")
                    candidate = await run_session_io(self._candidate, candidate.generation)
                    self._entry(candidate, entry_id, expected_fingerprint)
                if not is_idle():
                    raise RuntimeError("Session became active before rule publication")
                self.snapshot = candidate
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

    async def _edit(self, action, entry_id, expected_fingerprint, decision, text, scope, is_idle):
        entry = None
        if action == "add":
            if decision not in {"allow", "ask", "deny"}:
                raise ValueError("Permission action must be allow, ask or deny")
            if scope not in {"local", "project", "user"}:
                raise ValueError("Permission scope must be local, project or user")
            if not isinstance(text, str):
                raise ValueError("Permission rule must be text")
            parsed = parse_tool_rules((text,))
            if len(parsed) != 1:
                raise ValueError("Enter exactly one permission rule")
            text = parsed[0].text
        else:
            entry = next((item for item in self.snapshot.entries if item.id == entry_id), None)
            if entry is None or entry.fingerprint != expected_fingerprint:
                raise SettingsConflictError("Permission entry changed; reload the rules before deleting it")
            if entry.scope not in {"local", "project", "user"}:
                raise ValueError("Only saved permission rules can be deleted")
            decision, text, scope = entry.decision, entry.rule.text, entry.scope

        written = change = None

        def persist():
            nonlocal written
            def update(raw):
                rules = _namespace(raw)[decision]
                matches = [rule for rule in rules if rule.text == text]
                if action == "add" and matches:
                    raise ValueError("Permission rule already exists in this scope")
                if action == "delete" and not matches:
                    raise SettingsConflictError("Permission entry changed; reload the rules before deleting it")
                permissions = dict(raw.get("permissions", {}))
                values = list(permissions.get(decision, []))
                if action == "add":
                    values.append(text)
                else:
                    values = [value if all(rule.text != text for rule in parse_tool_rules((value,))) else
                              " ".join(rule.text for rule in parse_tool_rules((value,)) if rule.text != text)
                              for value in values]
                    values = [value for value in values if value]
                permissions[decision] = values
                return {**raw, "permissions": permissions}
            written = update_settings(update, workspace=self.workspace, scope=scope, home=self.home)

        try:
            await run_session_io(persist)
            candidate = await run_session_io(self._candidate, self.snapshot.generation + 1)
            if action == "add":
                added = next((item for item in candidate.entries
                              if item.scope == scope and item.decision == decision and item.rule.text == text), None)
                if added is None:
                    raise SettingsConflictError("Permission entry changed before publication")
                # 同样的规则删掉重建，不沿用旧的允许审批。
                if scope in {"project", "local"} and decision == "allow" and added.approved:
                    change = await self.approvals.set_approved(added.target(), False)
                    added = replace(added, approved=False, active=False)
                entries = (*tuple(item for item in self.snapshot.entries if item.id != added.id), added)
            else:
                if entry.decision == "allow" and entry.scope in {"local", "project"} and entry.approved:
                    change = await self.approvals.set_approved(entry.target(), False)
                entries = tuple(item for item in self.snapshot.entries if item.id != entry.id)
            if not is_idle():
                raise RuntimeError("Session became active before rule publication")
            self.snapshot = PermissionRulesSnapshot(candidate.generation, entries, self.snapshot.diagnostics)
        except BaseException as error:
            failure = error
        else:
            return self.list()
        await _rollback_rule_writes(failure, change, written)
        raise failure

    async def save_rule(self, rule: str, expected_generation: int) -> bool:
        parsed = parse_tool_rules((rule,))
        if len(parsed) != 1 or parsed[0].specifier is None:
            raise ValueError("Persist one exact permission rule at a time")
        async with self._lock:
            if self.snapshot.generation != expected_generation:
                raise SettingsConflictError("Permission rules changed before persistent approval")
            written = change = None

            def persist():
                nonlocal written
                def update(raw):
                    _namespace(raw)
                    permissions = dict(raw.get("permissions", {}))
                    allowed = list(permissions.get("allow", []))
                    if rule not in allowed:
                        allowed.append(rule)
                    permissions["allow"] = allowed
                    return {**raw, "permissions": permissions}
                written = update_settings(update, workspace=self.workspace, scope="local", home=self.home)

            try:
                await run_session_io(persist)
                candidate = await run_session_io(self._candidate, expected_generation + 1)
                entry = next(item for item in candidate.entries
                             if item.scope == "local" and item.decision == "allow" and item.rule.text == rule)
                change = await self.approvals.set_approved(entry.target(), True)
                candidate = await run_session_io(self._candidate, candidate.generation)
                self._entry(candidate, entry.id, entry.fingerprint)
                # Publishing this response only adds its requested rule. Disk edits
                # to other entries remain pending until an explicit host reload.
                added = next(item for item in candidate.entries if item.id == entry.id)
                previous = tuple(item for item in self.snapshot.entries if item.id != entry.id)
                self.snapshot = PermissionRulesSnapshot(candidate.generation, (*previous, added),
                                                        self.snapshot.diagnostics)
                return True
            except BaseException as error:
                failure = error
            await _rollback_rule_writes(failure, change, written)
            raise failure


class PermissionRuleEvents:
    """Bind a snapshot for each pull, including cross-task stream closure."""

    def __init__(self, events, runtime: PermissionRulesRuntime, *, instructions=None):
        self.events = events.__aiter__()
        self.runtime = runtime
        self.instructions = instructions

    def __aiter__(self):
        return self

    async def __anext__(self):
        from .tools.engine.execution import invocation_tool_rules
        from .project_instructions import bind_project_instructions
        token = invocation_tool_rules.set(self.runtime.invocation_rules())
        try:
            with bind_project_instructions(self.instructions):
                return await self.events.__anext__()
        finally:
            invocation_tool_rules.reset(token)

    async def aclose(self):
        from .tools.engine.execution import invocation_tool_rules
        from .project_instructions import bind_project_instructions
        if close := getattr(self.events, "aclose", None):
            token = invocation_tool_rules.set(self.runtime.invocation_rules())
            try:
                with bind_project_instructions(self.instructions):
                    await close()
            finally:
                invocation_tool_rules.reset(token)
