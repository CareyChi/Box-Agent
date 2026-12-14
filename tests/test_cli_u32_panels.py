"""U32：通过命令入口验证交互面板动作与本地服务交接。"""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import closing
from datetime import date, timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import cli_input, cli_rules_panel, terminal_utilities
from box_agent.agent_profiles import AgentProfile
from box_agent.cli_commands import CommandController, CommandOutcome
from box_agent.cli_input import PanelTab, TerminalInput
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_settings import CLISettings
from box_agent.events import ToolCallResult, ToolCallStart
from box_agent.permission_rules import PermissionRulesRuntime
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.schema import Message, TokenUsage
from box_agent.session_log import SessionLog
from box_agent.utils import calculate_display_width


@pytest.fixture
def controller(tmp_path, monkeypatch):
    workspace = tmp_path / "work"
    workspace.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("box_agent.cli_commands.interactive_panels", lambda: True)
    monkeypatch.setattr("box_agent.terminal_mcp.mcp_status", lambda config: [])
    terminal = SimpleNamespace(
        input_mode="modern", show_panel=AsyncMock(return_value=None),
        choose=AsyncMock(return_value=None), prompt_panel_text=AsyncMock(return_value=None),
        wait_for_interrupt=asyncio.Event().wait,
    )
    session = SimpleNamespace(
        plugin_session=None, turn_active=False, run_handle=SimpleNamespace(is_active=False),
        agent=SimpleNamespace(session_log=None, tools={}, messages=[], workspace_dir=workspace),
        config=SimpleNamespace(llm=SimpleNamespace(provider="openai", model="fixture")),
    )
    return CommandController(
        session=session, workspace=workspace, session_id="panel-test", settings=CLISettings(),
        config_path=tmp_path / "config", terminal=terminal,
        renderer=TerminalRenderer(theme="plain", output=StringIO()),
    )


async def test_export_conversation_copies_markdown_or_saves_in_workspace(controller, monkeypatch, capsys):
    copy = AsyncMock()
    monkeypatch.setattr(terminal_utilities, "copy_text", copy)
    choose = controller.terminal.choose
    choose.side_effect = [None, "copy", "save"]
    with closing(SessionLog.create(controller.sessions.root, session_id=controller.session_id,
                                   cwd=controller.workspace)) as log:
        controller.session.agent.session_log = log
        log.append("user/message", {"role": "user", "content": "问题"}, surface_op="append")
        log.append("assistant/message", {"message": {"role": "assistant", "content": "answer"}},
                   surface_op="append")
        assert await controller.dispatch("/export") == CommandOutcome()
        choose.assert_awaited_once_with("Export conversation", [
            ("copy", "Copy to clipboard  Copy the conversation to your system clipboard"),
            ("save", "Save to file  Save the conversation to a file in the current directory"),
        ])
        copy.assert_not_awaited()
        assert not list(controller.workspace.iterdir())
        await controller.dispatch("/export")
        assert capsys.readouterr().out == "  ⎿  Conversation copied to clipboard\n"
        assert not list(controller.workspace.iterdir())
        await controller.dispatch("/export")
        saved, = controller.workspace.glob("*.md")
        text = saved.read_text(encoding="utf-8")
        assert "## user\n\n问题" in text and "## assistant\n\nanswer" in text
        copy.assert_awaited_once_with(text)
        assert str(saved) in capsys.readouterr().out
        await controller.dispatch("/export other.json")
        assert (controller.workspace / "other.json").exists()
        assert choose.await_count == 3


async def test_interactive_copy_writes_identical_visible_body_and_receipt(controller, tmp_path, monkeypatch, capsys):
    visible = "第一行 🌱\r\n  Second line\n"
    controller.session.agent.messages = [
        Message(role="assistant", content="<think>hidden</think>\x1b[32m" + visible + "\x1b[0m"),
        Message(role="tool", content="tool output"),
    ]
    copy = AsyncMock(return_value={"copied": True, "characters": len(visible)})
    monkeypatch.setattr(terminal_utilities, "copy_text", copy)
    monkeypatch.setattr(terminal_utilities.tempfile, "gettempdir", lambda: str(tmp_path))
    path = tmp_path / "box-agent" / "response.md"
    path.parent.mkdir()
    path.write_text("old response", encoding="utf-8")
    await controller.dispatch("/copy")
    copy.assert_awaited_once_with(visible)
    assert path.read_bytes() == visible.encode("utf-8")
    assert capsys.readouterr().out == (
        f"  ⎿  Copied to clipboard ({len(visible)} characters, 2 lines)\n     Also written to {path}\n"
    )
    copy.side_effect = RuntimeError("No system clipboard")
    controller.session.agent.messages.append(Message(role="assistant", content="next answer"))
    with pytest.raises(RuntimeError, match="No system clipboard"):
        await controller.dispatch("/copy")
    assert path.read_bytes() == visible.encode("utf-8")
    assert not capsys.readouterr().out
    copy.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await controller.dispatch("/copy")
    assert capsys.readouterr().out == "Copy cancelled\n"
    assert path.read_bytes() == visible.encode("utf-8")


