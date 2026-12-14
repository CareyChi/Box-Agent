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
from box_agent.cli_memory_panel import (
    EMPTY_BODY,
    MEMORY_KEY_HINT,
    NO_MEMORY,
    READ_ONLY_MARK,
    memory_panel,
)
from box_agent.cli_rules_panel import (
    ALLOW_DESCRIPTION,
    ASK_DESCRIPTION,
    DENY_DESCRIPTION,
    HOOKS_KEY_HINT,
    NO_HOOKS,
    PENDING_MARK,
    PERMISSIONS_KEY_HINT,
    hooks_panel,
    permissions_panel,
)
from box_agent.project_instructions import ProjectInstructionConflict, ProjectInstructionRuntime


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

MEMORY_READ_CRLF = {
    "id": "source-1", "scope": "workspace", "path": "/work/AGENTS.md", "revision": "rev-1",
    "editable": True, "active": True, "content": "first body\r\nsecond body\r\n",
    "diagnostics": [],
}

MEMORY_READ_LF = {
    "id": "source-1", "scope": "workspace", "path": "/work/AGENTS.md", "revision": "rev-1",
    "editable": True, "active": True, "content": "first body\nsecond body\n",
    "diagnostics": [],
}

MEMORY_READ_LF_TRAILING = {
    "id": "source-1", "scope": "workspace", "path": "/work/AGENTS.md", "revision": "rev-1",
    "editable": True, "active": True, "content": "first body\nsecond body\n\n",
    "diagnostics": [],
}

MEMORY_READ_CRLF_TRAILING = {
    "id": "source-1", "scope": "workspace", "path": "/work/AGENTS.md", "revision": "rev-1",
    "editable": True, "active": True, "content": "first body\r\nsecond body\r\n\r\n",
    "diagnostics": [],
}

MEMORY_READ_EMPTY = {
    "id": "source-1", "scope": "workspace", "path": "/work/AGENTS.md", "revision": "rev-1",
    "editable": True, "active": True, "content": "", "diagnostics": [],
}

MEMORY_READ_LIMITED = {
    "id": "source-1", "scope": "workspace", "path": "/work/AGENTS.md", "revision": None,
    "editable": False, "active": True, "content": "",
    "diagnostics": [{"code": "PROJECT_INSTRUCTION_SIZE_LIMIT",
                     "message": "Instruction source exceeds 64 KiB (65536 bytes); "
                                "full content and revision were not read"}],
}

EDITOR_SCRIPT = """import os
import sys
from pathlib import Path

target = Path(sys.argv[1])
target.write_text("edited body", encoding="utf-8")
Path(os.environ["BOX_AGENT_EDITOR_RECORD"]).write_text(str(target), encoding="utf-8")
"""

# 打开后原样退出：副本内容不变。
KEEP_SCRIPT = """import os
import sys
from pathlib import Path

Path(os.environ["BOX_AGENT_EDITOR_RECORD"]).write_text(sys.argv[1], encoding="utf-8")
"""

# 写回 CRLF 行尾的正文。
CRLF_EDIT_SCRIPT = r"""import sys
from pathlib import Path

Path(sys.argv[1]).write_bytes(b"first body\r\nchanged body\r\n")
"""

# 写回 LF 行尾的正文。
LF_EDIT_SCRIPT = r"""import sys
from pathlib import Path

Path(sys.argv[1]).write_bytes(b"first body\nchanged body\n")
"""


# 写回保留两个末尾换行的 LF 正文。
LF_TRAILING_EDIT_SCRIPT = r"""import sys
from pathlib import Path

Path(sys.argv[1]).write_bytes(b"first body\nchanged body\n\n")
"""

# 写回保留两个末尾换行的 CRLF 正文。
CRLF_TRAILING_EDIT_SCRIPT = r"""import sys
from pathlib import Path

Path(sys.argv[1]).write_bytes(b"first body\r\nchanged body\r\n\r\n")
"""


# 删光全部内容：保存空文件。
CLEAR_SCRIPT = r"""import sys
from pathlib import Path

Path(sys.argv[1]).write_text("", encoding="utf-8")
"""


class FakeTerminal:
    """面板终端替身：show_panel 依次返回预设结果，空了按 Esc 处理。"""

    input_mode = "modern"

    def __init__(self, panel_results=()) -> None:
        self.panel_results = list(panel_results)
        self.panels = []
        self.pauses = 0

    async def show_panel(self, title, tabs, *, initial: int = 0, hint=None):
        self.panels.append((title, tabs, initial, hint))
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
        self.session = session if session is not None else SimpleNamespace(plugin_session=None)
        self.workspace = "/work"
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


