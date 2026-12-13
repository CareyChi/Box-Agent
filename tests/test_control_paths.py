import json
from pathlib import Path
import subprocess
import sys

import pytest

from box_agent.tools.control_paths import command_control_write_error, control_write_error, host_control_paths
from box_agent.tools.file_tools import AppendTool, EditTool, WriteTool
from box_agent.tools.jupyter_tool import _kernel_write_guard_setup_code
from box_agent.tools.permissions import CapabilityPolicy, GrantStore, PermissionEngine


@pytest.fixture
def control_home(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    return home


@pytest.mark.parametrize("relative", ["settings.json", "config/cli-settings.json", "host-control/project-approvals.json"])
def test_host_controls_precede_product_and_directory_grants(control_home, relative):
    target = control_home / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    grants = GrantStore()
    grants.add_filesystem_dir_grant(control_home, "session")
    engine = PermissionEngine(CapabilityPolicy(), control_home, grant_store=grants)
    decision = engine.check("filesystem.write", {"path": str(target)}, "bash")
    assert not decision.allowed and "HOST_CONTROL_PROTECTED" in decision.reason
    assert decision.permission_request is None
    assert engine.check("filesystem.read", {"path": str(target)}, "read_file").allowed


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["write", "edit", "append"])
async def test_direct_file_writes_cannot_modify_host_controls(control_home, kind):
    target = control_home / "settings.json"
    target.write_text("original", encoding="utf-8")
    if kind == "write":
        result = await WriteTool(str(control_home), allow_full_access=False).execute(str(target), "new")
    elif kind == "edit":
        result = await EditTool(str(control_home), allow_full_access=False).execute(str(target), "original", "new")
    else:
        result = await AppendTool(str(control_home), allow_full_access=False).execute(str(target), "new")
    assert not result.success and "HOST_CONTROL_PROTECTED" in result.error
    assert target.read_text(encoding="utf-8") == "original"


@pytest.mark.asyncio
async def test_full_file_access_is_explicit_and_host_store_remains_writable(control_home):
    target = control_home / "settings.json"
    result = await WriteTool(str(control_home), allow_full_access=True).execute(str(target), "{}")
    assert result.success
    from box_agent.settings_store import update_settings
    update_settings(lambda values: {**values, "fixture": True}, workspace=control_home, home=control_home)
    assert json.loads(target.read_text(encoding="utf-8"))["fixture"] is True


@pytest.mark.parametrize("shell", ["posix", "powershell"])
def test_known_shell_writes_and_destructive_ancestors_are_protected(control_home, shell):
    path = (control_home / "settings.json").as_posix()
    commands = ([f"echo changed > '{path}'", f"rm -rf '{control_home.as_posix()}'",
                 f"mv '{control_home.as_posix()}' moved"] if shell == "posix" else
                [f"Set-Content -LiteralPath '{path}' -Value changed",
                 f"Remove-Item -Recurse '{control_home.as_posix()}'",
                 f"Move-Item '{control_home.as_posix()}' moved"])
    for command in commands:
        assert command_control_write_error(command, control_home.parent, posix=shell == "posix"), command
    assert control_write_error(control_home) is None
    assert control_write_error(control_home, ancestors=True)
    assert control_write_error(control_home / "sessions" / "ordinary.txt") is None


def test_symlink_alias_cannot_write_controls(control_home, monkeypatch):
    # Path.resolve is the shared cross-platform boundary; emulate an alias when
    # Windows runners do not provide the CreateSymbolicLink privilege.
    alias = control_home.parent / "alias.json"
    target = control_home / "settings.json"
    original = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *args, **kwargs:
                        target if self == alias else original(self, *args, **kwargs))
    assert control_write_error(alias)


def test_existing_inline_code_path_recognizer_protects_host_controls(control_home):
    target = (control_home / "settings.json").as_posix()
    commands = [f"python -c \"open('{target}', 'w').write('changed')\"",
                f"python -c \"from pathlib import Path; Path('{target}').write_text('changed')\""]
    for command in commands:
        assert command_control_write_error(command, control_home.parent, posix=True)


@pytest.mark.parametrize("operation", ["write", "delete", "move"])
def test_jupyter_audit_protocol_rejects_control_writes_and_ancestors(control_home, operation):
    target = control_home / "settings.json"
    target.write_text("original", encoding="utf-8")
    code = _kernel_write_guard_setup_code(control_home.parent)
    action = {"write": f"open({str(target)!r}, 'w').write('changed')",
              "delete": f"__import__('shutil').rmtree({str(control_home)!r})",
              "move": f"__import__('os').rename({str(control_home)!r}, {str(control_home.with_name('moved'))!r})"}[operation]
    code += f"\ntry:\n    {action}\nexcept PermissionError as error:\n    print(str(error))\nelse:\n    raise AssertionError('write was accepted')\n"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert "HOST_CONTROL_PROTECTED" in result.stdout
    assert target.read_text(encoding="utf-8") == "original"


def test_full_kernel_binding_omits_only_the_new_control_restriction(control_home):
    code = _kernel_write_guard_setup_code(control_home, protect_controls=False)
    assert "_box_guard_sys._box_agent_host_controls = []" in code
    assert control_home / "config" / "mcp.json" in host_control_paths()


@pytest.mark.skipif(sys.platform != "win32", reason="Requires native Windows case-insensitive path semantics")
@pytest.mark.parametrize("relative", [
    "settings.json", "config/cli-settings.json", "config/mcp.json", "host-control",
])
def test_windows_jupyter_audit_rejects_missing_control_case_alias(control_home, relative):
    target = control_home / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    alias = target.with_name(target.name.upper())
    assert not target.exists() and not alias.exists()
    code = _kernel_write_guard_setup_code(control_home.parent)
    action = (f"__import__('os').mkdir({str(alias)!r})" if relative == "host-control" else
              f"open({str(alias)!r}, 'w').write('must stay absent')")
    code += (
        f"\ntry:\n    {action}\n"
        "except PermissionError as error:\n"
        "    assert str(error).startswith('HOST_CONTROL_PROTECTED:'), str(error)\n"
        "    print(str(error))\n"
        "else:\n"
        "    raise AssertionError('missing control case alias was writable')\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert "HOST_CONTROL_PROTECTED" in result.stdout
    assert not target.exists() and not alias.exists()
