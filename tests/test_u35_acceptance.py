"""U35：在隔离的用户目录中贯通权限对话、落盘、会话重建与权限检查。"""

from contextlib import asynccontextmanager
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from acp.schema import AllowedOutcome, RequestPermissionResponse
import pytest

from box_agent.acp import _PermissionNegotiator
from box_agent.agent_session import AgentSession
from box_agent.cli_input import TerminalPermissionNegotiator
from box_agent.cli_permissions import CLIPermissionNegotiator
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.runtime import invoke_tool_with_permissions
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.tools.base import Tool
from box_agent.tools.engine.execution import invocation_tool_rules
from box_agent.tools.permissions import FILESYSTEM_READ, FILESYSTEM_WRITE


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(root))
    workspace, home, notes = root / "work", root / "state", root / "notes"
    local = workspace / ".box-agent" / "settings.local.json"
    local.parent.mkdir(parents=True)
    notes.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    return SimpleNamespace(
        workspace=workspace, home=home, notes=notes, local=local,
        approvals=home / "host-control" / "project-approvals.json",
    )


@asynccontextmanager
async def _session(project, *, profile="cli", headless=False):
    config = Config(
        llm=LLMConfig(api_key="fixture", model="fixture"),
        agent=AgentConfig(enable_memory=False, enable_memory_extraction=False),
        tools=ToolsConfig(enable_mcp=False, enable_skills=False, allow_full_access=False),
    )
    session = await AgentSession.open(
        config=config,
        options=SessionOptions(profile=profile, workspace_dir=project.workspace, non_interactive=headless),
        host=HostBindings(
            llm_client=SimpleNamespace(model="fixture"), system_prompt="Fixture",
            base_tools=[], workspace_tools_factory=lambda *args, **kwargs: None,
        ),
    )
    try:
        yield session
    finally:
        await session.aclose()


def _read_request(session, path):
    decision = session.permission_engine.check(FILESYSTEM_READ, {"path": str(path)})
    assert not decision.allowed and decision.permission_request is not None
    return decision.permission_request


def _terminal(session, choose):
    return TerminalPermissionNegotiator(
        SimpleNamespace(choose_permission=choose), session.grant_store, AsyncMock(),
    )


@pytest.mark.parametrize("standalone,headless", [(False, True), (True, False)])
async def test_dialog_persists_only_selected_directory_and_restart_skips_prompt(
    project, monkeypatch, standalone, headless,
):
    pending = project.notes.with_name("pending")
    pending.mkdir()
    raw = {"future": {"keep": True}, "permissions": {"deny": ["Bash"], "additionalDirectories": [str(pending)]}}
    project.local.write_text(json.dumps(raw), encoding="utf-8")
    sibling = {"path": str(project.notes / "second.md")}
    async with _session(project) as session:
        request = _read_request(session, project.notes / "first.md")
        choose = AsyncMock(return_value="session")
        if standalone:
            monkeypatch.setattr("box_agent.cli_permissions.run_permission_dialog", choose)
            dialog = CLIPermissionNegotiator(session.grant_store, input=object(), theme="plain")
        else:
            dialog = _terminal(session, choose)
        assert await dialog.negotiate(request) is True
        assert choose.await_args.args[1][1] == (
            "session", f"Yes, and always allow access to {project.notes} from this project",
        )
        assert session.permission_engine.check(FILESYSTEM_READ, sibling).allowed
        raw["permissions"]["additionalDirectories"].append(str(project.notes))
        assert json.loads(project.local.read_text(encoding="utf-8")) == raw
        records = json.loads(project.approvals.read_text(encoding="utf-8"))
        assert records["version"] == 1
        [entry] = records["entries"]
        assert entry["kind"] == "directory" and entry["scope"] == "local"
        assert entry["workspace"] == str(project.workspace)
        assert entry["source_path"] == str(project.local)
        assert entry["entry_id"] and len(entry["fingerprint"]) == 64

    async with _session(project, headless=headless) as restarted:
        assert restarted.permission_engine.check(FILESYSTEM_READ, sibling).allowed
        choose = AsyncMock(return_value="reject")
        dialog = _terminal(restarted, choose)
        assert await dialog.negotiate(request) is True
        choose.assert_not_awaited()
        assert await dialog.negotiate(_read_request(restarted, pending / "other.md")) is False
        choose.assert_awaited_once()

    entry["fingerprint"] = "0" * 64
    project.approvals.write_text(json.dumps(records), encoding="utf-8")
    async with _session(project) as mismatched:
        _read_request(mismatched, project.notes / "second.md")


