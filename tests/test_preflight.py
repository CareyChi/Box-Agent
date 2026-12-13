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
    # Exercise the Darwin-only gate explicitly, independently of the test host.
    uname = tmp_path / "uname"
    uname.write_text('#!/bin/sh\necho "${PREFLIGHT_TEST_OS:-Linux}"\n')
    uname.chmod(0o755)
    calls = tmp_path / "calls.jsonl"
    executable = tmp_path / "uv"
    code = (
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "with Path(os.environ['PREFLIGHT_TEST_CALLS']).open('a') as f:\n"
        "    f.write(json.dumps({'args': args, 'workers': os.environ.get('PYTEST_XDIST_AUTO_NUM_WORKERS'), "
        "'repl_node': os.environ.get('BOX_AGENT_TEST_REPL_NODE'), "
        "'pythonpath': os.environ.get('PYTHONPATH')}) + '\\n')\n"
        "if 'general_review.ci.prepare_repl_node' in args: print('/fixture/managed node/bin/node')\n"
        "sys.exit(23 if os.environ.get('PREFLIGHT_FAIL_COMMAND') in args else 0)\n"
    )
    executable.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c {shlex.quote(code)} \"$@\"\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("PREFLIGHT_TEST_CALLS", str(calls))
    monkeypatch.delenv("PREFLIGHT_TEST_OS", raising=False)
    monkeypatch.delenv("PREFLIGHT_FAIL_COMMAND", raising=False)
    monkeypatch.delenv("PYTEST_XDIST_AUTO_NUM_WORKERS", raising=False)
    return calls


def _run(script, *args):
    return subprocess.run(["bash", str(script), *args], cwd=ROOT, capture_output=True, text=True, timeout=10)


@pytest.mark.parametrize("entry", ["local", "preflight", "github"])
def test_full_suite_entries_share_bounded_parallelism_and_original_coverage(fake_uv, entry):
    if entry == "github":
        jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
        commands = [step.get("run", "").strip() for step in jobs["test"]["steps"]]
        assert [cmd for cmd in commands if "general_review/ci/test.sh" in cmd] == [
            "bash general_review/ci/test.sh --skip-pty"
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
    if entry == "preflight":
        assert calls[0] == ["sync", "--frozen", "--all-extras"]
        assert calls[1] == ["run", "python", "-m", "compileall", "-q", "box_agent"]
        assert calls[2] == pytest_call
        assert calls[3:] == [acp_call, ["build"]]
    else:
        assert calls == [pytest_call, acp_call]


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

    for name in ("changes", "test"):
        assert "if" not in jobs[name]
        assert "needs" not in jobs[name]
    assert jobs["test"]["strategy"]["matrix"]["python-version"] == ["3.10", "3.12"]
    assert bool(evaluate(jobs["windows-baseline"]["if"])) is baseline
    group = re.sub(r"\$\{\{(.*?)\}\}", lambda match: str(evaluate(match[1])),
                   workflow["concurrency"]["group"])
    assert group == "ci-refs/heads/main-" + ("windows-baseline" if baseline else "normal")
    assert workflow["concurrency"]["cancel-in-progress"] is True
    for name, scope in {"terminal": "terminal", "native-suite": "terminal",
                        "windows-acp": "windows_acp", "code-search": "code_search",
                        "ppt-render": "ppt_platform", "ppt-design-windows": "ppt_design"}.items():
        assert jobs[name]["needs"] == "changes"
        assert jobs[name]["if"] == f"needs.changes.outputs.{scope} == 'true'"
    checkouts = [step for step in jobs["windows-baseline"]["steps"]
                 if step.get("uses", "").startswith("actions/checkout@")]
    expected_ref = "b" * 40 if event == "workflow_dispatch" else "a" * 40
    assert [evaluate(step["with"]["ref"]) for step in checkouts] == ["a" * 40, expected_ref]
    context["inputs"].baseline_ref = ""
    assert [evaluate(step["with"]["ref"]) for step in checkouts] == ["a" * 40, "a" * 40]
    assert "baseline_ref" not in json.dumps({name: job for name, job in jobs.items()
                                            if name != "windows-baseline"})
    for name in ("changes", "test"):
        for step in jobs[name]["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                assert "ref" not in step.get("with", {})


@pytest.mark.parametrize("path", ["tests/test_settings_store.py", "tests/test_settings_cli_process.py"])
def test_settings_tests_trigger_and_run_in_the_three_platform_terminal_gate(path):
    from general_review.ci.changed_scopes import SCOPES, matches

    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    terminal = jobs["terminal"]
    assert terminal["if"] == "needs.changes.outputs.terminal == 'true'"
    assert set(terminal["strategy"]["matrix"]["os"]) == {"ubuntu-latest", "windows-latest", "macos-latest"}
    assert any(matches(pattern, path) for pattern in SCOPES["terminal"])
    command = next(step["run"] for step in terminal["steps"] if step.get("name") == "Verify terminal and native compatibility")
    arguments = shlex.split(command)
    selected = {candidate.relative_to(ROOT).as_posix()
                for argument in arguments if argument.startswith("tests/")
                for candidate in ROOT.glob(argument)}
    assert path in selected
    assert not any(argument in {"-k", "-m", "--deselect"} or argument.startswith("--ignore")
                   for argument in arguments)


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
    "tests/test_file_change_receipts.py", "tests/test_resource_shedding.py", "tests/test_bash_output_polling.py",
    "tests/test_memory_promotion_consistency.py", "tests/test_acp_memory_proposal.py",
    "tests/test_mcp_app_followup.py", "tests/test_acp_mcp_app_followup.py",
])
def test_project_configuration_tests_run_in_three_platform_terminal_gate(path):
    test_settings_tests_trigger_and_run_in_the_three_platform_terminal_gate(path)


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


@pytest.mark.parametrize("fail_setup", [False, True])
def test_macos_preflight_requires_managed_repl_node_before_pytest(fake_uv, monkeypatch, fail_setup):
    monkeypatch.setenv("PREFLIGHT_TEST_OS", "Darwin")
    gate = ["run", "python", "-m", "general_review.ci.prepare_repl_node"]
    if fail_setup:
        monkeypatch.setenv("PREFLIGHT_FAIL_COMMAND", gate[-1])
    result = _run(PREFLIGHT)
    calls = [json.loads(line) for line in fake_uv.read_text().splitlines()]
    assert calls[2]["args"] == gate
    if fail_setup:
        assert result.returncode == 23
        assert len(calls) == 3
    else:
        assert result.returncode == 0, result.stderr
        assert calls[3]["args"][:3] == ["run", "pytest", "tests/"]
        assert calls[3]["repl_node"] == "/fixture/managed node/bin/node"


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
