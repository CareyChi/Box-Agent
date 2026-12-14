"""U35：终端目录授权选项及 Workspace 面板与本机设置、批准记录的联动。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from box_agent.cli_input import TerminalPermissionNegotiator
from box_agent.cli_rules_panel import permissions_panel
from box_agent.directory_permissions import bind_directory_permissions
from box_agent.permission_rules import PermissionRulesRuntime
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.tools.permissions import GrantStore, PermissionDecision


async def _controller(tmp_path, directories):
    workspace, home = tmp_path / "project", tmp_path / "home"
    settings = workspace / ".box-agent" / "settings.local.json"
    settings.parent.mkdir(parents=True)
    home.mkdir()
    raw = {"other": 7, "permissions": {"ask": ["Bash"], "additionalDirectories": directories}}
    settings.write_text(json.dumps(raw), encoding="utf-8")
    approvals = await ProjectApprovalStore.open(workspace, home=home)
    session = SimpleNamespace(
        agent=SimpleNamespace(workspace_dir=workspace),
        plugin_session=None, run_handle=SimpleNamespace(is_active=False), turn_active=False,
        grant_store=GrantStore(), project_approvals=approvals,
        permission_rules=await PermissionRulesRuntime.load(workspace, approvals=approvals, home=home),
    )
    await bind_directory_permissions(session)
    terminal = SimpleNamespace(show_panel=AsyncMock(return_value=None), choose_permission=AsyncMock(return_value="reject"))
    return SimpleNamespace(workspace=workspace, session=session, terminal=terminal), settings


async def test_workspace_approves_then_deletes_local_directory_and_prompts_again(tmp_path):
    folder = tmp_path / "本机 目录"
    folder.mkdir()
    path = str(folder.resolve())
    controller, settings = await _controller(tmp_path, [path])
    session = controller.session
    session._extra_allowed_directories = (str(tmp_path / "session-only"),)
    request = {"scope": "filesystem", "requested_scope": "read", "path": str(folder / "data.txt")}
    terminal = controller.terminal
    negotiator = TerminalPermissionNegotiator(terminal, session.grant_store, AsyncMock())
    assert await negotiator.negotiate(request) is False
    terminal.choose_permission.assert_awaited_once()

    panel = terminal.show_panel
    await permissions_panel(controller)
    workspace = panel.await_args.args[1][4]
    assert workspace.title == "Workspace"
    assert workspace.values[0] == ("add-directory", "Add directory…")
    assert ("directory:0", session._extra_allowed_directories[0]) in workspace.values
    item_id, label = workspace.values[-1]
    assert label == f"{path} · local settings · pending approval"

    panel.side_effect = [(4, item_id), (1, "approve"), None]
    await permissions_panel(controller)
    detail, actions = panel.await_args_list[-2].args[1]
    assert f"Source: {settings.resolve()}" in detail.lines
    assert actions.values == [("approve", "Approve"), ("delete", "Delete")]
    assert panel.await_args.kwargs["initial"] == 4
    assert panel.await_args.args[1][4].values[-1] == (item_id, f"{path} · local settings")
    approval_file = session.project_approvals.path
    record, = json.loads(approval_file.read_text(encoding="utf-8"))["entries"]
    assert record["kind"] == "directory" and record["scope"] == "local"
    assert await negotiator.negotiate(request) is True
    terminal.choose_permission.assert_awaited_once()

    panel.side_effect = [(4, item_id), (1, "delete"), None]
    await permissions_panel(controller)
    assert panel.await_args_list[-2].args[1][1].values == [("delete", "Delete")]
    assert item_id not in dict(panel.await_args.args[1][4].values)
    assert ("directory:0", session._extra_allowed_directories[0]) in panel.await_args.args[1][4].values
    saved = json.loads(settings.read_text(encoding="utf-8"))
    assert saved["other"] == 7 and saved["permissions"]["ask"] == ["Bash"]
    assert saved["permissions"].get("additionalDirectories", []) == []
    assert json.loads(approval_file.read_text(encoding="utf-8"))["entries"] == []
    assert await negotiator.negotiate(request) is False
    assert terminal.choose_permission.await_count == 2


@pytest.mark.parametrize("action", ["approve", "delete"])
async def test_workspace_does_not_apply_stale_action_to_replaced_directory(tmp_path, capsys, action):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    controller, settings = await _controller(tmp_path, [str(first.resolve())])
    updated = json.dumps({"permissions": {"additionalDirectories": [str(second.resolve())]}})

    async def select(title, tabs, initial=0, **kwargs):
        if title == "Permissions":
            return None if initial == 4 else (4, tabs[4].values[-1][0])
        settings.write_text(updated, encoding="utf-8")
        return 1, action

    controller.terminal.show_panel.side_effect = select
    await permissions_panel(controller)
    assert "Error:" in capsys.readouterr().out
    assert settings.read_text(encoding="utf-8") == updated
    assert not controller.session.project_approvals.path.exists()
    for directory in (first, second):
        assert not controller.session.grant_store.has_filesystem_dir_grant(directory.resolve())


async def test_workspace_shows_invalid_directory_configuration_without_grant(tmp_path):
    controller, settings = await _controller(tmp_path, "not-an-array")
    before = settings.read_bytes()
    await permissions_panel(controller)
    workspace = controller.terminal.show_panel.await_args.args[1][4]
    assert any("additionalDirectories" in line for line in workspace.description)
    assert [key for key, _ in workspace.values] == ["add-directory", "workspace"]
    assert settings.read_bytes() == before
    assert not controller.session.project_approvals.path.exists()


async def test_terminal_only_saves_the_displayed_project_directory_option(tmp_path):
    controller, settings = await _controller(tmp_path, [])
    before = settings.read_bytes()
    terminal, store = controller.terminal, controller.session.grant_store
    negotiator = TerminalPermissionNegotiator(terminal, store, AsyncMock())
    request = {"scope": "filesystem", "requested_scope": "read", "path": str(tmp_path / "file")}
    terminal.choose_permission.return_value = "prompt"
    assert await negotiator.negotiate(request) is True
    terminal.choose_permission.return_value = PermissionDecision(allowed=True, feedback="only once")
    assert (await negotiator.negotiate(request)).feedback == "only once"
    terminal.choose_permission.return_value = "session"
    assert await negotiator.negotiate({"scope": "network", "requested_scope": "fetch"}) is True
    assert store.has_grant("network", "fetch")
    assert await negotiator.negotiate({**request, "persistent_supported": False}) is False
    assert "session" not in dict(terminal.choose_permission.await_args.args[1])
    terminal.choose_permission.return_value = "accept_edits"
    assert await negotiator.negotiate({**request, "requested_scope": "workspace_edit"}) is True
    assert store.has_grant("workspace_edit", "workspace_edit")
    assert not store.has_filesystem_dir_grant(tmp_path.resolve())
    assert settings.read_bytes() == before
    assert not controller.session.project_approvals.path.exists()
