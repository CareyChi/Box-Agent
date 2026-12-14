from __future__ import annotations

import io
import json

from box_agent.api import EventEnvelope, RunResult, RunStatus
from box_agent.cli_output import MachineOutput, PlainTextStream
from box_agent.cli_renderer import TerminalRenderer
from box_agent.events import ContentEvent, DoneEvent, StopReason, ToolCallResult, ToolCallStart


def test_json_has_one_result_and_no_event_or_terminal_prefix():
    stream = io.StringIO()
    output = MachineOutput("json", stream)
    output.start(session_id="s", workspace="/project", agent="hybrid", model="test")
    output.event(EventEnvelope("r", "e", 1, ContentEvent("hello")))
    output.result(RunResult("r", RunStatus.COMPLETED, "end_turn", "hello", usage={"input_tokens": 12}))
    output.finish(exit_code=0)
    output.finish(exit_code=0)
    payload = json.loads(stream.getvalue())
    assert payload["type"] == "result"
    assert payload["final_content"] == "hello"
    assert payload["usage"] == {"input_tokens": 12}
    assert len(stream.getvalue().splitlines()) == 1


def test_ndjson_is_the_public_event_protocol():
    stream = io.StringIO()
    output = MachineOutput("stream-json", stream)
    output.start(session_id="s", workspace="/project", agent="hybrid", model="test")
    event = EventEnvelope("r", "e", 4, ContentEvent("chunk", _streaming=True))
    output.event(event)
    output.result(RunResult("r", RunStatus.CANCELLED, "cancelled", "partial"))
    output.finish(exit_code=130)
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert [line["type"] for line in lines] == ["system", "event", "result"]
    assert lines[1]["sequence"] == 4
    assert lines[1]["payload"] == {"content": "chunk", "_header": False, "_streaming": True}
    assert lines[2]["exit_code"] == 130


def test_ndjson_startup_error_still_has_init_error_result():
    stream = io.StringIO()
    output = MachineOutput("stream-json", stream)
    output.error("Missing credentials")
    output.finish(exit_code=1, summary={"error": "Missing credentials"})
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert [line["type"] for line in lines] == ["system", "error", "result"]
    assert lines[-1]["status"] == "error"


def test_renderer_streams_complete_markdown_and_collapses_tools(capsys):
    renderer = TerminalRenderer(color=False)
    renderer.render(ContentEvent("# Title\n```python\n", _streaming=True))
    renderer.render(ContentEvent("print(42)\n```\nDone.", _streaming=True))
    renderer.render(ToolCallStart("tool", "read_file", {"path": "app.py"}))
    renderer.render(ToolCallResult("tool", "read_file", True, "a\nb\nc\nd\ne"))
    renderer.render(DoneEvent(StopReason.END_TURN, "Done."))
    text = capsys.readouterr().out
    assert text.count("Done.") == 1
    assert "print(42)" in text
    assert "  Read 1 file" in text
    assert "Read(app.py)" not in text
    assert "\x1b" not in text
    renderer.toggle_details()
    assert capsys.readouterr().out.splitlines() == [
        "● Read(app.py)",
        "  ⎿  Read 5 lines",
        "     a",
        "     b",
        "     c",
        "     d",
        "     e",
    ]


def test_redirected_plain_stream_removes_ansi():
    target = io.StringIO()
    PlainTextStream(target).write("\x1b[31mError\x1b[0m\n")
    assert target.getvalue() == "Error\n"
