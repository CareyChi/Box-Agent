"""User context controls composed with Box-Agent's native compaction engine."""

from __future__ import annotations

from dataclasses import dataclass, replace
import inspect
import json
from typing import Any

from .agent import AgentRunOptions
from .cli_settings import CLISettings
from .context_input import DefaultContextEngine
from .kernel.compact_engine import DefaultCompactEngine
from .kernel.context_engine import _local_message_tokens, context_text_counter, request_input_tokens
from .kernel.context_types import CompactionInput, CompactionOutcome, project_ordered_history
from .kernel.ports import CompactEnginePort
from .llm.capabilities import bound_context_token_limit, model_context_window
from .schema import Message
from .session_log import SessionLogReplayError, run_session_write
from .tools.engine.preparation import prepare_tools


@dataclass
class _ThresholdState:
    suspended: bool = False


class ControlledCompactEngine:
    def __init__(
        self, *, auto_compact: bool = True, compact_threshold: float | None = None,
        delegate: CompactEnginePort | None = None,
        policy_messages: tuple[Message, ...] | None = None,
        threshold_state: _ThresholdState | None = None,
    ) -> None:
        CLISettings(auto_compact=auto_compact, compact_threshold=compact_threshold)
        self.auto_compact = auto_compact
        self.compact_threshold = compact_threshold
        self.delegate = delegate or DefaultCompactEngine()
        self.policy_messages = policy_messages
        self.threshold_state = threshold_state or _ThresholdState()

    async def compact_if_needed(self, inputs: CompactionInput) -> CompactionOutcome:
        if self.auto_compact:
            from .agent_profiles import restore_policy_context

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


def refresh_context_limit(session: Any, native_limit: int | None = None) -> int:
    session._context_native_limit = (
        native_limit if native_limit is not None
        else bound_context_token_limit(session.session_llm or session.agent.llm, None)
    )
    budget = getattr(session, "context_policy", {}).get("token_budget")
    limit = min(session._context_native_limit, budget) if budget else session._context_native_limit
    if limit != session.agent.token_limit:
        session._context_threshold_state = _ThresholdState()
    session.agent.token_limit = limit
    return session.agent.token_limit


def configure_context(
    session: Any, *, auto_compact: bool = True,
    compact_threshold: float | None = None, token_budget: int | None = None,
) -> None:
    CLISettings(auto_compact=auto_compact, compact_threshold=compact_threshold, token_budget=token_budget)
    if session.turn_active or session.run_handle.is_active:
        raise RuntimeError("Change context settings after the active turn has finished")
    if not hasattr(session, "_context_native_limit"):
        session._context_native_limit = session.agent.token_limit
    policy = {
        "auto_compact": auto_compact, "compact_threshold": compact_threshold, "token_budget": token_budget,
    }
    if getattr(session, "context_policy", None) != policy:
        session._context_threshold_state = _ThresholdState()
    session.context_policy = policy
    refresh_context_limit(session, session._context_native_limit)


def context_run_options(session: Any, options: AgentRunOptions) -> AgentRunOptions:
    from .agent_profiles import current_policy_messages, profile_run_options

    options = profile_run_options(session, options)
    policy = getattr(session, "context_policy", {})
    required = current_policy_messages(session)
    profile_context = bool(required)
    if policy.get("auto_compact", True) and policy.get("compact_threshold") is None and not profile_context:
        return options
    delegate = options.compact_engine
    if delegate is None and options.kernel_services is not None:
        delegate = options.kernel_services.compact_engine
    engine = ControlledCompactEngine(
        auto_compact=policy.get("auto_compact", True), compact_threshold=policy.get("compact_threshold"),
        delegate=delegate, policy_messages=required,
        threshold_state=getattr(session, "_context_threshold_state", None),
    )
    session._context_threshold_state = engine.threshold_state
    services = options.kernel_services
    if services is not None:
        services = replace(services, compact_engine=engine)
    return replace(options, compact_engine=engine, kernel_services=services)


