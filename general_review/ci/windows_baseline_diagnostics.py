"""Bounded, output-only diagnostics for the opt-in Windows full baseline."""

from __future__ import annotations

import atexit
import faulthandler
from hashlib import sha256
import json
import os
import sys
import threading
from time import monotonic as _monotonic

import pytest


HEARTBEAT_SECONDS = 120.0
MAX_ACTIVE_NODES = 8
MAX_NODE_CHARS = 300
MAX_WORKER_CHARS = 64
MAX_FAILURE_SUMMARY_CHARS = 1000
_OUTPUT_FD = pytest.StashKey[int]()
_PREFIX = "[windows-baseline] "


def _node_label(nodeid: str) -> str:
    label = " ".join(nodeid.splitlines())
    if len(label) <= MAX_NODE_CHARS:
        return label
    suffix = "...#" + sha256(nodeid.encode("utf-8", errors="replace")).hexdigest()[:16]
    return label[:MAX_NODE_CHARS - len(suffix)] + suffix


class _Monitor:
    def __init__(self, fd: int, worker: str, *, interval: float = HEARTBEAT_SECONDS):
        self.fd = fd
        self.worker = worker
        self.interval = interval
        self.stage = "configure"
        self.active: dict[str, dict] = {}
        self.workers: dict[str, str] = {}
        self.changed = _monotonic()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="windows-baseline-heartbeat", daemon=True)

    def start(self):
        self.emit("start")
        self._thread.start()

    def close(self):
        self._stop.set()
        self._thread.join(timeout=1)

    def set_stage(self, stage: str, *, announce: bool = False):
        with self._lock:
            self.stage = stage
            self.changed = _monotonic()
        if announce:
            self.emit("stage")

    def begin(self, nodeid: str, worker: str, phase: str):
        with self._lock:
            if len(self.active) < MAX_ACTIVE_NODES:
                self.active[nodeid] = {"node": _node_label(nodeid), "worker": worker,
                                       "phase": phase, "since": _monotonic()}
            self.changed = _monotonic()

    def phase(self, nodeid: str, phase: str, worker: str | None = None):
        with self._lock:
            entry = self.active.get(nodeid)
            if entry is not None:
                entry["phase"] = phase
                if worker is not None:
                    entry["worker"] = worker
            self.changed = _monotonic()

    def finish(self, nodeid: str):
        with self._lock:
            self.active.pop(nodeid, None)
            self.changed = _monotonic()

    def worker_state(self, worker: str, state: str):
        with self._lock:
            if worker in self.workers or len(self.workers) < MAX_ACTIVE_NODES:
                self.workers[worker] = state
            if state in {"finished", "error"}:
                self.active = {node: entry for node, entry in self.active.items()
                               if entry["worker"] != worker}
            self.changed = _monotonic()

    def snapshot(self):
        now = _monotonic()
        with self._lock:
            return {"worker": self.worker, "pid": os.getpid(), "stage": self.stage,
                    "idle_seconds": round(now - self.changed, 2), "workers": dict(self.workers),
                    "active": [{key: value for key, value in entry.items() if key != "since"}
                               | {"elapsed_seconds": round(now - entry["since"], 2)}
                               for entry in self.active.values()]}

    def _write(self, payload):
        text = "\n" + _PREFIX + json.dumps(payload, ensure_ascii=False) + "\n"
        os.write(self.fd, text.encode("utf-8", errors="replace"))

    def emit(self, event: str):
        snapshot = self.snapshot()
        active = snapshot.pop("active")
        self._write({"event": event, **snapshot, "active_count": len(active)})
        for entry in active:
            self._write({"event": "active", "observer": self.worker, **entry})
        return snapshot

    def failure(self, report, worker: str):
        crash = getattr(report.longrepr, "reprcrash", None)
        summary = crash.message if crash is not None else report.longreprtext
        summary = " ".join(summary.splitlines())
        if len(summary) > MAX_FAILURE_SUMMARY_CHARS:
            summary = summary[:MAX_FAILURE_SUMMARY_CHARS - 3] + "..."
        self._write({"event": "failure", "observer": self.worker,
                     "node": _node_label(report.nodeid), "phase": report.when,
                     "worker": worker[:MAX_WORKER_CHARS], "summary": summary})

    def _run(self):
        try:
            while not self._stop.wait(self.interval):
                snapshot = self.emit("heartbeat")
                if snapshot["idle_seconds"] >= self.interval:
                    self._write({"event": "stack", "worker": self.worker, "stage": snapshot["stage"]})
                    faulthandler.dump_traceback(file=self.fd, all_threads=True)
        finally:
            os.close(self.fd)


