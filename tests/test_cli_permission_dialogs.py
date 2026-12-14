"""权限对话、编辑确认、计划批准与选择器的 pipe-input 与渲染测试（U07）。"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import cli_theme
from box_agent.cli_commands import CommandOutcome
from box_agent.cli_input import (
    ModelSelection,
    TerminalInput,
    TerminalPermissionNegotiator,
    apply_plan_approval_choice,
    format_selector_fragments,
)
from box_agent.cli_permissions import (
    CLIPermissionNegotiator,
    PERMISSION_QUESTION,
    format_permission_dialog_fragments,
    permission_dialog_options,
    permission_dialog_title,
)
from box_agent.cli_renderer import (
    PLAN_APPROVAL_OPTIONS,
    PLAN_APPROVAL_QUESTION,
    TerminalRenderer,
)
from box_agent.events import PlanSnapshotEvent
from box_agent.tools.permissions import GrantStore, PermissionDecision
from box_agent.utils import calculate_display_width


class FixedSizeOutput(DummyOutput):
    """固定列数的终端输出，用于窄终端与边框宽度断言。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__()
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


def make_terminal(
    tmp_path: Path,
    pipe,
    *,
    columns: int = 80,
    theme: str = "dark",
    todo_panel_formatter=lambda items: [],
    **kwargs,
) -> TerminalInput:
    return TerminalInput(
        workspace=tmp_path,
        history_path=tmp_path / "history",
        commands={},
        theme=theme,
        input=pipe,
        output=FixedSizeOutput(columns),
        todo_panel_formatter=todo_panel_formatter,
        **kwargs,
    )


def fragments_text(fragments: list[tuple[str, str]]) -> str:
    return "".join(text for _, text in fragments)


@pytest.mark.parametrize("request_data,title", [
    ({"scope": "filesystem", "requested_scope": "user_home", "operation": "read"}, "Read"),
    ({"scope": "filesystem", "requested_scope": "user_home", "operation": "write"}, "Edit file"),
    ({"scope": "filesystem", "operation": "create"}, "Create file"),
    ({"scope": "filesystem", "tool_name": "grep", "operation": "read"}, "Search"),
    ({"scope": "safety", "requested_scope": "dangerous_command"}, "Bash command"),
    ({"scope": "tool_rule", "tool_name": "web_extract"}, "Fetch"),
    ({"scope": "network", "tool_name": "web_search"}, "Web Search"),
    ({"scope": "network"}, "Fetch"),
    ({"scope": "tool_rule", "tool_name": "mcp__demo__lookup", "command": "find"}, "demo - lookup (MCP)"),
    ({"tool_id": "mcp:demo/lookup"}, "demo - lookup (MCP)"),
    ({"tool_id": "mcp:demo/"}, "Permission"),
    ({"tool_name": "custom_tool", "server_name": 42}, "custom_tool"),
    ({"server_name": "demo"}, "Permission"),
    ({"scope": "tool_rule", "tool_name": "\x1b[2J"}, "Permission"),
    ({}, "Permission"),
])
def test_permission_title_under_rule_uses_tool_not_grant_scope(request_data, title):
    fragments = format_permission_dialog_fragments(
        request_data, permission_dialog_options(request_data), width=60)
    assert fragments_text(fragments).splitlines()[:2] == ["─" * 60, f" {title}"]
    assert ("class:permission bold", f" {title}") in fragments


@pytest.mark.parametrize("columns,fullscreen", [(60, True), (120, False)])
async def test_bash_outside_write_title_through_terminal_negotiation(tmp_path, monkeypatch, columns, fullscreen):
    from box_agent.cli_screen import Screen, ScreenTranscript
    from box_agent.run_control import CancellablePermissionNegotiator, RunControl
    from box_agent.runtime import invoke_tool_with_permissions
    from box_agent.tools.bash_tool import BashTool
    from box_agent.tools.permissions import CapabilityPolicy, PermissionEngine

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = tmp_path / "outside.txt"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    store = GrantStore()
    engine = PermissionEngine(CapabilityPolicy(session_workspace_root=str(workspace)), workspace, store)
    tool = BashTool(str(workspace), allow_full_access=False, non_interactive=True, permission_engine=engine)
    output_text = []

    class Capture(FixedSizeOutput):
        def write(self, text):
            output_text.append(text)

        write_raw = write

    output = Capture(columns)
    with create_pipe_input() as pipe:
        terminal = TerminalInput(
            workspace=workspace, history_path=tmp_path / "history", commands={}, theme="plain",
            input=pipe, output=Screen(output, ScreenTranscript()).output if fullscreen else output,
            todo_panel_formatter=lambda items: [],
        )
        negotiator = TerminalPermissionNegotiator(terminal, store, lambda: asyncio.sleep(0))
        pipe.send_text("3")
        result, decision = await asyncio.wait_for(invoke_tool_with_permissions(
            tool, {"command": f'echo ok > "{target}"'},
            permission_negotiator=CancellablePermissionNegotiator(negotiator, RunControl()),
        ), 5)

    assert decision["scope"] == "filesystem" and decision["requested_scope"] == "user_home"
    assert decision["decision"] == "denied" and not target.exists()
    assert "Bash command" in "".join(output_text)
    assert "tool_name" not in result.permission_request
    assert permission_dialog_title(result.permission_request) != "Bash command"


