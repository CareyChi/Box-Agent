import pytest

from box_agent.project_instructions import ProjectInstructionRuntime, bind_project_instructions
from box_agent.tools.ripgrep_tool import GlobTool, GrepTool
from box_agent.tools.staged_file_write_tool import StagedFileWriteTool
from tests.test_ripgrep_tool import require_rg


def runtime_for(tmp_path):
    work, home = tmp_path / "work", tmp_path / "home"
    work.mkdir()
    home.mkdir()
    return ProjectInstructionRuntime(work, home=home)


@pytest.mark.parametrize("tool_class", [GlobTool, GrepTool])
@pytest.mark.parametrize("access", ["workspace", "denied", "full_external"])
async def test_search_activates_only_authorized_instruction_roots(tmp_path, tool_class, access):
    runtime = runtime_for(tmp_path)
    directory = runtime.workspace / "src" if access == "workspace" else tmp_path / "external"
    directory.mkdir()
    (directory / "AGENTS.md").write_text("LOCAL_SEARCH_RULE", encoding="utf-8")
    target = directory / "note.txt"
    target.write_text("needle", encoding="utf-8")
    tool = tool_class(workspace_dir=str(runtime.workspace), executable=require_rg(),
                      allow_full_access=access == "full_external")
    await runtime.snapshot_for_request()
    arguments = ({"pattern": "*.txt", "path": str(directory)} if tool_class is GlobTool else
                 {"pattern": "needle", "path": str(target)})
    with bind_project_instructions(runtime):
        result = await tool.invoke(arguments)
    assert result.success is (access != "denied")
    assert ("LOCAL_SEARCH_RULE" in runtime.snapshot.prompt) is (access == "workspace")
    assert (directory in runtime.snapshot.active_directories) is (access == "workspace")


@pytest.mark.parametrize("tool_class", [GlobTool, GrepTool])
async def test_search_reports_instruction_error_before_starting_process(tmp_path, monkeypatch, tool_class):
    runtime = runtime_for(tmp_path)
    directory = runtime.workspace / "src"
    directory.mkdir()
    (directory / "AGENTS.md").write_text("@missing.md", encoding="utf-8")
    target = directory / "note.txt"
    target.write_text("needle", encoding="utf-8")
    tool = tool_class(workspace_dir=str(runtime.workspace), executable="unused", allow_full_access=False)

    async def unexpected_spawn(**kwargs):
        pytest.fail("Search must not run before invalid project instructions are repaired")

    monkeypatch.setattr(tool, "_spawn", unexpected_spawn)
    arguments = ({"pattern": "*.txt", "path": str(directory)} if tool_class is GlobTool else
                 {"pattern": "needle", "path": str(target)})
    with bind_project_instructions(runtime):
        result = await tool.invoke(arguments)
    assert not result.success
    assert result.raw_output["code"] == "PROJECT_INSTRUCTION_MISSING"


@pytest.mark.parametrize("confirm_edits", [False, True])
async def test_staged_commit_delivers_new_instructions_before_publication_and_keeps_transaction(tmp_path, confirm_edits):
    runtime = runtime_for(tmp_path)
    directory = runtime.workspace / "src"
    directory.mkdir()
    (directory / "AGENTS.md").write_text("SCOPED_WRITE_RULE", encoding="utf-8")
    target = directory / "out.txt"
    target.write_text("original", encoding="utf-8")
    tool = StagedFileWriteTool(str(runtime.workspace), allow_full_access=False)
    tool.confirm_workspace_edits = confirm_edits
    await runtime.snapshot_for_request()
    with bind_project_instructions(runtime):
        begin = await tool.invoke({"action": "begin", "path": str(target), "expected_chunks": 1})
        write_id = begin.raw_output["write_id"]
        appended = await tool.invoke({"action": "append_text", "write_id": write_id,
                                      "chunk_index": 0, "content": "replacement"})
        blocked = await tool.invoke({"action": "commit", "write_id": write_id})
        assert begin.success and appended.success and not blocked.success
        assert blocked.raw_output["code"] == "PROJECT_INSTRUCTIONS_CHANGED"
        assert blocked.permission_request is None
        assert "SCOPED_WRITE_RULE" in blocked.content
        assert target.read_text(encoding="utf-8") == "original"
        assert tool._writes[write_id].temporary.read_text(encoding="utf-8") == "replacement"
        assert tool._writes[write_id].next_index == 1
        repeated = await tool.invoke({"action": "commit", "write_id": write_id})
        assert not repeated.success and target.read_text(encoding="utf-8") == "original"
        await runtime.snapshot_for_request()
        committed = await tool.invoke({"action": "commit", "write_id": write_id})
        if confirm_edits:
            assert not committed.success
            assert committed.permission_request["requested_scope"] == "workspace_edit"
            assert "replacement" in committed.permission_request["diff"]
            assert target.read_text(encoding="utf-8") == "original"
            tool.approve_permission_request(committed.permission_request)
            committed = await tool.invoke({"action": "commit", "write_id": write_id})
    assert committed.success
    assert target.read_text(encoding="utf-8") == "replacement"
    assert write_id not in tool._writes


@pytest.mark.parametrize("valid", [False, True])
async def test_staged_append_file_activates_source_instructions_before_copying_chunk(tmp_path, valid):
    runtime = runtime_for(tmp_path)
    source_dir = runtime.workspace / "src"
    source_dir.mkdir()
    (source_dir / "AGENTS.md").write_text("SOURCE_RULE" if valid else "@missing.md", encoding="utf-8")
    source = source_dir / "input.txt"
    source.write_text("copied chunk", encoding="utf-8")
    tool = StagedFileWriteTool(str(runtime.workspace), allow_full_access=False)
    await runtime.snapshot_for_request()
    with bind_project_instructions(runtime):
        begin = await tool.invoke({"action": "begin", "path": "output.txt", "expected_chunks": 1})
        write_id = begin.raw_output["write_id"]
        appended = await tool.invoke({"action": "append_file", "write_id": write_id,
                                      "chunk_index": 0, "path": str(source)})
        assert appended.success is valid
        if valid:
            assert "SOURCE_RULE" in runtime.snapshot.prompt
            assert tool._writes[write_id].temporary.read_text(encoding="utf-8") == "copied chunk"
        else:
            assert appended.raw_output["code"] == "PROJECT_INSTRUCTION_MISSING"
            assert tool._writes[write_id].next_index == 0
            assert tool._writes[write_id].temporary.read_bytes() == b""
        aborted = await tool.invoke({"action": "abort", "write_id": write_id})
    assert aborted.success and not tool._writes
    assert not (runtime.workspace / "output.txt").exists()
