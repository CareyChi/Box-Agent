"""Bound one CI command and retain its original merged output outside pipes."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time


POLL_SECONDS = 0.05
FORWARD_CHUNK_BYTES = 64 * 1024
FORWARD_FINISH_SECONDS = 2.0


def _windows_job():
    path = Path(__file__).with_name("bash_windows_job.py")
    spec = importlib.util.spec_from_file_location("_ci_windows_job", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.WindowsCommandJob()


class _OwnedCommand:
    def __init__(self, command: list[str], output):
        self.process = None
        self.job = _windows_job() if os.name == "nt" else None
        options = {"stdout": output, "stderr": subprocess.STDOUT}
        if self.job is not None:
            options["creationflags"] = 0x00000004 | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True
        try:
            self.process = subprocess.Popen(command, **options)
            if self.job is not None:
                self.job.assign(self.process.pid)
                self.job.resume(self.process.pid)
        except BaseException:
            if self.job is not None:
                self.job.close()
            if self.process is not None:
                self.process.kill()
                self.process.wait(timeout=2)
            raise

    def close(self):
        try:
            if self.job is not None:
                try:
                    asyncio.run(self.job.terminate())
                finally:
                    self.job.close()
            else:
                try:
                    os.killpg(self.process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    return
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline:
                    self.process.poll()
                    try:
                        os.killpg(self.process.pid, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(POLL_SECONDS)
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        finally:
            self.process.wait(timeout=2)


class _Forwarder:
    def __init__(self, path: Path):
        self.path = path
        self.done = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._run, name="ci-output-forwarder", daemon=True)

    def _run(self):
        try:
            with self.path.open("rb", buffering=0) as output:
                while True:
                    chunk = output.read(FORWARD_CHUNK_BYTES)
                    if not chunk and self.done.is_set():
                        chunk = output.read(FORWARD_CHUNK_BYTES)
                        if not chunk:
                            return
                    if chunk:
                        pending = memoryview(chunk)
                        while pending:
                            pending = pending[os.write(sys.stdout.fileno(), pending):]
                    else:
                        self.done.wait(POLL_SECONDS)
        except OSError as error:
            self.error = error

    def finish(self, *, deadline: float, cancelled: threading.Event) -> bool:
        self.done.set()
        while self.thread.is_alive():
            self.thread.join(timeout=POLL_SECONDS)
            if self.thread.is_alive() and (cancelled.is_set() or time.monotonic() >= deadline):
                return False
        return True


def _record(output, event: str, **fields):
    message = "\n[ci-supervisor] " + json.dumps({"event": event, **fields}, ensure_ascii=False) + "\n"
    output.write(message.encode("utf-8"))


def supervise(command: list[str], *, timeout_seconds: float, log_file: Path) -> int:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_APPEND | getattr(os, "O_BINARY", 0)
    descriptor = os.open(log_file, flags, 0o600)
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    cancelled = threading.Event()
    cancel_signal = None

    def cancel(signum, _frame):
        nonlocal cancel_signal
        if cancel_signal is None:
            cancel_signal = signum
        cancelled.set()

    signals = [signal.SIGINT, signal.SIGTERM]
    if os.name == "nt":
        signals.append(signal.SIGBREAK)
    previous = {signum: signal.signal(signum, cancel) for signum in signals}
    owned = None
    result = 125
    with os.fdopen(descriptor, "wb", buffering=0) as output:
        forwarder = _Forwarder(log_file)
        forwarder.thread.start()
        try:
            _record(output, "start", command=command, timeout_seconds=timeout_seconds)
            deadline = time.monotonic() + timeout_seconds
            owned = _OwnedCommand(command, output)
            while True:
                if cancelled.is_set():
                    result = 128 + cancel_signal
                    _record(output, "cancel", signal=cancel_signal, command=command)
                    break
                code = owned.process.poll()
                if code is not None:
                    result = code if code >= 0 else 128 - code
                    break
                if time.monotonic() >= deadline:
                    result = 124
                    _record(output, "timeout", timeout_seconds=timeout_seconds, command=command)
                    break
                if forwarder.error is not None:
                    raise forwarder.error
                cancelled.wait(POLL_SECONDS)
        except Exception as error:
            result = 125
            _record(output, "error", error=f"{type(error).__name__}: {error}")
        finally:
            try:
                if owned is not None:
                    owned.close()
            except Exception as error:
                _record(output, "cleanup-error", error=f"{type(error).__name__}: {error}")
                if result == 0:
                    result = 125
            _record(output, "exit", returncode=result)
            drain_deadline = time.monotonic() + FORWARD_FINISH_SECONDS
            if result != 124 and not cancelled.is_set():
                drain_deadline = max(drain_deadline, deadline)
            drained = forwarder.finish(deadline=drain_deadline, cancelled=cancelled)
            if not drained and result != 124 and cancel_signal is None:
                result = 124
                _record(output, "timeout", phase="forwarding", timeout_seconds=timeout_seconds, command=command)
                _record(output, "exit", returncode=result)
            elif cancel_signal is not None and result != 128 + cancel_signal:
                result = 128 + cancel_signal
                _record(output, "cancel", phase="forwarding", signal=cancel_signal, command=command)
                _record(output, "exit", returncode=result)
            if forwarder.error is not None:
                _record(output, "forwarding-error", error=f"{type(forwarder.error).__name__}: {forwarder.error}")
                if result == 0:
                    result = 125
                    _record(output, "exit", returncode=result)
            for signum, handler in previous.items():
                signal.signal(signum, handler)
    return result


def _positive_seconds(value: str) -> float:
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("timeout-seconds must be finite and positive")
    return seconds


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout-seconds", required=True, type=_positive_seconds)
    parser.add_argument("--log-file", required=True, type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    command = options.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("a command is required after --")
    return supervise(command, timeout_seconds=options.timeout_seconds, log_file=options.log_file)


if __name__ == "__main__":
    raise SystemExit(main())
