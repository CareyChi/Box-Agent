from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
import yaml

from general_review.ci import windows_baseline_diagnostics as diagnostics


ROOT = Path(__file__).resolve().parents[1]


def test_monitor_bounds_node_labels_and_active_entries(tmp_path):
    path = tmp_path / "diagnostics.log"
    with path.open("wb") as output:
        monitor = diagnostics._Monitor(os.dup(output.fileno()), "controller")
        try:
            nodes = ["tests/test_case.py::test_case[" + "假数据" * 22000 + str(index) + "]"
                     for index in range(diagnostics.MAX_ACTIVE_NODES + 2)]
            for node in nodes:
                monitor.begin(node, "unknown", "started")
            hooks = diagnostics._Hooks(monitor, remote_controller=True)
            hooks.pytest_runtest_logreport(SimpleNamespace(nodeid=nodes[0], when="setup", worker_id="gw2", failed=False))
            state = monitor.snapshot()
            assert len(state["active"]) == diagnostics.MAX_ACTIVE_NODES
            assert all(len(entry["node"]) <= 300 for entry in state["active"])
            assert len({entry["node"] for entry in state["active"]}) == diagnostics.MAX_ACTIVE_NODES
            assert state["active"][0]["worker"] == "gw2"
            assert state["active"][0]["phase"] == "setup-reported"
            assert state["active"][1]["worker"] == "unknown"
            crash = pytest.TestReport(nodeid=nodes[1], location=("test_case.py", None, "test_case"),
                                      keywords={}, outcome="failed", longrepr="worker crashed", when="???")
            hooks.pytest_runtest_logreport(crash)
            assert monitor.snapshot()["active"][1]["worker"] == "unknown"
            monitor.emit("heartbeat")
            hooks.pytest_runtest_logfinish(nodes[0])
            assert len(monitor.snapshot()["active"]) == diagnostics.MAX_ACTIVE_NODES - 1
            hooks.pytest_handlecrashitem(nodes[1])
            assert len(monitor.snapshot()["active"]) == diagnostics.MAX_ACTIVE_NODES - 2
            monitor.worker_state("gw2", "finished")
            assert monitor.snapshot()["workers"] == {"gw2": "finished"}
        finally:
            os.close(monitor.fd)
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 1 + diagnostics.MAX_ACTIVE_NODES
    assert nodes[0] not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("phase,outcome", [
    ("setup", "failed"), ("call", "failed"), ("teardown", "failed"),
    ("call", "passed"), ("call", "skipped"),
])
@pytest.mark.parametrize("remote_controller", [False, True], ids=["serial", "xdist"])
def test_failure_reports_emit_once_from_controller_without_mutation(tmp_path, phase, outcome, remote_controller):
    path = tmp_path / "failures.log"
    report = pytest.TestReport(nodeid="test_case.py::test_failure", location=("test_case.py", 0, "test_failure"),
                               keywords={}, outcome=outcome, when=phase, longrepr="failure detail")
    if remote_controller:
        report.worker_id = "gw2"
    original = vars(report).copy()
    with path.open("wb") as output:
        monitors = [diagnostics._Monitor(os.dup(output.fileno()), worker) for worker in ("gw2", "controller")]
        try:
            diagnostics._Hooks(monitors[0], remote_controller=False).pytest_runtest_logreport(report)
            diagnostics._Hooks(monitors[1], remote_controller=remote_controller).pytest_runtest_logreport(report)
        finally:
            for monitor in monitors:
                os.close(monitor.fd)
    assert vars(report) == original
    events = [json.loads(line[len(diagnostics._PREFIX):])
              for line in path.read_text(encoding="utf-8").splitlines() if line]
    if outcome == "failed":
        assert events == [{"event": "failure", "observer": "controller", "node": report.nodeid,
                           "phase": phase, "worker": "gw2" if remote_controller else "controller",
                           "summary": "failure detail"}]
    else:
        assert events == []