def test_permissions_panel_starts_on_allow_and_keeps_modes_outside_the_panel(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal()

    asyncio.run(permissions_panel(FakeController(terminal)))

    title, tabs, initial, hint = terminal.panels[0]
    assert title == "Permissions" and initial == 1
    assert hint == PERMISSIONS_KEY_HINT
    assert [tab.title for tab in tabs] == ["Recently blocked", "Allow", "Ask", "Deny", "Workspace"]
    assert tabs[4].values == [("add-directory", "Add directory…"), ("workspace", "/work")]


def test_permissions_panel_marks_pending_project_rules(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal()

    asyncio.run(permissions_panel(FakeController(terminal)))

    tabs = terminal.panels[0][1]
    assert tabs[1].values == [
        ("add", "Add a new rule…"),
        ("allow-1", f"Bash(git status) · project · {PENDING_MARK}"),
        ("allow-2", "Read(*) · user"),
    ]
    assert tabs[2].values == [("add", "Add a new rule…"), ("ask-1", "Bash(rm *) · project")]
    assert tabs[3].values == [("add", "Add a new rule…"), ("deny-1", "Write(/etc/*) · local")]
    for tab, description in zip(tabs[1:4], [ALLOW_DESCRIPTION, ASK_DESCRIPTION, DENY_DESCRIPTION]):
        assert tab.description == [description, "settings.local.json: invalid permission entry"]


def test_permissions_panel_shows_the_empty_rule_state(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": {"generation": 1, "entries": [], "diagnostics": []}},
                  calls)
    terminal = FakeTerminal()

    asyncio.run(permissions_panel(FakeController(terminal)))

    tabs = terminal.panels[0][1]
    for tab, description in zip(tabs[1:4], [ALLOW_DESCRIPTION, ASK_DESCRIPTION, DENY_DESCRIPTION]):
        assert tab.description == [description]
        assert tab.values == [("add", "Add a new rule…")]


def test_permissions_allow_page_shows_the_documented_head_description(monkeypatch):
    """Allow 页首行说明与面板按键提示按 ui.md §5.6 的原文。"""

    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal()

    asyncio.run(permissions_panel(FakeController(terminal)))

    assert ALLOW_DESCRIPTION == "Box Agent won't ask before using allowed tools."
    assert ASK_DESCRIPTION == "Box Agent will ask before using these tools."
    assert DENY_DESCRIPTION == "Box Agent will always reject requests to use these tools."
    assert PERMISSIONS_KEY_HINT == "↑/↓ to navigate · enter to select · / to search · ←/→ to switch · esc to cancel"
    tabs = terminal.panels[0][1]
    assert tabs[1].description[0] == ALLOW_DESCRIPTION
    assert terminal.panels[0][3] == PERMISSIONS_KEY_HINT


def test_permissions_workspace_lists_extra_directories_without_changing_permissions(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal([(4, "workspace"), None])
    controller = FakeController(terminal)
    controller.session._extra_allowed_directories = ("/other",)

    asyncio.run(permissions_panel(controller))

    assert controller.applied == []
    assert controller.settings.permission_mode == "default"
    assert terminal.panels[0][1][4].values[-1] == ("directory:0", "/other")
    assert terminal.panels[1][2] == 4


def test_permissions_rule_detail_approves_a_project_rule_with_its_fingerprint(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal([(1, "allow-1"), (1, "approve"), None])

    asyncio.run(permissions_panel(FakeController(terminal)))

    detail_title, detail_tabs = terminal.panels[1][:2]
    assert detail_title == "Bash(git status)"
    assert detail_tabs[0].lines == [
        "Rule: Bash(git status)",
        "Scope: project",
        "Source: /work/.box-agent/settings.json",
        f"Approval: {PENDING_MARK}",
    ]
    assert detail_tabs[1].values == [("approve", "Approve"), ("delete", "Delete")]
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

    assert terminal.panels[1][1][1].values == [("revoke", "Revoke"), ("delete", "Delete")]


def test_permissions_ask_and_deny_details_do_not_show_an_approval_state(monkeypatch):
    """ask 与 deny 规则直接生效，没有批准状态，也不显示 pending approval。"""

    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal([(2, "ask-1"), None, (3, "deny-1"), None])

    asyncio.run(permissions_panel(FakeController(terminal)))

    ask_lines = terminal.panels[1][1][0].lines
    deny_lines = terminal.panels[3][1][0].lines
    assert ask_lines == [
        "Rule: Bash(rm *)",
        "Scope: project",
        "Source: /work/.box-agent/settings.json",
    ]
    assert deny_lines == [
        "Rule: Write(/etc/*)",
        "Scope: local",
        "Source: /work/.box-agent/settings.local.json",
    ]
    assert not any(line.startswith("Approval:") for line in ask_lines + deny_lines)
    assert not any(PENDING_MARK in line for line in ask_lines + deny_lines)
    # 非 allow 规则没有可批准的动作。
    assert terminal.panels[1][1][1].values == [("delete", "Delete")]
    assert terminal.panels[3][1][1].values == [("delete", "Delete")]


def test_permissions_rule_detail_offers_only_delete_for_user_rules(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal([(1, "allow-2"), None])

    asyncio.run(permissions_panel(FakeController(terminal)))

    detail_tabs = terminal.panels[1][1]
    assert detail_tabs[1].values == [("delete", "Delete")]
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

    title, tabs = terminal.panels[0][:2]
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

    assert NO_HOOKS == "no hooks yet"
    assert terminal.panels[0][1][0].lines == ["no hooks yet"]
    # 空态是只读页，没有列表按键提示。
    assert terminal.panels[0][3] is None


def test_hooks_panel_shows_the_list_key_hint(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"hooks": HOOKS_SNAPSHOT}, calls)
    terminal = FakeTerminal()

    asyncio.run(hooks_panel(FakeController(terminal)))

    assert HOOKS_KEY_HINT == "enter to view · esc to close"
    assert terminal.panels[0][3] == HOOKS_KEY_HINT


def test_hooks_rule_detail_lists_the_event_matcher_command_and_timeout(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"hooks": HOOKS_SNAPSHOT}, calls)
    terminal = FakeTerminal([(0, "hook-1"), (1, "approve"), None])

    asyncio.run(hooks_panel(FakeController(terminal)))

    detail_title, detail_tabs = terminal.panels[1][:2]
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
    assert detail_tabs[1].values == [("approve", "Approve"), ("delete", "Delete")]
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

    title, tabs = terminal.panels[0][:2]
    assert title == "Memory"
    assert tabs[0].values == [
        ("source-1", "Project instructions · Checked in at /work/AGENTS.md"),
        ("source-2", f"User instructions · Saved in /home/user/.box-agent/AGENTS.md · {READ_ONLY_MARK}"),
    ]


def test_memory_panel_shows_the_list_key_hint(monkeypatch):
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ)
    terminal = FakeTerminal()

    asyncio.run(memory_panel(FakeController(terminal)))

    assert MEMORY_KEY_HINT == "↑/↓ to navigate · enter to select · esc to close"
    assert terminal.panels[0][3] == MEMORY_KEY_HINT


def test_memory_panel_lists_other_scopes_with_the_raw_scope(monkeypatch):
    """既不是用户级也不是项目级的来源原样列出范围与路径。"""

    calls = []
    snapshot = {
        "revision": "rev-1",
        "sources": [
            {"id": "source-3", "scope": "ancestor", "path": "/work/AGENTS.md",
             "revision": "rev-1", "editable": True, "active": True},
        ],
        "diagnostics": [],
    }
    install_instructions(monkeypatch, snapshot, calls, read=MEMORY_READ)
    terminal = FakeTerminal()

    asyncio.run(memory_panel(FakeController(terminal)))

    assert terminal.panels[0][1][0].values == [("source-3", "ancestor · /work/AGENTS.md")]


def test_memory_panel_shows_the_empty_state(monkeypatch):
    calls = []
    install_instructions(monkeypatch, {"revision": "rev-1", "sources": [], "diagnostics": []},
                         calls, read=MEMORY_READ)
    terminal = FakeTerminal()

    asyncio.run(memory_panel(FakeController(terminal)))

    assert terminal.panels[0][1][0].lines == [NO_MEMORY]
    # 空态是只读页，没有列表按键提示。
    assert terminal.panels[0][3] is None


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


def test_memory_view_lists_the_read_diagnostics_before_the_body(monkeypatch):
    """超出大小上限的来源没有正文，诊断信息要显示出来而不是 (empty)。"""

    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ_LIMITED)
    terminal = FakeTerminal([(0, "source-1"), (1, "view"), None, None])

    asyncio.run(memory_panel(FakeController(terminal)))

    assert terminal.panels[2][1][0].lines == [
        "Instruction source exceeds 64 KiB (65536 bytes); full content and revision were not read",
    ]


def test_memory_view_shows_the_empty_state_without_body_and_diagnostics(monkeypatch):
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ_EMPTY)
    terminal = FakeTerminal([(0, "source-1"), (1, "view"), None, None])

    asyncio.run(memory_panel(FakeController(terminal)))

    assert terminal.panels[2][1][0].lines == [EMPTY_BODY]


