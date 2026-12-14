"""/permissions 与 /hooks 管理面板（ui.md §5.6）。

面板只做展示与动作编排：规则与目录授权都经各自的宿主服务，
权限模式由 Shift+Tab 或 /permissions <模式> 切换，不在面板内切换。
"""

from __future__ import annotations

from collections import deque
import re
from typing import Any, Mapping, Sequence

from box_agent.cli_input import PanelTab
from box_agent.directory_permissions import (
    DirectoryEntry, directory_diagnostics, directory_entries, manage_directory_permission,
)
from box_agent.payload_privacy import redact_diagnostic_text
from box_agent.utils import truncate_with_ellipsis


__all__ = [
    "ALLOW_DESCRIPTION",
    "DenialRecorder",
    "HOOKS_KEY_HINT",
    "HOOKS_TITLE",
    "NO_HOOKS",
    "PENDING_MARK",
    "PERMISSIONS_KEY_HINT",
    "PERMISSIONS_TITLE",
    "hooks_panel",
    "permissions_panel",
    "record_tool_result",
]


PERMISSIONS_TITLE = "Permissions"
HOOKS_TITLE = "Hooks"

ALLOW_DESCRIPTION = "Box Agent won't ask before using allowed tools."
ASK_DESCRIPTION = "Box Agent will ask before using these tools."
DENY_DESCRIPTION = "Box Agent will always reject requests to use these tools."
PERMISSIONS_KEY_HINT = "↑/↓ to navigate · enter to select · / to search · ←/→ to switch · esc to cancel"
HOOKS_KEY_HINT = "enter to view · esc to close"

RULE_TABS = (("Allow", "allow", ALLOW_DESCRIPTION), ("Ask", "ask", ASK_DESCRIPTION),
             ("Deny", "deny", DENY_DESCRIPTION))
RULE_SCOPES = [("local", "Local project"), ("project", "Project"), ("user", "User")]

PENDING_MARK = "pending approval"
NO_HOOKS = "no hooks yet"

# 命令 Hook 的命令过长时截断，完整命令在详情页列出。
HOOK_COMMAND_MAX_WIDTH = 60

APPROVE = "approve"
REVOKE = "revoke"


# 只留本进程最近的拒绝摘要，不保留工具请求、反馈和输出。
_RECENT_DENIALS: deque[str] = deque(maxlen=100)
_PRIVATE_PATH = re.compile(r"(?i)(?:^|[\\/\s])(?:\.env(?:\.[\w.-]+)?|\.ssh|\.aws|\.gnupg|"
                           r"auth\.json|credentials(?:\.\w+)?|id_rsa|id_ed25519)(?=$|[\\/\s'\";])")


class DenialRecorder:
    """Track live calls within one turn, independent of rendering and replay."""

    def __init__(self) -> None:
        self._pending: dict[tuple[str, ...], Any] = {}

    def observe(self, event: Any) -> None:
        from .events import SubAgentEvent, ToolCallResult, ToolCallStart

        # Each child can reuse call IDs from its parent or siblings.
        branch = ()
        while isinstance(event, SubAgentEvent):
            branch += (event.parent_tool_call_id, event.sub_agent_id)
            event = event.event
        if isinstance(event, ToolCallStart):
            self._pending[(*branch, event.tool_call_id)] = event
        elif isinstance(event, ToolCallResult):
            start = self._pending.pop((*branch, event.tool_call_id), None)
            if not event.success:
                record_tool_result(start, event)


def record_tool_result(start, event) -> None:
    """记录被权限对话或规则明确拒绝的调用，普通工具失败不计。"""

    from .cli_permissions import _sanitize_dialog_text
    from .cli_renderer import _extract_tool_main_arg, tool_display_name

    policy = event.policy_decision or {}
    if event.success or not (policy.get("decision") in {"denied", "deny", "rejected", "reject"}
                             or (event.error or "").startswith("Tool call denied by --disallowedTools:")):
        return
    name = tool_display_name(event.tool_name, server_name=event.server_name, tool_id=event.tool_id)
    main = _extract_tool_main_arg(event.tool_name, start.arguments if start else policy)
    main = _sanitize_dialog_text(main)
    safe = "<redacted>" if _PRIVATE_PATH.search(main) else redact_diagnostic_text(main)
    _RECENT_DENIALS.appendleft(f"{_sanitize_dialog_text(name)}({truncate_with_ellipsis(safe, 500)})")


