"""Pressure-driven read-body unloading preserves recoverable evidence and history."""

from contextlib import asynccontextmanager
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.context_control import compact_session
from box_agent.context_resources import (
    ContextResourceLedger, ResourceClass, ResourceDescriptor, resource_shedding_candidates,
)
from box_agent.events import DoneEvent, ErrorEvent, StopReason, SummarizationEvent, ToolCallResult
from box_agent.kernel.compact_engine import DefaultCompactEngine
from box_agent.kernel.context_engine import ContextTokenCalibration, _calibrated_context_estimate
from box_agent.kernel.context_types import CompactionInput
from box_agent.kernel.hook_types import BeforeCompactDecision
from box_agent.kernel.tool_messages import validate_tool_history
from box_agent.plugins.hooks import HookSpec
from box_agent.project_instructions import ProjectInstructionRuntime, bind_project_instructions
from box_agent.schema import FunctionCall, Message, StreamEvent, ToolCall
from box_agent.session_log import SessionLog
from box_agent.tool_result_storage import ToolResultStorage
from box_agent.tools.file_tools import ReadTool


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "home"))


class Gate:
    def __init__(self):
        self.allowed = True
        self.calls = []
        self.log = None

    async def before_compact(self, payload):
        if self.log is not None:
            assert not self.log._write_lock.locked()
        self.calls.append(dict(payload))
        return (BeforeCompactDecision() if self.allowed else
                BeforeCompactDecision(False, "fixture retains original history", "FIXTURE_COMPACT_BLOCKED"))

    async def handle(self, context):
        return await self.before_compact(context.payload)

    def get_hooks(self):
        return (HookSpec("fixture-precompact", ("context.before_compact",), "before_compact", self.handle),)


class ReadingModel:
    model = "offline-resource-model"
    context_window = 200_000
    max_output_tokens = 1_000

    def __init__(self):
        self.requests = []
        self.summary_requests = []
        self.reads = 0
        self.reject_once = False

    @staticmethod
    def estimate_text_tokens(text):
        return (len(text.encode("utf-8")) + 3) // 4

    async def generate_stream(self, messages, **kwargs):
        if kwargs.get("call_kind") == "context_summary":
            self.summary_requests.append(deepcopy(messages))
            yield StreamEvent(type="text", delta="<summary>The resource was read; continue with the original task.</summary>")
            yield StreamEvent(type="finish", finish_reason="stop")
            return
        self.requests.append(deepcopy(messages))
        if self.reject_once:
            self.reject_once = False
            raise RuntimeError("This model's maximum context length is 4096 tokens.")
        if messages[-1].role == "user" and str(messages[-1].content).startswith("Read fixture"):
            self.reads += 1
            call = ToolCall(id=f"fixture-read-{self.reads}", type="function", function=FunctionCall(
                name="read_file", arguments={"path": "report.txt", "limit": 300},
            ))
            yield StreamEvent(type="finish", finish_reason="tool_calls", tool_calls=[call])
        else:
            yield StreamEvent(type="text", delta="The requested evidence is ready.")
            yield StreamEvent(type="finish", finish_reason="stop")


@asynccontextmanager
async def read_session(tmp_path, *, durable=True):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = workspace / "report.txt"
    original = "".join(f"EVIDENCE_{index:03d} " + "0123456789abcdef " * 8 + "\n" for index in range(240))
    path.write_bytes(original.encode("utf-8"))
    log = SessionLog.create(tmp_path / "sessions", session_id="resource-fixture", cwd=workspace) if durable else None
    gate, model = Gate(), ReadingModel()
    gate.log = log
    agent = Agent(model, system_prompt="Preserve the original task and cite inspected evidence.",
                  tools=[ReadTool(workspace_dir=str(workspace), allow_full_access=False)],
                  enable_builtin_tools=False, deferred_mcp_loading_enabled=False, tool_interface_version=1,
                  hooks=[gate], token_limit=60_000, max_steps=4, workspace_dir=str(workspace), session_log=log)
    try:
        agent.add_user_message("Read fixture report.")
        events = [event async for event in agent.run_events()]
        assert next(event for event in reversed(events) if isinstance(event, DoneEvent)).stop_reason == StopReason.END_TURN
        full, = [message for message in agent.messages if message.role == "tool" and message.name == "read_file"]
        assert "EVIDENCE_000" in full.content and "EVIDENCE_239" in full.content
        assert agent.context_resource_ledger.source_ids == (full.tool_call_id,)
        assert not gate.calls and not model.summary_requests
        yield agent, model, gate, path, original, full, log
    finally:
        await agent.aclose()
        if log is not None:
            log.close()


