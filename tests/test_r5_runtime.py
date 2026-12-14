"""R5：共享会话服务、计划门禁与无头输入的回归。"""

from contextlib import closing
import logging
import os

import httpx
from mcp.client.streamable_http import StreamableHTTPTransport
import pytest

from box_agent.agent import Agent
from box_agent.cli_input import prepare_input
from box_agent.events import ToolCallResult, ToolCallStart
from box_agent.project_instructions import ProjectInstructionError, ProjectInstructionRuntime
from box_agent.runtime import run_agent_loop
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog, SessionLogCorrupted
from box_agent.tools.chat_references import ChatReferences
from box_agent.tools.mcp_loader import quiet_mcp_output
from tests.test_cli_r5_display import startup
from tests.test_core import FunctionCall, LLMResponse, MockLLM, PlanWriteStubTool, ToolCall, _task_msgs


def test_plain_windows_paths_with_forward_and_mixed_separators_are_retained(tmp_path):
    root = tmp_path / "project [1]"
    root.mkdir()
    for index in range(3):
        target = root / f"report{index}.pdf"
        target.write_bytes(b"fixture")
        spelling = (str(target), target.as_posix(), root.as_posix() + os.sep + target.name)[index]
        references = ChatReferences(root)
        references.retain_text(f"Result: {spelling}\n")
        assert target in references.paths


@pytest.mark.parametrize("first_pending", [True, False])
async def test_parallel_plan_results_use_their_own_admission_mode(tmp_path, first_pending):
    class ParallelPlan(PlanWriteStubTool):
        parallel_safe = True

    plans = [
        ToolCall(id=title, type="function", function=FunctionCall(
            name="plan_write", arguments={"action": "set", "title": title},
        )) for title in ("first", "second")
    ]
    llm = MockLLM([
        LLMResponse(content="", finish_reason="tool", tool_calls=plans),
        LLMResponse(content="finished", finish_reason="stop"),
    ])
    agent = Agent(llm, "Box-Agent", [ParallelPlan()], workspace_dir=str(tmp_path))
    pending = first_pending
    agent.mcp_tool_exposure.require_local_tools(("plan_write",))
    agent.mcp_tool_exposure.require_plan_approval_provider = lambda: pending
    results = {}
    async for event in run_agent_loop(
        llm=llm, messages=_task_msgs(), tools=agent.tools, workspace_dir=str(tmp_path),
        tool_exposure_manager=agent.mcp_tool_exposure, max_steps=3, max_parallel_tools=2,
    ):
        if isinstance(event, ToolCallStart) and event.tool_call_id == "second":
            # 两次准入之间切换；此时第一项尚未返回。
            assert not results
            pending = not first_pending
        if isinstance(event, ToolCallResult):
            assert event.success
            results[event.tool_call_id] = event.raw_output
    assert set(results) == {"first", "second"}
    for key, expected in (("first", first_pending), ("second", not first_pending)):
        assert results[key]["plan"]["title"] == key
        assert (results[key].get("approval", {}).get("state") == "pending") is expected
        assert results[key]["plan"]["status"] == ("draft" if expected else "active")


async def test_mcp_quiet_teardown_only_filters_empty_termination_warning(caplog):
    transport = StreamableHTTPTransport("https://example.com/mcp")
    transport.session_id = "test-session"
    calls = []

    def delete(request):
        calls.append(request.method)
        if len(calls) == 3:
            return httpx.Response(503)
        raise httpx.ReadTimeout("", request=request)

    def warnings():
        return [r.getMessage().strip() for r in caplog.records if r.name == "mcp.client.streamable_http"]

    async with httpx.AsyncClient(transport=httpx.MockTransport(delete)) as client:
        with caplog.at_level(logging.WARNING, logger="mcp.client.streamable_http"):
            await transport.terminate_session(client)
            assert warnings() == ["Session termination failed:"]
            caplog.clear()
            with quiet_mcp_output():
                await transport.terminate_session(client)
                await transport.terminate_session(client)
                logging.getLogger("mcp.client.streamable_http").warning("other transport problem")
            await transport.terminate_session(client)
    assert calls == ["DELETE"] * 4
    assert warnings() == [
        "Session termination failed: 503", "other transport problem", "Session termination failed:",
    ]