async def test_permission_title_prefers_registered_mcp_identity_over_command_argument():
    from box_agent.tools.base import ToolResult
    from box_agent.tools.engine.execution import stream_tool_permission_chain

    tool = SimpleNamespace(name="mcp__demo__alias", server_name="demo", remote_name="lookup")
    result = ToolResult(success=False, permission_request={
        "scope": "tool_rule", "requested_scope": "ask", "tool_name": tool.name, "command": "find",
    })
    titles = []

    class Deny:
        async def negotiate(self, request):
            titles.append(permission_dialog_title(request))
            return False

    records = [record async for record in stream_tool_permission_chain(
        result=result, permission_negotiator=Deny(), tool_name=tool.name, tool=tool,
        arguments={"command": "find"}, retry_offer_error=lambda: None,
    )]
    assert titles == ["demo - lookup (MCP)"]
    assert records[-1].policy_decision["decision"] == "denied"
    assert permission_dialog_title(result.permission_request) == "demo - alias (MCP)"


def test_permission_dialog_body_options_and_feedback_rows(tmp_path):
    request = {"scope": "safety", "command": "echo hi", "reason": "Check output"}
    options = permission_dialog_options(request)
    assert options == [("prompt", "Yes"), ("session", "Yes, and don't ask again this session"), ("reject", "No")]
    rows = {}
    fragments = format_permission_dialog_fragments(request, options, width=60, option_rows=rows)
    assert fragments_text(fragments).splitlines() == [
        "─" * 60, " Bash command", " Check output", "", "╌" * 60, " echo hi", "╌" * 60, "",
        " Do you want to proceed?", " ❯ 1. Yes", "   2. Yes, and don't ask again this session",
        "   3. No", "", " tab to amend · esc to cancel",
    ]
    assert rows == {9: 0, 10: 1, 11: 2}
    assert ("class:permission bold", " Bash command") in fragments
    assert ("class:inactive", " Check output") in fragments
    assert ("class:subtle", "╌" * 60) in fragments
    assert ("class:inactive", "1. ") in fragments
    assert ("class:suggestion", "Yes") in fragments
    for index, label in ((0, "Yes, and tell Box what to do next"),
                         (2, "No, and tell Box what to do differently")):
        fragments = format_permission_dialog_fragments(
            request, options, selected_index=index, width=60, feedback=Document("建议改为 2"))
        text = fragments_text(fragments)
        assert f" ❯ {index + 1}. {label}\n      建议改为 2" in text
        assert text.endswith("\n\n esc to cancel")
        assert fragments.count(("[SetCursorPosition]", "")) == 1
    request = {"scope": "filesystem", "path": str(tmp_path / "data.txt"), "requested_scope": "read"}
    assert permission_dialog_options(request)[1] == (
        "session", f"Yes, and always allow access to {tmp_path.resolve()} from this project")
    assert permission_dialog_title({"tool_name": "lookup", "server_name": "demo"}) == "demo - lookup (MCP)"
    assert permission_dialog_title({"tool_name": "web_fetch"}) == "Fetch"


@pytest.mark.parametrize("standalone", [True, False])
@pytest.mark.parametrize("keys,expected", [
    ("\t文字13\x1b[D2\x1b[F\x7f\r", PermissionDecision(allowed=True, feedback="文字12")),
    ("\x1b[A\t\x1b[200~换 2 种方法\x1b[201~\r", PermissionDecision(allowed=False, feedback="换 2 种方法")),
    ("\t  \r", True),
    ("\t取消说明\x1b", False),
    ("\x1b[A\t取消说明\x03", False),
])
async def test_amended_permission_stays_with_one_call(tmp_path, standalone, keys, expected):
    request = {"scope": "filesystem", "path": str(tmp_path / "data.txt"), "requested_scope": "read"}
    store = GrantStore()
    with create_pipe_input() as pipe:
        if standalone:
            negotiator = CLIPermissionNegotiator(store, input=pipe, output=FixedSizeOutput(), theme="plain")
        else:
            terminal = make_terminal(tmp_path, pipe, columns=30, theme="plain")
            terminal.restore_draft("暂存输入")
            negotiator = TerminalPermissionNegotiator(terminal, store, lambda: asyncio.sleep(0))
        pipe.send_text(keys)
        assert await asyncio.wait_for(negotiator.negotiate(request), 3) == expected
        assert not store.has_filesystem_dir_grant(tmp_path / "data.txt")
        pipe.send_text("3")
        assert await asyncio.wait_for(negotiator.negotiate(request), 3) is False
        if not standalone:
            assert terminal.take_draft() == "暂存输入"