def _permission_pending(entry: Mapping[str, Any]) -> bool:
    """项目与本机的 allow 规则未批准时是待批准项。"""

    return (entry.get("scope") in {"project", "local"}
            and entry.get("decision") == "allow"
            and not entry.get("approved"))


def _hook_pending(entry: Mapping[str, Any]) -> bool:
    """项目与本机的命令 Hook 未批准时是待批准项。"""

    return entry.get("scope") in {"project", "local"} and not entry.get("approved")


def _permission_rule_label(entry: Mapping[str, Any]) -> str:
    """权限规则条目：`<规则> · <范围>`，待批准项附 `pending approval`。"""

    label = f"{entry.get('rule') or ''} · {entry.get('scope') or ''}"
    if _permission_pending(entry):
        label += f" · {PENDING_MARK}"
    return label


def _hook_entry_label(entry: Mapping[str, Any]) -> str:
    """命令 Hook 条目：`<matcher 或 *> · <命令>`，待批准项附 `pending approval`。"""

    matcher = entry.get("matcher") or "*"
    command = truncate_with_ellipsis(str(entry.get("command") or ""), HOOK_COMMAND_MAX_WIDTH)
    label = f"{matcher} · {command}"
    if _hook_pending(entry):
        label += f" · {PENDING_MARK}"
    return label


def _permission_diagnostics(snapshot: Mapping[str, Any]) -> list[str]:
    """权限规则快照的诊断逐行文本。"""

    return [str(item) for item in snapshot.get("diagnostics", [])]


def _hook_diagnostics(snapshot: Mapping[str, Any]) -> list[str]:
    """命令 Hook 快照的诊断逐行文本。"""

    lines: list[str] = []
    for item in snapshot.get("diagnostics", []):
        if isinstance(item, str):
            lines.append(item)
            continue
        parts = [str(item.get("event") or ""), str(item.get("entryId") or "")]
        if item.get("returncode") is not None:
            parts.append(f"exit {item['returncode']}")
        for key in ("error", "stderr"):
            value = item.get(key)
            if value:
                parts.append(str(value).strip())
        lines.append(" · ".join(part for part in parts if part))
    return lines


def _permission_tabs(snapshot: Mapping[str, Any], workspace: str, directories: Sequence[str],
                     local: Mapping[str, DirectoryEntry], diagnostics: Sequence[str]) -> list[PanelTab]:
    """规则页的说明与配置诊断不占用选项编号。"""

    tabs = [PanelTab("Recently blocked", lines=list(_RECENT_DENIALS) or ["No recent denials"])]
    rule_diagnostics = _permission_diagnostics(snapshot)
    for title, decision, description in RULE_TABS:
        values = [("add", "Add a new rule…")]
        values.extend((entry["id"], _permission_rule_label(entry))
                      for entry in snapshot["entries"] if entry["decision"] == decision)
        tabs.append(PanelTab(title, values=values, description=[description, *rule_diagnostics]))
    paths = [("add-directory", "Add directory…"), ("workspace", workspace)]
    paths.extend((f"directory:{index}", path) for index, path in enumerate(directories))
    for item_id, entry in local.items():
        label = f"{entry.directory} · local settings"
        if not entry.approved:
            label += f" · {PENDING_MARK}"
        paths.append((item_id, label))
    tabs.append(PanelTab("Workspace", values=paths, description=diagnostics))
    return tabs