def _context(session: Any) -> tuple[DefaultContextEngine, Any]:
    agent = session.agent
    llm = session.session_llm or agent.llm
    context = DefaultContextEngine(
        system_prompt_projector=agent._project_system_prompt, image_context=agent.image_context,
        llm=llm, thinking_enabled=session.thinking_enabled,
        token_calibration=agent._context_token_calibration,
        compaction_state=agent._context_compaction_state, memory_owner=agent,
    )
    context.configure_run(skill_engine=agent.skill_runtime, session_store=agent.session_log)
    context.bind_memory(session.memory_manager)
    context.bind_history(agent.messages)
    context.prepared_tools = prepare_tools(agent.tools.values(), tool_exposure=agent.mcp_tool_exposure)
    context._token_limit = agent.token_limit
    return context, llm


def context_status(session: Any) -> dict[str, Any]:
    context, llm = _context(session)
    agent = session.agent
    estimated = request_input_tokens(
        context.project_history(agent.messages), context.prepared_tools.definitions,
        llm=llm, calibration=agent._context_token_calibration,
    )
    policy = getattr(session, "context_policy", {})
    latest_usage = next((message.usage for message in reversed(agent.messages) if message.usage is not None), None)
    return {
        "estimated_tokens": estimated, "input_limit": agent.token_limit,
        "context_window": model_context_window(llm), "utilization": estimated / agent.token_limit,
        "messages": len(agent.messages), "auto_compact": policy.get("auto_compact", True),
        "threshold": policy.get("compact_threshold"), "token_budget": policy.get("token_budget"),
        "trigger_tokens": int(agent.token_limit * (policy.get("compact_threshold") or 1)),
        "usage": latest_usage.reported_usage() if latest_usage else None,
    }


def context_breakdown(session: Any) -> dict[str, int]:
    """按类别做本地估算：系统提示词、工具定义、消息，以及自动压缩预留、空闲与上限。

    三类之和即已用 token；自动压缩预留是上限中超出压缩触发线的部分，空闲是触发线以内的余量。
    已用超过触发线时预留只取上限的剩余部分、空闲为 0，五类之和等于上限与已用中的较大者（ui.md §5.5）。
    """

    context, llm = _context(session)
    agent = session.agent
    projected = context.project_history(agent.messages)
    count_text = context_text_counter(llm)
    system = [message for message in projected if message.role == "system"]
    history = [message for message in projected if message.role != "system"]
    definitions = context.prepared_tools.definitions
    system_tokens = sum(_local_message_tokens(message, count_text) for message in system)
    message_tokens = sum(_local_message_tokens(message, count_text) for message in history)
    tool_tokens = (
        count_text(json.dumps([tool.to_openai_schema() for tool in definitions], ensure_ascii=False, default=str))
        if definitions else 0
    )
    limit = agent.token_limit
    policy = getattr(session, "context_policy", {})
    threshold = policy.get("compact_threshold") if policy.get("auto_compact", True) else None
    trigger = int(limit * threshold) if threshold is not None else limit
    used = system_tokens + tool_tokens + message_tokens
    return {
        "input_limit": limit,
        "system_prompt": system_tokens,
        "tool_definitions": tool_tokens,
        "messages": message_tokens,
        "auto_compact_reserve": max(0, limit - max(used, trigger)),
        "free": max(0, trigger - used),
    }