async def test_copy_receipt_keeps_clipboard_success_on_temp_failure(controller, monkeypatch, capsys):
    controller.session.agent.messages = [Message(role="assistant", content="one\ntwo")]
    copy = AsyncMock(return_value={"copied": True, "characters": 7})
    monkeypatch.setattr(terminal_utilities, "copy_text", copy)

    def fail(text):
        assert text == "one\ntwo"
        raise PermissionError("private path")

    monkeypatch.setattr(terminal_utilities, "_save_response", fail)
    await controller.dispatch("/copy")
    copy.assert_awaited_once_with("one\ntwo")
    assert capsys.readouterr().out.splitlines() == [
        "  ⎿  Copied to clipboard (7 characters, 2 lines)",
        "     Could not write the temporary file.",
    ]


async def test_stats_collected_only_on_first_visit_in_panel(controller, tmp_path, monkeypatch):
    from box_agent import session_stats

    calls = []
    shown = asyncio.Event()
    draw = cli_input.format_selector_fragments

    def collect(workspace):
        calls.append(workspace)
        return SimpleNamespace(sessions=0)

    def watch(*args, **kwargs):
        fragments = draw(*args, **kwargs)
        if "No stats yet" in "".join(text for _, text in fragments):
            shown.set()
        return fragments

    monkeypatch.setattr(session_stats, "collect_session_stats", collect)
    monkeypatch.setattr(cli_input, "format_selector_fragments", watch)
    for command in ("/status", "/config", "/usage"):
        await controller.dispatch(command)
    assert calls == []
    with create_pipe_input() as pipe:
        controller.terminal = _terminal(tmp_path, pipe)
        task = asyncio.create_task(controller.dispatch("/status"))
        pipe.send_text("\x1b[Z")  # Status → Stats
        await asyncio.wait_for(shown.wait(), 4)
        shown.clear()
        pipe.send_text("\t\x1b[Z")  # Stats → Status → Stats
        await asyncio.wait_for(shown.wait(), 4)
        pipe.send_text("\x03")
        await asyncio.wait_for(task, 4)
    assert calls == [controller.workspace]


async def test_stats_panel_includes_seven_days_and_only_this_workspace(controller):
    for sid, cwd in (("one", controller.workspace), ("two", controller.workspace.parent)):
        with closing(SessionLog.create(controller.sessions.root, session_id=sid, cwd=cwd)) as log:
            log.append("request/header", {"header": {"config": {"model": "sample"}}})
            log.append("user/message", {"role": "user", "content": "hello"}, surface_op="append")
            reply = Message(role="assistant", content="abc", usage=TokenUsage(prompt_tokens=8, completion_tokens=5))
            log.append("assistant/message", {"message": reply.model_dump(mode="json")}, surface_op="append")
    await controller.dispatch("/stats")
    call = controller.terminal.show_panel.await_args
    assert call.kwargs["initial"] == 3
    lines = call.args[1][3].lines
    assert lines[:4] == ["Sessions: 1", "Messages: 2", "Active days: 1", "sample: input 8 · output 5"]
    assert lines[4:] == [f"{date.today() - timedelta(days=i)}: {13 if i == 0 else 0} tokens"
                         for i in range(6, -1, -1)]
    controller.terminal.input_mode = "legacy"
    assert not (await controller.dispatch("/stats")).handled
    assert controller.terminal.show_panel.await_count == 1


async def _install_rules(controller):
    approvals = await ProjectApprovalStore.open(controller.workspace)
    controller.session.permission_rules = await PermissionRulesRuntime.load(
        controller.workspace, approvals=approvals,
    )


