from __future__ import annotations

import io

import pytest

from box_agent import cli_theme
from box_agent.agent import Agent, Colors as AgentColors
from box_agent.cli_renderer import (
    CliRenderer,
    Colors,
    SPINNER_FRAMES,
    SPINNER_STATIC,
    TerminalRenderer,
    _format_size,
    _format_token_count,
)
from box_agent.events import (
    ContentEvent,
    DoneEvent,
    ErrorEvent,
    LLMOutputEvent,
    PermissionRequestEvent,
    PlanSnapshotEvent,
    StepEnd,
    StepStart,
    StopReason,
    SubAgentEvent,
    SummarizationEvent,
    ThinkingEvent,
    TokenUsageEvent,
    ToolCallResult,
    ToolCallStart,
)
from box_agent.utils.terminal_utils import ANSI_ESCAPE_RE, calculate_display_width


@pytest.mark.parametrize("streaming", [False, True])
def test_step_limit_does_not_repeat_rendered_summary(capsys, streaming) -> None:
    renderer = CliRenderer()
    summary = "Saved partial results; two checks remain."
    renderer.render(ContentEvent(summary, _streaming=streaming))
    renderer.render(StepEnd(step=2, elapsed_seconds=1, total_elapsed_seconds=2))
    renderer.render(DoneEvent(StopReason.MAX_STEPS, summary))

    output = capsys.readouterr().out
    assert output.count(summary) == 1
    assert "Step limit reached" in output


@pytest.mark.parametrize("boundary", [StepStart(step=2, max_steps=2), DoneEvent(StopReason.END_TURN, "earlier")])
def test_step_limit_preserves_fallback_after_earlier_output(capsys, boundary) -> None:
    renderer = CliRenderer()
    renderer.render(ContentEvent("earlier"))
    renderer.render(boundary)
    renderer.render(ContentEvent("", _streaming=True, _header=True))
    fallback = "Task couldn't be completed after 1 steps."
    renderer.render(DoneEvent(StopReason.MAX_STEPS, fallback))

    output = capsys.readouterr().out
    assert output.count(fallback) == 1
    assert "Step limit reached" not in output


def test_cli_renderer_preserves_basic_content_and_cancellation_output(capsys) -> None:
    renderer = CliRenderer()

    renderer.render(ContentEvent("hello"))
    renderer.render(DoneEvent(StopReason.CANCELLED, "ignored"))

    output = capsys.readouterr().out
    assert "\x1b" not in output
    assert output == (
        "\n🤖 Assistant:\n"
        "hello\n"
        "\n⚠️  Task cancelled by user.\n"
    )


@pytest.mark.parametrize("renderer_type", [CliRenderer, TerminalRenderer])
def test_resource_shedding_reports_no_summary_call(renderer_type, capsys):
    renderer = renderer_type(theme=cli_theme.resolve_theme("plain"))
    renderer.render(SummarizationEvent(
        estimated_tokens=5000, api_tokens=5000, token_limit=4000,
        estimated_after=3000, mode="resource_shedding", summary_calls=0,
        micro_compacted=2,
        resource_shedding={"tokens_before": 5000, "tokens_after": 3000,
                           "tokens_saved": 2000, "transformed": 2},
    ))
    output = capsys.readouterr().out.lower()
    assert "unloaded" in output and "resource" in output
    assert "no summary model call" in output
    assert "full summary" not in output


def test_cli_renderer_respects_explicit_color_theme_and_env(capsys, monkeypatch) -> None:
    colored = CliRenderer(theme=cli_theme.resolve_theme("auto", color=True))
    colored.render(ContentEvent("hello"))
    colored.render(DoneEvent(StopReason.CANCELLED, "ignored"))
    assert capsys.readouterr().out == (
        f"\n{Colors.BOLD}{Colors.BRIGHT_BLUE}🤖 Assistant:{Colors.RESET}\n"
        "hello\n"
        f"\n{Colors.BRIGHT_YELLOW}⚠️  Task cancelled by user.{Colors.RESET}\n"
    )

    monkeypatch.setattr("box_agent.cli_renderer.sys.stdout", _FakeTty())
    monkeypatch.setenv("NO_COLOR", "1")
    assert CliRenderer().theme.enabled is False
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "dumb")
    assert CliRenderer().theme.enabled is False


