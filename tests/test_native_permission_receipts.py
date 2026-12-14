"""Native permission gates keep execution receipts separate from ordinary failure."""

from email.message import EmailMessage
import os
from pathlib import Path

import pytest

from box_agent.runtime import invoke_tool_with_permissions
from box_agent.tools.bash_tool import BashTool
from box_agent.tools.chat_references import ChatReferences, bind_chat_references
from box_agent.tools.file.email_tool import ExtractEmailAttachmentTool
from box_agent.tools.permissions import CapabilityPolicy, GrantStore, PermissionEngine
from box_agent.tools.ripgrep_tool import GlobTool, GrepTool, _RipgrepTool


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(root / "profile"))
    return root


@pytest.fixture
def forbidden_processes(monkeypatch):
    starts = []

    async def unexpected(self, *args, **kwargs):
        starts.append(type(self).__name__)
        pytest.fail("A native preflight refusal must not start a subprocess")

    monkeypatch.setattr(BashTool, "_create_subprocess", unexpected)
    monkeypatch.setattr(_RipgrepTool, "_spawn", unexpected)
    return starts


def permission_engine(workspace):
    return PermissionEngine(CapabilityPolicy(session_workspace_root=str(workspace)), workspace)


async def invoke(tool, arguments):
    receipts = []
    result, decision = await invoke_tool_with_permissions(
        tool, arguments, on_invoke=lambda: receipts.append("executed"),
    )
    assert decision is None
    return result, receipts


def assert_refused(result, receipts, starts):
    assert not result.success and result._invocation_rejected
    assert receipts == [] and starts == []
    assert "_invocation_rejected" not in result.model_dump()


def make_email(workspace):
    source = workspace / "source.eml"
    message = EmailMessage()
    message.set_content("source message")
    message.add_attachment(b"attachment", maintype="application", subtype="octet-stream", filename="data.bin")
    source.write_bytes(message.as_bytes())
    return source


@pytest.mark.parametrize("gate", ["workspace", "builtin", "control", "permission"])
async def test_attachment_native_output_refusal_has_no_receipt_or_files(workspace, forbidden_processes, gate):
    source = make_email(workspace)
    options = {"workspace_dir": str(workspace), "allow_full_access": False}
    if gate == "workspace":
        target, expected = workspace.parent / "outside.bin", "outside the workspace"
    elif gate == "builtin":
        options["builtin_skills_dir"] = workspace / "managed-skills"
        target, expected = options["builtin_skills_dir"] / "SKILL.md", "BUILTIN_SKILL_READ_ONLY:"
    else:
        target, expected = workspace / "profile" / "settings.json", "HOST_CONTROL_PROTECTED:"
        if gate == "permission":
            options.update(allow_full_access=True, permission_engine=permission_engine(workspace))
    tool = ExtractEmailAttachmentTool(**options)
    before = set(workspace.rglob("*"))
    result, receipts = await invoke(tool, {
        "path": str(source), "attachment_index": 1, "output_path": str(target),
    })
    assert_refused(result, receipts, forbidden_processes)
    assert expected in result.error and result.permission_request is None
    assert set(workspace.rglob("*")) == before and not target.exists()


async def test_attachment_actual_io_failure_keeps_one_receipt(workspace, forbidden_processes):
    source = make_email(workspace)
    target = workspace / "existing.bin"
    target.write_bytes(b"original")
    result, receipts = await invoke(
        ExtractEmailAttachmentTool(workspace_dir=str(workspace), allow_full_access=False),
        {"path": str(source), "attachment_index": 1, "output_path": str(target)},
    )
    assert not result.success and result.error.startswith("EMAIL_EXTRACTION_FAILED:")
    assert not result._invocation_rejected and receipts == ["executed"]
    assert target.read_bytes() == b"original" and forbidden_processes == []


