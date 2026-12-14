"""设置面板与 /context 的内容与格式化测试（U13、U16，ui.md §5.5）。"""

from __future__ import annotations

import io

from box_agent import cli_theme
from box_agent.cli_panels import (
    USED_CELL,
    UsageAccumulator,
    config_rows,
    context_cells,
    context_view,
    interactive_panels,
    status_lines,
    theme_choices,
    usage_lines,
)
from box_agent.cli_settings import CLISettings
from box_agent.schema import TokenUsage

BREAKDOWN = {
    "input_limit": 1000, "system_prompt": 100, "tool_definitions": 50, "messages": 150,
    "auto_compact_reserve": 200, "free": 500,
}


class _Stream(io.StringIO):
    def __init__(self, tty: bool) -> None:
        super().__init__()
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def _status_kwargs(**overrides):
    values = dict(
        version="1.0.0", session_id="session-1", workspace="/work", agent="hybrid", model="fixture",
        provider="openai",
        effort="default", permission_mode="default", tool_count=3, mcp_servers=[], settings_files=[],
    )
    values.update(overrides)
    return values


def test_interactive_panels_require_a_terminal():
    assert interactive_panels(_Stream(True), {}) is True
    assert interactive_panels(_Stream(False), {}) is False
    assert interactive_panels(_Stream(True), {"TERM": "dumb"}) is False


def test_status_lines_list_mcp_servers_and_settings_files():
    lines = status_lines(**_status_kwargs(
        mcp_servers=[{"name": "docs", "state": "connected", "tool_count": 2}],
        settings_files=["/home/user/.box-agent/config/cli-settings.json"]))
    assert lines == [
        "Version: 1.0.0",
        "Session ID: session-1",
        "Workspace: /work",
        "Agent: hybrid",
        "Model: fixture",
        "Provider: openai",
        "Effort: default",
        "Permission mode: default",
        "Tools: 3",
        "MCP server: docs · connected · 2 tools",
        "Settings file: /home/user/.box-agent/config/cli-settings.json",
    ]
    assert status_lines(**_status_kwargs())[-2:] == ["MCP servers: none", "Settings files: none"]


def test_config_rows_show_name_and_current_value():
    rows = config_rows(CLISettings(effort="high", auto_compact=False))
    assert rows == [
        ("model", "model  default"),
        ("effort", "effort  high"),
        ("agent", "agent  hybrid"),
        ("permission_mode", "permission_mode  default"),
        ("execution_profile", "execution_profile  standard"),
        ("theme", "theme  auto"),
        ("auto_compact", "auto_compact  off"),
        ("verbose", "verbose  off"),
        ("editor_mode", "Editor mode  normal"),
        ("notification_channel", "Local notifications  auto"),
    ]


def test_theme_choices_mark_the_current_theme():
    assert theme_choices("dark") == [
        ("auto", "auto"), ("dark", "dark ✔"), ("light", "light"), ("plain", "plain"),
    ]


def test_usage_accumulator_sums_reported_responses():
    usage = UsageAccumulator()
    usage.add(TokenUsage(prompt_tokens=100, completion_tokens=10, total_tokens=110,
                         cache_read_input_tokens=40, cache_read_input_tokens_reported=True))
    usage.add(TokenUsage(prompt_tokens=200, completion_tokens=20, total_tokens=220))
    assert (usage.total.input_tokens, usage.total.output_tokens, usage.total.cache_read_tokens) == (300, 30, 40)
    assert usage.total.cache_read_reported is True
    assert (usage.last.input_tokens, usage.last.output_tokens, usage.last.cache_read_tokens) == (200, 20, 0)
    assert usage.last.cache_read_reported is False


def test_usage_accumulator_keeps_the_last_response_for_the_main_agent_only():
    usage = UsageAccumulator()
    usage.add(TokenUsage(prompt_tokens=100, completion_tokens=10, total_tokens=110))
    usage.add_total(TokenUsage(prompt_tokens=50, completion_tokens=5, total_tokens=55,
                                cache_read_input_tokens=7, cache_read_input_tokens_reported=True))

    assert (usage.total.input_tokens, usage.total.output_tokens, usage.total.cache_read_tokens) == (150, 15, 7)
    assert usage.total.cache_read_reported is True
    assert (usage.last.input_tokens, usage.last.output_tokens, usage.last.cache_read_tokens) == (100, 10, 0)
    assert usage.last.cache_read_reported is False