def test_cli_renderer_preserves_stream_flush_and_tool_visibility(capsys) -> None:
    renderer = CliRenderer(theme=cli_theme.resolve_theme("auto", color=True))

    renderer.render(ContentEvent("stream", _streaming=True))
    assert renderer.streaming_active is True
    renderer.render(ToolCallStart("hidden", "bash", {"cmd": "pwd"}, user_visible=False))
    renderer.render(ToolCallStart("visible", "bash", {"cmd": "pwd"}))

    output = capsys.readouterr().out
    assert output.startswith("stream\n")
    assert "hidden" not in output
    assert f"{Colors.BRIGHT_YELLOW}🔧 Tool Call:{Colors.RESET}" in output
    assert '"cmd": "pwd"' in output
    assert renderer.streaming_active is False


def test_cli_renderer_renders_memory_search_results_and_size_labels(capsys) -> None:
    renderer = CliRenderer()

    renderer.render(
        ToolCallResult(
            "memory-1",
            "memory_search",
            True,
            "matched",
            raw_output={
                "type": "memory_search",
                "query": "preference",
                "matched_memories": [{"text": "Concise responses"}],
            },
        )
    )

    output = capsys.readouterr().out
    assert "✓ Result:" in output
    assert "🧠 Matched memories:" in output
    assert "Concise responses" in output
    assert _format_size(0) == "0B"
    assert _format_size(1024) == "1.0KB"
    assert _format_size(-1) == "?"


def test_agent_legacy_renderer_entrypoint_delegates_to_cli_renderer(capsys) -> None:
    agent = object.__new__(Agent)
    agent._streaming_active = False

    agent._render_event(ContentEvent("compatibility"))

    assert "compatibility" in capsys.readouterr().out
    assert AgentColors is Colors


class _FakeTty(io.StringIO):
    def isatty(self) -> bool:
        return True


def _make_theme(
    name: str = "dark",
    *,
    env: dict[str, str] | None = None,
    color: bool | None = None,
) -> cli_theme.Theme:
    base_env = {"COLORTERM": "truecolor"} if env is None else env
    return cli_theme.resolve_theme(name, env=base_env, stream=_FakeTty(), color=color)


def _strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text)


def test_terminal_renderer_user_echo_multiline_and_tokens(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80)

    renderer.render_user_echo("第一行\n第二行")
    output = capsys.readouterr().out.splitlines()

    assert output == [
        theme.code("userMessageBackground", background=True) + theme.ansi("❯ ", "inactive")
        + theme.ansi("第一行" + " " * 72, "userMessageBackground", background=True),
        theme.code("userMessageBackground", background=True) + theme.ansi("  ", "inactive")
        + theme.ansi("第二行" + " " * 72, "userMessageBackground", background=True),
    ]


def test_terminal_renderer_user_echo_plain_no_escape(capsys) -> None:
    renderer = TerminalRenderer(theme="plain", width=40)

    renderer.render_user_echo("hello\nworld")
    output = capsys.readouterr().out

    assert "\x1b" not in output
    assert output.splitlines() == ["❯ hello", "  world"]


