"""`/agents` 管理面板（U18a，ui.md §5.6）。

面板只做显示与按键：Agent 列表来自 AgentRegistry；
`Use in this session` 走 `/agent <名称>`，`Set as default` 走 `/agents default` 的保存路径。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

from .cli_help import wrap_lines
from .cli_input import PanelTab

if TYPE_CHECKING:
    from .cli_commands import CommandOutcome

__all__ = [
    "AGENTS_TITLE",
    "AgentEntry",
    "action_rows",
    "agent_entries",
    "agent_rows",
    "agents_panel",
    "detail_lines",
]


AGENTS_TITLE = "Agents"
NO_AGENTS = "No agents configured"
INHERIT = "inherit"

# ui.md §5.6：按 Project、User、Built-in 分组。
GROUP_ORDER = ("project", "user", "builtin")
GROUP_NAMES = {"project": "Project", "user": "User", "builtin": "Built-in"}


@dataclass(frozen=True)
class AgentEntry:
    """面板里的一个 Agent；字段来自 AgentRegistry 的 AgentProfile。"""

    name: str
    description: str = ""
    model: str | None = None
    effort: str | None = None
    permission_mode: str | None = None
    tools: tuple[str, ...] | None = None
    source: str = "builtin"
    current: bool = False

    @property
    def group(self) -> str:
        return GROUP_NAMES.get(self.source, GROUP_NAMES["builtin"])

    @property
    def model_label(self) -> str:
        return self.model or INHERIT


def agent_entries(profiles: Sequence[Any], current: str | None) -> list[AgentEntry]:
    """当前可见的 Agent，按 Project、User、Built-in 的分组顺序排列。"""

    entries = [
        AgentEntry(
            name=profile.name, description=profile.description, model=profile.model,
            effort=profile.effort, permission_mode=profile.permission_mode,
            tools=profile.tools, source=profile.source, current=profile.name == current,
        )
        for profile in profiles
    ]
    return sorted(entries, key=lambda entry: GROUP_ORDER.index(entry.source)
                  if entry.source in GROUP_ORDER else len(GROUP_ORDER))


def agent_rows(entries: Sequence[AgentEntry]) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """列表项 `<名称> · <模型或 inherit>`；当前项标 `✔`。"""

    values: list[tuple[str, str]] = []
    groups: dict[str, str] = {}
    for entry in entries:
        label = f"{entry.name} · {entry.model_label}"
        if entry.current:
            label = f"{label} ✔"
        values.append((entry.name, label))
        groups[entry.name] = entry.group
    return values, groups


def detail_lines(entry: AgentEntry, *, notice: str | None = None, width: int = 76) -> list[str]:
    """详情：说明、模型、effort、权限模式、工具与来源；notice 是上一次动作的结果。"""

    # tools 为 None 表示继承全部工具，空元组表示没有任何工具。
    tools_label = "all" if entry.tools is None else (", ".join(entry.tools) or "none")
    fields = [
        f"Description: {entry.description or 'none'}",
        f"Model: {entry.model or INHERIT}",
        f"Effort: {entry.effort or INHERIT}",
        f"Permission mode: {entry.permission_mode or INHERIT}",
        f"Tools: {tools_label}",
        f"Source: {entry.group}",
    ]
    wrapped = [line for field in fields for line in wrap_lines(field, width)]
    # 动作结果按 ui.md §5.6 只占一行，不折行。
    return [notice, *wrapped] if notice else wrapped


def action_rows(entry: AgentEntry) -> list[tuple[str, str]]:
    """只有项目与用户定义的 Agent 可删除。"""

    rows = [("use", "Use in this session"), ("set_default", "Set as default")]
    if entry.source in {"project", "user"}:
        rows.append(("delete", "Delete"))
    return rows


def _panel_width(terminal: Any) -> int:
    columns = getattr(terminal, "columns", None)
    if callable(columns):
        return max(10, columns() - 4)
    return 76


async def agents_panel(controller: Any) -> "CommandOutcome":
    """打开 /agents 管理面板：列表 → 详情与动作。

    `Use in this session` 执行 `/agent <名称>` 并返回它的结果；面板其余动作留在面板内。
    """

    from .cli_commands import CommandOutcome

    terminal = controller.terminal
    width = _panel_width(terminal)
    outcome = CommandOutcome()
    while True:
        entries = agent_entries(controller.registry.list(), controller.settings.agent)
        if not entries:
            await terminal.show_panel(AGENTS_TITLE, [PanelTab(AGENTS_TITLE, lines=[NO_AGENTS])])
            return outcome
        values, groups = agent_rows(entries)
        current = next((entry.name for entry in entries if entry.current), None)
        selected = await terminal.choose(AGENTS_TITLE, values, current=current, groups=groups)
        if selected is None:
            return outcome
        entry = next((item for item in entries if item.name == selected), None)
        if entry is None:
            continue
        result = await _open_agent(controller, entry, width)
        if result is not None:
            return result


async def _open_agent(controller: Any, entry: AgentEntry, width: int) -> "CommandOutcome | None":
    """Agent 详情：Details 页列信息，Actions 页执行动作；返回 /agent 的结果表示面板结束。"""

    terminal = controller.terminal
    notice: str | None = None
    while True:
        tabs = [
            PanelTab("Details", lines=detail_lines(entry, notice=notice, width=width)),
            PanelTab("Actions", values=action_rows(entry)),
        ]
        result = await terminal.show_panel(entry.name, tabs)
        if result is None:
            return None
        action = result[1]
        notice = None
        try:
            if action == "use":
                return await controller.dispatch(f"/agent {entry.name}")
            if action == "set_default":
                from .cli_settings import asave_settings

                path = await asave_settings({"agent": entry.name}, workspace=controller.workspace)
                notice = f"Saved {path}"
            if action == "delete":
                confirm = await terminal.choose(
                    f"Delete {entry.name}?", [("cancel", "Cancel"), ("delete", "Delete")],
                    current="cancel", filterable=False,
                )
                if confirm == "delete":
                    await asyncio.to_thread(controller.registry.delete, entry.name,
                                            active_name=controller.settings.agent)
                    return None
        except (ValueError, OSError, RuntimeError) as error:
            notice = f"Error: {error}"
