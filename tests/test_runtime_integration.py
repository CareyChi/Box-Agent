"""Managed-session execution and compaction continuity without external services."""

from pathlib import Path
from hashlib import sha256

import pytest

from box_agent.agent_profiles import AgentProfile, apply_agent_profile
from box_agent.agent_session import AgentSession
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.context_control import compact_session, configure_context, context_run_options
from box_agent.events import DoneEvent, ErrorEvent, StopReason, SummarizationEvent
from box_agent.kernel.tool_messages import validate_tool_history
from box_agent.schema import StreamEvent
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog


BASE_PROMPT = "Box-Agent original identity. Keep the existing API contract and initialization facts."
TASK = (
    "TASK-OMEGA: Preserve existing API headers and identity code. "
    "Record user-choice decisions in docs/decisions.md. Acceptance: session restore retains every chosen setting."
)
PROFILE_RULE = "POLICY-ZEBRA: cite precise repository evidence and preserve the original identity."


class ScenarioModel:
    model = "offline-managed-session"
    context_window = 200_000
    max_output_tokens = 8_000

    def __init__(self, *, completed_rounds=0):
        self.completed_rounds = completed_rounds
        self.requests = []

    @staticmethod
    def estimate_text_tokens(text):
        return (len(text) + 3) // 4

    async def generate_stream(self, messages, *, call_kind="", **kwargs):
        self.requests.append({
            "kind": call_kind,
            "messages": [message.model_copy(deep=True) for message in messages],
        })
        if call_kind == "context_summary":
            answer = "<summary>The source investigation is complete. Continue implementation and verification.</summary>"
        else:
            self.completed_rounds += 1
            answer = "\n".join(
                f"Module {self.completed_rounds}, source line {index}: "
                f"{sha256(f'{self.completed_rounds}:{index}'.encode()).hexdigest()} "
                f"records behavior contract-{index} and its verification evidence."
                for index in range(90)
            ) if self.completed_rounds <= 12 else "The requested continuation was verified."
        for offset in range(0, len(answer), 700):
            yield StreamEvent(type="text", delta=answer[offset:offset + 700])
        yield StreamEvent(type="finish", finish_reason="stop")


def config_at(workspace):
    return Config(
        llm=LLMConfig(api_key="offline-test", model="offline-managed-session", context_window=200_000),
        agent=AgentConfig(workspace_dir=str(workspace), max_steps=2, enable_memory=False,
                          enable_memory_extraction=False, goal_autopilot_enabled=False, tool_interface_version=2),
        tools=ToolsConfig(enable_mcp=False, enable_skills=False, enable_bash=False,
                          enable_file_tools=False, enable_sub_agent=False, enable_todo=False, enable_plan=False),
    )


async def open_session(workspace, log, model, *, resume=False):
    return await AgentSession.open(
        config=config_at(workspace),
        host=HostBindings(llm_client=model, system_prompt=BASE_PROMPT, tools=[], session_log=log),
        options=SessionOptions(profile="cli", workspace_dir=workspace, token_limit=80_000,
                               non_interactive=True, resume_session_log=resume),
    )


async def complete_turn(session, text):
    await session.add_user_input(text)
    options = context_run_options(session, session.build_run_options(
        logger=None, current_turn_text=text, session_id=session.agent.session_log.header["id"],
    ))
    events = [event async for event in session.run_events(options=options)]
    assert not [event for event in events if isinstance(event, ErrorEvent)]
    assert [event.stop_reason for event in events if isinstance(event, DoneEvent)] == [StopReason.END_TURN]
    return events


@pytest.mark.parametrize("mode", ["manual", "auto"])
async def test_managed_execution_keeps_profile_and_task_across_compaction_and_reopen(tmp_path, monkeypatch, mode):
    monkeypatch.delenv("BOX_AGENT_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    workspace, root = tmp_path / "workspace", tmp_path / "sessions"
    workspace.mkdir()
    service = SessionService(root)
    profile = AgentProfile("evidence", instructions=PROFILE_RULE, tools=(), execution_profile="deep")
    model = ScenarioModel()
    log = SessionLog.create(root, session_id=f"integration-{mode}", cwd=workspace)
    session = await open_session(workspace, log, model)
    original_system = session.agent.messages[0].content
    try:
        await apply_agent_profile(session, profile)
        configure_context(session)
        await complete_turn(session, TASK)
        for index in range(11):
            await complete_turn(session, f"Inspect repository module {index}; continue the same task.")
        assert len([request for request in model.requests if request["kind"] == "context_summary"]) == 0
        if mode == "manual":
            result = await compact_session(session, instructions="Preserve the task acceptance criteria.")
            assert result["summary_calls"] == 1
        else:
            configure_context(session, compact_threshold=0.25)
            events = await complete_turn(session, "Continue with the verified implementation choices.")
            assert any(isinstance(event, SummarizationEvent) for event in events)
        assert len([request for request in model.requests if request["kind"] == "context_summary"]) == 1
        compacted = log.replay().messages
        assert any(message.name == "agent_profile" and PROFILE_RULE in str(message.content) for message in compacted)
        assert any(message.name == "execution_profile" for message in compacted)
        assert TASK in {text for message in compacted for text in message.earlier_user_messages or ()}
        assert session.agent.messages[0].content == original_system
        validate_tool_history(compacted)
        SessionService.record_metadata(log, {"auto_compact": True, "compact_threshold": None})
        saved_profile = service.metadata(log)["agent_profile"]
        before_close = [message.model_dump() for message in session.agent.messages]
        await session.aclose()
        log.close()

        log = service.open(f"integration-{mode}", cwd=workspace)
        resumed_model = ScenarioModel(completed_rounds=12)
        session = await open_session(workspace, log, resumed_model, resume=True)
        await apply_agent_profile(session, AgentProfile(**saved_profile))
        configure_context(session)
        assert [message.model_dump() for message in session.agent.messages] == before_close
        assert session.agent.messages[0].content == original_system
        assert session.agent_profile.name == "evidence"
        assert session.execution_profile == "deep"
        assert set(session.agent.tools) <= {"tool_search", "call_tool"}
        await complete_turn(session, "Finish the same task after reopening.")
        main = next(request for request in reversed(resumed_model.requests) if request["kind"] != "context_summary")
        sent_text = "\n".join(str(message.content) for message in main["messages"])
        assert "TASK-OMEGA" in sent_text
        assert "docs/decisions.md" in sent_text
        assert "POLICY-ZEBRA" in sent_text
        assert "relevant dependencies, alternatives and failure cases" in sent_text
        assert main["messages"][0].content == original_system
        assert len([message for message in log.replay().messages if message.name == "agent_profile"]) == 1
        assert len([message for message in log.replay().messages if message.name == "execution_profile"]) == 1
        assert TASK in [message.content for _, message, _ in log.history_messages()]
    finally:
        await session.aclose()
        log.close()
