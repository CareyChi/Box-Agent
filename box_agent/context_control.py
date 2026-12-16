"""User context controls composed with Box-Agent's native compaction engine."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
import asyncio
import json
from typing import Any, Literal

from .agent import AgentRunOptions
from .cli_settings import CLISettings, CompactMode, SummaryModel
from .context_input import DefaultContextEngine
from .compact_policy import ControlledCompactEngine, ThresholdState as _ThresholdState, compaction_trigger_tokens
from .kernel.context_engine import (
    _is_real_user_message, _local_message_tokens, _summary_observer, context_text_counter, partial_compaction_boundary,
    request_input_tokens, observe_summary_window,
)
from .kernel.context_types import CompactionInput, project_ordered_history
from .kernel.relative_budget import RelativeContextBudget
from .llm.capabilities import bound_context_token_limit, model_context_window
from .schema import Message
from .session_history import effective_events
from .session_log import SessionLogReplayError, run_session_write
from .terminal_context_window import TerminalWindow, bind_terminal_window, persist_window
from .tools.engine.preparation import prepare_tools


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


def activate_terminal_window(session: Any, window: TerminalWindow) -> None:
    """下一轮使用新档位推导的安全预算，不修改会话历史或 /context 的额外限制。"""
    native_limit = window.input_limit
    bind_terminal_window(session, window)
    refresh_context_limit(session, native_limit)


def autocompact_options(session: Any) -> dict[str, Any]:
    """返回当前路由的模型上限、有效窗口、自动值与手动候选，不在渲染路径做 I/O。"""
    from .terminal_models import current_window

    window = getattr(session, "_terminal_window", None) or current_window(session)
    return window.options()


async def set_autocompact_window(session: Any, window: int | None) -> dict[str, Any]:
    """None 清除本模型的手动值；提交前校验后端能力和会话状态。"""
    from .session_control import session_configuration_change
    from .terminal_models import current_window

    async with session_configuration_change(session):
        current = current_window(session)
        if window is not None and (type(window) is not int or window not in current.options()["choices"]):
            raise ValueError("Select an available auto-compact window for the current model")
        selected = replace(current, selection=window)

        def activate() -> None:
            if current != current_window(session):
                raise RuntimeError("Model or context window changed; reopen /autocompact")
            activate_terminal_window(session, selected)

        await persist_window(session, current, window, activate)
        return selected.options()


def configure_context(
    session: Any, *, auto_compact: bool = True,
    compact_threshold: float | None = None, token_budget: int | None = None,
    compact_mode: CompactMode | None = None, before_bind: Callable[[], None] | None = None,
) -> None:
    policy: dict[str, Any] = {
        "auto_compact": auto_compact, "compact_threshold": compact_threshold, "token_budget": token_budget,
    }
    # Agent 切换只调整阈值等策略，保留终端选择；非终端调用不引入额外默认值。
    if compact_mode is None:
        compact_mode = getattr(session, "context_policy", {}).get("compact_mode")
    if compact_mode is not None:
        policy["compact_mode"] = compact_mode
    CLISettings(**policy)
    if session.turn_active or session.run_handle.is_active:
        raise RuntimeError("Change context settings after the active turn has finished")
    if before_bind is not None:
        before_bind()
    if not hasattr(session, "_context_native_limit"):
        session._context_native_limit = session.agent.token_limit
    if getattr(session, "context_policy", None) != policy:
        session._context_threshold_state = _ThresholdState()
    session.context_policy = policy
    refresh_context_limit(session, session._context_native_limit)


@contextmanager
def observe_summary_requests(session_id: str, turn_id: str, notify: Callable[[bool], None]) -> Iterator[None]:
    """运行任务继承当前回合的观察者，调用方退出作用域即还原。"""

    token = _summary_observer.set((session_id, turn_id, notify))
    try:
        yield
    finally:
        _summary_observer.reset(token)


def _terminal_summary_model(session: Any) -> SummaryModel | None:
    settings = getattr(session, "_terminal_settings", None)
    return getattr(settings, "summary_model", "session") if settings is not None else None


def terminal_relative_budget(session: Any) -> tuple[RelativeContextBudget | None, str | None]:
    """按当前 CLI 窗口确定软线；单次出站的硬限制仍受客户端能力和真实容量约束。"""
    settings = getattr(session, "_terminal_settings", None)
    if settings is None or getattr(settings, "conservative_compaction_reserve", False):
        return None, None
    policy = getattr(session, "context_policy", {})
    if policy.get("compact_threshold") is not None:
        return None, "已指定 compact_threshold"
    from .kernel.context_engine import _counting_identity, accepts_request_output_tokens

    llm = getattr(session, "session_llm", None)
    window = getattr(session, "_terminal_window", None)
    if not accepts_request_output_tokens(llm, allow_kwargs=False):
        return None, "该客户端不支持逐请求设置输出上限"
    declared_window = model_context_window(llm)
    physical_window = getattr(window, "maximum", None)
    if declared_window is None or type(physical_window) is not int or physical_window < window.window:
        return None, "缺少可用的模型窗口"
    maximum = getattr(llm, "max_output_tokens", None)
    if type(maximum) is not int or maximum <= 0:
        return None, "缺少可用的输出上限"
    route = _counting_identity(llm)
    previous = getattr(session, "_terminal_compact_engine", None)
    old = getattr(previous, "relative_budget", None)
    known_window, known_input_limit = getattr(session, "_relative_manual_summary_limits", {}).get(route, (None, None))
    if route is not None and old is not None and old.route == route:
        known_window = min((value for value in (known_window, old.known_window, previous.relative_reported_window)
                            if value is not None), default=None)
        known_input_limit = min((value for value in (known_input_limit, old.known_input_limit,
                                                   previous.relative_reported_input_limit)
                                 if value is not None), default=None)
    # 传统 Anthropic 思考协议要求至少 1024 思考 + 1024 输出；不能把上限收窄至 1。
    thinking = (getattr(llm, "provider", None) == "anthropic" and getattr(session, "thinking_enabled", False)
                and getattr(llm, "reasoning_effort", None) != "fast")
    budget = RelativeContextBudget(
        min(window.window, declared_window), configured_input_limit=policy.get("token_budget"),
        route=route, known_window=known_window, known_input_limit=known_input_limit,
        minimum_output_tokens=2048 if thinking else 1,
        unpinned_client=getattr(llm, "_delegate", llm) if route is None else None,
    )
    return budget, None


def context_run_options(session: Any, options: AgentRunOptions) -> AgentRunOptions:
    from .agent_profiles import current_policy_messages, profile_run_options

    options = profile_run_options(session, options)
    policy = getattr(session, "context_policy", {})
    required = current_policy_messages(session)
    profile_context = bool(required)
    mode = policy.get("compact_mode", "normal")
    terminal = (getattr(session, "_terminal_settings", None) is not None
                and options.initial_context_transition is None)
    services = options.kernel_services
    implicit_summary = getattr(session, "_terminal_implicit_summary_llm", None)
    if terminal and implicit_summary is not None:
        # 普通运行使用当前端到端绑定。仅忽略由终端保留的旧路由，显式摘要客户端不变。
        if services is not None and services.summary_llm is implicit_summary:
            services = replace(services, summary_llm=None)
        options = replace(options, kernel_services=services,
                          summary_llm=None if options.summary_llm is implicit_summary else options.summary_llm)
    if not terminal and hasattr(session, "_terminal_compact_engine"):
        # 模型切换的首轮过渡没有终端阈值观测器，不能复用上一轮的请求数据。
        session._terminal_compact_engine = None
    if (not terminal and mode == "normal" and policy.get("auto_compact", True)
            and policy.get("compact_threshold") is None and not profile_context):
        return options
    delegate = options.compact_engine
    if delegate is None and options.kernel_services is not None:
        delegate = options.kernel_services.compact_engine
    relative = terminal_relative_budget(session)[0] if terminal else None
    last_engine = getattr(session, "_terminal_compact_engine", None)
    threshold_state = getattr(session, "_context_threshold_state", None)
    if last_engine is not None:
        old = last_engine.relative_budget
        if bool(old) != bool(relative) or (relative is not None and (
            old.window != relative.window or not old.matches(session.session_llm)
        )):
            # 一次已完成响应的越线信号不能穿透模型切换、窗口变更或预算模式切换。
            threshold_state = None
    engine = ControlledCompactEngine(
        auto_compact=policy.get("auto_compact", True), compact_threshold=policy.get("compact_threshold"),
        delegate=delegate, policy_messages=required, compact_mode=mode,
        threshold_state=threshold_state,
        stage_terminal_automatic=terminal,
        summary_model=_terminal_summary_model(session) if terminal else None,
        relative_budget=relative,
    )
    session._context_threshold_state = engine.threshold_state
    if terminal:
        session._terminal_compact_engine = engine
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


def _context_limits(session: Any, estimated: int, budget: RelativeContextBudget | None) -> tuple[int, int]:
    """同一投影下 /context、/compact 状态与页脚共用请求上限和触发线。"""
    policy = getattr(session, "context_policy", {})
    if budget is None:
        limit = session.agent.token_limit
        return limit, max(1, int(limit * (policy.get("compact_threshold") or 1)))
    limit = max(0, budget.input_limit())
    trigger = budget.soft_limit(limit)
    state = getattr(session, "_context_threshold_state", None)
    if not policy.get("auto_compact", True) or (estimated >= trigger and getattr(state, "suspended", False)):
        trigger = limit
    return limit, trigger


def context_status(session: Any) -> dict[str, Any]:
    context, llm = _context(session)
    agent = session.agent
    estimated = request_input_tokens(
        context.project_history(agent.messages), context.prepared_tools.definitions,
        llm=llm, calibration=agent._context_token_calibration,
    )
    policy = getattr(session, "context_policy", {})
    latest_usage = next((message.usage for message in reversed(agent.messages) if message.usage is not None), None)
    window = getattr(session, "_terminal_window", None)
    limit, trigger = _context_limits(session, estimated, terminal_relative_budget(session)[0])
    return {
        "estimated_tokens": estimated, "input_limit": limit,
        "context_window": window.window if window else model_context_window(llm),
        **({"maximum_window": window.maximum} if window else {}),
        "utilization": estimated / (window.window if window else agent.token_limit),
        "messages": len(agent.messages), "auto_compact": policy.get("auto_compact", True),
        "threshold": policy.get("compact_threshold"), "token_budget": policy.get("token_budget"),
        "trigger_tokens": trigger,
        "usage": latest_usage.reported_usage() if latest_usage else None,
    }


def terminal_context_meter(session: Any, estimated: int) -> tuple[int, int] | None:
    """使用当前请求实测预算；空闲时只显示已声明窗口或显式输入预算。"""
    # /compact 也会标记 turn_active，但它没有可复用的上一轮主请求投影。
    if getattr(session, "_active_run_task", None) is not None:
        engine = getattr(session, "_terminal_compact_engine", None)
        if engine is not None and engine.terminal_meter is not None:
            return engine.terminal_meter

    agent = session.agent
    llm = getattr(session, "session_llm", None) or getattr(agent, "llm", None)
    policy = getattr(session, "context_policy", {})
    if (getattr(session, "_terminal_window", None) is None and model_context_window(llm) is None
            and policy.get("token_budget") is None):
        return None
    budget, _ = terminal_relative_budget(session)
    if budget is not None:
        return estimated, _context_limits(session, estimated, budget)[1]
    limit = bound_context_token_limit(llm, agent.token_limit)
    ratio = policy.get("compact_threshold")
    if ratio is not None and policy.get("auto_compact", True) and any(
        message.is_model_response for message in agent.messages
    ):
        trigger = compaction_trigger_tokens(limit, ratio)
        if estimated < trigger or not getattr(getattr(session, "_context_threshold_state", None), "suspended", False):
            limit = trigger
    return estimated, limit


def context_breakdown(session: Any, *, details: Callable[..., None] | None = None) -> dict[str, int]:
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
    window = getattr(session, "_terminal_window", None)
    used = system_tokens + tool_tokens + message_tokens
    if window is not None:
        # 和请求与页脚复用同一份历史投影及服务商校准。分类是估算，取整余量留给消息。
        calibrated = request_input_tokens(projected, definitions, llm=llm, calibration=agent._context_token_calibration)
        system_tokens = system_tokens * calibrated // max(1, used)
        tool_tokens = tool_tokens * calibrated // max(1, used)
        message_tokens = calibrated - system_tokens - tool_tokens
        used = calibrated
    limit, trigger = _context_limits(session, used, terminal_relative_budget(session)[0])
    total = window.window if window is not None else limit
    if not getattr(session, "context_policy", {}).get("auto_compact", True):
        trigger = total
    result = {
        "input_limit": limit,
        "context_window": total,
        "system_prompt": system_tokens,
        "tool_definitions": tool_tokens,
        "messages": message_tokens,
        "auto_compact_reserve": max(0, total - max(used, trigger)),
        "free": max(0, trigger - used),
    }
    if details is not None:
        details(session, projected, definitions, count_text, result)
    return result


class _UnavailablePrompt(ValueError):
    """回合仍能回退，但提示已不在可摘要的上下文中。"""


def _partial_surface_turns(agent: Any, turns: int) -> int:
    """把回退菜单的回合倒序号换成内核使用的当前可见用户消息倒序号。"""
    if type(turns) is not int or turns < 1:
        raise ValueError("Compaction turns must be positive")
    log = agent.session_log
    events = list(log.events) if log is not None else []
    if not any(event["type"] == "turn/start" for event in events):
        return turns

    # 与回退菜单一致：一次 turn/start 只对应之前最后一条提示，! 命令本身不启动回合。
    prompts: list[int | None] = []
    pending = None
    for event in effective_events(events):
        if event["type"] == "user/message":
            data = event["data"]
            if data.get("source") == "runtime" or data.get("compaction_node") is not None:
                continue
            content = data.get("content")
            if isinstance(content, list):
                content = "".join(block.get("text", "") for block in content if isinstance(block, dict))
            if content:
                pending = event["seq"]
        elif event["type"] == "turn/start":
            prompts.append(pending)
            pending = None
    if turns > len(prompts):
        raise ValueError(f"Only {len(prompts)} turns are available to compact")

    # 摘要可能已替换旧节点。只认同一日志位置，不能按文本或剩余消息的序号猜测。
    target = prompts[-turns]
    sequences = log.surface_sequences(agent.messages[1:])
    if target is None or target not in sequences:
        raise _UnavailablePrompt("The selected prompt is no longer available in the current context")
    index = sequences.index(target) + 1
    if not _is_real_user_message(agent.messages[index]):
        raise _UnavailablePrompt("The selected turn has no user request to summarize")
    return sum(_is_real_user_message(message) for message in agent.messages[index:])


async def can_summarize_prompt(session: Any, turns: int) -> bool:
    """菜单与执行共用提示定位规则；具体方向的边界仍由内核校验。"""
    agent = session.agent
    try:
        await run_session_write(agent.session_log, _partial_surface_turns, agent, turns)
    except _UnavailablePrompt:
        return False
    return True


async def compact_session(
    session: Any, *, instructions: str = "", turns: int | None = None,
    direction: Literal["up_to", "from"] = "up_to",
) -> dict[str, Any]:
    if session.turn_active or session.run_handle.is_active:
        raise RuntimeError("Finish the active turn before compacting")
    if not isinstance(instructions, str):
        raise ValueError("Compaction instructions must be text")
    if _terminal_summary_model(session) == "session":
        from .terminal_models import ensure_terminal_request_model

        await ensure_terminal_request_model(session)
    session.turn_active = True
    try:
        if turns is not None:
            turns = await run_session_write(
                session.agent.session_log, _partial_surface_turns, session.agent, turns,
            )
        from .project_instructions import bind_project_instructions

        runtime = getattr(session, "project_instructions", None)
        budget, _ = terminal_relative_budget(session)
        bounds = budget.summary_window() if budget is not None else (None,)
        with observe_summary_window(*bounds) as limits:
            try:
                if runtime is None:
                    return await _compact_session(session, instructions=instructions, turns=turns, direction=direction)
                await runtime.snapshot_for_request()
                with bind_project_instructions(runtime):
                    return await _compact_session(session, instructions=instructions, turns=turns, direction=direction)
            finally:
                if limits is not None and (limits.reported_window is not None or limits.reported_input_limit is not None):
                    learned = getattr(session, "_relative_manual_summary_limits", {})
                    old_window, old_input = learned.get(limits.route, (None, None))
                    learned[limits.route] = (limits.reported_window or old_window,
                                              limits.reported_input_limit or old_input)
                    session._relative_manual_summary_limits = learned
    finally:
        session.turn_active = False


async def _compact_session(
    session: Any, *, instructions: str, turns: int | None, direction: Literal["up_to", "from"],
) -> dict[str, Any]:
    agent, log = session.agent, session.agent.session_log
    if turns is not None:
        # 日志表面不包含系统消息，区间右端不含在摘要中。
        boundary = partial_compaction_boundary(agent.messages, turns, direction) - 1
        start, stop = (0, boundary) if direction == "up_to" else (boundary, len(agent.messages) - 1)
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
        source_seqs = tuple(message._surface_seq for message in agent.messages[1:])

        summary_model = _terminal_summary_model(session)
        summary_llm = session.summary_llm
        if summary_model is not None and summary_llm is getattr(session, "_terminal_implicit_summary_llm", None):
            summary_llm = None
        # 和正常请求一样过滤已撤销的项目指令和旧身份的记忆；图片单独走摘要投影。
        share = summary_model == "session" and (summary_llm is None or summary_llm is llm)
        prefix = context._project_request_history(agent.messages) if share and turns is None else effective
        has_images = context.image_context is not None and bool(context.image_context.images)
        needs_projection = has_images if share else bool(instructions.strip())

        async def compacted_projector(history: list[Message], *, max_skill_bodies: int | None = None) -> list[Message]:
            if agent.mcp_tool_exposure is not None and agent.mcp_tool_exposure.stable_prefix:
                history = agent.mcp_tool_exposure.restore_compacted_descriptions(history)
            return await context.acompact_history(
                agent.messages, history, token_limit=agent.token_limit,
                max_skill_bodies=max_skill_bodies, defer_skill_budget=True,
            )

        from .agent_profiles import current_policy_messages

        command_hooks = getattr(session, "command_hooks", None)

        async def before_compact_async(payload):
            return await command_hooks.before_compact({**payload, "reason": "manual"})

        mode = getattr(session, "context_policy", {}).get("compact_mode", "normal")
        result = await ControlledCompactEngine(
            policy_messages=current_policy_messages(session), summary_model=summary_model,
            compact_mode=mode if turns is None else "normal",
        ).compact_if_needed(CompactionInput(
            history=tuple(effective), durable_history=tuple(agent.messages), token_limit=agent.token_limit,
            llm=llm, summary_llm=summary_llm, tools=agent.tools, force=True,
            thinking_enabled=session.thinking_enabled, partial_turns=turns, partial_direction=direction,
            summary_focus=instructions.strip(), allow_resource_shedding=not share and summary_model != "local",
            session_id=log.header["id"] if log is not None else getattr(agent, "session_id", ""),
            session_log=log, before_summary=before_summary,
            estimate_tools={tool.name: tool for tool in context.prepared_tools.definitions},
            summary_tools=context.prepared_tools.definitions,
            summary_request_history=None if needs_projection else tuple(prefix),
            main_request_history=tuple(prefix),
            summary_input_token_limit=agent.token_limit, summary_projector=context.prepare_summary,
            compacted_history_projector=compacted_projector,
            compaction_source_projector=context.compaction_source, calibration=agent._context_token_calibration,
            before_compact_async=before_compact_async if command_hooks is not None else None,
            resource_ledger=agent.context_resource_ledger, resource_store=agent.tool_result_storage,
            require_summary=True,
        ))
        if result.messages is None or result.blocked:
            await run_session_write(log, finish_failed, result.error or "No valid compaction cut")
            raise RuntimeError(result.error or "The current conversation cannot be compacted within this budget")

        unchanged = turns is None and result.estimated_after >= result.estimated_before
        if result.mode == "fallback" and (log is None or unchanged):
            raise RuntimeError("No valid summary was generated; the original context was kept.")
        if result.head_truncated and log is None:
            raise RuntimeError("The summary could not cover all messages; the original context was kept.")

        mode = "unchanged" if unchanged else result.mode
        after = result.estimated_before if unchanged else result.estimated_after
        committed = False

        def commit() -> None:
            nonlocal started, committed
            # 只有实际缩短上下文才替换会话。回退菜单的局部摘要按指定边界执行，不以节省为目标。
            if unchanged:
                if log is not None:
                    log.append("compaction/end", {
                        "format": 2, "turn": turn, "step": 0, "mode": mode, "trigger": "manual",
                        "estimatedBefore": result.estimated_before, "estimatedAfter": after,
                        "summaryCalls": result.summary_calls, "summaryPath": result.summary_path,
                    })
                    log.flush()
                started = False
                committed = True
                return
            result.messages[0] = original_system
            if log is not None:
                if tuple(message._surface_seq for message in agent.messages[1:]) != source_seqs:
                    raise SessionLogReplayError("Compaction plan does not match live history")
                if turns is None:
                    if result.plan is None or source_seqs != result.plan.source_seqs:
                        raise SessionLogReplayError("Compaction plan does not match live history")
                    log.commit_compaction(result.plan, turn=turn, step=0)
                else:
                    log._commit_partial_compaction(
                        result.messages[1:], source_seqs=source_seqs, start=start, stop=stop, turn=turn, step=0,
                    )
                log.append("compaction/end", {
                    "format": 2, "turn": turn, "step": 0, "mode": result.mode,
                    "cutSeq": result.plan.cut_seq if result.plan is not None else None, "summaryInput": result.summary_input,
                    "summaryOmitted": result.summary_omitted,
                    "estimatedBefore": result.estimated_before, "estimatedAfter": result.estimated_after,
                    "summaryRetries": result.summary_retries, "summaryPath": result.summary_path,
                    "summaryCalls": result.summary_calls,
                    "headTruncated": result.head_truncated, "degradation": result.degradation, "trigger": "manual",
                    **({"resource_shedding": result.resource_transform.metrics()}
                       if result.resource_transform is not None else {}),
                })
                log.flush()
                agent.messages[:] = [original_system, *log.replay().messages]
            else:
                agent.messages[:] = result.messages
            started = False
            session._context_threshold_state = _ThresholdState()
            agent._context_compaction_state.record()
            if agent.context_resource_ledger is not None:
                agent.context_resource_ledger.rotate_epoch()
            committed = True

        try:
            await run_session_write(log, commit)
        except asyncio.CancelledError:
            # 写锁等待仍可取消；落盘线程结束后补发的取消不能撤销已生效的摘要。
            if not committed:
                raise
        return {
            "before_tokens": result.estimated_before, "after_tokens": after,
            "mode": mode, "summary_calls": result.summary_calls,
            **({"head_truncated": True} if result.head_truncated and mode == "summary" else {}),
        }
    except BaseException as error:
        if started:
            await run_session_write(log, finish_failed, str(error) or "Compaction cancelled")
        raise