def test_usage_lines_show_totals_last_response_and_unreported_cache():
    usage = UsageAccumulator()
    assert usage_lines(usage) == [
        "Session total: input 0 · output 0 · cache read not reported",
        "Last response: no response yet",
    ]
    usage.add(TokenUsage(prompt_tokens=100, completion_tokens=10, total_tokens=110,
                         cache_read_input_tokens=40, cache_read_input_tokens_reported=True))
    assert usage_lines(usage) == [
        "Session total: input 100 · output 10 · cache read 40",
        "Last response: input 100 · output 10 · cache read 40",
    ]


def test_context_cells_split_used_reserve_and_free():
    cells = context_cells(BREAKDOWN)
    assert len(cells) == 100
    assert cells.count(USED_CELL) == 30 and cells.count("⛝") == 20 and cells.count("⛶") == 50
    assert cells[:30] == [USED_CELL] * 30 and cells[30:50] == ["⛝"] * 20
    overflow = context_cells({**BREAKDOWN, "messages": 1500, "free": 0})
    assert overflow.count(USED_CELL) == 100


def test_context_view_places_legend_beside_grid_or_below_when_narrow():
    plain = cli_theme.resolve_theme("plain")
    wide = context_view(BREAKDOWN, model="fixture-model", width=80, theme=plain)
    assert wide[0] == "fixture-model · 300/1000 tokens"
    assert len(wide) == 11
    assert wide[1] == "⛁" * 10 + "  System prompt: 100 (10.0%)"
    assert wide[4] == "⛝" * 10 + "  Autocompact reserve: 200 (20.0%)"
    assert wide[5].endswith("  Free: 500 (50.0%)")
    assert wide[10] == "⛶" * 10

    narrow = context_view(BREAKDOWN, model="fixture-model", width=60, theme=plain)
    assert len(narrow) == 16
    assert narrow[1] == "⛁" * 10 and narrow[10] == "⛶" * 10
    assert narrow[11:] == [
        "System prompt: 100 (10.0%)",
        "Tool definitions: 50 (5.0%)",
        "Messages: 150 (15.0%)",
        "Autocompact reserve: 200 (20.0%)",
        "Free: 500 (50.0%)",
    ]


def test_context_view_over_the_trigger_line_has_no_free_cells():
    plain = cli_theme.resolve_theme("plain")
    over_trigger = {**BREAKDOWN, "messages": 700, "auto_compact_reserve": 150, "free": 0}
    lines = context_view(over_trigger, model="fixture-model", width=60, theme=plain)

    assert lines[0] == "fixture-model · 850/1000 tokens"
    assert "".join(lines[1:11]) == USED_CELL * 85 + "⛝" * 15
    assert lines[11:] == [
        "System prompt: 100 (10.0%)",
        "Tool definitions: 50 (5.0%)",
        "Messages: 700 (70.0%)",
        "Autocompact reserve: 150 (15.0%)",
        "Free: 0 (0.0%)",
    ]


def test_context_view_over_the_limit_scales_legend_to_used():
    plain = cli_theme.resolve_theme("plain")
    over_limit = {**BREAKDOWN, "messages": 1500, "auto_compact_reserve": 0, "free": 0}
    lines = context_view(over_limit, model="fixture-model", width=60, theme=plain)

    assert lines[0] == "fixture-model · 1650/1000 tokens"
    assert "".join(lines[1:11]) == USED_CELL * 100
    assert lines[11:] == [
        "System prompt: 100 (6.1%)",
        "Tool definitions: 50 (3.0%)",
        "Messages: 1500 (90.9%)",
        "Autocompact reserve: 0 (0.0%)",
        "Free: 0 (0.0%)",
    ]


def test_context_view_colors_cells_with_theme_tokens():
    dark = cli_theme.resolve_theme("dark", color=True)
    lines = context_view(BREAKDOWN, model="fixture-model", width=60, theme=dark)
    assert lines[0] == "fixture-model · 300/1000 tokens"
    assert lines[1] == dark.ansi("⛁" * 10, "claude")
    assert lines[4].startswith(dark.ansi("⛝" * 10, "warning"))
    assert lines[10] == dark.ansi("⛶" * 10, "subtle")
    assert lines[11] == "System prompt: 100 (10.0%)"
