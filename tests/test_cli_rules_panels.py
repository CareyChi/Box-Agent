"""U18b：/permissions、/hooks 与 /memory 管理面板（ui.md §5.6）。"""

from __future__ import annotations

import asyncio
import io
import os
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.plain_text import PlainTextOutput

from box_agent import cli_input
from box_agent.cli_input import TerminalInput
from box_agent.cli_memory_panel import NO_MEMORY, READ_ONLY_MARK, memory_panel
from box_agent.cli_rules_panel import (
    NO_HOOKS,
    NO_RULES,
    PENDING_MARK,
    hooks_panel,
    permissions_panel,
)
from box_agent.project_instructions import ProjectInstructionConflict


PERMISSION_SNAPSHOT = {
    "generation": 3,
    "entries": [
        {"id": "allow-1", "rule": "Bash(git status)", "decision": "allow", "scope": "project",
         "sourcePath": "/work/.box-agent/settings.json", "fingerprint": "f1",
         "approved": False, "active": False},
        {"id": "allow-2", "rule": "Read(*)", "decision": "allow", "scope": "user",
         "sourcePath": "/home/user/.box-agent/settings.json", "fingerprint": "f2",
         "approved": True, "active": True},
        {"id": "ask-1", "rule": "Bash(rm *)", "decision": "ask", "scope": "project",
         "sourcePath": "/work/.box-agent/settings.json", "fingerprint": "f3",
         "approved": False, "active": True},
        {"id": "deny-1", "rule": "Write(/etc/*)", "decision": "deny", "scope": "local",
         "sourcePath": "/work/.box-agent/settings.local.json", "fingerprint": "f4",
         "approved": False, "active": True},
    ],
    "diagnostics": ["settings.local.json: invalid permission entry"],
}

HOOKS_SNAPSHOT = {
    "generation": 2,
    "entries": [
        {"id": "hook-1", "event": "PreToolUse", "matcher": "Bash", "command": "echo pre",
         "timeout": 5, "scope": "project", "sourcePath": "/work/.box-agent/settings.json",
         "fingerprint": "h1", "approved": False, "active": False},
        {"id": "hook-2", "event": "UserPromptSubmit", "matcher": "", "command": "echo post",
         "timeout": 3, "scope": "user", "sourcePath": "/home/user/.box-agent/settings.json",
         "fingerprint": "h2", "approved": True, "active": True},
    ],
    "diagnostics": [{"event": "PreToolUse", "entryId": "hook-1", "returncode": 1, "error": None,
                     "stdout": "", "stderr": "boom", "stdoutTruncated": False,
                     "stderrTruncated": False}],
}

MEMORY_SNAPSHOT = {
    "revision": "rev-1",
    "sources": [
        {"id": "source-1", "scope": "workspace", "path": "/work/AGENTS.md", "revision": "rev-1",
         "editable": True, "active": True},
        {"id": "source-2", "scope": "user", "path": "/home/user/.box-agent/AGENTS.md",
         "revision": "rev-2", "editable": False, "active": True},
    ],
    "diagnostics": [],
}

MEMORY_READ = {
    "id": "source-1", "scope": "workspace", "path": "/work/AGENTS.md", "revision": "rev-1",
    "editable": True, "active": True, "content": "first body\nsecond body", "diagnostics": [],
}

EDITOR_SCRIPT = """import os
import sys
from pathlib import Path

target = Path(sys.argv[1])
target.write_text("edited body", encoding="utf-8")
Path(os.environ["BOX_AGENT_EDITOR_RECORD"]).write_text(str(target), encoding="utf-8")
"""


class FakeTerminal:
    """面板终端替身：show_panel 依次返回预设结果，空了按 Esc 处理。"""

    input_mode = "modern"

    def __init__(self, panel_results=()) -> None:
        self.panel_results = list(panel_results)
        self.panels = []
        self.pauses = 0

    async def show_panel(self, title, tabs, *, initial: int = 0):
        self.panels.append((title, tabs, initial))
        return self.panel_results.pop(0) if self.panel_results else None

    async def choose(self, title, values, current=None, description="", **kwargs):
        raise AssertionError("管理面板不使用 choose")

    def columns(self) -> int:
        return 80

    @asynccontextmanager
    async def pause(self):
        self.pauses += 1
        yield