async def compact_session(session: Any, *, instructions: str = "") -> dict[str, Any]:
    if session.turn_active or session.run_handle.is_active:
        raise RuntimeError("Finish the active turn before compacting")
    if not isinstance(instructions, str):
        raise ValueError("Compaction instructions must be text")
    agent, log = session.agent, session.agent.session_log
    session.turn_active = True
    started = False
    turn = log.next_turn_number() if log is not None else 1
    original_system = agent.messages[0]

    def checkpoint() -> None:
        if log is not None:
            log.append_unlogged_messages(agent.messages[1:], turn=turn, step=0)
            log.flush()

    def before_summary(estimated: int) -> None:
        nonlocal started
        if log is not None:
            log.append("compaction/start", {
                "format": 2, "turn": turn, "step": 0,
                "estimatedBefore": estimated, "tokenLimit": agent.token_limit, "trigger": "manual",
            })
            log.flush()
        started = True

    def finish_failed(error: str) -> None:
        nonlocal started
        if started and log is not None:
            log.append("compaction/end", {
                "format": 2, "turn": turn, "step": 0, "mode": "error", "error": error,
            })
            log.flush()
        started = False

    try:
        await run_session_write(log, checkpoint)
        context, llm = _context(session)
        effective = project_ordered_history(agent.messages, context.project_history)

        def summary_projector(history: list[Message], summary_llm: Any) -> list[Message]:
            projected = context.prepare_summary(history, summary_llm)
            if instructions.strip():
                tail = projected[-1]
                projected = [*projected[:-1], tail.model_copy(update={
                    "content": str(tail.content) + "\n\nAdditional preservation instructions:\n" + instructions.strip(),
                })]
            return projected

        async def compacted_projector(history: list[Message], *, max_skill_bodies: int | None = None) -> list[Message]:
            if agent.mcp_tool_exposure is not None and agent.mcp_tool_exposure.stable_prefix:
                history = agent.mcp_tool_exposure.restore_compacted_descriptions(history)
            return await context.acompact_history(
                agent.messages, history, token_limit=agent.token_limit,
                max_skill_bodies=max_skill_bodies, defer_skill_budget=True,
            )

        from .agent_profiles import current_policy_messages

        result = await ControlledCompactEngine(policy_messages=current_policy_messages(session)).compact_if_needed(CompactionInput(
            history=tuple(effective), durable_history=tuple(agent.messages), token_limit=agent.token_limit,
            llm=llm, summary_llm=session.summary_llm, tools=agent.tools, force=True,
            session_id=log.header["id"] if log is not None else "",
            session_log=log, before_summary=before_summary,
            estimate_tools={tool.name: tool for tool in context.prepared_tools.definitions},
            summary_tools=context.prepared_tools.definitions,
            summary_request_history=None if instructions.strip() else tuple(effective),
            main_request_history=tuple(effective),
            summary_input_token_limit=agent.token_limit, summary_projector=summary_projector,
            compacted_history_projector=compacted_projector,
            compaction_source_projector=context.compaction_source, calibration=agent._context_token_calibration,
        ))
        if result.messages is None or result.blocked:
            await run_session_write(log, finish_failed, result.error or "No valid compaction cut")
            raise RuntimeError(result.error or "The current conversation cannot be compacted within this budget")

        def commit() -> None:
            nonlocal started
            result.messages[0] = original_system
            if log is not None:
                if result.plan is None or tuple(message._surface_seq for message in agent.messages[1:]) != result.plan.source_seqs:
                    raise SessionLogReplayError("Compaction plan does not match live history")
                log.commit_compaction(result.plan, turn=turn, step=0)
                log.append("compaction/end", {
                    "format": 2, "turn": turn, "step": 0, "mode": result.mode,
                    "cutSeq": result.plan.cut_seq, "summaryInput": result.summary_input,
                    "summaryOmitted": result.summary_omitted,
                    "estimatedBefore": result.estimated_before, "estimatedAfter": result.estimated_after,
                    "summaryRetries": result.summary_retries, "summaryPath": result.summary_path,
                    "summaryCalls": result.summary_calls,
                    "headTruncated": result.head_truncated, "degradation": result.degradation, "trigger": "manual",
                })
                log.flush()
                agent.messages[:] = [original_system, *log.replay().messages]
            else:
                agent.messages[:] = result.messages
            started = False
            agent._context_compaction_state.record()
            if agent.context_resource_ledger is not None:
                agent.context_resource_ledger.rotate_epoch()

        await run_session_write(log, commit)
        return {
            "before_tokens": result.estimated_before, "after_tokens": result.estimated_after,
            "mode": result.mode, "summary_calls": result.summary_calls,
        }
    except BaseException as error:
        if started:
            await run_session_write(log, finish_failed, str(error) or "Compaction cancelled")
        raise
    finally:
        session.turn_active = False
