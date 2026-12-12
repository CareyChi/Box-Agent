import os

import pytest

from box_agent.tools.file_tools import AppendTool, EditTool, WriteTool


@pytest.mark.parametrize(
    ("tool_cls", "before", "arguments", "after", "start_line", "hunk"),
    [
        (WriteTool, None, {"content": "first\nsecond\n"}, "first\nsecond\n", 1,
         "@@ -0,0 +1,2 @@\n+first\n+second\n"),
        (WriteTool, "one\ntwo\nthree\nfour\nfive\nsix\nseven\neight\n",
         {"content": "one\nTWO\nthree\nfour\nfive\nsix\nseven\nEIGHT\n"},
         "one\nTWO\nthree\nfour\nfive\nsix\nseven\nEIGHT\n", 2,
         "@@ -1,8 +1,8 @@\n one\n-two\n+TWO\n three\n four\n five\n six\n seven\n-eight\n+EIGHT\n"),
        (AppendTool, "one\ntwo\n", {"content": "three\n"}, "one\ntwo\nthree\n", 3,
         "@@ -1,2 +1,3 @@\n one\n two\n+three\n"),
        (EditTool, "one\ntwo\nthree\n", {"old_str": "two", "new_str": "TWO"},
         "one\nTWO\nthree\n", 2, "@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n"),
    ],
)
async def test_success_results_contain_diff(tmp_path, tool_cls, before, arguments, after, start_line, hunk):
    target = tmp_path / "file.txt"
    newline = "\n" if tool_cls is WriteTool else os.linesep
    if before is not None:
        target.write_bytes(before.replace("\n", newline).encode())
    result = await tool_cls(tmp_path).execute(target.name, **arguments)
    assert result.success
    assert target.read_bytes() == after.replace("\n", newline).encode()
    assert result.raw_output["type"] == "artifact"
    assert result.raw_output["path"] == str(target)
    assert result.raw_output["start_line"] == start_line
    assert result.raw_output["diff"] == f"--- {target.as_posix()}\n+++ {target.as_posix()}\n" + hunk
    if tool_cls is WriteTool:
        assert result.raw_output["transaction_state"] == "committed"
        assert result.raw_output["final"] is True
        assert result.raw_output["size_bytes"] == len(target.read_bytes())


async def test_large_diff_is_truncated(tmp_path):
    result = await WriteTool(tmp_path).execute("large.txt", "line\n" * 401)
    assert result.success
    assert result.raw_output["start_line"] == 1
    lines = result.raw_output["diff"].splitlines()
    assert len(lines) == 400
    assert "truncated" in lines[-1]


@pytest.mark.parametrize("tool_cls, arguments", [
    (WriteTool, {"path": "", "content": "data"}),
    (AppendTool, {"path": "dir", "content": "data"}),
    (EditTool, {"path": "missing.txt", "old_str": "old", "new_str": "new"}),
])
async def test_failure_results_do_not_contain_diff(tmp_path, tool_cls, arguments):
    (tmp_path / "dir").mkdir()
    result = await tool_cls(tmp_path).execute(**arguments)
    assert not result.success
    assert "diff" not in (result.raw_output or {})
    assert "start_line" not in (result.raw_output or {})


@pytest.mark.parametrize("tool_cls, arguments", [
    (AppendTool, {"content": ""}),
    (EditTool, {"old_str": "same", "new_str": "same"}),
    (WriteTool, {"content": "same"}),
])
async def test_no_change_has_empty_diff(tmp_path, tool_cls, arguments):
    target = tmp_path / "file.txt"
    target.write_bytes(b"same")
    result = await tool_cls(tmp_path).execute(target.name, **arguments)
    assert result.success
    assert result.raw_output["start_line"] == 1
    assert result.raw_output["diff"] == ""


async def test_append_to_unterminated_line(tmp_path):
    target = tmp_path / "file.txt"
    target.write_bytes(b"first\nlast")
    result = await AppendTool(tmp_path).execute(target.name, " more")
    assert result.success
    assert target.read_bytes() == b"first\nlast more"
    assert result.raw_output["start_line"] == 2
    assert result.raw_output["diff"].endswith(
        " first\n-last\n\\ No newline at end of file\n"
        "+last more\n\\ No newline at end of file\n"
    )