class FakeController:
    """控制器替身：只提供面板需要的会话、设置与设置写入路径。"""

    def __init__(self, terminal, session=None) -> None:
        self.terminal = terminal
        self.session = session if session is not None else SimpleNamespace()
        self.settings = SimpleNamespace(permission_mode="default")
        self.applied = []

    async def apply_setting(self, key, value, *, activation=None) -> None:
        self.applied.append((key, value))
        setattr(self.settings, key, value)


def install_rules(monkeypatch, snapshots, calls) -> None:
    """替身 session_control.manage_session_rules：按命名空间返回快照并记录调用。"""

    async def manage_session_rules(session, namespace, action="list", *, entry_id=None,
                                   expected_fingerprint=None):
        calls.append((namespace, action, entry_id, expected_fingerprint))
        return snapshots[namespace]

    monkeypatch.setattr("box_agent.session_control.manage_session_rules", manage_session_rules)


def install_instructions(monkeypatch, snapshot, calls, *, read=None, write_error=None) -> None:
    """替身 session_control.manage_project_instructions：返回来源、修订与写入结果。"""

    async def manage_project_instructions(session, action="list", *, source_id=None, content=None,
                                         expected_revision=None):
        calls.append((action, source_id, content, expected_revision))
        if action == "list":
            return snapshot
        if action == "read":
            return read
        if action == "write":
            if write_error is not None:
                raise write_error
            return {"id": source_id, "revision": "rev-2", "content": content}
        raise AssertionError(f"unexpected action: {action}")

    monkeypatch.setattr("box_agent.session_control.manage_project_instructions",
                        manage_project_instructions)


