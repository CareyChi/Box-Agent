"""Permission observers use the same real call identity as the other Hooks."""

import asyncio
import json

import pytest

from box_agent.events import DoneEvent, StopReason, ToolCallResult
from box_agent.invocation_capabilities import InvocationCapabilities, bind_invocation_capabilities
from box_agent.runtime import invoke_tool_with_permissions, run_agent_loop
from box_agent.schema import LLMResponse, Message
from box_agent.tools.base import ToolInvocationContext
from box_agent.tools.engine.execution import InvocationToolRules, invocation_tool_rules
from box_agent.tools.sub_agent_handoff import CHECKPOINT_TOOL
from box_agent.tools.sub_agent_tool import SubAgentTool
from tests.test_command_hook_gates import TextModel
from tests.test_command_hooks import command_script, definition, runtime_at
from tests.test_invocation_permission_receipts import ChoiceNegotiator, files
from tests.test_sub_agent_types import define
from tests.test_waiting_for_user import _SequenceLLM, _call

pytestmark = pytest.mark.asyncio


def read_model(path, call_id):
    return _SequenceLLM([
        LLMResponse(content="", finish_reason="tool_calls",
                    tool_calls=[_call(call_id, "read_file", {"path": str(path)})]),
        LLMResponse(content="Completed the file read.", finish_reason="stop"),
    ])


def parallel_capture_command(tmp_path):
    # Windows 多进程向同一文件追加会相互覆盖；每个运行单独记录，保留事件原序。
    return command_script(tmp_path, "import json,sys\np=json.load(sys.stdin)\n"
        f"path={str(tmp_path / 'events-')!r} + p['runId'] + '.jsonl'\n"
        "with open(path, 'a', encoding='utf-8') as f: f.write(json.dumps(p)+'\\n')\n")


