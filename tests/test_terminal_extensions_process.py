"""Real terminal continuation after extension save and cleanup failures."""

import hashlib
import json
from pathlib import Path
import sys
import time

import pytest

from tests.test_cli_experience_process import terminal_process
from tests.test_terminal_extensions import failing_disposer_package, package_bytes, plugin_package


def finished_history(path, turns):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        content = path.read_bytes()
        if content.count(b'"type":"turn/end"') == turns:
            return content
        time.sleep(0.02)
    raise AssertionError(f"Session history has not completed {turns} turns")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY; native extension save-failure tests also run on Windows")
def test_plugin_registry_write_failure_keeps_terminal_and_native_plugin_usable(terminal_process, tmp_path):
    import pexpect

    case = terminal_process
    installed = case["run"]("plugins", "install", str(plugin_package(tmp_path / "plugin")), input="")
    assert installed.returncode == 0, installed.stderr
    registry = case["home"] / "config/terminal-extensions.json"
    before_registry = registry.read_bytes()
    marker = tmp_path / "reject-registry-write"
    entry = tmp_path / "fault-entry.py"
    entry.write_text('''import os
from pathlib import Path
from box_agent import terminal_extensions
original_write = terminal_extensions.write_json
def controlled_storage_failure(path, data):
    if Path(os.environ["BOX_TEST_REGISTRY_FAILURE"]).exists():
        raise OSError("fixture registry storage unavailable")
    return original_write(path, data)
terminal_extensions.write_json = controlled_storage_failure
from box_agent.cli import main
raise SystemExit(main())
''')
    environment = {**case["env"], "BOX_TEST_REGISTRY_FAILURE": str(marker)}
    child = pexpect.spawn(sys.executable, [str(entry), *case["base"][3:], "--agent", "original"],
                          cwd=case["cwd"], env=environment, encoding="utf-8", timeout=30, dimensions=(40, 160))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send("Task before the rejected plugin change\r")
        child.expect("Hello from fixture")
        child.expect_exact("? for shortcuts")
        history, = (case["home"] / "sessions").glob("*/session.jsonl")
        before_history = finished_history(history, 1)
        before_requests = len(case["requests"])
        marker.touch()
        child.send("/plugins disable example.echo\r")
        child.expect("Error: fixture registry storage unavailable")
        child.expect_exact("? for shortcuts")
        assert registry.read_bytes() == before_registry and history.read_bytes() == before_history
        disposer = case["workspace"] / "disposals.txt"
        assert not disposer.exists()

        case["behavior"]["tool"] = {"name": "extension_echo", "arguments": {"text": "pty-after-failure"}}
        child.send("Continue with the installed tool after the rejected change\r")
        child.expect("Hello from fixture")
        child.expect_exact("? for shortcuts")
        finished_history(history, 2)
        assert len(case["requests"]) >= before_requests + 2
        assert any(message.get("content") == "1.0.0:pty-after-failure|hook-1.0.0"
                   for request in case["requests"][before_requests:] for message in request["messages"])
        assert not disposer.exists() and registry.read_bytes() == before_registry
        child.send("A second task after the rejected change\r")
        child.expect("Hello from fixture")
        child.expect_exact("? for shortcuts")
        finished_history(history, 3)

        marker.unlink()
        child.send("/plugins disable example.echo\r")
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        assert disposer.read_text().splitlines() == ["1.0.0"]
        assert not json.loads(registry.read_text())["plugins"][0]["enabled"]
        case["behavior"]["tool"] = None
        child.send("Task after the successful persisted disable\r")
        child.expect("Hello from fixture")
        child.expect_exact("? for shortcuts")
        offered = {tool["function"]["name"] for tool in case["requests"][-1].get("tools", [])}
        assert "extension_echo" not in offered
        child.send("/exit\r")
        child.expect(r"Resume this session with: box-agent --resume (cli-[0-9a-f]+)")
        session_id = child.match.group(1)
        assert history.parent.name == hashlib.sha256(session_id.encode()).hexdigest()
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
        assert disposer.read_text().splitlines() == ["1.0.0"]
        assert before_history in history.read_bytes()
        assert "pty-after-failure" in history.read_text()
    finally:
        if child.isalive():
            child.close(force=True)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY; native extension cleanup tests also run on Windows")
