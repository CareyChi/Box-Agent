"""Call-local controls around the existing compaction algorithm."""

from __future__ import annotations

from dataclasses import dataclass, replace
import inspect

from .kernel.compact_engine import DefaultCompactEngine
from .kernel.context_engine import request_input_tokens
from .kernel.context_types import CompactionInput, CompactionOutcome
from .kernel.ports import CompactEnginePort
from .schema import Message


@dataclass
class ThresholdState:
    suspended: bool = False


class ControlledCompactEngine:
    def __init__(
        self, *, auto_compact: bool = True, compact_threshold: float | None = None,
        delegate: CompactEnginePort | None = None,
        policy_messages: tuple[Message, ...] | None = None,
        threshold_state: ThresholdState | None = None,
        compact_mode: str = "normal",
        stage_terminal_automatic: bool = False,
    ) -> None:
        if type(auto_compact) is not bool:
            raise ValueError("auto_compact must be a boolean")
        if compact_threshold is not None and (
            isinstance(compact_threshold, bool) or not isinstance(compact_threshold, (int, float))
            or not 0 < compact_threshold <= 1
        ):
            raise ValueError("compact_threshold must be a ratio greater than 0 and at most 1")
        self.auto_compact = auto_compact
        self.compact_threshold = compact_threshold
        self.stage_terminal_automatic = stage_terminal_automatic
        # 显式注册的第三方引擎与局部回退引擎保留自己的边界和策略。
        if compact_mode != "normal" and (delegate is None or type(delegate) is DefaultCompactEngine):
            from .compact_strategies import continuation_policy

            delegate = DefaultCompactEngine(continuation=continuation_policy(compact_mode))
        self.delegate = delegate or DefaultCompactEngine()
        self.policy_messages = policy_messages
        self.threshold_state = threshold_state or ThresholdState()

    async def compact_if_needed(self, inputs: CompactionInput) -> CompactionOutcome:
        if self.stage_terminal_automatic and not inputs.require_summary:
            # 首次出站的工具预算负责分页。自动压缩不原位改写已提供的历史读取证据。
            inputs = replace(inputs, allow_resource_shedding=False)
        if self.auto_compact:
            from .execution_profile import restore_policy_context

            selected = self.policy_messages
            if selected is None:
                selected = tuple({message.name: message for message in inputs.history
                                  if message.source == "runtime" and message.name in {
                                      "agent_profile", "execution_profile",
                                  }}.values())
            original_projector = inputs.required_history_projector
            can_retain_original = (
                original_projector is None
                and len(restore_policy_context(list(inputs.history), selected)) == len(inputs.history)
            )
            if selected:
                async def preserve_profile(history: list[Message]) -> list[Message]:
                    if original_projector is not None:
                        projected = original_projector(history)
                        history = await projected if inspect.isawaitable(projected) else projected
                    return restore_policy_context(history, selected, compacted=True)

                inputs = replace(inputs, required_history_projector=preserve_profile)
            early = False
            if self.compact_threshold is not None:
                estimate = request_input_tokens(
                    list(inputs.main_request_history or inputs.history),
                    inputs.estimate_tools if inputs.estimate_tools is not None else inputs.tools,
                    llm=inputs.llm, calibration=inputs.calibration,
                )
                trigger = max(1, int(inputs.token_limit * self.compact_threshold))
                if estimate < trigger:
                    self.threshold_state.suspended = False
                early = (not inputs.force and (inputs.skip_check or estimate < inputs.token_limit)
                         and estimate >= trigger and not self.threshold_state.suspended
                         and any(message.is_model_response for message in inputs.history))
                if early:
                    inputs = replace(inputs, force=True, skip_check=False)
            result = await self.delegate.compact_if_needed(inputs)
            if early:
                self.threshold_state.suspended = result.messages is None or result.estimated_after >= trigger
                if (can_retain_original and result.messages is not None
                        and (result.blocked or result.estimated_after >= result.estimated_before)):
                    self.threshold_state.suspended = True
                    return replace(
                        result, messages=None, plan=None, mode="none", still_over_limit=None,
                        error="Early compaction did not reduce context; the original request still fits its budget.",
                    )
            return result
        estimate = request_input_tokens(
            list(inputs.main_request_history or inputs.history),
            inputs.estimate_tools if inputs.estimate_tools is not None else inputs.tools,
            llm=inputs.llm, calibration=inputs.calibration,
        )
        if inputs.force or estimate >= inputs.token_limit:
            return CompactionOutcome(
                None, estimate, estimate, mode="blocked", error_code="AUTO_COMPACT_DISABLED",
                error="Automatic compaction is disabled. Run /compact or enable /compact auto on before continuing.",
                trigger_source="user_policy",
            )
        return CompactionOutcome(None, estimate, estimate)