def test_memory_edit_does_not_write_when_the_body_is_unchanged(tmp_path, monkeypatch):
    """CRLF 来源没有改动时不写回，临时文件仍要删除。"""

    script = tmp_path / "editor.py"
    script.write_text(KEEP_SCRIPT, encoding="utf-8")
    record = tmp_path / "editor-target.txt"
    monkeypatch.setenv("BOX_AGENT_EDITOR_RECORD", str(record))
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ_CRLF)
    terminal = FakeTerminal([(0, "source-1"), (1, "edit"), None])

    asyncio.run(memory_panel(FakeController(terminal)))

    assert [call for call in calls if call[0] == "write"] == []
    assert terminal.pauses == 1
    assert not os.path.exists(record.read_text(encoding="utf-8"))


def test_memory_edit_keeps_the_original_crlf_line_endings(tmp_path, monkeypatch):
    script = tmp_path / "editor.py"
    script.write_text(CRLF_EDIT_SCRIPT, encoding="utf-8")
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ_CRLF)
    terminal = FakeTerminal([(0, "source-1"), (1, "edit"), None])

    asyncio.run(memory_panel(FakeController(terminal)))

    written = [call for call in calls if call[0] == "write"][0]
    assert written[1] == "source-1"
    assert written[2] == "first body\r\nchanged body\r\n"
    assert written[3] == "rev-1"


