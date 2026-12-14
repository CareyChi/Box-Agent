"""文件联想菜单的 pipe-input 测试。"""

from __future__ import annotations

import asyncio

from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent.cli_commands import COMMANDS
from box_agent.cli_input import TerminalInput
from box_agent.utils import calculate_display_width


class FixedSizeOutput(DummyOutput):
    """固定列数的终端输出，用于窄终端断言。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__()
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


async def wait_until(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("菜单状态未在预期时间内更新")


def make_terminal(tmp_path, pipe, *, commands=None, choices=None,
                  columns: int = 80) -> TerminalInput:
    return TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                         commands=COMMANDS if commands is None else commands,
                         choices=choices, input=pipe, output=FixedSizeOutput(columns),
                         todo_panel_formatter=lambda items: [])


def build_workspace(tmp_path):
    """工作区：普通目录、带空格目录、被忽略的目录与取反规则。"""

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "my dir").mkdir()
    (tmp_path / "my dir" / "note.txt").write_text("note\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("readme\n", encoding="utf-8")
    (tmp_path / "ignored").mkdir()
    (tmp_path / "ignored" / "secret.txt").write_text("secret\n", encoding="utf-8")
    (tmp_path / "debug.log").write_text("log\n", encoding="utf-8")
    (tmp_path / "keep.log").write_text("log\n", encoding="utf-8")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    (tmp_path / "pkg" / "a.tmp").write_text("tmp\n", encoding="utf-8")
    (tmp_path / "pkg" / "b.py").write_text("ok\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("ignored/\n*.log\n!keep.log\n", encoding="utf-8")


def paths_of(menu) -> list[str]:
    return [item.path for item in menu.matches]


def test_at_lists_the_workspace_directory(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        paths = paths_of(terminal._file_menu)
        assert paths[:3] == ["my dir/", "pkg/", "src/"]
        assert "README.md" in paths
        assert terminal._menu.open is False

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_prefix_filters_the_entries(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@sr")
        await wait_until(lambda: terminal._file_menu.open)
        assert paths_of(terminal._file_menu) == ["src/"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_selecting_a_directory_lists_its_children(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        pipe.send_text("\x1b[B")
        pipe.send_text("\x1b[B")
        await wait_until(lambda: terminal._file_menu.index == 2)
        pipe.send_text("\r")
        await wait_until(lambda: terminal.session.default_buffer.text == "@src/")
        await wait_until(lambda: terminal._file_menu.open)
        assert paths_of(terminal._file_menu) == ["src/main.py"]
        assert not pending.done()

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_paths_with_spaces_are_inserted_with_quotes(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@my")
        await wait_until(lambda: terminal._file_menu.open)
        assert paths_of(terminal._file_menu) == ["my dir/"]
        pipe.send_text("\r")
        await wait_until(lambda: terminal.session.default_buffer.text == '@"my dir/"')
        await wait_until(lambda: terminal._file_menu.open)
        assert paths_of(terminal._file_menu) == ["my dir/note.txt"]
        pipe.send_text("\r")
        await wait_until(
            lambda: terminal.session.default_buffer.text == '@"my dir/note.txt" ')
        assert not terminal._file_menu.open
        assert not pending.done()

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_gitignore_excludes_files_and_directories(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        paths = paths_of(terminal._file_menu)
        assert "ignored/" not in paths
        assert "debug.log" not in paths
        assert "keep.log" in paths

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_gitignore_of_the_browsed_directory_applies(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@pkg/")
        await wait_until(lambda: terminal._file_menu.open)
        assert paths_of(terminal._file_menu) == ["pkg/.gitignore", "pkg/b.py"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_escape_closes_the_file_menu(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        pipe.send_text("\x1b")
        await wait_until(lambda: not terminal._file_menu.open)
        assert terminal.session.default_buffer.text == "@"
        assert not pending.done()

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_enter_accepts_the_selection_without_submitting(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@README")
        await wait_until(lambda: terminal._file_menu.open)
        pipe.send_text("\r")
        await wait_until(
            lambda: terminal.session.default_buffer.text == "@README.md ")
        assert not pending.done()

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_the_two_menus_are_mutually_exclusive(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        assert not terminal._menu.open
        terminal.session.default_buffer.text = ""
        await wait_until(lambda: not terminal._file_menu.open)
        pipe.send_text("/co")
        await wait_until(lambda: terminal._menu.open)
        assert not terminal._file_menu.open

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_without_matches_the_menu_stays_closed(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        pipe.send_text("zzz")
        await wait_until(lambda: not terminal._file_menu.open)
        assert paths_of(terminal._file_menu) == []

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_long_paths_are_truncated_in_a_narrow_terminal(tmp_path):
    (tmp_path / ("x" * 60)).write_text("x", encoding="utf-8")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, columns=20)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        row = "".join(part for _, part in terminal._file_menu.fragments(20))
        assert row.endswith("…")
        assert len(row) == 20

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_cjk_paths_keep_the_display_width(tmp_path):
    (tmp_path / "文档").mkdir()
    (tmp_path / "文档" / "说明.md").write_text("x", encoding="utf-8")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, columns=6)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        assert "文档/" in paths_of(terminal._file_menu)
        row = "".join(part for _, part in terminal._file_menu.fragments(6))
        assert calculate_display_width(row) <= 6

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_a_new_line_closes_the_menu(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@sr")
        await wait_until(lambda: terminal._file_menu.open)
        pipe.send_text("\n")
        await wait_until(lambda: not terminal._file_menu.open)
        assert terminal.session.default_buffer.text == "@sr\n"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_plain_theme_leaves_the_menu_without_color(tmp_path):
    build_workspace(tmp_path)

    with create_pipe_input() as pipe:
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                                 commands=COMMANDS, theme="plain",
                                 input=pipe, output=FixedSizeOutput(),
                                 todo_panel_formatter=lambda items: [])
        assert not terminal.session.style.get_attrs_for_style_str(
            "class:suggestion").color


def test_rows_use_theme_tokens(tmp_path):
    build_workspace(tmp_path)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        fragments = terminal._file_menu.fragments(80)
        assert fragments[0] == ("class:suggestion", "my dir/")
        tokens = {style for style, _ in fragments} - {""}
        assert tokens == {"class:suggestion", "class:inactive"}

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_parent_traversal_and_paths_outside_workspace_are_not_listed(tmp_path):
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("secret\n", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("outside\n", encoding="utf-8")
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "inside.txt").write_text("inside\n", encoding="utf-8")
    (workspace / "sub").mkdir()

    async def exercise(pipe):
        terminal = make_terminal(workspace, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        pipe.send_text("@../")
        await wait_until(lambda: terminal.session.default_buffer.text == "@../")
        assert terminal._file_menu.open is False
        assert paths_of(terminal._file_menu) == []

        pipe.send_text("out")
        await wait_until(lambda: terminal.session.default_buffer.text == "@../out")
        assert terminal._file_menu.open is False
        assert paths_of(terminal._file_menu) == []

        pipe.send_text("\x15@sub/../../")
        await wait_until(lambda: terminal.session.default_buffer.text == "@sub/../../")
        assert terminal._file_menu.open is False
        assert paths_of(terminal._file_menu) == []

        abs_outside = f"@{outside_dir.as_posix()}/"
        pipe.send_text("\x15" + abs_outside)
        await wait_until(lambda: terminal.session.default_buffer.text == abs_outside)
        assert terminal._file_menu.open is False
        assert paths_of(terminal._file_menu) == []

        pipe.send_text("\x15@")
        await wait_until(lambda: terminal._file_menu.open)
        assert paths_of(terminal._file_menu) == ["sub/", "inside.txt"]
        assert not pending.done()

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_gitignore_invalid_pattern_is_skipped_without_error(tmp_path):
    (tmp_path / ".gitignore").write_text("[z-a]\n*.log\n", encoding="utf-8")
    (tmp_path / "debug.log").write_text("log\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("print(1)\n", encoding="utf-8")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        pipe.send_text("@")
        await wait_until(lambda: terminal._file_menu.open)
        paths = paths_of(terminal._file_menu)
        assert "app.py" in paths
        assert "debug.log" not in paths

        pipe.send_text("app")
        await wait_until(lambda: paths_of(terminal._file_menu) == ["app.py"])
        assert not pending.done()

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_gitignore_parent_directory_applies_to_nested_subtree(tmp_path):
    (tmp_path / "pkg" / "sub").mkdir(parents=True)
    (tmp_path / "pkg" / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    (tmp_path / "pkg" / "sub" / "a.tmp").write_text("tmp\n", encoding="utf-8")
    (tmp_path / "pkg" / "sub" / "keep.py").write_text("ok\n", encoding="utf-8")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "a.tmp").write_text("tmp\n", encoding="utf-8")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        pipe.send_text("@pkg/sub/")
        await wait_until(lambda: terminal._file_menu.open)
        assert paths_of(terminal._file_menu) == ["pkg/sub/keep.py"]

        pipe.send_text("\x15@other/")
        await wait_until(lambda: paths_of(terminal._file_menu) == ["other/a.tmp"])
        assert not pending.done()

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_gitignore_cache_reuses_and_invalidates_on_mtime_change(tmp_path, monkeypatch):
    import os
    from box_agent import cli_input

    ignore_file = tmp_path / ".gitignore"
    ignore_file.write_text("*.log\n", encoding="utf-8")
    (tmp_path / "a.log").write_text("log\n", encoding="utf-8")
    (tmp_path / "b.tmp").write_text("tmp\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("ok\n", encoding="utf-8")

    parse_calls = 0
    original_parse = cli_input._parse_ignore_file

    def counting_parse(path):
        nonlocal parse_calls
        parse_calls += 1
        return original_parse(path)

    cli_input._IGNORE_CACHE.clear()
    monkeypatch.setattr(cli_input, "_parse_ignore_file", counting_parse)

    menu = cli_input.FileMenu(tmp_path)
    menu.update("@")
    assert "a.log" not in paths_of(menu)
    assert "b.tmp" in paths_of(menu)
    assert parse_calls == 1

    menu.update("@m")
    assert parse_calls == 1

    ignore_file.write_text("*.log\n*.tmp\n", encoding="utf-8")
    stat = ignore_file.stat()
    os.utime(ignore_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    menu.update("@")
    assert parse_calls == 2
    assert "b.tmp" not in paths_of(menu)
