from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent.api import UserInput
from box_agent.cli_input import (
    TerminalCompleter, TerminalInput, TerminalPermissionNegotiator, prepare_input,
)
from box_agent.cli_renderer import TerminalRenderer
from box_agent.tools.permissions import GrantStore


def test_native_references_preserve_text_and_never_load_file_body(tmp_path):
    (tmp_path / "space name.py").write_text("private file body", encoding="utf-8")
    text = 'Read @"space name.py" and explain it'
    prepared = prepare_input(text, tmp_path, ["space name.py"])
    assert isinstance(prepared, UserInput)
    assert prepared.user_text == text
    assert len(prepared.blocks) == 2
    assert prepared.blocks[1]["uri"] == (tmp_path / "space name.py").as_uri()
    assert "private file body" not in str(prepared.to_dict())
    assert prepare_input("ordinary message", tmp_path) == "ordinary message"


def test_reference_outside_workspace_is_rejected_before_run(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")
    workspace = tmp_path / "project"
    workspace.mkdir()
    with pytest.raises(ValueError, match="workspace"):
        prepare_input("@../outside.txt", workspace)


def test_command_option_and_quoted_path_completion(tmp_path):
    (tmp_path / "space name.py").touch()
    completer = TerminalCompleter(tmp_path, {"/model": "Choose model", "/mcp": "MCP"}, lambda name: ["model-a"])
    names = [item.text for item in completer.get_completions(Document("/mo"), CompleteEvent())]
    assert names == ["/model"]
    choices = [item.text for item in completer.get_completions(Document("/model mo"), CompleteEvent())]
    assert choices == ["model-a"]
    paths = [item.text for item in completer.get_completions(Document("read @spa"), CompleteEvent())]
    assert paths == ['"space name.py"']


def test_completer_rejects_paths_outside_workspace(tmp_path):
    (tmp_path / "outside.txt").write_text("outside", encoding="utf-8")
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "inside.txt").write_text("inside", encoding="utf-8")
    completer = TerminalCompleter(workspace, {})
    assert list(completer.get_completions(Document("@../"), CompleteEvent())) == []
    assert list(completer.get_completions(Document("@../out"), CompleteEvent())) == []


def _empty_todo_panel(_items) -> list[str]:
    return []


def test_tasks_fragments_requires_injected_formatter(tmp_path):
    with create_pipe_input() as pipe:
        with pytest.raises(TypeError, match="todo_panel_formatter"):
            TerminalInput(
                workspace=tmp_path,
                history_path=tmp_path / "history",
                commands={},
                input=pipe,
                output=DummyOutput(),
                tasks_provider=lambda: [{"task": "Pending item", "status": "pending"}],
            )
        renderer = TerminalRenderer(color=False)
        terminal = TerminalInput(
            workspace=tmp_path,
            history_path=tmp_path / "history",
            commands={},
            input=pipe,
            output=DummyOutput(),
            tasks_provider=lambda: [{"task": "Pending item", "status": "pending"}],
            todo_panel_formatter=renderer.format_todo_panel,
        )
        terminal._show_tasks = True
        assert "Pending item" in "".join(text for _, text in terminal._tasks_fragments())


def test_multiline_and_interrupt_use_one_prompt(tmp_path):
    async def exercise(pipe):
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                                 commands={}, input=pipe, output=DummyOutput(),
                                 todo_panel_formatter=_empty_todo_panel)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("first\nsecond\r")
        assert await asyncio.wait_for(pending, 2) == "first\nsecond"
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        pipe.send_text("draft\x03")
        assert await asyncio.wait_for(pending, 2) == "/stop"
        assert terminal._draft == "draft"
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        pipe.send_text("\x03")
        with pytest.raises(EOFError):
            await asyncio.wait_for(pending, 2)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_turn_completion_keeps_prompt_and_accepts_draft_edits(tmp_path):
    async def exercise(pipe):
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                                 commands={}, input=pipe, output=DummyOutput(),
                                 todo_panel_formatter=_empty_todo_panel)
        terminal.set_busy(True)
        pending = asyncio.create_task(terminal.read(busy=None))

        async def wait_for_draft():
            while terminal.session.default_buffer.text != "unfinished draft":
                await asyncio.sleep(0.01)

        pipe.send_text("unfinished draft")
        await asyncio.wait_for(wait_for_draft(), 2)
        prompt = terminal._prompt_task
        terminal.set_busy(False)
        assert terminal._prompt_task is prompt
        pipe.send_text("\x15/exit\r")
        assert await asyncio.wait_for(pending, 2) == "/exit"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_permission_pause_releases_stdin_and_retains_draft(tmp_path):
    async def exercise(pipe):
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                                 commands={}, input=pipe, output=DummyOutput(),
                                 todo_panel_formatter=_empty_todo_panel)
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        pipe.send_text("queued draft")
        await asyncio.sleep(0.05)
        async with terminal.pause():
            assert terminal._prompt_task is None
            assert terminal._draft == "queued draft"
            assert not pending.done()
        await asyncio.sleep(0.05)
        pipe.send_text("!\r")
        assert await asyncio.wait_for(pending, 2) == "queued draft!"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


