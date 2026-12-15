from contextlib import closing
from dataclasses import replace
import json

import pytest

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.context_control import (
    ControlledCompactEngine, compact_session, configure_context, context_breakdown, context_run_options,
    context_status, refresh_context_limit,
)
from box_agent.kernel.compact_engine import DefaultCompactEngine
from box_agent.kernel.context_engine import request_input_tokens
from box_agent.kernel.context_types import CompactionInput
from box_agent.kernel.tool_messages import validate_tool_history
from box_agent.schema import FunctionCall, Message, StreamEvent, ToolCall
from box_agent.session_log import SessionLog


class OfflineSummaryModel:
    context_window = 200_000
    max_output_tokens = 4_000
    model = "offline-fixed-fixture"
    summary_text = "<summary>Goal: preserve the Box-Agent identity. Changes: inspected evidence. Next: implement and verify.</summary>"
    continuation_text = "Verified continuation step completed."

    def __init__(self):
        self.requests = []

    @staticmethod
    def estimate_text_tokens(text):
        return (len(text) + 3) // 4

    async def generate_stream(self, messages, **kwargs):
        self.requests.append(([message.model_copy(deep=True) for message in messages], kwargs))
        text = self.summary_text if kwargs.get("call_kind") == "context_summary" else self.continuation_text
        yield StreamEvent(type="text", delta=text)
        yield StreamEvent(type="finish", finish_reason="stop")


def fixture_history():
    messages = [Message(role="system", content="Original Box-Agent identity and fixed protocol instructions.")]
    for index in range(14):
        messages.extend([
            Message(role="user", content=f"Inspect module {index}; preserve the original identity."),
            Message(role="assistant", content=f"Evidence for module {index}:\n" + "Existing behavior and source facts remain available in the session log.\n" * 100),
        ])
    messages.append(Message(role="user", content="Continue the implementation with the verified decisions."))
    return messages


def session_at(tmp_path, log=None):
    model = OfflineSummaryModel()
    agent = Agent(model, fixture_history()[0].content, [], token_limit=80_000, workspace_dir=str(tmp_path),
                  session_log=log, enable_builtin_tools=False)
    agent.messages[:] = fixture_history()
    return AgentSession(agent), model


def test_default_controls_keep_native_run_options_and_threshold(tmp_path):
    session, _ = session_at(tmp_path)
    options = session.agent.default_run_options()
    configure_context(session)
    assert context_run_options(session, options) is options
    assert session.agent.token_limit == 80_000
    assert context_status(session)["auto_compact"] is True


def test_budget_is_reversible_and_refreshes_after_model_switch(tmp_path):
    session, _ = session_at(tmp_path)
    configure_context(session, token_budget=40_000)
    assert session.agent.token_limit == 40_000
    refresh_context_limit(session, 20_000)
    assert session.agent.token_limit == 20_000
    configure_context(session)
    assert session.agent.token_limit == 20_000
    refresh_context_limit(session, 100_000)
    assert session.agent.token_limit == 100_000


async def test_disabled_auto_compaction_blocks_overflow_without_provider_call(tmp_path):
    session, model = session_at(tmp_path)
    configure_context(session, auto_compact=False, token_budget=1_000)
    options = context_run_options(session, session.agent.default_run_options())
    result = await options.compact_engine.compact_if_needed(CompactionInput(
        history=tuple(session.agent.messages), token_limit=1_000, llm=model,
    ))
    assert result.blocked and result.error_code == "AUTO_COMPACT_DISABLED"
    assert not model.requests
    result = await options.compact_engine.compact_if_needed(CompactionInput(
        history=(Message(role="system", content="system"), Message(role="user", content="small")),
        token_limit=1_000, llm=model,
    ))
    assert result.mode == "none"


