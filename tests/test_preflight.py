"""Full-suite entry points preserve coverage and stop on failed gates."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
TEST_SCRIPT = ROOT / "general_review/ci/test.sh"
PREFLIGHT = ROOT / "general_review/ci/preflight.sh"
TIMEOUT_TEST = "tests/test_mcp.py::test_connection_timeout_on_unreachable_server"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="Bash CI entry points run on Unix/WSL")


@pytest.fixture
def fake_uv(tmp_path, monkeypatch):
    if not shutil.which("bash"):
        pytest.skip("Bash is required for the CI entry points")
    calls = tmp_path / "calls.jsonl"
    executable = tmp_path / "uv"
    code = (
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "with Path(os.environ['PREFLIGHT_TEST_CALLS']).open('a') as f:\n"
        "    f.write(json.dumps({'args': args, 'workers': os.environ.get('PYTEST_XDIST_AUTO_NUM_WORKERS'), "
        "'pythonpath': os.environ.get('PYTHONPATH')}) + '\\n')\n"
        "if args[:2] == ['run', 'python'] and Path(args[2]).name == 'command_supervisor.py':\n"
        "    os.execv(sys.executable, [sys.executable, *args[2:]])\n"
        "sys.exit(23 if os.environ.get('PREFLIGHT_FAIL_COMMAND') in args else 0)\n"
    )
    executable.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c {shlex.quote(code)} \"$@\"\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("PREFLIGHT_TEST_CALLS", str(calls))
    monkeypatch.delenv("PREFLIGHT_FAIL_COMMAND", raising=False)
    monkeypatch.delenv("PYTEST_XDIST_AUTO_NUM_WORKERS", raising=False)
    return calls


def _gate_jobs(jobs, prefix):
    group = [job for name, job in jobs.items() if name == prefix or name.startswith(prefix + "-")]
    assert group, prefix
    return group


def test_ci_lists_each_platform_and_shard_as_an_independent_job():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    assert len({job.get("name", key) for key, job in jobs.items()}) == len(jobs)
    for job in jobs.values():
        assert "matrix" not in job.get("strategy", {})
    for prefix in ("test", "terminal", "code-search", "ppt-render"):
        group = _gate_jobs(jobs, prefix)
        assert all(job["steps"] == group[0]["steps"] for job in group)
        assert all("concurrency" not in job and not job.get("continue-on-error") for job in group)
        if prefix == "test":
            assert sorted((job["runs-on"], job["env"]["CI_PYTHON"], job["env"]["CI_SHARD"]) for job in group) == [
                ("ubuntu-latest", version, shard) for version in ("3.10", "3.12") for shard in ("1", "2")
            ]
        elif prefix == "terminal":
            assert sorted((job["runs-on"], job["env"]["CI_SHARD"]) for job in group) == [
                (runner, shard) for runner in ("ubuntu-latest", "windows-latest") for shard in ("1", "2")
            ]
        else:
            assert sorted(job["runs-on"] for job in group) == ["ubuntu-latest", "windows-2022"]


def _run(script, *args):
    return subprocess.run(["bash", str(script), *args], cwd=ROOT, capture_output=True, text=True, timeout=10)


@pytest.mark.parametrize("entry", ["local", "preflight", "github"])
def test_full_suite_entries_share_bounded_parallelism_and_original_coverage(fake_uv, entry):
    if entry == "github":
        jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
        checks = _gate_jobs(jobs, "test")
        commands = [step.get("run", "").strip() for step in checks[0]["steps"]]
        assert "uv python install ${{ env.CI_PYTHON }}" in commands
        assert [cmd for cmd in commands if "general_review/ci/test.sh" in cmd] == [
            'bash general_review/ci/test.sh --skip-pty "${{ env.CI_SHARD }}"'
        ]
        result = _run(TEST_SCRIPT, "--skip-pty")
        assert result.returncode == 0, result.stderr
        github_main, github_acp = [json.loads(line)["args"] for line in fake_uv.read_text().splitlines()]
        fake_uv.write_text("")
        result = _run(TEST_SCRIPT)
    else:
        result = _run(PREFLIGHT if entry == "preflight" else TEST_SCRIPT)
    assert result.returncode == 0, result.stderr
    calls = [json.loads(line)["args"] for line in fake_uv.read_text().splitlines()]
    pytest_call, acp_call = [args for args in calls if args[:2] == ["run", "pytest"]]
    assert acp_call == [
        "run", "pytest", "test_workspace/acp_eval/tests", "-q", "--tb=short",
        "-n", "auto", "--maxprocesses=2", "--dist=load", "--durations=20",
    ]
    assert pytest_call[:3] == ["run", "pytest", "tests/"]
    assert pytest_call[pytest_call.index("-n") + 1] == "auto"
    assert "--maxprocesses=4" in pytest_call
    assert "--dist=loadfile" in pytest_call
    assert "--durations=20" in pytest_call
    assert not {"-k", "-m", "--lf", "--last-failed"}.intersection(pytest_call)
    assert not any(arg.startswith("--ignore") for arg in pytest_call)
    assert pytest_call.count("--deselect") == 1
    assert pytest_call[pytest_call.index("--deselect") + 1] == TIMEOUT_TEST
    if entry == "github":
        assert github_main == pytest_call + [
            "--ignore=tests/test_cli_experience_process.py",
            "--ignore=tests/test_cli_reopen_state.py",
            "--ignore=tests/test_terminal_extensions_process.py",
            "--ignore=tests/test_terminal_startup_mcp.py",
        ]
        assert github_acp == acp_call
        for shard in sorted({int(job["env"]["CI_SHARD"]) for job in checks}):
            fake_uv.write_text("")
            result = _run(TEST_SCRIPT, "--skip-pty", str(shard))
            assert result.returncode == 0, result.stderr
            main, *offline = [json.loads(line)["args"] for line in fake_uv.read_text().splitlines()]
            assert main == [
                "run", "python", "-m", "pytest", "-p", "general_review.ci.pytest_shard",
                f"--ci-shard=main-{shard}", *github_main[2:],
            ]
            assert offline == ([acp_call] if shard == 2 else [])
    if entry == "preflight":
        assert calls[0] == ["sync", "--frozen", "--all-extras"]
        assert calls[1] == ["run", "python", "-m", "compileall", "-q", "box_agent"]
        assert calls[2] == pytest_call
        assert calls[3:] == [acp_call, ["build"]]
    else:
        assert calls == [pytest_call, acp_call]


@pytest.mark.parametrize("suite", ["main", "terminal"])
def test_ci_shards_cover_each_file_once_and_preserve_order(suite):
    from general_review.ci.pytest_shard import pytest_collection_modifyitems

    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    group = _gate_jobs(jobs, "test" if suite == "main" else "terminal")
    assert {job["env"]["CI_SHARD"] for job in group} == {"1", "2"}
    if suite == "terminal":
        upload = next(step for step in group[0]["steps"] if step.get("uses", "").startswith("actions/upload-artifact@"))
        assert "${{ env.CI_SHARD }}" in upload["with"]["name"]
    files = ("tests/test_cli_experience_process.py", "tests/test_cli_commands.py",
             "tests/new/test_example.py", "box_agent/skills/example/tests/test_example.py")
    original = [SimpleNamespace(nodeid=f"{path}::test_example[{i}]") for path in files for i in range(2)]
    parts = []
    for shard in (1, 2):
        items = original.copy()
        omitted = []
        config = SimpleNamespace(getoption=lambda name: f"{suite}-{shard}",
                                 hook=SimpleNamespace(pytest_deselected=lambda items: omitted.extend(items)))
        pytest_collection_modifyitems(config, items)
        assert items and omitted == [item for item in original if item not in items]
        assert items == [item for item in original if item not in omitted]
        parts.append(items)
    for path in files:
        owners = [part for part in parts if any(item.nodeid.startswith(path + "::") for item in part)]
        assert len(owners) == 1
        assert all(item in owners[0] for item in original if item.nodeid.startswith(path + "::"))
    if suite == "terminal":
        assert parts[0] == original[:2]


def test_native_suite_skips_tests_only_with_explicit_flag(fake_uv):
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    commands = [step.get("run", "").strip() for step in jobs["native-suite"]["steps"]]
    assert [cmd for cmd in commands if "general_review/ci/preflight.sh" in cmd] == [
        "bash general_review/ci/preflight.sh --skip-tests"
    ]
    result = _run(PREFLIGHT, "--skip-tests")
    assert result.returncode == 0, result.stderr
    assert [json.loads(line)["args"] for line in fake_uv.read_text().splitlines()] == [
        ["sync", "--frozen", "--all-extras"],
        ["run", "python", "-m", "compileall", "-q", "box_agent"],
        ["build"],
    ]
    result = subprocess.run(["bash", "-x", str(PREFLIGHT)], cwd=ROOT, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert "+ bash general_review/ci/test.sh" in result.stderr.splitlines()


@pytest.mark.parametrize("event,message,requested,baseline", [
    ("push", "ordinary change", False, False),
    ("push", "baseline change [windows-baseline]", False, True),
    ("workflow_dispatch", "", False, False),
    ("workflow_dispatch", "", True, True),
    ("pull_request", "[windows-baseline]", True, False),
], ids=["ordinary-push", "marked-push", "ordinary-dispatch", "full-dispatch", "pull-request"])
def test_windows_baseline_is_additional_to_normal_ci(event, message, requested, baseline):
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    context = {
        "github": SimpleNamespace(workflow="ci", ref="refs/heads/main", sha="a" * 40,
                                  event_name=event, event=SimpleNamespace(
                                      head_commit=SimpleNamespace(message=message))),
        "inputs": SimpleNamespace(windows_baseline=requested,
                                  baseline_ref="b" * 40 if event == "workflow_dispatch" else ""),
        "contains": lambda value, text: text.casefold() in value.casefold(),
    }

    def evaluate(expression):
        expression = expression.strip().removeprefix("${{").removesuffix("}}").strip()
        return eval(expression.replace("&&", " and ").replace("||", " or "),
                    {"__builtins__": {}}, context)

    unconditional = [jobs["changes"], *_gate_jobs(jobs, "test")]
    for job in unconditional:
        assert "if" not in job
        assert "needs" not in job
    assert bool(evaluate(jobs["windows-baseline"]["if"])) is baseline
    group = re.sub(r"\$\{\{(.*?)\}\}", lambda match: str(evaluate(match[1])),
                   workflow["concurrency"]["group"])
    assert group == "ci-refs/heads/main-" + ("windows-baseline" if baseline else "normal")
    assert workflow["concurrency"]["cancel-in-progress"] is True
    for name, scope in {"terminal": "terminal", "native-suite": "terminal",
                        "windows-acp": "windows_acp", "code-search": "code_search",
                        "ppt-render": "ppt_platform", "ppt-design-windows": "ppt_design"}.items():
        for job in _gate_jobs(jobs, name):
            assert job["needs"] == "changes"
            assert job["if"] == f"needs.changes.outputs.{scope} == 'true'"
    checkouts = [step for step in jobs["windows-baseline"]["steps"]
                 if step.get("uses", "").startswith("actions/checkout@")]
    expected_ref = "b" * 40 if event == "workflow_dispatch" else "a" * 40
    assert [evaluate(step["with"]["ref"]) for step in checkouts] == ["a" * 40, expected_ref]
    context["inputs"].baseline_ref = ""
    assert [evaluate(step["with"]["ref"]) for step in checkouts] == ["a" * 40, "a" * 40]
    assert "baseline_ref" not in json.dumps({name: job for name, job in jobs.items()
                                            if name != "windows-baseline"})
    for job in unconditional:
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                assert "ref" not in step.get("with", {})


@pytest.mark.parametrize("outcome,upload", [("failure", True), ("cancelled", True), ("success", False), ("skipped", False)])
def test_windows_supervision_keeps_original_commands_limits_and_failed_artifacts(outcome, upload):
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    full, terminal = jobs["windows-baseline"], jobs["terminal-windows-1"]
    assert (full["timeout-minutes"], terminal["timeout-minutes"]) == (60, 30)
    baseline = next(step for step in full["steps"] if step.get("id") == "baseline")
    terminal_test = next(step for step in terminal["steps"] if step.get("id") == "terminal_tests")
    assert baseline["run"].split("\nfi\n", 1)[1] == (
        'set -o pipefail\n'
        'bash -x general_review/ci/test.sh 2>&1 | tee "$RUNNER_TEMP/windows-baseline-suite.log"\n')
    for step, seconds, name in ((baseline, "3300", "baseline"), (terminal_test, "1500", "terminal")):
        assert f"--timeout-seconds {seconds}" in step["run"]
        assert f'--log-file "$RUNNER_TEMP/windows-{name}-command.log"' in step["run"]
        assert '"$BASH" --noprofile --norc -e -o pipefail "$0" --box-agent-ci-supervised' in step["run"]
        assert "export " not in step["run"]
    assert terminal_test["run"].startswith('if [[ "$RUNNER_OS" == "Windows" && ')
    stage = next(step for step in terminal["steps"] if step.get("name") == "Stage independent command supervisor")
    assert stage["if"] == "runner.os == 'Windows'"
    assert stage["env"]["SUPERVISOR_SHA"] == "${{ github.sha }}"
    baseline_upload = next(step for step in full["steps"] if step.get("uses", "").startswith("actions/upload-artifact@"))
    terminal_upload = next(step for step in terminal["steps"] if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert baseline_upload["if"] == (
        "${{ always() && (steps.baseline.outcome == 'failure' || steps.baseline.outcome == 'cancelled') }}")
    assert terminal_upload["if"] == (
        "${{ always() && runner.os == 'Windows' && "
        "(steps.terminal_tests.outcome == 'failure' || steps.terminal_tests.outcome == 'cancelled') }}")
    context = {"always": lambda: True, "runner": SimpleNamespace(os="Windows"),
               "steps": SimpleNamespace(baseline=SimpleNamespace(outcome=outcome),
                                        terminal_tests=SimpleNamespace(outcome=outcome))}

    def artifact_runs(step):
        expression = step["if"].removeprefix("${{").removesuffix("}}").strip()
        return bool(eval(expression.replace("&&", " and ").replace("||", " or "),
                         {"__builtins__": {}}, context))

    assert artifact_runs(baseline_upload) is upload
    assert artifact_runs(terminal_upload) is upload
    context["runner"].os = "Linux"
    assert not artifact_runs(terminal_upload)
    assert baseline_upload["with"]["path"].splitlines() == [
        "${{ runner.temp }}/windows-baseline-command.log",
        "${{ runner.temp }}/windows-baseline-suite.log"]
    assert terminal_upload["with"]["path"] == "${{ runner.temp }}/windows-terminal-command.log"
    acp = next(step for step in full["steps"] if "ACP offline" in step.get("name", ""))
    assert full["steps"].index(baseline) < full["steps"].index(baseline_upload) < full["steps"].index(acp)
    for step in (baseline, terminal_test, baseline_upload, terminal_upload):
        assert "continue-on-error" not in step
    for name, job in jobs.items():
        if name != "windows-baseline" and not name.startswith("terminal-"):
            assert "command_supervisor" not in json.dumps(job)


@pytest.mark.parametrize("runner_os", ["Windows", "Linux"])
@pytest.mark.parametrize("fails", [False, True], ids=["pass", "fail"])
def test_windows_terminal_supervision_preserves_original_result_and_does_not_recurse(
    tmp_path, fake_uv, monkeypatch, runner_os, fails,
):
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    platform = {"Linux": "ubuntu", "Windows": "windows"}[runner_os]
    terminal = jobs[f"terminal-{platform}-2"]
    test_step = next(step for step in terminal["steps"] if step.get("id") == "terminal_tests")
    runner_temp = tmp_path / "runner 中文 temp"
    runner_temp.mkdir()
    environment = tmp_path / "github-env"
    script = tmp_path / "GHA 中文 step.sh"
    monkeypatch.setenv("RUNNER_OS", runner_os)
    monkeypatch.setenv("RUNNER_TEMP", str(runner_temp))
    monkeypatch.setenv("GITHUB_ENV", str(environment))
    monkeypatch.setenv("SUPERVISOR_SHA", "a" * 40)
    if fails:
        monkeypatch.setenv("PREFLIGHT_FAIL_COMMAND", "pytest")

    def run_step(step):
        script.write_bytes(step["run"].replace("${{ env.CI_SHARD }}", terminal["env"]["CI_SHARD"]).encode("utf-8"))
        return subprocess.run(["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", str(script)],
                              cwd=ROOT, capture_output=True, text=True, timeout=15)

    if runner_os == "Windows":
        stage = next(step for step in terminal["steps"] if step.get("name") == "Stage independent command supervisor")
        staged = run_step(stage)
        assert staged.returncode == 0, staged.stderr
        assert "Supervisor commit: " + "a" * 40 in staged.stdout
        for line in environment.read_text(encoding="utf-8").splitlines():
            key, value = line.split("=", 1)
            monkeypatch.setenv(key, value)
        directory = runner_temp / "box-agent-ci-supervisor"
        for source, target in (("general_review/ci/command_supervisor.py", "command_supervisor.py"),
                               ("box_agent/tools/bash_windows_job.py", "bash_windows_job.py")):
            assert (directory / target).read_bytes() == (ROOT / source).read_bytes()
    result = run_step(test_step)
    assert result.returncode == (23 if fails else 0), result.stdout + result.stderr
    calls = [json.loads(line)["args"] for line in fake_uv.read_text().splitlines()]
    assert len(calls) == (2 if runner_os == "Windows" else 1)
    pytest_call = next(args for args in calls if "pytest" in args)
    assert pytest_call[:10] == [
        "run", "--frozen", "python", "-m", "pytest", "-q", "--tb=short", "--durations=20",
        "-p", "general_review.ci.pytest_shard",
    ]
    assert pytest_call[10] == "--ci-shard=terminal-2"
    assert "tests/test_ci_command_supervisor.py" in pytest_call
    assert "--box-agent-ci-supervised" not in pytest_call
    capture = runner_temp / "windows-terminal-command.log"
    assert capture.exists() is (runner_os == "Windows")
    if runner_os == "Windows":
        assert calls[0][-1] == "--box-agent-ci-supervised"
        assert calls[0][calls[0].index("--timeout-seconds") + 1] == "1500"


@pytest.mark.parametrize("path", ["tests/test_settings_store.py", "tests/test_settings_cli_process.py"])
def test_settings_tests_trigger_and_run_in_the_terminal_gate(path):
    from general_review.ci.changed_scopes import SCOPES, matches

    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    terminals = _gate_jobs(jobs, "terminal")
    assert all(job["if"] == "needs.changes.outputs.terminal == 'true'" for job in terminals)
    assert {job["runs-on"] for job in terminals} == {"ubuntu-latest", "windows-latest"}
    terminal = terminals[0]
    assert any(matches(pattern, path) for pattern in SCOPES["terminal"])
    command = next(step["run"] for step in terminal["steps"] if step.get("name") == "Verify terminal and native compatibility")
    arguments = shlex.split(command.split("\nfi\n", 1)[1].replace("\\\n", ""))
    arguments = arguments[arguments.index("pytest") + 1:]
    selected = {candidate.relative_to(ROOT).as_posix()
                for argument in arguments if argument.startswith("tests/")
                for candidate in ROOT.glob(argument)}
    assert path in selected
    assert not any(argument in {"-k", "-m", "--deselect"} or argument.startswith("--ignore")
                   for argument in arguments)


@pytest.mark.parametrize(("source_path", "test_path"), [
    ("box_agent/tools/bash_tool.py", "tests/test_terminal_shell_encoding.py"),
    ("box_agent/terminal_utilities.py", "tests/test_terminal_utilities.py"),
    ("box_agent/tools/bash_windows_job.py", "tests/test_terminal_utilities.py"),
])
def test_windows_console_gate_collects_terminal_platform_modules(source_path, test_path):
    from general_review.ci.changed_scopes import SCOPES, matches

    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    console = jobs["windows-acp"]
    command = next(step["run"] for step in console["steps"]
                   if step.get("name") == "Verify console interrupts, tool failure and host shutdown")
    arguments = shlex.split(command)
    assert test_path in arguments
    assert not any(argument in {"-k", "-m", "--deselect"} or argument.startswith("--ignore")
                   for argument in arguments)
    for path in (source_path, test_path):
        assert any(matches(pattern, path) for pattern in SCOPES["windows_acp"])
    test_settings_tests_trigger_and_run_in_the_terminal_gate(test_path)


def test_windows_console_gate_collects_gate_fix_regressions_once():
    from general_review.ci.changed_scopes import SCOPES, matches

    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    console = jobs["windows-acp"]
    assert console["name"] == "console-and-pipes"
    assert console["runs-on"] == "windows-2022"
    assert console["timeout-minutes"] == 15
    command = next(step["run"] for step in console["steps"]
                   if step.get("name") == "Verify console interrupts, tool failure and host shutdown")
    arguments = shlex.split(command)
    for node in (
        "tests/test_safety.py::test_scope_joined_operand_preserves_secondary_language_and_option_checks",
        "tests/test_project_mcp.py::test_approval_cleanup_preserves_all_diagnostic_links_and_owners",
        "tests/test_context_input.py::test_skill_read_budget_uses_final_project_instruction_view",
        "tests/test_acp_request_state.py::test_serialized_permission_rpc_releases_cancelled_owner_before_next_call",
        "tests/test_delegated_budget.py::test_entered_failed_or_cancelled_execution_keeps_charge",
        "tests/test_managed_soffice_permissions.py::test_soffice_environment_variable_does_not_authorize_runtime_writes",
        "tests/test_managed_soffice_permissions.py::test_soffice_input_from_host_environment_preserves_scope",
        "tests/test_file_checkpoints.py",
        "tests/test_file_checkpoints_recovery.py",
        "tests/test_checkpoint_session.py",
        "tests/test_resource_shedding.py",
        "tests/test_mcp_input_resources.py",
        "tests/test_checkpoint_session_restore.py",
    ):
        assert arguments.count(node) == 1
    for path in {argument.split("::", 1)[0] for argument in arguments if argument.startswith("tests/")}:
        assert any(matches(pattern, path) for pattern in SCOPES["windows_acp"]), path


@pytest.mark.parametrize(("path", "expected"), [
    ("box_agent/command_hooks.py", True),
    ("box_agent/cli_settings.py", True),
    ("box_agent/cli_commands.py", True),
    ("box_agent/cli.py", True),
    ("box_agent/agent_profiles.py", True),
    ("box_agent/permission_rules.py", True),
    ("box_agent/project_approvals.py", True),
    ("tests/test_command_hooks.py", True),
    ("tests/test_project_services.py", True),
    ("tests/test_cli_settings.py", True),
    ("tests/test_cli_commands.py", True),
    ("tests/test_settings_cli_process.py", True),
    ("tests/test_cli_experience_process.py", True),
    ("tests/test_permission_rules_runtime.py", True),
    ("box_agent/project_mcp.py", True),
    ("box_agent/tools/delegated_budget.py", True),
    ("tests/test_safety.py", True),
    ("tests/test_project_mcp.py", True),
    ("tests/test_context_input.py", True),
    ("tests/test_acp_request_state.py", True),
    ("tests/test_delegated_budget.py", True),
    ("tests/test_managed_soffice_permissions.py", True),
    ("box_agent/file_checkpoints.py", True),
    ("box_agent/session_control.py", True),
    ("tests/test_file_checkpoints.py", True),
    ("tests/test_file_checkpoints_recovery.py", True),
    ("tests/test_checkpoint_session.py", True),
    ("tests/test_resource_shedding.py", True),
    ("box_agent/mcp_input_resources.py", True),
    ("tests/test_mcp_input_resources.py", True),
    ("box_agent/kernel/context_engine.py", True),
    ("box_agent/agent_session.py", True),
    ("box_agent/session_history.py", True),
    ("tests/test_checkpoint_session_restore.py", True),
    ("docs/settings.md", False),
    ("docs/command-hooks.md", False),
    ("README.md", False),
])
def test_windows_console_gate_scopes_each_changed_path(path, expected, monkeypatch, capsys):
    from general_review.ci import changed_scopes

    monkeypatch.setattr(sys, "argv", ["changed_scopes.py", "push", "a" * 40, "b" * 40, ""])
    monkeypatch.setattr(changed_scopes.subprocess, "check_output", lambda command, **kwargs: path + "\n")
    changed_scopes.main()
    outputs = dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())
    assert outputs["windows_acp"] == str(expected).lower()


@pytest.mark.parametrize("path", [
    "tests/test_permission_rules_runtime.py", "tests/test_permission_rules_execution.py",
    "tests/test_tool_rules.py", "tests/test_control_paths.py", "tests/test_command_hooks.py",
    "tests/test_command_hook_gates.py", "tests/test_project_instructions.py",
    "tests/test_project_instruction_edits.py", "tests/test_project_services.py", "tests/test_project_services_process.py",
    "tests/test_custom_commands.py", "tests/test_invocation_capabilities.py", "tests/test_invocation_model_policy.py",
    "tests/test_agent_types.py", "tests/test_sub_agent_types.py", "tests/test_mcp_input_resources.py",
    "tests/test_command_entrypoints.py", "tests/test_custom_command_process.py",
    "tests/test_project_mcp.py", "tests/test_project_mcp_process.py", "tests/test_project_mcp_owned_resources.py",
    "tests/test_mcp_configuration.py",
    "tests/test_file_checkpoints.py", "tests/test_file_checkpoints_recovery.py",
    "tests/test_checkpoint_session.py", "tests/test_checkpoint_process.py",
    "tests/test_checkpoint_session_restore.py",
    "tests/test_file_change_receipts.py", "tests/test_resource_shedding.py", "tests/test_bash_output_polling.py",
    "tests/test_memory_promotion_consistency.py", "tests/test_acp_memory_proposal.py",
    "tests/test_mcp_app_followup.py", "tests/test_acp_mcp_app_followup.py",
    "tests/test_ci_command_supervisor.py",
])
def test_project_configuration_tests_run_in_terminal_gate(path):
    test_settings_tests_trigger_and_run_in_the_terminal_gate(path)


@pytest.mark.parametrize("failed_gate,count", [
    ("sync", 1), ("compileall", 2), ("pytest", 3),
    ("test_workspace/acp_eval/tests", 4),
])
def test_preflight_stops_before_later_gates_when_a_command_fails(fake_uv, monkeypatch, failed_gate, count):
    monkeypatch.setenv("PREFLIGHT_FAIL_COMMAND", failed_gate)
    result = _run(PREFLIGHT)
    assert result.returncode == 23
    calls = [json.loads(line)["args"] for line in fake_uv.read_text().splitlines()]
    assert len(calls) == count
    assert failed_gate in calls[-1]


def test_full_suite_preserves_standard_serial_worker_override(fake_uv, monkeypatch):
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "0")
    result = _run(TEST_SCRIPT)
    assert result.returncode == 0, result.stderr
    calls = [json.loads(line) for line in fake_uv.read_text().splitlines()]
    assert len(calls) == 2
    assert all(call["workers"] == "0" for call in calls)


def test_context_cache_gate_keeps_focused_selection_then_parallel_offline_tests(fake_uv):
    result = _run(TEST_SCRIPT, "--context-cache-only")
    assert result.returncode == 0, result.stderr
    focused, offline = [json.loads(line)["args"] for line in fake_uv.read_text().splitlines()]
    assert {arg for arg in focused if arg.startswith("tests/")} == {
        "tests/test_context_cache_eval.py",
        "tests/test_table_quality_eval.py",
        "tests/test_table_execution_gate.py",
        "tests/test_skill_recovery_gate.py",
        "tests/test_compaction_budget_convergence.py",
        "tests/test_stable_request_prefix.py",
        "tests/test_stable_tool_exposure.py",
        "tests/test_skill_append_only_context.py",
        "tests/test_compaction_resource_retention.py",
        "tests/test_openai_cache_usage.py",
        "tests/test_stable_acp_protocol.py",
        "tests/test_tool_call_routing.py",
        "tests/test_tool_interface_sessions.py",
        "tests/test_stable_session_adapters.py",
    }
    assert "-n" not in focused
    assert offline[:3] == ["run", "pytest", "test_workspace/acp_eval/tests"]
    assert "--maxprocesses=2" in offline
    assert "--dist=load" in offline
    assert "--deselect" not in offline


def test_offline_tests_preserve_existing_pythonpath_without_changing_main_tests(fake_uv, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/fixture/existing")
    result = _run(TEST_SCRIPT)
    assert result.returncode == 0, result.stderr
    main, offline = [json.loads(line) for line in fake_uv.read_text().splitlines()]
    assert main["pythonpath"] == "/fixture/existing"
    assert offline["pythonpath"] == "test_workspace/acp_eval/src" + os.pathsep + "/fixture/existing"