def test_session_inventory_reports_one_corrupt_log_and_keeps_the_rest(tmp_path, caplog):
    service = SessionService(tmp_path / "sessions")
    for session_id in ("valid", "unreadable"):
        with closing(SessionLog.create(service.root, session_id=session_id, cwd=tmp_path)) as log:
            log.append("turn/start", {"turn": 1})
            log.append("turn/end", {"turn": 1, "reason": "completed"})
            log.flush()
    broken = service.info("unreadable").path
    records = broken.read_bytes().splitlines(keepends=True)
    records[1] = b"{private-data\n"
    broken.write_bytes(b"".join(records))
    with caplog.at_level(logging.WARNING, logger="box_agent.session_control"):
        assert [row.session_id for row in service.list(workspace=tmp_path)] == ["valid"]
        assert [row.info.session_id for row in service.entries()] == ["valid"]
        assert service.list(workspace=tmp_path / "elsewhere") == []
    assert "unreadable" in caplog.text and "private-data" not in caplog.text
    assert broken.read_bytes() == b"".join(records)
    with pytest.raises(SessionLogCorrupted):
        service.info("unreadable")


def test_nonexistent_inline_references_keep_stdin_text_and_explicit_attachments_are_strict(tmp_path):
    text = "@dataclass(frozen=True)\nclass Row:\n    value: int\n@missing"
    assert prepare_input(text, tmp_path, allow_missing_inline_files=True) == text
    existing = tmp_path / "real.txt"
    existing.touch()
    mixed = text + " @real.txt"
    prepared = prepare_input(mixed, tmp_path, allow_missing_inline_files=True)
    assert prepared.user_text == mixed
    assert [part["uri"] for part in prepared.blocks[1:]] == [existing.as_uri()]
    with pytest.raises(FileNotFoundError):
        prepare_input("read this", tmp_path, ["missing"], allow_missing_inline_files=True)
    with pytest.raises(FileNotFoundError):
        prepare_input("@missing", tmp_path)


@pytest.mark.parametrize("stream_input", [False, True])
async def test_headless_print_and_stream_pass_unknown_inline_references_to_turn(startup, monkeypatch, stream_input):
    import io
    import json
    from unittest.mock import AsyncMock, Mock

    from box_agent import cli

    text = "@dataclass(frozen=True)\nclass Row:\n    value: int\n@missing"
    turn = AsyncMock(return_value="done")
    monkeypatch.setattr(cli, "_run_session_turn", turn)
    if stream_input:
        message = {"type": "user", "message": {"role": "user", "content": text}}
        monkeypatch.setattr(cli.sys, "stdin", io.StringIO(json.dumps(message) + "\n"))
    code = await cli.run_agent(**startup, cli_options={"agent": "original"}, output=Mock(),
                               task=None if stream_input else text, stream_input=stream_input,
                               goal_autopilot_enabled=False)
    assert code == 0
    turn.assert_awaited_once()
    assert turn.await_args.kwargs["user_message"] == text


async def test_ancestor_can_reference_its_other_discovered_instruction_once(tmp_path):
    workspace = tmp_path / "root" / "sub"
    workspace.mkdir(parents=True)
    agents = workspace.parent / "AGENTS.md"
    claude = workspace.parent / "CLAUDE.md"
    agents.write_text("Shared guidance", encoding="utf-8")
    claude.write_text("@AGENTS.md\nParent guidance", encoding="utf-8")
    runtime = ProjectInstructionRuntime(workspace, home=tmp_path / "user")
    snapshot = await runtime.snapshot_for_request()
    assert snapshot.prompt.count("Shared guidance") == 1
    assert snapshot.prompt.count("Parent guidance") == 1
    sources = {s.path: s for s in snapshot.sources}
    assert not sources[agents].editable and not sources[claude].editable
    assert any(edge.source_id == sources[claude].id and edge.target_id == sources[agents].id
               for edge in snapshot.imports)
    # 只允许该祖先下本来就会发现的固定来源，不授权同目录的其他文件。
    (workspace.parent / "other.md").write_text("Not allowed", encoding="utf-8")
    claude.write_text("@other.md", encoding="utf-8")
    with pytest.raises(ProjectInstructionError) as caught:
        await runtime.snapshot_for_request()
    assert caught.value.code == "PROJECT_INSTRUCTION_OUTSIDE_ROOT"
    assert not any(s.content == "Not allowed" for s in runtime.snapshot.sources)
