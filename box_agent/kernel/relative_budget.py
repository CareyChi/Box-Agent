"""Explicit relative budget for verified terminal foreground routes."""

from dataclasses import dataclass

from .context_engine import REQUEST_INPUT_HEADROOM_TOKENS, _counting_identity
from ..llm.capabilities import model_context_window


@dataclass(frozen=True)
class RelativeContextBudget:
    window: int
    configured_input_limit: int | None = None
    route: tuple[str, str, str] | None = None
    known_window: int | None = None
    known_input_limit: int | None = None

    def matches(self, llm) -> bool:
        window = model_context_window(llm)
        output = getattr(llm, "max_output_tokens", None)
        return (self.route is not None and _counting_identity(llm) == self.route
                and window is not None and window >= self.window
                and type(output) is int and output > 0)

    def window_for(self, reported_window: int | None = None) -> int:
        return min(value for value in (self.window, self.known_window, reported_window) if value is not None)

    def output_room(self, input_tokens: int, reported_window: int | None = None) -> int:
        # 只保留真实窗与组包余量，软线不是请求硬上限。
        return max(0, self.window_for(reported_window)
                   - REQUEST_INPUT_HEADROOM_TOKENS - input_tokens)

    def summary_window(self, reported_window: int | None = None, reported_input_limit: int | None = None):
        provider_input_limit = min((cap for cap in (self.known_input_limit, reported_input_limit)
                                    if cap is not None), default=None)
        return self.route, self.window_for(reported_window), provider_input_limit

    def input_limit(self, reported_window: int | None = None, reported_input_limit: int | None = None) -> int:
        # 协议必须至少允许一个输出 token，不另设人为的输出或输入硬线。
        limit = self.output_room(0, reported_window) - 1
        for provider_limit in (self.known_input_limit, reported_input_limit):
            if provider_limit is not None:
                limit = min(limit, provider_limit - REQUEST_INPUT_HEADROOM_TOKENS)
        if self.configured_input_limit is not None:
            limit = min(limit, self.configured_input_limit)
        return limit

    def soft_limit(self, input_limit: int, reported_window: int | None = None) -> int:
        return min(self.window_for(reported_window) * 9 // 10, input_limit)
