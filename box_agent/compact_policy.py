"""Call-local controls around the existing compaction algorithm."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
import inspect

from .kernel.compact_engine import DefaultCompactEngine
from .kernel.context_engine import request_input_tokens
from .kernel.context_types import CompactionInput, CompactionOutcome
from .kernel.ports import CompactEnginePort
from .kernel.relative_budget import RelativeContextBudget
from .schema import Message


@dataclass
class ThresholdState:
    suspended: bool = False
    relative_pending: bool = False


def compaction_trigger_tokens(input_limit: int, ratio: float) -> int:
    """显式提前压缩与页脚共用取整方式。"""
    return max(1, int(input_limit * ratio))


class ControlledCompactEngine:
    def __init__(
        self, *, auto_compact: bool = True, compact_threshold: float | None = None,
        delegate: CompactEnginePort | None = None,
        policy_messages: tuple[Message, ...] | None = None,
        threshold_state: ThresholdState | None = None,
        compact_mode: str = "normal",
        summary_model: str | None = None,
        stage_terminal_automatic: bool = False,
        relative_budget: RelativeContextBudget | None = None,
        relative_user_boundary: bool = True,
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
        self.relative_budget = relative_budget
        self.relative_reported_window: int | None = None
        self.relative_reported_input_limit: int | None = None
        self.relative_soft_attempted = False
        self.relative_first_projection = relative_user_boundary
        # 自定义引擎仍由宿主负责；内置引擎区分摘要来源和内容策略。
        if delegate is None or type(delegate) is DefaultCompactEngine:
            from .compact_strategies import continuation_policy, local_continuation_policy

            continuation = delegate.continuation if delegate is not None else None
            if summary_model == "local":
                continuation = local_continuation_policy(compact_mode)
            elif compact_mode != "normal":
                continuation = continuation_policy(compact_mode)
            if summary_model is not None or compact_mode != "normal":
                delegate = DefaultCompactEngine(continuation=continuation, follow_main=summary_model == "session")
        self.delegate = delegate or DefaultCompactEngine()
        self.policy_messages = policy_messages
        self.threshold_state = threshold_state or ThresholdState()
        self.terminal_meter: tuple[int, int] | None = None

    def observe_terminal_input(self, estimated: int, limit: int) -> None:
        """记录内核本次完整请求预检的统计口径；不修改判定或投影。"""
        self.terminal_meter = estimated, limit

    def observe_reprepared_terminal_input(
        self, estimated: int, request_limit: int, *, has_model_response: bool,
        history_limit: Callable[[], int], count_threshold_input: Callable[[], int],
    ) -> None:
        """重投影后更新阈值和用量，不再触发第二次压缩。"""
        self.observe_terminal_input(estimated, request_limit)
        if self.relative_budget is not None:
            if self.auto_compact:
                soft = self.relative_budget.soft_limit(request_limit, self.relative_reported_window)
                if self.relative_soft_attempted:
                    self.relative_soft_attempted = False
                    self.threshold_state.relative_pending = estimated >= soft
                    if estimated >= soft:
                        self.threshold_state.suspended = True
                if not self.threshold_state.suspended or estimated < soft:
                    self.observe_terminal_input(estimated, soft)
            return
        if self.auto_compact and self.compact_threshold is not None and has_model_response:
            trigger = compaction_trigger_tokens(history_limit(), self.compact_threshold)
            estimate = count_threshold_input()
            if not self.threshold_state.suspended or estimate < trigger:
                self.observe_terminal_input(estimate, trigger)

    def observe_terminal_output(self, total: int) -> None:
        """只标记已完成请求积累的用量，不在流中或空闲时发起压缩。"""
        budget = self.relative_budget
        if budget is not None and self.auto_compact and total >= budget.soft_limit(
            budget.input_limit(self.relative_reported_window, self.relative_reported_input_limit),
            self.relative_reported_window,
        ):
            self.threshold_state.relative_pending = True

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
            relative = self.relative_budget if self.terminal_meter is not None else None
            if relative is not None or self.compact_threshold is not None:
                if relative is not None:
                    estimate, effective_input_limit = self.terminal_meter
                    trigger = relative.soft_limit(effective_input_limit, self.relative_reported_window)
                    deferred_due = self.relative_first_projection and self.threshold_state.relative_pending
                    self.relative_first_projection = False
                    self.threshold_state.relative_pending = estimate >= trigger
                else:
                    deferred_due = True
                    estimate = request_input_tokens(
                        list(inputs.main_request_history or inputs.history),
                        inputs.estimate_tools if inputs.estimate_tools is not None else inputs.tools,
                        llm=inputs.llm, calibration=inputs.calibration,
                    )
                    trigger = compaction_trigger_tokens(inputs.token_limit, self.compact_threshold)
                if estimate < trigger:
                    self.threshold_state.suspended = False
                eligible = (
                    not inputs.force and (inputs.skip_check or estimate < inputs.token_limit)
                    and not self.threshold_state.suspended
                    and any(message.is_model_response for message in inputs.history)
                )
                meter_uses_soft = eligible or (relative is not None and not inputs.force
                                               and not self.threshold_state.suspended)
                if meter_uses_soft and self.stage_terminal_automatic and self.terminal_meter is not None:
                    self.observe_terminal_input(estimate, trigger)
                early = eligible and deferred_due and estimate >= trigger
                if early:
                    self.relative_soft_attempted = relative is not None
                    inputs = replace(inputs, force=True, skip_check=False)
            result = await self.delegate.compact_if_needed(inputs)
            if early:
                self.threshold_state.suspended = result.messages is None or result.estimated_after >= trigger
                if (relative is not None and self.threshold_state.suspended and self.terminal_meter is not None):
                    self.observe_terminal_input(estimate, effective_input_limit)
                optional_rejection = (relative is not None and result.blocked and result.provider_error is None
                                      and estimate <= effective_input_limit)
                if (optional_rejection or (can_retain_original and result.messages is not None
                        and (result.blocked or result.estimated_after >= result.estimated_before))):
                    self.threshold_state.suspended = True
                    return replace(
                        result, messages=None, plan=None, mode="none", still_over_limit=None,
                        error="Early compaction did not reduce context; the original request still fits its budget.",
                    )
            return result
        if self.relative_budget is not None and self.terminal_meter is not None:
            estimate, input_limit = self.terminal_meter
            exceeds_budget = estimate > input_limit
        else:
            estimate = request_input_tokens(
                list(inputs.main_request_history or inputs.history),
                inputs.estimate_tools if inputs.estimate_tools is not None else inputs.tools,
                llm=inputs.llm, calibration=inputs.calibration,
            )
            exceeds_budget = estimate >= inputs.token_limit
        if inputs.force or exceeds_budget:
            return CompactionOutcome(
                None, estimate, estimate, mode="blocked", error_code="AUTO_COMPACT_DISABLED",
                error="Automatic compaction is disabled. Run /compact or enable /compact auto on before continuing.",
                trigger_source="user_policy",
            )
        return CompactionOutcome(None, estimate, estimate)
