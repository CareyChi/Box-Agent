"""设置面板与 /context 的内容与格式化（U13、U16，ui.md §5.5）。

组件只做格式化：数据由 cli_commands 经终端宿主服务取得，配置的读写与生效不在这里。
颜色只用 cli_theme 的令牌。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from itertools import groupby
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from . import cli_theme
from .schema import TokenUsage

if TYPE_CHECKING:
    from .session_stats import SessionStats

__all__ = [
    "CONFIG_KEYS",
    "CONFIG_LABELS",
    "EXPORT_CHOICES",
    "THEMES",
    "UsageAccumulator",
    "UsageTotals",
    "config_rows",
    "context_cells",
    "context_view",
    "copy_receipt",
    "interactive_panels",
    "stats_lines",
    "status_lines",
    "theme_choices",
    "usage_lines",
]


THEMES = ("auto", "dark", "light", "plain")
EXPORT_CHOICES = [
    ("copy", "Copy to clipboard  Copy the conversation to your system clipboard"),
    ("save", "Save to file  Save the conversation to a file in the current directory"),
]

# Config 标签里可修改的设置项：布尔值直接切换，枚举值弹出选择器，模型进入模型选择器。
CONFIG_KEYS = (
    "model", "effort", "agent", "permission_mode", "execution_profile", "theme", "auto_compact", "verbose",
    "editor_mode", "notification_channel",
)

# Config 标签里的显示名称；其余项按设置键显示。
CONFIG_LABELS = {
    "editor_mode": "Editor mode",
    "notification_channel": "Local notifications",
}

GRID_SIZE = 10
NARROW_COLUMNS = 60
USED_CELL = "⛁"
RESERVE_CELL = "⛝"
FREE_CELL = "⛶"
CELL_TOKENS = {USED_CELL: "claude", RESERVE_CELL: "warning", FREE_CELL: "subtle"}

CONTEXT_CATEGORIES = (
    ("system_prompt", "System prompt"),
    ("tool_definitions", "Tool definitions"),
    ("messages", "Messages"),
    ("auto_compact_reserve", "Autocompact reserve"),
    ("free", "Free"),
)


def interactive_panels(stream=None, env: Mapping[str, str] | None = None) -> bool:
    """面板只在交互终端出现：stdout 非 TTY 或 TERM=dumb 时保持文本输出。"""

    output = sys.stdout if stream is None else stream
    environment = os.environ if env is None else env
    return output.isatty() and environment.get("TERM") != "dumb"


def status_lines(*, version: str, session_id: str, workspace: str, agent: str, model: str, provider: str, effort: str,
                 permission_mode: str, tool_count: int, mcp_servers: Sequence[Mapping[str, Any]],
                 settings_files: Sequence[Any]) -> list[str]:
    """Status 标签（只读）：会话、模型、权限、工具、MCP 与生效的设置文件。"""

    lines = [
        f"Version: {version}",
        f"Session ID: {session_id}",
        f"Workspace: {workspace}",
        f"Agent: {agent}",
        f"Model: {model}",
        f"Provider: {provider}",
        f"Effort: {effort}",
        f"Permission mode: {permission_mode}",
        f"Tools: {tool_count}",
    ]
    if mcp_servers:
        lines.extend(
            f"MCP server: {server['name']} · {server['state']} · {server['tool_count']} tools"
            for server in mcp_servers
        )
    else:
        lines.append("MCP servers: none")
    if settings_files:
        lines.extend(f"Settings file: {path}" for path in settings_files)
    else:
        lines.append("Settings files: none")
    return lines


def stats_lines(stats: SessionStats) -> list[str]:
    """当前工作区的历史用量；按天的汇总包含无调用的日期。"""

    if not stats.sessions:
        return ["No stats yet"]
    lines = [f"Sessions: {stats.sessions}", f"Messages: {stats.messages}", f"Active days: {stats.active_days}"]
    lines.extend(f"{name}: input {usage.input_tokens} · output {usage.output_tokens}"
                 for name, usage in sorted(stats.tokens_by_model.items()))
    lines.extend(f"{day.isoformat()}: {count} tokens" for day, count in sorted(stats.daily_tokens.items()))
    return lines


def copy_receipt(result: Mapping[str, Any]) -> str:
    """交互终端回执不显示复制的原文。"""

    note = (f"Also written to {result['path']}" if result["path"]
            else "Could not write the temporary file.")
    return (f"  ⎿  Copied to clipboard ({result['characters']} characters, {result['lines']} lines)\n"
            f"     {note}")


def setting_value(value: Any) -> str:
    """设置项在 Config 标签里的当前值文本。"""

    if value is None:
        return "default"
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value)


def config_rows(settings: Any) -> list[tuple[str, str]]:
    """Config 标签的列表项：每项一行 `<名称>  <当前值>`。"""

    return [(key, f"{CONFIG_LABELS.get(key, key)}  {setting_value(getattr(settings, key))}")
            for key in CONFIG_KEYS]


def theme_choices(current: str) -> list[tuple[str, str]]:
    """主题选择器选项：当前项标 `✔`。"""

    return [(name, f"{name} ✔" if name == current else name) for name in THEMES]


@dataclass
class UsageTotals:
    """一次或多次响应中服务商实际报告的 token 数。"""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_read_reported: bool = False


class UsageAccumulator:
    """会话累计用量（仅进程内，不持久化）：只累加服务商实际报告的数据。"""

    def __init__(self) -> None:
        self.total = UsageTotals()
        self.last: UsageTotals | None = None

    def add(self, usage: TokenUsage) -> None:
        """累加一次响应报告的 usage。"""

        last = self._reported(usage)
        self._fold(last)
        self.last = last

    def add_total(self, usage: TokenUsage) -> None:
        """只累加会话累计值，不更新“最近一次响应”（子代理的模型调用）。"""

        self._fold(self._reported(usage))

    @staticmethod
    def _reported(usage: TokenUsage) -> UsageTotals:
        reported = usage.reported_usage()
        return UsageTotals(
            input_tokens=reported["prompt_tokens"],
            output_tokens=reported["completion_tokens"],
            cache_read_tokens=reported.get("cached_tokens", 0),
            cache_read_reported="cached_tokens" in reported,
        )

    def _fold(self, totals: UsageTotals) -> None:
        self.total.input_tokens += totals.input_tokens
        self.total.output_tokens += totals.output_tokens
        self.total.cache_read_tokens += totals.cache_read_tokens
        self.total.cache_read_reported = self.total.cache_read_reported or totals.cache_read_reported


def usage_lines(usage: UsageAccumulator) -> list[str]:
    """Usage 标签（只读）：本会话累计与最近一次响应的输入、输出、缓存读取 token。"""

    def row(label: str, totals: UsageTotals | None) -> str:
        if totals is None:
            return f"{label}: no response yet"
        cache = str(totals.cache_read_tokens) if totals.cache_read_reported else "not reported"
        return (f"{label}: input {totals.input_tokens} · output {totals.output_tokens} · cache read {cache}")

    return [
        row("Session total", usage.total),
        row("Last response", usage.last),
    ]


def context_used(breakdown: Mapping[str, int]) -> int:
    """已用 token：系统提示词、工具定义、消息三类之和。"""

    return breakdown["system_prompt"] + breakdown["tool_definitions"] + breakdown["messages"]


def context_cells(breakdown: Mapping[str, int]) -> list[str]:
    """把占用换算成 10×10 网格的 100 个格子：已用、自动压缩预留、空闲。"""

    limit = breakdown["input_limit"]
    used = min(GRID_SIZE * GRID_SIZE, round(context_used(breakdown) * 100 / limit))
    reserve = min(GRID_SIZE * GRID_SIZE - used, round(breakdown["auto_compact_reserve"] * 100 / limit))
    return ([USED_CELL] * used + [RESERVE_CELL] * reserve
            + [FREE_CELL] * (GRID_SIZE * GRID_SIZE - used - reserve))


def context_view(breakdown: Mapping[str, int], *, model: str, width: int,
                 theme: cli_theme.Theme) -> list[str]:
    """按 ui.md §5.5 输出 /context：首行模型与已用/上限，10×10 网格与图例。

    宽终端图例排在网格右侧，窄终端（≤ 60 列）排在网格下方。
    """

    limit = breakdown["input_limit"]
    used = context_used(breakdown)
    # 图例占比与网格同基数：五类之和（上限与已用中的较大者）对应 100 个格子。
    total = max(limit, used)
    cells = context_cells(breakdown)
    grid = [
        "".join(theme.ansi("".join(run), token)
                for token, run in groupby(cells[row * GRID_SIZE:(row + 1) * GRID_SIZE], key=CELL_TOKENS.get))
        for row in range(GRID_SIZE)
    ]
    legend = [
        f"{label}: {breakdown[key]} ({breakdown[key] / total * 100:.1f}%)"
        for key, label in CONTEXT_CATEGORIES
    ]
    if width > NARROW_COLUMNS:
        body = [f"{grid[index]}  {legend[index]}" if index < len(legend) else grid[index]
                for index in range(GRID_SIZE)]
    else:
        body = [*grid, *legend]
    return [f"{model} · {used}/{limit} tokens", *body]