@pytest.mark.parametrize("representation", ["exception", "plain"])
def test_failure_report_labels_and_single_line_summary_are_bounded(tmp_path, representation):
    message = "failure marker\n" + "长摘要" * 1000 + "\nlast line"
    if representation == "exception":
        with pytest.raises(RuntimeError) as error:
            raise RuntimeError(message)
        longrepr = error.getrepr(style="long")
    else:
        longrepr = message
    report = pytest.TestReport(nodeid="test_case.py::test_failure[" + "节点" * 1000 + "]",
                               location=("test_case.py", 0, "test_failure"), keywords={},
                               outcome="failed", when="call", longrepr=longrepr)
    report.worker_id = "gw" + "1" * 100
    original = vars(report).copy()
    path = tmp_path / "bounded-failure.log"
    with path.open("wb") as output:
        monitor = diagnostics._Monitor(os.dup(output.fileno()), "controller")
        try:
            diagnostics._Hooks(monitor, remote_controller=True).pytest_runtest_logreport(report)
        finally:
            os.close(monitor.fd)
    assert vars(report) == original
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 1
    event = json.loads(lines[0][len(diagnostics._PREFIX):])
    assert len(event["node"]) == 300
    assert "...#" in event["node"]
    assert event["worker"] == report.worker_id[:64]
    assert len(event["summary"]) == 1000
    prefix = "RuntimeError: failure marker " if representation == "exception" else "failure marker "
    assert event["summary"].startswith(prefix)
    assert event["summary"].endswith("...")
    assert "\n" not in event["summary"]
    assert "\r" not in event["summary"]


def test_protocol_and_shutdown_observers_preserve_exceptions(tmp_path):
    with (tmp_path / "diagnostics.log").open("wb") as output:
        monitor = diagnostics._Monitor(os.dup(output.fileno()), "gw0")
        hooks = diagnostics._Hooks(monitor, remote_controller=False)
        item = SimpleNamespace(nodeid="test_fixture.py::test_failure")
        error = RuntimeError("fixture failure")
        try:
            protocol = hooks.pytest_runtest_protocol(item)
            next(protocol)
            hooks.pytest_runtest_teardown(item)
            assert monitor.snapshot()["active"][0]["phase"] == "teardown"
            with pytest.raises(RuntimeError) as caught:
                protocol.throw(error)
            assert caught.value is error
            assert monitor.snapshot()["active"] == []
            for name, final_stage in (("pytest_sessionfinish", "sessionfinish-exit"),
                                      ("pytest_unconfigure", "pytest-return")):
                hook = getattr(hooks, name)()
                next(hook)
                with pytest.raises(RuntimeError) as caught:
                    hook.throw(error)
                assert caught.value is error
                assert monitor.snapshot()["stage"] == final_stage
        finally:
            os.close(monitor.fd)


def test_diagnostics_are_limited_to_windows_baseline_and_terminal():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    job = jobs["windows-baseline"]
    assert job["timeout-minutes"] == 60
    assert job["env"]["PYTEST_ADDOPTS"] == (
        "-ra -p box_agent_ci_windows_diagnostics -o faulthandler_timeout=120")
    checkouts = [step for step in job["steps"] if step.get("uses", "").startswith("actions/checkout@")]
    assert [step["with"]["ref"] for step in checkouts] == [
        "${{ github.sha }}", "${{ inputs.baseline_ref || github.sha }}"]
    assert diagnostics.HEARTBEAT_SECONDS == 120
    windows = {name for name, other in jobs.items()
               if name.startswith("terminal-") and other["runs-on"] == "windows-latest"}
    assert len(windows) == 2
    for name, other in jobs.items():
        if name in windows:
            assert other["timeout-minutes"] == 30
            assert other["env"]["PYTHONPATH"] == "${{ github.workspace }}"
            assert other["env"]["PYTEST_ADDOPTS"] == (
                "-ra -p general_review.ci.windows_baseline_diagnostics -o faulthandler_timeout=120")
        elif name != "windows-baseline":
            assert "windows_baseline_diagnostics" not in json.dumps(other)
    step = next(step for step in job["steps"] if step.get("id") == "baseline")
    assert "set -o pipefail" in step["run"]
    assert "bash -x general_review/ci/test.sh" in step["run"]
    acp = next(step for step in job["steps"] if "ACP offline" in step.get("name", ""))
    assert acp["if"] == "${{ always() && steps.baseline.outcome == 'failure' }}"
    assert 'PYTHONPATH="test_workspace/acp_eval/src${PYTHONPATH:+:$PYTHONPATH}"' in acp["run"]


