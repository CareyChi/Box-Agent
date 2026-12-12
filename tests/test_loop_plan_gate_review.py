import pytest

from box_agent.agent import Agent
from box_agent.agent_profiles import set_permission_mode
from box_agent.agent_session import AgentSession
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.events import ToolCallResult
from box_agent.runtime import run_agent_loop
from box_agent.tools.file_tools import WriteTool
from tests.test_core import (
    CountingEchoTool, FunctionCall, LLMResponse, MockLLM, PlanWriteStubTool,
    ToolCall, _echo_tool_calls, _task_msgs,
)


@pytest.mark.parametrize("dynamic", [False, True])
async def test_plan_tool_removed_allows_normal_execution(tmp_path, dynamic):
    echo = CountingEchoTool()
    llm = MockLLM([
        LLMResponse(content="", finish_reason="tool", tool_calls=_echo_tool_calls(1)),
        LLMResponse(content="finished", finish_reason="stop"),
    ])
    agent = Agent(llm, "Box-Agent", [echo], workspace_dir=str(tmp_path))
    exposure = agent.mcp_tool_exposure if dynamic else None
    if dynamic:
        exposure.require_plan_approval_provider = lambda: True
    assert "plan_write" not in agent.tools
    results = [event async for event in run_agent_loop(
        llm=llm, messages=_task_msgs(), tools=agent.tools, workspace_dir=str(tmp_path),
        tool_exposure_manager=exposure, require_plan_approval=True, max_steps=2,
    ) if isinstance(event, ToolCallResult)]
    assert [event.success for event in results] == [True]
    assert echo.calls == 1


async def test_switch_during_serial_call_blocks_sibling_write(tmp_path):
    class SwitchMode(CountingEchoTool):
        async def execute(self, text: str = ""):
            await set_permission_mode(session, "plan")
            return await super().execute(text=text)

    target = tmp_path / "result.txt"
    target.write_text("original", encoding="utf-8")
    write = ToolCall(id="write", type="function", function=FunctionCall(
        name="write_file", arguments={"path": str(target), "content": "changed"},
    ))
    plan = ToolCall(id="plan", type="function", function=FunctionCall(
        name="plan_write", arguments={"action": "set", "title": "Approval plan"},
    ))
    llm = MockLLM([
        LLMResponse(content="", finish_reason="tool", tool_calls=[*_echo_tool_calls(1), write]),
        LLMResponse(content="", finish_reason="tool", tool_calls=[plan]),
    ])
    agent = Agent(llm, "Box-Agent", [SwitchMode(), PlanWriteStubTool(), WriteTool(tmp_path)],
                  workspace_dir=str(tmp_path))
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(), tools=ToolsConfig())
    session = AgentSession(agent, config=config)
    await set_permission_mode(session, "default")
    session.turn_active = True
    results = [event async for event in run_agent_loop(
        llm=llm, messages=_task_msgs(), tools=agent.tools, workspace_dir=str(tmp_path),
        tool_exposure_manager=agent.mcp_tool_exposure, max_steps=3,
    ) if isinstance(event, ToolCallResult)]
    assert [(r.tool_name, r.success) for r in results] == [
        ("echo", True), ("write_file", False), ("plan_write", True),
    ]
    assert "paused until the user approves" in results[1].error
    assert target.read_text(encoding="utf-8") == "original"