async def test_manual_compaction_persists_native_plan_preserves_identity_and_pairs(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="manual", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        call = ToolCall(id="pair", type="function", function=FunctionCall(name="read", arguments={}))
        session.agent.messages[3:3] = [Message(role="assistant", content="", tool_calls=[call]),
                                       Message(role="tool", name="read", tool_call_id="pair", content="stored evidence")]
        original_system = session.agent.messages[0]
        configure_context(session, auto_compact=False)
        before = session.agent.messages.copy()
        result = await compact_session(session, instructions="Keep the identity preservation decision.")
        assert result["after_tokens"] < result["before_tokens"]
        assert result["summary_calls"] == 1
        assert session.agent.messages[0] is original_system
        assert model.requests[0][0][0].content == original_system.content
        assert "Keep the identity preservation decision" in model.requests[0][0][-1].content
        validate_tool_history(session.agent.messages)
        assert session.agent.messages[1:] == log.replay().messages
        assert any(event["type"] == "compaction/end" for event in log.events)
        assert len(log.history_messages()) == len(before) - 1
        assert session.turn_active is False
        from box_agent.session_control import SessionService

        service = SessionService(log.path.parent.parent)
        child_id = service.fork(log, new_id="compacted-child")
        with closing(service.open(child_id)) as child:
            assert child.replay().messages == log.replay().messages
            assert len(child.history_messages()) == len(before) - 1


@pytest.mark.parametrize("rounds", [1, 2, 5])
async def test_manual_compaction_reduces_short_histories_and_ignores_old_usage(tmp_path, rounds):
    from box_agent.schema import TokenUsage

    with closing(SessionLog.create(tmp_path / "logs", session_id="short", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        messages = session.agent.messages
        del messages[1 + 2 * rounds:]
        old_user = messages[-2].content
        history = [message.content for message in messages[1:]]
        if rounds == 2:
            messages[-1].usage = TokenUsage(prompt_tokens=3740, completion_tokens=1044, total_tokens=4784)
        before = context_status(session)["estimated_tokens"]
        result = await compact_session(session)
        after = context_status(session)["estimated_tokens"]
        assert result == {"mode": "summary", "before_tokens": before, "after_tokens": after, "summary_calls": 1}
        assert after < before and len(model.requests) == 1
        assert messages[1].summary_body in model.summary_text
        assert any(old_user in str(message.content) for message in messages[1:])
        assert messages[1:] == log.replay().messages
        assert [message.content for _, message, _ in log.history_messages()] == history


async def test_unhelpful_manual_summary_does_not_change_context_or_replace_the_log(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="unchanged", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        messages = session.agent.messages
        messages[1:] = [Message(role="user", content="Hi"), Message(role="assistant", content="Hello")]
        original = [message.model_dump() for message in messages]
        before = context_status(session)["estimated_tokens"]
        result = await compact_session(session)
        assert result == {"mode": "unchanged", "before_tokens": before, "after_tokens": before, "summary_calls": 1}
        assert [message.model_dump() for message in messages] == original
        assert [message.model_dump() for message in log.replay().messages] == original[1:]
        assert log.events[-1]["type"] == "compaction/end"
        assert log.events[-1]["data"]["mode"] == "unchanged"
        assert len(model.requests) == 1 and not session.turn_active
        assert session.agent._context_compaction_state.last_compaction_step is None


async def test_invalid_manual_summary_without_durable_history_keeps_original_messages(tmp_path):
    session, model = session_at(tmp_path)
    model.summary_text = "Malformed summary"
    original = [message.model_dump() for message in session.agent.messages]
    with pytest.raises(RuntimeError, match="original context was kept"):
        await compact_session(session)
    assert [message.model_dump() for message in session.agent.messages] == original


async def test_invalid_summary_on_short_logged_session_is_not_an_unchanged_success(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="invalid", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        model.summary_text = "<summary></summary>"
        session.agent.messages[1:] = [Message(role="user", content="Hi"), Message(role="assistant", content="Hello")]
        original = [message.model_dump() for message in session.agent.messages[1:]]
        with pytest.raises(RuntimeError, match="No valid summary"):
            await compact_session(session)
        assert log.events[-1]["type"] == "compaction/end" and log.events[-1]["data"]["mode"] == "error"
        assert [message.model_dump() for message in log.replay().messages] == original
        assert [message.model_dump() for message in session.agent.messages[1:]] == original


@pytest.mark.parametrize("durable", [True, False])
async def test_manual_summary_with_missing_input_requires_a_recoverable_original(tmp_path, durable):
    class InputTooLarge(RuntimeError):
        code = "context_length_exceeded"

    with closing(SessionLog.create(tmp_path / "logs", session_id="truncated", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log if durable else None)
        messages = session.agent.messages
        del messages[5:]
        original = [message.model_dump() for message in messages]
        generate = model.generate_stream
        requests = []

        async def limited(messages, **kwargs):
            requests.append([message.content for message in messages])
            if len(requests) == 1:
                raise InputTooLarge("This model's maximum context length is 12000 tokens.")
            async for event in generate(messages, **kwargs):
                yield event

        model.generate_stream = limited
        if durable:
            result = await compact_session(session)
            assert result["mode"] == "summary" and result["head_truncated"] is True
            assert log.events[-1]["data"]["headTruncated"] is True
            assert [message.content for _, message, _ in log.history_messages()] == [
                message["content"] for message in original[1:]
            ]
        else:
            with pytest.raises(RuntimeError, match="original context was kept"):
                await compact_session(session)
            assert [message.model_dump() for message in messages] == original
        assert len(requests) == 2
        assert original[2]["content"] in requests[0] and original[2]["content"] not in requests[1]


async def test_manual_compaction_failure_keeps_original_surface(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="failure", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        configure_context(session, token_budget=1)
        before = [message.model_dump() for message in session.agent.messages]
        with pytest.raises(RuntimeError):
            await compact_session(session)
        assert [message.model_dump() for message in session.agent.messages] == before
        assert session.turn_active is False
        if log.has_event_type("compaction/start"):
            assert log.events[-1]["type"] == "compaction/end"


@pytest.mark.parametrize("malformed_summary", [False, True])
async def test_compaction_restores_current_agent_instructions_when_summary_omits_them(tmp_path, malformed_summary):
    from box_agent.agent_profiles import AgentProfile, apply_agent_profile

    with closing(SessionLog.create(tmp_path / "logs", session_id="profile-compact", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        if malformed_summary:
            model.summary_text = "Malformed summary fixture"
        history = session.agent.messages[1:]
        session.agent.messages[:] = session.agent.messages[:1]
        profile = AgentProfile("special", instructions="Always retain the unique evidence code ZEBRA-42.")
        await apply_agent_profile(session, profile)
        profile_message = session.agent.messages[-1].content
        session.agent.messages.extend(history)
        result = await compact_session(session)
        assert result["after_tokens"] < result["before_tokens"]
        restored = [message for message in log.replay().messages if message.name == "agent_profile"]
        assert len(restored) == 1 and restored[0].content == profile_message
        assert "ZEBRA-42" not in model.summary_text
        assert "ZEBRA-42" in restored[0].content
        assert result["mode"] == ("fallback" if malformed_summary else "summary")
        assert result["after_tokens"] == request_input_tokens(session.agent.messages, {}, llm=model)
        options = context_run_options(session, session.agent.default_run_options())
        assert isinstance(options.compact_engine, ControlledCompactEngine)


@pytest.mark.parametrize("malformed_summary", [False, True])
async def test_required_policy_is_priced_before_accepting_summary_or_fallback(tmp_path, malformed_summary):
    from box_agent.agent_profiles import AgentProfile, apply_agent_profile

    with closing(SessionLog.create(tmp_path / "logs", session_id="required-budget", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        if malformed_summary:
            model.summary_text = "Malformed summary fixture"
        history = session.agent.messages[1:]
        session.agent.messages[:] = session.agent.messages[:1]
        await apply_agent_profile(session, AgentProfile("required", instructions="REQUIRED_POLICY " * 2000))
        session.agent.messages.extend(history)
        configure_context(session, token_budget=1_000)
        before = [message.model_dump() for message in session.agent.messages]
        with pytest.raises(RuntimeError):
            await compact_session(session)
        assert [message.model_dump() for message in session.agent.messages] == before
        assert [message.model_dump() for message in log.replay().messages] == before[1:]


async def test_unreachable_soft_target_does_not_repeat_summaries_or_reduce_the_hard_budget(tmp_path):
    session, model = session_at(tmp_path)
    task = "Keep the current required input exactly.\n" * 2400
    session.agent.messages[:] = [session.agent.messages[0], Message(role="user", content=task),
                                 Message(role="assistant", content="I have retained the current specification.")]
    configure_context(session, compact_threshold=0.25)
    history = tuple(session.agent.messages)
    inputs = CompactionInput(history=history, token_limit=80_000, llm=model, skip_check=True)
    first = await context_run_options(session, session.agent.default_run_options()).compact_engine.compact_if_needed(inputs)
    assert not first.blocked and first.messages is None
    assert len(model.requests) == 1
    for _ in range(3):
        engine = context_run_options(session, session.agent.default_run_options()).compact_engine
        repeated = await engine.compact_if_needed(inputs)
        assert repeated.messages is None and not repeated.blocked
    assert len(model.requests) == 1
    assert tuple(session.agent.messages) == history and session.agent.token_limit == 80_000
    overflow = replace(inputs, token_limit=1_000, force=True, skip_check=False)
    result = await engine.compact_if_needed(overflow)
    assert result.blocked


async def test_manual_compaction_keeps_native_goal_plan_and_todo_state(tmp_path):
    from box_agent.agent import GoalState, _GoalReadTool, goal_payload
    from box_agent.tools.plan_tool import PlanReadTool, PlanStore
    from box_agent.tools.todo_tool import TodoReadTool, TodoStore

    with closing(SessionLog.create(tmp_path / "logs", session_id="state-compact", cwd=tmp_path)) as log:
        session, _ = session_at(tmp_path, log)
        session.agent.goal = GoalState("Preserve identity", "active", "created", "updated")
        plans, todos = PlanStore(), TodoStore()
        plan = plans.set(title="Implement context controls", steps=["Keep original API", "Verify recovery"])
        todo = todos.replace([{"task": "Verify original prompt", "status": "pending"}])
        session.agent.tools.update({"goal_read": _GoalReadTool(session.agent),
                                    "plan_read": PlanReadTool(plans), "todo_read": TodoReadTool(todos)})
        log.append("goal/change", {"goal": goal_payload(session.agent.goal)})
        log.append("plan/write", {"plan": plan})
        log.append("todo/write", {"todos": todo})
        await compact_session(session)
        projection = log.replay()
        assert projection.goal["objective"] == "Preserve identity"
        assert projection.plan == plan and projection.todos == todo
        restored_text = "\n".join(str(message.content) for message in projection.messages)
        assert "Implement context controls" in restored_text
        assert "Verify original prompt" in restored_text


async def test_compact_engine_option_reaches_native_run_boundary(tmp_path, monkeypatch):
    import box_agent.agent as agent_module
    from box_agent.events import DoneEvent, StopReason

    captured = {}

    async def loop(**kwargs):
        captured.update(kwargs)
        yield DoneEvent(stop_reason=StopReason.END_TURN, final_content="")

    monkeypatch.setattr(agent_module, "run_agent_loop", loop)
    session, _ = session_at(tmp_path)
    options = session.agent.default_run_options()
    engine = ControlledCompactEngine(auto_compact=False)
    _ = [event async for event in session.agent.run_events(options=replace(options, compact_engine=engine))]
    assert captured["compact_engine"] is engine
    captured.clear()
    _ = [event async for event in session.agent.run_events(options=options)]
    assert "compact_engine" not in captured


async def test_offline_context_budget_benchmark(capsys):
    native_model, controlled_model = OfflineSummaryModel(), OfflineSummaryModel()
    history = fixture_history()
    inputs = CompactionInput(history=tuple(history), token_limit=80_000, llm=native_model,
                             summary_request_history=tuple(history), summary_tools=())
    baseline = await DefaultCompactEngine().compact_if_needed(inputs)
    controlled = await ControlledCompactEngine(compact_threshold=0.25).compact_if_needed(
        replace(inputs, llm=controlled_model),
    )
    before_tokens = request_input_tokens(history, (), llm=native_model)
    after_tokens = request_input_tokens(controlled.messages, (), llm=controlled_model)
    summary_request = controlled_model.requests[0][0]
    summary_input_tokens = request_input_tokens(summary_request, (), llm=controlled_model)
    summary_output_tokens = controlled_model.estimate_text_tokens(controlled_model.summary_text)
    original_user_texts = [message.content for message in history if message.role == "user"]
    retained_user_texts = [message.content for message in controlled.messages if message.role == "user" and message.source == "user"]
    retained_user_texts.extend(text for message in controlled.messages for text in message.earlier_user_messages or ())
    assert set(original_user_texts) <= set(retained_user_texts)
    baseline_history, selected_history = list(history), list(controlled.messages)
    baseline_total, selected_total = 0, summary_input_tokens + summary_output_tokens
    cumulative = []
    for index in range(4):
        for model, current in ((native_model, baseline_history), (controlled_model, selected_history)):
            current.append(Message(role="user", content=f"Continue implementation checkpoint {index}; keep existing evidence."))
            sent_tokens = request_input_tokens(current, (), llm=model)
            answer = "".join([event.delta or "" async for event in model.generate_stream(current, call_kind="task")])
            exchanged_tokens = sent_tokens + model.estimate_text_tokens(answer)
            if model is native_model:
                baseline_total += exchanged_tokens
            else:
                selected_total += exchanged_tokens
            current.append(Message(role="assistant", content=answer))
        cumulative.append({"continuations": index + 1, "native_total": baseline_total, "selected_total": selected_total})
    shared_prefix = 0
    for before, sent in zip(history, summary_request):
        if before.model_dump() != sent.model_dump():
            break
        shared_prefix += len(str(before.content).encode("utf-8"))
    report = {
        "fixture": "14 inspection rounds, 100 evidence lines per round; offline fixed summary",
        "counter": "ceil(character_count / 4), native Box-Agent request estimator",
        "before_tokens": before_tokens, "after_tokens": after_tokens,
        "native_threshold": inputs.token_limit, "selected_threshold": int(inputs.token_limit * 0.25),
        "native_summary_calls": baseline.summary_calls, "selected_summary_calls": controlled.summary_calls,
        "summary_input_tokens": summary_input_tokens, "summary_output_tokens": summary_output_tokens,
        "cumulative_input_and_output_tokens": cumulative,
        "native_total_requests": len(native_model.requests), "selected_total_requests": len(controlled_model.requests),
        "original_user_instructions": len(original_user_texts),
        "preserved_user_instructions": len(set(original_user_texts) & set(retained_user_texts)),
        "preserved_summary_prefix_bytes": shared_prefix,
        "original_history_prefix_bytes": sum(len(str(message.content).encode("utf-8")) for message in history),
        "provider_cache_hits": None,
    }
    assert baseline.messages is None
    assert controlled.messages is not None and after_tokens < before_tokens
    assert controlled.summary_calls == 1
    assert report["preserved_summary_prefix_bytes"] == report["original_history_prefix_bytes"]
    assert cumulative[0]["selected_total"] > cumulative[0]["native_total"]
    assert cumulative[-1]["selected_total"] < cumulative[-1]["native_total"]
    with capsys.disabled():
        print("\nCONTEXT_BENCHMARK=" + json.dumps(report, sort_keys=True))


def test_context_breakdown_splits_categories_reserve_and_free(tmp_path):
    from box_agent.tools.plan_tool import PlanReadTool, PlanStore

    session, _ = session_at(tmp_path)
    configure_context(session, compact_threshold=0.5)
    without_tools = context_breakdown(session)
    session.agent.tools["plan_read"] = PlanReadTool(PlanStore())
    breakdown = context_breakdown(session)

    used = breakdown["system_prompt"] + breakdown["tool_definitions"] + breakdown["messages"]
    assert breakdown["input_limit"] == 80_000
    assert breakdown["auto_compact_reserve"] == 40_000
    assert breakdown["free"] == 40_000 - used
    assert breakdown["messages"] == without_tools["messages"] > breakdown["system_prompt"] > 0
    assert breakdown["tool_definitions"] > 0 and without_tools["tool_definitions"] == 0


def test_context_breakdown_without_auto_compaction_reserves_nothing(tmp_path):
    session, _ = session_at(tmp_path)
    configure_context(session, auto_compact=False, compact_threshold=0.5)
    breakdown = context_breakdown(session)
    used = breakdown["system_prompt"] + breakdown["tool_definitions"] + breakdown["messages"]

    assert breakdown["auto_compact_reserve"] == 0
    assert used + breakdown["free"] == 80_000


def test_context_breakdown_over_the_trigger_line_reserves_only_the_remaining_limit(tmp_path):
    session, _ = session_at(tmp_path)
    configure_context(session, compact_threshold=0.5, token_budget=40_000)
    breakdown = context_breakdown(session)
    used = breakdown["system_prompt"] + breakdown["tool_definitions"] + breakdown["messages"]

    assert 20_000 < used < 40_000
    assert breakdown["auto_compact_reserve"] == 40_000 - used
    assert breakdown["free"] == 0
    assert used + breakdown["auto_compact_reserve"] + breakdown["free"] == 40_000


def test_context_breakdown_over_the_limit_sums_to_used(tmp_path):
    session, _ = session_at(tmp_path)
    configure_context(session, compact_threshold=0.5, token_budget=20_000)
    breakdown = context_breakdown(session)
    used = breakdown["system_prompt"] + breakdown["tool_definitions"] + breakdown["messages"]

    assert used > 20_000
    assert breakdown["auto_compact_reserve"] == 0
    assert breakdown["free"] == 0
    assert used + breakdown["auto_compact_reserve"] + breakdown["free"] == used


def test_context_status_fields_stay_the_same(tmp_path):
    session, _ = session_at(tmp_path)
    assert set(context_status(session)) == {
        "estimated_tokens", "input_limit", "context_window", "utilization", "messages", "auto_compact",
        "threshold", "token_budget", "trigger_tokens", "usage",
    }
