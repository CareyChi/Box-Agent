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
            hooks.pytest_runtest_logreport(SimpleNamespace(nodeid=nodes[0], when="setup", worker_id="gw2"))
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
    terminal = jobs["terminal"]
    assert terminal["timeout-minutes"] == 30
    assert terminal["env"]["PYTHONPATH"] == "${{ matrix.os == 'windows-latest' && github.workspace || '' }}"
    assert terminal["env"]["PYTEST_ADDOPTS"] == (
        "${{ matrix.os == 'windows-latest' && '-ra -p general_review.ci.windows_baseline_diagnostics "
        "-o faulthandler_timeout=120' || '-ra' }}")
    for name, other in jobs.items():
        if name not in {"windows-baseline", "terminal"}:
            assert "windows_baseline_diagnostics" not in json.dumps(other)
    step = next(step for step in job["steps"] if step.get("id") == "baseline")
    assert "set -o pipefail" in step["run"]
    assert "bash -x general_review/ci/test.sh" in step["run"]
    acp = next(step for step in job["steps"] if "ACP offline" in step.get("name", ""))
    assert acp["if"] == "${{ always() && steps.baseline.outcome == 'failure' }}"
    assert 'PYTHONPATH="test_workspace/acp_eval/src${PYTHONPATH:+:$PYTHONPATH}"' in acp["run"]


@pytest.mark.parametrize("failure_stage", ["none", "main", "acp"])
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
    runner_temp = tmp_path / "runner temp"
    runner_temp.mkdir()
    environment_file = tmp_path / "github-env"
    observer = runner_temp / "box-agent-ci-diagnostics/box_agent_ci_windows_diagnostics.py"
    env = os.environ.copy()
    env.update(RUNNER_TEMP=str(runner_temp), GITHUB_ENV=str(environment_file),
               DIAGNOSTICS_SHA="a" * 40, PYTEST_ADDOPTS=job["env"]["PYTEST_ADDOPTS"],
               BOX_AGENT_HOME=str(tmp_path / "agent-home"), PYTHONDONTWRITEBYTECODE="1")

    def run_step(step):
        return subprocess.run(
            [bash, "-e", "-o", "pipefail", "-c", step["run"]], cwd=workspace, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", timeout=30)

    staged = run_step(stage)
    assert staged.returncode == 0, staged.stdout
    assert "Diagnostics commit: " + "a" * 40 in staged.stdout
    assert observer.read_bytes() == (source_dir / "windows_baseline_diagnostics.py").read_bytes()
    env.update(line.split("=", 1) for line in environment_file.read_text(encoding="utf-8").splitlines())
    # The second checkout removes the newer tree, including its diagnostic module.
    shutil.rmtree(workspace / "general_review")
    source_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "general_review/ci/test.sh", source_dir)
    (workspace / "general_review/__init__.py").write_text("", encoding="utf-8")
    (source_dir / "__init__.py").write_text("", encoding="utf-8")
    calls = tmp_path / "calls.jsonl"
    proxy = tmp_path / "uv_proxy.py"
    proxy.write_text(
        "import json, os, sys\nfrom pathlib import Path\n"
        "args = sys.argv[1:]\nassert args[:2] == ['run', 'pytest'], args\n"
        "with Path(os.environ['BASELINE_ENTRY_CALLS']).open('a', encoding='utf-8') as output:\n"
        "    output.write(json.dumps(args) + '\\n')\n"
        "os.execv(sys.executable, [sys.executable, '-m', 'pytest', *args[2:]])\n",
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
    for name, directory in (("main", main_tests), ("acp", acp_root / "tests")):
        (directory / f"test_{name}_entry.py").write_text(
            "from pathlib import Path\nimport box_agent_ci_windows_diagnostics as observer\n"
            + ("import acp_eval\n" if name == "acp" else "")
            + f"def test_{name}_entry():\n"
            + f"    assert Path(observer.__file__).resolve() == Path({str(observer)!r}).resolve()\n"
            + f"    assert {failure_stage != name!r}, 'deliberate {name} entry failure'\n",
            encoding="utf-8")

    result = run_step(baseline)
    assert result.returncode == (0 if failure_stage == "none" else 1), result.stdout
    assert '"stage": "pytest-return"' in result.stdout
    if failure_stage != "none":
        assert f"deliberate {failure_stage} entry failure" in result.stdout
        recovered = run_step(fallback)
        assert recovered.returncode == 0, recovered.stdout
        if failure_stage == "main":
            assert "1 passed" in recovered.stdout
            assert '"stage": "pytest-return"' in recovered.stdout
        else:
            assert "ACP offline checks already ran" in recovered.stdout
    invocations = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
    assert [args[2] for args in invocations] == ["tests/", "test_workspace/acp_eval/tests"]
    assert not (source_dir / "windows_baseline_diagnostics.py").exists()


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
