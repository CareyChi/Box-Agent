"""Exercise actual special-file operations under an external process deadline."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from box_agent.regular_files import NonRegularFileError, open_regular_file


_SPECIAL_IO_SCRIPT = r"""
import asyncio
import errno
import os
import stat
import sys
from pathlib import Path

from box_agent import settings_store
from box_agent.tools import file_tools, safety, workspace_edit_diff
from box_agent.tools.file.read_tool import ReadTool

root, operation, kind = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
workspace, home = root / "workspace", root / "home"
workspace.mkdir()
home.mkdir()
safety.TRASH_DIR = root / "trash"
target = workspace / "target.txt"


def make_special(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        path.unlink()
    if kind == "fifo":
        os.mkfifo(path)
    else:
        path.symlink_to("/dev/zero")


def assert_special(path):
    if kind == "fifo":
        assert stat.S_ISFIFO(path.lstat().st_mode)
    else:
        assert path.is_symlink() and path.resolve() == Path("/dev/zero")


def rejects(callback, expected=OSError):
    try:
        callback()
    except expected as error:
        assert str(error)
    else:
        raise AssertionError("Special source was accepted")


if operation.startswith("settings-"):
    target = settings_store.settings_path(workspace, home=home)
    if operation in {"settings-rollback", "settings-rollback-open-race"}:
        written = settings_store.update_settings(
            lambda current: {"future": "ours"}, workspace=workspace, home=home,
        )
        if operation.endswith("open-race"):
            actual_open = settings_store.open_regular_file
            def replaced_open(path, mode="rb"):
                make_special(path)
                return actual_open(path, mode)
            settings_store.open_regular_file = replaced_open
        else:
            make_special(target)
        rejects(written.rollback, settings_store.SettingsConflictError)
    else:
        make_special(target)
        if operation == "settings-read":
            rejects(lambda: settings_store.read_settings_file(target))
        elif operation == "settings-update":
            def update(current):
                raise AssertionError("Special source became empty settings")
            rejects(lambda: settings_store.update_settings(update, workspace=workspace, home=home))
        else:
            raise AssertionError(operation)
elif operation == "approval-open":
    from box_agent.project_approvals import ProjectApprovalStore
    target = home / "host-control" / "project-approvals.json"
    make_special(target)
    rejects(lambda: asyncio.run(ProjectApprovalStore.open(workspace, home=home)))
elif operation.startswith("permission-"):
    from box_agent.permission_rules import PermissionRulesRuntime
    from box_agent.project_approvals import ProjectApprovalStore
    approvals = ProjectApprovalStore(workspace, home / "host-control" / "project-approvals.json", ())
    target = settings_store.settings_path(workspace, scope="project")
    async def permission_case():
        if operation == "permission-load":
            make_special(target)
            runtime = await PermissionRulesRuntime.load(workspace, approvals=approvals, home=home)
            assert runtime.snapshot.diagnostics
            assert not runtime.snapshot.entries
            assert runtime.invocation_rules().error
        else:
            runtime = await PermissionRulesRuntime.load(workspace, approvals=approvals, home=home)
            previous = runtime.snapshot
            make_special(target)
            try:
                await runtime.manage("reload", is_idle=lambda: True)
            except OSError:
                pass
            else:
                raise AssertionError("Special reload source was accepted")
            assert runtime.snapshot is previous
    asyncio.run(permission_case())
elif operation in {"write", "write-full", "append", "edit"}:
    make_special(target)
    cls = {"write": file_tools.WriteTool, "write-full": file_tools.WriteTool,
           "append": file_tools.AppendTool, "edit": file_tools.EditTool}[operation]
    tool = cls(workspace, allow_full_access=operation == "write-full")
    tool.confirm_workspace_edits = True
    arguments = {"old_str": "old", "new_str": "new"} if operation == "edit" else {"content": "new"}
    result = asyncio.run(tool.execute(str(target), **arguments))
    assert not result.success and result.error
    assert result.permission_request is None
    assert not list(workspace.glob(".*.part"))
    assert not safety.TRASH_DIR.exists()
elif operation == "read-after-await":
    import box_agent.tools.instruction_access as access
    target.write_text("old\n", encoding="utf-8")
    async def replace_after_validation(path, **kwargs):
        assert path == target
        make_special(path)
    access.instruction_access = replace_after_validation
    result = asyncio.run(ReadTool(workspace).execute(str(target)))
    assert not result.success and result.error
elif operation in {"append-after-await", "edit-after-await", "write-after-await", "write-before-replace"}:
    target.write_text("old\n", encoding="utf-8")
    async def replace_after_capture(path, *args):
        assert path == target
        make_special(path)
    if operation == "write-before-replace":
        def replace_before_link(source, destination):
            make_special(Path(destination))
            raise FileExistsError(errno.EEXIST, "concurrent special target")
        file_tools.os.link = replace_before_link
    elif operation == "write-after-await":
        file_tools.abefore_write = replace_after_capture
    else:
        file_tools.acapture_before_bytes = replace_after_capture
    cls = file_tools.EditTool if operation.startswith("edit") else (
        file_tools.AppendTool if operation.startswith("append") else file_tools.WriteTool
    )
    tool = cls(workspace)
    arguments = {"old_str": "old", "new_str": "new"} if cls is file_tools.EditTool else {"content": "new"}
    result = asyncio.run(tool.execute(str(target), **arguments))
    assert not result.success and result.error
    if cls is file_tools.WriteTool:
        cancelled = asyncio.run(tool.execute(str(target), "", cancel=True))
        assert cancelled.success, cancelled.error
        assert not list(workspace.glob(".*.part"))
elif operation in {"preimage-open-race", "backup-open-race"}:
    target.write_text("old\n", encoding="utf-8")
    owner = workspace_edit_diff if operation.startswith("preimage") else safety
    actual_open = owner.open_regular_file
    def replace_before_open(path, mode="rb"):
        if path == target:
            make_special(path)
        return actual_open(path, mode)
    owner.open_regular_file = replace_before_open
    if operation.startswith("preimage"):
        rejects(lambda: workspace_edit_diff.read_workspace_edit_before(target))
    else:
        assert safety.backup_file(target) is None
        assert not safety.TRASH_DIR.exists()
elif operation == "backup-destination":
    target.write_bytes(b"original backup source")
    actual_open = safety.open_regular_file
    destinations = []
    def replace_backup_destination(path, mode="rb"):
        if path != target:
            make_special(path)
            destinations.append(path)
        return actual_open(path, mode)
    safety.open_regular_file = replace_backup_destination
    assert safety.backup_file(target) is None
    assert target.read_bytes() == b"original backup source"
    assert len(destinations) == 1
    target = destinations[0]
elif operation == "cli-input":
    from box_agent.cli_commands import CommandController
    make_special(target)
    controller = object.__new__(CommandController)
    controller.workspace = workspace
    controller.session = object()
    rejects(lambda: asyncio.run(controller._instructions(["set", "source-id", str(target)])))
else:
    raise AssertionError(operation)

assert_special(target)
print("rejected-and-preserved")
"""


def _special_process(tmp_path, operation, kind):
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, "-c", _SPECIAL_IO_SCRIPT, str(tmp_path), operation, kind],
        cwd=root, env={**os.environ, "PYTHONPATH": str(root)},
        capture_output=True, text=True, timeout=15,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert completed.stdout.strip() == "rejected-and-preserved"


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "mkfifo"), reason="POSIX FIFO open semantics")
@pytest.mark.parametrize("operation", [
    "settings-read", "settings-update", "settings-rollback", "settings-rollback-open-race",
    "approval-open", "permission-load", "permission-reload",
    "write", "write-full", "append", "edit", "read-after-await",
    "append-after-await", "edit-after-await", "write-after-await", "write-before-replace",
    "preimage-open-race", "backup-open-race", "backup-destination", "cli-input",
])
def test_fifo_io_rejects_and_preserves_target_with_external_deadline(tmp_path, operation):
    _special_process(tmp_path, operation, "fifo")


@pytest.mark.skipif(os.name == "nt" or not Path("/dev/zero").exists(), reason="POSIX character device")
@pytest.mark.parametrize("operation", [
    "settings-read", "settings-rollback", "read-after-await",
    "append-after-await", "edit-after-await", "cli-input", "backup-open-race", "backup-destination",
])
def test_device_io_rejects_before_consuming_stream(tmp_path, operation):
    _special_process(tmp_path, operation, "device")


@pytest.mark.parametrize("mode", ["rb", "ab", "r+b"])
def test_actual_descriptor_type_is_checked_even_when_named_path_is_regular(tmp_path, monkeypatch, mode):
    from box_agent import regular_files

    target = tmp_path / "ordinary.txt"
    target.write_bytes(b"original")
    actual_open = os.open
    opened = []

    def open_device(path, flags, permissions=0o777):
        descriptor = actual_open(os.devnull, flags, permissions)
        opened.append(descriptor)
        return descriptor

    monkeypatch.setattr(regular_files.os, "open", open_device)
    with pytest.raises(NonRegularFileError):
        with open_regular_file(target, mode):
            pytest.fail("Character-device descriptor was accepted")
    assert target.read_bytes() == b"original"
    with pytest.raises(OSError):
        os.fstat(opened[0])


@pytest.mark.skipif(os.name != "nt", reason="Native Windows reserved device")
@pytest.mark.parametrize("mode", ["rb", "ab", "r+b"])
def test_windows_nul_is_not_an_ordinary_file(mode):
    with pytest.raises(OSError):
        with open_regular_file(Path("NUL"), mode):
            pytest.fail("Windows NUL was accepted")


@pytest.mark.skipif(os.name != "nt", reason="Native Windows reserved device")
def test_windows_nul_settings_are_not_empty_configuration():
    from box_agent.settings_store import read_settings_file

    with pytest.raises(OSError):
        read_settings_file(Path("NUL"))


@pytest.mark.parametrize("mode", ["rb", "ab", "r+b"])
def test_open_time_directory_replacement_is_rejected_without_truncation(tmp_path, monkeypatch, mode):
    from box_agent import regular_files

    target = tmp_path / "ordinary.txt"
    target.write_bytes(b"original")
    actual_open = os.open

    def replace_then_open(path, flags, permissions=0o777):
        target.unlink()
        target.mkdir()
        (target / "keep.txt").write_bytes(b"later contents")
        return actual_open(path, flags, permissions)

    monkeypatch.setattr(regular_files.os, "open", replace_then_open)
    with pytest.raises(OSError):
        with open_regular_file(target, mode):
            pytest.fail("Directory replacement was accepted")
    assert (target / "keep.txt").read_bytes() == b"later contents"


@pytest.mark.parametrize("symlink", [False, True])
def test_regular_modes_preserve_bytes_and_authorized_symlink(tmp_path, symlink):
    target = tmp_path / "ordinary.txt"
    target.write_bytes(b"one\r\ntwo\n")
    path = tmp_path / "alias.txt" if symlink else target
    if symlink:
        try:
            path.symlink_to(target)
        except OSError as error:
            if getattr(error, "winerror", None) == 1314:
                pytest.skip(f"Symlink privilege unavailable: {error}")
            raise
    with open_regular_file(path) as stream:
        assert stream.read() == b"one\r\ntwo\n"
    with open_regular_file(path, "ab") as stream:
        stream.write("三\n".encode("utf-8"))
    assert target.read_bytes() == b"one\r\ntwo\n" + "三\n".encode("utf-8")
    with open_regular_file(path, "r+b") as stream:
        stream.write(b"short\n")
        stream.truncate()
    assert target.read_bytes() == b"short\n"
    assert path.is_symlink() is symlink


@pytest.mark.parametrize("size", [64 * 1024, 64 * 1024 + 1])
async def test_cli_instruction_input_retains_existing_size_limit(tmp_path, monkeypatch, size):
    from box_agent.cli_commands import CommandController
    from box_agent import session_control

    target = tmp_path / "instruction-input.txt"
    target.write_text("x" * size, encoding="utf-8")
    calls = []

    async def manage(session, action, **kwargs):
        calls.append((action, kwargs))
        return {"revision": "fixture"}

    monkeypatch.setattr(session_control, "manage_project_instructions", manage)
    controller = object.__new__(CommandController)
    controller.workspace = tmp_path
    controller.session = SimpleNamespace()
    if size > 64 * 1024:
        with pytest.raises(ValueError, match="exceeds 64 KiB"):
            await controller._instructions(["set", "fixture-source", target.name])
        assert calls == []
    else:
        await controller._instructions(["set", "fixture-source", target.name])
        assert [action for action, _ in calls] == ["read", "write"]
        assert calls[1][1]["content"] == "x" * size
        assert calls[1][1]["expected_revision"] == "fixture"


_FILE_ARGUMENTS = {
    "read": {},
    "search": {"pattern": "old"},
    "write": {"content": "new"},
    "append": {"content": "new"},
    "edit": {"old_str": "old", "new_str": "new"},
}


def _native_file_tool(name, workspace, **kwargs):
    from box_agent.tools.file.read_tool import ReadTool
    from box_agent.tools.file_tools import AppendTool, EditTool, SearchFilesTool, WriteTool

    tool_class = {"read": ReadTool, "search": SearchFilesTool, "write": WriteTool,
                  "append": AppendTool, "edit": EditTool}[name]
    return tool_class(workspace, allow_full_access=False, **kwargs)


@pytest.mark.parametrize("name", list(_FILE_ARGUMENTS))
async def test_native_file_permission_refusal_is_private(tmp_path, name):
    target = tmp_path / "ordinary.txt"
    target.write_bytes(b"old\n")
    engine = SimpleNamespace(check=lambda **kwargs: SimpleNamespace(
        allowed=False, reason="fixture directory refusal", permission_request=None,
    ))
    tool = _native_file_tool(name, tmp_path, permission_engine=engine)
    result = await tool.invoke({"path": str(target), **_FILE_ARGUMENTS[name]})
    assert not result.success and result.error == "fixture directory refusal"
    assert result._invocation_rejected
    assert result.permission_request is None
    assert "_invocation_rejected" not in result.model_dump()
    assert target.read_bytes() == b"old\n"


@pytest.mark.parametrize("name,restriction", [
    ("read", "workspace"), ("write", "control"), ("append", "control"), ("edit", "control"),
])
async def test_native_file_refusal_without_permission_engine_is_marked(
    tmp_path, monkeypatch, name, restriction,
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    if restriction == "control":
        monkeypatch.setenv("BOX_AGENT_HOME", str(workspace))
        target = workspace / "settings.json"
    else:
        target = tmp_path / "outside.txt"
    target.write_bytes(b"old\n")
    result = await _native_file_tool(name, workspace).invoke(
        {"path": str(target), **_FILE_ARGUMENTS[name]},
    )
    assert not result.success and result._invocation_rejected
    assert result.permission_request is None
    assert target.read_bytes() == b"old\n"


async def test_unavailable_input_resource_refusal_is_marked(tmp_path, monkeypatch):
    from box_agent import mcp_input_resources

    target = tmp_path / "ordinary.txt"
    target.write_bytes(b"old\n")
    monkeypatch.setattr(mcp_input_resources, "input_resource_access", lambda *args: False)
    result = await _native_file_tool("read", tmp_path).invoke({"path": str(target)})
    assert not result.success and result._invocation_rejected
    assert result.error.startswith("MCP_RESOURCE_READ_ONLY:")
    assert target.read_bytes() == b"old\n"


async def test_retained_write_transaction_preserves_permission_refusal_marker(tmp_path):
    allowed = True

    def check(**kwargs):
        return SimpleNamespace(allowed=allowed, reason="fixture refusal", permission_request=None)

    tool = _native_file_tool("write", tmp_path, permission_engine=SimpleNamespace(check=check))
    path = str(tmp_path / "new.txt")
    first = await tool.invoke({"path": path, "content": "first", "chunk_index": 0, "final": False})
    assert first.success
    allowed = False
    denied = await tool.invoke({"path": path, "content": "second", "chunk_index": 1})
    assert not denied.success and denied._invocation_rejected
    assert denied.raw_output["transaction_state"] == "active"
    assert "_invocation_rejected" not in denied.model_dump()
    allowed = True
    cancelled = await tool.invoke({"path": path, "content": "", "cancel": True})
    assert cancelled.success
    assert not Path(path).exists()
    assert not list(tmp_path.glob(".*.part"))