async def test_amended_permission_timeout_discards_unsent_text(tmp_path):
    request = {"scope": "safety", "command": "echo hi", "persistent_supported": False}
    with create_pipe_input() as pipe:
        terminal = make_terminal(tmp_path, pipe)
        negotiator = TerminalPermissionNegotiator(terminal, GrantStore(), lambda: asyncio.sleep(0))
        typing = asyncio.Event()
        terminal.on_activity = typing.set
        pipe.send_text("\tunsent")
        task = asyncio.create_task(negotiator.negotiate(request))
        await asyncio.wait_for(typing.wait(), 2)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(task, 0.05)
        pipe.send_text("2")
        assert await asyncio.wait_for(negotiator.negotiate(request), 3) is False


# ---------------------------------------------------------------------------
# 权限对话：数字键直选、↑/↓ + Enter、Esc 等同拒绝、与 CLIPermissionNegotiator 统一
# ---------------------------------------------------------------------------


def test_permission_dialog_digit_key_direct_select_and_session_grant(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        store = GrantStore()
        cancelled: list[bool] = []

        async def cancel():
            cancelled.append(True)

        negotiator = TerminalPermissionNegotiator(terminal, store, cancel)
        target = tmp_path / "notes" / "todo.md"
        request = {
            "scope": "filesystem",
            "requested_scope": "read",
            "path": str(target),
            "reason": "Read file outside workspace",
        }
        pending = asyncio.create_task(negotiator.negotiate(request))
        await asyncio.sleep(0.05)
        # 按数字键 2 直选“本会话不再询问”
        pipe.send_text("2")
        granted = await asyncio.wait_for(pending, 2)
        assert granted is True
        assert store.has_filesystem_dir_grant(target)
        assert not cancelled

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_permission_dialog_arrows_enter_and_escape_equals_reject(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        store = GrantStore()
        cancelled: list[bool] = []

        async def cancel():
            cancelled.append(True)

        negotiator = TerminalPermissionNegotiator(terminal, store, cancel)
        request = {
            "scope": "safety",
            "requested_scope": "dangerous_command",
            "command": "rm -rf build/",
            "reason": "Destructive shell command",
            "persistent_supported": False,
        }

        # ↓ 移到选项 2（拒绝）后按 Enter
        pending = asyncio.create_task(negotiator.negotiate(request))
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[B\r")
        assert await asyncio.wait_for(pending, 2) is False
        assert not cancelled

        # Esc 等同选项 3（拒绝本次调用，不取消整个运行）
        pending = asyncio.create_task(negotiator.negotiate(request))
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is False
        assert not cancelled

        # ↑ 循环或默认选中 1. Yes 直接 Enter 允许本次
        pending = asyncio.create_task(negotiator.negotiate(request))
        await asyncio.sleep(0.05)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) is True

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_cli_permission_negotiator_shares_unified_dialog_and_non_interactive_guard(tmp_path, monkeypatch):
    async def exercise(pipe):
        store = GrantStore()
        negotiator = CLIPermissionNegotiator(
            store,
            theme="plain",
            input=pipe,
            output=FixedSizeOutput(72),
        )
        request = {
            "scope": "safety",
            "requested_scope": "dangerous_command",
            "command": "echo hi",
            "reason": "Run command",
            "persistent_supported": False,
        }
        pending = asyncio.create_task(negotiator.negotiate(request))
        await asyncio.sleep(0.05)
        pipe.send_text("1")
        assert await asyncio.wait_for(pending, 2) is True

        pending = asyncio.create_task(negotiator.negotiate(request))
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is False

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))

    # 非交互 stdin（无注入 input 且非 TTY）不弹对话直接拒绝
    fake_stdin = SimpleNamespace(isatty=lambda: False)
    monkeypatch.setattr("box_agent.cli_permissions.sys.stdin", fake_stdin)
    headless = CLIPermissionNegotiator(GrantStore())
    assert asyncio.run(headless.negotiate({"scope": "safety", "command": "ls"})) is False


# ---------------------------------------------------------------------------
# 编辑确认（workspace_edit）：更新带 diff、新建显示、本会话允许全部编辑
# ---------------------------------------------------------------------------