def _hooks_tab(snapshot: Mapping[str, Any], python_hooks: Sequence[str]) -> PanelTab:
    """/hooks 的页面：命令 Hook 按事件名分组，已配置的 Python Hook 列在只读组。"""

    entries = sorted(snapshot.get("entries", []), key=lambda entry: str(entry.get("event") or ""))
    diagnostics = _hook_diagnostics(snapshot)
    if not entries and not python_hooks:
        return PanelTab(HOOKS_TITLE, lines=[*diagnostics, NO_HOOKS])
    values: list[tuple[str, str]] = []
    groups: dict[str, str] = {}
    for index, text in enumerate(diagnostics):
        values.append((f"diagnostic:{index}", text))
    for entry in entries:
        entry_id = str(entry.get("id"))
        values.append((entry_id, _hook_entry_label(entry)))
        groups[entry_id] = str(entry.get("event") or "")
    for name in python_hooks:
        item_id = f"python:{name}"
        values.append((item_id, name))
        groups[item_id] = "Python hooks"
    return PanelTab(HOOKS_TITLE, values=values, groups=groups)


def _permission_detail_lines(entry: Mapping[str, Any]) -> list[str]:
    """权限规则详情：来源路径、范围与批准状态。

    只有 allow 规则需要批准（项目与本机来源未批准时显示 pending approval）；
    ask 与 deny 规则直接生效，详情不列批准状态。
    """

    lines = [
        f"Rule: {entry.get('rule') or ''}",
        f"Scope: {entry.get('scope') or ''}",
        f"Source: {entry.get('sourcePath') or ''}",
    ]
    if entry.get("decision") == "allow":
        lines.append(f"Approval: {'approved' if entry.get('approved') else PENDING_MARK}")
    return lines


def _hook_detail_lines(entry: Mapping[str, Any]) -> list[str]:
    """命令 Hook 详情：事件、matcher、完整命令、超时、范围与来源。"""

    return [
        f"Event: {entry.get('event') or ''}",
        f"Matcher: {entry.get('matcher') or '*'}",
        f"Command: {entry.get('command') or ''}",
        f"Timeout: {entry.get('timeout')}",
        f"Scope: {entry.get('scope') or ''}",
        f"Source: {entry.get('sourcePath') or ''}",
        f"Approval: {'approved' if entry.get('approved') else PENDING_MARK}",
    ]


def _rule_actions(entry: Mapping[str, Any], namespace: str) -> list[tuple[str, str]]:
    """只有本机/项目的 allow 规则需要批准；命令行临时规则不可删除。"""

    scope = entry["scope"]
    actions = []
    if scope in {"project", "local"} and (namespace == "hooks" or entry["decision"] == "allow"):
        actions.append((REVOKE, "Revoke") if entry["approved"] else (APPROVE, "Approve"))
    if scope in {"project", "local", "user"} or (namespace == "hooks" and scope == "legacy_user"):
        actions.append(("delete", "Delete"))
    return actions


def _detail_title(entry: Mapping[str, Any], namespace: str) -> str:
    if namespace == "permissions":
        return str(entry.get("rule") or PERMISSIONS_TITLE)
    return f"{entry.get('event') or ''} · {entry.get('matcher') or '*'}"


async def _add_rule(controller, decision: str) -> None:
    """从保存范围按 Esc 返回规则输入，并保留原文。"""

    from box_agent.session_control import manage_session_rules

    text = ""
    while True:
        text = await controller.terminal.prompt_panel_text("Add a new rule", initial=text)
        if text is None:
            return
        scope = await controller.terminal.choose("Save rule", RULE_SCOPES)
        if scope is not None:
            await manage_session_rules(controller.session, "permissions", "add", rule_action=decision,
                                       rule_text=text, scope=scope)
            return


async def _rule_detail(controller, namespace: str, entry: Mapping[str, Any]) -> None:
    """详情页：列出条目字段，项目与本机来源的条目提供 Approve 或 Revoke。"""

    lines = (_permission_detail_lines(entry) if namespace == "permissions"
             else _hook_detail_lines(entry))
    actions = _rule_actions(entry, namespace)
    tabs = [PanelTab("Detail", lines=lines)]
    if actions:
        tabs.append(PanelTab("Actions", values=actions))
    selected = await controller.terminal.show_panel(_detail_title(entry, namespace), tabs)
    if selected is None:
        return
    action = selected[1]
    if action not in {value for value, _ in actions}:
        return
    from box_agent.session_control import manage_session_rules

    try:
        # 只按面板展示时的指纹执行，不能先刷新为用户尚未查看的新指纹。
        await manage_session_rules(controller.session, namespace, action, entry_id=entry["id"],
                                   expected_fingerprint=entry["fingerprint"])
    except (ValueError, RuntimeError, OSError) as error:
        print(f"Error: {redact_diagnostic_text(str(error))}")