@pytest.mark.parametrize("tool_class", [GrepTool, GlobTool])
@pytest.mark.parametrize("gate", ["permission", "legacy", "home", "git"])
async def test_native_search_refusal_has_no_receipt_or_process(
    workspace, monkeypatch, forbidden_processes, tool_class, gate,
):
    options = {"workspace_dir": str(workspace), "executable": "must-not-launch", "allow_full_access": True}
    if gate in {"permission", "legacy"}:
        target = workspace.parent / "outside"
        if gate == "permission":
            # 资源授权只针对经验证的附件，不能递归搜索整个附件目录。
            store = GrantStore()
            store.register_input_resource_root(target)
            options["permission_engine"] = PermissionEngine(
                CapabilityPolicy(session_workspace_root=str(workspace)), workspace, grant_store=store,
            )
        else:
            options["allow_full_access"] = False
    elif gate == "home":
        target = workspace.parent / "home"
        monkeypatch.setattr(Path, "home", lambda: target)
    else:
        target = workspace / ".git"
    target.mkdir()
    tool = tool_class(**options)
    result, receipts = await invoke(tool, {"path": str(target), "pattern": "needle"})
    assert_refused(result, receipts, forbidden_processes)
    assert result.permission_request is None
    if gate == "home":
        assert result.error.startswith("BROAD_HOME_SEARCH_BLOCKED:")
    elif gate == "git":
        assert result.error.startswith("Searching Git metadata (.git)")
    elif gate == "permission":
        assert result.error.startswith("MCP_RESOURCE_READ_ONLY:")
    else:
        assert "Access denied" in result.error


@pytest.mark.parametrize("tool_class", [GrepTool, GlobTool])
async def test_search_outside_home_distinguishes_explicit_drive_approval(
    workspace, monkeypatch, forbidden_processes, tool_class,
):
    target = workspace.parent / "outside"
    target.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: workspace / "isolated-home"))
    tool = tool_class(
        workspace_dir=str(workspace), executable="must-not-launch", allow_full_access=True,
        permission_engine=permission_engine(workspace),
    )
    result, receipts = await invoke(tool, {"path": str(target), "pattern": "needle"})
    assert_refused(result, receipts, forbidden_processes)
    assert "Access denied" in result.error
    if target.drive:
        assert result.permission_request["scope"] == "filesystem"
        assert result.permission_request["requested_scope"] == "user_home"
        assert result.permission_request["path"] == str(target)
        assert result.permission_request["operation"] == "read"
    else:
        assert result.permission_request is None


@pytest.mark.parametrize("tool_class", [GrepTool, GlobTool])
async def test_missing_search_path_remains_ordinary_failure(workspace, forbidden_processes, tool_class):
    result, receipts = await invoke(
        tool_class(workspace_dir=str(workspace), executable="must-not-launch", allow_full_access=False),
        {"path": str(workspace / "missing"), "pattern": "needle"},
    )
    assert not result.success and result.error.startswith("Search path not found:")
    assert not result._invocation_rejected and receipts == ["executed"]
    assert forbidden_processes == []