@pytest.mark.parametrize("failure_stage", ["none", "main", "nested", "acp"])
def test_external_observer_survives_old_tree_checkout_and_original_suite_entries(tmp_path, failure_stage):
    bash = shutil.which("bash")
    assert bash is not None, "The Windows baseline workflow requires Bash"
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]["windows-baseline"]
    stage = next(step for step in job["steps"] if step.get("name") == "Stage independent baseline diagnostics")
    baseline = next(step for step in job["steps"] if step.get("id") == "baseline")
    fallback = next(step for step in job["steps"] if "ACP offline" in step.get("name", ""))
    workspace = tmp_path / "old tree"
    source_dir = workspace / "general_review" / "ci"
    source_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "general_review/ci/windows_baseline_diagnostics.py", source_dir)
    shutil.copy2(ROOT / "general_review/ci/command_supervisor.py", source_dir)
    helper_dir = workspace / "box_agent" / "tools"
    helper_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "box_agent/tools/bash_windows_job.py", helper_dir)
    runner_temp = tmp_path / "runner temp"
    runner_temp.mkdir()
    environment_file = tmp_path / "github-env"
    observer = runner_temp / "box-agent-ci-diagnostics/box_agent_ci_windows_diagnostics.py"
    supervisor = observer.with_name("command_supervisor.py")
    job_helper = observer.with_name("bash_windows_job.py")
    env = os.environ.copy()
    env.update(RUNNER_TEMP=str(runner_temp), GITHUB_ENV=str(environment_file),
               DIAGNOSTICS_SHA="a" * 40, PYTEST_ADDOPTS=job["env"]["PYTEST_ADDOPTS"],
               BOX_AGENT_HOME=str(tmp_path / "agent-home"), PYTHONDONTWRITEBYTECODE="1")

    def run_step(step):
        script = tmp_path / "workflow 临时 step.sh"
        script.write_bytes(step["run"].encode("utf-8"))
        return subprocess.run(
            [bash, "--noprofile", "--norc", "-e", "-o", "pipefail", str(script)], cwd=workspace, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", timeout=30)

    staged = run_step(stage)
    assert staged.returncode == 0, staged.stdout
    assert "Diagnostics commit: " + "a" * 40 in staged.stdout
    assert observer.read_bytes() == (source_dir / "windows_baseline_diagnostics.py").read_bytes()
    assert "Supervisor commit: " + "a" * 40 in staged.stdout
    assert supervisor.read_bytes() == (source_dir / "command_supervisor.py").read_bytes()
    assert job_helper.read_bytes() == (helper_dir / "bash_windows_job.py").read_bytes()
    env.update(line.split("=", 1) for line in environment_file.read_text(encoding="utf-8").splitlines())
    # The second checkout removes the newer tree, including all staged helpers.
    shutil.rmtree(workspace / "general_review")
    shutil.rmtree(workspace / "box_agent")
    source_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "general_review/ci/test.sh", source_dir)
    (workspace / "general_review/__init__.py").write_text("", encoding="utf-8")
    (source_dir / "__init__.py").write_text("", encoding="utf-8")
    calls = tmp_path / "calls.jsonl"
    proxy = tmp_path / "uv_proxy.py"
    proxy.write_text(
        "import json, os, subprocess, sys\nfrom pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "if args[:2] == ['run', 'python']:\n"
        # Windows 的 os.execv 不为含空格的参数加引号，且不能回传子进程退出码。
        "    sys.exit(subprocess.call([sys.executable, *args[2:]]))\n"
        "assert args[:2] == ['run', 'pytest'], args\n"
        "with Path(os.environ['BASELINE_ENTRY_CALLS']).open('a', encoding='utf-8') as output:\n"
        "    output.write(json.dumps(args) + '\\n')\n"
        "sys.exit(subprocess.call([sys.executable, '-m', 'pytest', *args[2:]]))\n",
        encoding="utf-8")
    proxy_bin = tmp_path / "proxy-bin"
    proxy_bin.mkdir()
    uv = proxy_bin / "uv"
    uv.write_bytes(b'#!/usr/bin/env bash\nexec "$BASELINE_ENTRY_PYTHON" "$BASELINE_ENTRY_PROXY" "$@"\n')
    uv.chmod(0o755)
    env.update(PATH=str(proxy_bin) + os.pathsep + env["PATH"],
               BASELINE_ENTRY_PYTHON=sys.executable, BASELINE_ENTRY_PROXY=str(proxy),
               BASELINE_ENTRY_CALLS=str(calls))
    main_tests = workspace / "tests"
    main_tests.mkdir()
    acp_root = workspace / "test_workspace/acp_eval"
    (acp_root / "tests").mkdir(parents=True)
    (acp_root / "src/acp_eval").mkdir(parents=True)
    (acp_root / "src/acp_eval/__init__.py").write_text("", encoding="utf-8")
    nested_test = workspace / "box_agent/skills/document-skills/pptx/tests/test_native_delegation_status.py"
    nested_test.parent.mkdir(parents=True)
    nested_function = "test_revised_header_is_one_current_request_in_its_own_session"
    for name, path, function in (
        ("main", main_tests / "test_main_entry.py", "test_main_entry"),
        ("nested", nested_test, nested_function),
        ("acp", acp_root / "tests/test_acp_entry.py", "test_acp_entry"),
    ):
        path.write_text(
            "from pathlib import Path\nimport box_agent_ci_windows_diagnostics as observer\n"
            + ("import acp_eval\n" if name == "acp" else "")
            + f"def {function}():\n"
            + f"    assert Path(observer.__file__).resolve() == Path({str(observer)!r}).resolve()\n"
            + f"    assert {failure_stage != name!r}, 'deliberate {name} entry failure'\n",
            encoding="utf-8")

    result = run_step(baseline)
    assert result.returncode == (0 if failure_stage == "none" else 1), result.stdout
    assert '"stage": "pytest-return"' in result.stdout
    assert (runner_temp / "windows-baseline-command.log").is_file()
    assert (runner_temp / "windows-baseline-suite.log").is_file()
    if failure_stage == "none":
        assert "2 passed" in result.stdout
        assert "1 passed" in result.stdout
    else:
        assert f"deliberate {failure_stage} entry failure" in result.stdout
        recovered = run_step(fallback)
        assert recovered.returncode == 0, recovered.stdout
        if failure_stage in ("main", "nested"):
            assert "1 passed" in recovered.stdout
            assert '"stage": "pytest-return"' in recovered.stdout
        else:
            assert "ACP offline checks already ran" in recovered.stdout
    invocations = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
    assert [args[2] for args in invocations] == ["tests/", "test_workspace/acp_eval/tests"]
    nested_node = f"{nested_test.relative_to(workspace).as_posix()}::{nested_function}"
    assert invocations[0].count(nested_node) == 1
    assert nested_node not in invocations[1]
    assert not (source_dir / "windows_baseline_diagnostics.py").exists()
    assert not (source_dir / "command_supervisor.py").exists()
    assert not helper_dir.exists()


