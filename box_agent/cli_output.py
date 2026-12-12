"""Machine-readable terminal output built from the public run protocol."""

from __future__ import annotations

import json
import re
from typing import Any, TextIO

from box_agent.api import EventEnvelope, RunResult


class PlainTextStream:
    """Remove terminal styling from redirected or TERM=dumb output."""

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream

    def write(self, text: str) -> int:
        pattern = r"\x1b\[[0-9;:]*m" if self.stream.isatty() else r"\x1b\[[0-?]*[ -/]*[@-~]"
        self.stream.write(re.sub(pattern, "", text))
        return len(text)

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def isatty(self) -> bool:
        return self.stream.isatty()


class TextOutput:
    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        self.last_result: RunResult | None = None
        self.stream_input_done = False

    def start(self, **metadata) -> None:
        pass

    def event(self, envelope: EventEnvelope) -> None:
        pass

    def result(self, result: RunResult) -> None:
        self.last_result = result

    def error(self, message: str) -> None:
        pass

    def finish(self, *, exit_code: int, summary=None) -> None:
        if self.last_result is not None and self.last_result.final_content:
            self.stream.write(self.last_result.final_content.rstrip("\n") + "\n")
            self.stream.flush()


class MachineOutput:
    def __init__(self, format: str, stream: TextIO) -> None:
        if format not in {"json", "stream-json"}:
            raise ValueError(f"Unknown output format: {format}")
        self.format = format
        self.stream = stream
        self.last_result: RunResult | None = None
        self.session_id: str | None = None
        self._finished = False
        self._started = False
        self.stream_input_done = False
        self.task_summary: dict[str, Any] = {}

    def _write(self, value: dict[str, Any]) -> None:
        self.stream.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.stream.flush()

    def start(self, *, session_id: str, workspace: str, agent: str, model: str) -> None:
        self.session_id = session_id
        self._started = True
        if self.format == "stream-json":
            self._write({"type": "system", "subtype": "init", "session_id": session_id,
                         "workspace": workspace, "agent": agent, "model": model})

    def event(self, envelope: EventEnvelope) -> None:
        if self.format == "stream-json":
            self._write({"type": "event", "session_id": self.session_id, **envelope.to_dict()})

    def result(self, result: RunResult) -> None:
        self.last_result = result

    def error(self, message: str) -> None:
        if self.format == "stream-json":
            if not self._started:
                self._write({"type": "system", "subtype": "init", "session_id": self.session_id,
                             "status": "initialization_failed"})
                self._started = True
            self._write({"type": "error", "session_id": self.session_id, "error": message})

    def finish(self, *, exit_code: int, summary: dict[str, Any] | None = None) -> None:
        if self._finished:
            return
        self._finished = True
        result = self.last_result.to_dict() if self.last_result is not None else {
            "status": "error" if exit_code else "completed", "final_content": "",
        }
        self._write({"type": "result", "session_id": self.session_id,
                     **result, "exit_code": exit_code, **self.task_summary, **(summary or {})})

    def finish_turn(self, *, exit_code: int) -> None:
        self.finish(exit_code=exit_code)
        self._finished = False
        self.last_result = None
        self.task_summary = {}