def test_terminal_renderer_markdown_elements_and_tokens(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80)

    md = (
        "# Heading\n"
        "Use **bold**, *italic*, `code`, and [Docs](https://example.com).\n"
        "> Quoted text\n"
        "- item one\n"
        "  - nested item\n"
        "1. first\n"
    )
    renderer.render(ContentEvent(md, _streaming=False))
    raw = capsys.readouterr().out
    lines = raw.splitlines()

    assert lines[0] == theme.ansi("● ", "text") + theme.ansi("Heading", "text", bold=True)
    assert theme.ansi("bold", "text", bold=True) in lines[1]
    assert theme.ansi("italic", "text", italic=True) in lines[1]
    assert theme.ansi("code", "permission") in lines[1]
    assert theme.ansi("Docs", "text", underline=True) in lines[1]
    assert _strip_ansi(lines[1]) == "  Use bold, italic, code, and Docs."
    assert "https://example.com" not in lines[1]
    assert lines[2].startswith("  " + theme.ansi("▎ ", "inactive"))
    assert _strip_ansi(lines[2]) == "  ▎ Quoted text"
    assert _strip_ansi(lines[3]) == "  - item one"
    assert _strip_ansi(lines[4]) == "    - nested item"
    assert _strip_ansi(lines[5]) == "  1. first"


def test_assistant_controls_stripped_across_stream_boundaries_and_in_code(capsys) -> None:
    renderer = TerminalRenderer(theme="plain", width=80)
    renderer.render(ContentEvent("a\x1b[", _streaming=True))
    renderer.render(ContentEvent("2Jb\x1b]0;forged", _streaming=True))
    renderer.render(ContentEvent("\x07c\x00\x9b?25ld\r!\n"
                                 "```\n\x1b[33mprint(1)\x1b[0m\n```", _streaming=False))
    assert capsys.readouterr().out.splitlines() == ["● abcd!", "", "  print(1)", ""]


def test_terminal_renderer_streaming_chunks_code_block_and_table(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80)

    chunks = [
        "Intro **bo",
        "ld**\n```py",
        "thon\nx = ",
        "1 + 2\n``",
        "`\n| 名称 | 值 |\n| --- | --- |\n| 数量 | ",
        "42 |\nTail.",
    ]
    for chunk in chunks:
        renderer.render(ContentEvent(chunk, _streaming=True))
    renderer.render(DoneEvent(StopReason.END_TURN, ""))

    raw = capsys.readouterr().out
    plain_lines = [_strip_ansi(line) for line in raw.splitlines()]

    assert plain_lines[0] == "● Intro bold"
    # 代码块不画边框，前后各空一行
    assert "┌" not in raw and "└" not in raw
    code_idx = next(i for i, line in enumerate(plain_lines) if "x = 1 + 2" in line)
    assert plain_lines[code_idx - 1] == ""
    assert plain_lines[code_idx + 1] == ""
    assert plain_lines[code_idx].startswith("  ")
    # 表格使用 │ 与 ─ 绘制
    table_lines = [line for line in plain_lines if "│" in line]
    assert len(table_lines) == 3
    assert "名称" in table_lines[0] and "值" in table_lines[0]
    assert "─" in table_lines[1]
    assert "数量" in table_lines[2] and "42" in table_lines[2]
    assert plain_lines[-3:-1] == ["  Tail.", ""]
    assert " · done " in plain_lines[-1]


@pytest.mark.parametrize("width", [40, 60, 80])
def test_terminal_renderer_cjk_wrapping_respects_terminal_width(capsys, width: int) -> None:
    renderer = TerminalRenderer(theme="plain", width=width)
    cjk_text = "这是一段用于测试中文宽字符与ASCII混排折行效果的长文本示例1234567890继续追加更多内容以触发多行折叠。"

    renderer.render(ContentEvent(cjk_text, _streaming=False))
    lines = capsys.readouterr().out.splitlines()

    assert len(lines) >= 2
    assert lines[0].startswith("● ")
    for line in lines[1:]:
        assert line.startswith("  ")
    for line in lines:
        assert calculate_display_width(line) <= width
    rejoined = "".join(line[2:] for line in lines)
    assert rejoined == cjk_text


def test_terminal_renderer_narrow_table_fits_width(capsys) -> None:
    renderer = TerminalRenderer(theme="plain", width=40)
    table = (
        "| 非常长的中文表头一 | 非常长的中文表头二 |\n"
        "| --- | --- |\n"
        "| 第一列超长单元格内容示例 | 第二列超长单元格内容示例 |\n"
    )
    renderer.render(ContentEvent(table, _streaming=False))
    lines = capsys.readouterr().out.splitlines()

    assert len(lines) == 3
    for line in lines:
        assert calculate_display_width(line) <= 40