def test_workspace_edit_dialog_displays_update_with_diff_and_create():
    update_request = {
        "scope": "workspace_edit",
        "requested_scope": "workspace_edit",
        "operation": "edit",
        "path": "src/app.py",
        "diff": "--- src/app.py\n+++ src/app.py\n@@ -1,2 +1,2 @@\n-old_value = 1\n+new_value = 2\n keep = True\n",
        "reason": "Workspace file write requires confirmation.",
        "temporary_supported": True,
        "persistent_supported": False,
    }
    assert permission_dialog_title(update_request) == "Edit file"
    update_options = permission_dialog_options(update_request, current_permission_mode="default")
    assert [opt[0] for opt in update_options] == ["prompt", "accept_edits", "reject"]
    assert update_options[1][1] == "Yes, allow all edits during this session (shift+tab)"

    dark_theme = cli_theme.resolve_theme("dark", color=True)
    update_frags = format_permission_dialog_fragments(
        update_request, update_options, selected_index=0, width=80, theme=dark_theme
    )
    update_text = fragments_text(update_frags)
    assert not any(ch in update_text for ch in "╭╮│╰╯")
    assert update_text.splitlines()[:6] == [
        "─" * 80, " Edit file", " Workspace file write requires confirmation.",
        "", "╌" * 80, " src/app.py",
    ]
    assert update_text.count("╌" * 80) == 2
    assert "old_value = 1" in update_text
    assert "new_value = 2" in update_text
    assert PERMISSION_QUESTION in update_text
    assert "❯ 1. Yes" in update_text
    assert "2. Yes, allow all edits during this session (shift+tab)" in update_text
    assert update_text.splitlines()[-3:] == ["   3. No", "", " tab to amend · esc to cancel"]
    assert any(style == "class:permission" for style, _ in update_frags)
    assert any(style == "class:suggestion" for style, _ in update_frags)

    create_request = {
        "scope": "workspace_edit",
        "requested_scope": "workspace_edit",
        "operation": "create",
        "path": "src/new_module.py",
        "diff": "--- src/new_module.py\n+++ src/new_module.py\n@@ -0,0 +1,2 @@\n+def hello():\n+    return 'world'\n",
        "reason": "Workspace file write requires confirmation.",
    }
    assert permission_dialog_title(create_request) == "Create file"
    create_options = permission_dialog_options(create_request, current_permission_mode="default")
    create_text = fragments_text(
        format_permission_dialog_fragments(
            create_request, create_options, selected_index=0, width=80, theme=dark_theme
        )
    )
    assert "Create file" in create_text
    assert " src/new_module.py" in create_text.splitlines()
    assert "def hello():" in create_text


def test_workspace_edit_accept_all_switches_to_accept_edits_and_skips_future_prompts(tmp_path):
    async def exercise(pipe):
        current_mode = ["default"]
        switched_modes: list[str] = []

        async def set_mode(mode: str) -> None:
            switched_modes.append(mode)
            current_mode[0] = mode

        terminal = make_terminal(
            tmp_path,
            pipe,
            permission_mode=lambda: current_mode[0],
            set_permission_mode=set_mode,
        )
        store = GrantStore()
        negotiator = TerminalPermissionNegotiator(terminal, store, lambda: asyncio.sleep(0))

        first_request = {
            "scope": "workspace_edit",
            "requested_scope": "workspace_edit",
            "operation": "edit",
            "path": str(tmp_path / "a.py"),
            "diff": "--- a.py\n+++ a.py\n@@ -1 +1 @@\n-a = 1\n+a = 2\n",
        }
        pending = asyncio.create_task(negotiator.negotiate(first_request))
        await asyncio.sleep(0.05)
        # 选项 2：本会话允许全部编辑
        pipe.send_text("2")
        assert await asyncio.wait_for(pending, 2) is True
        assert switched_modes == ["acceptEdits"]
        assert current_mode[0] == "acceptEdits"

        # 后续编辑不再询问（无需任何键盘输入即放行）
        second_request = {
            "scope": "workspace_edit",
            "requested_scope": "workspace_edit",
            "operation": "create",
            "path": str(tmp_path / "b.py"),
            "diff": "--- b.py\n+++ b.py\n@@ -0,0 +1 @@\n+b = 1\n",
        }
        assert await asyncio.wait_for(negotiator.negotiate(second_request), 0.5) is True

        # 已在 acceptEdits 模式时不显示“本会话允许全部编辑”选项
        opts_in_accept = permission_dialog_options(
            second_request, current_permission_mode="acceptEdits"
        )
        assert [opt[0] for opt in opts_in_accept] == ["prompt", "reject"]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 计划批准（ui.md §4.7）：三选项选择器与控制器结果映射、planMode 边框渲染
# ---------------------------------------------------------------------------


