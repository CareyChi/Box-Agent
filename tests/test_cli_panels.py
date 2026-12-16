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
    rows = config_rows(CLISettings(effort="high", auto_compact=False, compact_mode="hybrid"))
    assert rows == [
        ("model", "model  default"),
        ("effort", "effort  high"),
        ("enable_default_effort", "启用默认effort  off"),
        ("enable_raccoon_auto_route", "启用Raccoon自动路由模型(低性价比)  off"),
        ("agent", "agent  hybrid"),
        ("permission_mode", "本次权限模式  default"),
        ("default_permission_mode", "默认权限模式  继承"),
        ("execution_profile", "execution_profile  standard"),
        ("theme", "theme  auto"),
        ("auto_compact", "auto_compact  off"),
        ("compact_mode", "Compact mode  hybrid"),
        ("summary_model", "摘要模型  跟随主会话"),
        ("verbose", "verbose  off"),
        ("editor_mode", "Editor mode  normal"),
        ("notification_channel", "Local notifications  auto"),
        ("enable_todo", "启用Todo工具  off"),
        ("enable_enhanced_logging", "启用增强日志  on"),
        ("reduce_test_tasks", "减少测试任务  off"),
        ("compact_threshold", "自动压缩阈值  default"),
        ("token_budget", "上下文 Token 预算  default"),
        ("conservative_compaction_reserve", "启用保守压缩预留  off"),
        ("tui", "终端显示模式  fullscreen"),
        ("model_profile_revision", "模型配置版本  default"),
        ("statusLine", "自定义状态行  off"),
        ("advanced", "高级设置  工具、模型、MCP、记忆等 ›"),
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
    assert cells == [USED_CELL] * 30 + ["⛶"] * 50 + ["⛝"] * 20
    overflow = context_cells({**BREAKDOWN, "messages": 1500, "free": 0})
    assert overflow == [USED_CELL] * 100


def test_context_view_places_legend_beside_grid_or_below_when_narrow():
    plain = cli_theme.resolve_theme("plain")
    wide = context_view(BREAKDOWN, model="fixture-model", display_name="Fixture", width=80, theme=plain)
    assert wide[0] == "  ⎿  Context usage"
    assert wide[1] == "     " + " ".join("⛁" * 10) + "   Fixture"
    assert wide[2][27:] == "fixture-model"
    assert wide[3][27:] == "300/1k tokens (30%)"
    assert wide[5][27:] == "Estimated tokens by category"
    assert wide[6][27:] == "⛁ System prompt: 100 (10%)"
    assert wide[7][27:] == "⛁ System tools: 50 (5%)"
    assert wide[14][27:] == "⛶ Free space: 500 (50%)"
    assert wide[15][27:] == "⛝ Autocompact buffer: 200 (20%)"
    assert wide[-1] == "     Auto-compact window:  1k tokens"

    narrow = context_view(BREAKDOWN, model="fixture-model", width=60, theme=plain)
    assert len(narrow) == len(wide) + 10
    assert narrow[1] == "     " + " ".join("⛁" * 10)
    assert narrow[10] == "     " + " ".join("⛝" * 10)
    assert narrow[11] == "     fixture-model"
    assert narrow[16].strip() == wide[6][27:]


def test_context_view_matches_snapshot_percentages_and_layout():
    from box_agent.utils import calculate_display_width

    breakdown = dict(system_prompt=3100, tool_definitions=19500, mcp_tools=6400,
                     mcp_instructions=1700, custom_agents=1900, memory_files=10400, skills=6700,
                     messages=93700, context_window=300000, input_limit=285000,
                     free=123600, auto_compact_reserve=33000)
    resources = {"MCP tools": ["tool"] * 67, "agents": ["agent"] * 14,
                 "memory files": ["one"] * 4, "skills": ["skill"] * 33}
    lines = context_view(breakdown, model="claude-sonnet-5-5", display_name="Sonnet 5.5",
                         width=80, theme=cli_theme.resolve_theme("plain"), resources=resources, deferred=True)
    assert len(lines) == 21
    assert lines[1][27:] == "Sonnet 5.5" and lines[2][27:] == "claude-sonnet-5-5"
    assert lines[3][27:] == "143.4k/300k tokens (48%)"
    assert lines[9][27:] == "⛁ MCP server instructions: 1.7k (0.6%)"
    assert lines[14][27:] == "⛶ Free space: 123.6k (41%)"
    assert lines[17].strip() == "Auto-compact window:  300k tokens"
    assert lines[19].strip() == "67 MCP tools (loaded on-demand) · 14 agents · 4 memory files · 33 skills"
    assert lines[20].strip() == "/context all to expand"
    assert all(calculate_display_width(line) <= 80 for line in lines)
    assert context_cells(breakdown) == ["⛁"] * 48 + ["⛶"] * 41 + ["⛝"] * 11
    dark = cli_theme.resolve_theme("dark", color=True)
    colored = context_view(breakdown, model="id", width=80, theme=dark)
    assert colored[2].startswith("     " + dark.ansi("⛁", "context-instructions"))


def test_context_view_over_the_trigger_line_has_no_free_cells():
    over_trigger = {**BREAKDOWN, "messages": 700, "auto_compact_reserve": 150, "free": 0}
    lines = context_view(over_trigger, model="fixture-model", width=60, theme=cli_theme.resolve_theme("plain"))
    assert lines[13].strip() == "850/1k tokens (85%)"
    assert context_cells(over_trigger) == [USED_CELL] * 85 + ["⛝"] * 15
    assert lines[24].strip() == "⛶ Free space: 0 (0%)"


def test_context_view_over_the_limit_scales_legend_to_used():
    over_limit = {**BREAKDOWN, "messages": 1500, "auto_compact_reserve": 0, "free": 0}
    lines = context_view(over_limit, model="fixture-model", width=60, theme=cli_theme.resolve_theme("plain"))
    assert lines[13].strip() == "1.6k/1k tokens (165%)"
    assert context_cells(over_limit) == [USED_CELL] * 100
    assert lines[23].strip() == "⛁ Messages: 1.5k (91%)"


def test_context_view_colors_cells_with_theme_tokens():
    dark = cli_theme.resolve_theme("dark", color=True)
    lines = context_view(BREAKDOWN, model="fixture-model", width=60, theme=dark)
    assert lines[1].strip() == " ".join([dark.ansi("⛁", "promptBorder")] * 10)
    assert lines[4].strip() == " ".join([dark.ansi("⛶", "inactive")] * 10)
    assert lines[10].strip() == " ".join([dark.ansi("⛝", "inactive")] * 10)
    assert dark.ansi("⛁", "context-mcp") in lines[18]
    assert dark.ansi("⛁", "context-instructions") in lines[19]
    assert dark.ansi("⛁", "context-messages") in lines[23]


def test_context_report_assigns_only_runtime_data_and_preserves_request_total(monkeypatch):
    import json
    from types import SimpleNamespace

    from box_agent import context_control
    from box_agent.cli_panels import context_used
    from box_agent.schema import Message
    from box_agent.terminal_context import context_report

    notes = {"mcp_server_instructions": [
        {"server_name": "docs", "instructions": "provider instructions", "source": "mcp_server"}
    ]}
    projected = [
        Message(role="system", content="agent\n--- MEMORY START ---\n[Core Memory]\nprivate\n--- MEMORY END ---"),
        Message(role="user", content="catalog", source="runtime", runtime_kind="skill_catalog"),
        Message(role="user", content="profile", source="runtime", name="agent_profile"),
        Message(role="user", content=json.dumps(notes), source="runtime", name="tool_descriptions"),
        Message(role="user", content=json.dumps(notes), name="tool_descriptions"),
    ]
    definitions = [SimpleNamespace(name="mcp-docs", server_name="docs", to_openai_schema=lambda: {"name": "docs"})]

    def breakdown(session, *, details):
        result = {"system_prompt": 100, "messages": 100, "tool_definitions": 60, "input_limit": 500,
                  "context_window": 500, "auto_compact_reserve": 50, "free": 190}
        details(session, projected, definitions, len, result)
        return result

    monkeypatch.setattr(context_control, "context_breakdown", breakdown)
    session = SimpleNamespace(agent=SimpleNamespace(), agent_profile=SimpleNamespace(skills=("safe",)),
                              skill_loader=SimpleNamespace(list_skills=lambda: ["safe", "denied"]))
    report, resources, deferred = context_report(session, [SimpleNamespace(name="one\x1b[31m\nagent")])
    assert context_used(report) == 260
    assert report["mcp_tools"] == 60 and report["tool_definitions"] == 0
    assert 0 < report["mcp_instructions"] < 10 and 0 < report["memory_files"] < 100
    assert report["custom_agents"] > 0 and report["skills"] > 0
    assert resources == {"MCP tools": ["mcp-docs"], "agents": ["one agent"],
                         "memory files": ["MEMORY.md"], "skills": ["safe"]}
    assert not deferred


def test_context_report_counts_only_stable_tool_descriptors_and_separate_instructions(monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace

    from box_agent import context_control
    from box_agent.cli_panels import context_used
    from box_agent.kernel.context_engine import _local_message_tokens
    from box_agent.schema import Message
    from box_agent.terminal_context import context_report
    from box_agent.tools.mcp_tool_search import TOOL_SEARCH_NAME
    from tests.test_stable_tool_exposure import BrowserTool, Remote, make

    catalog, exposure, search, engine = make()
    remote = Remote()
    remote.mcp_server_instructions = "Only use the currently selected workspace."
    catalog.replace_server("crm", [remote])
    engine.prepare_tools()
    result = asyncio.run(search.execute(tool_names=[BrowserTool.name, remote.name]))
    payload = json.loads(result.content)
    local, mcp = payload["activated"]
    assert local["source"] == "local" and mcp["server_name"] == "crm"
    assert payload["mcp_server_instructions"][0]["instructions"] == remote.mcp_server_instructions

    def size(descriptor):
        fields = ("name", "description", "tool_ref", "input_schema", "callable_function", "invocation")
        return len(json.dumps({k: descriptor[k] for k in fields}, ensure_ascii=False, separators=(",", ":")))

    startup = {**local, "name": "plan_read"}
    del startup["source"]
    projected = [
        Message(role="tool", name=TOOL_SEARCH_NAME, tool_call_id="discovery", content=result.content),
        Message(role="user", name="tool_descriptions", source="runtime", content=json.dumps(local)),
        Message(role="user", name="tool_descriptions", source="runtime", content=json.dumps(mcp)),
        Message(role="user", name="tool_descriptions", source="runtime", content=json.dumps(startup)),
        # 普通用户文字、其他工具字面相同的输出以及缺失 schema 的诊断不可误报。
        Message(role="user", name="tool_descriptions", content=json.dumps(local)),
        Message(role="tool", name="other", content=result.content),
        Message(role="tool", name=TOOL_SEARCH_NAME, content=json.dumps({"activated": [{**mcp, "name": "unknown"}]})),
        Message(role="tool", name=TOOL_SEARCH_NAME, content='{"activated": [{"name": "remote_lookup"}]}'),
    ]
    total = sum(_local_message_tokens(message, len) for message in projected)

    def breakdown(session, *, details):
        counts = {"system_prompt": 0, "messages": total, "tool_definitions": 17}
        details(session, projected, [], len, counts)
        return counts

    monkeypatch.setattr(context_control, "context_breakdown", breakdown)
    session = SimpleNamespace(agent=SimpleNamespace(mcp_tool_exposure=exposure), skill_loader=None)
    report, _, _ = context_report(session, [])
    assert report["mcp_tools"] == 2 * size(mcp)
    assert report["tool_definitions"] == 17 + 2 * size(local) + size(startup)
    assert report["mcp_instructions"] == len(remote.mcp_server_instructions)
    assert 0 < report["messages"] < total and context_used(report) == total + 17
