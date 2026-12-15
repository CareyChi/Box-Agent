import asyncio
from contextlib import closing
from dataclasses import replace
import json

import pytest

from box_agent.agent import Agent
from box_agent.api.input import UserInput
from box_agent.context_control import compact_session
from box_agent.composition import standalone_tool_hooks
from box_agent.events import DoneEvent, ErrorEvent, StopReason
from box_agent.injections import InjectionKind, InjectionManager, InjectionStatus, MessageInjection
from box_agent.input_preparation import prepare_user_input
from box_agent.kernel.compact_engine import DefaultCompactEngine
from box_agent.kernel.context_types import CompactionInput
from box_agent.kernel.hook_types import BeforeCompactDecision
from box_agent.project_context import replace_project_instruction_block
from box_agent.project_instructions import ProjectInstructionError, ProjectInstructionRuntime, bind_project_instructions
from box_agent.runtime import run_agent_loop
from box_agent.schema import LLMResponse, Message, StreamEvent
from box_agent.session_log import SessionLog, SessionLogDurabilityError, run_session_write
from box_agent.tools.base import ToolResult
from box_agent.tools.file_tools import ReadTool
from box_agent.tools.request_user_input_tool import RequestUserInputTool
from box_agent.tools.sub_agent_tool import SubAgentTool
from tests.test_command_hooks import command_script, definition, runtime_at
from tests.test_context_compaction_recovery import _ReactiveProvider, _history
from tests.test_context_control import OfflineSummaryModel, session_at
from tests.test_waiting_for_user import _RecordingTool, _SequenceLLM, _call


class TextModel:
    context_window = 64000
    max_output_tokens = 1000
    model = "fixture-model"

    def __init__(self):
        self.calls = []

    async def generate_stream(self, messages, **kwargs):
        self.calls.append([message.model_copy(deep=True) for message in messages])
        yield StreamEvent(type="text", delta="Completed the requested work.")
        yield StreamEvent(type="finish", finish_reason="stop")

    async def generate(self, messages, **kwargs):
        self.calls.append([message.model_copy(deep=True) for message in messages])
        return LLMResponse(content="Complete batch result.", finish_reason="stop")


@pytest.mark.parametrize("always_block", [False, True])
async def test_stop_uses_existing_loop_and_allows_at_most_two_continuations(tmp_path, always_block):
    command = command_script(tmp_path, "import json,sys\np=json.load(sys.stdin)\n"
        "sys.stderr.write('check the final evidence')\n"
        + ("sys.exit(2)\n" if always_block else "sys.exit(2 if p['payload']['continuations'] < 2 else 0)\n"))
    runtime = await runtime_at(tmp_path, definition("Stop", command))
    model = TextModel()
    messages = [Message(role="system", content="system"), Message(role="user", content="Do the task")]
    events = [event async for event in run_agent_loop(llm=model, messages=messages, tools={},
        hooks=[runtime.provider()], workspace_dir=str(runtime.workspace), max_steps=6)]
    assert len(model.calls) == 3
    assert sum("check the final evidence" in str(message.content) for message in messages) == 2
    done = [event for event in events if isinstance(event, DoneEvent)]
    assert len(done) == 1
    if always_block:
        assert done[0].stop_reason == StopReason.ERROR
        assert next(e for e in events if isinstance(e, ErrorEvent)).error_code == "HOOK_STOP_LIMIT"
    else:
        assert done[0].stop_reason == StopReason.END_TURN
    await runtime.close()