class FixedSizeOutput(PlainTextOutput):
    """固定列数的终端输出，用于面板渲染断言。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__(io.StringIO())
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


def record_frames(monkeypatch) -> list[str]:
    """记录面板每次渲染的完整文本。"""

    frames: list[str] = []
    original = cli_input.format_selector_fragments

    def spy(*args, **kwargs):
        fragments = original(*args, **kwargs)
        frames.append("".join(text for _, text in fragments))
        return fragments

    monkeypatch.setattr(cli_input, "format_selector_fragments", spy)
    return frames


def test_permissions_panel_lists_the_mode_and_rule_tabs(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal()

    asyncio.run(permissions_panel(FakeController(terminal)))

    title, tabs, initial = terminal.panels[0]
    assert title == "Permissions" and initial == 0
    assert [tab.title for tab in tabs] == ["Mode", "Allow", "Ask", "Deny"]
    assert tabs[0].values == [
        ("default", "default ✔"),
        ("acceptEdits", "acceptEdits"),
        ("plan", "plan"),
        ("full", "full"),
    ]


def test_permissions_panel_marks_pending_project_rules(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal()

    asyncio.run(permissions_panel(FakeController(terminal)))

    tabs = terminal.panels[0][1]
    assert tabs[1].values == [
        ("diagnostic:0", "settings.local.json: invalid permission entry"),
        ("allow-1", f"Bash(git status) · project · {PENDING_MARK}"),
        ("allow-2", "Read(*) · user"),
    ]
    assert tabs[2].values == [("ask-1", "Bash(rm *) · project")]
    assert tabs[3].values == [("deny-1", "Write(/etc/*) · local")]


def test_permissions_panel_shows_the_empty_rule_state(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": {"generation": 1, "entries": [], "diagnostics": []}},
                  calls)
    terminal = FakeTerminal()

    asyncio.run(permissions_panel(FakeController(terminal)))

    tabs = terminal.panels[0][1]
    assert tabs[1].lines == [NO_RULES]
    assert tabs[2].lines == [NO_RULES]


def test_permissions_mode_selection_switches_the_permission_mode(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal([(0, "plan"), None])
    controller = FakeController(terminal)

    asyncio.run(permissions_panel(controller))

    assert controller.applied == [("permission_mode", "plan")]
    assert controller.settings.permission_mode == "plan"
    assert terminal.panels[1][2] == 0


def test_permissions_rule_detail_approves_a_project_rule_with_its_fingerprint(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal([(1, "allow-1"), (1, "approve"), None])

    asyncio.run(permissions_panel(FakeController(terminal)))

    detail_title, detail_tabs, _ = terminal.panels[1]
    assert detail_title == "Bash(git status)"
    assert detail_tabs[0].lines == [
        "Rule: Bash(git status)",
        "Scope: project",
        "Source: /work/.box-agent/settings.json",
        f"Approval: {PENDING_MARK}",
    ]
    assert detail_tabs[1].values == [("approve", "Approve")]
    assert ("permissions", "approve", "allow-1", "f1") in calls


def test_permissions_rule_detail_offers_revoke_for_approved_project_rules(monkeypatch):
    calls = []
    snapshot = {
        "generation": 1,
        "entries": [{**PERMISSION_SNAPSHOT["entries"][0], "approved": True, "active": True}],
        "diagnostics": [],
    }
    install_rules(monkeypatch, {"permissions": snapshot}, calls)
    terminal = FakeTerminal([(1, "allow-1"), None])

    asyncio.run(permissions_panel(FakeController(terminal)))

    assert terminal.panels[1][1][1].values == [("revoke", "Revoke")]


def test_permissions_rule_detail_has_no_actions_for_user_rules(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal([(1, "allow-2"), None])

    asyncio.run(permissions_panel(FakeController(terminal)))

    detail_tabs = terminal.panels[1][1]
    assert len(detail_tabs) == 1
    assert detail_tabs[0].lines[-1] == "Approval: approved"


def test_permissions_rule_detail_reports_a_failed_approval(monkeypatch, capsys):
    calls = []

    async def manage_session_rules(session, namespace, action="list", *, entry_id=None,
                                   expected_fingerprint=None):
        calls.append((namespace, action, entry_id, expected_fingerprint))
        if action != "list":
            raise RuntimeError("Finish the active turn before changing permission rules")
        return PERMISSION_SNAPSHOT

    monkeypatch.setattr("box_agent.session_control.manage_session_rules", manage_session_rules)
    terminal = FakeTerminal([(1, "allow-1"), (1, "approve"), None])

    asyncio.run(permissions_panel(FakeController(terminal)))

    assert "Error:" in capsys.readouterr().out
    assert len(terminal.panels) == 3


def test_hooks_panel_groups_command_hooks_by_event_and_lists_python_hooks(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"hooks": HOOKS_SNAPSHOT}, calls)
    session = SimpleNamespace(config=SimpleNamespace(hooks=SimpleNamespace(hooks=["pkg.mod.Class"])))
    terminal = FakeTerminal()

    asyncio.run(hooks_panel(FakeController(terminal, session)))

    title, tabs, _ = terminal.panels[0]
    assert title == "Hooks"
    tab = tabs[0]
    assert tab.values == [
        ("diagnostic:0", "PreToolUse · hook-1 · exit 1 · boom"),
        ("hook-1", f"Bash · echo pre · {PENDING_MARK}"),
        ("hook-2", "* · echo post"),
        ("python:pkg.mod.Class", "pkg.mod.Class"),
    ]
    assert tab.groups == {
        "hook-1": "PreToolUse",
        "hook-2": "UserPromptSubmit",
        "python:pkg.mod.Class": "Python hooks",
    }


def test_hooks_panel_shows_the_empty_state(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"hooks": {"generation": 1, "entries": [], "diagnostics": []}}, calls)
    terminal = FakeTerminal()

    asyncio.run(hooks_panel(FakeController(terminal)))

    assert terminal.panels[0][1][0].lines == [NO_HOOKS]


def test_hooks_rule_detail_lists_the_event_matcher_command_and_timeout(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"hooks": HOOKS_SNAPSHOT}, calls)
    terminal = FakeTerminal([(0, "hook-1"), (1, "approve"), None])

    asyncio.run(hooks_panel(FakeController(terminal)))

    detail_title, detail_tabs, _ = terminal.panels[1]
    assert detail_title == "PreToolUse · Bash"
    assert detail_tabs[0].lines == [
        "Event: PreToolUse",
        "Matcher: Bash",
        "Command: echo pre",
        "Timeout: 5",
        "Scope: project",
        "Source: /work/.box-agent/settings.json",
        f"Approval: {PENDING_MARK}",
    ]
    assert detail_tabs[1].values == [("approve", "Approve")]
    assert ("hooks", "approve", "hook-1", "h1") in calls


def test_hooks_python_hooks_are_read_only(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"hooks": HOOKS_SNAPSHOT}, calls)
    session = SimpleNamespace(config=SimpleNamespace(hooks=SimpleNamespace(hooks=["pkg.mod.Class"])))
    terminal = FakeTerminal([(0, "python:pkg.mod.Class"), None])

    asyncio.run(hooks_panel(FakeController(terminal, session)))

    detail_tabs = terminal.panels[1][1]
    assert len(detail_tabs) == 1
    assert detail_tabs[0].lines == ["Hook: pkg.mod.Class", "Kind: Python hook"]


def test_memory_panel_lists_sources_and_marks_read_only_sources(monkeypatch):
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ)
    terminal = FakeTerminal()

    asyncio.run(memory_panel(FakeController(terminal)))

    title, tabs, _ = terminal.panels[0]
    assert title == "Memory"
    assert tabs[0].values == [
        ("source-1", "workspace · /work/AGENTS.md"),
        ("source-2", f"user · /home/user/.box-agent/AGENTS.md · {READ_ONLY_MARK}"),
    ]


def test_memory_panel_shows_the_empty_state(monkeypatch):
    calls = []
    install_instructions(monkeypatch, {"revision": "rev-1", "sources": [], "diagnostics": []},
                         calls, read=MEMORY_READ)
    terminal = FakeTerminal()

    asyncio.run(memory_panel(FakeController(terminal)))

    assert terminal.panels[0][1][0].lines == [NO_MEMORY]


def test_memory_detail_offers_edit_only_for_editable_sources(monkeypatch):
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ)
    terminal = FakeTerminal([(0, "source-1"), None, (0, "source-2"), None])

    asyncio.run(memory_panel(FakeController(terminal)))

    assert terminal.panels[1][1][1].values == [("view", "View"), ("edit", "Edit")]
    assert terminal.panels[3][1][1].values == [("view", "View")]


def test_memory_view_shows_the_body(monkeypatch):
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ)
    terminal = FakeTerminal([(0, "source-1"), (1, "view"), None, None])

    asyncio.run(memory_panel(FakeController(terminal)))

    assert terminal.panels[2][1][0].lines == ["first body", "second body"]


def test_memory_edit_writes_the_editor_content_back_with_the_open_revision(tmp_path, monkeypatch):
    script = tmp_path / "editor.py"
    script.write_text(EDITOR_SCRIPT, encoding="utf-8")
    record = tmp_path / "editor-target.txt"
    monkeypatch.setenv("BOX_AGENT_EDITOR_RECORD", str(record))
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ)
    terminal = FakeTerminal([(0, "source-1"), (1, "edit"), None])
    controller = FakeController(terminal)

    asyncio.run(memory_panel(controller))

    assert ("write", "source-1", "edited body", "rev-1") in calls
    assert terminal.pauses == 1
    assert not os.path.exists(record.read_text(encoding="utf-8"))


def test_memory_edit_reports_a_revision_conflict_without_overwriting(tmp_path, monkeypatch, capsys):
    script = tmp_path / "editor.py"
    script.write_text(EDITOR_SCRIPT, encoding="utf-8")
    record = tmp_path / "editor-target.txt"
    monkeypatch.setenv("BOX_AGENT_EDITOR_RECORD", str(record))
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)
    calls = []
    install_instructions(
        monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ,
        write_error=ProjectInstructionConflict("Instruction source changed; reload before editing"),
    )
    terminal = FakeTerminal([(0, "source-1"), (1, "edit"), None])
    controller = FakeController(terminal)

    asyncio.run(memory_panel(controller))

    output = capsys.readouterr().out
    assert "Error:" in output and "reload before editing" in output
    assert [call for call in calls if call[0] == "write"][0][2] == "edited body"
    assert len(terminal.panels) == 3


def test_escape_closes_the_panel_without_any_action(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal()

    asyncio.run(permissions_panel(FakeController(terminal)))

    assert len(terminal.panels) == 1
    assert calls == [("permissions", "list", None, None)]


def test_permissions_panel_closes_with_escape_in_a_real_terminal(tmp_path, monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history",
                                 commands={}, theme="plain", input=pipe,
                                 output=FixedSizeOutput(60),
                                 todo_panel_formatter=lambda items: [])
        pending = asyncio.create_task(permissions_panel(FakeController(terminal)))
        await asyncio.sleep(0.2)

        frame = frames[-1]
        assert "Permissions" in frame and "Mode" in frame and "Allow" in frame

        # → 切到 Allow 页：待批准项带 pending approval
        pipe.send_text("\x1b[C")
        await asyncio.sleep(0.2)
        assert "Bash(git status)" in frames[-1]
        assert "pending approval" in frames[-1]

        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 5) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
