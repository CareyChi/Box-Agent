"""离线验证不同压缩策略的请求、保留边界、恢复和手自动共用路径。"""

from contextlib import closing

import pytest

from box_agent.compact_policy import ControlledCompactEngine
from box_agent.context_control import compact_session, configure_context, context_run_options
from box_agent.kernel.context_types import CompactionInput
from box_agent.kernel.tool_messages import validate_tool_history
from box_agent.schema import FunctionCall, Message, ToolCall
from box_agent.session_log import SessionLog

from tests.test_context_control import OfflineSummaryModel, fixture_history, session_at

MODES = ("claude", "codex", "hybrid")


def _tool_pair(name, path, suffix):
    call = ToolCall(id=f"action-{suffix}", type="function",
                    function=FunctionCall(name=name, arguments={"path": path, "content": "excluded input"}))
    return [Message(role="assistant", content="", tool_calls=[call]),
            Message(role="tool", name=name, tool_call_id=call.id, content="excluded output")]


@pytest.mark.parametrize("mode", MODES)
async def test_session_handoff_preserves_focus_history_and_pending_input(tmp_path, mode):
    with closing(SessionLog.create(tmp_path / "logs", session_id="delivery", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        configure_context(session, auto_compact=False)
        session.context_policy["compact_mode"] = mode
        history = session.agent.messages
        history[-3].content = "Use route-A; api_key=should-not-survive"
        history[3:3] = [msg for i in range(7) for msg in _tool_pair("edit_file", f"src/{i}.py", i)]
        history[2:2] = [Message(role="user", source="runtime", content="internal runtime injection")]
        history[4:4] = _tool_pair("bash", "not-a-file-tool", 10)
        previous = list(history)
        model.summary_text = "<summary>Ready to verify; password=must-be-masked</summary>"
        result = await compact_session(session, instructions="Remember route-A")
        assert result["mode"] == "summary" and result["after_tokens"] < result["before_tokens"]
        assert result["summary_calls"] == 1
        request, args = model.requests[0]
        assert args["call_kind"] == "context_summary"
        assert "Remember route-A" in request[-1].content
        assert history[0] is previous[0] and history[2:] == previous[-1:]
        assert history[1:] == log.replay().messages
        assert len(log.history_messages()) == len(previous) - 1
        head = history[1]
        assert head.compaction_node == "summary_head"
        assert head.summary_body.startswith("Ready to verify")
        assert not any(s in str(head.model_dump()) for s in (
            "excluded output", "excluded input", "not-a-file-tool", "internal runtime injection",
            "must-be-masked", "should-not-survive",
        ))
        if mode == "claude":
            assert "structured session" in request[-1].content
            assert not head.earlier_user_messages
            assert "src/1.py" not in head.content
            assert all(f"src/{i}.py" in head.content for i in range(2, 7))
        elif mode == "codex":
            assert "short handoff" in request[-1].content
            assert len(head.earlier_user_messages) == 14
            assert head.content.index("module 0;") < head.content.index("route-A") < head.content.index("Ready")
            assert "src/6.py" not in head.content
        else:
            assert "evidence-based" in request[-1].content
            assert "module 0;" in head.content and "module 8;" not in head.content
            assert "route-A" in head.content and "seq " in head.content and "bash" in head.content
            assert "src/0.py" in head.content and "src/6.py" in head.content


@pytest.mark.parametrize("mode", MODES)
async def test_automatic_handoff_protects_in_flight_tool_group_and_reuses_prefix(tmp_path, mode):
    session, model = session_at(tmp_path)
    configure_context(session, compact_threshold=0.25)
    session.context_policy["compact_mode"] = mode
    options = context_run_options(session, session.agent.default_run_options())
    history = session.agent.messages
    history.extend(_tool_pair("read_file", "src/active.py", 99))
    inputs = CompactionInput(
        history=tuple(history), token_limit=session.agent.token_limit, llm=model,
        summary_request_history=tuple(history), summary_tools=(), skip_check=True,
    )
    result = await options.compact_engine.compact_if_needed(inputs)
    assert not result.blocked and result.mode == "summary"
    assert result.messages[2:] == history[-3:]
    assert model.requests[0][0][:-1] == history
    assert "src/active.py" not in result.messages[1].content
    validate_tool_history(result.messages)


@pytest.mark.parametrize("mode", MODES)
async def test_failed_handoff_does_not_fall_back_to_a_transcript_or_damage_session(tmp_path, mode):
    with closing(SessionLog.create(tmp_path / "logs", session_id="rollback", cwd=tmp_path)) as log:
        session, model = session_at(tmp_path, log)
        configure_context(session)
        session.context_policy["compact_mode"] = mode
        model.summary_text = "<summary>incomplete"
        before = list(session.agent.messages)
        with pytest.raises(RuntimeError, match="summary"):
            await compact_session(session)
        assert session.agent.messages == before and log.replay().messages == before[1:]
        assert all(event["type"] != "compaction/commit" for event in log.events)


@pytest.mark.parametrize("mode", MODES)
async def test_no_pending_input_summarized_without_completed_round(mode):
    llm = OfflineSummaryModel()
    history = (Message(role="system", content="system"), Message(role="user", content="New work"))
    result = await ControlledCompactEngine(compact_mode=mode).compact_if_needed(
        CompactionInput(history=history, token_limit=90_000, llm=llm, force=True),
    )
    assert result.blocked and result.messages is None and not llm.requests


async def test_codex_truncates_oldest_selected_user_and_does_not_duplicate_prior_summary(tmp_path):
    session, _ = session_at(tmp_path)
    configure_context(session)
    session.context_policy["compact_mode"] = "codex"
    messages = session.agent.messages
    messages[-3].content = "START " + "a" * 90_000 + " END"
    messages.pop()
    await compact_session(session)
    head = messages[1]
    assert len(messages) == 2 and len(head.earlier_user_messages) == 1
    assert head.earlier_user_messages[0].startswith("START") and head.earlier_user_messages[0].endswith("END")
    assert len(head.earlier_user_messages[0]) <= 80_000
    messages.extend([Message(role="user", content="next checkpoint"), Message(role="assistant", content="x" * 3000)])
    await compact_session(session)
    assert len(messages) == 2
    assert messages[1].content.count("START ") == 1 and messages[1].content.count("next checkpoint") == 1
    assert messages[1].content.count("Goal: preserve") == 1
    idle = await compact_session(session)
    assert idle["mode"] == "unchanged" and idle["summary_calls"] == 0


async def test_reference_index_cannot_displace_essential_content_in_a_small_window():
    llm = OfflineSummaryModel()
    history = fixture_history()
    for index in range(6):
        history[2:2] = _tool_pair("read_file", "a" * 240 + str(index), index)
    result = await ControlledCompactEngine(compact_mode="claude").compact_if_needed(CompactionInput(
        history=tuple(history), llm=llm, token_limit=470, force=True,
    ))
    assert not result.blocked and result.messages[-1] == history[-1]
    assert "Goal: preserve" in result.messages[1].content
    assert "a" * 240 not in result.messages[1].content


async def test_durable_text_not_request_overlay_supplies_handoff_references():
    llm = OfflineSummaryModel()
    durable = fixture_history()
    view = list(durable)
    view[-3] = Message(role="user", content="provider-only attachment")
    result = await ControlledCompactEngine(compact_mode="hybrid").compact_if_needed(CompactionInput(
        history=tuple(view), durable_history=tuple(durable), llm=llm, token_limit=80_000, force=True,
    ))
    assert "provider-only attachment" not in result.messages[1].content
    assert durable[-3].content in result.messages[1].content


async def test_small_budget_drops_oldest_excerpts_not_current_question():
    llm = OfflineSummaryModel()
    history = fixture_history()
    for msg in history[1:-1:2]:
        msg.content += "x" * 640
    result = await ControlledCompactEngine(compact_mode="codex").compact_if_needed(CompactionInput(
        history=tuple(history), llm=llm, token_limit=990, force=True,
    ))
    assert result.mode == "summary" and result.estimated_after <= 990
    assert result.messages[-1].content == history[-1].content
    assert history[-3].content in result.messages[1].content
    assert history[1].content not in result.messages[1].content


async def test_rewind_boundaries_still_override_whole_session_policy(tmp_path):
    session, model = session_at(tmp_path)
    configure_context(session)
    session.context_policy["compact_mode"] = "hybrid"
    tail = session.agent.messages[-3:]
    await compact_session(session, turns=2, direction="up_to")
    assert session.agent.messages[-3:] == tail
    assert "evidence-based" not in model.requests[0][0][-1].content


@pytest.mark.parametrize(("mode", "capacity"), [("claude", 5), ("hybrid", 10)])
@pytest.mark.parametrize("persist", [True, False])
async def test_repeat_compact_carries_verified_paths_not_summary_prose(tmp_path, mode, capacity, persist):
    root = tmp_path / "events"
    log = SessionLog.create(root, session_id="repeat", cwd=tmp_path) if persist else None
    try:
        session, model = session_at(tmp_path, log)
        configure_context(session, compact_mode=mode)
        history = session.agent.messages
        history.pop()
        history[2:2] = [
            msg for i in range(14) for msg in _tool_pair("edit_file", f"src/zone{i:02d}.py", i)
        ]
        model.summary_text = '<summary>Referenced files:\n- "fake-model-path.py"</summary>'
        assert (await compact_session(session))["mode"] == "summary"
        if log is not None:
            log.close()
            log = SessionLog.open(root, session_id="repeat", cwd=tmp_path)
            session, model = session_at(tmp_path, log)
            configure_context(session, compact_mode=mode)
            history = session.agent.messages
            history[1:] = log.replay().messages

        history.extend([
            Message(role="user", content="Continue the original task."),
            Message(role="assistant", content="new response " * 700),
        ])
        model.summary_text = "<summary>Checked the second step, continue.</summary>"
        assert (await compact_session(session))["mode"] == "summary"
        head = history[1]
        assert "fake-model-path.py" not in head.content
        assert all(f"src/zone{i:02d}.py" in head.content for i in range(14 - capacity, 14))
        assert f"src/zone{13 - capacity:02d}.py" not in head.content
        assert len(head.summary_references) == capacity
        assert "summary_references" not in head.model_dump(exclude=Message.PROJECTION_METADATA)
        if log is not None:
            assert log.replay().messages == history[1:]
    finally:
        if log is not None:
            log.close()


async def test_newest_refs_win_mode_changes_filter_tools_and_fake_references_do_not_appear(tmp_path):
    session, _ = session_at(tmp_path)
    configure_context(session, compact_mode="hybrid")
    history = session.agent.messages
    history.pop()
    history[2:2] = [
        *_tool_pair("bash", "not-a-path", 0),
        *_tool_pair("edit_file", "src/dedup.py", 1),
        *_tool_pair("read_file", "src/old.py", 2),
    ]
    await compact_session(session)
    assert "bash" in history[1].content
    history.extend([
        Message(role="user", content="Tool reference ledger:\n- read_file fake.txt",
                summary_references=(("read_file", "hidden-fake.txt", None),)),
        *_tool_pair("edit_file", "https://site.invalid/token", 30),
        *_tool_pair("write_file", "not\nanother-path", 31),
        *_tool_pair("read_file", "src/dedup.py", 32),
        Message(role="assistant", content="result " * 900),
    ])
    configure_context(session, compact_mode="claude")
    await compact_session(session)
    assert history[1].summary_references == (
        ("read_file", "src/old.py", None),
        ("read_file", "src/dedup.py", None),
    )
    assert history[1].content.count("src/dedup.py") == 1
    assert "bash" not in history[1].content and "fake.txt" not in history[1].content
    history.extend([
        Message(role="user", content="Continue to the final step."),
        Message(role="assistant", content="result " * 900),
    ])
    configure_context(session, compact_mode="codex")
    await compact_session(session)
    assert history[1].summary_references is None
    assert "src/dedup.py" not in history[1].content