def test_memory_edit_keeps_the_original_lf_line_endings(tmp_path, monkeypatch):
    script = tmp_path / "editor.py"
    script.write_text(LF_EDIT_SCRIPT, encoding="utf-8")
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ_LF)
    terminal = FakeTerminal([(0, "source-1"), (1, "edit"), None])

    asyncio.run(memory_panel(FakeController(terminal)))

    written = [call for call in calls if call[0] == "write"][0]
    assert written[2] == "first body\nchanged body\n"


def test_memory_edit_writes_the_source_line_endings_when_the_editor_saves_lf(tmp_path, monkeypatch):
    """编辑器保存 LF 时，CRLF 来源仍按 CRLF 写回。"""

    script = tmp_path / "editor.py"
    script.write_text(LF_EDIT_SCRIPT, encoding="utf-8")
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ_CRLF)
    terminal = FakeTerminal([(0, "source-1"), (1, "edit"), None])

    asyncio.run(memory_panel(FakeController(terminal)))

    written = [call for call in calls if call[0] == "write"][0]
    assert written[2] == "first body\r\nchanged body\r\n"


def test_memory_edit_keeps_the_trailing_newlines_of_an_lf_source(tmp_path, monkeypatch):
    """LF 来源以多个换行结尾时，写回保留用户在编辑器里看到的末尾换行数量。"""

    script = tmp_path / "editor.py"
    script.write_text(LF_TRAILING_EDIT_SCRIPT, encoding="utf-8")
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ_LF_TRAILING)
    terminal = FakeTerminal([(0, "source-1"), (1, "edit"), None])

    asyncio.run(memory_panel(FakeController(terminal)))

    written = [call for call in calls if call[0] == "write"][0]
    assert written[2] == "first body\nchanged body\n\n"


def test_memory_edit_keeps_the_trailing_newlines_of_a_crlf_source(tmp_path, monkeypatch):
    """CRLF 来源以多个换行结尾时，写回同样保留末尾换行数量。"""

    script = tmp_path / "editor.py"
    script.write_text(CRLF_TRAILING_EDIT_SCRIPT, encoding="utf-8")
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ_CRLF_TRAILING)
    terminal = FakeTerminal([(0, "source-1"), (1, "edit"), None])

    asyncio.run(memory_panel(FakeController(terminal)))

    written = [call for call in calls if call[0] == "write"][0]
    assert written[2] == "first body\r\nchanged body\r\n\r\n"


