"""只读汇总当前工作区的会话日志。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
from pathlib import Path

from .session_control import normalized_cwd
from .session_history import effective_events
from .session_log import default_session_root, project_history_messages


@dataclass(frozen=True)
class ModelTokens:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: ModelTokens) -> ModelTokens:
        return ModelTokens(self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens)


@dataclass(frozen=True)
class SessionStats:
    sessions: int
    messages: int
    tokens_by_model: dict[str, ModelTokens]
    active_days: int
    daily_tokens: dict[date, int]
    skipped: int


def _read_workspace_log(path: Path, cwd: str) -> tuple[dict, list[dict]] | None:
    with path.open("rb") as stream:
        header = json.loads(stream.readline())
        if (not isinstance(header, dict) or header.get("type") != "session"
                or not isinstance(header.get("id"), str) or not isinstance(header.get("cwd"), str)
                or type(header.get("createdAt")) is not int):
            raise ValueError("Invalid session header")
        if normalized_cwd(header["cwd"]) != cwd:
            return None
        events = []
        for seq, line in enumerate(stream):
            if not line.endswith(b"\n"):
                # 写入中的尾行尚未成为一条日志事件。
                break
            event = json.loads(line)
            if (not isinstance(event, dict) or event.get("seq") != seq
                    or not isinstance(event.get("type"), str) or not isinstance(event.get("data"), dict)
                    or type(event.get("time")) is not int):
                raise ValueError("Invalid session event")
            events.append(event)
    return header, events


def _local_day(timestamp_ms: int) -> date:
    return datetime.fromtimestamp(timestamp_ms / 1000).date()


def collect_session_stats(workspace: str | Path, *, home: str | Path | None = None) -> SessionStats:
    root = Path(home) / "sessions" if home is not None else default_session_root()
    cwd = normalized_cwd(workspace)
    today = date.today()
    daily = {today - timedelta(days=offset): 0 for offset in range(6, -1, -1)}
    active_days: set[date] = set()
    tokens_by_model: dict[str, ModelTokens] = defaultdict(ModelTokens)
    sessions = messages = skipped = 0
    for path in root.glob("*/session.jsonl"):
        try:
            loaded = _read_workspace_log(path, cwd)
            if loaded is None:
                continue
            header, events = loaded
            active = effective_events(events)
            history = project_history_messages(active)
            originals = {seq: message for seq, message, _ in history
                         if message.role in {"user", "assistant"} and message.source != "runtime"}
            timestamps = {seq: _local_day(events[seq]["time"]) for seq in originals}
            created = _local_day(header["createdAt"])
        except FileNotFoundError:
            continue
        except (ValueError, TypeError, KeyError, OverflowError, OSError):
            skipped += 1
            continue
        sessions += 1
        messages += len(originals)
        active_days.update(timestamps.values() or (created,))
        model = "unknown"
        for event in active:
            kind, data = event["type"], event["data"]
            if kind == "cli/metadata" and isinstance(data.get("model"), str):
                model = data["model"]
            elif kind == "request/header":
                header_data = data.get("header")
                cfg = header_data.get("config") if isinstance(header_data, dict) else None
                if isinstance(cfg, dict) and isinstance(cfg.get("model"), str):
                    model = cfg["model"]
            elif kind == "assistant/message" and (message := originals.get(event["seq"])) is not None:
                usage = message.usage
                if usage is not None:
                    tokens = ModelTokens(usage.prompt_tokens, usage.completion_tokens)
                    tokens_by_model[model] += tokens
                    day = timestamps[event["seq"]]
                    if day in daily:
                        daily[day] += tokens.input_tokens + tokens.output_tokens
    return SessionStats(sessions, messages, dict(tokens_by_model), len(active_days), daily, skipped)