def test_plan_approval_three_options_and_controller_mapping(tmp_path):
    class StubController:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        async def apply_setting(self, key: str, value: str) -> None:
            self.calls.append(("apply_setting", key, value))

        async def dispatch(self, command: str) -> CommandOutcome:
            self.calls.append(("dispatch", command))
            if command == "/approve":
                return CommandOutcome(prompt="Execute the approved plan.")
            return CommandOutcome()

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 选项 1：批准并切换到 acceptEdits
        c1 = StubController()
        pending = asyncio.create_task(terminal.choose_plan_approval())
        await asyncio.sleep(0.05)
        pipe.send_text("1")
        choice1 = await asyncio.wait_for(pending, 2)
        assert choice1 == "approve_auto"
        outcome1 = await apply_plan_approval_choice(choice1, c1)
        assert c1.calls == [
            ("apply_setting", "permission_mode", "acceptEdits"),
            ("dispatch", "/approve"),
        ]
        assert outcome1.prompt == "Execute the approved plan."

        # 选项 2：批准并保持 default
        c2 = StubController()
        pending = asyncio.create_task(terminal.choose_plan_approval())
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[B\r")
        choice2 = await asyncio.wait_for(pending, 2)
        assert choice2 == "approve_manual"
        outcome2 = await apply_plan_approval_choice(choice2, c2)
        assert c2.calls == [
            ("apply_setting", "permission_mode", "default"),
            ("dispatch", "/approve"),
        ]
        assert outcome2.prompt == "Execute the approved plan."

        # 选项 3（或 Esc）：拒绝（等同 /deny）
        c3 = StubController()
        pending = asyncio.create_task(terminal.choose_plan_approval())
        await asyncio.sleep(0.05)
        pipe.send_text("3")
        choice3 = await asyncio.wait_for(pending, 2)
        assert choice3 == "reject"
        outcome3 = await apply_plan_approval_choice(choice3, c3)
        assert c3.calls == [("dispatch", "/deny")]
        assert outcome3.prompt is None

        c_esc = StubController()
        pending = asyncio.create_task(terminal.choose_plan_approval())
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b")
        choice_esc = await asyncio.wait_for(pending, 2)
        assert choice_esc == "reject"
        await apply_plan_approval_choice(choice_esc, c_esc)
        assert c_esc.calls == [("dispatch", "/deny")]

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_plan_snapshot_renders_plan_mode_box_and_three_options(capsys):
    renderer = TerminalRenderer(theme="plain", width=60)
    renderer.render(
        PlanSnapshotEvent(
            payload={
                "approval": {"state": "pending", "request_id": "req-1"},
                "plan": {
                    "id": "plan-1",
                    "title": "Refactor auth module",
                    "steps": [{"title": "Update token parser", "status": "pending"}],
                    "verification": ["uv run pytest tests/test_auth.py -q"],
                },
            }
        )
    )
    out = capsys.readouterr().out
    assert "╭" in out and "╰" in out
    assert "Refactor auth module" in out
    assert "1. Update token parser" in out
    assert "uv run pytest tests/test_auth.py -q" in out
    assert PLAN_APPROVAL_QUESTION not in out
    for idx, (_, label) in enumerate(PLAN_APPROVAL_OPTIONS, 1):
        assert f"{idx}. {label}" not in out
    assert "/approve to execute" not in out


def test_plan_approval_chooser_renders_three_options_default_and_keys(tmp_path):
    frags = format_selector_fragments(
        PLAN_APPROVAL_QUESTION,
        list(PLAN_APPROVAL_OPTIONS),
        selection=0,
        width=80,
        border_style="class:planmode",
        numbered=True,
    )
    rendered = fragments_text(frags)
    assert PLAN_APPROVAL_QUESTION in rendered
    assert f"❯ 1. {PLAN_APPROVAL_OPTIONS[0][1]}" in rendered
    assert f"  2. {PLAN_APPROVAL_OPTIONS[1][1]}" in rendered
    assert f"  3. {PLAN_APPROVAL_OPTIONS[2][1]}" in rendered

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 默认选中第 1 项，直接按 Enter 批准并切换 acceptEdits
        pending = asyncio.create_task(terminal.choose_plan_approval())
        await asyncio.sleep(0.05)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "approve_auto"

        # 数字键直选第 2 项
        pending = asyncio.create_task(terminal.choose_plan_approval())
        await asyncio.sleep(0.05)
        pipe.send_text("2")
        assert await asyncio.wait_for(pending, 2) == "approve_manual"

        # Esc 拒绝
        pending = asyncio.create_task(terminal.choose_plan_approval())
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) == "reject"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 选择器（ui.md §3.1）：筛选、数字直选、↑/↓、Esc、模型选择器 ←/→ 与 s
# ---------------------------------------------------------------------------