@pytest.mark.parametrize("transition", ["turn_finished", "permission_request"])
def test_prompt_transition_keeps_input_submitted_during_teardown(tmp_path, transition):
    async def exercise(pipe):
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                                 commands={}, input=pipe, output=DummyOutput(),
                                 todo_panel_formatter=_empty_todo_panel)
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        terminal.session.default_buffer.text = "next submitted turn"
        terminal.session.app.exit(result="next submitted turn")
        if transition == "turn_finished":
            await terminal.stop_reading()
        else:
            async with terminal.pause():
                pass
        assert await asyncio.wait_for(pending, 2) == "next submitted turn"
        assert terminal._draft == ""

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


@pytest.mark.parametrize("submitted", [False, True])
def test_reopen_finishes_the_old_reader_before_restoring_draft(tmp_path, submitted):
    async def exercise(pipe):
        old = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                            commands={}, input=pipe, output=DummyOutput(),
                            todo_panel_formatter=_empty_todo_panel)
        reading = asyncio.create_task(old.read(busy=True))
        await asyncio.sleep(0.05)
        old.session.default_buffer.text = "input at the reopen boundary"
        if submitted:
            old.session.app.exit(result="input at the reopen boundary")
        accepted = await asyncio.wait_for(old.finish_read(reading), 2)
        assert reading.done() and old._prompt_task is None
        assert accepted == ("input at the reopen boundary" if submitted else None)
        draft = old.take_draft()
        assert old.take_draft() == ""
        new = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                            commands={}, input=pipe, output=DummyOutput(),
                            todo_panel_formatter=_empty_todo_panel)
        new.restore_draft(draft)
        reading = asyncio.create_task(new.read())
        await asyncio.sleep(0.05)
        pipe.send_text(" edited\r")
        assert await asyncio.wait_for(reading, 2) == (
            " edited" if submitted else "input at the reopen boundary edited")

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_reopen_settles_a_reader_paused_for_exclusive_input(tmp_path):
    async def exercise(pipe):
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                                 commands={}, input=pipe, output=DummyOutput(),
                                 todo_panel_formatter=_empty_todo_panel)
        reading = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)
        terminal.session.default_buffer.text = "paused draft"
        async with terminal.pause():
            assert await asyncio.wait_for(terminal.finish_read(reading), 2) is None
            assert reading.done() and terminal._prompt_task is None
        assert terminal.take_draft() == "paused draft"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_picker_filters_confirms_and_cancels_with_one_keypress(tmp_path):
    async def exercise(pipe):
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                                 commands={}, input=pipe, output=DummyOutput(),
                                 todo_panel_formatter=_empty_todo_panel)
        choices = [("a", "Alpha provider"), ("b", "Beta provider")]
        pending = asyncio.create_task(terminal.choose("Model", choices, "a"))
        await asyncio.sleep(0.05)
        pipe.send_text("bet\r")
        assert await asyncio.wait_for(pending, 2) == "b"
        pending = asyncio.create_task(terminal.choose("Model", choices))
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_permission_picker_uses_native_directory_grants(tmp_path):
    class Picker:
        async def choose(self, *args, **kwargs):
            return "session"

    store = GrantStore()
    cancelled = []

    async def cancel():
        cancelled.append(True)

    negotiator = TerminalPermissionNegotiator(Picker(), store, cancel)
    target = tmp_path / "folder" / "file.txt"
    granted = asyncio.run(negotiator.negotiate({"scope": "filesystem", "path": str(target), "requested_scope": "read"}))
    assert granted
    assert store.has_filesystem_dir_grant(target)
    assert not store.has_filesystem_dir_grant(tmp_path / "other" / "file.txt")
    assert not cancelled


def test_escape_from_permission_picker_cancels_without_grant(tmp_path):
    class Picker:
        async def choose(self, *args, **kwargs):
            return None

    store = GrantStore()
    cancelled = []

    async def cancel():
        cancelled.append(True)

    assert not asyncio.run(TerminalPermissionNegotiator(Picker(), store, cancel).negotiate({"scope": "safety"}))
    assert cancelled == [True]


def test_ctrl_c_across_separate_runs_does_not_exit(tmp_path):
    async def exercise(pipe):
        terminal = TerminalInput(
            workspace=tmp_path,
            history_path=tmp_path / "history",
            commands={},
            input=pipe,
            output=DummyOutput(),
            todo_panel_formatter=_empty_todo_panel,
        )
        terminal.set_busy(True)
        first = asyncio.create_task(terminal.read(busy=None))
        await asyncio.sleep(0.05)
        pipe.send_text("\x03")
        assert await asyncio.wait_for(first, 2) == "/stop"
        terminal.set_busy(False)

        # 新运行在 1.5 秒内立即开始，再按一次 Ctrl+C 只中断新运行而不退出 CLI
        terminal.set_busy(True)
        second = asyncio.create_task(terminal.read(busy=None))
        await asyncio.sleep(0.05)
        pipe.send_text("\x03")
        assert await asyncio.wait_for(second, 2) == "/stop"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