@pytest.mark.parametrize("state", ["cancelled", "error", "budget"])
async def test_abnormal_completion_does_not_execute_stop_or_revive_run(tmp_path, state):
    marker = tmp_path / "stop-called"
    command = command_script(tmp_path, f"from pathlib import Path\nPath({str(marker)!r}).touch()\nraise SystemExit(2)\n")
    runtime = await runtime_at(tmp_path, definition("Stop", command))
    model = TextModel()
    if state == "error":
        async def broken(messages, **kwargs):
            raise RuntimeError("fixture provider failure")
            yield
        model.generate_stream = broken
    kwargs = {"max_steps": 0} if state == "budget" else {"max_steps": 3}
    if state == "cancelled":
        kwargs["is_cancelled"] = lambda: True
    events = [event async for event in run_agent_loop(llm=model, messages=[Message(role="system", content="system"),
        Message(role="user", content="Do the task")], tools={}, hooks=[runtime.provider()],
        workspace_dir=str(runtime.workspace), **kwargs)]
    assert not marker.exists()
    assert [e for e in events if isinstance(e, DoneEvent)][-1].stop_reason in {
        StopReason.CANCELLED, StopReason.ERROR, StopReason.MAX_STEPS,
    }
    await runtime.close()


@pytest.mark.parametrize("state", ["waiting_user", "tool_budget", "nonstandard_finish"])
async def test_only_normal_text_completion_with_remaining_budget_runs_stop(tmp_path, state):
    marker = tmp_path / "stop-called"
    command = command_script(tmp_path, f"from pathlib import Path\nPath({str(marker)!r}).touch()\nraise SystemExit(2)\n")
    runtime = await runtime_at(tmp_path, definition("Stop", command))
    tools, options = {}, {}
    if state == "waiting_user":
        model = _SequenceLLM([LLMResponse(content="", finish_reason="tool", tool_calls=[
            _call("question", "request_user_input", {"question": "Which year is required?", "missing_fields": ["year"]}),
        ])])
        tools = {"request_user_input": RequestUserInputTool()}
    else:
        model = _SequenceLLM([LLMResponse(content="The available evidence is complete.",
                                        finish_reason="stop" if state == "tool_budget" else "unknown")])
        if state == "tool_budget":
            options["max_tool_calls"] = 0
    events = [event async for event in run_agent_loop(llm=model, messages=[Message(role="system", content="system"),
        Message(role="user", content="Do the task")], tools=tools, hooks=[runtime.provider()],
        workspace_dir=str(runtime.workspace), max_steps=4, **options)]
    assert model.calls == 1 and not marker.exists()
    done = [event for event in events if isinstance(event, DoneEvent)]
    assert len(done) == 1
    assert done[0].stop_reason == (StopReason.WAITING_FOR_USER if state == "waiting_user" else StopReason.END_TURN)
    await runtime.close()


async def test_cancellation_during_stop_waits_for_process_and_never_continues_model(tmp_path):
    ready = tmp_path / "stop-ready"
    command = command_script(tmp_path, f"import pathlib,time\npathlib.Path({str(ready)!r}).touch()\ntime.sleep(30)\n")
    runtime = await runtime_at(tmp_path, definition("Stop", command))
    cancel = asyncio.Event()
    model = TextModel()

    async def collect():
        return [event async for event in run_agent_loop(llm=model, messages=[Message(role="system", content="system"),
            Message(role="user", content="Do the task")], tools={}, hooks=[runtime.provider()],
            workspace_dir=str(runtime.workspace), max_steps=5, is_cancelled=cancel.is_set)]

    running = asyncio.create_task(collect())
    async def wait_ready():
        while not ready.exists() and not running.done():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait_ready(), 4)
    assert ready.exists()
    cancel.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(running, 4)
    assert len(model.calls) == 1 and not runtime._tasks
    await runtime.close()