@pytest.mark.parametrize("durable", [True, False])
async def test_agent_sheds_read_body_without_summary_and_old_version_remains_recoverable(tmp_path, durable):
    async with read_session(tmp_path, durable=durable) as (agent, model, gate, path, original, full, log):
        original_system = agent.messages[0]
        old_user = next(message for message in agent.messages if message.is_user_request)
        old_version = agent.context_resource_ledger.source(full.tool_call_id).descriptor.content_version
        path.write_bytes(b"CURRENT_SOURCE_HAS_CHANGED\n")
        agent.token_limit = 3_500
        agent.add_user_message("Continue from the inspected evidence.")
        events = [event async for event in agent.run_events()]
        event, = [event for event in events if isinstance(event, SummarizationEvent)]
        assert event.mode == "resource_shedding" and event.summary_calls == 0 and event.micro_compacted == 1
        metrics = event.resource_shedding
        assert metrics["tokens_before"] > metrics["tokens_after"] > 0
        assert metrics["tokens_saved"] == metrics["tokens_before"] - metrics["tokens_after"] > 7_000
        assert metrics["transformed"] == 1
        assert len(gate.calls) == 1 and gate.calls[0]["cutIndex"] == 0
        assert not model.summary_requests
        replacement = next(message for message in agent.messages if message.tool_call_id == full.tool_call_id)
        assert replacement is not full and len(replacement.content) <= 300
        assert replacement.content.startswith("[read_file body unloaded]")
        assert "restore exact content" not in replacement.content
        assert agent.messages[0] is original_system and any(message is old_user for message in agent.messages)
        validate_tool_history(agent.messages)
        assert agent.context_resource_ledger.source_ids == ()
        if log is not None:
            assert f"session log seq {full._surface_seq}" in replacement.content
            stored = next(message for _, message, _ in log.history_messages() if message.tool_call_id == full.tool_call_id)
            assert stored.content == full.content and "CURRENT_SOURCE_HAS_CHANGED" not in stored.content
            replayed = log.replay().messages
            differences = [{key: (getattr(live, key), getattr(saved, key)) for key in Message.model_fields
                            if getattr(live, key) != getattr(saved, key)}
                           for live, saved in zip(agent.messages[1:], replayed, strict=True)]
            assert not any(differences), differences
            assert [message._surface_seq for message in agent.messages[1:]] == [message._surface_seq for message in replayed]
            ending = [item for item in log.events if item["type"] == "compaction/end"][-1]["data"]
            assert ending["resource_shedding"] == metrics and ending["mode"] == "resource_shedding"
        else:
            stored = Path(replacement.content.split("Original result: ", 1)[1])
            assert stored.read_text(encoding="utf-8") == full.content
        path.write_bytes(original.encode("utf-8"))
        assert sha256(path.read_bytes()).hexdigest() == old_version
        agent.token_limit = 60_000
        agent.add_user_message("Read fixture again after unloading.")
        reread = [event async for event in agent.run_events()]
        delivered, = [event for event in reread if isinstance(event, ToolCallResult) and event.tool_name == "read_file"]
        assert "EVIDENCE_000" in delivered.content and "EVIDENCE_239" in delivered.content
        current = next(message for message in agent.messages if message.tool_call_id == delivered.tool_call_id)
        assert "EVIDENCE_000" in current.content and "already available" not in current.content
        assert agent.context_resource_ledger.source_ids == (delivered.tool_call_id,)


@pytest.mark.parametrize("stage", ["append", "fsync"])
async def test_resource_surface_write_failure_keeps_full_live_body(tmp_path, monkeypatch, stage):
    async with read_session(tmp_path) as (agent, model, gate, path, original, full, log):
        agent.token_limit = 3_500
        agent.add_user_message("Continue after preserving the original result.")
        before = [message.model_dump() for message in agent.messages]
        requests = len(model.requests)
        replace_one = log.replace_surface_message

        def refused(index, message, *, edit, **kwargs):
            if edit["reason"] == "resource_shedding":
                raise OSError("fixture surface persistence failed")
            return replace_one(index, message, edit=edit, **kwargs)

        if stage == "append":
            monkeypatch.setattr(log, "replace_surface_message", refused)
        else:
            from box_agent import session_log

            fsync = session_log._timed_fsync

            def fail_barrier(fd):
                if log.events[-1]["data"].get("mode") == "resource_shedding":
                    raise OSError("fixture durability barrier failed")
                return fsync(fd)

            monkeypatch.setattr(session_log, "_timed_fsync", fail_barrier)
        emitted = []
        failure = "fixture surface persistence failed" if stage == "append" else "session log flush failed"
        with pytest.raises(OSError, match=failure):
            async for event in agent.run_events():
                emitted.append(event)
        assert [message.model_dump() for message in agent.messages] == before
        assert len(model.requests) == requests and not model.summary_requests
        assert agent.context_resource_ledger.source_ids == (full.tool_call_id,)
        assert not any(isinstance(event, SummarizationEvent) for event in emitted)
        if stage == "append":
            assert not any(item["type"] == "compaction/end" and item["data"].get("mode") == "resource_shedding"
                           for item in log.events)
        else:
            assert log.failed and log._durable_event_count < len(log.events)


