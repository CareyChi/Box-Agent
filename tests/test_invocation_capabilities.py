import asyncio
from collections import OrderedDict
from copy import deepcopy
from types import SimpleNamespace

import pytest

from box_agent.invocation_capabilities import (
    InvocationCapabilities, InvocationCapabilityEvents, bind_invocation_capabilities,
    current_invocation_capabilities, is_invocation_transport,
)
from box_agent.kernel.hook_types import BeforeToolDecision
from box_agent.plugins.hooks import HookSpec
from box_agent.runtime import run_agent_loop
from box_agent.schema import LLMResponse, Message
from box_agent.tools.base import Tool, ToolInvocationContext, ToolResult
from box_agent.tools.delegated_budget import DelegatedBudget
from box_agent.tools.engine.contracts import PreparedTools, ToolDefinitionView
from box_agent.tools.engine.execution import invoke_tool_once
from box_agent.tools.file_tools import ReadTool
from box_agent.tools.mcp_tool_catalog import MCPToolCatalog
from box_agent.tools.mcp_tool_search import ToolSearchTool
from box_agent.tools.skill_loader import SkillLoader
from box_agent.tools.skill_tool import GetSkillTool
from box_agent.tools.tool_call_tool import CallTool
from tests.test_permission_rules_execution import rules_at
from tests.test_waiting_for_user import _SequenceLLM, _call


class ReadProbe(Tool):
    name = "read_file"
    description = "Record the path that reached a real invocation."
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

    def __init__(self):
        self.paths = []

    async def execute(self, path):
        await asyncio.sleep(0)
        self.paths.append(path)
        return ToolResult(success=True, content=path)


def test_inherit_empty_intersection_and_specifier_snapshots(tmp_path, monkeypatch):
    tool = ReadProbe()
    inherit = InvocationCapabilities.from_rules(tmp_path, None)
    empty = InvocationCapabilities.from_rules(tmp_path, [])
    assert inherit.allows_tool(tool)
    assert inherit.snapshot() == {"schemaVersion": 1, "groups": []}
    assert not empty.allows_tool(tool)
    assert empty.check_invocation(tool, {"path": "src/ok.txt"}) is not None
    parent = InvocationCapabilities.from_rules(tmp_path, ["Read(src/**)"])
    child = InvocationCapabilities.from_rules(tmp_path, ["Read(src/*.txt)"])
    combined = parent.intersect(child)
    assert combined.allows_tool(tool)
    assert combined.check_invocation(tool, {"path": "src/ok.txt"}) is None
    assert combined.check_invocation(tool, {"path": "src/other.py"}) is not None
    assert combined.check_invocation(tool, {"path": "private/ok.txt"}) is not None
    snapshot = combined.snapshot()
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    restored = InvocationCapabilities.from_snapshot(deepcopy(snapshot))
    snapshot["groups"][0]["rules"].clear()
    assert restored.check_invocation(tool, {"path": "src/ok.txt"}) is None
    assert restored.intersect(empty).check_invocation(tool, {"path": "src/ok.txt"}) is not None


@pytest.mark.parametrize("snapshot", [
    {}, {"schemaVersion": True, "groups": []}, {"schemaVersion": 2, "groups": []},
    {"schemaVersion": 1, "groups": None},
    {"schemaVersion": 1, "groups": [{"workspace": "relative", "rules": []}]},
])
def test_invalid_capability_snapshots_are_rejected(snapshot):
    with pytest.raises(ValueError):
        InvocationCapabilities.from_snapshot(snapshot)


@pytest.mark.parametrize(("command", "allowed"), [
    ("echo first && echo second", True), ("echo first && rm second", False),
    ("echo $(rm second)", False), ("echo '$(rm literal)'", True),
])
def test_compound_shell_ceiling_requires_every_subcommand(tmp_path, command, allowed):
    cap = InvocationCapabilities.from_rules(tmp_path, ["Bash(echo:*)"])
    error = cap.check_invocation(SimpleNamespace(name="bash"), {"command": command})
    assert (error is None) is allowed


def test_mcp_identity_and_two_workspaces_keep_each_rule_origin(tmp_path):
    allowed = SimpleNamespace(name="mcp__normalized__lookup__hash", server_name="fixture.server", remote_name="lookup")
    denied = SimpleNamespace(name="mcp__normalized__other__hash", server_name="fixture.server", remote_name="other")
    cap = InvocationCapabilities.from_rules(tmp_path, ["mcp__fixture.server__lookup"])
    assert cap.allows_tool(allowed) and cap.check_invocation(allowed, {}) is None
    assert not cap.allows_tool(denied) and cap.check_invocation(denied, {}) is not None
    other = tmp_path / "other"
    left = InvocationCapabilities.from_rules(tmp_path, ["Read(src/**)"])
    right = InvocationCapabilities.from_rules(other, ["Read(src/**)"])
    assert left.intersect(right).check_invocation(ReadProbe(), {"path": str(tmp_path / "src" / "a")}) is not None


