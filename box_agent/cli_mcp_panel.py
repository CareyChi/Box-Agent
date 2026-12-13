"""`/mcp` 管理面板（U18a，ui.md §5.6）。

面板只做显示与按键：服务器列表与状态取自 terminal_mcp 的既有服务，
动作走 `/mcp` 子命令同一条路径（manage_mcp），不另写配置读写逻辑。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .cli_help import wrap_lines
from .cli_input import PanelTab
from .project_mcp import ProjectMCPError
from .settings_store import SettingsConflictError

__all__ = [
    "MCP_TITLE",
    "NO_SERVERS",
    "McpServerEntry",
    "action_rows",
    "collect_entries",
    "detail_lines",
    "mcp_panel",
    "server_rows",
    "status_word",
    "tool_lines",
]


MCP_TITLE = "MCP servers"
NO_SERVERS = "No MCP servers configured"
USER_GROUP = "User"
PROJECT_GROUP = "Project"

# ui.md §5.6：connected/failed/disabled 用固定符号，其余取服务给出的状态词。
STATE_WORDS = {
    "connected": "✔ connected",
    "failed": "✘ failed",
    "disabled": "○ disabled",
}

# 服务失败时给出的原因：配置无效、会话忙、指纹冲突等。
SERVICE_ERRORS = (ValueError, OSError, ProjectMCPError, SettingsConflictError)


@dataclass(frozen=True)
class McpServerEntry:
    """面板里的一台服务器；字段全部来自服务返回值。"""

    name: str
    scope: str
    state: str
    transport: str = ""
    tool_count: int = 0
    tools: tuple[str, ...] = ()
    error: str | None = None
    enabled: bool = True

    @property
    def item_id(self) -> str:
        return f"{self.scope}:{self.name}"


def status_word(state: str) -> str:
    """状态词：connected/failed/disabled 用固定符号，其余取服务给出的状态词。"""

    return STATE_WORDS.get(state, state)


def server_rows(entries: Sequence[McpServerEntry]) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """列表项 `<名称> · <状态>`；User 组在前，Project 组在后。"""

    values: list[tuple[str, str]] = []
    groups: dict[str, str] = {}
    for scope, group in (("user", USER_GROUP), ("project", PROJECT_GROUP)):
        for entry in entries:
            if entry.scope != scope:
                continue
            values.append((entry.item_id, f"{entry.name} · {status_word(entry.state)}"))
            groups[entry.item_id] = group
    return values, groups


def detail_lines(entry: McpServerEntry, *, notice: str | None = None, width: int = 76) -> list[str]:
    """详情：状态、传输方式、工具数与错误；notice 是上一次动作的结果。"""

    fields = [
        f"Status: {status_word(entry.state)}",
        f"Transport: {entry.transport or 'unknown'}",
        f"Tools: {entry.tool_count}",
    ]
    if entry.error:
        fields.append(f"Error: {entry.error}")
    wrapped = [line for field in fields for line in wrap_lines(field, width)]
    # 动作结果按 ui.md §5.6 只占一行，不折行。
    return [notice, *wrapped] if notice else wrapped


def action_rows(entry: McpServerEntry) -> list[tuple[str, str]]:
    """动作：View tools（仅已连接）、Reconnect，以及 Enable 或 Disable。"""

    actions: list[tuple[str, str]] = []
    if entry.state == "connected":
        actions.append(("view_tools", "View tools"))
    actions.append(("reconnect", "Reconnect"))
    actions.append(("disable", "Disable") if entry.enabled else ("enable", "Enable"))
    return actions


def tool_lines(entry: McpServerEntry) -> list[str]:
    """已连接服务器的工具名。"""

    if not entry.tools:
        return ["No tools available"]
    return list(entry.tools)


def _config_transport(settings: Mapping[str, Any]) -> str:
    """项目服务器的配置里没有传输方式时按 url/command 推断，取不到时留空。"""

    if not settings:
        return ""
    if settings.get("type") or settings.get("transport"):
        return str(settings.get("type") or settings.get("transport"))
    return "streamable_http" if settings.get("url") else "stdio"


def _session_tools(controller: Any, name: str) -> list[str]:
    """项目服务器的工具名取自当前会话已绑定的工具。"""

    tools = getattr(controller.session.agent, "tools", {}) or {}
    return sorted(tool.name for tool in tools.values()
                  if getattr(tool, "server_name", "") == name)


async def collect_entries(controller: Any) -> list[McpServerEntry]:
    """读取服务器；列表与状态都走 /mcp 子命令同一条服务路径。"""

    from .terminal_mcp import manage_mcp

    config = controller.session.config
    session = controller.session
    entries: list[McpServerEntry] = []

    user = await manage_mcp(config, "status", scope="user", session=session)
    for row in user.get("servers", []):
        entries.append(McpServerEntry(
            name=row["name"], scope="user", state=row.get("state", ""),
            transport=row.get("transport", ""), tool_count=int(row.get("tool_count") or 0),
            tools=tuple(row.get("tools") or ()), error=row.get("error"),
            enabled=bool(row.get("enabled", True)),
        ))

    if getattr(session, "project_mcp", None) is None:
        # 没有项目 MCP 运行时（session.project_mcp 可选）时只有用户作用域的服务器。
        return entries

    status = await manage_mcp(config, "status", scope="project", session=session)
    listed = await manage_mcp(config, "list", scope="project", session=session)
    configs = {row["name"]: row.get("config") or {} for row in listed.get("servers", [])}
    diagnostics = {item.get("name"): item.get("message") for item in status.get("diagnostics", [])}
    for row in status.get("servers", []):
        entries.append(McpServerEntry(
            name=row["name"], scope="project", state=row.get("state", ""),
            transport=_config_transport(configs.get(row["name"], {})),
            tool_count=int(row.get("toolCount") or 0),
            tools=tuple(_session_tools(controller, row["name"])),
            error=row.get("error") or diagnostics.get(row["name"]),
            enabled=bool(row.get("approved", False)),
        ))
    return entries


def _panel_width(terminal: Any) -> int:
    columns = getattr(terminal, "columns", None)
    if callable(columns):
        return max(10, columns() - 4)
    return 76


async def mcp_panel(controller: Any) -> None:
    """打开 /mcp 管理面板：列表 → 详情与动作；Esc 逐层返回。"""

    terminal = controller.terminal
    width = _panel_width(terminal)
    while True:
        try:
            entries = await collect_entries(controller)
        except SERVICE_ERRORS as error:
            await terminal.show_panel(MCP_TITLE, [PanelTab(MCP_TITLE, lines=[f"Error: {error}"])])
            return
        if not entries:
            await terminal.show_panel(MCP_TITLE, [PanelTab(MCP_TITLE, lines=[NO_SERVERS])])
            return
        values, groups = server_rows(entries)
        selected = await terminal.choose(MCP_TITLE, values, groups=groups)
        if selected is None:
            return
        entry = next((item for item in entries if item.item_id == selected), None)
        if entry is None:
            continue
        await _open_server(controller, entry, width)


async def _open_server(controller: Any, entry: McpServerEntry, width: int) -> None:
    """服务器详情：Details 页列信息，Actions 页执行动作；失败时给出一行原因并留在面板。"""

    terminal = controller.terminal
    notice: str | None = None
    while True:
        entries = await collect_entries(controller)
        current = next((item for item in entries if item.item_id == entry.item_id), entry)
        tabs = [
            PanelTab("Details", lines=detail_lines(current, notice=notice, width=width)),
            PanelTab("Actions", values=action_rows(current)),
        ]
        result = await terminal.show_panel(current.name, tabs)
        if result is None:
            return
        action = result[1]
        notice = None
        if action == "view_tools":
            await terminal.show_panel(f"{current.name} tools",
                                      [PanelTab("Tools", lines=tool_lines(current))])
            continue
        try:
            notice = await _run_action(controller, current, action)
        except SERVICE_ERRORS as error:
            notice = f"Error: {error}"


async def _run_action(controller: Any, entry: McpServerEntry, action: str) -> str:
    """动作走 /mcp 子命令同一条路径；服务报告失败时给出一行原因。"""

    from .terminal_mcp import manage_mcp

    result = await manage_mcp(controller.session.config, action, name=entry.name,
                              session=controller.session, scope=entry.scope)
    if not result.get("success", True):
        reason = result.get("error") or result.get("reason") or "The action failed"
        return f"Error: {reason}"
    return {"reconnect": "Reconnected", "enable": "Enabled", "disable": "Disabled"}[action]
