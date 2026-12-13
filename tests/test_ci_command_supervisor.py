from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time

import pytest


ROOT = Path(__file__).resolve().parents[1]
PREFIX = b"[ci-supervisor] "


@pytest.fixture
def supervisor(tmp_path):
    staged = tmp_path / "外置 supervisor"
    staged.mkdir()
    shutil.copy2(ROOT / "general_review/ci/command_supervisor.py", staged)
    shutil.copy2(ROOT / "box_agent/tools/bash_windows_job.py", staged)
    return staged / "command_supervisor.py"


def _argv(supervisor, log, script, *args, seconds=10):
    return [sys.executable, str(supervisor), "--timeout-seconds", str(seconds), "--log-file", str(log),
            "--", sys.executable, str(script), *args]


def _events(output):
    return [json.loads(line[len(PREFIX):]) for line in output.splitlines() if line.startswith(PREFIX)]


def _wait_until(predicate, *, seconds=8):
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline, "the supervised process did not reach its observable state"
        time.sleep(0.02)


@pytest.mark.parametrize("code", [0, 7, 23])
def test_original_status_and_raw_merged_output_with_non_ascii_paths(supervisor, tmp_path, code):
    script = tmp_path / "命令 空格.py"
    log = tmp_path / "日志 空格.bin"
    stdout = "命令输出\r\n".encode() + bytes(range(256))
    stderr = "错误输出\n".encode() + b"\x00\xfftail"
    script.write_text(
        "import os, sys\n"
        "assert sys.argv[1] == '中文 argument with spaces'\n"
        f"os.write(1, {stdout!r})\nos.write(2, {stderr!r})\n"
        f"raise SystemExit({code})\n", encoding="utf-8")
    result = subprocess.run(_argv(supervisor, log, script, "中文 argument with spaces"),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
    assert result.returncode == code, result.stdout
    assert stdout + stderr in result.stdout
    assert result.stdout == log.read_bytes()
    assert _events(result.stdout)[-1] == {"event": "exit", "returncode": code}


def test_output_is_forwarded_before_the_command_can_finish(supervisor, tmp_path):
    script = tmp_path / "held.py"
    log = tmp_path / "held.log"
    release = tmp_path / "release"
    marker = "实时 中文 output\n".encode()
    script.write_text(
        "import os, time\nfrom pathlib import Path\n"
        f"os.write(1, {marker!r})\n"
        f"while not Path({str(release)!r}).exists():\n    time.sleep(0.01)\n", encoding="utf-8")
    process = subprocess.Popen(_argv(supervisor, log, script), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    received = queue.Queue()
    chunks = []

    def read():
        for line in iter(process.stdout.readline, b""):
            chunks.append(line)
            received.put(line)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        deadline = time.monotonic() + 8
        while True:
            remaining = deadline - time.monotonic()
            assert remaining > 0, b"".join(chunks)
            line = received.get(timeout=remaining)
            if line == marker:
                break
        assert process.poll() is None
        assert not release.exists()
        assert marker in log.read_bytes()
        release.touch()
        assert process.wait(timeout=5) == 0
        reader.join(timeout=2)
        assert not reader.is_alive()
        assert b"".join(chunks) == log.read_bytes()
    finally:
        release.touch(exist_ok=True)
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        reader.join(timeout=2)
        process.stdout.close()


def test_large_output_is_forwarded_without_decoding_or_truncation(supervisor, tmp_path):
    script = tmp_path / "large.py"
    log = tmp_path / "large.log"
    chunk = ("大量输出".encode() + b"\x00\xff\r\n") * 256
    script.write_text("import os\n" + f"for _ in range(256):\n    os.write(1, {chunk!r})\n", encoding="utf-8")
    result = subprocess.run(_argv(supervisor, log, script), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=15)
    assert result.returncode == 0, result.stdout[-1000:]
    assert chunk * 256 in result.stdout
    assert result.stdout == log.read_bytes()


def _tree_script(tmp_path):
    script = tmp_path / "owned tree.py"
    script.write_text(
        "import os, subprocess, sys, time\nfrom pathlib import Path\n"
        "directory = Path(sys.argv[1])\nmode = sys.argv[2]\n"
        "if mode == 'root':\n"
        "    subprocess.Popen([sys.executable, __file__, str(directory), 'child'])\n"
        "elif mode == 'child':\n"
        "    subprocess.Popen([sys.executable, __file__, str(directory), 'grandchild'])\n"
        "(directory / (mode + '.pid')).write_text(str(os.getpid()))\n"
        "(directory / (mode + '.ready')).touch()\n"
        "if mode == 'root' and (directory / 'exit-parent').exists():\n"
        "    while not (directory / 'grandchild.ready').exists():\n        time.sleep(0.01)\n"
        "    print('parent exited while descendants inherited stdout', flush=True)\n"
        "    raise SystemExit(23)\n"
        "with (directory / (mode + '.ticks')).open('ab', buffering=0) as ticks:\n"
        "    while True:\n        ticks.write(b'tick\\n')\n        time.sleep(0.02)\n", encoding="utf-8")
    return script


def _stopped(pid):
    if os.name == "nt":
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        api.OpenProcess.restype = wintypes.HANDLE
        api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        api.WaitForSingleObject.restype = wintypes.DWORD
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        api.CloseHandle.restype = wintypes.BOOL
        handle = api.OpenProcess(0x100000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 87
        try:
            return api.WaitForSingleObject(handle, 0) == 0
        finally:
            api.CloseHandle(handle)
    status = subprocess.run(["ps", "-p", str(pid), "-o", "stat="],
                            capture_output=True, text=True, timeout=2)
    return status.returncode == 1 or status.stdout.lstrip().startswith("Z")


@pytest.mark.parametrize("finish", ["timeout", "cancel", "parent-exit"])
def test_timeout_cancel_and_dead_parent_cleanup_only_owned_descendants(supervisor, tmp_path, finish):
    script = _tree_script(tmp_path)
    owned = tmp_path / "owned"
    unrelated = tmp_path / "unrelated"
    owned.mkdir()
    unrelated.mkdir()
    if finish == "parent-exit":
        (owned / "exit-parent").touch()
    outsider = subprocess.Popen([sys.executable, str(script), str(unrelated), "grandchild"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log = tmp_path / "tree.log"
    seconds = 4 if finish == "timeout" else 20
    process = subprocess.Popen(_argv(supervisor, log, script, str(owned), "root", seconds=seconds),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        _wait_until(lambda: all((owned / (name + ".ready")).exists() for name in ("root", "child", "grandchild")))
        _wait_until(lambda: (unrelated / "grandchild.ticks").exists())
        pids = [int((owned / (name + ".pid")).read_text()) for name in ("root", "child", "grandchild")]
        if finish == "cancel":
            process.terminate()
        output = process.communicate(timeout=15)[0]
        if finish == "timeout":
            assert process.returncode == 124, output
            assert any(event["event"] == "timeout" and event["timeout_seconds"] == 4 for event in _events(output))
        elif finish == "cancel":
            assert process.returncode != 0
            if os.name != "nt":
                assert process.returncode == 128 + signal.SIGTERM
                assert any(event["event"] == "cancel" for event in _events(output))
        else:
            assert process.returncode == 23, output
            assert b"parent exited while descendants inherited stdout" in output
        _wait_until(lambda: all(_stopped(pid) for pid in pids), seconds=5)
        ticks = {name: (owned / (name + ".ticks")).read_bytes()
                 for name in ("child", "grandchild") if (owned / (name + ".ticks")).exists()}
        assert ticks
        outside_ticks = (unrelated / "grandchild.ticks").stat().st_size
        _wait_until(lambda: (unrelated / "grandchild.ticks").stat().st_size > outside_ticks, seconds=5)
        assert all((owned / (name + ".ticks")).read_bytes() == value for name, value in ticks.items())
        assert outsider.poll() is None
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        process.stdout.close()
        outsider.kill()
        outsider.wait(timeout=5)


@pytest.mark.parametrize("command_finishes", [False, True], ids=["continuous", "command-finished"])
def test_large_output_cannot_starve_deadline_or_wait_for_console_eof(supervisor, tmp_path, command_finishes):
    script = tmp_path / "flood.py"
    log = tmp_path / "flood.log"
    script.write_text(
        "import os, time\n"
        "chunk = b'large-output-line\\n' * 512\n"
        + ("for _ in range(128):\n" if command_finishes else "while True:\n")
        + "    os.write(1, chunk)\n"
        + ("" if command_finishes else "    time.sleep(0.005)\n"), encoding="utf-8")
    process = subprocess.Popen(_argv(supervisor, log, script, seconds=2),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        # Leave the console pipe full: deadline enforcement must remain independent.
        assert process.wait(timeout=8) == 124
        data = log.read_bytes()
        assert data.count(b"large-output-line\n") >= 4096
        assert any(event["event"] == "timeout" for event in _events(data))
        if command_finishes:
            assert data.count(b"large-output-line\n") == 128 * 512
            assert any(event["event"] == "timeout" and event.get("phase") == "forwarding"
                       for event in _events(data))
        assert _events(data)[-1] == {"event": "exit", "returncode": 124}
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        process.stdout.close()