class _Hooks:
    def __init__(self, monitor: _Monitor, *, remote_controller: bool):
        self.monitor = monitor
        self.remote_controller = remote_controller

    def pytest_sessionstart(self):
        self.monitor.set_stage("collection")

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtestloop(self):
        self.monitor.set_stage("running")
        try:
            return (yield)
        finally:
            self.monitor.set_stage("runtest-exit", announce=True)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_protocol(self, item):
        if self.remote_controller:
            return (yield)
        self.monitor.begin(item.nodeid, self.monitor.worker, "protocol")
        try:
            return (yield)
        finally:
            self.monitor.finish(item.nodeid)

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item):
        self.monitor.phase(item.nodeid, "setup")

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_call(self, item):
        self.monitor.phase(item.nodeid, "call")

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_teardown(self, item):
        self.monitor.phase(item.nodeid, "teardown")

    def pytest_runtest_logstart(self, nodeid):
        if self.remote_controller:
            self.monitor.begin(nodeid, "unknown", "started")

    def pytest_runtest_logreport(self, report):
        if self.remote_controller:
            self.monitor.phase(report.nodeid, report.when + "-reported", getattr(report, "worker_id", None))
        if self.monitor.worker == "controller" and report.failed and report.when in {"setup", "call", "teardown"}:
            worker = getattr(report, "worker_id", "unknown" if self.remote_controller else self.monitor.worker)
            self.monitor.failure(report, worker)

    def pytest_runtest_logfinish(self, nodeid):
        if self.remote_controller:
            self.monitor.finish(nodeid)

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodeready(self, node):
        self.monitor.worker_state(node.gateway.id, "ready")

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node):
        self.monitor.worker_state(node.gateway.id, "collected")

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        self.monitor.worker_state(node.gateway.id, "finished" if error is None else "error")

    @pytest.hookimpl(optionalhook=True)
    def pytest_handlecrashitem(self, crashitem):
        self.monitor.finish(crashitem)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_sessionfinish(self):
        self.monitor.set_stage("sessionfinish", announce=True)
        try:
            return (yield)
        finally:
            self.monitor.set_stage("sessionfinish-exit", announce=True)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_unconfigure(self):
        self.monitor.set_stage("unconfigure", announce=True)
        try:
            return (yield)
        finally:
            self.monitor.set_stage("pytest-return", announce=True)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_load_initial_conftests(early_config):
    # execnet preserves stderr on another FD before redirecting Windows fd 2 to NUL.
    early_config.stash[_OUTPUT_FD] = os.dup(sys.stderr.fileno())
    return (yield)


def pytest_configure(config):
    worker_input = getattr(config, "workerinput", None)
    worker = worker_input["workerid"] if worker_input is not None else "controller"
    monitor = _Monitor(config.stash[_OUTPUT_FD], worker, interval=HEARTBEAT_SECONDS)
    config.pluginmanager.register(_Hooks(monitor, remote_controller=(
        worker_input is None and bool(config.getoption("numprocesses", default=0)))),
        "windows-baseline-monitor")
    monitor.start()
    # Keep reporting during pytest cleanup and Python's non-daemon thread join.
    atexit.register(monitor.close)