@pytest.mark.parametrize("store", ["settings_store", "project_approvals"])
async def test_dialog_write_failure_does_not_report_success_or_publish(project, monkeypatch, store):
    def fail_write(*args, **kwargs):
        raise OSError("fixture write failed")

    async with _session(project) as session:
        target = project.notes / "note.md"
        request = _read_request(session, target)
        monkeypatch.setattr(f"box_agent.{store}._write_bytes", fail_write)
        with pytest.raises(OSError, match="fixture write failed"):
            await _terminal(session, AsyncMock(return_value="session")).negotiate(request)
        _read_request(session, target)
        assert not project.local.exists()
        assert not project.approvals.exists()


async def test_acp_approve_session_neither_persists_nor_loads_cli_grants(project):
    target = project.notes / "note.md"
    request = {"scope": "filesystem", "requested_scope": "user_home", "path": str(target), "operation": "read"}
    connection = AsyncMock()
    connection.request_permission.return_value = RequestPermissionResponse(
        outcome=AllowedOutcome(outcome="selected", optionId="approve_session"),
    )
    async with _session(project, profile="acp") as acp:
        dialog = _PermissionNegotiator(connection, "fixture", acp.grant_store)
        assert await dialog.negotiate(request) is True
        assert await dialog.negotiate(request) is True
        connection.request_permission.assert_awaited_once()
        assert acp.grant_store.has_filesystem_dir_grant(target)
    assert not project.local.exists()
    assert not project.approvals.exists()
    async with _session(project) as cli:
        assert await _terminal(cli, AsyncMock(return_value="session")).negotiate(_read_request(cli, target))
    async with _session(project, profile="acp") as acp:
        assert not acp.grant_store.has_filesystem_dir_grant(target)


async def test_approved_directory_does_not_override_protected_writes(project, monkeypatch):
    from box_agent.directory_permissions import save_directory_permission

    skills = project.home / "skills"
    skills.mkdir(parents=True)
    monkeypatch.setattr("box_agent.tools.safety.BUILTIN_SKILLS_ROOT", skills)
    async with _session(project) as cli:
        assert await save_directory_permission(cli.grant_store, project.home)
    async with _session(project) as restarted:
        for path, reason in (
            (project.home / "settings.json", "HOST_CONTROL_PROTECTED"),
            (project.home / "config" / "cli-settings.json", "HOST_CONTROL_PROTECTED"),
            (project.approvals, "HOST_CONTROL_PROTECTED"),
            (skills / "fixture" / "SKILL.md", "BUILTIN_SKILL_READ_ONLY"),
        ):
            assert restarted.grant_store.has_filesystem_dir_grant(path)
            decision = restarted.permission_engine.check(FILESYSTEM_WRITE, {"path": str(path)})
            assert not decision.allowed and decision.permission_request is None
            assert reason in decision.reason


@pytest.mark.parametrize("rule", ["ask", "deny"])
async def test_directory_does_not_override_tool_rules(project, rule):
    class ReadFixture(Tool):
        name = "read_file"
        description = "Fixture"
        parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

        async def execute(self, path):
            pytest.fail("The rule must stop this call before execution")

    target = project.notes / "file.md"
    project.local.write_text(json.dumps({"permissions": {rule: ["Read"]}}), encoding="utf-8")
    async with _session(project) as cli:
        assert await _terminal(cli, AsyncMock(return_value="session")).negotiate(_read_request(cli, target))
    async with _session(project) as restarted:
        assert restarted.permission_engine.check(FILESYSTEM_READ, {"path": str(target)}).allowed
        choose = AsyncMock(return_value="reject")
        token = invocation_tool_rules.set(restarted.permission_rules.invocation_rules())
        try:
            result, _ = await invoke_tool_with_permissions(
                ReadFixture(), {"path": str(target)}, permission_negotiator=_terminal(restarted, choose),
            )
        finally:
            invocation_tool_rules.reset(token)
        assert not result.success
        if rule == "ask":
            choose.assert_awaited_once()
            assert choose.await_args.args[0]["scope"] == "tool_rule"
        else:
            choose.assert_not_awaited()
            assert "denied" in result.error