@pytest.mark.parametrize("fails", [False, True], ids=["pass", "fail"])
def test_enabled_plugin_does_not_consume_a_tests_finite_monotonic_clock(tmp_path, fails):
    fixture = tmp_path / "test_finite_clock.py"
    fixture.write_text(
        "import time\nimport pytest\n"
        "@pytest.fixture\ndef finite_clock(monkeypatch):\n"
        "    times = iter([0, 11])\n"
        "    calls = []\n"
        "    def monotonic():\n"
        "        value = next(times)\n"
        "        calls.append(value)\n"
        "        return value\n"
        "    monkeypatch.setattr(time, 'monotonic', monotonic)\n"
        "    yield\n"
        "    assert calls == [0, 11]\n"
        "def test_finite_clock(finite_clock):\n"
        "    assert time.monotonic() == 0\n"
        "    assert time.monotonic() == 11\n"
        + ("    assert False, 'deliberate finite-clock failure'\n" if fails else ""),
        encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["PYTEST_ADDOPTS"] = ""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", str(fixture), "-q", "--tb=short",
         "-p", "general_review.ci.windows_baseline_diagnostics", "-n", "2", "--dist=loadfile"],
        cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", timeout=30)
    assert result.returncode == (1 if fails else 0), result.stdout
    assert ("1 failed" if fails else "1 passed") in result.stdout
    assert '"stage": "pytest-return"' in result.stdout
    assert "INTERNALERROR" not in result.stdout
    assert "StopIteration" not in result.stdout
    if fails:
        assert "deliberate finite-clock failure" in result.stdout


