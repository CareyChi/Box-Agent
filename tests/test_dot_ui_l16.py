"""权限说明在文件折叠与独立调用适配后的模型可见性。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from box_agent.context_resources import ContextResourceLedger, resource_shedding_candidates
from box_agent.events import ToolCallResult
from box_agent.input_images import attachment_context, prepare_image_attachments
from box_agent.runtime import invoke_tool_with_permissions, run_agent_loop
from box_agent.schema import FunctionCall, LLMResponse, Message, StreamEvent, ToolCall
from box_agent.tool_result_storage import ToolResultStorage
from box_agent.tools.base import Tool, ToolResult
from box_agent.tools.engine.results import ToolResultPipelineInput, process_tool_result
from box_agent.tools.file.read_tool import ReadTool
from box_agent.tools.permissions import CapabilityPolicy, GrantStore, PermissionDecision, PermissionEngine
from box_agent.tools.sub_agent_tool import SubAgentTool


async def test_read_with_feedback_covers_repeats_while_the_whole_message_survives(tmp_path):
    path = tmp_path / "source.txt"
    path.write_text("file body\n" * 80, encoding="utf-8")
    result = await ReadTool(str(tmp_path)).execute(str(path))
    assert result.success
    ledger = ContextResourceLedger()
    messages = []

    def read(call_id, *, feedback=(), content=result.content):
        return process_tool_result(ToolResultPipelineInput(
            messages=messages, tool_call_id=call_id, tool_name="read_file", arguments={"path": str(path)},
            result=result, visible_content=content, visible_error=None,
            result_storage=ToolResultStorage(tmp_path / "results"), resource_ledger=ledger,
            permission_feedback=feedback, hook_text_modified=content != result.content,
        )).tool_message

    read("edited", feedback=("do not quote",), content="redacted")
    assert not ledger.source_ids
    first = read("first", feedback=("check the last line",))
    assert "file body" in first.content and first.content.endswith("check the last line")
    assert not resource_shedding_candidates(messages, ledger)
    repeat = read("second", feedback=("summarize the file",))
    assert "Sources: first" in repeat.content and "file body" not in repeat.content
    assert repeat.content.endswith("User's additional permission instructions:\nsummarize the file")
    assert "check the last line" not in repeat.content
    first.content = first.content.removesuffix("check the last line")
    assert "file body" in read("third").content
    assert ledger.source_ids == ("third",)
    assert [item.source.tool_call_id for item in resource_shedding_candidates(messages, ledger)] == ["third"]


@pytest.mark.parametrize("mode", ["proxy", "native", "denied"])
async def test_attachment_permission_feedback_stays_outside_untrusted_evidence(mode):
    class ImageTool(Tool):
        name = "inspect_images"
        description = "Inspect an image."
        parameters = {"type": "object", "properties": {
            "image_paths": {"type": "array", "items": {"type": "string"}},
            "instruction": {"type": "string"},
        }}
        calls = 0

        async def execute(self, image_paths, instruction):
            self.calls += 1
            if self.calls == 1:
                return ToolResult(success=False, error="image denied", permission_request={"scope": "safety"})
            return ToolResult(
                success=True, content="full evidence", model_context="compact evidence",
                image_content=[{"type": "input_image"}] if mode == "native" else None,
                raw_output={"type": "image_inspection_native" if mode == "native" else "image_inspection",
                            "images": [{"path": image_paths[0]}]},
            )

    tool = ImageTool()
    note = "use text only" if mode == "denied" else "count the rows"
    negotiator = AsyncMock()
    negotiator.negotiate.return_value = PermissionDecision(allowed=mode != "denied", feedback=note)
    attachment = await prepare_image_attachments(
        SimpleNamespace(tools={tool.name: tool}), ["picture.png"], "Describe it",
        permission_negotiator=negotiator,
    )
    evidence, guidance = attachment.text.split("[/HOST_IMAGE_ATTACHMENT_TOOL_RESULT]")
    expected = {"proxy": "compact evidence", "native": "picture.png", "denied": "image denied"}
    assert expected[mode] in evidence and note not in evidence
    assert guidance.endswith("User's additional permission instructions:\n" + note)
    assert attachment.text.count(note) == 1 and note not in str(attachment.tool_result)


@pytest.mark.parametrize("cancelled", [True, False])
async def test_standalone_feedback_is_per_call_and_ignored_after_cancellation(cancelled):
    denied = ToolResult(success=False, error="denied", permission_request={"scope": "safety"})

    class GatedTool(Tool):
        name = "inspect_images"
        description = "Inspect images."
        parameters = {"type": "object", "properties": {}}

        async def execute(self):
            return denied

    tool = GatedTool()
    negotiator = AsyncMock()
    note = "use the description"
    negotiator.negotiate.return_value = PermissionDecision(allowed=False, feedback=note)
    result, decision = await invoke_tool_with_permissions(
        tool, {}, permission_negotiator=negotiator,
        is_cancelled=lambda: cancelled and negotiator.negotiate.await_count > 0,
    )
    assert decision["decision"] == "denied"
    assert (note in attachment_context(result).text) is not cancelled
    assert note not in str(decision) and note not in result.model_dump_json()
    later, _ = await invoke_tool_with_permissions(tool, {})
    assert note not in attachment_context(later).text


@pytest.mark.parametrize("approved", [True, False])
async def test_batch_read_permission_feedback_reaches_synthesis_or_parent(tmp_path, approved):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = tmp_path / "sample.txt"
    path.write_text("prefetched text", encoding="utf-8")
    engine = PermissionEngine(CapabilityPolicy(), workspace, grant_store=GrantStore())
    engine._home_dir = tmp_path.resolve()
    reader = ReadTool(str(workspace), permission_engine=engine)
    child = AsyncMock()
    child.generate.return_value = LLMResponse(content="summary", finish_reason="stop")
    tool = SubAgentTool(llm=child, parent_tools={"read_file": reader}, workspace_dir=str(workspace))
    # 文件正文检查不应误把用户说明当作截断标记。
    note = "look for [Content truncated:" if approved else "use the public copy"
    negotiator = AsyncMock()
    negotiator.negotiate.return_value = PermissionDecision(allowed=approved, feedback=note)
    tool.set_permission_negotiator(negotiator)

    async def stream(*, messages, **kwargs):
        if any(message.role == "tool" for message in messages):
            yield StreamEvent(type="text", delta="done")
            yield StreamEvent(type="finish", finish_reason="stop")
        else:
            yield StreamEvent(type="finish", finish_reason="tool_use", tool_calls=[ToolCall(
                id="batch", type="function", function=FunctionCall(name=tool.name, arguments={
                    "task": "Summarize", "files": [str(path)], "required_tools": ["read_file"],
                }),
            )])

    messages = [Message(role="user", content="Summarize")]
    events = [event async for event in run_agent_loop(
        llm=SimpleNamespace(generate_stream=stream), messages=messages,
        tools={tool.name: tool}, max_steps=3, workspace_dir=str(workspace),
    )]
    result = next(event for event in events if isinstance(event, ToolCallResult))
    assert result.success is approved
    assert note not in str(result.raw_output) and note not in (result.error or "")
    reply = next(message.content for message in messages if message.role == "tool")
    expected = "User's additional permission instructions:\n" + note
    if approved:
        child.generate.assert_awaited_once()
        prompt = child.generate.await_args.kwargs["messages"][-1].content
        task, untrusted = prompt.split("## Untrusted local file contents")
        assert task.count(expected) == 1 and note not in untrusted
        assert "prefetched text" in untrusted and note not in reply
    else:
        child.generate.assert_not_awaited()
        assert "BATCH_FILES_PREFETCH_FAILED" in reply and reply.endswith(expected)
        assert "prefetched text" not in reply