@pytest.mark.parametrize("queue_kind", ["legacy", "managed", "local_reply"])
async def test_input_arriving_during_stop_is_applied_before_completion(tmp_path, queue_kind):
    ready, release = tmp_path / "stop-ready", tmp_path / "stop-release"
    capture = tmp_path / "stop-events.jsonl"
    command = command_script(tmp_path, "import json,sys,time\nfrom pathlib import Path\n"
        "document=json.load(sys.stdin)\n"
        f"with Path({str(capture)!r}).open('a', encoding='utf-8') as stream:\n"
        "    stream.write(json.dumps(document)+'\\n')\n"
        f"Path({str(ready)!r}).touch()\n"
        f"while not Path({str(release)!r}).exists(): time.sleep(0.01)\n")
    runtime = await runtime_at(tmp_path, definition("Stop", command))
    queue = asyncio.Queue() if queue_kind == "legacy" else InjectionManager()
    model = TextModel()
    messages = [Message(role="system", content="system"), Message(role="user", content="Do the task")]

    async def collect():
        return [event async for event in run_agent_loop(llm=model, messages=messages, tools={},
            hooks=[runtime.provider()], workspace_dir=str(runtime.workspace), max_steps=4,
            inject_queue=queue)]

    running = asyncio.create_task(collect())
    try:
        async def wait_ready():
            while not ready.exists() and not running.done():
                await asyncio.sleep(0.01)
        await asyncio.wait_for(wait_ready(), 4)
        assert ready.exists()
        value = UserInput.text("Check the new evidence", input_id="during-stop")
        record, _ = prepare_user_input(value, runtime.workspace,
            local_reply="The local status is unchanged." if queue_kind == "local_reply" else None)
        record["kind"] = "user_supplement"
        queue.put_nowait(MessageInjection(InjectionKind.USER_SUPPLEMENT, value.user_text,
            value.input_id, input_facts=record))
        release.touch()
        events = await asyncio.wait_for(running, 5)
        assert queue.empty()
        if isinstance(queue, InjectionManager):
            assert queue.status(value.input_id) is InjectionStatus.INJECTED
        assert sum(message.content == value.user_text for message in messages) == 1
        assert len(model.calls) == (1 if queue_kind == "local_reply" else 2)
        if queue_kind == "local_reply":
            assert any(message.runtime_kind == "local_reply" for message in messages)
        else:
            assert any(value.user_text in str(message.content) for message in model.calls[1])
        done = [event for event in events if isinstance(event, DoneEvent)]
        assert len(done) == 1 and done[0].stop_reason is StopReason.END_TURN
        documents = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
        assert [document["payload"]["continuations"] for document in documents] == [0] * len(model.calls)
    finally:
        release.touch()
        if not running.done():
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
        await runtime.close()


