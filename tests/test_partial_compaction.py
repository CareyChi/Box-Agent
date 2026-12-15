from contextlib import closing

import pytest

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.context_control import compact_session, context_status
from box_agent.context_input import DefaultContextEngine
from box_agent.kernel.tool_messages import validate_tool_history
from box_agent.schema import FunctionCall, Message, StreamEvent, ToolCall
from box_agent.session_control import append_shell_message
from box_agent.session_log import SessionLog
from box_agent.tools.file_tools import WriteTool


class SummaryModel:
    context_window = 200_000
    max_output_tokens = 4_000
    model = "fixture"

    def __init__(self, fail=False):
        self.requests = []
        self.fail = fail

    @staticmethod
    def estimate_text_tokens(text):
        return (len(text) + 3) // 4

    async def generate_stream(self, messages, **kwargs):
        self.requests.append([message.model_copy(deep=True) for message in messages])
        if self.fail:
            raise RuntimeError("summary unavailable")
        yield StreamEvent(type="text", delta="<summary>Work completed.</summary>")
        yield StreamEvent(type="finish", finish_reason="stop")


def make_session(tmp_path, log, fail=False):
    model = SummaryModel(fail)
    agent = Agent(model, "system identity", [], token_limit=80_000, workspace_dir=str(tmp_path),
                  session_log=log, enable_builtin_tools=False)
    call = ToolCall(id="pair", type="function", function=FunctionCall(name="read", arguments={}))
    agent.messages[:] = [
        Message(role="system", content="system identity"),
        Message(role="user", content="first"), Message(role="assistant", content="first answer"),
        Message(role="user", content="second"), Message(role="assistant", content="", tool_calls=[call]),
        Message(role="tool", name="read", tool_call_id="pair", content="tool result"),
        Message(role="assistant", content="second answer"),
        Message(role="user", content="third"), Message(role="assistant", content="third answer"),
    ]
    return AgentSession(agent), model


@pytest.mark.parametrize("direction", ["up_to", "from"])
async def test_partial_summary_retains_other_side_and_replays(tmp_path, direction):
    with closing(SessionLog.create(tmp_path / "logs", session_id="test", cwd=tmp_path)) as log:
        session, model = make_session(tmp_path, log)
        before = [m.model_dump() for m in session.agent.messages]
        result = await compact_session(session, turns=2, direction=direction)
        history = session.agent.messages
        assert result["mode"] == "summary"
        assert history[0].content == "system identity"
        retained = before[3:] if direction == "up_to" else before[1:3]
        actual = history[2:2 + len(retained)] if direction == "up_to" else history[1:1 + len(retained)]
        assert [m.model_dump() for m in actual] == retained
        assert [m.model_dump() for m in history[1:]] == [m.model_dump() for m in log.replay().messages]
        validate_tool_history(history)
        request = model.requests[0]
        contents = [m.content for m in request]
        assert ("first" in contents) == (direction == "up_to")
        assert ("second" in contents) == (direction == "from")
        assert ("third" in contents) == (direction == "from")
        assert any(m.tool_call_id == "pair" for m in request) == (direction == "from")


@pytest.mark.parametrize("direction,retained", [("from", "first"), ("up_to", "third")])
async def test_partial_metrics_cover_full_projected_context(tmp_path, monkeypatch, direction, retained):
    with closing(SessionLog.create(tmp_path / "logs", session_id="metrics", cwd=tmp_path)) as log:
        session, model = make_session(tmp_path, log)
        tool = WriteTool(workspace_dir=str(tmp_path))
        session.agent.tools[tool.name] = tool
        session.agent._context_token_calibration.record(model, 3, 2)
        project = DefaultContextEngine.project_history
        overlay = "request-only" * 500

        def projected(self, messages):
            return [m.model_copy(update={"content": overlay}) if m.content == retained else m
                    for m in project(self, messages)]

        monkeypatch.setattr(DefaultContextEngine, "project_history", projected)
        before = context_status(session)["estimated_tokens"]
        result = await compact_session(session, turns=2, direction=direction)
        after = context_status(session)["estimated_tokens"]

        assert result["before_tokens"] == before and result["after_tokens"] == after
        start, end = [e["data"] for e in log.events if e["type"] in {"compaction/start", "compaction/end"}]
        assert start["estimatedBefore"] == end["estimatedBefore"] == before
        assert end["estimatedAfter"] == after
        assert all(overlay not in str(m.content) for m in model.requests[0])
        assert any(m.content == retained for m in log.replay().messages)


@pytest.mark.parametrize("turns,direction", [(3, "up_to"), (4, "from"), (0, "from"), (-1, "up_to")])
async def test_invalid_or_empty_selection_leaves_history(tmp_path, turns, direction):
    with closing(SessionLog.create(tmp_path / "logs", session_id="test", cwd=tmp_path)) as log:
        session, model = make_session(tmp_path, log)
        log.append_unlogged_messages(session.agent.messages[1:], turn=1, step=0)
        log.flush()
        before = [m.model_dump() for m in session.agent.messages]
        durable_before = log.path.read_bytes()
        with pytest.raises(ValueError):
            await compact_session(session, turns=turns, direction=direction)
        assert [m.model_dump() for m in session.agent.messages] == before
        assert [m.model_dump() for m in log.replay().messages] == before[1:]
        assert log.path.read_bytes() == durable_before
        assert not model.requests


@pytest.mark.parametrize("turns,direction", [(1, "up_to"), (1, "from"), (3, "from")])
async def test_first_and_last_turn_boundaries(tmp_path, turns, direction):
    session, model = make_session(tmp_path, None)
    await compact_session(session, turns=turns, direction=direction)
    contents = [m.content for m in model.requests[0]]
    assert ("first" in contents) == (turns == 3 or direction == "up_to")
    assert ("third" in contents) == (direction == "from")
    validate_tool_history(session.agent.messages)


