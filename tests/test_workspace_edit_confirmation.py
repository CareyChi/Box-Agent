from types import SimpleNamespace

import pytest

from box_agent.events import PermissionRequestEvent
from box_agent.tools.engine.execution import (
    PermissionChainCompleted,
    _permission_event_kwargs,
    stream_tool_permission_chain,
)
from box_agent.tools.file_tools import AppendTool, EditTool, WriteTool
from box_agent.tools.staged_file_write_tool import StagedFileWriteTool


TOOLS = [WriteTool, AppendTool, EditTool, StagedFileWriteTool]


async def write_arguments(tool, path, *, old="old", new="new\n"):
    if isinstance(tool, StagedFileWriteTool):
        begun = await tool.execute(action="begin", path=path, expected_chunks=1)
        if not begun.success:
            return {"action": "begin", "path": path, "expected_chunks": 1}
        write_id = begun.raw_output["write_id"]
        assert (await tool.execute(
            action="append_text", write_id=write_id, chunk_index=0, content=new,
        )).success
        return {"action": "commit", "write_id": write_id}
    if isinstance(tool, EditTool):
        return {"path": path, "old_str": old, "new_str": new.rstrip("\n")}
    return {"path": path, "content": new}


@pytest.mark.parametrize("tool_cls", TOOLS)
@pytest.mark.parametrize("confirm", [False, True])
async def test_edit_confirmation_and_single_use_approval(tmp_path, tool_cls, confirm):
    tool = tool_cls(tmp_path)
    target = tmp_path / "file.txt"
    target.write_bytes(b"old\n")
    assert tool.confirm_workspace_edits is False
    if confirm:
        tool.confirm_workspace_edits = True
    arguments = await write_arguments(tool, target.name)
    result = await tool.execute(**arguments)
    if confirm:
        request = result.permission_request
        assert not result.success
        assert request["scope"] == request["requested_scope"] == "workspace_edit"
        assert request["operation"] == "edit"
        assert request["path"] == str(target)
        assert request["temporary_supported"] and not request["persistent_supported"]
        hunk = "@@ -1 +1,2 @@\n old\n+new\n" if tool_cls is AppendTool else "@@ -1 +1 @@\n-old\n+new\n"
        assert request["diff"] == "--- file.txt\n+++ file.txt\n" + hunk
        assert target.read_bytes() == b"old\n"
        tool.approve_permission_request(request)
        result = await tool.execute(**arguments)
    assert result.success and result.permission_request is None
    expected = "old\nnew\n" if tool_cls is AppendTool else "new\n"
    assert target.read_text(encoding="utf-8") == expected
    if confirm:
        target.write_bytes(b"old\n")
        arguments = await write_arguments(tool, target.name)
        assert (await tool.execute(**arguments)).permission_request["operation"] == "edit"
        assert target.read_bytes() == b"old\n"


@pytest.mark.parametrize("tool_cls", TOOLS)
async def test_workspace_edit_request_contains_only_public_fields(tmp_path, tool_cls):
    tool = tool_cls(tmp_path)
    tool.confirm_workspace_edits = True
    target = tmp_path / "file.txt"
    target.write_bytes(b"old\n")
    arguments = await write_arguments(tool, target.name)
    result = await tool.execute(**arguments)

    assert set(result.permission_request) == {
        "scope", "requested_scope", "operation", "path", "diff", "reason",
        "temporary_supported", "persistent_supported",
    }


@pytest.mark.parametrize("tool_cls", TOOLS)
@pytest.mark.parametrize("granted", [True, False])
async def test_workspace_edit_through_permission_chain(tmp_path, tool_cls, granted):
    tool = tool_cls(tmp_path)
    tool.confirm_workspace_edits = True
    target = tmp_path / "new.txt"
    editing = tool_cls is EditTool
    if editing:
        target.write_bytes(b"old\n")
    arguments = await write_arguments(tool, target.name, new="one\ntwo\n")
    initial = await tool.execute(**arguments)

    class Negotiator:
        async def negotiate(self, request):
            event = PermissionRequestEvent(tool_call_id="create", **_permission_event_kwargs(request))
            if editing:
                assert target.read_bytes() == b"old\n"
                assert event.operation == "edit"
                hunk = "@@ -1 +1,2 @@\n-old\n+one\n+two\n"
            else:
                assert not target.exists()
                assert event.operation == "create"
                hunk = "@@ -0,0 +1,2 @@\n+one\n+two\n"
            assert event.diff == "--- new.txt\n+++ new.txt\n" + hunk
            return granted

    records = [record async for record in stream_tool_permission_chain(
        result=initial,
        permission_negotiator=Negotiator(),
        tool_name=tool.name,
        tool=tool,
        arguments=arguments,
        retry_offer_error=lambda: None,
    )]
    completed = records[-1]
    assert isinstance(completed, PermissionChainCompleted)
    assert completed.result.success is granted
    assert completed.policy_decision["decision"] == ("approved" if granted else "denied")
    assert target.exists() is (editing or granted)
    if granted:
        assert target.read_text(encoding="utf-8") == "one\ntwo\n"
    elif editing:
        assert target.read_bytes() == b"old\n"