def test_terminal_renderer_wide_multicolumn_table_falls_back_to_vertical_list(capsys) -> None:
    renderer = TerminalRenderer(theme="plain", width=40)
    headers = [f"列{i}" for i in range(1, 16)]
    values = [f"很长的单元格数值内容{i}_abcdefghij" for i in range(1, 16)]
    table = (
        "| " + " | ".join(headers) + " |\n"
        "| " + " | ".join("---" for _ in headers) + " |\n"
        "| " + " | ".join(values) + " |\n"
    )
    renderer.render(ContentEvent(table, _streaming=False))
    lines = capsys.readouterr().out.splitlines()

    assert len(lines) >= 15
    assert all("│" not in line and "─" not in line for line in lines)
    assert all(calculate_display_width(line) <= 40 for line in lines)
    joined = "\n".join(lines)
    assert "列1: 很长的单元格数值内容1" in joined
    assert "列15:" in joined
    assert "很长的单元格数值内容15_abcdefghij" in joined


def test_terminal_renderer_thinking_collapsed_and_toggle_expand(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80, clock=lambda: 0.0)

    renderer.render(StepStart(step=1, max_steps=3))
    renderer.render(ThinkingEvent("", _streaming=True, _header=True))
    renderer.render(ThinkingEvent("step one\n", _streaming=True))
    renderer.render(ThinkingEvent("step two", _streaming=True))
    assert "".join(text for _, text in renderer.live_fragments()).startswith("✻ Thinking…\n")
    renderer.render(ContentEvent("Answer", _streaming=False))

    out = capsys.readouterr().out.splitlines()
    assert [_strip_ansi(line) for line in out] == ["  Thought for 0s (ctrl+o to expand)", "● Answer"]
    assert theme.ansi("0", "inactive", bold=True) in out[0]
    assert "step one" not in "\n".join(out)

    renderer.toggle_details()
    expanded = capsys.readouterr().out.splitlines()
    assert theme.ansi("step one", "inactive", italic=True) in expanded
    assert theme.ansi("step two", "inactive", italic=True) in expanded


def test_terminal_renderer_interrupt_and_error_lines(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80)

    renderer.render(ErrorEvent("API timeout · retry or check /status"))
    renderer.render(ErrorEvent("context length exceeded", error_category="context_length_exceeded"))
    renderer.render(DoneEvent(StopReason.CANCELLED, ""))
    renderer.render(DoneEvent(StopReason.END_TURN, ""))

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == theme.ansi("● API timeout · retry or check /status", "error")
    assert lines[1] == theme.ansi(
        "● Context limit reached · /compact or /clear to continue", "error"
    )
    assert lines[2] == theme.ansi("  ⎿  Interrupted by user", "error")
    assert len(lines) == 3


@pytest.mark.parametrize("category, expected", [
    ("connection", "无法连接到模型服务。请检查网络或 api_base 地址是否可达。"),
    ("timeout", "请求模型服务超时。可能是网络或服务响应缓慢，请重试。"),
])
def test_interactive_transport_hint_does_not_replace_shared_error(capsys, category, expected) -> None:
    original = "模型调用失败：socket stalled"
    event = ErrorEvent(original, error_category=category,
                       error_details={"source": "llm_provider", "message": original})
    for modern, text in ((True, expected), (False, original)):
        renderer = TerminalRenderer(width=120, modern_interactive=modern)
        renderer.render(event)
        renderer.render(DoneEvent(StopReason.ERROR, original))
        assert _strip_ansi(capsys.readouterr().out).splitlines() == [f"● {text}"]
        assert event.message == event.error_details["message"] == original


