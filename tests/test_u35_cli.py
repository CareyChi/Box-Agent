"""目录授权跟随终端工作区，而不是额外目录参数或会话日志。"""

from contextlib import aclosing, asynccontextmanager, closing

import pytest

from box_agent.agent_profiles import set_permission_mode
from box_agent.agent_session import AgentSession
from box_agent.cli import _clear_cli_history
from box_agent.cli_commands import SessionSwitch
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.directory_permissions import save_directory_permission
from box_agent.session_context import HostBindings, SessionOptions
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.settings_store import update_settings
from box_agent.terminal_directories import add_session_directories, session_directories
from tests.test_project_services import TextModel


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    work = tmp_path / "work"
    work.mkdir()
    return work


def _note(root, name):
    path = root / name / "note.txt"
    path.parent.mkdir()
    path.write_text(name, encoding="utf-8")
    return path


@asynccontextmanager
async def _session(work, session_id, *, snapshot=None, **options):
    opened = SessionLog.open_or_create(work.parent / "sessions", session_id=session_id, cwd=work)
    with closing(opened.log):
        session = await AgentSession.open(
            config=Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(enable_memory=False),
                          tools=ToolsConfig(enable_mcp=False, enable_skills=False, enable_bash=False)),
            options=SessionOptions(workspace_dir=work, resume_session_log=opened.resumed,
                                   state={"project_service_snapshot": snapshot}, **options),
            host=HostBindings(llm_client=TextModel(), base_tools=[], system_prompt="Fixture.",
                              session_log=opened.log, output=lambda _: None),
            session_id=session_id,
        )
        async with aclosing(session):
            yield session


async def _check_read(reader, note, *, allowed):
    result = await reader.execute(path=str(note))
    if allowed:
        assert result.success and note.parent.name in result.content
    else:
        assert not result.success and result.permission_request["scope"] == "filesystem"


async def test_cli_clear_refreshes_directory_grants_for_parent_and_child_only(tmp_path, workspace):
    old = _note(tmp_path, "previous")
    new = _note(tmp_path, "latest")
    option = _note(tmp_path, "option")
    added = _note(tmp_path, "added")
    async with _session(workspace, "active", profile="cli", non_interactive=False,
                        extra_allowed_directories=(str(option.parent),)) as session:
        assert await save_directory_permission(session.grant_store, old.parent)
        await add_session_directories(session, [str(added.parent)])
        await session.add_user_input("discard this message")
        async with _session(workspace, "peer", profile="cli") as peer:
            assert await save_directory_permission(peer.grant_store, new.parent)
        update_settings(lambda raw: {"permissions": {"additionalDirectories": [str(new.parent)]}},
                        scope="local", workspace=workspace)
        reader = session.agent.tools["read_file"]
        child = session.agent.tools["sub_agent"]._resolve_child_tools()["read_file"]
        await _check_read(child, old, allowed=True)
        await _check_read(reader, new, allowed=False)
        assert await _clear_cli_history(session) > 0
        await _check_read(reader, old, allowed=False)
        await _check_read(child, new, allowed=True)
        for note in (option, added):
            await _check_read(reader, note, allowed=True)
        expected = (str(option.parent.resolve()), str(added.parent.resolve()))
        assert session_directories(session) == expected
        assert SessionService.metadata(session.agent.session_log)["extra_allowed_directories"] == list(expected)


async def test_same_id_reconfigure_freezes_grants_but_resume_rereads_disk(tmp_path, workspace):
    note = _note(tmp_path, "external")
    async with _session(workspace, "original", profile="cli") as session:
        assert await save_directory_permission(session.grant_store, note.parent)
        switch = SessionSwitch("original", previous_session=session)
    update_settings(lambda raw: {"permissions": {"additionalDirectories": []}}, scope="local", workspace=workspace)
    async with _session(workspace, switch.session_id, profile="cli", snapshot=switch.project_services) as reopened:
        await _check_read(reopened.agent.tools["read_file"], note, allowed=True)
    async with _session(workspace, "original", profile="cli") as resumed:
        await _check_read(resumed.agent.tools["read_file"], note, allowed=False)


async def test_headless_cli_switches_workspace_and_sdk_does_not_load_grants(tmp_path, workspace):
    other = tmp_path / "second"
    other.mkdir()
    first = _note(tmp_path, "first-note")
    second = _note(tmp_path, "second-note")
    async with _session(other, "setup", profile="cli") as session:
        assert await save_directory_permission(session.grant_store, second.parent)
    async with _session(workspace, "first", profile="cli") as session:
        assert await save_directory_permission(session.grant_store, first.parent)
        switch = SessionSwitch("second", workspace=other, previous_session=session)
    async with _session(switch.workspace, switch.session_id, profile="cli", allow_full_access=True,
                        snapshot=switch.project_services) as session:
        await set_permission_mode(session, "default")
        reader = session.agent.tools["read_file"]
        await _check_read(reader, first, allowed=False)
        await _check_read(reader, second, allowed=True)
    async with _session(other, "python") as sdk:
        await _check_read(sdk.agent.tools["read_file"], second, allowed=False)