async def test_parallel_children_have_independent_stop_counts_and_parent_identity(tmp_path):
    # Concurrent processes can overwrite each other's appends on Windows.
    # Each child runs its own hooks sequentially, so keep one log per child.
    command = command_script(tmp_path, "import json,sys\np=json.load(sys.stdin)\n"
        f"path={str(tmp_path / 'child-events-')!r} + p['subAgentId'] + '.jsonl'\n"
        "with open(path, 'a', encoding='utf-8') as f: f.write(json.dumps(p)+'\\n')\n"
        "sys.stderr.write('finish child evidence')\nsys.exit(2 if p['payload']['continuations'] < 2 else 0)\n")
    runtime = await runtime_at(tmp_path, definition("SubagentStop", command))
    child = SubAgentTool(llm=None, parent_tools={}, workspace_dir=str(runtime.workspace))
    child.set_command_hook_runtime(runtime)

    async def run(identifier):
        model = TextModel()
        result = await child._run_general_loop(llm=model,
            messages=[Message(role="system", content="system"), Message(role="user", content="independent task")],
            child_tools={}, max_steps=6, max_tool_calls=4, diagnostic={}, queue=None,
            parent_tool_call_id="parent-call", task_preview="child", sub_agent_id=identifier, title="child")
        assert result.success and len(model.calls) == 3

    await asyncio.gather(run("one"), run("two"))
    documents = [
        json.loads(line)
        for path in tmp_path.glob("child-events-*.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(documents) == 6
    for identifier in ("one", "two"):
        matching = [d for d in documents if d["subAgentId"] == identifier]
        assert len({d["runId"] for d in matching}) == 1
        assert [d["payload"]["continuations"] for d in matching] == [0, 1, 2]
        assert {d["parentToolCallId"] for d in matching} == {"parent-call"}
        assert {d["event"] for d in matching} == {"SubagentStop"}
    assert len({d["runId"] for d in documents}) == 2
    await runtime.close()


async def test_precompact_gate_runs_after_cut_before_summary_or_log_lock(tmp_path):
    provider = TextModel()
    calls = []

    async def block(payload):
        calls.append(payload)
        return BeforeCompactDecision(False, "preserve history", "HOOK_DENIED")

    def before_summary(_):
        raise AssertionError("No log/summary callback may run after the gate blocks")

    history = _history()
    outcome = await DefaultCompactEngine().compact_if_needed(CompactionInput(
        tuple(history), 20000, provider, force=True, before_summary=before_summary, before_compact_async=block,
    ))
    assert outcome.mode == "hook_blocked" and outcome.blocked and outcome.messages is None
    assert outcome.error_code == "HOOK_DENIED" and not provider.calls
    assert calls and calls[0]["cutIndex"] > 1
    assert not outcome.summary_calls and outcome.plan is None


async def test_precompact_not_called_for_context_that_does_not_need_compaction():
    async def unexpected(_):
        raise AssertionError("Unexpected compaction gate")

    result = await DefaultCompactEngine().compact_if_needed(CompactionInput(
        (Message(role="system", content="system"), Message(role="user", content="hello")),
        50000, TextModel(), before_compact_async=unexpected,
    ))
    assert result.mode == "none"


async def test_precompact_candidate_can_leave_protected_round_unchanged():
    provider = OfflineSummaryModel()
    candidates = []

    async def allow(payload):
        assert not provider.requests
        candidates.append(payload["cutIndex"])
        return BeforeCompactDecision()

    result = await DefaultCompactEngine().compact_if_needed(CompactionInput(
        (Message(role="system", content="system"), Message(role="assistant", content="Preserved model evidence."),
         Message(role="user", content="Continue from this evidence.")),
        50000, provider, force=True, before_compact_async=allow,
    ))
    assert candidates == [1] and len(provider.requests) == 1
    assert result.mode == "none" and result.messages is None and result.plan is None


async def test_manual_compaction_block_preserves_live_history_and_can_write_session_log(tmp_path, monkeypatch):
    command = command_script(tmp_path, "import sys\nsys.stderr.write('retain original context')\nraise SystemExit(2)\n")
    runtime = await runtime_at(tmp_path, definition("PreCompact", command))
    with closing(SessionLog.create(runtime.workspace / "logs", session_id="manual-hook", cwd=runtime.workspace)) as log:
        session, provider = session_at(runtime.workspace, log)
        session.command_hooks = runtime
        before = [message.model_dump() for message in session.agent.messages]
        dispatch = runtime.before_compact

        async def inspect_and_dispatch(payload):
            assert not log._write_lock.locked()
            await run_session_write(log, log.append, "hook/probe", {"cut": payload["cutIndex"]}, ignorable=True)
            return await dispatch(payload)

        monkeypatch.setattr(runtime, "before_compact", inspect_and_dispatch)
        with pytest.raises(RuntimeError, match="retain original context"):
            await asyncio.wait_for(compact_session(session), 5)
        assert [message.model_dump() for message in session.agent.messages] == before
        assert [message.model_dump() for message in log.replay().messages] == before[1:]
        assert log.has_event_type("hook/probe") and not log.has_event_type("compaction/start")
        assert not provider.requests and not session.turn_active
    await runtime.close()


@pytest.mark.parametrize("reactive", [False, True])
async def test_automatic_and_reactive_precompact_block_has_no_summary_fallback_or_request_retry(tmp_path, reactive):
    command = command_script(tmp_path, "import sys\nsys.stderr.write('retain all evidence')\nraise SystemExit(2)\n")
    runtime = await runtime_at(tmp_path, definition("PreCompact", command))
    provider = _ReactiveProvider(1 if reactive else 0)
    agent = Agent(provider, "System prompt.", [], workspace_dir=str(runtime.workspace),
        token_limit=12000 if reactive else 1000, hooks=[runtime.provider()],
        enable_builtin_tools=False, deferred_mcp_loading_enabled=False, max_steps=2)
    agent.messages.extend(_history(rounds=9, size=100)[1:])
    before = [message.model_dump() for message in agent.messages]
    events = [event async for event in agent.run_events()]
    assert len(provider.main_requests) == (1 if reactive else 0)
    assert not provider.summary_provider.requests
    assert [message.model_dump() for message in agent.messages] == before
    assert next(e for e in events if isinstance(e, ErrorEvent)).error_code == "HOOK_DENIED"
    assert [e for e in events if isinstance(e, DoneEvent)][-1].stop_reason == StopReason.ERROR
    await runtime.close()


async def test_batch_stop_blocks_without_creating_another_model_loop(tmp_path):
    command = command_script(tmp_path, "import sys\nsys.stderr.write('batch needs another check')\nraise SystemExit(2)\n")
    runtime = await runtime_at(tmp_path, definition("SubagentStop", command))
    (runtime.workspace / "input.txt").write_text("complete file content")
    model = TextModel()
    child = SubAgentTool(llm=model, parent_tools={"read_file": ReadTool(workspace_dir=str(runtime.workspace))},
                         workspace_dir=str(runtime.workspace))
    child.set_command_hook_runtime(runtime)
    result = await child.execute(task="Read the input file", files=["input.txt"], required_tools=["read_file"])
    assert not result.success and result.raw_output["error_code"] == "HOOK_STOP_BLOCKED"
    assert result.raw_output["model_calls"] == len(model.calls) == 1
    assert result.content == "Complete batch result." and "batch needs another check" in result.error
    await runtime.close()


async def test_batch_prefetch_hook_denial_prevents_read_and_synthesis(tmp_path):
    command = command_script(tmp_path, "raise SystemExit(2)\n")
    runtime = await runtime_at(tmp_path, definition("PreToolUse", command, matcher="Read"))
    (runtime.workspace / "input.txt").write_text("complete file content")
    model = TextModel()
    child = SubAgentTool(llm=model, parent_tools={"read_file": ReadTool(workspace_dir=str(runtime.workspace))},
                         workspace_dir=str(runtime.workspace))
    child.set_command_hook_runtime(runtime)
    result = await child.execute(task="Read the input file", files=["input.txt"], required_tools=["read_file"])
    assert not result.success and result.raw_output["code"] == "BATCH_FILES_PREFETCH_FAILED"
    assert not model.calls
    await runtime.close()


async def test_general_child_refreshes_shared_project_instructions_before_each_request(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    instructions = workspace / "AGENTS.md"
    instructions.write_text("First request rule.", encoding="utf-8")
    runtime = ProjectInstructionRuntime(workspace, home=tmp_path / "home")
    tool = _RecordingTool("update_fixture_rule")

    async def update():
        instructions.write_text("Second request rule.", encoding="utf-8")
        return ToolResult(success=True, content="Updated the fixture instruction file.")

    tool.execute = update

    class Model(_SequenceLLM):
        def __init__(self):
            super().__init__([
                LLMResponse(content="", finish_reason="tool_calls", tool_calls=[_call("rule", tool.name)]),
                LLMResponse(content="The work is complete.", finish_reason="stop"),
            ])
            self.systems = []

        async def generate_stream(self, messages, **kwargs):
            self.systems.append(messages[0].content)
            async for event in super().generate_stream(messages=messages, **kwargs):
                yield event

    model = Model()
    child = SubAgentTool(llm=model, parent_tools={tool.name: tool}, workspace_dir=str(workspace))
    original = replace_project_instruction_block("Fixed child contract.", "Old parent snapshot.")
    messages = [Message(role="system", content=original), Message(role="user", content="Update the fixture.")]
    with bind_project_instructions(runtime):
        result = await child._run_general_loop(llm=model, messages=messages, child_tools={tool.name: tool},
            max_steps=4, max_tool_calls=3, diagnostic={}, queue=None, parent_tool_call_id="parent",
            task_preview="fixture", sub_agent_id="child", title="fixture")
    assert result.success and len(model.systems) == 2
    assert "First request rule." in model.systems[0] and "Second request rule." not in model.systems[0]
    assert "Second request rule." in model.systems[1] and "First request rule." not in model.systems[1]
    assert all(text.startswith("Fixed child contract.") and "Old parent snapshot." not in text for text in model.systems)
    assert messages[0].content == original


async def test_batch_child_applies_shared_instructions_before_synthesis_budget(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "AGENTS.md").write_text("Current batch rule.", encoding="utf-8")
    (workspace / "input.txt").write_text("Complete input.", encoding="utf-8")
    runtime = ProjectInstructionRuntime(workspace, home=tmp_path / "home")
    model = TextModel()
    child = SubAgentTool(llm=model, parent_tools={"read_file": ReadTool(workspace_dir=str(workspace))},
                         workspace_dir=str(workspace))
    child.set_parent_system_prompt(replace_project_instruction_block("Fixed parent contract.", "Old parent snapshot."))
    with bind_project_instructions(runtime):
        result = await child.execute(task="Read the input file", files=["input.txt"], required_tools=["read_file"])
    assert result.success and len(model.calls) == 1
    system = model.calls[0][0].content
    assert "Current batch rule." in system and "Old parent snapshot." not in system
    assert "Fixed parent contract." in system


@pytest.mark.parametrize("invalid", [False, True])
async def test_manual_compaction_refreshes_instruction_graph_before_summary(tmp_path, invalid):
    session, model = session_at(tmp_path)
    session.project_instructions = ProjectInstructionRuntime(tmp_path, home=tmp_path / "home")
    source = tmp_path / "AGENTS.md"
    source.write_text("Old instruction.\n", encoding="utf-8")
    await session.project_instructions.snapshot_for_request()
    source.write_text("@missing.md\n" if invalid else "Current preservation instruction.\n", encoding="utf-8")
    original = [message.model_dump() for message in session.agent.messages]
    if invalid:
        with pytest.raises(ProjectInstructionError):
            await compact_session(session)
        assert not model.requests
        assert [message.model_dump() for message in session.agent.messages] == original
    else:
        result = await compact_session(session)
        assert result["summary_calls"] == 1
        system = model.requests[0][0][0].content
        assert "Current preservation instruction." in system and "Old instruction." not in system
        assert session.agent.messages[0].model_dump() == original[0]
    assert not session.turn_active


async def test_hook_bus_durability_error_reaches_real_compact_engine_unchanged(tmp_path, monkeypatch):
    runtime = await runtime_at(tmp_path, definition("PreCompact", "unused command"))
    provider = TextModel()
    history = _history()
    original = [message.model_dump() for message in history]
    failure = SessionLogDurabilityError("canonical log fsync failed")
    observed = []

    async def fail_durability(entry, payload, **kwargs):
        observed.append((entry.event, payload))
        raise failure

    def unexpected_summary(_):
        pytest.fail("Durability failure must stop before summary or fallback")

    monkeypatch.setattr(runtime, "_execute", fail_durability)
    try:
        async with standalone_tool_hooks({"llm": provider, "tools": {}, "hooks": [runtime.provider()]}) as bus:
            async def before_compact(payload):
                return await bus.before_compact(replace(
                    bus.context, event="context.before_compact", payload=payload,
                ))

            with pytest.raises(SessionLogDurabilityError) as failed:
                await DefaultCompactEngine().compact_if_needed(CompactionInput(
                    tuple(history), 20000, provider, force=True,
                    before_summary=unexpected_summary, before_compact_async=before_compact,
                ))
        assert failed.value is failure
        assert len(observed) == 1 and observed[0][0] == "PreCompact"
        assert observed[0][1]["cutIndex"] > 1
        assert not provider.calls
        assert [message.model_dump() for message in history] == original
    finally:
        await runtime.close()
