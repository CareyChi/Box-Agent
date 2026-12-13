import asyncio
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from box_agent.cli_permissions import apply_permission_decision, permission_dialog_options
from box_agent.runtime import invoke_tool_with_permissions
from box_agent.tools.base import Tool, ToolInvocationContext, ToolResult
from box_agent.tools.bash_tool import BashTool
from box_agent.tools.engine.execution import InvocationToolRules, invocation_tool_rules, invoke_tool_once
from box_agent.tools.permissions import GrantStore
from box_agent.tools.tool_rules import parse_tool_rules


class SafeTool(Tool):
    name = "fixture_safe"
    description = "Fixture safe operation"
    parameters = {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}

    def __init__(self):
        self.calls = []

    async def execute(self, value):
        self.calls.append(value)
        return ToolResult(success=True, content=value)


class Negotiator:
    def __init__(self, approve=True):
        self.requests = []
        self.approve = approve

    async def negotiate(self, request):
        self.requests.append(dict(request))
        return self.approve


@contextmanager
def rules_at(workspace, *, allow=(), ask=(), deny=(), save=None):
    rules = InvocationToolRules(workspace, parse_tool_rules(allow), parse_tool_rules(deny),
                                asked=parse_tool_rules(ask), generation=4, save_rule=save,
                                origins=tuple(("ask", value, "user", "settings.json") for value in ask))
    token = invocation_tool_rules.set(rules)
    try:
        yield rules
    finally:
        invocation_tool_rules.reset(token)


@pytest.mark.asyncio
@pytest.mark.parametrize("interactive", [True, False])
async def test_safe_call_explicit_ask_overrides_allow_and_requires_real_response(tmp_path, interactive):
    tool, negotiator = SafeTool(), Negotiator()
    with rules_at(tmp_path, allow=[tool.name], ask=[tool.name]):
        result, _ = await invoke_tool_with_permissions(tool, {"value": "first"},
            permission_negotiator=negotiator if interactive else None,
            invocation_context=ToolInvocationContext(parent_tool_call_id="call-1"))
    assert result.success is interactive
    assert tool.calls == (["first"] if interactive else [])
    request = negotiator.requests[0] if interactive else result.permission_request
    assert request["scope"] == "tool_rule"
    assert request["matched_rule"] == tool.name
    assert request["rule_source"] == {"scope": "user", "path": "settings.json"}
    assert request["persist_rule_supported"] is False
    assert [item[0] for item in permission_dialog_options(request)] == ["prompt", "reject"]


@pytest.mark.asyncio
async def test_deny_never_prompts_or_invokes(tmp_path):
    tool, negotiator = SafeTool(), Negotiator()
    with rules_at(tmp_path, allow=[tool.name], ask=[tool.name], deny=[tool.name]):
        result, _ = await invoke_tool_with_permissions(tool, {"value": "no"}, permission_negotiator=negotiator)
    assert not result.success and "denied" in result.error
    assert tool.calls == negotiator.requests == []


@pytest.mark.asyncio
async def test_invalid_arguments_do_not_trigger_an_ask_dialog(tmp_path):
    tool, negotiator = SafeTool(), Negotiator()
    with rules_at(tmp_path, ask=[tool.name]):
        result, _ = await invoke_tool_with_permissions(tool, {}, permission_negotiator=negotiator)
    assert not result.success and result.permission_request is None
    assert result._invocation_rejected
    assert tool.calls == negotiator.requests == []


@pytest.mark.asyncio
async def test_ask_once_covers_native_safety_and_does_not_leak_to_next_call(tmp_path):
    class NativeGate(BashTool):
        async def invoke(self, arguments):
            command = arguments["command"]
            if not self._has_safety_approval(command, "fixture"):
                return ToolResult(success=False, permission_request={"scope": "safety",
                    "requested_scope": "dangerous_command", "command": command, "risk": "fixture"})
            return ToolResult(success=True, content=command)

    tool, negotiator = NativeGate(workspace_dir=str(tmp_path)), Negotiator()
    with rules_at(tmp_path, ask=["Bash(echo:*)"]):
        for index in range(2):
            result, _ = await invoke_tool_with_permissions(tool, {"command": "echo safe"},
                permission_negotiator=negotiator, invocation_context=ToolInvocationContext(parent_tool_call_id=str(index)))
            assert result.success
    assert [request["scope"] for request in negotiator.requests] == ["tool_rule", "tool_rule"]
    assert not tool._has_safety_approval("echo safe", "fixture")


@pytest.mark.asyncio
async def test_ask_cancellation_does_not_authorize_another_task(tmp_path):
    tool = SafeTool()
    entered = asyncio.Event()

    async def wait(request):
        entered.set()
        await asyncio.Future()

    with rules_at(tmp_path, ask=[tool.name]):
        task = asyncio.create_task(invoke_tool_with_permissions(tool, {"value": "cancel"},
            permission_negotiator=SimpleNamespace(negotiate=wait)))
        try:
            await asyncio.wait_for(entered.wait(), 2)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        result = await invoke_tool_once(tool, {"value": "later"})
        assert not result.success and result.permission_request["scope"] == "tool_rule"
    assert tool.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("command,supported", [("rm exact.txt", True), ("echo ok && rm exact.txt", False)])
