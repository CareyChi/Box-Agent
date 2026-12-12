from __future__ import annotations

import io

import pytest

from box_agent import cli_theme
from box_agent.cli_renderer import (
    PLAN_APPROVAL_OPTIONS,
    PLAN_APPROVAL_QUESTION,
    TOOL_DISPLAY_NAMES,
    TerminalRenderer,
    tool_display_name,
)
from box_agent.events import (
    ContentEvent,
    DoneEvent,
    PlanSnapshotEvent,
    StopReason,
    SummarizationEvent,
    ToolCallResult,
    ToolCallStart,
)
from box_agent.utils.terminal_utils import ANSI_ESCAPE_RE, calculate_display_width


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


def test_tool_display_name_mapping_and_mcp() -> None:
    expected = {
        "bash": "Bash",
        "read_file": "Read",
        "write_file": "Write",
        "edit_file": "Update",
        "append_file": "Update",
        "search_files": "Search",
        "grep": "Search",
        "glob": "Search",
        "web_search": "Web Search",
        "web_fetch": "Fetch",
        "web_extract": "Fetch",
        "sub_agent": "Task",
        "todo_write": "Update Todos",
    }
    for raw_name, display in expected.items():
        assert TOOL_DISPLAY_NAMES[raw_name] == display
        assert tool_display_name(raw_name) == display

    # 未列出的内置工具保留原名
    for unlisted in ("execute_code", "plan_read", "memory_search", "publish_artifact"):
        assert tool_display_name(unlisted) == unlisted

    # 内置网页工具即使带 server_name 仍使用固定显示名
    assert tool_display_name("web_search", server_name="hosted-web-search") == "Web Search"
    assert tool_display_name("web_extract", server_name="box-agent-web-extract") == "Fetch"

    # 普通 MCP 工具格式化为 <服务器> - <工具> (MCP)
    assert (
        tool_display_name("list_issues", server_name="github", tool_id="mcp:github/list_issues")
        == "github - list_issues (MCP)"
    )
    assert (
        tool_display_name("mcp__linear__create_issue", server_name="linear")
        == "linear - create_issue (MCP)"
    )
    assert (
        tool_display_name("query", tool_id="mcp:postgres/query")
        == "postgres - query (MCP)"
    )


def test_tool_call_line_states_newlines_and_narrow_truncation() -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80)

    running = renderer.format_tool_call_line("bash", {"command": "echo hi\necho bye"}, status="running")
    assert running.startswith(theme.ansi("●", "inactive", blink=True) + " ")
    assert theme.ansi("Bash", "text", bold=True) in running
    assert _strip_ansi(running) == "● Bash(echo hi echo bye)"

    reduced = TerminalRenderer(theme=theme, width=80, prefers_reduced_motion=True)
    running_reduced = reduced.format_tool_call_line("bash", {"command": "ls"}, status="running")
    assert cli_theme.BLINK_CODE not in running_reduced
    assert running_reduced.startswith(theme.ansi("●", "inactive") + " ")

    succeeded = renderer.format_tool_call_line("read_file", {"path": "src/app.py"}, status="success")
    assert succeeded.startswith(theme.ansi("●", "success") + " ")
    assert _strip_ansi(succeeded) == "● Read(src/app.py)"

    failed = renderer.format_tool_call_line("edit_file", {"path": "src/app.py"}, status="error")
    assert failed.startswith(theme.ansi("●", "error") + " ")
    assert _strip_ansi(failed) == "● Update(src/app.py)"

    # 窄终端截断（含 CJK）
    for width in (40, 60):
        narrow = TerminalRenderer(theme="plain", width=width)
        long_cmd = "python -c 'print(\"这是一段非常长的中文命令参数用于测试窄终端截断效果1234567890\")'"
        line = narrow.format_tool_call_line("bash", {"command": long_cmd}, status="success")
        assert calculate_display_width(line) <= width
        assert line.endswith("…)")


