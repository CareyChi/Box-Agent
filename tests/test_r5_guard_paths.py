"""仅检查合成命令的路径分类，不启动 shell。"""

from pathlib import Path
import sys

import pytest

from box_agent.tools import safety
from box_agent.tools.control_paths import command_control_write_error
from box_agent.tools.permissions import (
    expand_inline_shell_path_variables,
    extract_absolute_paths,
    extract_relative_shell_paths,
)


@pytest.mark.parametrize(("posix", "operation"), [
    (True, "mkdir -p"), (True, "ln source"), (True, "truncate -s 1"),
    (True, "chmod 600"), (True, "chown example"), (True, "rmdir"),
    (True, "unlink"), (True, "tar -cf"), (True, "tar -czf"),
    (True, "tar --create -f"), (False, "Export-Csv -Path"),
    (False, "Start-Transcript -Path"),
])
@pytest.mark.parametrize("following", ["", "; echo done"])
def test_mutator_classifies_single_and_compound_operands(tmp_path, posix, operation, following):
    home = str(tmp_path / "fixture home")
    roles = extract_relative_shell_paths(
        f'{operation} "$HOME/example"{following}', tmp_path, environment={"HOME": home}, posix=posix,
    )
    assert roles[home + "/example"] is True


@pytest.mark.parametrize(("posix", "reader", "copy"), [
    (True, "cat", "cp a b"),
    (False, "Get-Content", "Copy-Item a b"),
])
@pytest.mark.parametrize("prefix", ["~", "$HOME"])
@pytest.mark.parametrize("suffix", [
    "fixture/host-control/note", "fixture/settings.json", "fixture/config/mcp.json",
    "fixture/config/cli-settings.json", "skills/example.txt",
])
def test_protected_alias_uses_command_role_only_under_protected_root(
    tmp_path, monkeypatch, posix, reader, copy, prefix, suffix,
):
    home = tmp_path / "fixture home"
    skills = home / "skills"
    monkeypatch.setenv("BOX_AGENT_HOME", str(home / "fixture"))
    args = {"posix": posix, "environment": {"HOME": str(home)}}
    target = str(home) + "/" + suffix
    ordinary = str(home) + "/example.txt"
    read = f"{reader} {prefix}/{suffix} {prefix}/example.txt"
    mixed = f"{copy}; {read}"
    assert extract_relative_shell_paths(read, tmp_path, skills_root=skills, **args)[target] is False
    roles = extract_relative_shell_paths(mixed, tmp_path, skills_root=skills, **args)
    assert roles[target] is True
    assert roles[ordinary] is False
    if suffix.startswith("skills/"):
        assert safety.builtin_skill_command_write_error(mixed, tmp_path, skills, **args).startswith(
            "BUILTIN_SKILL_READ_ONLY",
        )
    else:
        assert command_control_write_error(mixed, tmp_path, **args).startswith("HOST_CONTROL_PROTECTED")


@pytest.mark.parametrize("value", [r"~\report.txt", r'"~\report.txt"'])
def test_backslash_tilde_is_dialect_specific(tmp_path, value):
    home = str(tmp_path / "fixture")
    env = {"HOME": home}
    command = f"cat {value}"
    assert extract_absolute_paths(command, posix=True, environment=env) == []
    assert not extract_relative_shell_paths(command, tmp_path, posix=True, environment=env)
    target = home + r"\report.txt"
    assert extract_absolute_paths(command, posix=False, environment=env) == [target]
    assert extract_relative_shell_paths(command, tmp_path, posix=False, environment=env) == {target: False}
    assignment = f"ITEM={value}; cat $ITEM"
    assert expand_inline_shell_path_variables(assignment, posix=True, environment=env) == assignment
    assert expand_inline_shell_path_variables(assignment, posix=False, environment=env).endswith(target)


@pytest.mark.parametrize(("assignment", "variable"), [
    ("$null = ", ""), ("", "$HOME"), ("$null=", "$HOME"), ("$null = ", "${HOME}"),
])
def test_powershell_static_write_with_home_and_assignment(tmp_path, assignment, variable):
    home = str(tmp_path / "fixture")
    target = home + "/example file.txt"
    argument = (variable or home) + "/example file.txt"
    text = f'{assignment}[IO.File]::WriteAllText("{argument}", "example")'
    roles = extract_relative_shell_paths(text, tmp_path, posix=False, environment={"HOME": home})
    assert roles[target] is True


@pytest.mark.parametrize(("command", "suffix", "writing"), [
    (r"type %USERPROFILE%\report.txt", r"\report.txt", False),
    (r'cmd /c "type %userprofile%\report.txt"', r"\report.txt", False),
    (r'cmd.exe /d /s /c "echo sample > %USERPROFILE%\report.txt"', r"\report.txt", True),
    (r'cmd /c "echo sample > "%USERPROFILE%\example file.txt""', r"\example file.txt", True),
    (r'cmd /c "echo sample > D:\fixtures\report.txt"', "", True),
])
def test_cmd_profile_and_payload_use_real_operand_only(tmp_path, command, suffix, writing):
    profile = str(tmp_path / "fixture profile")
    args = {"environment": {"HOME": str(tmp_path), "USERPROFILE": profile}, "posix": False}
    expected = profile + suffix if suffix else r"D:\fixtures\report.txt"
    assert extract_absolute_paths(command, **args) == [expected]
    assert extract_relative_shell_paths(command, tmp_path, **args) == {expected: writing}


@pytest.mark.parametrize("host", ["linux", "darwin"])
def test_recursive_directory_copy_inspects_children_independently_of_host(tmp_path, monkeypatch, host):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "example.txt").touch()
    (tmp_path / "dst").mkdir()
    checked = set()

    def record(path, root, *, include_ancestors=False):
        checked.add(Path(path))

    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", host)
        assert safety.builtin_skill_command_write_error(
            "cp -R src/ dst", tmp_path, posix=True, _path_guard=record,
        ) is None
    assert tmp_path / "dst" / "example.txt" in checked