def parallel_documents(tmp_path):
    return [
        json.loads(line)
        for path in tmp_path.glob("events-*.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


async def test_parent_and_parallel_children_keep_permission_notification_identity(files, tmp_path):
    command = parallel_capture_command(tmp_path)
    hooks = {}
    for event in ("PreToolUse", "Notification", "PostToolUse", "Stop", "SubagentStop"):
        hooks.update(definition(event, command))
    runtime = await runtime_at(files.home, hooks)
    negotiator = ChoiceNegotiator(files.store)
    child = SubAgentTool(llm=None, parent_tools={"read_file": files.read}, workspace_dir=str(files.workspace))
    child.set_command_hook_runtime(runtime)
    child.set_permission_negotiator(negotiator)
    fallback_calls = []

    async def fallback(request):
        fallback_calls.append(request)

    async def parent():
        events = [event async for event in run_agent_loop(
            llm=read_model(files.first, "parent-read"),
            messages=[Message(role="system", content="system"), Message(role="user", content="Read the file.")],
            tools={"read_file": files.read}, permission_negotiator=negotiator,
            hooks=[runtime.provider()], workspace_dir=str(files.workspace),
            session_id=runtime.session_id, max_steps=3, max_tool_calls=2,
        )]
        assert [event for event in events if isinstance(event, DoneEvent)][-1].stop_reason == StopReason.END_TURN

    async def run_child(identifier):
        result = await child._run_general_loop(
            llm=read_model(files.first, "read-" + identifier),
            messages=[Message(role="system", content="system"), Message(role="user", content="Read independently.")],
            child_tools={"read_file": files.read}, max_steps=3, max_tool_calls=2,
            diagnostic={}, queue=None, parent_tool_call_id="parent-" + identifier,
            task_preview="child", sub_agent_id=identifier, title=identifier,
        )
        assert result.success

    token = invocation_tool_rules.set(InvocationToolRules(files.workspace, (), (), notify_permission=fallback))
    try:
        await asyncio.gather(parent(), run_child("child-one"), run_child("child-two"))
    finally:
        invocation_tool_rules.reset(token)
        await runtime.close()
    documents = parallel_documents(tmp_path)
    assert len(documents) == 12
    notifications = [doc for doc in documents if doc["event"] == "Notification"]
    assert len(notifications) == len(negotiator.requests) == 3 and fallback_calls == []
    assert len({doc["runId"] for doc in notifications}) == 3
    for notification in notifications:
        call_id = notification["payload"]["tool_call_id"]
        matching = [doc for doc in documents
                    if doc["payload"].get("tool_call_id") == call_id and doc["event"] in {
                        "PreToolUse", "Notification", "PostToolUse",
                    }]
        assert [doc["event"] for doc in matching] == ["PreToolUse", "Notification", "PostToolUse"]
        identity = {key: notification.get(key) for key in ("sessionId", "runId", "parentToolCallId", "subAgentId")}
        assert notification["runId"] and all(
            {key: doc.get(key) for key in identity} == identity for doc in matching
        )
        identifier = notification.get("subAgentId")
        if identifier is None:
            assert call_id == "parent-read" and "parentToolCallId" not in notification
        else:
            assert notification["parentToolCallId"] == "parent-" + identifier
            assert call_id == "read-" + identifier
        ending = "Stop" if identifier is None else "SubagentStop"
        assert any(doc["event"] == ending and doc["runId"] == notification["runId"] for doc in documents)


@pytest.mark.parametrize("mode", ["no_negotiator", "reject", "approve", "hard_denial", "execution_failure"])
async def test_batch_native_permission_gate_has_only_confirmed_post_hooks(files, tmp_path, mode):
    capture = tmp_path / "batch-events.jsonl"
    command = command_script(tmp_path, "import json,sys\np=json.load(sys.stdin)\n"
        f"with open({str(capture)!r}, 'a', encoding='utf-8') as f: f.write(json.dumps(p)+'\\n')\n")
    hooks = {}
    for event in ("PreToolUse", "Notification", "PostToolUse", "SubagentStop"):
        hooks.update(definition(event, command))
    runtime = await runtime_at(files.home, hooks)
    model = TextModel()
    child = SubAgentTool(llm=model, parent_tools={"read_file": files.read}, workspace_dir=str(files.workspace))
    child.set_command_hook_runtime(runtime)
    if mode in {"reject", "approve"}:
        child.set_permission_negotiator(ChoiceNegotiator(files.store, "prompt" if mode == "approve" else "reject"))
    path = files.first
    if mode == "hard_denial":
        path = tmp_path / "outside-home.txt"
        path.write_text("unreadable by policy", encoding="utf-8")
    elif mode == "execution_failure":
        path = files.workspace / "missing.txt"
    try:
        result = await child.invoke(
            {"task": "Read the file and summarize its contents.", "files": [str(path)], "required_tools": ["read_file"]},
            context=ToolInvocationContext(parent_tool_call_id="parent-batch"),
        )
    finally:
        await runtime.close()
    documents = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
    before = [doc for doc in documents if doc["event"] == "PreToolUse"]
    posts = [doc for doc in documents if doc["event"] == "PostToolUse"]
    assert len(before) == 1
    assert before[0]["parentToolCallId"] == "parent-batch"
    expected_posts = 1 if mode in {"approve", "execution_failure"} else 0
    assert len(posts) == expected_posts
    assert result.success is (mode == "approve")
    assert len(model.calls) == (1 if mode == "approve" else 0)
    if posts:
        assert posts[0]["payload"]["executed"] is True
        assert posts[0]["payload"]["success"] is (mode == "approve")
    notifications = [doc for doc in documents if doc["event"] == "Notification"]
    assert len(notifications) == (1 if mode in {"reject", "approve"} else 0)
    for document in [*notifications, *posts]:
        assert document["runId"] == before[0]["runId"]
        assert document["parentToolCallId"] == before[0]["parentToolCallId"] == "parent-batch"
        assert document["subAgentId"] == before[0]["subAgentId"]
        assert document["payload"]["tool_call_id"] == before[0]["payload"]["tool_call_id"]


async def test_parallel_batch_invocations_keep_context_without_event_queues(files, tmp_path):
    command = parallel_capture_command(tmp_path)
    hooks = {}
    for event in ("PreToolUse", "Notification", "PostToolUse"):
        hooks.update(definition(event, command))
    runtime = await runtime_at(files.home, hooks)
    child = SubAgentTool(llm=TextModel(), parent_tools={"read_file": files.read},
                         workspace_dir=str(files.workspace))
    child.set_command_hook_runtime(runtime)
    negotiator = ChoiceNegotiator(files.store)
    child.set_permission_negotiator(negotiator)
    paths = {"parent-first": files.first, "parent-second": files.second}
    try:
        results = await asyncio.gather(*(child.invoke(
            {"task": "Read and summarize.", "files": [str(path)], "required_tools": ["read_file"]},
            context=ToolInvocationContext(parent_tool_call_id=parent),
        ) for parent, path in paths.items()))
    finally:
        await runtime.close()
    assert all(result.success for result in results)
    assert len(negotiator.requests) == 2
    documents = parallel_documents(tmp_path)
    assert len(documents) == 6
    assert len({document["runId"] for document in documents}) == 2
    assert len({document["subAgentId"] for document in documents}) == 2
    for parent, path in paths.items():
        matching = [document for document in documents if document["parentToolCallId"] == parent]
        assert [document["event"] for document in matching] == ["PreToolUse", "Notification", "PostToolUse"]
        assert all(document["payload"]["arguments"] == {"path": str(path)} for document in matching)
        assert len({document["payload"]["tool_call_id"] for document in matching}) == 1
        assert len({document["runId"] for document in matching}) == 1
        assert len({document["subAgentId"] for document in matching}) == 1


@pytest.mark.parametrize("explicit", [False, True])
async def test_standalone_permission_notification_chooses_exactly_one_callback(files, explicit):
    fallback_calls, explicit_calls = [], []

    async def fallback(request):
        fallback_calls.append(request)

    async def notify(request):
        explicit_calls.append(request)

    token = invocation_tool_rules.set(InvocationToolRules(files.workspace, (), (), notify_permission=fallback))
    try:
        result, _ = await invoke_tool_with_permissions(files.read, {"path": str(files.first)},
            permission_negotiator=ChoiceNegotiator(files.store, "reject"),
            notify_permission=notify if explicit else None)
    finally:
        invocation_tool_rules.reset(token)
    assert not result.success
    assert len(explicit_calls) == int(explicit) and len(fallback_calls) == int(not explicit)


@pytest.mark.parametrize("approve", [False, True])
async def test_notification_command_failure_does_not_grant_or_deny_permission(files, tmp_path, approve):
    command = command_script(tmp_path, "import sys\nsys.stderr.write('observer failure')\nraise SystemExit(2)\n")
    runtime = await runtime_at(files.home, definition("Notification", command))
    negotiator = ChoiceNegotiator(files.store, "prompt" if approve else "reject")
    model = read_model(files.first, "notification-failure-read")
    try:
        events = await asyncio.wait_for(_collect_run(model, files, runtime, negotiator), 8)
        assert len(negotiator.requests) == 1
        diagnostics = runtime.list()["diagnostics"]
        assert len(diagnostics) == 1 and diagnostics[0]["event"] == "Notification"
        results = [event for event in events if isinstance(event, ToolCallResult)]
        assert len(results) == 1 and results[0].success is approve
    finally:
        await runtime.close()
    assert model.calls == 2
    assert not files.store.has_filesystem_dir_grant(files.first)


async def _collect_run(model, files, runtime, negotiator):
    return [event async for event in run_agent_loop(
        llm=model, messages=[Message(role="system", content="system"), Message(role="user", content="Read the file.")],
        tools={"read_file": files.read}, permission_negotiator=negotiator,
        hooks=[runtime.provider()], workspace_dir=str(files.workspace),
        max_steps=3, max_tool_calls=2,
    )]


@pytest.mark.parametrize("mode", ["type", "request", "invocation", "execution_failure"])
async def test_child_capability_gate_preserves_confirmed_execution_receipts(files, tmp_path, mode):
    capture = tmp_path / "capability-events.jsonl"
    command = command_script(tmp_path, "import json,sys\np=json.load(sys.stdin)\n"
        f"with open({str(capture)!r}, 'a', encoding='utf-8') as f: f.write(json.dumps(p)+'\\n')\n")
    hooks = {}
    for event in ("PreToolUse", "PostToolUse"):
        hooks.update(definition(event, command))
    runtime = await runtime_at(files.home, hooks)
    child_model = TextModel()
    child = SubAgentTool(llm=child_model, parent_tools={"read_file": files.read},
                         workspace_dir=str(files.workspace))
    child.set_command_hook_runtime(runtime)
    arguments = {"task": "Inspect the assigned evidence.",
                 "work_items": [{"id": "one", "task": "Inspect evidence"}]}
    if mode == "type":
        registry = define(tmp_path, tools=["read_file"])
        child.set_agent_type_provider(registry.resolve_type)
        arguments["agent_type"] = "worker"
    elif mode == "request":
        arguments["required_tools"] = ["read_file"]
    elif mode == "execution_failure":
        arguments = {"task": "Read and summarize the required file.",
                     "files": [str(files.workspace / "missing.txt")], "required_tools": ["read_file"]}
    ceiling = InvocationCapabilities.from_rules(
        files.workspace, ("sub_agent", "Read") if mode == "invocation" else None,
    )
    receipts = []
    parent_call = "delegation-receipt"
    parent_model = _SequenceLLM([
        LLMResponse(content="", finish_reason="tool_calls", tool_calls=[_call(parent_call, child.name, arguments)]),
        LLMResponse(content="The delegation returned its result.", finish_reason="stop"),
    ])
    try:
        with bind_invocation_capabilities(ceiling):
            result, _ = await invoke_tool_with_permissions(child, arguments, on_invoke=lambda: receipts.append(True))
            events = [event async for event in run_agent_loop(
                llm=parent_model,
                messages=[Message(role="system", content="system"), Message(role="user", content="Inspect evidence.")],
                tools={child.name: child}, hooks=[runtime.provider()], workspace_dir=str(files.workspace),
                session_id=runtime.session_id, max_steps=3, max_tool_calls=2,
            )]
    finally:
        await runtime.close()
    assert not result.success and child_model.calls == []
    assert receipts == ([True] if mode == "execution_failure" else [])
    if mode != "execution_failure":
        assert result.raw_output["tool"] == CHECKPOINT_TOOL
        assert result._invocation_rejected
    else:
        assert result.raw_output["code"] == "BATCH_FILES_PREFETCH_FAILED"
        assert result.raw_output["tool_calls"] == 1 and not result._invocation_rejected
    results = [event for event in events if isinstance(event, ToolCallResult) and event.tool_call_id == parent_call]
    assert len(results) == 1 and not results[0].success
    assert [event for event in events if isinstance(event, DoneEvent)][-1].stop_reason == StopReason.END_TURN
    documents = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
    matching = [document for document in documents if document["payload"].get("tool_call_id") == parent_call]
    expected = ["PreToolUse", "PostToolUse"] if mode == "execution_failure" else ["PreToolUse"]
    assert [document["event"] for document in matching] == expected
    if mode == "execution_failure":
        assert matching[-1]["payload"]["executed"] is True and matching[-1]["payload"]["success"] is False