def test_read_write_search_bash_and_error_result_summaries(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80)

    # 读取：Read N lines（默认不显示内容）
    renderer.render(ToolCallStart("r1", "read_file", {"path": "demo.py"}))
    renderer.render(
        ToolCallResult(
            "r1",
            "read_file",
            True,
            "     1|line1\n     2|line2",
            raw_output={"selected_line_count": 12, "total_lines": 50},
        )
    )
    read_out = [_strip_ansi(line) for line in capsys.readouterr().out.splitlines()]
    assert read_out == ["● Read(demo.py)", "  ⎿  Read 12 lines"]

    # Ctrl+O 展开读取内容
    renderer.toggle_details()
    expanded_read = [_strip_ansi(line) for line in capsys.readouterr().out.splitlines()]
    assert expanded_read == [
        "  ⎿  Read 12 lines",
        "          1|line1",
        "          2|line2",
    ]
    renderer.toggle_details()

    # 写入：Wrote N lines to <路径>，默认显示前 10 行并折叠剩余
    written_body = "\n".join(f"row-{i}" for i in range(1, 13))
    renderer.render(ToolCallStart("w1", "write_file", {"path": "out.txt", "content": written_body}))
    renderer.render(ToolCallResult("w1", "write_file", True, "Successfully wrote out.txt"))
    write_raw = capsys.readouterr().out.splitlines()
    write_plain = [_strip_ansi(line) for line in write_raw]
    assert write_plain[0] == "● Write(out.txt)"
    assert write_plain[1] == "  ⎿  Wrote 12 lines to out.txt"
    assert write_plain[2] == "     row-1"
    assert write_plain[11] == "     row-10"
    assert write_plain[12] == "     … +2 lines (ctrl+o to expand)"
    assert write_raw[12] == theme.ansi("     … +2 lines (ctrl+o to expand)", "inactive")

    renderer.toggle_details()
    write_expanded = [_strip_ansi(line) for line in capsys.readouterr().out.splitlines()]
    assert "     row-12" in write_expanded
    renderer.toggle_details()

    # 搜索：Found N files 与 Found N lines
    renderer.render(ToolCallStart("s1", "glob", {"pattern": "*.py"}))
    renderer.render(ToolCallResult("s1", "glob", True, "a.py\nb.py", raw_output={"returned_files": 2}))
    renderer.render(ToolCallStart("s2", "grep", {"pattern": "TODO"}))
    renderer.render(ToolCallResult("s2", "grep", True, "a.py:1:1:TODO", raw_output={"returned_matches": 5}))
    search_plain = [_strip_ansi(line) for line in capsys.readouterr().out.splitlines()]
    assert search_plain == [
        "● Search(*.py)",
        "  ⎿  Found 2 files",
        "● Search(TODO)",
        "  ⎿  Found 5 lines",
    ]

    # 命令：默认最多 3 行 + 折叠，空输出为 (No content)
    renderer.render(ToolCallStart("b1", "bash", {"command": "seq 1 5"}))
    renderer.render(ToolCallResult("b1", "bash", True, "1\n2\n3\n4\n5"))
    bash_plain = [_strip_ansi(line) for line in capsys.readouterr().out.splitlines()]
    assert bash_plain == [
        "● Bash(seq 1 5)",
        "  ⎿  1",
        "     2",
        "     3",
        "     … +2 lines (ctrl+o to expand)",
    ]
    renderer.toggle_details()
    bash_expanded = [_strip_ansi(line) for line in capsys.readouterr().out.splitlines()]
    assert bash_expanded == ["  ⎿  1", "     2", "     3", "     4", "     5"]
    renderer.toggle_details()

    renderer.render(ToolCallStart("b2", "bash", {"command": "true"}))
    renderer.render(ToolCallResult("b2", "bash", True, ""))
    empty_plain = [_strip_ansi(line) for line in capsys.readouterr().out.splitlines()]
    assert empty_plain == ["● Bash(true)", "  ⎿  (No content)"]

    # 失败：error 颜色圆点与 Error: <信息>
    renderer.render(ToolCallStart("b3", "bash", {"command": "false"}))
    renderer.render(ToolCallResult("b3", "bash", False, "", error="exit code 1"))
    err_raw = capsys.readouterr().out.splitlines()
    assert err_raw[0].startswith(theme.ansi("●", "error") + " ")
    assert err_raw[1] == theme.ansi("  ⎿  Error: exit code 1", "error")