@pytest.mark.parametrize("chunked", [False, True])
async def test_denied_write_cleans_new_directories_and_allows_fresh_retry(tmp_path, chunked):
    tool = WriteTool(tmp_path)
    tool.confirm_workspace_edits = True
    path = "a/b/new.txt"
    target = tmp_path / path
    requests = []

    class Negotiator:
        async def negotiate(self, request):
            requests.append(request)
            return len(requests) == 2

    async def submit(content, index):
        arguments = dict(path=path, content=content, chunk_index=index, final=True)
        initial = await tool.execute(**arguments)
        records = [record async for record in stream_tool_permission_chain(
            result=initial,
            permission_negotiator=Negotiator(),
            tool_name=tool.name,
            tool=tool,
            arguments=arguments,
            retry_offer_error=lambda: None,
        )]
        return records[-1]

    if chunked:
        first = await tool.execute(path, "first\n", chunk_index=0, final=False)
        assert first.success and first.permission_request is None
    denied = await submit("last\n", 1 if chunked else 0)
    assert denied.policy_decision["decision"] == "denied"
    assert not denied.result.success
    assert not (tmp_path / "a").exists()
    assert not list(tmp_path.rglob("*.part"))
    assert not tool._pending_edit_digests

    retry = await submit("replacement\n", 0)
    assert retry.result.success, retry.result.error
    assert len(requests) == 2
    assert requests[1]["diff"].endswith("+replacement\n")
    assert target.read_bytes() == b"replacement\n"


@pytest.mark.parametrize("tool_cls", TOOLS)
async def test_outside_workspace_retains_existing_permission_request(tmp_path, tool_cls):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"old\n")

    class PermissionEngine:
        def check(self, **kwargs):
            assert kwargs["resource"]["path"] == str(outside)
            return SimpleNamespace(allowed=False, reason="fixture", permission_request={
                "scope": "filesystem", "requested_scope": "fixture",
            })

    tool = tool_cls(workspace, permission_engine=PermissionEngine())
    tool.confirm_workspace_edits = True
    arguments = await write_arguments(tool, str(outside))
    result = await tool.execute(**arguments)
    assert result.permission_request == {"scope": "filesystem", "requested_scope": "fixture"}
    assert outside.read_bytes() == b"old\n"


async def test_chunked_write_only_requests_on_final_chunk(tmp_path):
    tool = WriteTool(tmp_path)
    tool.confirm_workspace_edits = True
    target = tmp_path / "chunked.txt"
    first = await tool.execute(target.name, "first\n", chunk_index=0, final=False)
    assert first.success and not target.exists()
    last = await tool.execute(target.name, "last\n", chunk_index=1)
    assert last.permission_request["diff"].endswith("+first\n+last\n")
    assert not target.exists()
    tool.approve_permission_request(last.permission_request)
    assert (await tool.execute(target.name, "last\n", chunk_index=1)).success
    assert target.read_bytes() == b"first\nlast\n"


async def test_approval_cannot_cover_changed_base_content(tmp_path):
    tool = AppendTool(tmp_path)
    tool.confirm_workspace_edits = True
    target = tmp_path / "append.txt"
    target.write_bytes(b"first\n")
    initial = await tool.execute(target.name, "added\n")
    tool.approve_permission_request(initial.permission_request)
    target.write_bytes(b"changed\n")
    retry = await tool.execute(target.name, "added\n")
    assert retry.permission_request["diff"].endswith(" changed\n+added\n")
    assert target.read_bytes() == b"changed\n"
    tool.approve_permission_request(retry.permission_request)
    assert (await tool.execute(target.name, "added\n")).success
    repeat = await tool.execute(target.name, "added\n")
    assert repeat.permission_request["operation"] == "edit"
    assert target.read_text(encoding="utf-8") == "changed\nadded\n"


async def test_diff_is_limited_to_400_lines(tmp_path):
    tool = WriteTool(tmp_path)
    tool.confirm_workspace_edits = True
    result = await tool.execute("large.txt", "line\n" * 401)
    lines = result.permission_request["diff"].splitlines()
    assert len(lines) == 400
    assert "truncated" in lines[-1]
    assert not (tmp_path / "large.txt").exists()