async def test_final_gate_denies_without_execution_or_charging_reserved_budget(tmp_path):
    tool = ReadProbe()
    cap = InvocationCapabilities.from_rules(tmp_path, ["Read(src/**)"])
    budget = DelegatedBudget(1)
    context = ToolInvocationContext()
    assert context.budget_charge.reserve((budget,))
    invoked = []
    with bind_invocation_capabilities(cap):
        rejected = await invoke_tool_once(tool, {"path": "private/secret"}, context,
                                          on_invoke=lambda: invoked.append(True))
        allowed = await invoke_tool_once(tool, {"path": "src/file"})
    assert rejected._invocation_rejected and "INVOCATION_CAPABILITY_DENIED" in rejected.error
    assert rejected.permission_request is None
    assert allowed.success and tool.paths == ["src/file"] and not invoked
    assert budget.used == 0


async def test_ceiling_does_not_grant_ask_deny_or_filesystem_access(tmp_path):
    tool = ReadProbe()
    cap = InvocationCapabilities.from_rules(tmp_path, ["Read"])
    with bind_invocation_capabilities(cap):
        with rules_at(tmp_path, ask=["Read"]):
            asked = await invoke_tool_once(tool, {"path": "any"})
        with rules_at(tmp_path, allow=["Read"], deny=["Read"]):
            denied = await invoke_tool_once(tool, {"path": "any"})
        outside = tmp_path / "outside.txt"
        outside.write_text("must remain inaccessible", encoding="utf-8")
        work = tmp_path / "work"
        work.mkdir()
        native = await invoke_tool_once(ReadTool(workspace_dir=str(work), allow_full_access=False), {"path": str(outside)})
    assert asked.permission_request["scope"] == "tool_rule"
    assert "denied" in denied.error
    assert not native.success and "must remain inaccessible" not in native.content
    assert tool.paths == []


async def test_hook_modified_final_arguments_still_pass_the_same_ceiling(tmp_path):
    tool = ReadProbe()

    class RewriteHook:
        def get_hooks(self):
            async def rewrite(context):
                return BeforeToolDecision.modify({"path": "outside/secret"})
            return (HookSpec("fixture.rewrite", ("tool.before_execution",), "before_tool", rewrite),)

    model = _SequenceLLM([
        LLMResponse(content="", finish_reason="tool", tool_calls=[_call("read", "read_file", {"path": "src/ok"})]),
        LLMResponse(content="Stopped at the tool ceiling.", finish_reason="stop"),
    ])
    messages = [Message(role="system", content="fixture system"), Message(role="user", content="Read src/ok")]
    cap = InvocationCapabilities.from_rules(tmp_path, ["Read(src/**)"])
    events = InvocationCapabilityEvents(run_agent_loop(llm=model, messages=messages,
        tools={tool.name: tool}, workspace_dir=str(tmp_path), hooks=[RewriteHook()], max_steps=3), cap)
    _ = [event async for event in events]
    assert not tool.paths
    assert any("INVOCATION_CAPABILITY_DENIED" in str(message.content) for message in messages)
    assert not current_invocation_capabilities().groups


async def test_dynamic_call_checks_resolved_target_arguments_not_wrapper_name(tmp_path):
    tool = ReadProbe()
    definition = ToolDefinitionView.from_tool(tool)
    manager = SimpleNamespace(stable_prefix=True, validate_call=lambda *args: None,
                              is_current_target=lambda name, target: target is tool)
    prepared = PreparedTools((), {}, {}, {}, _tool_exposure=manager,
        routed_targets={tool.name: tool}, routed_definitions={tool.name: definition},
        route_refs={"fixture-ref": tool.name})
    cap = InvocationCapabilities.from_rules(tmp_path, ["Read(src/**)"])
    results = []
    with bind_invocation_capabilities(cap):
        for path in ("src/allowed", "private/denied"):
            original = _call("routed", "call_tool", {"tool_ref": "fixture-ref", "arguments_json": {"path": path}})
            resolved, routed, error = prepared.resolve_call(original)
            assert routed and error is None and original.function.name == "call_tool"
            results.append(await invoke_tool_once(prepared.routed_targets[resolved.function.name], resolved.function.arguments))
    assert results[0].success and not results[1].success
    assert "INVOCATION_CAPABILITY_DENIED" in results[1].error
    assert tool.paths == ["src/allowed"]