@pytest.mark.parametrize("entry", ["automatic", "reactive", "manual"])
async def test_precompact_denial_blocks_shedding_summary_and_retry(tmp_path, entry):
    async with read_session(tmp_path) as (agent, model, gate, path, original, full, log):
        gate.allowed = False
        agent.add_user_message("Continue while retaining the existing evidence.")
        before = [message.model_dump() for message in agent.messages]
        requests = len(model.requests)
        if entry == "manual":
            session = AgentSession(agent)
            session.command_hooks = gate
            with pytest.raises(RuntimeError, match="fixture retains original history"):
                await compact_session(session)
        else:
            agent.token_limit = 3_500 if entry == "automatic" else 60_000
            model.reject_once = entry == "reactive"
            events = [event async for event in agent.run_events()]
            error, = [event for event in events if isinstance(event, ErrorEvent)]
            assert error.error_code == "FIXTURE_COMPACT_BLOCKED"
            assert not any(isinstance(event, SummarizationEvent) for event in events)
        assert len(gate.calls) == 1 and gate.calls[0]["cutIndex"] == 0
        assert len(model.requests) == requests + (entry == "reactive") and not model.summary_requests
        assert [message.model_dump() for message in agent.messages] == before
        assert log.history_messages()[-1][1].content == before[-1]["content"]
        assert agent.context_resource_ledger.source_ids == (full.tool_call_id,)


@pytest.mark.parametrize("durable", [True, False], ids=["durable", "external"])
async def test_manual_compaction_still_summarizes_and_commits_resource_rewrites_once(tmp_path, durable):
    async with read_session(tmp_path, durable=durable) as (agent, model, gate, path, original, full, log):
        session = AgentSession(agent)
        session.command_hooks = gate
        original_system = agent.messages[0]
        result = await compact_session(session)
        assert result["mode"] == "summary" and result["summary_calls"] == 1
        assert len(model.summary_requests) == len(gate.calls) == 1
        assert agent.messages[0] is original_system
        replacement = next(message for message in agent.messages if message.tool_call_id == full.tool_call_id)
        assert "body unloaded" in replacement.content
        if log is not None:
            assert next(message for _, message, _ in log.history_messages()
                        if message.tool_call_id == full.tool_call_id).content == full.content
            assert agent.messages[1:] == log.replay().messages
            metrics = [event for event in log.events if event["type"] == "compaction/end"][-1]["data"]["resource_shedding"]
            assert metrics["transformed"] == 1 and metrics["tokens_saved"] > 0
        else:
            stored = Path(replacement.content.split("Original result: ", 1)[1])
            assert stored.read_text(encoding="utf-8") == full.content
            assert replacement._surface_seq is None
        validate_tool_history(agent.messages)


async def test_manual_compaction_does_not_report_shedding_of_summarized_prefix(tmp_path):
    async with read_session(tmp_path) as (agent, model, gate, path, original, full, log):
        for index in range(8):
            agent.add_user_message(f"Continue discussion {index}.")
            events = [event async for event in agent.run_events()]
            assert next(event for event in reversed(events) if isinstance(event, DoneEvent)).stop_reason == StopReason.END_TURN
        session = AgentSession(agent)
        session.command_hooks = gate
        before = len(log.events)
        result = await compact_session(session)
        added = log.events[before:]
        ending = [event for event in added if event["type"] == "compaction/end"][-1]["data"]
        assert result["mode"] == "summary" and result["summary_calls"] == 1
        assert len(model.summary_requests) == len(gate.calls) == 1
        assert ending["cutSeq"] > full._surface_seq
        assert "resource_shedding" not in ending
        assert not any(event["type"] == "tool/result" and event["data"].get("surfaceDerived") for event in added)
        assert not any(message.tool_call_id == full.tool_call_id for message in agent.messages)
        assert any(message.tool_call_id == full.tool_call_id and "body unloaded" in str(message.content)
                   for message in model.summary_requests[0])
        assert next(message for _, message, _ in log.history_messages()
                    if message.tool_call_id == full.tool_call_id).content == full.content
        assert agent.messages[1:] == log.replay().messages
        validate_tool_history(agent.messages)