async def _directory_detail(controller, entry: DirectoryEntry) -> None:
    """对用户查看的目录及其原指纹执行动作，不把会话附加目录写入本机设置。"""

    lines = [
        f"Directory: {entry.directory}",
        f"Source: {entry.source_path}",
        f"Approval: {'approved' if entry.approved else PENDING_MARK}",
    ]
    actions = [] if entry.approved else [(APPROVE, "Approve")]
    actions.append(("delete", "Delete"))
    tabs = [PanelTab("Detail", lines=lines, fit_text=True), PanelTab("Actions", values=actions)]
    selected = await controller.terminal.show_panel(str(entry.directory), tabs)
    if selected is not None and selected[1] in dict(actions):
        await manage_directory_permission(controller.session, selected[1], entry)


async def permissions_panel(controller) -> None:
    """打开 /permissions 面板（ui.md §5.6），默认停在 Allow。"""

    from box_agent.session_control import manage_session_rules
    from box_agent.terminal_directories import add_session_directories, session_directories

    initial = 1
    while True:
        try:
            snapshot = await manage_session_rules(controller.session, "permissions")
            local = {f"local-directory:{item.id}": item for item in directory_entries(controller.session)}
            tabs = _permission_tabs(snapshot, str(controller.workspace), session_directories(controller.session),
                                    local, directory_diagnostics(controller.session))
        except (ValueError, RuntimeError, OSError) as error:
            print(f"Error: {redact_diagnostic_text(str(error))}")
            return
        selected = await controller.terminal.show_panel(PERMISSIONS_TITLE, tabs, initial=initial,
                                                       hint=PERMISSIONS_KEY_HINT)
        if selected is None:
            return
        initial, value_id = selected
        try:
            if value_id == "add-directory":
                path = await controller.terminal.prompt_panel_text("Add directory")
                if path is not None:
                    await add_session_directories(controller.session, [path])
            elif value_id == "add":
                await _add_rule(controller, RULE_TABS[initial - 1][1])
            elif value_id in local:
                await _directory_detail(controller, local[value_id])
            elif 1 <= initial <= len(RULE_TABS):
                entry = next(item for item in snapshot["entries"] if item["id"] == value_id)
                await _rule_detail(controller, "permissions", entry)
        except (ValueError, RuntimeError, OSError) as error:
            print(f"Error: {redact_diagnostic_text(str(error))}")


async def hooks_panel(controller) -> None:
    """打开 /hooks 面板（ui.md §5.6）：命令 Hook 按事件分组，Python Hook 只读。"""

    from box_agent.session_control import manage_session_rules

    while True:
        try:
            snapshot = await manage_session_rules(controller.session, "hooks")
        except Exception as error:
            print(f"Error: {error}")
            return
        hooks_config = getattr(getattr(controller.session, "config", None), "hooks", None)
        python_hooks = list(getattr(hooks_config, "hooks", ()) or ())
        tab = _hooks_tab(snapshot, python_hooks)
        # 空态是只读页，没有列表按键提示。
        selected = await controller.terminal.show_panel(
            HOOKS_TITLE, [tab], hint=HOOKS_KEY_HINT if tab.values else None)
        if selected is None:
            return
        value_id = selected[1]
        if value_id.startswith("diagnostic:"):
            continue
        if value_id.startswith("python:"):
            await _python_hook_detail(controller, value_id[len("python:"):])
            continue
        entry = next((item for item in snapshot.get("entries", [])
                      if str(item.get("id")) == value_id), None)
        if entry is None:
            continue
        await _rule_detail(controller, "hooks", entry)


async def _python_hook_detail(controller, name: str) -> None:
    """已配置的 Python Hook 只读：只显示类路径，没有动作。"""

    await controller.terminal.show_panel(
        name, [PanelTab("Detail", lines=[f"Hook: {name}", "Kind: Python hook"])])