def test_memory_edit_writes_an_empty_body_when_the_editor_clears_the_content(tmp_path, monkeypatch):
    """编辑器里删光全部内容：写回 0 字节，不补换行。"""

    script = tmp_path / "editor.py"
    script.write_text(CLEAR_SCRIPT, encoding="utf-8")
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)
    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ_LF)
    terminal = FakeTerminal([(0, "source-1"), (1, "edit"), None])

    asyncio.run(memory_panel(FakeController(terminal)))

    written = [call for call in calls if call[0] == "write"][0]
    assert written[2] == ""
    assert written[3] == "rev-1"


def test_memory_edit_keeps_a_non_utf8_source_untouched(tmp_path, monkeypatch, capsys):
    """非 UTF-8 的来源读不到正文：不打开编辑器，也不写回原文件。"""

    workspace = tmp_path / "work"
    workspace.mkdir()
    source_file = workspace / "AGENTS.md"
    original = "项目指令\n".encode("gbk")
    source_file.write_bytes(original)
    home = tmp_path / "home"
    home.mkdir()
    runtime = ProjectInstructionRuntime(workspace, home=home)

    from box_agent import session_control

    calls = []
    real = session_control.manage_project_instructions

    async def spy(session, action="list", *, source_id=None, content=None, expected_revision=None):
        calls.append(action)
        return await real(session, action, source_id=source_id, content=content,
                          expected_revision=expected_revision)

    monkeypatch.setattr("box_agent.session_control.manage_project_instructions", spy)

    script = tmp_path / "editor.py"
    script.write_text(EDITOR_SCRIPT, encoding="utf-8")
    record = tmp_path / "editor-target.txt"
    monkeypatch.setenv("BOX_AGENT_EDITOR_RECORD", str(record))
    monkeypatch.setenv("VISUAL", f'"{sys.executable}" "{script}"')
    monkeypatch.delenv("EDITOR", raising=False)

    terminal = FakeTerminal()
    controller = FakeController(terminal, SimpleNamespace(project_instructions=runtime))

    async def scenario():
        snapshot = await runtime.list_sources()
        source = next(item for item in snapshot["sources"] if item["scope"] == "workspace")
        terminal.panel_results = [(0, source["id"]), (1, "edit"), None]
        await memory_panel(controller)

    asyncio.run(scenario())

    assert source_file.read_bytes() == original
    assert "write" not in calls
    assert terminal.pauses == 0
    assert not record.exists()
    assert "must contain valid UTF-8" in capsys.readouterr().out


def test_memory_view_returns_to_the_source_detail_on_escape(monkeypatch):
    """正文字面按 Esc 回到该来源的详情页，详情页按 Esc 回到来源列表。"""

    calls = []
    install_instructions(monkeypatch, MEMORY_SNAPSHOT, calls, read=MEMORY_READ)
    terminal = FakeTerminal([(0, "source-1"), (1, "view"), None, None, None])

    asyncio.run(memory_panel(FakeController(terminal)))

    assert terminal.panels[3][0] == "Project instructions · Checked in at /work/AGENTS.md"
    assert terminal.panels[3][1][1].values == [("view", "View"), ("edit", "Edit")]
    assert terminal.panels[4][0] == "Memory"


def test_escape_closes_the_panel_without_any_action(monkeypatch):
    calls = []
    install_rules(monkeypatch, {"permissions": PERMISSION_SNAPSHOT}, calls)
    terminal = FakeTerminal()

    asyncio.run(permissions_panel(FakeController(terminal)))

    assert len(terminal.panels) == 1
    assert calls == [("permissions", "list", None, None)]


def test_permissions_allow_page_renders_the_head_description_in_a_real_terminal(tmp_path, monkeypatch):
    """Allow 页渲染出页首行说明与面板按键提示。"""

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

        # 默认 Allow 页：页首行是说明，底部是面板按键提示。
        frame = frames[-1]
        assert "Box Agent won't ask before using allowed tools." in frame
        assert "↑/↓ to navigate" in frame and "/ to search" in frame and "esc to cancel" in frame

        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 5) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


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
        assert "Permissions" in frame and "Recently blocked" in frame and "Allow" in frame
        assert "Mode" not in frame and "Workspace" in frame
        assert "Bash(git status)" in frame and "pending approval" in frame

        # → 切到 Ask 页：显示独立说明。
        pipe.send_text("\x1b[C")
        await asyncio.sleep(0.2)
        assert ASK_DESCRIPTION in frames[-1]
        assert "Bash(rm *)" in frames[-1]

        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 5) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
