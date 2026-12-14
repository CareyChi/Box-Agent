"""仅测试路径分析与拒绝结果，不启动子进程，不访问真实控制目录。"""

from pathlib import Path

import pytest

from box_agent.tools import bash_tool, control_paths, safety
from box_agent.tools.permissions import extract_absolute_paths, extract_relative_shell_paths
from box_agent.tools.shell_inspection import UNRESOLVED_DIRECTORY, inspect_shell_command


@pytest.mark.parametrize("verb", (
    "copy copy-item cpi move move-item mi ren rni rename-item del erase rd ri remove-item "
    "rm rmdir ni new-item ac add-content clc clear-content sc set-content md xcopy replace"
).split())
def test_windows_command_name_controls_operand_role(tmp_path, verb):
    roles = extract_relative_shell_paths(
        f"{verb.upper()} ./sample.txt", tmp_path, environment={}, posix=False,
    )
    assert roles[str(tmp_path / "sample.txt")] is True


@pytest.mark.parametrize("posix", [False, True])
def test_search_text_is_not_an_executable(tmp_path, monkeypatch, posix):
    monkeypatch.setattr(control_paths, "host_control_paths", lambda: (tmp_path / "sample.txt",))
    command = 'grep -n "mkdir" ./sample.txt'
    assert extract_relative_shell_paths(command, tmp_path, posix=posix) == {str(tmp_path / "sample.txt"): False}
    assert control_paths.command_control_write_error(command, tmp_path, posix=posix) is None
    assert safety.builtin_skill_command_write_error(command, tmp_path, tmp_path, posix=posix) is None


@pytest.mark.parametrize("var", ["$env:sample_dir", "%Sample_Dir%"])
@pytest.mark.parametrize("suffix", ["/file.txt", r"\file.txt"])
def test_windows_env_paths_are_single_operands(tmp_path, var, suffix):
    root = str(tmp_path / "demo folder")
    args = {"environment": {"SAMPLE_DIR": root}, "posix": False}
    command = f'type "{var}{suffix}"'
    assert extract_absolute_paths(command, **args) == [root + suffix]
    assert extract_relative_shell_paths(command, tmp_path, **args) == {root + suffix: False}


@pytest.mark.parametrize("verb", ["cd", "pushd"])
@pytest.mark.parametrize("var", ["%SAMPLE_DIR%", "$env:sample_dir"])
def test_directory_changes_use_the_supplied_environment(tmp_path, verb, var):
    command = f'{verb} "{var}"; pwd'
    known = inspect_shell_command(command, environment={"SAMPLE_DIR": str(tmp_path)}, posix=False)
    assert known.invocations[-1].directory_changes == (str(tmp_path),)
    unknown = inspect_shell_command(command, environment={}, posix=False)
    assert unknown.invocations[-1].directory_changes == (UNRESOLVED_DIRECTORY,)


@pytest.mark.parametrize("posix", [True, False])
def test_all_cmd_read_payloads_are_scanned(tmp_path, posix):
    command = 'echo ready; cmd /c "type ./one.txt"; cmd.exe /d /c "type ./two.txt"'
    roles = extract_relative_shell_paths(command, tmp_path, environment={}, posix=posix)
    assert roles == {str(tmp_path / name): False for name in ("one.txt", "two.txt")}


def test_unknown_home_and_path_failures_are_rejections(tmp_path, monkeypatch):
    def unresolved(*args, **kwargs):
        raise RuntimeError("unresolved")

    monkeypatch.setattr(Path, "expanduser", unresolved)
    assert control_paths.control_write_error(tmp_path / "sample.txt").startswith("Access denied:")
    monkeypatch.setattr(Path, "resolve", unresolved)
    assert safety.builtin_skill_command_write_error("pwd", tmp_path, posix=True).startswith("Access denied:")


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [OSError, RuntimeError, ValueError])
async def test_path_errors_deny_before_launch(tmp_path, monkeypatch, error):
    tool = bash_tool.BashTool(workspace_dir=str(tmp_path))

    def fail_resolution(*args, **kwargs):
        raise error("unresolved")

    monkeypatch.setattr(bash_tool, "builtin_skill_command_write_error", fail_resolution)
    monkeypatch.setattr(tool, "_create_subprocess", lambda *args, **kwargs: pytest.fail("unexpected launch"))
    outcome = await tool.execute("pwd")
    assert not outcome.success and outcome._invocation_rejected
    assert outcome.error.startswith("Access denied:")


def test_unresolved_cwd_rejects_relative_output(tmp_path, monkeypatch):
    from dataclasses import replace

    inspected = inspect_shell_command("echo sample > note.txt", posix=False)
    redirect = replace(inspected.redirections[0], directory_changes=(UNRESOLVED_DIRECTORY,))
    monkeypatch.setattr(safety, "inspect_shell_command", lambda *a, **kw: replace(inspected, redirections=(redirect,)))
    result = safety.builtin_skill_command_write_error("pwd", tmp_path, posix=False)
    assert "uncertain directory" in result


def test_windows_redirect_environment_snapshot(tmp_path):
    from box_agent.tools.shell_inspection import ShellRedirection

    target = ShellRedirection(
        ">", r"%sample_dir%\note.txt", windows=True, known_variables=(("SAMPLE_DIR", str(tmp_path)),),
    )
    assert target.expand_target() == str(tmp_path) + r"\note.txt"
    assert target.target_glob_pattern() == target.expand_target()


def test_windows_tilde_prefers_profile_but_posix_prefers_home(tmp_path):
    env = {"HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "profile")}
    for posix, key in [(True, "HOME"), (False, "USERPROFILE")]:
        args = {"environment": env, "posix": posix}
        expected = env[key] + "/sample.txt"
        assert extract_absolute_paths("cat ~/sample.txt", **args) == [expected]
        assert extract_relative_shell_paths("cat ~/sample.txt", tmp_path, **args) == {expected: False}