def test_edit_diff_line_numbers_backgrounds_word_diff_hunks_and_rejected(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=100)

    old_lines = [f"line {i}" for i in range(1, 16)]
    new_lines = list(old_lines)
    new_lines[1] = "line 2 updated"
    new_lines[12] = "line 13 changed"

    renderer.render(
        ToolCallStart(
            "e1",
            "edit_file",
            {"path": "src/demo.py", "old_str": "\n".join(old_lines), "new_str": "\n".join(new_lines)},
        )
    )
    renderer.render(ToolCallResult("e1", "edit_file", True, "Successfully edited src/demo.py"))
    raw_lines = capsys.readouterr().out.splitlines()
    plain_lines = [_strip_ansi(line) for line in raw_lines]

    assert plain_lines[0] == "● Update(src/demo.py)"
    assert plain_lines[1] == "  ⎿  Updated src/demo.py with 2 additions and 2 removals"
    # 两个改动块之间存在 ... 分隔，且保留上下文行
    assert any(line.strip() == "..." for line in plain_lines[2:])
    # 行号右对齐
    assert any(line == "      1   line 1" for line in plain_lines[2:])
    assert any(line == "     13 - line 13" for line in plain_lines[2:])
    assert any(line == "     13 + line 13 changed" for line in plain_lines[2:])

    del_line = next(line for line in raw_lines if " - line 2" in _strip_ansi(line))
    add_line = next(line for line in raw_lines if " + line 2 updated" in _strip_ansi(line))
    assert theme.code("diffRemoved", background=True) in del_line
    assert theme.code("diffAdded", background=True) in add_line
    assert theme.code("diffAddedWord", background=True) in add_line

    # 被拒绝的编辑：显示降为 inactive 色的 diff，无增删背景色
    renderer.render(
        ToolCallStart("e2", "edit_file", {"path": "src/demo.py", "old_str": "a = 1", "new_str": "a = 2"})
    )
    renderer.render(
        ToolCallResult(
            "e2",
            "edit_file",
            False,
            "",
            error="Edit denied by user",
            policy_decision={"decision": "deny"},
        )
    )
    rej_raw = capsys.readouterr().out.splitlines()
    rej_plain = [_strip_ansi(line) for line in rej_raw]
    assert rej_plain[1] == "  ⎿  Error: Edit denied by user"
    assert "     1 - a = 1" in rej_plain
    assert "     1 + a = 2" in rej_plain
    rej_diff_text = "\n".join(rej_raw[2:])
    assert theme.code("diffAdded", background=True) not in rej_diff_text
    assert theme.code("diffRemoved", background=True) not in rej_diff_text
    assert theme.code("inactive") in rej_diff_text

    # unified diff 携带真实行号
    diff_lines, adds, rems = renderer.format_diff_lines(
        "",
        "",
        unified_diff_text="--- a.py\n+++ a.py\n@@ -40,2 +40,2 @@\n keep\n-old\n+new\n",
    )
    assert (adds, rems) == (1, 1)
    assert [_strip_ansi(line) for line in diff_lines] == ["40   keep", "41 - old", "41 + new"]


