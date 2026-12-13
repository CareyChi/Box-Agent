"""Typed delegation through both existing execution paths and handoff boundaries."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json

import httpx
from openai import AsyncOpenAI
import pytest

from box_agent.agent_profiles import AgentRegistry
from box_agent.agent_session import AgentSession
from box_agent.agent_types import ChildParentPolicy
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.context_control import configure_context
from box_agent.invocation_capabilities import (
    InvocationCapabilities, bind_invocation_capabilities, current_invocation_capabilities,
)
from box_agent.llm import LLMClient, SessionBoundLLM
from box_agent.llm.invocation_policy import bind_invocation_model, bind_invocation_model_context
from box_agent.schema import FunctionCall, LLMProvider, LLMResponse, StreamEvent, ToolCall
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.session_log import SessionLog
from box_agent.tools.base import Tool, ToolResult
from box_agent.tools.engine.execution import invoke_tool_once
from box_agent.tools.file_tools import ReadTool, WriteTool
from box_agent.tools.permissions import CapabilityPolicy, PermissionEngine
from box_agent.tools.skill_loader import SkillLoader
from box_agent.tools.skill_tool import GetSkillTool
from box_agent.tools.sub_agent_handoff import CHECKPOINT_TOOL
from box_agent.tools.sub_agent_tool import SubAgentTool


def define(tmp_path, name="worker", **fields):
    home = tmp_path / "home"
    directory = home / "agents"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name}.json").write_text(json.dumps({"name": name, **fields}), encoding="utf-8")
    return AgentRegistry(tmp_path, home=home)


class FixtureModel:
    model = "fixture"
    provider = "fixture"
    context_window = 64000
    max_output_tokens = 4000
    estimate_text_tokens = LLMClient.estimate_text_tokens

    def __init__(self):
        self.requests = []

    async def generate(self, messages, **kwargs):
        self.requests.append((messages, kwargs))
        return LLMResponse(content="done", finish_reason="stop")

    async def generate_stream(self, messages, **kwargs):
        self.requests.append((messages, kwargs))
        yield StreamEvent(type="text", delta="done")
        yield StreamEvent(type="finish", finish_reason="stop")


class NamedTool(Tool):
    description = "A fixture reader"
    parameters = {"type": "object", "properties": {}}

    def __init__(self, name, aliases=()):
        self._name, self._aliases = name, aliases

    @property
    def name(self):
        return self._name

    @property
    def aliases(self):
        return self._aliases

    async def execute(self, **kwargs):
        return ToolResult(success=True, content="read")


async def test_work_items_require_checkpoint_within_invocation_ceiling_before_model(tmp_path):
    model = FixtureModel()
    tool = SubAgentTool(llm=model, parent_tools={"read_file": ReadTool(str(tmp_path))}, workspace_dir=str(tmp_path))
    with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, ("Read",))):
        result = await tool.execute(task="Inspect", work_items=[{"id": "one", "task": "Inspect evidence"}])
    assert not result.success and "CAPABILITY_CONSTRAINT_CONFLICT" in result.error
    assert "sub_agent_checkpoint" in result.error and model.requests == []


@pytest.mark.parametrize("declared,requested", [
    ([], None), (["read_file"], None), ([CHECKPOINT_TOOL], []),
    ([], [CHECKPOINT_TOOL]), (None, ["read_file"]),
])
async def test_work_items_require_checkpoint_in_type_and_explicit_selection(tmp_path, declared, requested):
    registry = define(tmp_path, tools=declared)
    model = FixtureModel()
    tool = SubAgentTool(llm=model, parent_tools={"read_file": ReadTool(str(tmp_path))})
    tool.set_agent_type_provider(registry.resolve_type)
    result = await tool.execute(task="Inspect", agent_type="worker", required_tools=requested,
                                work_items=[{"id": "one", "task": "Inspect evidence"}])
    assert not result.success
    assert result.raw_output["code"] == "CAPABILITY_CONSTRAINT_CONFLICT"
    assert result.raw_output["tool"] == CHECKPOINT_TOOL
    assert model.requests == []


@pytest.mark.parametrize("selection", ["type", "request", "both", "legacy"])
async def test_legal_checkpoint_selection_executes_and_records_actual_capabilities(tmp_path, selection):
    class CheckpointModel(FixtureModel):
        async def generate_stream(self, messages, **kwargs):
            self.requests.append((deepcopy(messages), kwargs))
            if len(self.requests) == 1:
                yield StreamEvent(type="finish", finish_reason="tool_use", tool_calls=[
                    ToolCall(id="checkpoint", type="function", function=FunctionCall(
                        name=CHECKPOINT_TOOL, arguments={"item_id": "one", "summary": "Verified evidence."},
                    )),
                ])
            else:
                yield StreamEvent(type="text", delta="done")
                yield StreamEvent(type="finish", finish_reason="stop")

    model = CheckpointModel()
    tool = SubAgentTool(llm=model, parent_tools={}, workspace_dir=str(tmp_path))
    arguments = {}
    if selection in {"type", "both"}:
        registry = define(tmp_path, tools=[CHECKPOINT_TOOL])
        tool.set_agent_type_provider(registry.resolve_type)
        arguments["agent_type"] = "worker"
    if selection in {"request", "both"}:
        arguments["required_tools"] = [CHECKPOINT_TOOL]
    parent = SessionLog.create(tmp_path / "sessions", session_id="parent-checkpoint", cwd=tmp_path)
    tool.set_parent_session_log(parent)
    child = None
    try:
        with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, (CHECKPOINT_TOOL,))):
            result = await tool.execute(task="Inspect", work_items=[{"id": "one", "task": "Inspect evidence"}],
                                        **arguments)
        assert result.success, result.error
        assert len(model.requests) == 2
        assert any(message.role == "tool" and "Checkpoint recorded for one." in message.content
                   for message in model.requests[1][0])
        actual_tools = sorted(item.name for item in model.requests[0][1]["tools"])
        assert actual_tools == result.raw_output["resolved_tools"] == [CHECKPOINT_TOOL]
        child = SessionLog.open(tmp_path / "sessions", session_id=result.raw_output["child_session_id"], cwd=tmp_path)
        descriptor = next(event["data"] for event in child.events if event["type"] == "subagent/descriptor")
        assert descriptor["delegation"]["capabilities"] == {"tools": actual_tools, "skills": []}
    finally:
        if child is not None:
            child.close()
        parent.close()


async def test_two_strategies_use_isolated_real_model_requests_and_parent_policy(tmp_path, monkeypatch):
    requests, captured = [], {}

    async def endpoint(request):
        body = json.loads(request.content)
        requests.append(body)
        await asyncio.sleep(0)
        if body.get("stream"):
            pieces = [
                {"id": "fixture", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
                 "choices": [{"index": 0, "delta": {"role": "assistant", "content": "done"}, "finish_reason": None}]},
                {"id": "fixture", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
                 "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            ]
            text = "".join("data: " + json.dumps(piece) + "\n\n" for piece in pieces) + "data: [DONE]\n\n"
            return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"id": "fixture", "object": "chat.completion", "created": 0,
            "model": body["model"], "choices": [{"index": 0, "message": {"role": "assistant", "content": "done"},
                                                    "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 1, "total_tokens": 101}})

    raw = LLMClient(api_key="fictional-key", provider=LLMProvider.OPENAI, model="gpt-5",
                    api_base="https://api.openai.com/v1", max_output_tokens=8000, context_window=96000)
    await raw._client.client.close()
    raw._client.client = AsyncOpenAI(api_key="fictional-key", base_url="https://fixture.invalid/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(endpoint)))
    parent = SessionBoundLLM(raw, reasoning_effort="high")
    parent.set_request_context(session_id="parent-session", turn_id="parent-turn", title="Parent fixture")
    parent.set_auto_model_candidates([
        {"model": "gpt-5.1", "contextWindow": 32000, "maxTokens": 2000},
        {"model": "gpt-5.2", "contextWindow": 48000, "maxTokens": 4000},
    ])
    registry = define(tmp_path, "general", instructions="Use the exact delegated method.", model="gpt-5.1",
                      effort="low", tools=[], execution_profile="fast", auto_compact=False, compact_threshold=0.4)
    define(tmp_path, "batch", model="gpt-5.2", effort="default", tools=["read_file"], execution_profile="deep")
    policy = ChildParentPolicy(thinking_enabled=True, default_thinking_enabled=False, execution_profile="standard")
    (tmp_path / "input.txt").write_text("Fictional input fact.")
    tool = SubAgentTool(llm=parent, parent_tools={"read_file": ReadTool(workspace_dir=str(tmp_path))},
                        workspace_dir=str(tmp_path), thinking_enabled=True)
    tool.set_agent_type_provider(registry.resolve_type)
    tool.set_parent_policy_provider(lambda: policy)
    original_general, original_batch = tool._run_general_loop, tool._run_batch_files

    async def general(**kwargs):
        captured["general"] = kwargs
        return await original_general(**kwargs)

    async def batch(**kwargs):
        captured["batch"] = kwargs
        return await original_batch(**kwargs)

    monkeypatch.setattr(tool, "_run_general_loop", general)
    monkeypatch.setattr(tool, "_run_batch_files", batch)
    try:
        results = await asyncio.gather(
            tool.execute(task="Apply the method", agent_type="general"),
            tool.execute(task="Summarize the file", agent_type="batch", files=["input.txt"]),
        )
        assert all(result.success for result in results), [result.error for result in results]
        assert len(requests) == 2
        by_model = {body["model"]: body for body in requests}
        assert by_model["gpt-5.1"]["reasoning_effort"] == "low"
        assert "reasoning_effort" not in by_model["gpt-5.2"]
        assert by_model["gpt-5.1"]["max_tokens"] == 2000
        assert by_model["gpt-5.2"]["max_tokens"] == 4000
        assert "Fictional input fact." in json.dumps(by_model["gpt-5.2"]["messages"])
        assert captured["general"]["thinking_enabled"] is True
        assert captured["batch"]["thinking_enabled"] is False
        assert captured["general"]["compact_engine"].auto_compact is False
        assert captured["general"]["compact_engine"].compact_threshold == 0.4
        assert captured["general"]["llm"] is not captured["batch"]["llm"]
        assert captured["general"]["token_limit"] < captured["batch"]["token_limit"]
        for kind in ("general", "batch"):
            bound = captured[kind]["llm"]
            assert isinstance(bound, SessionBoundLLM) and bound is not parent
            assert (bound._session_id, bound._turn_id, bound._title) == ("parent-session", "parent-turn", "Parent fixture")
        messages = captured["general"]["messages"]
        assert "Use the exact delegated method." in messages[1].content
        assert "Use the exact delegated method." not in messages[0].content
        assert parent.model == "gpt-5" and parent.max_output_tokens == 8000 and parent.context_window == 96000
        assert parent._delegate._client.reasoning_effort == "high"
        assert tool._thinking_enabled is True and policy.execution_profile == "standard" and policy.auto_compact
    finally:
        await raw.aclose()


@pytest.mark.parametrize("requested,expected", [(None, {"read_file"}), ([], set())])
async def test_type_collections_supply_defaults_and_preserve_explicit_empty(tmp_path, monkeypatch, requested, expected):
    registry = define(tmp_path, tools=["read"], skills=[])
    reader = NamedTool("read_file", ("read",))
    tool = SubAgentTool(llm=FixtureModel(), parent_tools={"read_file": reader, "grep": NamedTool("grep")})
    tool.set_agent_type_provider(registry.resolve_type)
    seen = []

    async def capture(**kwargs):
        seen.append(kwargs["child_tools"])
        return ToolResult(success=True)

    monkeypatch.setattr(tool, "_run_general_loop", capture)
    result = await tool.execute(task="Inspect", agent_type="worker", required_tools=requested)
    assert result.success, result.error
    assert set(seen[0]) == expected
    outside = await tool.execute(task="Inspect", agent_type="worker", required_tools=["grep"])
    assert not outside.success and outside.raw_output["code"] == "CAPABILITY_CONSTRAINT_CONFLICT"
    assert len(seen) == 1


async def test_nullable_type_uses_original_defaults_and_parent_compaction_policy(tmp_path, monkeypatch):
    registry = define(tmp_path, tools=None, skills=None, permission_mode=None, auto_compact=None, compact_threshold=None)
    model = FixtureModel()
    tool = SubAgentTool(llm=model, parent_tools={"read_file": NamedTool("read_file")})
    tool.set_agent_type_provider(registry.resolve_type)
    tool.set_parent_policy_provider(lambda: ChildParentPolicy(execution_profile="deep", auto_compact=False, compact_threshold=0.25))
    seen = []

    async def capture(**kwargs):
        seen.append(kwargs)
        return ToolResult(success=True)

    monkeypatch.setattr(tool, "_run_general_loop", capture)
    assert (await tool.execute(task="Inspect", agent_type="worker")).success
    assert set(seen[0]["child_tools"]) == {"read_file"}
    assert seen[0]["compact_engine"].auto_compact is False
    assert seen[0]["compact_engine"].compact_threshold == 0.25
    assert "Investigate the relevant dependencies" in seen[0]["messages"][1].content


async def test_managed_session_compaction_policy_is_inherited_by_actual_child_loops(tmp_path, monkeypatch):
    define(tmp_path, "omitted", tools=[])
    define(tmp_path, "nullable", tools=[], auto_compact=None, compact_threshold=None)
    define(tmp_path, "override", tools=[], auto_compact=True, compact_threshold=0.7)
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))
    model = FixtureModel()
    tool = SubAgentTool(llm=model, parent_tools={}, workspace_dir=str(tmp_path))
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(enable_memory=False),
                    tools=ToolsConfig(enable_mcp=False, enable_skills=False))
    session = await AgentSession.open(
        config=config, options=SessionOptions(profile="python", workspace_dir=tmp_path),
        host=HostBindings(llm_client=model, tools=[tool], system_prompt="Fixture system contract."),
    )
    engines = {}
    original = tool._run_general_loop

    async def capture(**kwargs):
        engines[kwargs["title"]] = kwargs["compact_engine"]
        return await original(**kwargs)

    monkeypatch.setattr(tool, "_run_general_loop", capture)
    try:
        configure_context(session, auto_compact=False, compact_threshold=0.25)
        parent_state = session._context_threshold_state
        results = await asyncio.gather(*(
            tool.execute(task="Inspect the fixture", title=name, agent_type=name)
            for name in ("omitted", "nullable", "override")
        ))
        assert all(result.success for result in results), [result.error for result in results]
        assert len(model.requests) == 3
        for name in ("omitted", "nullable"):
            assert engines[name].auto_compact is False
            assert engines[name].compact_threshold == 0.25
        assert engines["override"].auto_compact is True
        assert engines["override"].compact_threshold == 0.7
        assert len({id(engine.threshold_state) for engine in engines.values()}) == 3
        assert all(engine.threshold_state is not parent_state for engine in engines.values())
        assert session.context_policy == {"auto_compact": False, "compact_threshold": 0.25, "token_budget": None}
        assert session._context_threshold_state is parent_state
    finally:
        await session.aclose()


@pytest.mark.parametrize("setting", [{"permission_mode": "default"}, {"permission_mode": "plan"},
                                      {"auto_compact": False}, {"compact_threshold": 0.5}])
async def test_batch_rejects_unsupported_nonnull_child_lifecycle_controls(tmp_path, setting):
    registry = define(tmp_path, **setting)
    model = FixtureModel()
    tool = SubAgentTool(llm=model, parent_tools={"read_file": ReadTool(workspace_dir=str(tmp_path))},
                        workspace_dir=str(tmp_path))
    tool.set_agent_type_provider(registry.resolve_type)
    result = await tool.execute(task="Inspect", agent_type="worker", files=["input.txt"])
    assert not result.success and result.raw_output["code"] == "CAPABILITY_CONSTRAINT_CONFLICT"
    assert not model.requests


async def test_batch_accepts_null_controls_and_preserves_type_write_scope_requirements(tmp_path):
    registry = define(tmp_path, permission_mode=None, auto_compact=None, compact_threshold=None)
    (tmp_path / "input.txt").write_text("input")
    model = FixtureModel()
    reader, writer = ReadTool(workspace_dir=str(tmp_path)), WriteTool(workspace_dir=str(tmp_path))
    tool = SubAgentTool(llm=model, parent_tools={reader.name: reader, writer.name: writer}, workspace_dir=str(tmp_path))
    tool.set_agent_type_provider(registry.resolve_type)
    assert (await tool.execute(task="Inspect", agent_type="worker", files=["input.txt"], required_tools=["read_file"])).success
    define(tmp_path, "writer", tools=["write_file"])
    outcome = await tool.execute(task="Create a file", agent_type="writer")
    assert not outcome.success and outcome.raw_output["code"] == "INVALID_DELEGATION_SPEC"
    assert "write_scope" in outcome.raw_output["invalid_fields"]
    assert not (tmp_path / "created.txt").exists()


@pytest.mark.parametrize("read_mode", ["reader", "no_reader", "batch"])
async def test_fast_profile_uses_references_only_with_reader_and_never_truncates_selected_skills(tmp_path, read_mode):
    root = tmp_path / "skills" / "review"
    root.mkdir(parents=True)
    body = "EXPLICIT METHOD LINE\n" * 500
    (root / "SKILL.md").write_text("---\nname: review\ndescription: Review method\n---\n" + body)
    loader = SkillLoader(tmp_path / "skills")
    loader.discover_skills()
    registry = define(tmp_path, execution_profile="fast", skills=["review"])
    model = FixtureModel()
    parent_get = GetSkillTool(loader)
    tools = {"get_skill": parent_get, "read_file": ReadTool(workspace_dir=str(tmp_path))}
    tool = SubAgentTool(llm=model, parent_tools=tools, workspace_dir=str(tmp_path))
    tool.set_agent_type_provider(registry.resolve_type)
    tool.set_skill_provider(lambda: loader)
    (tmp_path / "input.txt").write_text("small input")
    result = await tool.execute(task="Apply the method", agent_type="worker",
        required_tools={"reader": ["get_skill"], "no_reader": [], "batch": ["read_file"]}[read_mode],
        files=["input.txt"] if read_mode == "batch" else None)
    assert result.success, result.error
    text = "\n".join(message.content if isinstance(message.content, str) else json.dumps(message.content)
                     for message in model.requests[0][0])
    assert (body.strip() in text) is (read_mode != "reader")
    if read_mode == "reader":
        assert "Read the assigned Skills before applying their steps" in text
    assert not parent_get.blocked_skill_names


@pytest.mark.parametrize("access", ["all", "specifier", "directory", "dependency"])
async def test_fast_references_require_actual_read_access_to_the_entire_skill_closure(tmp_path, access):
    work = tmp_path / "work"
    work.mkdir()
    root = (tmp_path if access == "directory" else work) / "skills"
    paths = {}
    for name, dependency in (("method", "required_skills: [evidence]\n"), ("evidence", "")):
        path = root / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(f"---\nname: {name}\ndescription: Fixture method\n{dependency}---\n{name.upper()}_BODY_REQUIRED\n")
        paths[name] = path
    loader = SkillLoader(root)
    loader.discover_skills()
    registry = define(work, tools=["read_file"], skills=["method"], execution_profile="fast")
    reader = ReadTool(workspace_dir=str(work), permission_engine=PermissionEngine(
        CapabilityPolicy(filesystem_scope="session_workspace"), work,
    ))

    class ReadingModel(FixtureModel):
        async def generate_stream(self, messages, **kwargs):
            self.requests.append((deepcopy(messages), kwargs))
            if len(self.requests) == 1:
                yield StreamEvent(type="finish", finish_reason="tool_use", tool_calls=[
                    ToolCall(id=name, type="function", function=FunctionCall(
                        name="read_file", arguments={"path": str(path)},
                    )) for name, path in paths.items()
                ])
            else:
                yield StreamEvent(type="text", delta="done")
                yield StreamEvent(type="finish", finish_reason="stop")

    model = ReadingModel()
    tool = SubAgentTool(llm=model, parent_tools={reader.name: reader}, workspace_dir=str(work))
    tool.set_agent_type_provider(registry.resolve_type)
    tool.set_skill_provider(lambda: loader)
    read_rule = {"specifier": "Read(data/**)", "dependency": "Read(skills/method/**)"}.get(access, "Read")
    with bind_invocation_capabilities(InvocationCapabilities.from_rules(work, ("sub_agent", read_rule))):
        result = await invoke_tool_once(tool, {"task": "Apply the complete assigned method", "agent_type": "worker"})
    assert result.success, result.error
    assert len(model.requests) == 2
    initial = str(model.requests[0][0])
    for name in paths:
        assert (f"{name.upper()}_BODY_REQUIRED" in initial) is (access != "all")
    assert ("Read the assigned Skills before applying their steps" in initial) is (access == "all")
    tool_messages = [message.content for message in model.requests[1][0] if message.role == "tool"]
    assert len(tool_messages) == 2
    assert any(message.startswith("Error:") for message in tool_messages) is (access != "all")
    if access == "all":
        assert all(any(f"{name.upper()}_BODY_REQUIRED" in message for message in tool_messages) for name in paths)
    assert [item.name for item in model.requests[0][1]["tools"]] == ["read_file"]


@pytest.mark.parametrize("execution_profile", ["fast", "standard"])
async def test_unreadable_skill_references_fail_before_model_when_full_bodies_exceed_budget(tmp_path, execution_profile):
    directory = tmp_path / "skills" / "large"
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        "---\nname: large\ndescription: Large method\n---\n" + "REQUIRED_METHOD_LINE\n" * 5000,
    )
    loader = SkillLoader(tmp_path / "skills")
    loader.discover_skills()
    registry = define(tmp_path, tools=["read_file"], skills=["large"], execution_profile=execution_profile)
    model = FixtureModel()
    tool = SubAgentTool(llm=model, parent_tools={"read_file": ReadTool(str(tmp_path))},
                        token_limit=3000, workspace_dir=str(tmp_path))
    tool.set_agent_type_provider(registry.resolve_type)
    tool.set_skill_provider(lambda: loader)
    with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, ("Read(data/**)",))):
        result = await tool.execute(task="Apply the complete method", agent_type="worker")
    assert not result.success
    assert result.raw_output["code"] == "SKILL_REFERENCE_BUDGET_EXCEEDED"
    assert result.raw_output["has_skill_reader"] is False
    assert model.requests == []


async def test_standard_type_cannot_remove_parent_skill_restrictions_and_invalid_lists_are_structured(tmp_path):
    root = tmp_path / "skills" / "research-synthesis"
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text("---\nname: research-synthesis\ndescription: Research method\n---\nMethod")
    loader = SkillLoader(tmp_path / "skills")
    loader.discover_skills()
    registry = define(tmp_path, execution_profile="standard", skills=["research-synthesis"])
    model = FixtureModel()
    parent = GetSkillTool(loader, blocked_skill_names={"research-synthesis"})
    tool = SubAgentTool(llm=model, parent_tools={"get_skill": parent})
    tool.set_agent_type_provider(registry.resolve_type)
    tool.set_skill_provider(lambda: loader)
    denied = await tool.execute(task="Research", agent_type="worker", required_tools=["get_skill"])
    assert not denied.success and not model.requests
    malformed = await tool.execute(task="Research", agent_type="worker", skills=[{}])
    assert not malformed.success and malformed.raw_output["code"] == "INVALID_DELEGATION_SPEC"


async def test_general_compaction_state_is_owned_by_each_parallel_child(tmp_path, monkeypatch):
    registry = define(tmp_path, auto_compact=True, compact_threshold=0.5)
    tool = SubAgentTool(llm=FixtureModel(), parent_tools={})
    tool.set_agent_type_provider(registry.resolve_type)
    engines = []
    both = asyncio.Event()

    async def capture(**kwargs):
        engine = kwargs["compact_engine"]
        assert not engine.threshold_state.suspended
        engines.append(engine)
        engine.threshold_state.suspended = True
        if len(engines) == 2:
            both.set()
        await asyncio.wait_for(both.wait(), 2)
        return ToolResult(success=True)

    monkeypatch.setattr(tool, "_run_general_loop", capture)
    results = await asyncio.gather(*(tool.execute(task=f"Child {index}", agent_type="worker", required_tools=[]) for index in range(2)))
    assert all(result.success for result in results)
    assert engines[0] is not engines[1] and engines[0].threshold_state is not engines[1].threshold_state


@pytest.mark.parametrize("batch", [False, True])
async def test_invocation_path_ceiling_remains_effective_in_both_child_strategies(tmp_path, monkeypatch, batch):
    registry = define(tmp_path, tools=["read_file"])
    (tmp_path / "allowed.txt").write_text("permitted")
    (tmp_path / "other.txt").write_text("outside invocation")
    reader = ReadTool(workspace_dir=str(tmp_path))
    tool = SubAgentTool(llm=FixtureModel(), parent_tools={reader.name: reader}, workspace_dir=str(tmp_path))
    tool.set_agent_type_provider(registry.resolve_type)
    called = []
    original = reader.execute

    async def record(**kwargs):
        called.append(kwargs)
        return await original(**kwargs)

    monkeypatch.setattr(reader, "execute", record)
    if not batch:
        async def child(**kwargs):
            return await tool._invoke_with_permission_retry(kwargs["child_tools"]["read_file"], {"path": "other.txt"})
        monkeypatch.setattr(tool, "_run_general_loop", child)
    ceiling = InvocationCapabilities.from_rules(tmp_path, ("Read(allowed.txt)",))
    with bind_invocation_capabilities(ceiling):
        result = await tool.execute(task="Read the target", agent_type="worker", files=["other.txt"] if batch else None)
    assert not result.success
    assert "INVOCATION_CAPABILITY_DENIED" in str(result.raw_output) + str(result.error)
    assert not called
    assert current_invocation_capabilities().snapshot()["groups"] == []


async def test_handoff_freezes_type_roots_and_capability_specifiers_and_is_single_use(tmp_path, monkeypatch):
    skill_root = tmp_path / "skills"
    for name, dependency in (("review", "required_skills: [evidence]\n"), ("evidence", "")):
        directory = skill_root / name
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Fixture\n{dependency}---\n{name} method")
    loader = SkillLoader(skill_root)
    loader.discover_skills()
    registry = define(tmp_path, tools=["read_file", CHECKPOINT_TOOL], skills=["review"], instructions="Frozen original method.")
    reader = ReadTool(workspace_dir=str(tmp_path))
    tool = SubAgentTool(llm=FixtureModel(), parent_tools={reader.name: reader}, workspace_dir=str(tmp_path))
    tool.set_agent_type_provider(registry.resolve_type)
    tool.set_skill_provider(lambda: loader)
    captured = []

    async def wrapup(**kwargs):
        captured.append((kwargs, current_invocation_capabilities()))
        return kwargs["wrapup_result"]()

    monkeypatch.setattr(tool, "_run_general_loop", wrapup)
    ceiling = InvocationCapabilities.from_rules(tmp_path, ("Read(allowed.txt)", "sub_agent_checkpoint"))
    with bind_invocation_capabilities(ceiling):
        first = await tool.execute(task="Inspect", agent_type="worker", work_items=[{"id": "a", "task": "Inspect the evidence"}])
    reference = first.raw_output["resume_from"]
    original, _ = tool._pending_handoffs[reference]
    snapshot = original["_snapshot"]
    assert original["skills"] == ["review"]
    assert original["required_tools"] == ["read_file", CHECKPOINT_TOOL]
    assert snapshot["capabilities"]["tools"] == sorted(captured[0][0]["child_tools"]) == ["read_file", CHECKPOINT_TOOL]
    assert set(snapshot["capabilities"]["skills"]) == {"review", "evidence"}
    assert snapshot["agent_type"]["instructions"] == "Frozen original method."
    assert snapshot["invocation_capabilities"] == ceiling.snapshot()
    json.dumps(snapshot)
    define(tmp_path, instructions="Changed type with broader tools.", tools=["read_file", "bash"])

    async def resumed(**kwargs):
        captured.append((kwargs, current_invocation_capabilities()))
        return ToolResult(success=True)

    monkeypatch.setattr(tool, "_run_general_loop", resumed)
    forbidden = await tool.execute(task="Continue", resume_from=reference, agent_type="worker")
    assert not forbidden.success and reference in tool._pending_handoffs
    result = await tool.execute(task="Continue", resume_from=reference)
    assert result.success, result.error
    assert "Frozen original method." in captured[1][0]["messages"][1].content
    assert "Changed type" not in captured[1][0]["messages"][1].content
    assert captured[1][1].check_invocation(reader, {"path": "other.txt"}) is not None
    assert reference not in tool._pending_handoffs
    assert (await tool.execute(task="Continue", resume_from=reference)).raw_output["code"] == "SUB_AGENT_HANDOFF_UNAVAILABLE"


async def test_handoff_does_not_restore_currently_revoked_tool(tmp_path, monkeypatch):
    registry = define(tmp_path, tools=["read_file", CHECKPOINT_TOOL])
    parent_tools = {"read_file": ReadTool(workspace_dir=str(tmp_path))}
    tool = SubAgentTool(llm=FixtureModel(), parent_tools=parent_tools)
    tool.set_agent_type_provider(registry.resolve_type)
    tool.set_tool_provider(lambda: parent_tools)

    async def wrapup(**kwargs):
        return kwargs["wrapup_result"]()

    monkeypatch.setattr(tool, "_run_general_loop", wrapup)
    initial = await tool.execute(task="Inspect", agent_type="worker", work_items=[{"id": "a", "task": "Inspect"}])
    parent_tools.clear()
    result = await tool.execute(task="Continue", resume_from=initial.raw_output["resume_from"])
    assert not result.success and result.raw_output["code"] == "REQUIRED_TOOL_NOT_FOUND"


@pytest.mark.parametrize("checkpoint_allowed", [False, True])
async def test_handoff_revalidates_current_checkpoint_ceiling(tmp_path, monkeypatch, checkpoint_allowed):
    registry = define(tmp_path, tools=[CHECKPOINT_TOOL])
    model = FixtureModel()
    tool = SubAgentTool(llm=model, parent_tools={})
    tool.set_agent_type_provider(registry.resolve_type)
    original = tool._run_general_loop

    async def wrapup(**kwargs):
        return kwargs["wrapup_result"]()

    monkeypatch.setattr(tool, "_run_general_loop", wrapup)
    first = await tool.execute(task="Inspect", agent_type="worker", work_items=[{"id": "one", "task": "Inspect"}])
    reference = first.raw_output["resume_from"]
    frozen = tool._pending_handoffs[reference][0]["_snapshot"]
    assert frozen["capabilities"] == {"tools": [CHECKPOINT_TOOL], "skills": []}
    monkeypatch.setattr(tool, "_run_general_loop", original)
    rules = (CHECKPOINT_TOOL,) if checkpoint_allowed else ()
    with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, rules)):
        result = await tool.execute(task="Continue", resume_from=reference)
    assert result.success is checkpoint_allowed, result.error
    assert len(model.requests) == int(checkpoint_allowed)
    if checkpoint_allowed:
        assert [item.name for item in model.requests[0][1]["tools"]] == [CHECKPOINT_TOOL]
    else:
        assert result.raw_output["code"] == "CAPABILITY_CONSTRAINT_CONFLICT"
    assert reference not in tool._pending_handoffs


@pytest.mark.parametrize("new_limits", [None, (64000, 8000), (16000, 1000)], ids=["revoked", "larger", "smaller"])
async def test_handoff_revalidates_model_authorization_and_cannot_expand_frozen_budgets(tmp_path, monkeypatch, new_limits):
    raw = LLMClient(api_key="fictional-key", provider=LLMProvider.OPENAI, model="gpt-5",
                    api_base="https://api.openai.com/v1", max_output_tokens=8000, context_window=96000)
    parent = SessionBoundLLM(raw, reasoning_effort="high")
    parent.set_auto_model_candidates([{"model": "gpt-5.1", "contextWindow": 32000, "maxTokens": 2000}])
    registry = define(tmp_path, model="gpt-5.1", effort="low", tools=[CHECKPOINT_TOOL])
    tool = SubAgentTool(llm=parent, parent_tools={})
    tool.set_agent_type_provider(registry.resolve_type)
    tool.set_parent_policy_provider(lambda: ChildParentPolicy(thinking_enabled=True, default_thinking_enabled=False))

    async def wrapup(**kwargs):
        return kwargs["wrapup_result"]()

    monkeypatch.setattr(tool, "_run_general_loop", wrapup)
    try:
        initial = await tool.execute(task="Inspect", agent_type="worker", work_items=[{"id": "a", "task": "Inspect"}])
        reference = initial.raw_output["resume_from"]
        frozen = tool._pending_handoffs[reference][0]["_snapshot"]
        assert frozen["model"]["model"] == "gpt-5.1"
        parent.set_auto_model_candidates([] if new_limits is None else [
            {"model": "gpt-5.1", "contextWindow": new_limits[0], "maxTokens": new_limits[1]},
        ])
        seen = []

        async def resume(**kwargs):
            seen.append(kwargs)
            return ToolResult(success=True)

        monkeypatch.setattr(tool, "_run_general_loop", resume)
        result = await tool.execute(task="Continue", resume_from=reference)
        assert result.success is (new_limits is not None), result.error
        if new_limits is None:
            assert result.raw_output["code"] == "CAPABILITY_CONSTRAINT_CONFLICT" and not seen
        else:
            child = seen[0]["llm"]
            assert child.context_window == min(32000, new_limits[0])
            assert child.max_output_tokens == child._delegate._client.max_output_tokens == min(2000, new_limits[1])
            assert child._delegate._client.reasoning_effort == "low"
            assert seen[0]["thinking_enabled"] is True
        assert parent.model == "gpt-5" and parent.max_output_tokens == 8000
        assert parent._delegate._client.reasoning_effort == "high"
        assert reference not in tool._pending_handoffs
    finally:
        await raw.aclose()


async def test_nested_command_binding_supplies_child_model_and_true_default_thinking(tmp_path, monkeypatch):
    raw = LLMClient(api_key="fictional-key", provider=LLMProvider.OPENAI, model="gpt-5",
                    api_base="https://api.openai.com/v1", max_output_tokens=8000, context_window=96000)
    parent = SessionBoundLLM(raw, reasoning_effort="high")
    parent.set_auto_model_candidates([{"model": "gpt-5.1", "contextWindow": 32000, "maxTokens": 2000}])
    invocation = bind_invocation_model(parent, model="gpt-5.1", thinking_enabled=True, default_thinking_enabled=False)
    registry = define(tmp_path, model="gpt-5.1", effort="default", tools=[])
    tool = SubAgentTool(llm=FixtureModel(), parent_tools={}, thinking_enabled=True)
    tool.set_agent_type_provider(registry.resolve_type)
    observed = []

    async def capture(**kwargs):
        observed.append(kwargs)
        return ToolResult(success=True)

    monkeypatch.setattr(tool, "_run_general_loop", capture)
    try:
        with bind_invocation_model_context(invocation):
            result = await tool.execute(task="Inspect", agent_type="worker")
        assert result.success, result.error
        assert observed[0]["llm"].model == "gpt-5.1"
        assert observed[0]["thinking_enabled"] is False
        assert not hasattr(observed[0]["llm"]._delegate._client, "reasoning_effort")
        assert invocation.llm._delegate._client.reasoning_effort == "high"
        assert tool._llm.model == "fixture" and tool._thinking_enabled is True
    finally:
        await raw.aclose()


async def test_child_descriptor_persists_the_resolved_type_and_actual_capabilities(tmp_path):
    registry = define(tmp_path, instructions="Recorded method.", tools=[], execution_profile="fast")
    parent = SessionLog.create(tmp_path / "sessions", session_id="parent-fixture", cwd=tmp_path)
    tool = SubAgentTool(llm=FixtureModel(), parent_tools={}, workspace_dir=str(tmp_path))
    tool.set_parent_session_log(parent)
    tool.set_agent_type_provider(registry.resolve_type)
    child = None
    try:
        result = await tool.execute(task="Inspect", agent_type="worker")
        assert result.success, result.error
        child = SessionLog.open(tmp_path / "sessions", session_id=result.raw_output["child_session_id"], cwd=tmp_path)
        descriptor = next(event["data"] for event in child.events if event["type"] == "subagent/descriptor")
        snapshot = descriptor["delegation"]
        assert snapshot["agent_type"]["revision"] == registry.resolve_type("worker").revision
        assert snapshot["agent_type"]["instructions"] == "Recorded method."
        assert snapshot["capabilities"] == {"tools": [], "skills": []}
        assert snapshot["model"]["model"] == "fixture"
        assert snapshot["policy"]["execution_profile"] == "fast"
        assert snapshot["invocation_capabilities"] == {"schemaVersion": 1, "groups": []}
        assert "Recorded method." in child.replay().messages[0].content
    finally:
        if child is not None:
            child.close()
        parent.close()
