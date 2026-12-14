from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import cli_theme
from box_agent.cli_commands import COMMANDS, CommandController
from box_agent.cli_input import TerminalCompleter, TerminalInput
from box_agent.cli_settings import CLISettings


async def test_legacy_adapter_hands_off_actual_unsubmitted_draft_once():
    from prompt_toolkit import PromptSession
    from box_agent.cli_input import LegacyCommandInput

    with create_pipe_input() as pipe:
        old = LegacyCommandInput(PromptSession(input=pipe, output=DummyOutput()))
        reading = asyncio.create_task(old.read("legacy> "))
        await wait_until(lambda: old.session.app.is_running)
        pipe.send_text("unsent 草稿")
        await wait_until(lambda: old.session.default_buffer.text == "unsent 草稿")
        reading.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reading
        draft = old.take_draft()
        assert draft == "unsent 草稿"
        assert old.take_draft() == ""
        new = LegacyCommandInput(PromptSession(input=pipe, output=DummyOutput()))
        new.restore_draft(draft)
        resumed = asyncio.create_task(new.read("legacy> "))
        await wait_until(lambda: new.session.app.is_running)
        pipe.send_text("\r")
        assert await asyncio.wait_for(resumed, 2) == "unsent 草稿"
        assert new.take_draft() == ""


def test_aliases_use_explicit_metadata_in_menu_and_completion(tmp_path):
    from box_agent.cli_input import SlashMenu

    commands = {"/tasks": "Current work", "/todos": "Translated description",
                "/pretend": "Description containing (alias for /tasks)"}
    menu = SlashMenu(commands)
    menu.update("/todo")
    assert [item.name for item in menu.matches] == ["/tasks"]
    menu.update("/pre")
    assert [item.name for item in menu.matches] == ["/pretend"]
    completer = TerminalCompleter(tmp_path, commands)
    assert [entry.text for entry in completer.get_completions(Document("/todo"), None)] == ["/tasks"]
    arguments = []
    completer.choices = lambda command: arguments.append(command) or ["list"]
    assert [entry.text for entry in completer.get_completions(Document("/todos l"), None)] == ["list"]
    assert arguments == ["/tasks"]


def test_clear_and_new_show_one_shared_executable_command(tmp_path):
    from box_agent.cli_input import SlashMenu
    from box_agent.terminal_commands import split_command

    menu = SlashMenu(COMMANDS)
    for query in ("/clear", "/new", "/clear(new)"):
        assert split_command(query) == ("/clear", "")
        menu.update(query)
        assert menu.selected.name == "/clear"
        assert "".join(t for _, t in menu.fragments(100)).count("/clear(new)") == 1
        assert not any(item.name == "/new" for item in menu.matches)
    completer = TerminalCompleter(tmp_path, COMMANDS)
    only = list(completer.get_completions(Document("/new"), None))
    assert [entry.text for entry in only] == ["/clear"]
    assert only[0].display_text == "/clear(new)"


def test_explicit_exit_alias_is_not_replaced_by_queue_prefix(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/q")
        await wait_until(lambda: terminal._menu.query == "q")
        assert terminal._menu.selected.name == "/exit"
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "/exit"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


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


def make_terminal(tmp_path, pipe, *, commands=None, choices=None, columns: int = 80) -> TerminalInput:
    return TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                         commands=COMMANDS if commands is None else commands,
                         choices=choices, input=pipe, output=FixedSizeOutput(columns),
                         todo_panel_formatter=lambda items: [])