def test_edit_diff_truncation_and_expand(capsys) -> None:
    renderer = TerminalRenderer(theme="plain", width=100)
    old_body = "\n".join(f"old-{i}" for i in range(1, 26))
    new_body = "\n".join(f"new-{i}" for i in range(1, 26))

    renderer.render(
        ToolCallStart("e3", "edit_file", {"path": "big.py", "old_str": old_body, "new_str": new_body})
    )
    renderer.render(ToolCallResult("e3", "edit_file", True, "Successfully edited big.py"))
    collapsed = capsys.readouterr().out.splitlines()
    assert collapsed[1] == "  ⎿  Updated big.py with 25 additions and 25 removals"
    assert collapsed[-1] == "     … +30 lines (ctrl+o to expand)"

    renderer.toggle_details()
    expanded = capsys.readouterr().out.splitlines()
    assert any("25 + new-25" in line for line in expanded)


def test_mcp_consecutive_calls_folding_and_expand(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80)

    # 同一服务器连续两次 MCP 调用折叠为一行
    renderer.render(
        ToolCallStart("m1", "list_issues", {"query": "bug"}, server_name="github", tool_id="mcp:github/list_issues")
    )
    renderer.render(
        ToolCallResult("m1", "list_issues", True, "issue #1", server_name="github", tool_id="mcp:github/list_issues")
    )
    renderer.render(
        ToolCallStart("m2", "get_issue", {"query": "#1"}, server_name="github", tool_id="mcp:github/get_issue")
    )
    renderer.render(
        ToolCallResult("m2", "get_issue", True, "details of #1", server_name="github", tool_id="mcp:github/get_issue")
    )
    # 紧接不同服务器单次调用，触发 github 折叠刷出
    renderer.render(
        ToolCallStart("m3", "post_message", {"query": "hi"}, server_name="slack", tool_id="mcp:slack/post_message")
    )
    renderer.render(
        ToolCallResult("m3", "post_message", True, "ok", server_name="slack", tool_id="mcp:slack/post_message")
    )
    renderer.render(ContentEvent("Done.", _streaming=False))

    raw = capsys.readouterr().out.splitlines()
    plain = [_strip_ansi(line) for line in raw]
    assert plain[0] == "● Called github 2 times"
    assert raw[0].startswith(theme.ansi("●", "success") + " ")
    assert plain[1] == "● slack - post_message (MCP)(hi)"
    assert plain[2] == "  ⎿  ok"

    # 再次连续调用后按 Ctrl+O 展开
    renderer.render(
        ToolCallStart("m4", "list_issues", {"query": "open"}, server_name="github", tool_id="mcp:github/list_issues")
    )
    renderer.render(
        ToolCallResult("m4", "list_issues", True, "r1", server_name="github", tool_id="mcp:github/list_issues")
    )
    renderer.render(
        ToolCallStart("m5", "get_issue", {"query": "#2"}, server_name="github", tool_id="mcp:github/get_issue")
    )
    renderer.render(
        ToolCallResult("m5", "get_issue", False, "", error="not found", server_name="github", tool_id="mcp:github/get_issue")
    )
    renderer.render(DoneEvent(StopReason.END_TURN, ""))
    folded_raw = capsys.readouterr().out.splitlines()
    assert _strip_ansi(folded_raw[0]) == "● Called github 2 times"
    assert folded_raw[0].startswith(theme.ansi("●", "error") + " ")

    renderer.toggle_details()
    expanded_plain = [_strip_ansi(line) for line in capsys.readouterr().out.splitlines()]
    assert "● github - list_issues (MCP)(open)" in expanded_plain
    assert "  ⎿  r1" in expanded_plain
    assert "● github - get_issue (MCP)(#2)" in expanded_plain
    assert "  ⎿  Error: not found" in expanded_plain