async def test_manual_compaction_does_not_report_resource_candidates_cut_by_summary(tmp_path):
    async with read_session(tmp_path) as (agent, model, gate, path, original, full, log):
        for number in range(8):
            agent.add_user_message(f"Continue discussion {number}.")
            events = [event async for event in agent.run_events()]
            assert any(isinstance(event, DoneEvent) for event in events)
        event_count = len(log.events)
        session = AgentSession(agent)
        session.command_hooks = gate

        result = await compact_session(session)

        added = log.events[event_count:]
        ending, = [event["data"] for event in added if event["type"] == "compaction/end"]
        assert result["mode"] == "summary" and result["summary_calls"] == 1
        assert ending["cutSeq"] > full._surface_seq
        assert "resource_shedding" not in ending
        assert not any(event["type"] == "tool/result" and event["data"].get("surfaceDerived") for event in added)
        assert not any(message.tool_call_id == full.tool_call_id for message in agent.messages)
        assert len(model.summary_requests) == len(gate.calls) == 1
        assert gate.calls[0]["cutIndex"] == 0
        assert any(message.tool_call_id == full.tool_call_id and "body unloaded" in message.content
                   for message in model.summary_requests[0])
        assert next(message for _, message, _ in log.history_messages()
                    if message.tool_call_id == full.tool_call_id).content == full.content
        assert agent.messages[1:] == log.replay().messages
        validate_tool_history(agent.messages)


@pytest.mark.parametrize("durable", [True, False])
async def test_manual_compaction_measures_only_retained_resource_replacements(tmp_path, monkeypatch, durable):
    async with read_session(tmp_path, durable=durable) as (agent, model, gate, path, original, full, log):
        for number in range(8):
            agent.add_user_message(f"Continue discussion {number}.")
            events = [event async for event in agent.run_events()]
            assert any(isinstance(event, DoneEvent) for event in events)
        path.write_bytes(original.replace("EVIDENCE_", "RETAINED_").encode("utf-8"))
        agent.add_user_message("Read fixture retained version.")
        events = [event async for event in agent.run_events()]
        assert any(isinstance(event, DoneEvent) for event in events)
        retained = next(message for message in agent.messages if message.tool_call_id == "fixture-read-2")
        assert "RETAINED_000" in retained.content and "RETAINED_239" in retained.content
        assert agent.context_resource_ledger.source_ids == (full.tool_call_id, retained.tool_call_id)
        retained_seq = retained._surface_seq
        event_count = len(log.events) if log is not None else 0
        agent._context_token_calibration.record(model, 3, 2)
        observed = []
        compact = DefaultCompactEngine.compact_if_needed

        async def observe_compaction(engine, inputs):
            outcome = await compact(engine, inputs)
            observed.append((inputs, outcome))
            return outcome

        monkeypatch.setattr(DefaultCompactEngine, "compact_if_needed", observe_compaction)
        session = AgentSession(agent)
        session.command_hooks = gate
        result = await compact_session(session)

        inputs, outcome = observed[-1]
        assert len(observed) == len(model.summary_requests) == len(gate.calls) == 1
        assert result["mode"] == "summary" and result["summary_calls"] == 1
        assert gate.calls[0]["cutIndex"] == 0
        assert inputs.calibration.ratio(inputs.llm) == 1.5
        assert "read_file" in inputs.estimate_tools
        source = list(inputs.history)
        prefix_index = next(index for index, message in enumerate(source) if message.tool_call_id == full.tool_call_id)
        retained_index = next(index for index, message in enumerate(source) if message.tool_call_id == retained.tool_call_id)
        assert prefix_index < outcome.plan.cut_index <= retained_index
        replacements = [message for message in agent.messages
                        if isinstance(message.content, str) and message.content.startswith("[read_file body unloaded]")]
        replacement, = replacements
        assert replacement.tool_call_id == retained.tool_call_id
        assert tuple(message.tool_call_id for _, message in outcome.resource_edits) == (retained.tool_call_id,)
        assert outcome.resource_transform.replaced_source_tool_call_ids == (retained.tool_call_id,)
        after = list(source)
        after[retained_index] = source[retained_index].model_copy(update={"content": replacement.content})
        before_tokens = _calibrated_context_estimate(source, inputs.estimate_tools, llm=inputs.llm, calibration=inputs.calibration)
        after_tokens = _calibrated_context_estimate(after, inputs.estimate_tools, llm=inputs.llm, calibration=inputs.calibration)
        metrics = {"tokens_before": before_tokens, "tokens_after": after_tokens,
                   "tokens_saved": before_tokens - after_tokens, "transformed": 1}
        assert metrics["tokens_saved"] > 7_000
        assert outcome.resource_transform.metrics() == metrics
        assert not any(message.tool_call_id == full.tool_call_id for message in agent.messages)
        assert {message.tool_call_id for message in model.summary_requests[0]
                if "body unloaded" in str(message.content)} == {full.tool_call_id, retained.tool_call_id}
        if log is not None:
            assert set(outcome.plan.rewrites) == {retained_seq}
            added = log.events[event_count:]
            rewrites = [event["data"]["message"] for event in added
                        if event["type"] == "tool/result" and event["data"].get("surfaceDerived")]
            assert [message["tool_call_id"] for message in rewrites] == [retained.tool_call_id]
            ending, = [event["data"] for event in added if event["type"] == "compaction/end"]
            assert ending["resource_shedding"] == metrics
            for original_message in (full, retained):
                assert next(message for _, message, _ in log.history_messages()
                            if message.tool_call_id == original_message.tool_call_id).content == original_message.content
            assert agent.messages[1:] == log.replay().messages
        else:
            assert not outcome.plan.rewrites and all(message._surface_seq is None for message in source)
            for original_message in (full, retained):
                summary_copy = next(message for message in model.summary_requests[0]
                                    if message.tool_call_id == original_message.tool_call_id)
                stored = Path(summary_copy.content.split("Original result: ", 1)[1])
                assert stored.read_text(encoding="utf-8") == original_message.content
        validate_tool_history(agent.messages)


