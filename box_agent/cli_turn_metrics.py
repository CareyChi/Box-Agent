"""交互终端的单轮生成速度、缓存用量和只读历史投影。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

from box_agent.llm.token_meter import observe_call_usage
from box_agent.schema import TokenUsage
from box_agent.session_log import SessionLog, run_session_write

_EVENT = "cli/turn-metrics"


def observe_turn_usage(log: SessionLog, session_id: str, turn_id: str):
    """在模型响应交给工具循环前落盘；不从累计计量反推单次用量。"""

    async def save(call_id: str, call_kind: str, usage: TokenUsage | None) -> None:
        # 旧用量字段缺省会读出 0。只导出本次响应实际具备的分量。
        if usage is None:
            usage = TokenUsage()
        fields = usage.model_fields_set
        data = {
            "schemaVersion": 1,
            "turn_id": turn_id,
            "call_id": call_id,
            "call_kind": call_kind,
            "input_tokens": usage.prompt_tokens if "prompt_tokens" in fields else None,
            "cached_input_tokens": (
                usage.cache_read_input_tokens if usage.cache_read_input_tokens_reported else None
            ),
            "cache_creation_input_tokens": (
                usage.cache_creation_input_tokens if "cache_creation_input_tokens" in fields else None
            ),
            "output_tokens": usage.completion_tokens if "completion_tokens" in fields else None,
        }

        def write() -> None:
            log.append("usage/call", data, ignorable=True)
            log.flush()

        await run_session_write(log, write)

    return observe_call_usage(session_id, turn_id, save)


@dataclass
class CacheUsage:
    """只对提供了命中数的输入计权；缺失和明确上报 0 是两种状态。"""

    cached: int = 0
    prompt: int = 0

    def add(self, usage: dict[str, Any]) -> None:
        cached, prompt = usage.get("cached_tokens"), usage.get("prompt_tokens")
        if type(cached) is int and type(prompt) is int and 0 <= cached <= prompt and prompt > 0:
            self.cached += cached
            self.prompt += prompt

    @property
    def percent(self) -> float | None:
        return self.cached / self.prompt * 100 if self.prompt else None


def _metrics(speed: int | None, percent: float | None, *, cache_label: str = "Cache") -> str:
    rate = str(speed) if speed is not None else "—"
    cache = f"{percent:.1f}%" if percent is not None else "—"
    return f"{rate} tok/s · {cache_label} {cache}"


@dataclass
class TurnMetrics:
    cache: CacheUsage = field(default_factory=CacheUsage)
    started: float | None = None
    tokens: int = 0
    seconds: float = 0.0

    def streaming(self, now: float) -> None:
        if self.started is None:
            self.started = now

    def finish_call(self, now: float, usage: dict[str, Any] | None) -> None:
        """流结束即停表，工具执行、等待审批以及下一请求的首包等待不进分母。"""
        tokens = (usage or {}).get("completion_tokens")
        if self.started is not None and now > self.started and type(tokens) is int and tokens > 0:
            self.tokens += tokens
            self.seconds += now - self.started
        self.started = None

    def speed(self, now: float, estimate: int = 0) -> int | None:
        seconds, tokens = self.seconds, self.tokens
        # 首帧刚到时不要把一整个缓冲块除以几微秒。
        if self.started is not None and estimate and now - self.started >= 0.1:
            seconds += now - self.started
            tokens += estimate
        return round(tokens / seconds) if seconds > 0 else None

    def live(self, now: float, estimate: int) -> str:
        speed = self.speed(now, estimate)
        if self.started is None and speed is None and not self.cache.prompt:
            return ""
        return _metrics(speed, self.cache.percent, cache_label="cache")


@dataclass(frozen=True)
class TurnRecord:
    """只保存展示所需的标量，不把完成行、用量或状态写入模型消息。"""

    verb: str
    duration: int
    at: str
    speed: int | None
    cached: int
    prompt: int

    def line(self) -> str:
        minutes, remainder = divmod(self.duration, 60)
        duration = f"{minutes}m {remainder}s" if minutes else f"{self.duration}s"
        line = f"✻ {self.verb} for {duration} · done {self.at}"
        if self.speed is not None or self.prompt:
            line += " · " + _metrics(self.speed, CacheUsage(self.cached, self.prompt).percent)
        return line

    @classmethod
    def parse(cls, data: dict[str, Any]) -> TurnRecord | None:
        # 日志可以来自导入；不回显任意字符串或失真的计数。
        if not isinstance(data, dict):
            return None
        try:
            record = cls(**data)
        except TypeError:
            return None
        if not (isinstance(record.verb, str) and re.fullmatch("[A-Za-z]{1,32}", record.verb)
                and isinstance(record.at, str) and re.fullmatch("(?:[01][0-9]|2[0-3]):[0-5][0-9]", record.at)
                and all(type(n) is int and 0 <= n < 2**63 for n in
                        (record.duration, record.cached, record.prompt,
                         record.speed if record.speed is not None else 0))
                and record.cached <= record.prompt):
            return None
        return record


async def save_turn_record(agent, start_seq: int, record: TurnRecord, *, completed: bool) -> None:
    """按本轮最后一条助手消息的日志序号绑定；中断只保留已发生的缓存统计。"""
    log = agent.session_log
    seq = None
    if completed:
        for message in reversed(agent.messages):
            if message.role == "assistant" and message.content and message.runtime_kind is None:
                if message._surface_seq is not None and message._surface_seq >= start_seq:
                    seq = message._surface_seq
                break
    if seq is None and not record.prompt:
        return

    def write() -> None:
        log.append(_EVENT, {"assistant_seq": seq, "record": asdict(record)}, ignorable=True)
        log.flush()

    await run_session_write(log, write)


def read_turn_records(log: SessionLog | None) -> tuple[CacheUsage, dict[int, TurnRecord]]:
    """按当前有效分支重建一次，不能按消息文本匹配或把历史当成新响应累计。"""
    totals = CacheUsage()
    by_message = {}
    if isinstance(log, SessionLog) and log.has_event_type(_EVENT):
        for event in log.events_of_type(_EVENT, active=True):
            data = event["data"]
            seq = data.get("assistant_seq")
            record = TurnRecord.parse(data.get("record"))
            if record is None:
                continue
            if seq is not None:
                if type(seq) is not int or not 0 <= seq < event["seq"] or seq in by_message:
                    continue
                by_message[seq] = record
            totals.cached += record.cached
            totals.prompt += record.prompt
    return totals, by_message