async def test_persistence_is_a_separate_exact_rule_option(tmp_path, command, supported):
    class NativeGate(BashTool):
        async def invoke(self, arguments):
            return ToolResult(success=False, permission_request={"scope": "safety",
                "requested_scope": "dangerous_command", "command": arguments["command"], "risk": "fixture"})

    saved = []
    async def save(rule, generation):
        saved.append((rule, generation))
        return True

    with rules_at(tmp_path, save=save):
        result = await invoke_tool_once(NativeGate(workspace_dir=str(tmp_path)), {"command": command})
        request = result.permission_request
        assert request["persist_rule_supported"] is supported
        assert ("approve_rule" in [key for key, _ in permission_dialog_options(request)]) is supported
        granted, edits = await apply_permission_decision(GrantStore(), request, "approve_rule")
        assert granted is supported and edits is False
    assert saved == ([(f"Bash({command})", 4)] if supported else [])


@pytest.mark.asyncio
async def test_acp_ask_rejects_persistent_option_without_granting(tmp_path):
    from acp.schema import AllowedOutcome
    from box_agent.acp import _PermissionNegotiator

    calls = []
    async def request_permission(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(outcome=AllowedOutcome(outcome="selected", option_id="approve_session"))

    tool = SafeTool()
    with rules_at(tmp_path, ask=[tool.name]):
        result = await invoke_tool_once(tool, {"value": "one"})
        granted = await _PermissionNegotiator(SimpleNamespace(request_permission=request_permission), "session", GrantStore()).negotiate(result.permission_request)
    assert granted is False
    assert [option.option_id for option in calls[0]["options"]] == ["approve", "reject"]
    assert calls[0]["tool_call"].raw_input["matched_rule"] == tool.name


@pytest.mark.asyncio
async def test_permission_broker_persists_only_after_matching_response_and_projects_fields(tmp_path):
    from box_agent.api import ControlCommand, EventEnvelope
    from box_agent.run_control import PermissionBroker

    saved, events = [], []
    async def save(rule, generation):
        saved.append((rule, generation))
        return True
    broker = PermissionBroker(run_id="run", on_request=lambda _: None, grant_store=GrantStore())
    async def receive(event):
        events.append(event)
        assert not saved
        assert await broker.respond(ControlCommand.permission_response(event.request_id, option_id="approve_rule"))
    broker.set_event_sink(receive)
    request = {"scope": "safety", "requested_scope": "dangerous_command", "command": "rm exact.txt",
               "persist_rule_supported": True, "suggested_rule": "Bash(rm exact.txt)", "_rule_generation": 4,
               "rule_source": {"scope": "local", "path": "settings.local.json"}, "matched_rule": "fixture"}
    try:
        with rules_at(tmp_path, save=save):
            assert await broker.negotiate(request)
        assert saved == [("Bash(rm exact.txt)", 4)]
        assert events[0].suggested_rule == request["suggested_rule"]
        assert events[0].rule_source == request["rule_source"]
        encoded = EventEnvelope("run", "event", 1, events[0]).to_dict()
        assert encoded["event_type"] == "PermissionRequestEvent"
        assert {key: encoded["payload"][key] for key in (
            "rule_source", "matched_rule", "persist_rule_supported", "suggested_rule",
        )} == {key: request[key] for key in (
            "rule_source", "matched_rule", "persist_rule_supported", "suggested_rule",
        )}
        assert ControlCommand.permission_response("event", option_id="approve_rule").to_dict() == {
            "kind": "permission_response", "request_id": "event", "payload": {"option_id": "approve_rule"},
        }
    finally:
        await broker.aclose()


@pytest.mark.asyncio
async def test_child_loop_consumes_parent_ask_rule_and_single_permission_response(tmp_path):
    from box_agent.schema import FunctionCall, LLMResponse, Message, ToolCall
    from box_agent.tools.sub_agent_tool import SubAgentTool
    from tests.test_waiting_for_user import _SequenceLLM

    tool = SafeTool()
    model = _SequenceLLM([
        LLMResponse(content="", finish_reason="tool_calls", tool_calls=[ToolCall(id="child-call", type="function",
            function=FunctionCall(name=tool.name, arguments={"value": "child"}))]),
        LLMResponse(content="Completed the child task.", finish_reason="stop"),
    ])
    child = SubAgentTool(llm=model, parent_tools={tool.name: tool}, workspace_dir=str(tmp_path))
    negotiator = Negotiator()
    child.set_permission_negotiator(negotiator)
    with rules_at(tmp_path, ask=[tool.name]):
        result = await child._run_general_loop(llm=model, messages=[Message(role="system", content="system"),
            Message(role="user", content="Perform a safe child operation")], child_tools={tool.name: tool},
            max_steps=3, max_tool_calls=2, diagnostic={}, queue=None, parent_tool_call_id="parent",
            task_preview="fixture", sub_agent_id="child", title="fixture")
    assert result.success and tool.calls == ["child"]
    assert len(negotiator.requests) == 1 and negotiator.requests[0]["scope"] == "tool_rule"
