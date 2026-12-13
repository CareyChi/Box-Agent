from pathlib import Path

import pytest

from box_agent.context_input import DefaultContextEngine
from box_agent.kernel.context_types import project_ordered_history
from box_agent.project_context import PROJECT_INSTRUCTIONS_START, replace_project_instruction_block
from box_agent.project_instructions import ProjectInstructionError, ProjectInstructionRuntime, bind_project_instructions
from box_agent.schema import Message
from box_agent.tools.engine.preparation import prepare_tools
from tests.test_project_services import open_session


async def test_unexpandable_import_keeps_session_and_host_repair_available(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    source_path = work / "AGENTS.md"
    target = "~instruction-unavailable/rules.md"
    source_path.write_text(f"before\n@{target}\nafter\n", encoding="utf-8")
    expanduser = Path.expanduser

    def unavailable_user(path):
        if str(path) == target:
            raise RuntimeError("Could not determine home directory.")
        return expanduser(path)

    monkeypatch.setattr(Path, "expanduser", unavailable_user)
    session, _, _ = await open_session(tmp_path, monkeypatch)
    try:
        runtime = session.project_instructions
        listing = await runtime.list_sources()
        source = next(item for item in listing["sources"] if item["path"] == str(source_path))
        diagnostic, = listing["diagnostics"]
        assert diagnostic["code"] == "PROJECT_INSTRUCTION_PATH_ERROR"
        assert diagnostic["sourceId"] == source["id"]
        assert diagnostic["revision"] == source["revision"]
        assert diagnostic["line"] == 2 and diagnostic["target"] == target
        read = await runtime.read_source(source["id"])
        assert read["content"] == source_path.read_text(encoding="utf-8")
        assert read["editable"] and read["revision"]
        with pytest.raises(ProjectInstructionError, match="Cannot resolve imported instruction path"):
            await session.add_user_input("blocked input")
        assert len(session.agent.messages) == 1
        await runtime.write_source(source["id"], "repaired source", expected_revision=read["revision"])
        await session.add_user_input("valid input")
        assert "repaired source" in (await runtime.snapshot_for_request()).prompt
    finally:
        await session.aclose()


@pytest.mark.parametrize("structured", [False, True])
async def test_real_context_preparation_keeps_one_instruction_block_across_system_messages(tmp_path, structured):
    work, home = tmp_path / "work", tmp_path / "home"
    work.mkdir()
    home.mkdir()
    (work / "AGENTS.md").write_text("CURRENT_SCOPED_RULE", encoding="utf-8")
    runtime = ProjectInstructionRuntime(work, home=home)
    old = replace_project_instruction_block("SECOND_FIXED", "obsolete rule")
    second = ([{"type": "text", "text": old, "cache_control": {"type": "ephemeral"}}]
              if structured else old)
    history = [Message(role="system", content="FIRST_FIXED"),
               Message(role="system", content=second), Message(role="user", content="task")]
    for index, message in enumerate(history):
        message._surface_seq = index + 10
    engine = DefaultContextEngine()
    with bind_project_instructions(runtime):
        request = await engine.aprepare_request(history, prepared_tools=prepare_tools([]), token_limit=20000)
        budget = project_ordered_history(history, engine.project_history)
    for messages in (request.messages, request.context_messages, budget):
        text = str([message.content for message in messages])
        assert text.count(PROJECT_INSTRUCTIONS_START) == 1
        assert text.count("CURRENT_SCOPED_RULE") == 1
        assert "obsolete rule" not in text
        assert "FIRST_FIXED" in text and "SECOND_FIXED" in text
    assert [message._surface_seq for message in budget] == [10, 11, 12]
    assert budget[-1] is history[-1]
    assert "obsolete rule" in str(history[1].content)
    if structured:
        assert request.messages[1].content[0]["cache_control"] == {"type": "ephemeral"}


async def test_budget_projection_preserves_empty_system_positions_when_instructions_are_removed(tmp_path):
    work, home = tmp_path / "work", tmp_path / "home"
    work.mkdir()
    home.mkdir()
    runtime = ProjectInstructionRuntime(work, home=home)
    history = [Message(role="system", content=replace_project_instruction_block("", "removed rule")),
               Message(role="system", content="FIXED"), Message(role="user", content="task")]
    history[0]._surface_seq = 17
    await runtime.refresh()
    engine = DefaultContextEngine()
    with bind_project_instructions(runtime):
        budget = project_ordered_history(history, engine.project_history)
        request = await engine.aprepare_request(history, prepared_tools=prepare_tools([]), token_limit=20000)
    assert len(budget) == len(history)
    assert budget[0].content == "" and budget[0]._surface_seq == 17
    assert [message.content for message in request.messages] == ["FIXED", "task"]