def test_todo_write_three_states_and_ctrl_t_panel(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80)

    items = [
        {"id": "1", "task": "已完成任务", "status": "completed"},
        {"id": "2", "task": "进行中任务", "status": "in_progress"},
        {"id": "3", "task": "待办任务", "status": "pending"},
    ]
    renderer.render(ToolCallStart("td1", "todo_write", {"action": "set", "todos": items}))
    renderer.render(
        ToolCallResult(
            "td1",
            "todo_write",
            True,
            "Set todo list with 3 items.",
            raw_output={"type": "todo_snapshot", "items": items},
        )
    )
    raw = capsys.readouterr().out.splitlines()
    plain = [_strip_ansi(line) for line in raw]

    assert plain[0] == "● Update Todos"
    assert raw[1] == "  ⎿  " + theme.ansi("☒ 已完成任务", "inactive", strikethrough=True)
    assert raw[2] == "     " + theme.ansi("☐ 进行中任务", "text", bold=True)
    assert raw[3] == "     " + theme.ansi("☐ 待办任务", "text")

    # Ctrl+T 面板最多显示 5 项，超出末行 … +N more
    seven_items = [{"id": str(i), "task": f"任务 {i}", "status": "pending"} for i in range(1, 8)]
    panel = renderer.format_todo_panel(seven_items)
    assert len(panel) == 6
    assert [_strip_ansi(line) for line in panel[:5]] == [f"☐ 任务 {i}" for i in range(1, 6)]
    assert panel[5] == theme.ansi("… +2 more", "inactive")


def test_compaction_notice_success_and_error(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=80)

    renderer.render(
        SummarizationEvent(
            estimated_tokens=5000,
            api_tokens=5000,
            token_limit=8000,
            estimated_after=1200,
            mode="summary",
        )
    )
    raw = capsys.readouterr().out.splitlines()
    assert raw[0] == theme.ansi("● Compacted conversation", "text")
    assert raw[1] == theme.ansi(
        "  ⎿  5.0k → 1.2k tokens (ctrl+o to see full summary)",
        "inactive",
    )

    renderer.render(
        SummarizationEvent(
            estimated_tokens=9000,
            api_tokens=9000,
            token_limit=8000,
            estimated_after=9000,
            mode="blocked",
            error="Compaction failed: summary request timed out",
        )
    )
    err_raw = capsys.readouterr().out.splitlines()
    assert err_raw == [theme.ansi("● Compaction failed: summary request timed out", "error")]


@pytest.mark.parametrize("mode", ["plain", "no_color"])
def test_plain_and_no_color_output_has_no_escape_sequences(capsys, mode: str) -> None:
    if mode == "plain":
        renderer = TerminalRenderer(theme="plain", width=60)
    else:
        theme = cli_theme.resolve_theme("dark", env={"NO_COLOR": "1"}, stream=_FakeTty())
        renderer = TerminalRenderer(theme=theme, width=60)

    running = renderer.format_tool_call_line("bash", {"command": "echo ok"}, status="running")
    assert "\x1b" not in running
    assert running == "● Bash(echo ok)"

    renderer.render(ToolCallStart("e1", "edit_file", {"path": "a.py", "old_str": "x = 1", "new_str": "x = 2"}))
    renderer.render(ToolCallResult("e1", "edit_file", True, "ok"))
    renderer.render(
        ToolCallStart(
            "t1",
            "todo_write",
            {"action": "set", "todos": [{"task": "step 1", "status": "in_progress"}]},
        )
    )
    renderer.render(
        ToolCallResult(
            "t1",
            "todo_write",
            True,
            "ok",
            raw_output={"type": "todo_snapshot", "items": [{"task": "step 1", "status": "in_progress"}]},
        )
    )
    renderer.render(
        SummarizationEvent(estimated_tokens=2000, api_tokens=2000, token_limit=4000, estimated_after=800)
    )
    output = capsys.readouterr().out
    assert "\x1b" not in output
    assert "● Update(a.py)" in output
    assert "  ⎿  Updated a.py with 1 additions and 1 removals" in output
    assert "     1 - x = 1" in output
    assert "     1 + x = 2" in output
    assert "● Update Todos" in output
    assert "  ⎿  ☐ step 1" in output
    assert "● Compacted conversation" in output
    assert "  ⎿  2.0k → 800 tokens (ctrl+o to see full summary)" in output
    panel = renderer.format_todo_panel()
    assert panel == ["☐ step 1"]


