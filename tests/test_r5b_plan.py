"""R5 返修：发布计划、调用准入快照和计划读取。"""

import pytest

from box_agent.agent import Agent
from box_agent.events import DoneEvent, ToolCallResult, ToolCallStart
from box_agent.runtime import run_agent_loop
from box_agent.schema import FunctionCall, LLMResponse, ToolCall
from box_agent.tools.base import ToolResult
from box_agent.tools.file_tools import WriteTool
from box_agent.tools.plan_tool import PlanReadTool, PlanStore, PlanWriteTool
from tests.test_core import MockLLM, PlanWriteStubTool, _task_msgs


def _call(key, name, **arguments):
    return ToolCall(id=key, type="function", function=FunctionCall(name=name, arguments=arguments))


def _step(*calls):
    return LLMResponse(content="", finish_reason="tool", tool_calls=list(calls))


async def test_clear_keeps_gate_open_and_retries_until_plan_is_published(tmp_path):
    store = PlanStore()
    store.set(title="旧计划")
    llm = MockLLM([
        _step(_call("clear", "plan_write", action="clear")),
        LLMResponse(content="准备中", finish_reason="stop"),
        _step(_call("set", "plan_write", action="set", title="新计划")),
    ])
    events = [event async for event in run_agent_loop(
        llm=llm, messages=_task_msgs(), tools={"plan_write": PlanWriteTool(store)},
        workspace_dir=str(tmp_path), require_plan_approval=True, max_steps=5,
    ) if isinstance(event, (ToolCallResult, DoneEvent))]
    clear = events[0]
    assert clear.success and clear.raw_output["action"] == "clear"
    assert clear.raw_output["plan"] is None and "approval" not in clear.raw_output
    assert len(events) == 3
    assert events[1].tool_call_id == "set" and events[1].success
    published = events[1].raw_output
    assert published["plan"]["title"] == "新计划"
    assert published["plan"]["status"] == "draft"
    assert published["approval"]["state"] == "pending"
    assert published["approval"]["plan_id"] == published["plan"]["id"]
    assert isinstance(events[2], DoneEvent)


async def test_published_plan_keeps_approval_in_bounded_preview(tmp_path):
    class LongPlan(PlanWriteTool):
        async def execute(self, **arguments):
            return await super().execute(**arguments, objective="x" * 70000)

    llm = MockLLM([_step(_call("publish", "plan_write", action="set", title="长计划"))])
    results = [event async for event in run_agent_loop(
        llm=llm, messages=_task_msgs(), tools={"plan_write": LongPlan(PlanStore())},
        workspace_dir=str(tmp_path), require_plan_approval=True, max_steps=3,
    ) if isinstance(event, ToolCallResult)]
    published = results[0].raw_output
    assert published["preview"] is True and published["plan"]["title"] == "长计划"
    assert published["plan"]["status"] == "draft"
    assert published["approval"]["state"] == "pending"
    assert published["approval"]["plan_id"] == published["plan"]["id"]


@pytest.mark.parametrize("payload", [
    None,
    {"type": "plan_snapshot", "action": "set", "plan": {}},
    {"type": "plan_snapshot", "action": "set", "plan": None},
    {"type": "plan_snapshot", "action": "clear", "plan": {"title": "旧计划"}},
])
async def test_unpublished_success_does_not_request_organic_approval(tmp_path, payload):
    class NoPublication(PlanWriteStubTool):
        async def execute(self, **kwargs):
            return ToolResult(success=True, content="ok", raw_output=payload)

    llm = MockLLM([
        _step(_call("empty", "plan_write", action="set")),
        LLMResponse(content="继续执行", finish_reason="stop"),
    ])
    events = [event async for event in run_agent_loop(
        llm=llm, messages=_task_msgs(), tools={"plan_write": NoPublication()},
        workspace_dir=str(tmp_path), pause_after_plan_write=True, max_steps=4,
    ) if isinstance(event, (ToolCallResult, DoneEvent))]
    assert events[0].success and events[0].raw_output == payload
    assert events[-1].final_content == "继续执行"


@pytest.mark.parametrize("first_pending", [True, False])
async def test_stable_prefix_invocation_rechecks_preserve_admission_mode(tmp_path, first_pending):
    class ParallelPlan(PlanWriteStubTool):
        parallel_safe = True
        _model_exposure_direct = True

    llm = MockLLM([
        _step(*(_call(key, "plan_write", action="set", title=key) for key in ("first", "second"))),
        LLMResponse(content="done", finish_reason="stop"),
    ])
    agent = Agent(llm, "Box-Agent", [ParallelPlan()], workspace_dir=str(tmp_path), tool_interface_version=2)
    pending = first_pending
    agent.mcp_tool_exposure.require_plan_approval_provider = lambda: pending
    results = {}
    async for event in run_agent_loop(
        llm=llm, messages=_task_msgs(), tools=agent.tools, workspace_dir=str(tmp_path),
        tool_exposure_manager=agent.mcp_tool_exposure, max_steps=4, max_parallel_tools=2,
    ):
        if isinstance(event, ToolCallStart) and event.tool_call_id == "second":
            # 第一项已准入，但尚未经过稳定前缀工具的调度前复核。
            assert not results
            pending = not first_pending
        if isinstance(event, ToolCallResult):
            assert event.success, event.error
            results[event.tool_call_id] = event.raw_output
    assert set(results) == {"first", "second"}
    for key, required in (("first", first_pending), ("second", not first_pending)):
        assert (results[key].get("approval", {}).get("state") == "pending") is required
        assert results[key]["plan"]["status"] == ("draft" if required else "active")


async def test_plan_read_allowed_without_releasing_write_gate(tmp_path):
    store = PlanStore()
    store.set(title="已有计划")
    target = tmp_path / "unapproved.txt"
    llm = MockLLM([
        _step(_call("read", "plan_read")),
        _step(_call("write", "write_file", path=str(target), content="changed")),
        _step(_call("set", "plan_write", action="set", title="新计划")),
    ])
    results = [event async for event in run_agent_loop(
        llm=llm, messages=_task_msgs(), tools={
            "plan_write": PlanWriteTool(store), "plan_read": PlanReadTool(store),
            "write_file": WriteTool(tmp_path),
        }, workspace_dir=str(tmp_path), require_plan_approval=True, max_steps=5,
    ) if isinstance(event, ToolCallResult)]
    read, write, publish = results
    assert read.success and read.raw_output["plan"]["title"] == "已有计划"
    assert "approval" not in read.raw_output
    assert not write.success and "paused until the user approves" in write.error
    assert not target.exists()
    assert publish.success and publish.raw_output["approval"]["state"] == "pending"