@pytest.mark.parametrize("gate", [
    "control", "builtin", "permission", "home-escalation", "legacy", "unverifiable", "drive-root", "cleanup",
])
async def test_bash_native_path_refusal_has_no_receipt_or_process(
    workspace, monkeypatch, forbidden_processes, gate,
):
    options = {"workspace_dir": str(workspace), "allow_full_access": False}
    arguments = {}
    if gate in {"control", "builtin"}:
        target = workspace / "profile" / "settings.json"
        expected = "HOST_CONTROL_PROTECTED:"
        if gate == "builtin":
            options["builtin_skills_dir"] = workspace / "managed-skills"
            target = options["builtin_skills_dir"] / "SKILL.md"
            expected = "BUILTIN_SKILL_READ_ONLY:"
        command = f'echo changed > "{target.as_posix()}"'
    elif gate in {"permission", "home-escalation", "legacy"}:
        target = workspace.parent / "outside.txt"
        target.write_text("preserve outside input", encoding="utf-8")
        command = f'cat "{target.as_posix()}"'
        expected = "Command blocked:" if gate == "legacy" else "Access denied"
        if gate != "legacy":
            if gate == "permission":
                monkeypatch.setattr(Path, "home", lambda: workspace / "isolated-home")
                monkeypatch.chdir(workspace)
                operand = target.as_posix().removeprefix(target.drive)
                assert Path(operand).resolve() == target.resolve()
                command = f'cat "{operand}"'
            engine = permission_engine(workspace)
            if gate == "home-escalation":
                engine._home_dir = workspace.parent.resolve()
            options["permission_engine"] = engine
    elif gate == "unverifiable":
        import box_agent.tools.permissions as permissions

        command, expected = "cd / && pwd", "Cannot verify path permissions"
        options["permission_engine"] = permission_engine(workspace)
        monkeypatch.setattr(permissions, "extract_absolute_paths", lambda *args, **kwargs: [])
        monkeypatch.setattr(permissions, "extract_relative_shell_paths", lambda *args, **kwargs: {})
    elif gate == "drive-root":
        command = "cd / && pwd"
        monkeypatch.chdir(workspace)
        if os.name == "nt":
            expected = (
                f"Access denied: read to {Path('/')} (resolved: {Path('/').resolve()}) "
                "is outside all allowed scopes (active scope: session_workspace)."
            )
        else:
            expected = "Cannot verify path permissions"
        options["permission_engine"] = permission_engine(workspace)
    else:
        command, expected = "echo safe", "HOST_CONTROL_PROTECTED:"
        options["permission_engine"] = permission_engine(workspace)
        arguments["temporary_files"] = ["profile/settings.json"]
    tool = BashTool(**options)
    result, receipts = await invoke(tool, {"command": command, **arguments})
    assert_refused(result, receipts, forbidden_processes)
    if gate == "home-escalation":
        assert expected in result.error
        assert result.permission_request == {
            "type": "permission_request",
            "scope": "filesystem",
            "requested_scope": "user_home",
            "path": str(target),
            "operation": "read",
            "reason": "Path is outside session_workspace",
            "temporary_supported": True,
            "persistent_supported": True,
            "persistent_label": "始终允许此目录",
        }
    elif gate == "drive-root" and os.name == "nt":
        assert result.error == expected and result.permission_request is None
    else:
        assert expected in result.error and result.permission_request is None


@pytest.mark.parametrize("command,expected", [
    ("node html_to_editable_pptx.js --skip-check", "PPTX HTML self-check bypass blocked."),
    ("node sync_image_manifest_status.js manifest.json && echo extra", "PPTX image-status synchronization blocked."),
    ("lark-cli im message list --as bot", "Blocked: lark-cli"),
    ("dws config set", "Blocked: DWS"),
    ("obsidian create note", "Blocked: Obsidian"),
])
async def test_bash_native_product_refusal_survives_full_access(
    workspace, forbidden_processes, command, expected,
):
    result, receipts = await invoke(BashTool(workspace_dir=str(workspace), allow_full_access=True),
                                    {"command": command})
    assert_refused(result, receipts, forbidden_processes)
    assert result.error.startswith(expected) and result.permission_request is None


async def test_bash_native_chat_retention_refusal_has_no_receipt(workspace, forbidden_processes):
    target = workspace / "retained.txt"
    target.write_text("keep this artifact", encoding="utf-8")
    guard = ChatReferences(workspace, restore_history=False)
    guard.paths.add(target.resolve())
    with bind_chat_references(guard):
        result, receipts = await invoke(
            BashTool(workspace_dir=str(workspace), allow_full_access=True),
            {"command": f'rm "{target.as_posix()}"'},
        )
    assert_refused(result, receipts, forbidden_processes)
    assert result.error.startswith("CHAT_REFERENCE_PROTECTED:")
    assert target.read_text(encoding="utf-8") == "keep this artifact"


async def test_bash_native_approval_request_keeps_public_fields_and_no_receipt(workspace, forbidden_processes):
    command = "rm disposable.txt"
    result, receipts = await invoke(BashTool(workspace_dir=str(workspace), allow_full_access=False),
                                    {"command": command})
    assert_refused(result, receipts, forbidden_processes)
    assert result.permission_request["scope"] == "safety"
    assert result.permission_request["command"] == command
    assert result.permission_request["temporary_supported"] is True
    assert result.exit_code == -1


@pytest.mark.parametrize("exit_code", [0, 7])
async def test_bash_real_execution_result_gets_exactly_one_receipt(workspace, exit_code):
    result, receipts = await invoke(BashTool(workspace_dir=str(workspace), allow_full_access=True),
                                    {"command": f"exit {exit_code}", "timeout": 5})
    assert result.exit_code == exit_code
    assert result.success is (exit_code == 0)
    assert not result._invocation_rejected and receipts == ["executed"]
    if exit_code:
        assert result.error.startswith(f"Command failed with exit code {exit_code}")