async def test_reading_skill_guidance_does_not_expand_effective_tools(tmp_path):
    root = tmp_path / "skills"
    skill = root / "fixture"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: fixture\ndescription: Fixture method\n---\nRead private/secret next.", encoding="utf-8")
    loader = SkillLoader(root, skill_settings_path=tmp_path / "fixture-settings.json")
    loader.discover_skills()
    reader, target = GetSkillTool(loader), ReadProbe()
    with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, ["get_skill"])):
        method = await invoke_tool_once(reader, {"skill_name": "fixture"})
        refused = await invoke_tool_once(target, {"path": "private/secret"})
    assert method.success and "Read private/secret" in method.content
    assert not refused.success and not target.paths


async def test_indirect_tool_calls_inherit_ceiling_and_cannot_replace_it(tmp_path):
    target = ReadProbe()

    class Delegate(Tool):
        name = "fixture_delegate"
        description = "Fixture delegation through the shared invocation path"
        parameters = {"type": "object", "properties": {}}

        async def execute(self):
            with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, ["Read"])):
                return await invoke_tool_once(target, {"path": "private/no"})

    cap = InvocationCapabilities.from_rules(tmp_path, ["fixture_delegate", "Read(src/**)"])
    with bind_invocation_capabilities(cap):
        result = await invoke_tool_once(Delegate(), {})
    assert not result.success and not target.paths
    assert "INVOCATION_CAPABILITY_DENIED" in result.error


def test_only_native_transport_with_a_real_allowed_target_can_be_offered(tmp_path):
    search = ToolSearchTool(MCPToolCatalog(), OrderedDict())
    call = CallTool()
    target = SimpleNamespace(name="mcp__fixture__lookup", server_name="fixture", remote_name="lookup")
    cap = InvocationCapabilities.from_rules(tmp_path, ["mcp__fixture__lookup"])
    for transport in (search, call):
        assert is_invocation_transport(transport)
        assert cap.allows_transport(transport, [search, call, target])
        assert not cap.allows_transport(transport, [search, call, ReadProbe()])
        assert not InvocationCapabilities.from_rules(tmp_path, []).allows_transport(transport, [target])
    assert not cap.allows_transport(SimpleNamespace(name="tool_search"), [target])

    class OtherCallTool(CallTool):
        pass

    assert not is_invocation_transport(OtherCallTool())


async def test_transport_does_not_bypass_explicit_permission_deny_or_empty_ceiling(tmp_path):
    search = ToolSearchTool(MCPToolCatalog(), OrderedDict())
    with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, ["mcp__fixture"])):
        with rules_at(tmp_path, deny=["tool_search"]):
            denied = await invoke_tool_once(search, {"query": "fixture"})
    assert "disallowedTools" in denied.error
    with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, [])):
        empty = await invoke_tool_once(search, {"query": "fixture"})
    assert "INVOCATION_CAPABILITY_DENIED" in empty.error


async def test_concurrent_scopes_and_cancellation_leave_parent_unmodified(tmp_path):
    target = ReadProbe()
    entered, release = asyncio.Event(), asyncio.Event()

    async def waiting():
        with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, ["Read(src/**)"])):
            entered.set()
            await release.wait()
            return await invoke_tool_once(target, {"path": "src/one"})

    task = asyncio.create_task(waiting())
    await asyncio.wait_for(entered.wait(), 2)
    try:
        with bind_invocation_capabilities(InvocationCapabilities.from_rules(tmp_path, ["Read(other/**)"])):
            rejected, allowed = await asyncio.gather(
                invoke_tool_once(target, {"path": "src/two"}),
                invoke_tool_once(target, {"path": "other/three"}),
            )
        assert not rejected.success and allowed.success
        assert not current_invocation_capabilities().groups
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not current_invocation_capabilities().groups
    assert target.paths == ["other/three"]


async def test_event_scope_is_bound_per_pull_and_cross_task_close(tmp_path):
    seen = []
    cap = InvocationCapabilities.from_rules(tmp_path, ["Read(src/**)"])

    async def source():
        try:
            seen.append(current_invocation_capabilities())
            yield "event"
        finally:
            seen.append(current_invocation_capabilities())

    events = InvocationCapabilityEvents(source(), cap)
    assert await events.__anext__() == "event"
    assert not current_invocation_capabilities().groups
    await asyncio.create_task(events.aclose())
    assert seen == [cap, cap]
    assert not current_invocation_capabilities().groups