@pytest.mark.parametrize("index, decision, scope", [(1, "allow", "project"), (2, "ask", "user"), (3, "deny", "local")])
async def test_add_and_delete_rule_through_panel(controller, index, decision, scope):
    await _install_rules(controller)
    terminal = controller.terminal
    terminal.show_panel.side_effect = [(index, "add"), None]
    terminal.prompt_panel_text.return_value = "Bash(git status)"
    terminal.choose.return_value = scope
    await controller.dispatch("/permissions")
    assert terminal.show_panel.await_args.kwargs["initial"] == index
    entry, = controller.session.permission_rules.list()["entries"]
    assert (entry["rule"], entry["decision"], entry["scope"]) == ("Bash(git status)", decision, scope)
    assert [item[0] for item in terminal.choose.await_args.args[1]] == ["local", "project", "user"]
    terminal.show_panel.side_effect = [(index, entry["id"]), (1, "delete"), None]
    await controller.dispatch("/permissions")
    assert not controller.session.permission_rules.list()["entries"]


async def test_permission_scope_escape_restores_rule_and_workspace_uses_add_dir(controller, monkeypatch):
    await _install_rules(controller)
    terminal = controller.terminal
    terminal.show_panel.side_effect = [(1, "add"), (4, "add-directory"), None]
    terminal.prompt_panel_text.side_effect = ["Read", None, "目录 name"]
    add = AsyncMock()
    monkeypatch.setattr("box_agent.terminal_directories.add_session_directories", add)
    await controller.dispatch("/permissions")
    assert terminal.prompt_panel_text.await_args_list[1].kwargs["initial"] == "Read"
    assert not controller.session.permission_rules.list()["entries"]
    add.assert_awaited_once_with(controller.session, ["目录 name"])


async def test_recent_denials_skip_replay_and_errors_and_do_not_retain_secrets(controller, monkeypatch):
    await _install_rules(controller)
    monkeypatch.setattr(cli_rules_panel, "_RECENT_DENIALS", deque())
    await controller.dispatch("/permissions")
    assert controller.terminal.show_panel.await_args.args[1][0].lines == ["No recent denials"]
    render = controller.renderer.render
    recorder = cli_rules_panel.DenialRecorder()
    for name, args, policy, error, replay in (
        ("bash", {"command": "git status"}, {"decision": "denied"}, None, False),
        ("read_file", {"path": "src/中文.py"}, None, "Tool call denied by --disallowedTools: Read", False),
        ("bash", {"command": "git log"}, {"decision": "denied"}, None, True),
        ("bash", {"command": "bad"}, None, "process failed", False),
        ("read_file", {"path": ".ssh/config"}, {"decision": "denied"}, None, False),
        ("bash", {"command": "curl --token testsecret"}, {"decision": "denied"}, None, False),
    ):
        for event in (ToolCallStart("id", name, args),
                      ToolCallResult("id", name, False, "", error=error, policy_decision=policy)):
            if not replay:
                recorder.observe(event)
            render(event, replayed=replay)
    await controller.dispatch("/permissions")
    lines = controller.terminal.show_panel.await_args.args[1][0].lines
    assert lines[2:] == ["Read(src/中文.py)", "Bash(git status)"]
    assert ".ssh" not in lines[1] and "testsecret" not in lines[0]


@pytest.mark.parametrize("scope", ["user", "project"])
async def test_agent_delete_requires_confirmation_and_refreshes_visible_definitions(controller, scope):
    path = controller.registry.save(AgentProfile("sample"), scope)
    terminal = controller.terminal
    terminal.choose.side_effect = ["sample", None, None]
    terminal.show_panel.side_effect = [(1, "delete"), None]
    await controller.dispatch("/agents")
    assert path.exists()
    assert terminal.choose.await_args_list[1].kwargs["current"] == "cancel"
    terminal.choose.side_effect = ["sample", "delete", None]
    terminal.show_panel.side_effect = [(1, "delete")]
    await controller.dispatch("/agents")
    assert not path.exists()
    assert "sample" not in dict(terminal.choose.await_args.args[1])


async def test_compact_error_releases_indicator(controller, monkeypatch):
    async def failed(session, *, instructions):
        assert controller.renderer.activity == "compacting"
        raise RuntimeError("summary unavailable")

    monkeypatch.setattr("box_agent.context_control.compact_session", failed)
    await controller.dispatch("/compact")
    assert controller.renderer._output.getvalue() == "● summary unavailable\n"
    assert controller.renderer.activity == "ready"