async def test_summary_failure_leaves_live_and_durable_history(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="test", cwd=tmp_path)) as log:
        session, _ = make_session(tmp_path, log, fail=True)
        before = [m.model_dump() for m in session.agent.messages]
        with pytest.raises(RuntimeError, match="summary unavailable"):
            await compact_session(session, turns=1, direction="from")
        assert [m.model_dump() for m in session.agent.messages] == before
        assert [m.model_dump() for m in log.replay().messages] == before[1:]


async def test_omitted_turns_matches_existing_compact_engine(tmp_path, monkeypatch):
    from box_agent.kernel.compact_engine import DefaultCompactEngine

    session, _ = make_session(tmp_path, None)
    observed = []
    original = DefaultCompactEngine.compact_if_needed

    async def observe(self, inputs):
        observed.append(inputs)
        return await original(self, inputs)

    monkeypatch.setattr(DefaultCompactEngine, "compact_if_needed", observe)
    await compact_session(session)
    assert len(observed) == 1 and observed[0].force and observed[0].require_summary


async def _session_with_shell(tmp_path, log, prompts=("first", "second"), *, first_answer=None):
    session, model = make_session(tmp_path, log)
    messages = session.agent.messages
    del messages[1:]
    for number, prompt in enumerate(prompts, 1):
        if number == 2:
            await append_shell_message(session, "$ echo local\nlocal\nexit 0")
        messages.append(Message(role="user", content=prompt))
        log.append_unlogged_messages(messages[1:], turn=number, step=None)
        log.append("turn/start", {"turn": number})
        answer = first_answer if number == 1 and first_answer is not None else f"{prompt} answer"
        messages.append(Message(role="assistant", content=answer))
        log.append_unlogged_messages(messages[1:], turn=number, step=1)
        log.append("turn/end", {"turn": number, "reason": "completed"})
        log.flush()
    return session, model


@pytest.mark.parametrize("turns,direction,expected", [
    (2, "from", ["first", "shell", "second"]),
    (1, "from", ["second"]),
    (1, "up_to", ["first", "shell"]),
])
async def test_partial_summary_counts_turns_not_host_shell_messages(tmp_path, turns, direction, expected):
    with closing(SessionLog.create(tmp_path / "logs", session_id="shell", cwd=tmp_path)) as log:
        session, model = await _session_with_shell(tmp_path, log)
        await compact_session(session, turns=turns, direction=direction)
        prompts = {"first": "first", "$ echo local\nlocal\nexit 0": "shell", "second": "second"}
        assert [prompts[m.content] for m in model.requests[0] if m.content in prompts] == expected
        assert session.agent.messages[1:] == log.replay().messages


async def test_compacted_prompt_cannot_retarget_remaining_shell(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="shell", cwd=tmp_path)) as log:
        session, model = await _session_with_shell(tmp_path, log)
        await compact_session(session, turns=1, direction="from")
        before = log.path.read_bytes()
        history = [m.model_dump() for m in session.agent.messages]
        with pytest.raises(ValueError, match="selected prompt"):
            await compact_session(session, turns=1, direction="from")
        assert log.path.read_bytes() == before
        assert [m.model_dump() for m in session.agent.messages] == history
        assert not session.turn_active and len(model.requests) == 1


@pytest.mark.parametrize("direction,turns,again", [("up_to", 2, "from"), ("from", 1, "up_to")])
async def test_retained_turn_can_be_selected_again_after_replay(tmp_path, direction, turns, again):
    with closing(SessionLog.create(tmp_path / "logs", session_id="repeat", cwd=tmp_path)) as log:
        session, model = await _session_with_shell(tmp_path, log, ("first", "second", "third"))
        before = log.replay().messages
        retained = before[3:] if direction == "up_to" else before[:5]
        selected = before[:3] if direction == "up_to" else before[5:]
        await compact_session(session, turns=turns, direction=direction)
        replay = log.replay().messages
        actual = replay[1:1 + len(retained)] if direction == "up_to" else replay[:len(retained)]
        assert [(m._surface_seq, m.model_dump()) for m in actual] == [
            (m._surface_seq, m.model_dump()) for m in retained
        ]
        replacement = next(event for event in log.events if isinstance(event.get("surfaceOp"), dict))
        assert replacement["sourceEventSeqs"] == [m._surface_seq for m in selected]
        session.agent.messages[1:] = replay
        await compact_session(session, turns=2, direction=again)
        contents = [m.content for m in model.requests[1]]
        assert ("first" in contents) == (again == "up_to")
        assert ("second" in contents) == (again == "from")
        assert ("third" in contents) == (again == "from")
        assert session.agent.messages[1:] == log.replay().messages
        assert [seq for seq, _, _ in log.history_messages()] == [m._surface_seq for m in before]


async def test_partial_summary_appends_runtime_context_without_replacing_retained_prompt(tmp_path):
    with closing(SessionLog.create(tmp_path / "logs", session_id="date", cwd=tmp_path)) as log:
        session, _ = await _session_with_shell(tmp_path, log)
        original = session.agent.messages[1]._surface_seq
        date = Message(role="user", source="runtime", name="current_date", content="2026-01-01")
        session.agent.messages.append(date)
        log.append_unlogged_messages(session.agent.messages[1:], turn=2, step=1)
        log.flush()
        await compact_session(session, turns=1, direction="from")
        replay = log.replay().messages
        assert replay[0]._surface_seq == original
        assert [(m.content, m.compaction_node) for m in replay if m.name == "current_date"] == [
            (date.content, "appended"),
        ]
