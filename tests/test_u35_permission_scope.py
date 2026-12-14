"""U35：目录持久化与单独的会话、规则、计划、委派权限边界。"""

from contextlib import aclosing
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from acp.schema import AllowedOutcome, RequestPermissionResponse
import pytest

from box_agent.acp import _PermissionNegotiator
from box_agent.agent_profiles import set_permission_mode
from box_agent.api import ControlCommand
from box_agent.cli_input import TerminalPermissionNegotiator
from box_agent.directory_permissions import save_directory_permission
from box_agent.events import ToolCallResult
from box_agent.run_control import PermissionBroker
from box_agent.schema import FunctionCall, LLMResponse, StreamEvent, ToolCall
from box_agent.tools.permissions import FILESYSTEM_WRITE, GrantStore
from tests.test_core import CapturingStreamLLM
from tests.test_permission_rules_execution import rules_at
from tests.test_u35_cli import _session


@pytest.mark.parametrize("host", ["acp", "run_control"])
async def test_approve_session_only_grants_the_directory_in_memory(tmp_path, host):
    directory = tmp_path / "notes"
    directory.mkdir()
    store = GrantStore()
    store.save_project_directory = AsyncMock()
    request = {
        "scope": "filesystem", "requested_scope": "user_home", "operation": "read",
        "path": str(directory / "one.txt"),
    }

    if host == "acp":
        conn = AsyncMock()
        conn.request_permission.return_value = RequestPermissionResponse(
            outcome=AllowedOutcome(outcome="selected", optionId="approve_session"),
        )
        dialog = _PermissionNegotiator(conn, "fixture", store)
        assert await dialog.negotiate(request) is True
        conn.request_permission.assert_awaited_once()
        options = conn.request_permission.await_args.kwargs["options"]
        assert "approve_session" in {option.option_id for option in options}
    else:
        async def respond(event):
            assert event.persistent_supported
            assert await broker.respond(ControlCommand.permission_response(
                event.request_id, option_id="approve_session",
            ))

        broker = PermissionBroker(run_id="fixture", on_request=lambda _: None, grant_store=store)
        async with aclosing(broker):
            broker.set_event_sink(respond)
            assert await broker.negotiate(request) is True

    store.clear_prompt_grants()
    assert store.has_filesystem_dir_grant(directory.resolve() / "two.txt")
    assert not store.has_filesystem_dir_grant(tmp_path.resolve() / "other.txt")
    store.save_project_directory.assert_not_called()


@pytest.mark.parametrize("scope", ["workspace_edit", "filesystem"])
async def test_terminal_approve_rule_saves_only_the_exact_rule(tmp_path, scope):
    target = tmp_path.resolve() / "note.txt"
    rule = f"write_file({target.as_posix()})"
    store = GrantStore()
    store.save_project_directory = AsyncMock()
    save_rule = AsyncMock(return_value=True)
    choose = AsyncMock(return_value="approve_rule")
    dialog = TerminalPermissionNegotiator(SimpleNamespace(choose_permission=choose), store, AsyncMock())
    with rules_at(tmp_path, save=save_rule) as rules:
        request = {
            "scope": scope, "requested_scope": "workspace_edit" if scope == "workspace_edit" else "user_home",
            "operation": "write", "path": str(target), "persist_rule_supported": True,
            "suggested_rule": rule, "_rule_generation": rules.generation,
        }
        assert await dialog.negotiate(request) is True

    choose.assert_awaited_once()
    options = dict(choose.await_args.args[1])
    assert "approve_rule" in options
    if scope == "filesystem":
        # 即使同屏也提供了项目目录选项，选择精确规则仍不能写目录。
        assert "from this project" in options["session"]
    save_rule.assert_awaited_once_with(rule, rules.generation)
    store.save_project_directory.assert_not_called()
    assert not store.has_filesystem_dir_grant(target)
    assert not store.has_grant("workspace_edit", "workspace_edit")


@pytest.fixture
async def approved_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    work = tmp_path / "work"
    work.mkdir()
    notes = tmp_path / "notes"
    notes.mkdir()
    target = notes / "note.txt"
    target.write_text("fixture-original", encoding="utf-8")
    async with _session(work, "setup", profile="cli") as session:
        assert await save_directory_permission(session.grant_store, notes)
    async with _session(work, "reopened", profile="cli") as session:
        assert session.grant_store.has_filesystem_dir_grant(target.resolve())
        assert session.permission_engine.check(FILESYSTEM_WRITE, {"path": str(target)}).allowed
        yield session, work, target


def _call(name, call_id, **arguments):
    return ToolCall(id=call_id, type="function", function=FunctionCall(name=name, arguments=arguments))


async def test_approved_directory_still_requires_plan_approval(approved_cli, monkeypatch):
    session, _, target = approved_cli
    await set_permission_mode(session, "plan")
    assert session.permission_engine.check(FILESYSTEM_WRITE, {"path": str(target)}).allowed

    async def plan_turn(messages, **kwargs):
        descriptions = (json.loads(m.content) for m in messages if m.name == "tool_descriptions")
        ref = next(item["tool_ref"] for item in descriptions if item["name"] == "plan_write")
        yield StreamEvent(type="finish", finish_reason="tool_use", tool_calls=[
            _call("write_file", "write", path=str(target), content="draft"),
            _call("call_tool", "plan", tool_ref=ref, arguments_json='{"action":"set","title":"Update note"}'),
        ])

    monkeypatch.setattr(session.agent.llm, "generate_stream", plan_turn)
    await session.add_user_input("Update the project note and verify it.")
    options = session.build_run_options(
        force_plan_start=session.force_plan_start, require_plan_approval=session.require_plan_approval,
    )
    results = [
        event async for event in session.run_events(options=options) if isinstance(event, ToolCallResult)
    ]
    write, plan = results
    assert write.tool_name == "write_file" and not write.success
    assert "paused until the user approves" in write.error
    assert plan.tool_name == "plan_write" and plan.success
    assert plan.raw_output["approval"]["state"] == "pending"
    assert target.read_text(encoding="utf-8") == "fixture-original"


async def test_child_reads_approved_directory_but_keeps_write_scope(approved_cli, monkeypatch):
    session, work, target = approved_cli
    model = CapturingStreamLLM([
        LLMResponse(content="", finish_reason="tool", tool_calls=[call]) for call in (
            _call("read_file", "read", path=str(target)),
            _call("write_file", "assigned", path="report.txt", content="fixture-report"),
            _call("write_file", "unassigned", path=str(target), content="draft"),
        )
    ] + [LLMResponse(content="Done.", finish_reason="stop")])
    monkeypatch.setattr(session.agent.llm, "generate_stream", model.generate_stream)
    result = await session.agent.tools["sub_agent"].execute(
        task="Read the note and write the assigned report.",
        required_tools=["read_file", "write_file"], write_scope=["report.txt"],
    )
    assert result.success, result.error
    replies = {m.tool_call_id: m.content for m in model.message_calls[-1] if m.role == "tool"}
    assert "fixture-original" in replies["read"]
    assert "WRITE_SCOPE_VIOLATION" in replies["unassigned"]
    assert (work / "report.txt").read_text(encoding="utf-8") == "fixture-report"
    assert target.read_text(encoding="utf-8") == "fixture-original"
