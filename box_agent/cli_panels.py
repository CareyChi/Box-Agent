"""设置面板与 /context 的内容与格式化（U13、U16，ui.md §5.5）。

组件只做格式化：数据由 cli_commands 经终端宿主服务取得，配置的读写与生效不在这里。
颜色只用 cli_theme 的令牌。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from itertools import zip_longest
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from . import cli_theme
from .schema import TokenUsage
from .utils import calculate_display_width

if TYPE_CHECKING:
    from .session_stats import SessionStats

__all__ = [
    "CONFIG_KEYS",
    "SUMMARY_MODEL_LABELS",
    "CONFIG_LABELS",
    "EXPORT_CHOICES",
    "THEMES",
    "UsageAccumulator",
    "UsageTotals",
    "config_rows",
    "context_cells",
    "token_label",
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
    "model", "effort", "enable_default_effort", "enable_raccoon_auto_route",
    "agent", "permission_mode", "execution_profile", "theme",
    "auto_compact", "compact_mode", "summary_model", "verbose", "editor_mode", "notification_channel", "enable_todo",
    "enable_enhanced_logging", "reduce_test_tasks",
    "compact_threshold", "token_budget", "conservative_compaction_reserve", "tui", "model_profile_revision",
)

# Config 标签里的显示名称；其余项按设置键显示。
CONFIG_LABELS = {
    "enable_default_effort": "启用默认effort",
    "enable_todo": "启用Todo工具",
    "enable_enhanced_logging": "启用增强日志",
    "reduce_test_tasks": "减少测试任务",
    "permission_mode": "本次权限模式",
    "compact_threshold": "自动压缩阈值",
    "token_budget": "上下文 Token 预算",
    "conservative_compaction_reserve": "启用保守压缩预留",
    "tui": "终端显示模式",
    "model_profile_revision": "模型配置版本",
    "enable_raccoon_auto_route": "启用Raccoon自动路由模型(低性价比)",
    "compact_mode": "Compact mode",
    "summary_model": "摘要模型",
    "editor_mode": "Editor mode",
    "notification_channel": "Local notifications",
}

SUMMARY_MODEL_LABELS = {"local": "本地摘要", "session": "跟随主会话"}

GRID_SIZE = 10
NARROW_COLUMNS = 60
USED_CELL = "⛁"
RESERVE_CELL = "⛝"
FREE_CELL = "⛶"
CONTEXT_CATEGORIES = (
    ("system_prompt", "System prompt", "promptBorder"),
    ("tool_definitions", "System tools", "inactive"),
    ("mcp_tools", "MCP tools", "context-mcp"),
    ("mcp_instructions", "MCP server instructions", "context-instructions"),
    ("custom_agents", "Custom agents", "suggestion"),
    ("memory_files", "Memory files", "claude"),
    ("skills", "Skills", "warning"),
    ("messages", "Messages", "context-messages"),
    ("free", "Free space", "inactive"),
    ("auto_compact_reserve", "Autocompact buffer", "inactive"),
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


def config_rows(
    settings: Any, *, default_permission: str | None = None, status_line: bool = False,
) -> list[tuple[str, str]]:
    """会话值与用户级启动默认值分列显示。"""
    rows = []
    for key in CONFIG_KEYS:
        value = getattr(settings, key)
        display = SUMMARY_MODEL_LABELS[value] if key == "summary_model" else setting_value(value)
        rows.append((key, f"{CONFIG_LABELS.get(key, key)}  {display}"))
        if key == "permission_mode":
            rows.append(("default_permission_mode", f"默认权限模式  {default_permission or '继承'}"))
    rows.append(("statusLine", f"自定义状态行  {setting_value(status_line)}"))
    rows.append(("advanced", "高级设置  工具、模型、MCP、记忆等 ›"))
    return rows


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


def token_label(value: int, *, exact: bool = False) -> str:
    """占用数显示一位小数；档位保留真实端点，不把 1,048,576 截成 1m。"""
    if value < 1000:
        return str(value)
    scale, suffix = (1_000_000, "m") if value >= 1_000_000 else (1_000, "k")
    precision = len(str(scale)) - 1 if exact else 1
    return f"{value / scale:.{precision}f}".rstrip("0").rstrip(".") + suffix


def _percent(value: int, total: int) -> str:
    ratio = 100 * value / total
    if 0 < ratio < 0.1:
        return "<0.1%"
    return f"{ratio:.1f}%" if 0 < ratio < 1 else f"{int(ratio + 0.5)}%"


def context_used(breakdown: Mapping[str, int]) -> int:
    return sum(breakdown.get(key, 0) for key, _, _ in CONTEXT_CATEGORIES[:-2])


def _grid_cells(breakdown: Mapping[str, int]) -> list[tuple[str, str]]:
    """先固定总占用格数，再按各类余数分配零头，避免吞掉占比接近一格的类别。"""
    used = context_used(breakdown)
    total = max(1, breakdown.get("context_window") or breakdown["input_limit"], used)
    filled = round(100 * used / total)
    categories = CONTEXT_CATEGORIES[:-2]
    parts = [divmod(100 * breakdown.get(key, 0), total) for key, _, _ in categories]
    sizes = [size for size, _ in parts]
    order = sorted(range(len(parts)), key=lambda i: parts[i][1], reverse=True)
    for index in order[:filled - sum(sizes)]:
        sizes[index] += 1
    cells = [(USED_CELL, color) for (_, _, color), n in zip(categories, sizes) for _ in range(n)]
    reserve = min(100 - filled, round(100 * breakdown.get("auto_compact_reserve", 0) / total))
    cells.extend([(FREE_CELL, "inactive")] * (100 - filled - reserve))
    cells.extend([(RESERVE_CELL, "inactive")] * reserve)
    return cells


def context_cells(breakdown: Mapping[str, int]) -> list[str]:
    return [symbol for symbol, _ in _grid_cells(breakdown)]


def context_view(
    breakdown: Mapping[str, int], *, model: str, width: int, theme: cli_theme.Theme,
    display_name: str | None = None, resources: Mapping[str, Sequence[str]] | None = None,
    expanded: bool = False, deferred: bool = False,
) -> list[str]:
    """会话中的上下文快照：宽屏左图右文，窄屏改为上下排列。"""
    from .cli_renderer import _wrap_ansi_text

    limit = max(1, breakdown.get("context_window") or breakdown["input_limit"])
    used = context_used(breakdown)
    total = max(limit, used, 1)

    def dim(text: str) -> str:
        return theme.ansi(text, "inactive")

    window = token_label(limit, exact=True)
    text = [
        display_name or model, dim(model), dim(f"{token_label(used)}/{window} tokens ({_percent(used, limit)})"),
        "", dim("Estimated tokens by category"),
    ]
    for key, label, color in CONTEXT_CATEGORIES:
        count = breakdown.get(key, 0)
        icon = {"free": FREE_CELL, "auto_compact_reserve": RESERVE_CELL}.get(key, USED_CELL)
        caption = dim(label) if icon == RESERVE_CELL else label
        text.append(theme.ansi(icon, color) + " " + caption + ": " +
                    dim(f"{token_label(count)} ({_percent(count, total)})"))

    cells = _grid_cells(breakdown)
    margin = " " * (5 if width >= 28 else 0)
    room = max(1, width - len(margin))
    grid = [
        " ".join(theme.ansi(symbol, color) for symbol, color in cells[i:i + GRID_SIZE])
        for i in range(0, len(cells), GRID_SIZE)
    ]
    side = GRID_SIZE * 2 + 2
    wide = width > NARROW_COLUMNS and room >= side + max(map(calculate_display_width, text[4:]))
    legend = [part for line in text for part in _wrap_ansi_text(line, room - side if wide else room)]
    if wide:
        body = [(row + " " * (side - calculate_display_width(row)) + label).rstrip()
                for row, label in zip_longest(grid, legend, fillvalue="")]
    else:
        body = [*grid, *legend]
    body += ["", theme.ansi("Auto-compact window:", "text", bold=True) + f"  {window} tokens"]
    if resources is not None:
        counts = [f"{len(items)} {label}" + (" (loaded on-demand)" if label == "MCP tools" and deferred else "")
                  for label, items in resources.items()]
        body += ["", dim(" · ".join(counts))]
        if expanded:
            for label, items in resources.items():
                if items:
                    body += ["", theme.ansi(label, "text", bold=True), *("  " + dim(item) for item in items)]
        else:
            body.append(dim("/context all to expand"))

    title = "  " + dim("⎿") + "  " + theme.ansi("Context usage", "text", bold=True)
    return [*_wrap_ansi_text(title, max(1, width)),
            *(margin + line if line else "" for row in body for line in _wrap_ansi_text(row, room))]