@pytest.mark.parametrize("failure", ["directory", "disposer"])
@pytest.mark.parametrize("action", ["update", "uninstall"])
def test_plugin_committed_cleanup_failure_reopens_terminal_and_runs_tasks(terminal_process, tmp_path, action, failure):
    import pexpect

    case = terminal_process
    source = (failing_disposer_package if failure == "disposer" else plugin_package)(tmp_path / "plugin")
    installed = case["run"]("plugins", "install", str(source), input="")
    assert installed.returncode == 0, installed.stderr
    registry = case["home"] / "config/terminal-extensions.json"
    old_path = Path(json.loads(registry.read_text())["plugins"][0]["path"])
    if action == "update":
        plugin_package(source, version="2.0.0")
    source_before = package_bytes(source)
    if failure == "directory":
        marker = tmp_path / "reject-old-package-removal"
        entry = tmp_path / "cleanup-entry.py"
        entry.write_text('''import os
from pathlib import Path
from box_agent import terminal_extensions
original_remove = terminal_extensions.shutil.rmtree
def controlled_cleanup_failure(path, *args, **kwargs):
    if Path(os.environ["BOX_TEST_REMOVE_FAILURE"]).exists() and Path(path) == Path(os.environ["BOX_TEST_OLD_PACKAGE"]):
        raise OSError("fixture installed package removal unavailable")
    return original_remove(path, *args, **kwargs)
terminal_extensions.shutil.rmtree = controlled_cleanup_failure
from box_agent.cli import main
raise SystemExit(main())
''', encoding="utf-8")
        environment = {**case["env"], "BOX_TEST_REMOVE_FAILURE": str(marker), "BOX_TEST_OLD_PACKAGE": str(old_path)}
        arguments = [str(entry), *case["base"][3:], "--agent", "original"]
        diagnostic = "fixture installed package removal unavailable"
    else:
        marker = case["workspace"] / "fail-disposal"
        environment = case["env"]
        arguments = [*case["base"][1:], "--agent", "original"]
        diagnostic = "plugin cleanup failed: fixture session disposer unavailable"
    # 全屏显示按视口裁剪；同时容纳新会话页眉和完整的插件诊断。
    child = pexpect.spawn(sys.executable, arguments,
                          cwd=case["cwd"], env=environment, encoding="utf-8", timeout=30, dimensions=(80, 240))
    try:
        child.expect("Box Agent")
        child.expect_exact("? for shortcuts")
        child.send("Task before the committed plugin cleanup failure\r")
        child.expect("Hello from fixture")
        child.expect_exact("? for shortcuts")
        history, = (case["home"] / "sessions").glob("*/session.jsonl")
        history_before = finished_history(history, 1)
        before_requests = len(case["requests"])
        marker.touch()
        child.send(f"/plugins {action} example.echo\r")
        child.expect("Box Agent")
        child.expect('"committed": true')
        child.expect('"cleanup_errors":')
        if failure == "disposer":
            child.expect('"stage": "session_close"')
        child.expect(diagnostic)
        child.expect_exact("? for shortcuts")
        saved_plugins = json.loads(registry.read_text())["plugins"]
        assert [row["version"] for row in saved_plugins] == (["2.0.0"] if action == "update" else [])
        assert old_path.is_dir() is (failure == "directory")
        if failure == "directory":
            assert (old_path / "marker.txt").read_text() == "1.0.0"
        assert package_bytes(source) == source_before
        disposer = case["workspace"] / "disposals.txt"
        assert disposer.read_text().splitlines() == ["1.0.0"]
        assert history.read_bytes().startswith(history_before)
        if action == "update":
            assert Path(saved_plugins[0]["path"]).is_dir() and Path(saved_plugins[0]["path"]) != old_path
            case["behavior"]["tool"] = {"name": "extension_echo", "arguments": {"text": "pty-after-cleanup"}}
        case["behavior"]["number_replies"] = True
        for number, task in enumerate(("Continue after the committed plugin change", "A second task after cleanup failure"), 2):
            child.send(task + "\r")
            child.expect_exact(f"Hello from fixture #{number + int(action == 'update')}")
            child.expect_exact("? for shortcuts")
            finished_history(history, number)
        assert len(case["requests"]) - before_requests == (3 if action == "update" else 2)
        if action == "update":
            assert any(message.get("content") == "2.0.0:pty-after-cleanup|hook-2.0.0"
                       for request in case["requests"][before_requests:] for message in request["messages"])
        else:
            assert all("extension_echo" not in {tool["function"]["name"] for tool in request.get("tools", [])}
                       for request in case["requests"][before_requests:])
        assert disposer.read_text().splitlines() == ["1.0.0"]
        child.send("/exit\r")
        child.expect(r"Resume this session with: box-agent --resume (cli-[0-9a-f]+)")
        session_id = child.match.group(1)
        assert history.parent.name == hashlib.sha256(session_id.encode()).hexdigest()
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0
        assert disposer.read_text().splitlines() == (["1.0.0", "2.0.0"] if action == "update" else ["1.0.0"])
        assert history.read_bytes().startswith(history_before)
        assert package_bytes(source) == source_before
    finally:
        if child.isalive():
            child.close(force=True)