@pytest.fixture
def command_controller(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    return CommandController(
        session=SimpleNamespace(agent=SimpleNamespace(tools={}, messages=[]),
                                skill_loader=None, pending_plan_approval=None),
        workspace=tmp_path, settings=CLISettings(), terminal=None, renderer=None,
        config_path=tmp_path / "config.yaml", session_id="test-slash",
    )


async def test_quick_menu_tracks_the_live_session_and_preserves_advanced_commands(
        tmp_path, command_controller, monkeypatch):
    controller = command_controller
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.delenv("BOX_AGENT_RG", raising=False)
    with create_pipe_input() as pipe:
        terminal = make_terminal(tmp_path, pipe)
        terminal.configure_host(unavailable_commands=await controller.command_filter())
        menu = terminal._menu
        pending = asyncio.create_task(terminal.read())
        await wait_until(lambda: terminal.session.app.is_running)
        pipe.send_text("/")
        await wait_until(lambda: menu.open)
        idle = {item.name for item in menu.matches}
        assert {"/help", "/model", "/effort", "/settings", "/permissions", "/tasks"} <= idle
        assert idle.isdisjoint({"/approve", "/deny", "/plan", "/retry", "/files", "/detach",
                                "/stop", "/steer", "/queue", "/copy", "/debug-tool-call",
                                "/terminal-setup", "/build", "/budget", "/todos"})
        terminal.set_busy(True)
        assert [item.name for item in menu.matches] == ["/queue", "/steer", "/stop"]
        controller.session.pending_plan_approval = {"plan_id": "pending"}
        controller.attachments.append("file.txt")
        controller.last_prompt = "hello"
        controller.session.agent.tools["plan_read"] = object()
        terminal.set_busy(False)
        assert {"/approve", "/deny", "/files", "/detach", "/retry", "/plan"} <= {
            item.name for item in menu.matches}
        pipe.send_text("buil\r")
        assert await asyncio.wait_for(pending, 2) == "/build"
    assert (await controller.dispatch("/build")).prompt


async def test_completion_omits_missing_dependencies_and_keeps_explicit_names(
        tmp_path, command_controller, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.delenv("BOX_AGENT_RG", raising=False)
    completer = TerminalCompleter(tmp_path, COMMANDS)
    completer.menu.unavailable = await command_controller.command_filter(legacy=True)

    def matches(text):
        return [item.text for item in completer.get_completions(Document(text), None)]

    assert "/model" in matches("/")
    assert "/terminal-setup" not in matches("/")
    assert matches("/terminal") == ["/terminal-setup"]
    assert matches("/summary") == ["/compact"]
    for name in ("/stop", "/steer", "/queue", "/approve", "/deny", "/files", "/detach",
                 "/retry", "/sandbox_status", "/git", "/diff", "/teleport", "/debug-tool-call", "/tui"):
        assert not matches(name)
    command_controller.session.agent.tools["sandbox_status"] = object()
    assert matches("/sandbox_status") == ["/sandbox"]
    assert matches("/clear_all") == ["/clear_all"]


async def test_custom_command_prefix_is_not_replaced_by_a_builtin(tmp_path, command_controller):
    directory = tmp_path / ".box-agent" / "commands"
    directory.mkdir(parents=True)
    (directory / "st.md").write_text("Task with a short name.", encoding="utf-8")
    with create_pipe_input() as pipe:
        terminal = make_terminal(tmp_path, pipe)
        terminal.configure_host(unavailable_commands=await command_controller.command_filter())
        pending = asyncio.create_task(terminal.read())
        await wait_until(lambda: terminal.session.app.is_running)
        pipe.send_text("/st\r")
        assert await asyncio.wait_for(pending, 2) == "/st"


async def test_response_and_tool_actions_follow_visible_history(command_controller, monkeypatch):
    from box_agent.schema import Message

    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr("shutil.which", lambda name: name)
    hidden = await command_controller.command_filter()
    history = command_controller.session.agent.messages
    history.append(Message(role="assistant", source="runtime", content="internal"))
    assert {"/copy", "/debug-tool-call"} <= hidden(False)
    history.append(Message(role="assistant", content="answer", tool_calls=[{
        "id": "call", "type": "function", "function": {"name": "read", "arguments": {}},
    }]))
    assert hidden(False).isdisjoint({"/copy", "/debug-tool-call"})
    history.clear()
    assert {"/copy", "/debug-tool-call"} <= hidden(False)


@pytest.mark.parametrize("command", ["/attach", "/image", "/rename", "/teleport",
                                     "/steer", "/budget", "/output-style"])
async def test_enter_waits_for_missing_required_input(tmp_path, command):
    with create_pipe_input() as pipe:
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read(busy=command == "/steer"))
        await wait_until(lambda: terminal.session.app.is_running)
        pipe.send_text(command + "\r")
        await wait_until(lambda: terminal.session.default_buffer.text == command + " ")
        assert not pending.done()
        pipe.send_text("value\r")
        assert await asyncio.wait_for(pending, 2) == command + " value"


def expected_prefix_matches(query: str) -> list[str]:
    """按命令表顺序算出前缀匹配的期望结果，别名归到目标命令。"""

    def normalize(value: str) -> str:
        return value.replace("-", "").replace("_", "").replace(":", "").lower()

    targets = {}
    for name, description in COMMANDS.items():
        if "(alias for " in description:
            targets[name] = description.split("(alias for ")[1].split(")")[0]
    result = []
    for name in COMMANDS:
        if name in targets:
            continue
        keys = [name] + [alias for alias, target in targets.items() if target == name]
        if any(normalize(key.lstrip("/")).startswith(normalize(query)) for key in keys):
            result.append(name)
    return result


def expected_matches(query: str) -> list[str]:
    """按命令表顺序算出期望结果：前缀匹配在前，包含匹配在后（ui.md §3.2）。"""

    def normalize(value: str) -> str:
        return value.replace("-", "").replace("_", "").replace(":", "").lower()

    targets = {}
    for name, description in COMMANDS.items():
        if "(alias for " in description:
            targets[name] = description.split("(alias for ")[1].split(")")[0]
    prefix: list[str] = []
    contains: list[str] = []
    for name in COMMANDS:
        if name in targets:
            continue
        keys = [name] + [alias for alias, target in targets.items() if target == name]
        ranks = []
        for key in keys:
            candidate = normalize(key.lstrip("/"))
            if candidate.startswith(normalize(query)):
                ranks.append(0)
            elif normalize(query) in candidate:
                ranks.append(1)
        if not ranks:
            continue
        (prefix if 0 in ranks else contains).append(name)
    return prefix + contains


def test_slash_opens_menu_with_first_item_selected(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/")
        await wait_until(lambda: terminal._menu.open)
        assert terminal._menu.selected is not None
        assert terminal._menu.selected.name == "/help"
        assert terminal._menu.index == 0

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_filter_lists_prefix_matches_in_command_order(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/co")
        await wait_until(lambda: terminal._menu.open)
        names = [item.name for item in terminal._menu.matches]
        assert names == expected_matches("co")
        assert names[:len(expected_prefix_matches("co"))] == expected_prefix_matches("co")
        assert names[-1] == "/autocompact"
        assert "/settings" in names
        assert "/compact" in names
        assert "/summary" not in names

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_down_and_up_move_the_selection(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/co")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\x1b[B")
        await wait_until(lambda: terminal._menu.index == 1)
        pipe.send_text("\x1b[B")
        await wait_until(lambda: terminal._menu.index == 2)
        pipe.send_text("\x1b[A")
        await wait_until(lambda: terminal._menu.index == 1)
        assert terminal._menu.selected.name == expected_prefix_matches("co")[1]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_tab_completes_the_selected_command(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/co")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\x1b[B")
        await wait_until(lambda: terminal._menu.index == 1)
        pipe.send_text("\t")
        await wait_until(lambda: terminal.session.default_buffer.text.endswith(" "))
        assert terminal.session.default_buffer.text == "/compact "

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_enter_executes_the_selected_command(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/co")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\x1b[B")
        await wait_until(lambda: terminal._menu.index == 1)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "/compact"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_enter_completes_commands_that_require_an_argument(tmp_path):
    commands = {"/help": "Commands and keyboard shortcuts", "/mcp": "Manage MCP servers"}
    choices = {"/mcp": ["add ", "remove "]}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands=commands,
                                 choices=lambda command: choices.get(command, []))
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/mcp")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\r")
        await wait_until(lambda: terminal.session.default_buffer.text.endswith(" "))
        assert terminal.session.default_buffer.text == "/mcp "
        assert not pending.done()

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_enter_executes_a_command_with_optional_argument_choices(tmp_path):
    choices = {"/queue": ["clear", "remove "]}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, choices=lambda command: choices.get(command, ()))
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/queue")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "/queue"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_escape_closes_the_menu_and_keeps_the_input(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/co")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\x1b")
        await wait_until(lambda: not terminal._menu.open)
        assert terminal.session.default_buffer.text == "/co"
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "/co"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_dashed_command_matches_when_separators_are_ignored(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/computeruse")
        await wait_until(lambda: terminal._menu.open)
        assert [item.name for item in terminal._menu.matches] == ["/computer-use"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_alias_match_shows_the_target_command(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/summary")
        await wait_until(lambda: terminal._menu.open)
        assert [item.name for item in terminal._menu.matches] == ["/compact"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_without_a_match_no_menu_is_shown(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/zzzz")
        await asyncio.sleep(0.2)
        assert not terminal._menu.open
        assert terminal._menu.matches == []

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_up_with_an_open_menu_does_not_browse_the_history(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("earlier turn\r")
        assert await asyncio.wait_for(pending, 2) == "earlier turn"

        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\x1b[A")
        await asyncio.sleep(0.2)
        assert terminal.session.default_buffer.text == "/"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_narrow_terminal_truncates_the_description(tmp_path):
    commands = {"/help": "Commands and keyboard shortcuts",
                "/long": "A very long description of the command " * 3}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands=commands, columns=60)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/lo")
        await wait_until(lambda: terminal._menu.open)
        rows = "".join(part for _, part in terminal._menu.fragments(60)).split("\n")
        assert len(rows) == 1
        assert rows[0].endswith("…")
        assert len(rows[0]) == 60

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_rows_use_the_suggestion_token_for_the_selection(tmp_path):
    commands = {"/alpha": "First command", "/beta": "Second command"}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands=commands)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/")
        await wait_until(lambda: terminal._menu.open)
        fragments = terminal._menu.fragments(80)
        assert [style for style, _ in fragments] == [
            "class:suggestion", "class:suggestion", "",
            "class:inactive", "class:inactive",
        ]
        assert "".join(part for _, part in fragments) == (
            "/alpha  First command\n/beta   Second command")

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_long_lists_show_five_rows_and_scroll_with_the_selection(tmp_path):
    commands = {f"/cmd{index:02d}": f"Command {index}" for index in range(20)}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands=commands)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/")
        await wait_until(lambda: terminal._menu.open)
        assert len(terminal._menu.rows()) == 5
        for _ in range(11):
            pipe.send_text("\x1b[B")
        await wait_until(lambda: terminal._menu.index == 11)
        rows = terminal._menu.rows()
        assert [item.name for item, _ in rows] == [
            f"/cmd{index:02d}" for index in range(7, 12)]
        assert rows[-1][1] is True

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_tab_replaces_the_whole_command_name_when_the_cursor_is_inside_it(tmp_path):
    commands = {"/compact": "Compact context", "/context": "Context usage"}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands=commands)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/compact")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text("\x1b[D\x1b[D")
        await asyncio.sleep(0.1)
        assert terminal.session.default_buffer.cursor_position == 6
        pipe.send_text("\t")
        await wait_until(lambda: terminal.session.default_buffer.text.endswith(" "))
        assert terminal.session.default_buffer.text == "/compact "

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_a_space_closes_the_menu_and_keeps_the_text(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/comp")
        await wait_until(lambda: terminal._menu.open)
        pipe.send_text(" ")
        await wait_until(lambda: not terminal._menu.open)
        assert terminal.session.default_buffer.text == "/comp "
        assert terminal._menu.matches == []

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_menu_styles_only_use_theme_tokens(tmp_path):
    commands = {"/alpha": "First command", "/beta": "Second command"}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands=commands)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/")
        await wait_until(lambda: terminal._menu.open)
        tokens = {style for style, _ in terminal._menu.fragments(80)} - {""}
        assert tokens == {"class:suggestion", "class:inactive"}
        theme_style = cli_theme.resolve_theme("dark", color=True).style()
        assert all(theme_style.get_attrs_for_style_str(token).color for token in tokens)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_plain_theme_leaves_the_menu_without_color(tmp_path):
    with create_pipe_input() as pipe:
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                                 commands={"/help": "Commands"}, theme="plain",
                                 input=pipe, output=FixedSizeOutput(),
                                 todo_panel_formatter=lambda items: [])
        assert not terminal.session.style.get_attrs_for_style_str(
            "class:suggestion").color


def test_tab_keeps_the_text_after_the_command_name(tmp_path):
    commands = {"/compact": "Compact context", "/context": "Context usage"}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands=commands)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        buffer = terminal.session.default_buffer
        buffer.text = "/co\nmore"
        buffer.cursor_position = 3
        await wait_until(lambda: terminal._menu.open
                         and terminal._menu.selected.name == "/compact")
        pipe.send_text("\t")
        await wait_until(lambda: terminal.session.default_buffer.text.startswith("/compact "))
        assert terminal.session.default_buffer.text == "/compact \nmore"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_moving_the_cursor_updates_the_menu(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/comp")
        await wait_until(lambda: terminal._menu.open)
        assert terminal._menu.selected.name == "/compact"
        pipe.send_text("\x1b[D")
        await wait_until(lambda: terminal._menu.query == "com")
        assert terminal._menu.selected.name == "/compact"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_todos_alias_is_listed_as_tasks_in_the_slash_menu(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/")
        await wait_until(lambda: terminal._menu.open)
        # 菜单只列规范名称；输入别名时显示目标命令（ui.md §3.2、§6.3）
        assert "/todos" not in [item.name for item in terminal._menu.matches]
        pipe.send_text("todos")
        await wait_until(lambda: terminal._menu.query == "todos")
        assert [item.name for item in terminal._menu.matches] == ["/tasks"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_todos_is_listed_when_filtered_by_its_prefix(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("/to")
        await wait_until(lambda: terminal._menu.open)
        names = [item.name for item in terminal._menu.matches]
        # 筛选先前缀匹配、再包含匹配（ui.md §3.2）
        assert names == expected_matches("to")
        assert "/tasks" in names
        assert "/stop" in names

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))