def test_selector_filtering_digit_select_and_model_effort_controls(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        choices = [
            ("claude-sonnet", "Claude Sonnet 4"),
            ("gpt-4o", "GPT-4o"),
            ("deepseek-r1", "DeepSeek R1"),
        ]

        # 输入筛选后按 Enter 确认
        pending = asyncio.create_task(terminal.choose("Model", choices, "claude-sonnet"))
        await asyncio.sleep(0.05)
        pipe.send_text("deep\r")
        assert await asyncio.wait_for(pending, 2) == "deepseek-r1"

        # 筛选无结果时 Backspace 恢复，再用数字键直选
        pending = asyncio.create_task(terminal.choose("Model", choices))
        await asyncio.sleep(0.05)
        pipe.send_text("zzz\r\x08\x08\x082")
        assert await asyncio.wait_for(pending, 2) == "gpt-4o"

        # Esc 取消
        pending = asyncio.create_task(terminal.choose("Model", choices))
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

        # 模型选择器：→ 调 effort，Enter 保存为用户默认
        pending = asyncio.create_task(
            terminal.choose_model(
                "Model",
                choices,
                current="claude-sonnet",
                effort_options=["low", "medium", "high"],
                current_effort="medium",
            )
        )
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[C\r")
        result_default = await asyncio.wait_for(pending, 2)
        assert result_default == ModelSelection(
            value="claude-sonnet", effort="high", save_default=True
        )

        # 模型选择器：↓ 选第二项，← 调 effort，s 仅本会话
        pending = asyncio.create_task(
            terminal.choose_model(
                "Model",
                choices,
                current="claude-sonnet",
                effort_options=["low", "medium", "high"],
                current_effort="medium",
            )
        )
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[B\x1b[Ds")
        result_session = await asyncio.wait_for(pending, 2)
        assert result_session == ModelSelection(
            value="gpt-4o", effort="low", save_default=False
        )

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 窄终端（≤60 列）、长文本折叠、无颜色输出
# ---------------------------------------------------------------------------


def test_narrow_terminal_long_diff_folding_and_plain_theme():
    long_diff_lines = ["--- src/very/long/path/module.py", "+++ src/very/long/path/module.py", "@@ -1,1 +1,25 @@"]
    long_diff_lines.extend(f"+line_{i} = '这是一个很长的中文字符串用于窄终端截断检查_{i}'" for i in range(25))
    request = {
        "scope": "workspace_edit",
        "requested_scope": "workspace_edit",
        "operation": "edit",
        "path": "src/very/long/path/with/many/segments/module.py",
        "diff": "\n".join(long_diff_lines) + "\n",
        "reason": "Workspace file write requires confirmation.",
    }
    options = permission_dialog_options(request, current_permission_mode="default")
    plain_theme = cli_theme.resolve_theme("plain")
    frags = format_permission_dialog_fragments(
        request, options, selected_index=0, width=50, theme=plain_theme
    )
    rendered = fragments_text(frags)
    assert "\x1b" not in rendered
    assert re.search(r"… \+\d+ more lines", rendered)
    assert len(rendered.splitlines()) <= 22
    assert rendered.endswith(" tab to amend · esc to cancel")
    assert rendered.splitlines()[0] == "─" * 50
    for line in rendered.splitlines():
        assert calculate_display_width(line) <= 50

    sel_frags = format_selector_fragments(
        "选择一个很长的模型标题用于窄终端测试",
        [("m1", "模型一 — 超长描述文本会被省略号截断在边框内")],
        selection=0,
        width=48,
    )
    sel_text = fragments_text(sel_frags)
    assert any(style == "class:suggestion" for style, _ in sel_frags)
    assert sel_text.splitlines()[0] == "▔" * 48
    for line in sel_text.splitlines():
        assert calculate_display_width(line) <= 48


def test_interactive_turn_end_wires_plan_approval_chooser_and_applies_choice(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from box_agent import cli, cli_input
    from box_agent.cli_settings import CLISettings
    from box_agent.session_log import SessionLog

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "state"
    home.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    monkeypatch.setattr("prompt_toolkit.patch_stdout.patch_stdout", lambda **kwargs: nullcontext())

    log = SessionLog.create(home / "sessions", session_id="plan-wire-1", cwd=workspace)
    renderer = TerminalRenderer(theme="plain", width=80)
    agent = SimpleNamespace(
        _cli_renderer=renderer,
        _permission_negotiator=None,
        _proposal_negotiator=None,
        _input_allowed_directories=(),
        session_log=log,
        tools={},
        messages=[],
        last_stop_reason="end_turn",
    )
    session = SimpleNamespace(
        agent=agent,
        config=SimpleNamespace(
            llm=SimpleNamespace(model="fixture-model"),
            agent=SimpleNamespace(memory_backend_type="none"),
        ),
        skill_loader=None,
        skill_scratch_dir=None,
        source_text="",
        cancelled=False,
        force_plan_start=False,
        pending_plan_approval=None,
        _terminal_plan_response=None,
        run_handle=SimpleNamespace(is_active=False, cancel=lambda: asyncio.sleep(0)),
        grant_store=GrantStore(),
        permission_mode="plan",
    )

    prompts_run: list[str] = []
    switched_modes: list[str] = []

    async def fake_turn(sess, *, user_message, **kwargs):
        text = user_message.text if hasattr(user_message, "text") else str(user_message)
        prompts_run.append(text)
        if len(prompts_run) == 1:
            sess.pending_plan_approval = {"state": "pending", "request_id": "req-plan-1", "plan_id": "plan-1"}
            return "plan draft"
        sess.pending_plan_approval = None
        sess._terminal_plan_response = None
        return "executed plan"

    async def fake_switch_mode(sess, mode, *, _on_committed=None):
        switched_modes.append(mode)
        sess.permission_mode = mode
        receipt = {"permission_mode": mode}
        if _on_committed is not None:
            _on_committed(receipt)
        return receipt

    monkeypatch.setattr(cli, "_run_session_turn", fake_turn)
    monkeypatch.setattr("box_agent.cli_commands.switch_permission_mode", fake_switch_mode)

    read_inputs = iter(["build feature", "/exit"])
    choose_calls: list[str] = []

    class PlanWiringTerminal(cli_input.TerminalInput):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, input=pipe, output=FixedSizeOutput(80))
            self._idle_event = asyncio.Event()
            self._idle_event.set()

        def set_busy(self, busy: bool) -> None:
            super().set_busy(busy)
            if busy:
                self._idle_event.clear()
            else:
                self._idle_event.set()

        async def read(self, **kwargs):
            await self._idle_event.wait()
            return next(read_inputs)

        async def choose_plan_approval(self) -> str:
            choose_calls.append("called")
            return "approve_auto"

    monkeypatch.setattr(cli_input, "TerminalInput", PlanWiringTerminal)

    async def noop_async(*args, **kwargs):
        return None

    with create_pipe_input() as pipe:
        try:
            code = asyncio.run(
                cli._run_interactive_terminal(
                    session,
                    workspace_dir=workspace,
                    config_path=home / "config.yaml",
                    settings=CLISettings(permission_mode="plan", theme="plain"),
                    session_id="plan-wire-1",
                    trace_writer=SimpleNamespace(write=lambda *a, **kw: None),
                    session_start=0.0,
                    select_skills=noop_async,
                    filter_skills=lambda *a, **kw: None,
                    save_goal=lambda: None,
                    mcp_task=None,
                    sandbox_mode=False,
                )
            )
        finally:
            log.close()

    assert code == 0
    assert choose_calls == ["called"]
    assert switched_modes == ["acceptEdits"]
    assert prompts_run == ["build feature", "Execute the approved plan."]


def test_ctrl_t_todo_panel_uses_renderer_format_todo_panel_with_ansi(tmp_path):
    items = [
        {"task": "已完成任务", "status": "completed"},
        {"task": "进行中任务", "status": "in_progress"},
        {"task": "待办任务三", "status": "pending"},
        {"task": "待办任务四", "status": "pending"},
        {"task": "待办任务五", "status": "pending"},
        {"task": "超出一项的隐藏任务", "status": "pending"},
    ]
    dark_renderer = TerminalRenderer(
        theme=cli_theme.resolve_theme("dark", env={"COLORTERM": "truecolor"}, color=True),
        width=60,
    )
    plain_renderer = TerminalRenderer(
        theme=cli_theme.resolve_theme("plain", color=False),
        width=48,
    )
    with create_pipe_input() as pipe:
        terminal = make_terminal(
            tmp_path,
            pipe,
            columns=50,
            theme="dark",
            tasks_provider=lambda: items,
            todo_panel_formatter=dark_renderer.format_todo_panel,
        )
        terminal._show_tasks = True
        frags = terminal._tasks_fragments()
        text = fragments_text(frags)
        assert "☒ 已完成任务" in text
        assert "☐ 进行中任务" in text
        assert "… +1 more" in text
        assert "超出一项的隐藏任务" not in text
        # 保留渲染器输出的颜色/粗体/删除线 ANSI 样式
        assert any("bold" in style for style, _ in frags)
        assert any("strike" in style for style, _ in frags)
        for line in text.splitlines():
            assert calculate_display_width(line) <= 50

        # 无颜色模式（plain）与窄终端截断
        plain_terminal = make_terminal(
            tmp_path,
            pipe,
            columns=24,
            theme="plain",
            tasks_provider=lambda: [{"task": "这是一条用于验证窄终端截断的超长中文任务", "status": "in_progress"}],
            todo_panel_formatter=plain_renderer.format_todo_panel,
        )
        plain_terminal._show_tasks = True
        plain_frags = plain_terminal._tasks_fragments()
        plain_text = fragments_text(plain_frags)
        assert "\x1b" not in plain_text
        assert calculate_display_width(plain_text) <= 24
        assert plain_text.endswith("…")


def test_permission_dialog_height_limit_on_24_row_terminal():
    diff_lines = ["--- src/app.py", "+++ src/app.py", "@@ -1,1 +1,20 @@"]
    diff_lines.extend(f"+value_{i} = {i}" for i in range(20))
    request = {
        "scope": "workspace_edit",
        "requested_scope": "workspace_edit",
        "operation": "edit",
        "path": "src/app.py",
        "diff": "\n".join(diff_lines) + "\n",
        "reason": "Workspace file write requires confirmation.",
    }
    options = permission_dialog_options(request, current_permission_mode="default")
    plain_theme = cli_theme.resolve_theme("plain")
    frags = format_permission_dialog_fragments(
        request, options, selected_index=0, width=80, rows=24, theme=plain_theme
    )
    rendered = fragments_text(frags)
    lines = rendered.splitlines()
    assert len(lines) <= 22
    assert re.search(r"… \+\d+ more lines", rendered)
    assert any(style == "class:inactive" and "more lines" in text for style, text in frags)
    assert PERMISSION_QUESTION in rendered
    assert "❯ 1. Yes" in rendered
    assert "2. Yes, allow all edits during this session (shift+tab)" in rendered
    assert rendered.endswith("   3. No\n\n tab to amend · esc to cancel")

    # rows 不可用（<= 0）时回退为 24 行，总行数同样不超过 22
    fallback_rendered = fragments_text(
        format_permission_dialog_fragments(
            request, options, selected_index=0, width=80, rows=0, theme=plain_theme
        )
    )
    assert len(fallback_rendered.splitlines()) <= 22
    assert fallback_rendered.endswith("   3. No\n\n tab to amend · esc to cancel")


def test_permission_dialog_narrow_terminal_wraps_options_and_keeps_esc_visible():
    bash_request = {
        "scope": "safety",
        "requested_scope": "dangerous_command",
        "command": "rm -rf build/",
        "reason": "Destructive command",
    }
    bash_options = permission_dialog_options(bash_request, current_permission_mode="default")
    edit_request = {
        "scope": "workspace_edit",
        "requested_scope": "workspace_edit",
        "operation": "edit",
        "path": "src/app.py",
        "diff": "--- a.py\n+++ a.py\n@@ -1 +1 @@\n-a = 1\n+a = 2\n",
    }
    edit_options = permission_dialog_options(edit_request, current_permission_mode="default")
    plain_theme = cli_theme.resolve_theme("plain")

    for width in (30, 50):
        for req, opts in ((bash_request, bash_options), (edit_request, edit_options)):
            rendered = fragments_text(
                format_permission_dialog_fragments(
                    req, opts, selected_index=0, width=width, rows=24, theme=plain_theme
                )
            )
            assert "❯ 1." in rendered
            assert "  2." in rendered
            assert "  3." in rendered
            assert rendered.endswith(" tab to amend · esc to cancel")
            for line in rendered.splitlines():
                assert calculate_display_width(line) <= width

    # 验证续行缩进对齐标签起点且 CJK 按显示宽度折行
    cjk_options = [
        ("prompt", "允许本次操作"),
        ("reject", "拒绝并告诉模型改用其他方案来解决当前问题 (esc)"),
    ]
    cjk_rendered = fragments_text(
        format_permission_dialog_fragments(
            bash_request, cjk_options, selected_index=0, width=30, rows=24, theme=plain_theme
        )
    )
    assert "❯ 1." in cjk_rendered
    assert "  2." in cjk_rendered
    assert "(esc)" in cjk_rendered
    cjk_lines = cjk_rendered.splitlines()
    for line in cjk_lines:
        assert calculate_display_width(line) <= 30
    opt2_idx = next(i for i, line in enumerate(cjk_lines) if "  2. " in line)
    # 续行与选项文字左端对齐。
    assert cjk_lines[opt2_idx + 1].startswith(" " * 6)


def test_short_permission_dialog_retains_requested_action_omission_and_hit_targets():
    for field in ("command", "path"):
        request = {"scope": "safety", field: "first action\nsecond\nthird\nfourth"}
        options = [("prompt", "Yes"), ("reject", "No")]
        hits = {}
        lines = fragments_text(format_permission_dialog_fragments(
            request, options, width=60, rows=11, option_rows=hits,
        )).splitlines()
        assert len(lines) <= 11
        assert " first action" in lines and " … +3 more lines" in lines
        assert [lines[row].strip() for row in hits] == ["❯ 1. Yes", "2. No"]
        assert list(hits.values()) == [0, 1]
        normal = fragments_text(format_permission_dialog_fragments(request, options, width=60))
        assert normal.splitlines()[2:4] == ["", "╌" * 60]


def test_permission_dialog_sanitizes_control_chars_and_escape_sequences():
    dark_theme = cli_theme.resolve_theme("dark", color=True)
    bash_request = {
        "scope": "safety",
        "requested_scope": "dangerous_command",
        "command": "\x1b[2J\x1b[1;1H❯ 1. Yes\x1b]0;FakeTitle\x07\x07\x08\r\tline2\nnext",
        "path": "/tmp/\x1b[31mevil.sh\x1b[0m",
        "reason": "Run \x1b[?25lcommand\x00 now",
    }
    bash_options = permission_dialog_options(bash_request, current_permission_mode="default")
    frags = format_permission_dialog_fragments(
        bash_request, bash_options, selected_index=0, width=80, rows=24, theme=dark_theme
    )
    rendered = fragments_text(frags)
    assert "\x1b" not in rendered
    assert "\x00" not in rendered
    assert "\x07" not in rendered
    assert "\x08" not in rendered
    assert "\r" not in rendered
    assert "FakeTitle" not in rendered
    assert PERMISSION_QUESTION in rendered
    assert "❯ 1. Yes" in rendered
    assert "2. Yes, and don't ask again this session" in rendered
    assert rendered.endswith("   3. No\n\n tab to amend · esc to cancel")
    assert any(style == "class:permission" for style, _ in frags)
    assert any(style == "class:suggestion" for style, _ in frags)

    edit_request = {
        "scope": "workspace_edit",
        "requested_scope": "workspace_edit",
        "operation": "edit",
        "path": "src/\x1b[2Japp.py",
        "diff": "--- src/app.py\n+++ src/app.py\n@@ -1 +1 @@\n-\x1b[2Jold = 1\n+\x1b[31mnew = 2\x1b[0m\n",
        "reason": "\x1b]0;spoof\x07Edit file",
    }
    edit_options = permission_dialog_options(edit_request, current_permission_mode="default")
    edit_frags = format_permission_dialog_fragments(
        edit_request, edit_options, selected_index=0, width=80, rows=24, theme=dark_theme
    )
    edit_rendered = fragments_text(edit_frags)
    assert "\x1b" not in edit_rendered
    assert "spoof" not in edit_rendered
    assert "old = 1" in edit_rendered
    assert "new = 2" in edit_rendered
    assert any(style == "class:permission" for style, _ in edit_frags)
    assert any("bg:" in style for style, _ in edit_frags)
