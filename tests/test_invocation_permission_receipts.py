"""Permission continuations and confirmed execution receipts through public calls."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from box_agent.cli_permissions import apply_permission_decision
from box_agent.runtime import invoke_tool_with_permissions
from box_agent.session_log import SessionLogDurabilityError
from box_agent.tools.base import Tool, ToolInvocationRejected, ToolResult
from box_agent.tools.engine.execution import invoke_tool_once
from box_agent.tools.file_tools import ReadTool, WriteTool
from box_agent.tools.permissions import CapabilityPolicy, GrantStore, PermissionEngine
from box_agent.tools.schema_validation import ToolSchemaValidationError

pytestmark = pytest.mark.asyncio


@pytest.fixture
def files(tmp_path, monkeypatch):
    home = tmp_path / "home"
    workspace = home / "workspace"
    outside = home / "outside"
    workspace.mkdir(parents=True)
    outside.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    first, second = outside / "first.txt", outside / "second.txt"
    first.write_text("first original", encoding="utf-8")
    second.write_text("second original", encoding="utf-8")
    store = GrantStore()
    engine = PermissionEngine(CapabilityPolicy(), workspace, grant_store=store)
    read = ReadTool(str(workspace), allow_full_access=False, permission_engine=engine)
    return SimpleNamespace(home=home, workspace=workspace, first=first, second=second,
                           store=store, engine=engine, read=read)


class ChoiceNegotiator:
    def __init__(self, store, choice="prompt"):
        self.store, self.choice = store, choice
        self.requests = []

    async def negotiate(self, request):
        self.requests.append(dict(request))
        granted, _ = await apply_permission_decision(self.store, request, self.choice)
        return granted


class GatedTool(Tool):
    name = "fixture_gated"
    description = "Exercise native gates within one tool call."
    parameters = {"type": "object", "properties": {}, "additionalProperties": False}

    def __init__(self, engine, gates):
        self.engine, self.gates = engine, gates
        self.completed = 0
        self.after_gates = None

    async def execute(self):
        for path, operation in self.gates:
            decision = await asyncio.to_thread(
                self.engine.check, "filesystem." + operation, {"path": str(path)}, self.name,
            )
            if not decision.allowed:
                result = ToolResult(success=False, error=decision.reason,
                                    permission_request=decision.permission_request)
                result._invocation_rejected = True
                return result
        self.completed += 1
        if self.after_gates is not None:
            await self.after_gates()
        return ToolResult(success=True, content="completed")


async def test_one_call_approval_does_not_leak_to_another_request(files):
    approve = ChoiceNegotiator(files.store)
    receipts = []
    first, _ = await invoke_tool_with_permissions(files.read, {"path": str(files.first)},
        permission_negotiator=approve, on_invoke=lambda: receipts.append("first"))
    assert first.success and "first original" in first.content
    assert len(approve.requests) == 1 and approve.requests[0]["operation"] == "read"
    assert receipts == ["first"] and not files.store.has_filesystem_dir_grant(files.first)

    deny = ChoiceNegotiator(files.store, "reject")
    second, _ = await invoke_tool_with_permissions(files.read, {"path": str(files.second)},
        permission_negotiator=deny, on_invoke=lambda: receipts.append("second"))
    write = WriteTool(str(files.workspace), allow_full_access=False, permission_engine=files.engine)
    changed, _ = await invoke_tool_with_permissions(write, {"path": str(files.first), "content": "changed"},
        permission_negotiator=deny, on_invoke=lambda: receipts.append("write"))
    repeated, _ = await invoke_tool_with_permissions(files.read, {"path": str(files.first)},
        permission_negotiator=deny)
    files.store.clear_prompt_grants()
    later, _ = await invoke_tool_with_permissions(files.read, {"path": str(files.first)},
        permission_negotiator=deny)
    assert not any(result.success for result in (second, changed, repeated, later))
    assert [request["operation"] for request in deny.requests] == ["read", "write", "read", "read"]
    assert files.first.read_text(encoding="utf-8") == "first original" and receipts == ["first"]


async def test_session_approval_keeps_its_explicit_directory_scope(files):
    negotiator = ChoiceNegotiator(files.store, "session")
    for path in (files.first, files.second):
        result, _ = await invoke_tool_with_permissions(files.read, {"path": str(path)},
                                                      permission_negotiator=negotiator)
        assert result.success
    assert len(negotiator.requests) == 1 and files.store.has_filesystem_dir_grant(files.second)
    assert files.engine.check("filesystem.write", {"path": str(files.second)}).allowed


@pytest.mark.parametrize("same_path", [False, True])
async def test_one_call_accumulates_distinct_exact_permission_gates(files, same_path):
    gates = [(files.first, "read"), (files.first, "write")] if same_path else [
        (files.first, "read"), (files.second, "read"),
    ]
    tool = GatedTool(files.engine, gates)
    negotiator = ChoiceNegotiator(files.store)
    receipts = []
    result, policy = await invoke_tool_with_permissions(tool, {}, permission_negotiator=negotiator,
                                                       on_invoke=lambda: receipts.append(True))
    assert result.success and policy["retry_count"] == 2
    assert [(request["path"], request["operation"]) for request in negotiator.requests] == [
        (str(path), operation) for path, operation in gates
    ]
    assert tool.completed == 1 and receipts == [True]
    assert not files.store.has_filesystem_dir_grant(files.first)
    assert not files.engine.check("filesystem.read", {"path": str(files.first)}).allowed


async def test_nested_and_parallel_calls_do_not_inherit_a_continuation(files):
    entered, release = asyncio.Event(), asyncio.Event()
    nested_results = []
    outer = GatedTool(files.engine, [(files.first, "read")])

    async def hold():
        nested, _ = await invoke_tool_with_permissions(files.read, {"path": str(files.first)})
        nested_results.append(nested)
        entered.set()
        await release.wait()

    outer.after_gates = hold
    running = asyncio.create_task(invoke_tool_with_permissions(
        outer, {}, permission_negotiator=ChoiceNegotiator(files.store),
    ))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        parallel, _ = await invoke_tool_with_permissions(files.read, {"path": str(files.first)})
        assert not parallel.success and parallel.permission_request
        assert len(nested_results) == 1 and nested_results[0].permission_request
        release.set()
        result, _ = await asyncio.wait_for(running, 3)
        assert result.success
    finally:
        release.set()
        if not running.done():
            running.cancel()
        await asyncio.gather(running, return_exceptions=True)


@pytest.mark.parametrize("mode", ["no_negotiator", "reject", "hard_denial"])
async def test_runtime_receipt_excludes_native_permission_refusals(files, tmp_path, mode):
    path = files.first
    negotiator = ChoiceNegotiator(files.store, "reject") if mode == "reject" else None
    if mode == "hard_denial":
        # Windows 显式盘符路径允许申请目录授权；未授权的附件则在各平台均硬拒。
        attachments = tmp_path / "attachments"
        attachments.mkdir()
        files.store.register_input_resource_root(attachments)
        path = attachments / "unverified.txt"
        path.write_text("must remain unread", encoding="utf-8")
    receipts = []
    result, _ = await invoke_tool_with_permissions(files.read, {"path": str(path)},
        permission_negotiator=negotiator, on_invoke=lambda: receipts.append(True))
    assert not result.success and receipts == []
    if mode == "hard_denial":
        assert result.permission_request is None and result._invocation_rejected
        assert "MCP_RESOURCE_READ_ONLY" in result.error


async def test_outside_home_receipt_distinguishes_explicit_drive_approval(files, tmp_path):
    path = tmp_path / "outside-home.txt"
    path.write_text("must remain unread", encoding="utf-8")
    receipts = []
    result, _ = await invoke_tool_with_permissions(files.read, {"path": str(path)},
        on_invoke=lambda: receipts.append(True))
    assert not result.success and result._invocation_rejected and receipts == []
    if path.drive:
        assert result.permission_request["requested_scope"] == "user_home"
        assert result.permission_request["path"] == str(path)
        assert result.permission_request["operation"] == "read"
    else:
        assert result.permission_request is None


class OutcomeTool(Tool):
    name = "fixture_outcome"
    description = "Return one controlled tool outcome."
    parameters = {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}

    def __init__(self, outcome):
        self.outcome, self.calls = outcome, 0

    async def execute(self, value):
        self.calls += 1
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


@pytest.mark.parametrize("schema", ["arguments", "schema", "raised_schema", "typed_rejection"])
async def test_runtime_receipt_excludes_returned_and_raised_schema_refusals(schema):
    tool = OutcomeTool(ToolResult(success=True))
    arguments = {} if schema == "arguments" else {"value": "value"}
    if schema == "schema":
        tool.parameters = {"type": "invalid_fixture_schema"}
    elif schema in {"raised_schema", "typed_rejection"}:
        async def reject(arguments):
            if schema == "raised_schema":
                raise ToolSchemaValidationError("fixture schema")
            raise ToolInvocationRejected("FIXTURE_DENIED", "before effects")
        tool.invoke = reject
    receipts = []
    result, _ = await invoke_tool_with_permissions(tool, arguments, on_invoke=lambda: receipts.append(True))
    assert not result.success and tool.calls == 0 and receipts == []


@pytest.mark.parametrize("raises", [False, True])
async def test_runtime_receipt_records_actual_execution_failure_once(raises):
    outcome = OSError("fixture failed during execution") if raises else ToolResult(
        success=False, error="fixture actual execution failed",
    )
    tool, receipts = OutcomeTool(outcome), []
    result, _ = await invoke_tool_with_permissions(tool, {"value": "value"},
                                                   on_invoke=lambda: receipts.append(True))
    assert not result.success and tool.calls == 1 and receipts == [True]


async def test_callback_failure_cannot_repeat_execution_or_replace_a_tool_exception():
    callbacks = []

    def callback():
        callbacks.append(True)
        raise RuntimeError("receipt failed")

    tool = OutcomeTool(ToolResult(success=True))
    result, _ = await invoke_tool_with_permissions(tool, {"value": "value"}, on_invoke=callback)
    assert not result.success and tool.calls == 1 and callbacks == [True]
    original = OSError("actual tool error")
    failing = OutcomeTool(original)
    with pytest.raises(OSError) as caught:
        await invoke_tool_once(failing, {"value": "value"}, on_invoke=callback)
    assert caught.value is original and failing.calls == 1 and callbacks == [True, True]


@pytest.mark.parametrize("control", ["cancel", "durability"])
async def test_unfinished_control_signal_does_not_confirm_execution(control):
    error = asyncio.CancelledError("fixture cancelled") if control == "cancel" else SessionLogDurabilityError(
        "fixture durability failed",
    )
    tool, receipts = OutcomeTool(error), []
    with pytest.raises(type(error)) as caught:
        await invoke_tool_once(tool, {"value": "value"}, on_invoke=lambda: receipts.append(True))
    assert caught.value is error and tool.calls == 1 and receipts == []


@pytest.mark.parametrize("adapter", ["cli", "broker"])
async def test_exact_rule_approval_does_not_install_a_prompt_grant(files, adapter):
    from box_agent.api import ControlCommand
    from box_agent.permission_rules import PermissionRulesRuntime
    from box_agent.project_approvals import ProjectApprovalStore
    from box_agent.run_control import PermissionBroker
    from box_agent.tools.engine.execution import invocation_tool_rules

    approvals = await ProjectApprovalStore.open(files.workspace, home=files.home)
    runtime = await PermissionRulesRuntime.load(files.workspace, home=files.home, approvals=approvals)
    write = WriteTool(str(files.workspace), allow_full_access=False, permission_engine=files.engine)
    write.confirm_workspace_edits = True
    first, second = files.workspace / "first.txt", files.workspace / "second.txt"
    broker = PermissionBroker(run_id="rule-run", on_request=lambda _: None, grant_store=files.store)

    async def respond(event):
        assert await broker.respond(ControlCommand.permission_response(event.request_id, option_id="approve_rule"))

    broker.set_event_sink(respond)
    negotiator = ChoiceNegotiator(files.store, "approve_rule") if adapter == "cli" else broker
    token = invocation_tool_rules.set(runtime.invocation_rules())
    try:
        result, _ = await invoke_tool_with_permissions(write, {"path": str(first), "content": "exact"},
                                                       permission_negotiator=negotiator)
        assert result.success and first.read_text(encoding="utf-8") == "exact"
        assert not files.store.has_grant("workspace_edit", "workspace_edit")
        assert not files.store.has_filesystem_dir_grant(first)
    finally:
        invocation_tool_rules.reset(token)
        await broker.aclose()
    token = invocation_tool_rules.set(runtime.invocation_rules())
    try:
        deny = ChoiceNegotiator(files.store, "reject")
        unmatched, _ = await invoke_tool_with_permissions(write, {"path": str(second), "content": "not approved"},
                                                          permission_negotiator=deny)
        assert not unmatched.success and not second.exists()
        assert len(deny.requests) == 1 and deny.requests[0]["scope"] == "workspace_edit"
        assert len(runtime.invocation_rules().allowed) == 1
    finally:
        invocation_tool_rules.reset(token)


async def test_capability_and_path_approvals_share_only_the_current_continuation(files):
    engine = PermissionEngine(CapabilityPolicy(openclaw_import_enabled=False), files.workspace,
                              grant_store=files.store)

    class MixedGate(Tool):
        name = "fixture_mixed_permissions"
        description = "Exercise two native capability gates."
        parameters = {"type": "object", "properties": {}, "additionalProperties": False}

        async def execute(self):
            for capability, resource in [
                ("filesystem.read", {"path": str(files.first)}),
                ("memory.openclaw_import", {}),
            ]:
                decision = engine.check(capability, resource, self.name)
                if not decision.allowed:
                    return ToolResult(success=False, error=decision.reason,
                                      permission_request=decision.permission_request)
            return ToolResult(success=True, content="both gates authorized")

    negotiator = ChoiceNegotiator(files.store)
    result, policy = await invoke_tool_with_permissions(MixedGate(), {}, permission_negotiator=negotiator)
    assert result.success and policy["retry_count"] == 2
    assert [request["scope"] for request in negotiator.requests] == ["filesystem", "memory"]
    assert not files.store.has_grant("memory", "openclaw_import")
    assert not engine.check("memory.openclaw_import", {}).allowed
    assert not engine.check("filesystem.read", {"path": str(files.first)}).allowed