def test_terminal_renderer_running_indicator_spinner_verbs_and_tokens(monkeypatch) -> None:
    monkeypatch.setattr("box_agent.cli_renderer.random.choice", lambda choices: choices[0])
    now = [100.0]
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, clock=lambda: now[0])

    # 空闲时指示器为空
    assert renderer.format_indicator() == ""
    assert renderer.indicator_fragments() == []

    # 思考中：无 token 数据时省略 token 段
    renderer.render(StepStart(step=1, max_steps=5))
    now[0] = 100.0
    assert renderer.format_indicator() == (
        f"{theme.ansi(f'{SPINNER_FRAMES[0]} Thinking…', 'claude')} "
        f"{theme.ansi('(0s)', 'inactive')}"
    )

    # 每 120ms 切换一帧，循环后反向
    now[0] = 100.12
    assert SPINNER_FRAMES[1] in _strip_ansi(renderer.format_indicator())
    now[0] = 100.0 + 0.12 * 6
    assert SPINNER_FRAMES[6] == "✻"
    assert SPINNER_FRAMES[6] in _strip_ansi(renderer.format_indicator())

    # 输入 token（↑）与 >1000 格式化为 1.2k
    renderer.render(LLMOutputEvent(step=1, content="", usage={"prompt_tokens": 1200}))
    now[0] = 103.2
    assert _strip_ansi(renderer.format_indicator()) == (
        f"{SPINNER_FRAMES[int(3.2 / 0.12) % len(SPINNER_FRAMES)]} Thinking… "
        "(3s · ↑ 1.2k tokens)"
    )

    # 生成正文：保持本回合动词，显示输出 token（↓）
    renderer.render(LLMOutputEvent(step=1, content="", usage={"completion_tokens": 450}))
    renderer.render(ContentEvent("hi", _streaming=True))
    assert "Thinking…" in _strip_ansi(renderer.format_indicator())
    assert "↓ 450 tokens" in _strip_ansi(renderer.format_indicator())
    assert renderer.indicator_fragments()[0][0] == "class:claude"
    assert renderer.indicator_fragments()[2][0] == "class:inactive"

    # 工具与子代理不重新抽取动词
    renderer.render(ToolCallStart("t1", "bash", {"command": "ls"}))
    assert "Thinking…" in _strip_ansi(renderer.format_indicator())
    renderer.render(
        SubAgentEvent(
            parent_tool_call_id="p1",
            task_preview="sub",
            event=StepStart(1, 2),
            sub_agent_id="s1",
        )
    )
    assert "Thinking…" in _strip_ansi(renderer.format_indicator())

    # 压缩仅在请求进行中覆盖动词，完成事件不重新点亮压缩指示。
    renderer.set_summary_active(True)
    assert "Compacting conversation…" in _strip_ansi(renderer.format_indicator())
    renderer.set_summary_active(False)
    renderer.render(SummarizationEvent(estimated_tokens=5000, api_tokens=5000, token_limit=8000))
    assert "Thinking…" in _strip_ansi(renderer.format_indicator())

    # 等待权限 / 计划待批准：指示器隐藏
    renderer.render(
        PermissionRequestEvent(tool_call_id="t1", scope="tool", requested_scope="bash", reason="run")
    )
    assert renderer.format_indicator() == ""
    renderer.render(PlanSnapshotEvent(payload={"approval": {"state": "pending"}}))
    assert renderer.format_indicator() == ""

    # 结束后消失
    renderer.render(DoneEvent(StopReason.END_TURN, ""))
    assert renderer.format_indicator() == ""


def test_terminal_renderer_spinner_keeps_title_icon_out_of_every_frame() -> None:
    renderer = TerminalRenderer(theme=_make_theme("dark"), clock=lambda: 0.0)
    renderer.render(StepStart(step=1, max_steps=1))
    for index in range(10):
        lead = renderer.indicator_fragments(now=index * 0.12)[0][1]
        symbol = lead.split(" ", 1)[0]
        assert "✳" not in symbol
        assert calculate_display_width(symbol) == 1


