"""完整记录视图的记录、重放与 pipe-input 测试（U14）。"""

from __future__ import annotations

import asyncio
import io
import re
import time
from types import SimpleNamespace

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import cli, cli_theme, cli_transcript
from box_agent.cli_input import TerminalInput, TerminalPermissionNegotiator
from box_agent.cli_permissions import permission_dialog_options, run_permission_dialog
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_transcript import Transcript, TranscriptView, show_transcript
from box_agent.tools.permissions import GrantStore
from box_agent.events import (
    ContentEvent,
    DoneEvent,
    LLMOutputEvent,
    StepStart,
    StopReason,
    SummarizationEvent,
    ThinkingEvent,
    ToolCallResult,
    ToolCallStart,
)
from box_agent.utils.terminal_utils import ANSI_ESCAPE_RE


class FixedSizeOutput(DummyOutput):
    """固定行列数的终端输出。"""

    def __init__(self, columns: int = 80, rows: int = 24) -> None:
        super().__init__()
        self.columns = columns
        self.rows = rows

    def get_size(self) -> Size:
        return Size(rows=self.rows, columns=self.columns)


def plain(lines: list[str]) -> list[str]:
    return [ANSI_ESCAPE_RE.sub("", line) for line in lines]


async def wait_until(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("视图状态未在预期时间内更新")


def build_transcript() -> tuple[Transcript, TerminalRenderer]:
    """覆盖各类记录的一段会话：回显、思考、正文、命令、MCP、diff、shell、压缩。"""

    transcript = Transcript()
    renderer = TerminalRenderer(
        color=False,
        width=80,
        output=io.StringIO(),
        transcript=transcript,
        model_name=lambda: "demo-model",
        compaction_summary=lambda event: "line one\nline two",
    )
    renderer.render_user_echo("hello")
    renderer.render(StepStart(step=1, max_steps=2))
    renderer.render(ThinkingEvent("step one"))
    renderer.render(ContentEvent("answer"))
    renderer.render(ToolCallStart("t1", "bash", {"command": "seq 1 5"}))
    renderer.render(ToolCallResult("t1", "bash", True, "1\n2\n3\n4\n5"))
    renderer.render(
        ToolCallStart("m1", "list_issues", {"query": "open"}, server_name="github", tool_id="mcp:github/list_issues")
    )
    renderer.render(
        ToolCallResult("m1", "list_issues", True, "r1", server_name="github", tool_id="mcp:github/list_issues")
    )
    renderer.render(
        ToolCallStart("m2", "get_issue", {"query": "#2"}, server_name="github", tool_id="mcp:github/get_issue")
    )
    renderer.render(
        ToolCallResult("m2", "get_issue", True, "r2", server_name="github", tool_id="mcp:github/get_issue")
    )
    old_body = "\n".join(f"old-{i}" for i in range(1, 26))
    new_body = "\n".join(f"new-{i}" for i in range(1, 26))
    renderer.render(ToolCallStart("e1", "edit_file", {"path": "big.py", "old_str": old_body, "new_str": new_body}))
    renderer.render(ToolCallResult("e1", "edit_file", True, "Successfully edited big.py"))
    renderer.render(StepStart(step=2, max_steps=2))
    renderer.render(ThinkingEvent("step two"))
    renderer.render(ContentEvent("done"))
    renderer.render(DoneEvent(StopReason.END_TURN, ""))
    renderer.render_shell_command("echo hi")
    renderer.render_shell_result(
        SimpleNamespace(output="row-1\nrow-2\nrow-3\nrow-4\nrow-5", exit_code=0, timed_out=False)
    )
    renderer.render(
        SummarizationEvent(
            estimated_tokens=2000, api_tokens=2000, token_limit=4000,
            estimated_after=500, mode="summary",
        )
    )
    return transcript, renderer


def numbered_renderer(count: int) -> tuple[Transcript, TerminalRenderer]:
    transcript = Transcript()
    renderer = TerminalRenderer(color=False, width=80, output=io.StringIO(), transcript=transcript)
    renderer.render_user_echo("\n".join(f"line-{i}" for i in range(1, count + 1)))
    return transcript, renderer


# ---------------------------------------------------------------------------
# 记录内容与顺序
# ---------------------------------------------------------------------------


def test_record_keeps_raw_entries_in_order():
    transcript, _ = build_transcript()
    entries = transcript.entries
    event = cli_transcript.ENTRY_EVENT

    assert [entry.kind for entry in entries] == (
        [cli_transcript.ENTRY_USER] + [event] * 15
        + [cli_transcript.ENTRY_SHELL_COMMAND, cli_transcript.ENTRY_SHELL_RESULT, event]
    )
    assert entries[0].payload == "hello"
    assert entries[1].payload == StepStart(step=1, max_steps=2)
    assert entries[2].payload == ThinkingEvent("step one")
    assert entries[3].payload == ContentEvent("answer")
    assert entries[4].payload.tool_name == "bash"
    assert entries[5].payload.tool_call_id == "t1"
    assert entries[16].payload == "echo hi"
    assert entries[17].payload.output == "row-1\nrow-2\nrow-3\nrow-4\nrow-5"
    assert entries[18].summary == "line one\nline two"
    assert all(entry.model == "demo-model" for entry in entries)
    assert all(isinstance(entry.at, float) for entry in entries)


def test_record_skips_host_invisible_output_and_image_payload():
    transcript = Transcript()
    renderer = TerminalRenderer(color=False, output=io.StringIO(), transcript=transcript)

    renderer.render(LLMOutputEvent(step=1, content="duplicate of the streamed content"))
    renderer.render(
        ToolCallResult(
            "t1", "read_file", True, "x",
            image_content=[{"data": "base64"}], image_source="screenshot",
        )
    )
    renderer.render_shell_interrupted()

    assert [entry.kind for entry in transcript.entries] == [
        cli_transcript.ENTRY_EVENT,
        cli_transcript.ENTRY_SHELL_INTERRUPTED,
    ]
    assert transcript.entries[0].payload.image_content is None
    assert transcript.entries[0].payload.image_source is None


def test_unreadable_compaction_summary_reports_error_and_keeps_the_entry():
    def unreadable(event):
        raise OSError(13, "Permission denied", "summary.md")

    output = io.StringIO()
    transcript = Transcript()
    renderer = TerminalRenderer(color=False, width=80, output=output, transcript=transcript,
                                model_name=lambda: "demo-model", compaction_summary=unreadable)

    renderer.render(SummarizationEvent(
        estimated_tokens=2000, api_tokens=2000, token_limit=4000, estimated_after=500, mode="summary",
    ))

    assert transcript.entries[-1].payload == SummarizationEvent(
        estimated_tokens=2000, api_tokens=2000, token_limit=4000, estimated_after=500, mode="summary",
    )
    assert transcript.entries[-1].summary is None
    lines = output.getvalue().splitlines()
    assert lines[-2] == "  ⎿  Compacted (ctrl+o to see full summary)"
    assert not any("tokens" in line for line in lines)
    assert lines[-1] == "  ⎿  Error: [Errno 13] Permission denied: 'summary.md'"


# ---------------------------------------------------------------------------
# 重放：全部展开、顺序、时间与模型行
# ---------------------------------------------------------------------------


def test_view_replays_every_entry_expanded_in_order():
    transcript, _ = build_transcript()
    view = TranscriptView(transcript, output=FixedSizeOutput(80, 200))
    lines = plain(view.visible_lines())

    ordered = [
        "❯ hello",
        "step one",
        "● answer",
        "● Bash(seq 1 5)",
        "  ⎿  1",
        "     5",
        "● github - list_issues (MCP)(open)",
        "  ⎿  r1",
        "● github - get_issue (MCP)(#2)",
        "  ⎿  r2",
        "● Update(big.py)",
        "  ⎿  Updated big.py with 25 additions and 25 removals",
        "     25 - old-25",
        "     25 + new-25",
        "step two",
        "● done",
        "! echo hi",
        "  ⎿  row-1",
        "     row-5",
        "  ⎿  Compacted (ctrl+o to see full summary)",
        "  ⎿  line one",
        "     line two",
    ]
    positions = [lines.index(text) for text in ordered]
    assert positions == sorted(positions)
    assert not any("ctrl+o to expand" in line for line in lines)


def test_assistant_message_header_shows_time_and_model():
    transcript, _ = build_transcript()
    theme = cli_theme.resolve_theme("dark", color=True)
    view = TranscriptView(transcript, theme=theme, output=FixedSizeOutput(80, 200))
    raw = view.visible_lines()
    lines = plain(raw)

    entries = transcript.entries
    # 表头写在每段助手输出的第一条记录前：entries[2] 是第一段的思考，
    # entries[13] 是第二段的思考；entries[12] 是 StepStart，不带表头。
    assert isinstance(entries[13].payload, ThinkingEvent)
    assert entries[13].payload.content == "step two"
    expected = [
        f"{time.strftime('%H:%M:%S', time.localtime(entries[2].at))} · demo-model",
        f"{time.strftime('%H:%M:%S', time.localtime(entries[13].at))} · demo-model",
    ]
    headers = [
        (index, line)
        for index, line in enumerate(lines)
        if re.fullmatch(r"\d{2}:\d{2}:\d{2} · demo-model", line)
    ]
    assert [line for _, line in headers] == expected
    assert [index for index, _ in headers] == [
        lines.index("step one") - 1,
        lines.index("step two") - 1,
    ]
    for index, header in headers:
        assert raw[index] == theme.ansi(header, "inactive")


def test_resumed_session_replay_entries_show_only_the_model_name():
    transcript = Transcript()
    renderer = TerminalRenderer(color=False, width=80, output=io.StringIO(), transcript=transcript,
                                model_name=lambda: "demo-model")
    agent = SimpleNamespace(messages=[
        SimpleNamespace(role="system", content="system prompt"),
        SimpleNamespace(role="user", content="earlier question"),
        SimpleNamespace(role="assistant", content="earlier answer"),
    ])
    cli._replay_resumed_session(agent, renderer)
    renderer.render(ContentEvent("live answer"))

    assert [entry.at for entry in transcript.entries[:3]] == [None, None, None]
    assert isinstance(transcript.entries[3].at, float)
    lines = plain(TranscriptView(transcript, output=FixedSizeOutput(80, 200)).visible_lines())
    assert lines[lines.index("● earlier answer") - 1] == "demo-model"
    assert re.fullmatch(r"\d{2}:\d{2}:\d{2} · demo-model", lines[lines.index("● live answer") - 1])


def test_replay_does_not_write_to_the_record():
    transcript, _ = build_transcript()
    count = len(transcript.entries)
    view = TranscriptView(transcript, output=FixedSizeOutput(80, 200))
    view.visible_lines()
    view.visible_lines()
    assert len(transcript.entries) == count


# ---------------------------------------------------------------------------
# 打开停在底部、跟随新内容、滚动键与关闭键（pipe-input）
# ---------------------------------------------------------------------------


def test_view_opens_at_bottom_and_follows_only_while_at_bottom():
    async def exercise(pipe):
        transcript, renderer = numbered_renderer(20)
        view = TranscriptView(transcript, input=pipe, output=FixedSizeOutput(80, 10))
        task = asyncio.create_task(view.run())
        await asyncio.sleep(0.05)

        assert plain(view.visible_lines()) == [f"  line-{i}" for i in range(12, 21)]

        renderer.render_user_echo("line-21")
        assert plain(view.visible_lines()) == [f"  line-{i}" for i in range(14, 21)] + ["", "❯ line-21"]

        pipe.send_text("k")
        await wait_until(lambda: view._top == 12)
        renderer.render_user_echo("line-22")
        assert plain(view.visible_lines()) == [f"  line-{i}" for i in range(13, 21)] + [""]

        pipe.send_text("G")
        await wait_until(lambda: view._top == 15)
        renderer.render_user_echo("line-23")
        assert plain(view.visible_lines()) == (
            [f"  line-{i}" for i in range(18, 21)] + ["", "❯ line-21", "", "❯ line-22", "", "❯ line-23"]
        )

        pipe.send_text("q")
        await asyncio.wait_for(task, 2)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_scroll_keys_move_by_line_page_and_half_page():
    async def exercise(pipe):
        transcript, _ = numbered_renderer(40)
        view = TranscriptView(transcript, input=pipe, output=FixedSizeOutput(80, 12))
        task = asyncio.create_task(view.run())
        await asyncio.sleep(0.05)
        assert view._top == 29

        async def press(sequence: str, expected: int) -> None:
            pipe.send_text(sequence)
            await wait_until(lambda: view._top == expected)

        await press("k", 28)
        await press("\x1b[A", 27)
        await press("j", 28)
        await press("\x1b[B", 29)
        await press("\x1b[5~", 18)
        await press("b", 7)
        await press("\x02", 0)
        await press("\x1b[6~", 11)
        await press(" ", 22)
        await press("\x06", 29)
        await press("\x15", 24)
        await press("\x04", 29)
        await press("g", 0)
        await press("G", 29)
        await press("\x1b[H", 0)
        await press("\x1b[F", 29)

        pipe.send_text("q")
        await asyncio.wait_for(task, 2)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


@pytest.mark.parametrize("sequence", ["\x0f", "q", "\x1b", "\x03"])
def test_close_keys_exit_the_view(sequence):
    async def exercise(pipe):
        transcript, _ = build_transcript()
        count = len(transcript.entries)
        view = TranscriptView(transcript, input=pipe, output=FixedSizeOutput(80, 24))
        task = asyncio.create_task(view.run())
        await asyncio.sleep(0.05)
        pipe.send_text(sequence)
        await asyncio.wait_for(task, 2)
        assert len(transcript.entries) == count

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 接线：视图打开期间主屏输出进缓冲；权限请求时先关闭视图
# ---------------------------------------------------------------------------


def test_show_transcript_holds_main_output_until_the_view_closes(capsys):
    async def exercise(pipe):
        transcript = Transcript()
        renderer = TerminalRenderer(color=False, transcript=transcript)
        renderer.render_user_echo("before")
        assert "❯ before" in capsys.readouterr().out

        task = asyncio.create_task(show_transcript(renderer, input=pipe, output=FixedSizeOutput(80, 24)))
        await wait_until(lambda: cli_transcript._active_view is not None)

        renderer.render(ContentEvent("during view"))
        assert capsys.readouterr().out == ""
        assert "during view" in plain(cli_transcript._active_view.visible_lines())[-1]

        pipe.send_text("q")
        await asyncio.wait_for(task, 2)
        assert capsys.readouterr().out == "● during view\n"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_permission_dialog_closes_the_view_before_showing():
    async def exercise(pipe):
        transcript, renderer = build_transcript()
        show_task = asyncio.create_task(show_transcript(renderer, input=pipe, output=FixedSizeOutput(80, 24)))
        await wait_until(lambda: cli_transcript._active_view is not None)

        class DialogOutput(FixedSizeOutput):
            def __init__(self) -> None:
                super().__init__(80, 24)
                self.view_active: list[bool] = []

            def get_size(self) -> Size:
                self.view_active.append(cli_transcript._active_view is not None)
                return super().get_size()

        dialog_output = DialogOutput()
        request = {
            "scope": "safety",
            "requested_scope": "dangerous_command",
            "command": "echo hi",
            "reason": "Run command",
            "persistent_supported": False,
        }
        dialog_task = asyncio.create_task(
            run_permission_dialog(
                request,
                permission_dialog_options(request),
                theme=cli_theme.resolve_theme("plain"),
                input=pipe,
                output=dialog_output,
            )
        )

        await asyncio.wait_for(show_task, 2)
        assert not dialog_task.done()

        pipe.send_text("1")
        assert await asyncio.wait_for(dialog_task, 2) == "prompt"
        assert dialog_output.view_active
        assert not any(dialog_output.view_active)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_permission_request_through_the_terminal_closes_the_view_first(tmp_path):
    async def exercise(pipe):
        transcript, renderer = build_transcript()
        terminal = TerminalInput(
            workspace=tmp_path,
            history_path=tmp_path / "history",
            commands={},
            theme="dark",
            input=pipe,
            output=FixedSizeOutput(80, 24),
            toggle_details=lambda: cli._open_transcript_view(renderer, terminal),
            todo_panel_formatter=lambda items: [],
        )
        read_task = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("\x0f")
        await wait_until(lambda: cli_transcript._active_view is not None)

        async def cancel():
            return None

        request = {
            "scope": "safety",
            "requested_scope": "dangerous_command",
            "command": "echo hi",
            "reason": "Run command",
            "persistent_supported": False,
        }
        negotiator = TerminalPermissionNegotiator(terminal, GrantStore(), cancel)
        pending = asyncio.create_task(negotiator.negotiate(request))
        await wait_until(lambda: cli_transcript._active_view is None)
        pipe.send_text("1")
        assert await asyncio.wait_for(pending, 5) is True

        read_task.cancel()
        await asyncio.gather(read_task, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_close_active_view_without_a_view_returns_immediately():
    asyncio.run(cli_transcript.close_active_view())


def test_transcript_search_user_jumps_and_search_cancellation():
    async def exercise(pipe):
        transcript = Transcript()
        renderer = TerminalRenderer(color=False, output=io.StringIO(), transcript=transcript)
        for message in ("query one", "query two", "query three"):
            renderer.render_user_echo(message + "\na\nb\nc\nd")
        view = TranscriptView(transcript, input=pipe, output=FixedSizeOutput(50, 5))
        task = asyncio.create_task(view.run())
        await wait_until(lambda: view._top == 13)
        pipe.send_text("{")
        await wait_until(lambda: plain(view.visible_lines())[0] == "❯ query three")
        pipe.send_text("{")
        await wait_until(lambda: plain(view.visible_lines())[0] == "❯ query two")
        pipe.send_text("}")
        await wait_until(lambda: plain(view.visible_lines())[0] == "❯ query three")
        # q、n、v、空格与普通搜索词一样可输入，不应触发对应快捷键。
        pipe.send_text("g/query vn\x7f\x7f\r")
        await wait_until(lambda: view._hit == (0, 2, 8))
        assert "".join(text for style, text in view._body_fragments() if style == "class:suggestion") == "query "
        pipe.send_text("n")
        await wait_until(lambda: view._top == 6)
        pipe.send_text("N")
        await wait_until(lambda: view._top == 0)
        pipe.send_text("N")
        await wait_until(lambda: view._top == 12)
        pipe.send_text("/missing\x1b")
        await wait_until(lambda: view._query is not None)
        await wait_until(lambda: view._query is None)
        assert view._top == 12 and not task.done()
        pipe.send_text("q")
        await asyncio.wait_for(task, 2)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_transcript_writes_all_expanded_lines_to_scrollback_and_editor(monkeypatch):
    exported = []
    edited = []

    class Capture(FixedSizeOutput):
        alternate = False

        def enter_alternate_screen(self):
            self.alternate = True

        def quit_alternate_screen(self):
            self.alternate = False

        def write(self, text):
            if not self.alternate and "row-5" in text:
                exported.append(text)

    output = Capture(80, 6)

    async def editor(text):
        assert not output.alternate
        edited.append(text)
        if len(edited) == 1:
            raise cli_transcript.cli_editor.EditorError("Editor failed to start")
        return "changed"

    monkeypatch.setattr(cli_transcript.cli_editor, "edit_text", editor)

    async def exercise(pipe):
        transcript, _ = build_transcript()
        view = TranscriptView(transcript, input=pipe, output=output, theme="plain")
        task = asyncio.create_task(view.run())
        await wait_until(lambda: output.alternate)
        pipe.send_text("[")
        await wait_until(lambda: exported and output.alternate)
        pipe.send_text("v")
        await wait_until(lambda: view._error == "Editor failed to start" and output.alternate)
        pipe.send_text("v")
        await wait_until(lambda: len(edited) == 2 and output.alternate)
        assert view._error is None
        pipe.send_text("q")
        await asyncio.wait_for(task, 2)
        assert not output.alternate
        assert edited == [exported[0], exported[0]]
        assert exported[0].startswith("❯ hello\n")
        assert "\x1b" not in exported[0]
        assert "     25 + new-25" in exported[0]
        assert "     row-5" in exported[0] and "     line two" in exported[0]
        assert transcript.entries[0].payload == "hello"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
