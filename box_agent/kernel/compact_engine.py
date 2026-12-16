"""Replaceable compaction capability over the existing compression algorithm."""
from __future__ import annotations

from .context_engine import _maybe_summarize
from .context_types import CompactionInput, CompactionOutcome, ContinuationPolicy


class DefaultCompactEngine:
    """Preserve current summary, fallback, budgets and retained tool groups."""

    def __init__(self, *, continuation: ContinuationPolicy | None = None, follow_main: bool = False) -> None:
        self.continuation = continuation
        self.follow_main = follow_main

    async def compact_if_needed(self, inputs: CompactionInput) -> CompactionOutcome:
        required = ({"required_history_projector": inputs.required_history_projector}
                    if inputs.required_history_projector is not None else {})
        if self.continuation is not None:
            required["continuation"] = self.continuation
        if inputs.before_compact_async is not None:
            required["before_compact_async"] = inputs.before_compact_async
        if inputs.resource_ledger is not None:
            required.update(resource_ledger=inputs.resource_ledger, resource_store=inputs.resource_store)
        if inputs.require_summary:
            required["require_summary"] = True
        if inputs.partial_turns is not None:
            required.update(partial_turns=inputs.partial_turns, partial_direction=inputs.partial_direction)
        if inputs.summary_focus:
            required["summary_focus"] = inputs.summary_focus
        if self.follow_main and (inputs.summary_llm is None or inputs.summary_llm is inputs.llm):
            # 从执行本轮的调用绑定取值，包含调用级覆盖和供应商的实际默认档位。
            required["summary_thinking_enabled"] = inputs.thinking_enabled
        return await _maybe_summarize(
            inputs.llm, list(inputs.history), inputs.token_limit,
            inputs.api_total_tokens, inputs.skip_check, inputs.session_id,
            turn_id=inputs.turn_id, title=inputs.title,
            api_prompt_tokens=inputs.api_prompt_tokens, tools=inputs.tools,
            summary_llm=inputs.summary_llm,
            before_summary=inputs.before_summary, session_log=inputs.session_log,
            force=inputs.force, estimate_tools=inputs.estimate_tools,
            summary_input_token_limit=inputs.summary_input_token_limit,
            summary_projector=inputs.summary_projector,
            request_headroom_tokens=inputs.request_headroom_tokens,
            compacted_history_projector=inputs.compacted_history_projector,
            compaction_source_projector=inputs.compaction_source_projector,
            calibration=inputs.calibration,
            summary_tools=inputs.summary_tools,
            summary_request_history=inputs.summary_request_history,
            durable_history=inputs.durable_history,
            rejected_request_input=inputs.rejected_request_input, main_request_history=inputs.main_request_history,
            allow_resource_shedding=inputs.allow_resource_shedding,
            **required,
        )