def test_plan_write_tool_result_renders_plan_box_without_duplicate_options(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=60)

    # drafting 状态的 PlanSnapshotEvent 不打印完整计划框
    renderer.render(
        PlanSnapshotEvent(
            payload={
                "type": "plan_snapshot",
                "approval": {"state": "drafting", "request_id": "req-1"},
                "plan": {"id": "pending", "title": "正在制定执行方案", "steps": []},
            }
        )
    )
    assert capsys.readouterr().out == ""

    # 真实 plan_write 工具结果附带 pending plan_snapshot
    plan_payload = {
        "type": "plan_snapshot",
        "version": 1,
        "action": "set",
        "plan": {
            "id": "1",
            "title": "重构渲染模块",
            "steps": [
                {"id": "1", "title": "修复计划框渲染", "status": "pending"},
                {"id": "2", "title": "补充单元测试", "status": "pending"},
            ],
            "verification": ["pytest tests/test_cli_renderer_tools.py -q"],
        },
        "approval": {"state": "pending", "request_id": "req-1", "plan_id": "1"},
    }
    renderer.render(ToolCallStart("p1", "plan_write", {"action": "set", "title": "重构渲染模块"}))
    renderer.render(
        ToolCallResult(
            "p1",
            "plan_write",
            True,
            "Set plan #1: 重构渲染模块",
            raw_output=plan_payload,
        )
    )

    out = capsys.readouterr().out
    plain = _strip_ansi(out)
    assert "╭" in plain and "╰" in plain
    assert "重构渲染模块" in plain
    assert "1. 修复计划框渲染" in plain
    assert "2. 补充单元测试" in plain
    assert "Verification" in plain
    assert "pytest tests/test_cli_renderer_tools.py -q" in plain
    assert PLAN_APPROVAL_QUESTION not in plain
    for _, label in PLAN_APPROVAL_OPTIONS:
        assert label not in plain
    assert renderer.pending_plan == plan_payload
    assert renderer.activity == "plan pending"


def test_unified_diff_preserves_triple_dash_and_plus_body_lines() -> None:
    renderer = TerminalRenderer(theme="plain", width=80)
    diff_text = (
        "--- a.sql\n"
        "+++ a.sql\n"
        "@@ -1,3 +1,3 @@\n"
        "--- TODO fix\n"
        "+++ added\n"
        "\\ No newline at end of file\n"
        " keep\n"
    )
    diff_lines, adds, rems = renderer.format_diff_lines("", "", unified_diff_text=diff_text)
    assert (adds, rems) == (1, 1)
    assert diff_lines == [
        "1 - -- TODO fix",
        "1 + ++ added",
        "2   keep",
    ]


def test_diff_lines_wrap_to_narrow_width_with_cjk_and_no_ansi_leak(capsys) -> None:
    theme = _make_theme("dark")
    renderer = TerminalRenderer(theme=theme, width=40)
    long_old = "旧内容前缀_" + "中文测试片段" * 20 + "_" + "a" * 80
    long_new = "新内容前缀_" + "中文更新片段" * 20 + "_" + "b" * 80

    renderer.render(
        ToolCallStart("e-wrap", "edit_file", {"path": "long.txt", "old_str": long_old, "new_str": long_new})
    )
    renderer.render(ToolCallResult("e-wrap", "edit_file", True, "Successfully edited long.txt"))

    raw_lines = capsys.readouterr().out.splitlines()
    diff_raw = [line for line in raw_lines[2:] if not _strip_ansi(line).lstrip().startswith("…")]
    assert len(diff_raw) >= 4
    for line in diff_raw:
        assert calculate_display_width(line) <= 40
        plain = _strip_ansi(line)
        assert plain.startswith("     ")
        assert (" - " in plain[:10]) or (" + " in plain[:10])
        if "\x1b[" in line:
            assert line.endswith(cli_theme.RESET_CODE)