@pytest.mark.parametrize("external", [False, True])
async def test_compact_interrupt_joins_both_tasks_and_restores_activity(controller, monkeypatch, external):
    started = asyncio.Event()
    finished = set()

    async def compact(session, *, instructions):
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            finished.add("operation")

    async def interrupt():
        try:
            await started.wait()
            if external:
                await asyncio.Event().wait()
            return True
        finally:
            finished.add("indicator")

    monkeypatch.setattr("box_agent.context_control.compact_session", compact)
    controller.terminal.wait_for_interrupt = interrupt
    pending = asyncio.create_task(controller.dispatch("/compact"))
    await asyncio.wait_for(started.wait(), 3)
    if external:
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    else:
        await asyncio.wait_for(pending, 3)
        assert controller.renderer._output.getvalue() == "  ⎿  Interrupted by user\n"
    assert finished == {"operation", "indicator"}
    assert controller.renderer.activity == "ready"


class NarrowOutput(DummyOutput):
    def get_size(self):
        return Size(rows=24, columns=48)


def _terminal(tmp_path, pipe):
    return TerminalInput(workspace=tmp_path, history_path=tmp_path / "history", commands={},
                         theme="plain", input=pipe, output=NarrowOutput(), todo_panel_formatter=lambda _: [])


async def test_compact_indicator_is_visible_and_escape_returns_stdin_to_prompt(controller, tmp_path, monkeypatch):
    drawn = asyncio.Event()

    def indicator():
        fragments = controller.renderer.live_fragments()
        if "Compacting conversation…" in "".join(text for _, text in fragments):
            drawn.set()
        return fragments

    async def compact(session, *, instructions):
        await asyncio.Event().wait()

    monkeypatch.setattr("box_agent.context_control.compact_session", compact)
    with create_pipe_input() as pipe:
        terminal = _terminal(tmp_path, pipe)
        terminal.configure_host(indicator=indicator)
        controller.terminal = terminal
        pending = asyncio.create_task(controller.dispatch("/compact"))
        await asyncio.wait_for(drawn.wait(), 3)
        pipe.send_text("\x1b")
        await asyncio.wait_for(pending, 3)
        assert controller.renderer._output.getvalue() == "  ⎿  Interrupted by user\n"
        assert controller.renderer.format_indicator() == ""
        pipe.send_text("next\r")
        assert await asyncio.wait_for(terminal.read(), 3) == "next"


async def test_rule_text_dialog_supports_edit_paste_cancel_and_preserves_draft(tmp_path):
    with create_pipe_input() as pipe:
        terminal = _terminal(tmp_path, pipe)
        terminal.restore_draft("编辑中的主输入\n第二行")
        text = "目录 name/" * 20
        pipe.send_text("\x1b[200~" + text + "\x1b[201~*)\r")
        result = await asyncio.wait_for(terminal.prompt_panel_text("Add a new rule", initial="Read("), 3)
        assert result == f"Read({text}*)"
        for key in ("\x1b", "\x03"):
            pipe.send_text("cancel me" + key)
            assert await asyncio.wait_for(terminal.prompt_panel_text("Add directory"), 3) is None
        assert terminal.take_draft() == "编辑中的主输入\n第二行"


async def test_permission_search_treats_digits_and_space_as_text_and_clears_on_tab(tmp_path, monkeypatch):
    frames = []
    original = cli_input.format_selector_fragments

    def record(*args, **kwargs):
        fragments = original(*args, **kwargs)
        frames.append("".join(fragment[1] for fragment in fragments))
        return fragments

    monkeypatch.setattr(cli_input, "format_selector_fragments", record)
    description = "说明" * 28
    tabs = [PanelTab("Allow", values=[("add", "Add a new rule…"), ("match", "Bash(1 work)")],
                     description=[description, "Invalid entry"]),
            PanelTab("Ask", values=[("other", "Other rule")])]
    with create_pipe_input() as pipe:
        terminal = _terminal(tmp_path, pipe)
        for keys, expected in [("/1 work\r", (0, "match")), ("/1 work\t\r", (1, "other"))]:
            pipe.send_text(keys)
            selected = await asyncio.wait_for(terminal.show_panel(
                "Permissions", tabs, hint=cli_rules_panel.PERMISSIONS_KEY_HINT,
            ), 3)
            assert selected == expected
    frame = frames[0]
    assert frame.splitlines()[0] == "▔" * 48
    assert not any(symbol in frame for symbol in "│╭╮╰╯\x1b")
    assert all(calculate_display_width(line) <= 48 for line in frame.splitlines())
    assert frame.index("Allow") < frame.index("说明") < frame.index("Invalid entry") < frame.index("❯ 1.")
    assert description in "".join(frame.split())
