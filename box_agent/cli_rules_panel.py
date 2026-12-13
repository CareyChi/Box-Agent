"""/permissions 与 /hooks 管理面板（U18b，ui.md §5.6）。

面板只做展示与动作编排：规则数据与写入都经 session_control 的宿主服务，
权限模式切换走控制器现有的 permission_mode 设置路径（与 /permissions 同一路径）。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from box_agent.cli_input import PanelTab
from box_agent.cli_settings import PERMISSION_MODES
from box_agent.utils import truncate_with_ellipsis


__all__ = [
    "ALLOW_DESCRIPTION",
    "HOOKS_KEY_HINT",
    "HOOKS_TITLE",
    "NO_HOOKS",
    "NO_RULES",
    "PENDING_MARK",
    "PERMISSIONS_KEY_HINT",
    "PERMISSIONS_TITLE",
    "hooks_panel",
    "permissions_panel",
]


PERMISSIONS_TITLE = "Permissions"
HOOKS_TITLE = "Hooks"

# ui.md §5.6 的原文：Allow 页首行说明与各面板的按键提示
ALLOW_DESCRIPTION = "Box Agent won't ask before using allowed tools."
PERMISSIONS_KEY_HINT = "↓ to navigate · ←/→ to switch · esc to close"
HOOKS_KEY_HINT = "enter to view · esc to close"

# 权限规则的三个分组标签，与 Mode 一起构成 /permissions 的标签面板。
RULE_TABS = (("Allow", "allow"), ("Ask", "ask"), ("Deny", "deny"))

PENDING_MARK = "pending approval"
NO_RULES = "No rules"
NO_HOOKS = "no hooks yet"

# 命令 Hook 的命令过长时截断，完整命令在详情页列出。
HOOK_COMMAND_MAX_WIDTH = 60

APPROVE = "approve"
REVOKE = "revoke"


def _permission_mode_values(current: str) -> list[tuple[str, str]]:
    """Mode 标签：四种权限模式，当前项标 `✔`。"""

    return [(mode, f"{mode} ✔" if mode == current else mode) for mode in PERMISSION_MODES]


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


def _rule_tab(title: str, entries: Sequence[Mapping[str, Any]], diagnostics: Sequence[str],
              label: Callable[[Mapping[str, Any]], str],
              description: str | None = None) -> PanelTab:
    """规则页：页首行是页说明，诊断逐行列在说明之后，条目是 `<规则> · <范围>`；没有条目时显示 `No rules`。

    页说明用分组名渲染：列表页里它是页首的一行说明文字，不可选中、不参与编号。
    """

    head = [description] if description else []
    if not entries:
        return PanelTab(title, lines=[*head, *diagnostics, NO_RULES])
    values: list[tuple[str, str]] = []
    for index, text in enumerate(diagnostics):
        values.append((f"diagnostic:{index}", text))
    for entry in entries:
        values.append((str(entry.get("id")), label(entry)))
    groups = {row_id: description for row_id, _ in values} if description else None
    return PanelTab(title, values=values, groups=groups)


def _permission_tabs(snapshot: Mapping[str, Any], current_mode: str) -> list[PanelTab]:
    """/permissions 的标签页：Mode、Allow、Ask、Deny。"""

    entries = list(snapshot.get("entries", []))
    diagnostics = _permission_diagnostics(snapshot)
    tabs = [PanelTab("Mode", values=_permission_mode_values(current_mode))]
    for index, (title, decision) in enumerate(RULE_TABS):
        selected = [entry for entry in entries if entry.get("decision") == decision]
        # 配置诊断是整个规则配置的诊断，只在规则列表的第一页页首列一次。
        page_diagnostics = diagnostics if index == 0 else []
        # Allow 页有页首行说明，Ask 与 Deny 页没有。
        description = ALLOW_DESCRIPTION if index == 0 else None
        tabs.append(_rule_tab(title, selected, page_diagnostics, _permission_rule_label,
                              description))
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
    """项目与本机来源的条目提供 Approve 或 Revoke；其他来源没有动作。"""

    if entry.get("scope") not in {"project", "local"}:
        return []
    if namespace == "permissions" and entry.get("decision") != "allow":
        return []
    if entry.get("approved"):
        return [(REVOKE, "Revoke")]
    return [(APPROVE, "Approve")]


def _detail_title(entry: Mapping[str, Any], namespace: str) -> str:
    if namespace == "permissions":
        return str(entry.get("rule") or PERMISSIONS_TITLE)
    return f"{entry.get('event') or ''} · {entry.get('matcher') or '*'}"


async def _switch_permission_mode(controller, mode: str) -> None:
    """Enter 切换权限模式：走控制器现有的 permission_mode 设置路径。"""

    if mode == controller.settings.permission_mode:
        return
    try:
        await controller.apply_setting("permission_mode", mode)
    except Exception as error:
        print(f"Error: {error}")


async def _apply_rule_action(controller, namespace: str, entry_id: str, action: str) -> None:
    """Approve 与 Revoke 走宿主服务的同一条路径：按当前指纹批准或撤销。"""

    from box_agent.session_control import manage_session_rules

    try:
        current = await manage_session_rules(controller.session, namespace)
        entry = next((item for item in current.get("entries", [])
                      if str(item.get("id")) == entry_id), None)
        if entry is None:
            raise ValueError("Unknown entry ID; list the current configuration first")
        await manage_session_rules(controller.session, namespace, action, entry_id=entry_id,
                                   expected_fingerprint=entry.get("fingerprint"))
    except Exception as error:
        print(f"Error: {error}")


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
    await _apply_rule_action(controller, namespace, str(entry.get("id")), action)


async def permissions_panel(controller) -> None:
    """打开 /permissions 面板（ui.md §5.6）：Mode、Allow、Ask、Deny 四个标签。"""

    from box_agent.session_control import manage_session_rules

    initial = 0
    while True:
        try:
            snapshot = await manage_session_rules(controller.session, "permissions")
        except Exception as error:
            print(f"Error: {error}")
            return
        tabs = _permission_tabs(snapshot, controller.settings.permission_mode)
        selected = await controller.terminal.show_panel(PERMISSIONS_TITLE, tabs, initial=initial,
                                                      hint=PERMISSIONS_KEY_HINT)
        if selected is None:
            return
        initial, value_id = selected
        if value_id.startswith("diagnostic:"):
            continue
        if initial == 0:
            await _switch_permission_mode(controller, value_id)
            continue
        entry = next((item for item in snapshot.get("entries", [])
                      if str(item.get("id")) == value_id), None)
        if entry is None:
            continue
        await _rule_detail(controller, "permissions", entry)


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