@pytest.mark.parametrize("phase,acp_prefix", [("call", False), ("teardown", True)])
@pytest.mark.parametrize("windows_fd", [False, True], ids=["native-fd", "windows-execnet-fd"])
def test_uv_xdist_heartbeats_are_visible_before_blocked_phase_finishes(tmp_path, phase, acp_prefix, windows_fd):
    uv = shutil.which("uv")
    assert uv is not None, "The CI diagnostic entry point requires uv"
    release = tmp_path / "release"
    (tmp_path / "short_diagnostic_clock.py").write_text(
        "import os\nimport sys\n"
        + ("if os.environ.get('PYTEST_XDIST_WORKER') and os.name != 'nt':\n"
           "    sys.stderr = os.fdopen(os.dup(2), 'w', buffering=1, encoding='utf-8')\n"
           "    with open(os.devnull, 'w') as null:\n"
           "        os.dup2(null.fileno(), 2)\n" if windows_fd else "")
        + "from general_review.ci import windows_baseline_diagnostics as diagnostics\n"
        "diagnostics.HEARTBEAT_SECONDS = 0.05\n", encoding="utf-8")
    fixture = tmp_path / "test_held.py"
    fixture.write_text(
        "import time\nfrom pathlib import Path\nimport pytest\n"
        + ("import acp_eval\n" if acp_prefix else "")
        + f"release = Path({str(release)!r})\n"
        + "def wait_for_release():\n"
        + "    while not release.exists():\n        time.sleep(0.01)\n"
        + "@pytest.fixture\ndef held():\n    yield\n"
        + ("    wait_for_release()\n" if phase == "teardown" else "    pass\n")
        + "def test_held(held):\n"
        + ("    wait_for_release()\n" if phase == "call" else "")
        + "    assert False, 'deliberate diagnostic fixture failure'\n", encoding="utf-8")
    env = os.environ.copy()
    # This independent pytest controller must not inherit the outer worker's identity.
    for name in ("PYTEST_XDIST_WORKER", "PYTEST_XDIST_WORKER_COUNT", "PYTEST_XDIST_TESTRUNUID"):
        env.pop(name, None)
    env["PYTHONPATH"] = os.pathsep.join((["test_workspace/acp_eval/src"] if acp_prefix else [])
                                      + [".", str(tmp_path)])
    env["PYTEST_ADDOPTS"] = (
        "-ra -p general_review.ci.windows_baseline_diagnostics -p short_diagnostic_clock "
        "-o faulthandler_timeout=0.05")
    process = subprocess.Popen(
        [uv, "run", "pytest", str(fixture), "-q", "--tb=short", "-n", "2", "--dist=loadfile"],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    output: list[str] = []
    received: queue.Queue[str] = queue.Queue()

    def read_output():
        for line in process.stdout:
            output.append(line)
            received.put(line)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    try:
        deadline = time.monotonic() + 20
        saw_active_phase = False
        saw_blocked_stack = False
        while True:
            remaining = deadline - time.monotonic()
            assert remaining > 0, "".join(output)[-6000:]
            try:
                line = received.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                assert process.poll() is None, "".join(output)[-6000:]
                continue
            if "wait_for_release" in line:
                saw_blocked_stack = True
            if line.startswith(diagnostics._PREFIX):
                payload = json.loads(line[len(diagnostics._PREFIX):])
                if (payload.get("event") == "active" and payload.get("observer", "").startswith("gw")
                        and payload.get("phase") == phase and "test_held" in payload["node"]):
                    saw_active_phase = True
            if saw_active_phase and saw_blocked_stack:
                assert process.poll() is None
                assert not release.exists()
                break
        release.touch()
        assert process.wait(timeout=20) == 1
        reader.join(timeout=3)
        assert not reader.is_alive()
        text = "".join(output)
        assert "deliberate diagnostic fixture failure" in text
        assert "1 failed" in text
        assert '"stage": "pytest-return"' in text
    finally:
        release.touch(exist_ok=True)
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        reader.join(timeout=3)
        process.stdout.close()


@pytest.mark.parametrize("phase", ["setup", "call", "teardown"])
def test_uv_xdist_failure_is_visible_while_a_later_test_is_still_blocked(tmp_path, phase):
    uv = shutil.which("uv")
    assert uv is not None, "The CI diagnostic entry point requires uv"
    release = tmp_path / "release"
    started = tmp_path / "later-started"
    (tmp_path / "worker_stderr_layout.py").write_text(
        "import os\nimport sys\n"
        "if os.environ.get('PYTEST_XDIST_WORKER') and os.name != 'nt':\n"
        "    sys.stderr = os.fdopen(os.dup(2), 'w', buffering=1, encoding='utf-8')\n"
        "    with open(os.devnull, 'w') as null:\n"
        "        os.dup2(null.fileno(), 2)\n", encoding="utf-8")
    marker = f"D44 {phase} failure marker"
    fail = f"    raise RuntimeError({marker!r})\n"
    fixture = tmp_path / "test_fail_then_hold.py"
    fixture.write_text(
        "import time\nfrom pathlib import Path\nimport pytest\n"
        f"release = Path({str(release)!r})\nstarted = Path({str(started)!r})\n"
        "@pytest.fixture\ndef first_fixture():\n"
        + (fail if phase == "setup" else "")
        + "    yield\n"
        + (fail if phase == "teardown" else "")
        + "def test_first_fails(first_fixture):\n"
        + (fail if phase == "call" else "    pass\n")
        + "def test_later_blocks():\n"
        + "    started.touch()\n"
        + "    while not release.exists():\n        time.sleep(0.01)\n", encoding="utf-8")
    env = os.environ.copy()
    for name in ("PYTEST_XDIST_WORKER", "PYTEST_XDIST_WORKER_COUNT", "PYTEST_XDIST_TESTRUNUID"):
        env.pop(name, None)
    env["PYTHONPATH"] = os.pathsep.join((str(ROOT), str(tmp_path)))
    env["PYTEST_ADDOPTS"] = "-ra -p general_review.ci.windows_baseline_diagnostics -p worker_stderr_layout"
    # 固定独立用例的根，避免临时目录和仓库共享上级目录时带入额外的 nodeid 前缀。
    process = subprocess.Popen(
        [uv, "run", "pytest", str(fixture), "--rootdir", str(tmp_path),
         "-q", "--tb=short", "-n", "2", "--dist=loadfile"],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    output: list[str] = []
    received: queue.Queue[str] = queue.Queue()

    def read_output():
        for line in process.stdout:
            output.append(line)
            received.put(line)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    try:
        deadline = time.monotonic() + 20
        failure = None
        while failure is None or not started.exists():
            remaining = deadline - time.monotonic()
            assert remaining > 0, "".join(output)[-6000:]
            assert process.poll() is None, "".join(output)[-6000:]
            try:
                line = received.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                continue
            if line.startswith(diagnostics._PREFIX):
                event = json.loads(line[len(diagnostics._PREFIX):])
                if event.get("event") == "failure":
                    failure = event
        assert failure["observer"] == "controller"
        assert failure["node"] == "test_fail_then_hold.py::test_first_fails"
        assert failure["worker"].startswith("gw")
        assert failure["phase"] == phase
        assert failure["summary"] == "RuntimeError: " + marker
        assert not release.exists()
        assert "short test summary info" not in "".join(output)
        before_release = [json.loads(line[len(diagnostics._PREFIX):])
                          for line in output if line.startswith(diagnostics._PREFIX)]
        assert not any(event.get("worker") == "controller" and event.get("stage") == "pytest-return"
                       for event in before_release)
        release.touch()
        assert process.wait(timeout=20) == 1
        reader.join(timeout=3)
        assert not reader.is_alive()
        events = [json.loads(line[len(diagnostics._PREFIX):])
                  for line in output if line.startswith(diagnostics._PREFIX)]
        assert [event for event in events if event["event"] == "failure"] == [failure]
        assert marker in "".join(output)
        assert any(event.get("worker") == "controller" and event.get("stage") == "pytest-return"
                   for event in events)
    finally:
        release.touch(exist_ok=True)
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        reader.join(timeout=3)
        process.stdout.close()