def register_source(ledger, path, message, *, kind=ResourceClass.RECONSTRUCTABLE):
    ledger.register_full_source(message.tool_call_id, ResourceDescriptor(
        str(path.resolve()), sha256(message.content.encode()).hexdigest(), 1, 100, 100, kind,
    ), message.content)


async def test_shedding_candidates_keep_pins_user_system_and_changed_bodies(tmp_path):
    ledger = ContextResourceLedger()
    history = [Message(role="system", content="S" * 10_000), Message(role="user", content="U" * 10_000)]
    for name, kind in (("ordinary", ResourceClass.RECONSTRUCTABLE),
                       ("pinned", ResourceClass.INSTRUCTION_PINNED),
                       ("unknown", ResourceClass.NON_RECONSTRUCTABLE),
                       ("later-import", ResourceClass.RECONSTRUCTABLE)):
        message = Message(role="tool", name="read_file", tool_call_id=name, content=name * 1_000)
        history.append(message)
        register_source(ledger, tmp_path / f"{name}.txt", message, kind=kind)
    (tmp_path / "later-import.txt").write_text("Effective imported project instructions.", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("@later-import.txt\n", encoding="utf-8")
    runtime = ProjectInstructionRuntime(tmp_path, home=tmp_path / "instruction-home")
    await runtime.snapshot_for_request()
    before = [message.model_dump() for message in history]
    with bind_project_instructions(runtime):
        selected = resource_shedding_candidates(history, ledger)
    assert [item.source.tool_call_id for item in selected] == ["ordinary"]
    assert [message.model_dump() for message in history] == before
    history[2] = history[2].model_copy(update={"content": "a changed or externally compacted message"})
    with bind_project_instructions(runtime):
        assert not resource_shedding_candidates(history, ledger)
    ledger.register_receipt("receipt", ["later-import"])
    assert ledger.claim_refresh_reload(ledger.source("later-import").descriptor)
    assert ledger.invalidate_paths([tmp_path / "later-import.txt"]) == ("later-import",)
    assert "receipt" not in ledger.receipt_ids and "pinned" in ledger.source_ids


async def test_insufficient_shedding_continues_summary_with_one_gate_and_paired_metrics(tmp_path):
    model, ledger, gate = ReadingModel(), ContextResourceLedger(), Gate()
    history = [Message(role="system", content="System policy.")]
    for index in range(12):
        history.extend([Message(role="user", content=f"Original request {index}"),
                        Message(role="assistant", content="retained evidence " * 400)])
    call = ToolCall(id="last-read", type="function", function=FunctionCall(name="read_file", arguments={"path": "source.txt"}))
    history.extend([Message(role="assistant", content="", tool_calls=[call]),
                    Message(role="tool", name="read_file", tool_call_id=call.id, content="resource body\n" * 2_000),
                    Message(role="user", content="Finish the task")])
    register_source(ledger, tmp_path / "source.txt", history[-2])
    before = _calibrated_context_estimate(history, {}, llm=model, calibration=None)
    result = await DefaultCompactEngine().compact_if_needed(CompactionInput(
        tuple(history), 18_000, model, tools={}, summary_input_token_limit=60_000,
        before_compact_async=gate.before_compact, resource_ledger=ledger,
        resource_store=ToolResultStorage(tmp_path / "storage"),
    ))
    assert result.mode == "summary" and result.summary_calls == 1 and len(gate.calls) == 1
    assert result.resource_transform.estimated_before == before
    candidate = list(history)
    for index, updated in result.resource_edits:
        candidate[index] = updated
    assert result.resource_transform.estimated_after == _calibrated_context_estimate(candidate, {}, llm=model, calibration=None)
    assert result.resource_transform.metrics()["tokens_saved"] > 0
    assert "resource body\n" * 2_000 == history[-2].content
    assert any(message.tool_call_id == call.id and "body unloaded" in message.content for message in result.messages)
    validate_tool_history(result.messages)


@pytest.mark.parametrize("durable", [True, False], ids=["durable", "external"])
@pytest.mark.parametrize("layout", ["prefix_only", "mixed", "suffix_only"])
async def test_summary_resource_metrics_follow_published_suffix(tmp_path, durable, layout):
    model, ledger, gate = ReadingModel(), ContextResourceLedger(), Gate()
    tools = {"read_file": ReadTool(workspace_dir=str(tmp_path))}
    history = [Message(role="system", content="Keep the original instructions."),
               Message(role="user", content="Inspect evidence and retain the current task.")]
    sources = {}

    def add_read(call_id):
        call = ToolCall(id=call_id, type="function", function=FunctionCall(
            name="read_file", arguments={"path": f"{call_id}.txt"},
        ))
        message = Message(role="tool", name="read_file", tool_call_id=call_id,
                          content=f"{call_id} evidence\n" * 2_000)
        history.extend([Message(role="assistant", content="", tool_calls=[call]), message])
        register_source(ledger, tmp_path / f"{call_id}.txt", message)
        sources[call_id] = message

    if layout != "suffix_only":
        add_read("prefix-read")
    for index in range(12):
        history.extend([Message(role="user", content=f"Continue investigation {index}."),
                        Message(role="assistant", content="retained evidence " * 400)])
    if layout != "prefix_only":
        add_read("suffix-read")
    history.append(Message(role="user", content="Finish the original task."))
    before = [message.model_dump() for message in history]
    calibration = ContextTokenCalibration()
    calibration.record(model, actual_input_tokens=3, local_input_tokens=2)
    log = SessionLog.create(tmp_path / "sessions", session_id="metrics-fixture", cwd=tmp_path) if durable else None
    gate.log = log

    def start(estimated):
        if log is not None:
            log.append("compaction/start", {"format": 2, "turn": 1, "step": 1,
                                           "estimatedBefore": estimated, "tokenLimit": 18_000})
            log.flush()

    try:
        if log is not None:
            log.append_unlogged_messages(history[1:], turn=1, step=0)
            log.flush()
        effective = [message.model_copy(update={"thinking": "Projected read context"})
                     if message.tool_call_id == "suffix-read" else message for message in history]
        result = await DefaultCompactEngine().compact_if_needed(CompactionInput(
            tuple(effective), 18_000, model, tools=tools, durable_history=tuple(history),
            summary_input_token_limit=60_000, calibration=calibration,
            before_compact_async=gate.before_compact, before_summary=start, session_log=log,
            resource_ledger=ledger, resource_store=ToolResultStorage(tmp_path / "storage"),
        ))
        assert result.mode == "summary" and result.summary_calls == len(model.summary_requests) == 1
        assert len(gate.calls) == 1 and gate.calls[0]["cutIndex"] == 0
        assert [message.model_dump() for message in history] == before
        validate_tool_history(result.messages)
        expected = [] if layout == "prefix_only" else ["suffix-read"]
        published = {message.tool_call_id: message for message in result.messages
                     if message.role == "tool" and message.tool_call_id in sources}
        assert list(published) == expected
        assert [message.tool_call_id for _, message in result.resource_edits] == expected
        if expected:
            metrics = result.resource_transform.metrics()
            assert metrics["transformed"] == 1 and metrics["tokens_saved"] > 0
            assert result.resource_transform.replaced_source_tool_call_ids == tuple(expected)
            assert published["suffix-read"].thinking is None
            changed = [message.model_copy(update={"content": published[message.tool_call_id].content})
                       if message.tool_call_id in published else message for message in effective]
            assert metrics["tokens_before"] == _calibrated_context_estimate(effective, tools, llm=model, calibration=calibration)
            assert metrics["tokens_after"] == _calibrated_context_estimate(changed, tools, llm=model, calibration=calibration)
            assert metrics["tokens_saved"] == metrics["tokens_before"] - metrics["tokens_after"]
        else:
            assert result.resource_transform is None
        temporary = {message.tool_call_id: message for message in model.summary_requests[0]
                     if message.role == "tool" and message.tool_call_id in sources}
        assert set(temporary) == set(sources)
        assert all("body unloaded" in message.content for message in temporary.values())
        if layout == "mixed":
            all_candidates = [temporary.get(message.tool_call_id, message) for message in effective]
            assert metrics["tokens_after"] > _calibrated_context_estimate(all_candidates, tools, llm=model, calibration=calibration)
        if log is not None:
            assert {message.tool_call_id for message in result.plan.rewrites.values()} == set(expected)
            start_index = len(log.events)
            log.commit_compaction(result.plan, turn=1, step=1)
            log.flush()
            assert result.messages[1:] == log.replay().messages
            rewritten = [event["data"]["message"]["tool_call_id"] for event in log.events[start_index:]
                         if event["type"] == "tool/result" and event["data"].get("surfaceDerived")]
            assert rewritten == expected
            originals = {message.tool_call_id: message.content for _, message, _ in log.history_messages()
                         if message.tool_call_id in sources}
            assert originals == {call_id: message.content for call_id, message in sources.items()}
        else:
            assert result.plan.rewrites == {}
            assert all(message._surface_seq is None for message in result.messages)
            for call_id, message in temporary.items():
                stored = Path(message.content.split("Original result: ", 1)[1])
                assert stored.read_text(encoding="utf-8") == sources[call_id].content
    finally:
        if log is not None:
            log.close()


@pytest.mark.parametrize("candidate", ["accepted", "budget_blocked", "cancelled", "optional_blocked"])
async def test_terminal_automatic_compaction_stages_before_replacing_the_surface(tmp_path, monkeypatch, candidate):
    from dataclasses import replace

    from box_agent.context_control import context_run_options
    from box_agent.context_input import DefaultContextEngine

    async with read_session(tmp_path) as (agent, model, gate, _, _, full, log):
        agent.token_limit = 60_000 if candidate == "optional_blocked" else 3_500
        if candidate == "optional_blocked":
            # The old read is beyond the five-round retention slice, so
            # optional compaction genuinely proposes a smaller candidate.
            for index in range(6):
                agent.add_user_message(f"Earlier follow-up {index}.")
                [event async for event in agent.run_events()]
        agent.add_user_message("Continue from the inspected evidence.")
        session = AgentSession(agent=agent)
        session._terminal_settings = object()
        if candidate == "optional_blocked":
            session.context_policy = {"compact_threshold": 0.07}
        options = context_run_options(session, session.build_run_options())
        calls_before = len(model.requests)

        def replacements():
            return [event for event in log.events if isinstance(event.get("surfaceOp"), dict)
                    and event["surfaceOp"]["op"] == "replace"]

        state_before = replacements()
        actual_preview = DefaultContextEngine.apreview_request
        previews = []
        preview_engines = []
        live_binding = []
        actual_stream = model.generate_stream

        async def stream(messages, **options):
            if options.get("call_kind") != "context_summary" and candidate == "optional_blocked":
                live_binding.extend(preview_engines[0]._history)
            async for event in actual_stream(messages, **options):
                yield event

        monkeypatch.setattr(model, "generate_stream", stream)

        async def preview(self, history, **options):
            view = await actual_preview(self, history, **options)
            if any(message.compaction_node == "summary_head" for message in history):
                assert replacements() == state_before
                previews.append(view)
                preview_engines.append(self)
                if candidate in {"budget_blocked", "optional_blocked"}:
                    return replace(view, blocked_reason="Compacted schema makes the exact candidate too large.",
                                   budget_blocked=True)
                if candidate == "cancelled":
                    session.cancelled = True
            return view

        monkeypatch.setattr(DefaultContextEngine, "apreview_request", preview)
        events = [event async for event in agent.run_events(options=options)]
        assert len(previews) == len(gate.calls) == len(model.summary_requests) == 1
        assert not any(event["data"].get("edit", {}).get("reason") == "resource_shedding" for event in log.events)
        stored = next(message for _, message, _ in log.history_messages() if message.tool_call_id == full.tool_call_id)
        assert stored.content == full.content and "EVIDENCE_239" in stored.content
        stop = next(event for event in reversed(events) if isinstance(event, DoneEvent))
        if candidate == "accepted":
            published, = [event for event in events if isinstance(event, SummarizationEvent)]
            assert published.mode == "summary" and not published.resource_shedding
            assert len(model.requests) == calls_before + 1
            assert stop.stop_reason == StopReason.END_TURN
            assert len(replacements()) == len(state_before) + 1
        else:
            assert not any(isinstance(event, SummarizationEvent) for event in events)
            assert len(model.requests) == calls_before + (candidate == "optional_blocked")
            assert replacements() == state_before
            assert any(message is full for message in agent.messages)
            summary_end = [event for event in log.events if event["type"] == "compaction/end"][-1]["data"]
            assert summary_end["stage"] == ("cancelled" if candidate == "cancelled" else "projection")
            if candidate != "cancelled":
                assert "exact candidate too large" in summary_end["error"]
            if candidate == "optional_blocked":
                assert stop.stop_reason == StopReason.END_TURN
                assert any("EVIDENCE_239" in msg.content for msg in model.requests[-1] if msg.role == "tool")
                assert options.compact_engine.threshold_state.suspended
                assert any(msg.tool_call_id == full.tool_call_id and msg.content == full.content
                           for msg in live_binding)
                assert not any(msg.compaction_node == "summary_head" for msg in live_binding)


@pytest.mark.parametrize("case", ["fits", "irreducible", "old_pressure", "old_irreducible"])
async def test_terminal_current_upload_is_not_silently_removed_by_request_limit(tmp_path, case):
    from box_agent.context_control import context_run_options
    from tests.test_image_context_request_preflight import _message

    class Provider(ReadingModel):
        capabilities = {"image_input": True}

        async def generate_stream(self, messages, **kwargs):
            if messages[-1].content == "Begin the old transport fixture.":
                yield StreamEvent(type="text", delta="Old large rendered content.")
                yield StreamEvent(type="finish", finish_reason="stop")
                return
            async for event in super().generate_stream(messages, **kwargs):
                yield event

        def preflight_image_request(self, messages, tools, **kwargs):
            count = sum(1 for message in messages if isinstance(message.content, list)
                        for part in message.content if part.get("type") == "input_image")
            old_size = 50 if any(
                message.role == "assistant" and message.content == "Old large rendered content."
                for message in messages
            ) else 0
            size = 1000 + old_size + 100 * count
            cap = 1100 if case in {"fits", "old_pressure"} else 1000
            return {"body_bytes": size, "budget_bytes": cap, "image_count": count, "fits": size <= cap}

    model = Provider()
    log = SessionLog.create(tmp_path / "sessions", session_id="image-limit-fixture", cwd=tmp_path)
    agent = Agent(model, system_prompt="Inspect the image.", tools=[], enable_builtin_tools=False,
                  deferred_mcp_loading_enabled=False, token_limit=60_000, workspace_dir=str(tmp_path), session_log=log)
    try:
        if case.startswith("old_"):
            agent.add_user_message("Begin the old transport fixture.")
            [event async for event in agent.run_events()]
            for index in range(6):
                agent.add_user_message(f"An earlier task {index} was completed.")
                [event async for event in agent.run_events()]
            model.requests.clear()
        image = _message().content[-1]
        agent.add_user_message("What is in this uploaded image?", image_content=[image])
        session = AgentSession(agent=agent)
        session._terminal_settings = object()
        options = context_run_options(session, session.build_run_options())
        events = [event async for event in agent.run_events(options=options)]
        if case in {"fits", "old_pressure"}:
            request, = model.requests
            assert any(isinstance(msg.content, list) and any(part["type"] == "input_image" for part in msg.content)
                       for msg in request)
            assert agent.image_context.images[0]["delivered"]
            assert len(model.summary_requests) == (1 if case == "old_pressure" else 0)
            if case == "old_pressure":
                published, = [event for event in events if isinstance(event, SummarizationEvent)]
                assert published.mode == "summary"
                assert any(message.content == "Old large rendered content."
                           for _, message, _ in log.history_messages())
        else:
            assert not model.requests and not model.summary_requests
            assert not agent.image_context.images[0]["evicted"]
            assert not agent.image_context.images[0]["delivered"]
            assert not any(isinstance(event, SummarizationEvent) for event in events)
            assert any(isinstance(event, ErrorEvent) and event.is_fatal for event in events)
            assert "What is in this uploaded image?" in str(log.replay().messages)
    finally:
        await agent.aclose()
        log.close()


@pytest.mark.parametrize("mode", ["normal", "hybrid", "codex", "claude"])
async def test_terminal_single_overlong_text_input_is_not_sent_to_any_summary_router(tmp_path, mode):
    from box_agent.context_control import context_run_options

    model = ReadingModel()
    log = SessionLog.create(tmp_path / "sessions", session_id="single-input-fixture", cwd=tmp_path)
    agent = Agent(model, system_prompt="Read the input.", tools=[], enable_builtin_tools=False,
                  deferred_mcp_loading_enabled=False, token_limit=3_500, workspace_dir=str(tmp_path), session_log=log)
    try:
        content = "A current input that must be preserved." * 800
        agent.add_user_message(content)
        session = AgentSession(agent=agent)
        session._terminal_settings = object()
        session.context_policy = {"compact_mode": mode}
        options = context_run_options(session, session.build_run_options())
        events = [event async for event in agent.run_events(options=options)]
        assert not model.requests and not model.summary_requests
        assert not any(isinstance(event, SummarizationEvent) for event in events)
        assert any(isinstance(event, ErrorEvent) and event.is_fatal for event in events)
        assert any(m.is_user_request and m.content == content for m in log.replay().messages)
    finally:
        await agent.aclose()
        log.close()