def test_terminal_renderer_indicator_reduced_motion_and_no_color(monkeypatch) -> None:
    monkeypatch.setattr("box_agent.cli_renderer.random.choice", lambda choices: choices[0])
    now = [10.0]
    theme = _make_theme("dark")
    reduced = TerminalRenderer(theme=theme, prefers_reduced_motion=True, clock=lambda: now[0])
    reduced.render(StepStart(step=1, max_steps=1))
    now[0] = 10.36
    assert _strip_ansi(reduced.format_indicator()).startswith(f"{SPINNER_STATIC} Thinking…")

    plain = TerminalRenderer(theme="plain", clock=lambda: now[0])
    plain.render(StepStart(step=1, max_steps=1))
    plain.render(TokenUsageEvent(total_tokens=1500))
    now[0] = 12.5
    plain_indicator = plain.format_indicator()
    assert "\x1b" not in plain_indicator
    assert plain_indicator == "✻ Thinking… (2s · ↓ 1.5k tokens)"
    assert _format_token_count(1000) == "1000"
    assert _format_token_count(1200) == "1.2k"


def test_terminal_renderer_theme_param_and_no_color_env(capsys) -> None:
    light = TerminalRenderer(theme="light", color=True, width=80)
    assert light.theme.name == "light"
    assert light.theme.pygments_style() == "default"

    no_color_theme = cli_theme.resolve_theme("dark", env={"NO_COLOR": "1"}, stream=_FakeTty())
    plain_renderer = TerminalRenderer(theme=no_color_theme, width=80)
    plain_renderer.render_user_echo("hello")
    plain_renderer.render(ContentEvent("**bold** `code`", _streaming=False))
    plain_renderer.render(ErrorEvent("boom"))
    plain_renderer.render(DoneEvent(StopReason.CANCELLED, ""))
    output = capsys.readouterr().out
    assert "\x1b" not in output
    assert "❯ hello" in output
    assert "● bold code" in output
    assert "● boom" in output
    assert "  ⎿  Interrupted by user" in output


def test_reported_response_usage_reaches_the_usage_panel() -> None:
    from box_agent import cli
    from box_agent.cli_panels import UsageAccumulator, usage_lines

    usage = UsageAccumulator()
    renderer = TerminalRenderer(color=False, output=io.StringIO())
    renderer.usage_reported = lambda reported, *, main=True: cli._accumulate_usage(
        usage, reported, main=main)
    renderer.render(LLMOutputEvent(step=1, content="", usage={
        "prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110, "cached_tokens": 40}))
    renderer.render(LLMOutputEvent(step=2, content="", usage={
        "prompt_tokens": 200, "completion_tokens": 20, "total_tokens": 220}))
    renderer.render(LLMOutputEvent(step=3, content="", usage=None))

    assert usage_lines(usage) == [
        "Session total: input 300 · output 30 · cache read 40",
        "Last response: input 200 · output 20 · cache read not reported",
    ]


def test_subagent_usage_counts_into_the_session_total_only() -> None:
    from box_agent import cli
    from box_agent.cli_panels import UsageAccumulator, usage_lines

    usage = UsageAccumulator()
    renderer = TerminalRenderer(color=False, output=io.StringIO())
    renderer.usage_reported = lambda reported, *, main=True: cli._accumulate_usage(
        usage, reported, main=main)
    renderer.render(LLMOutputEvent(step=1, content="", usage={
        "prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}))
    renderer.render(SubAgentEvent(
        parent_tool_call_id="p1",
        task_preview="sub",
        event=LLMOutputEvent(step=1, content="", usage={
            "prompt_tokens": 50, "completion_tokens": 5, "total_tokens": 55}),
        sub_agent_id="s1",
        title="sub",
    ))

    # 子代理的用量计入会话累计，但“最近一次响应”仍指主代理
    assert usage_lines(usage) == [
        "Session total: input 150 · output 15 · cache read not reported",
        "Last response: input 100 · output 10 · cache read not reported",
    ]
    assert renderer.usage["prompt_tokens"] == 100
