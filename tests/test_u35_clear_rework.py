"""终端清除历史与刷新项目目录授权只在重置成功后一起生效。"""

from unittest.mock import Mock

import pytest

from box_agent.cli import _clear_cli_history
from box_agent.directory_permissions import directory_entries, save_directory_permission
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.settings_store import update_settings
from tests.test_u35_cli import _session


@pytest.fixture
async def pending_revocation(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path / "state"))
    workspace, extra = tmp_path / "work", tmp_path / "extra"
    workspace.mkdir()
    extra.mkdir()
    async with _session(workspace, "active", profile="cli", non_interactive=False) as session:
        assert await save_directory_permission(session.grant_store, extra.resolve())
        await session.add_user_input("keep until reset")
        entry, = directory_entries(session)
        # 另一个宿主撤销批准；当前会话要等 /clear 成功才切换视图。
        peer = await ProjectApprovalStore.open(workspace)
        await peer.set_approved(entry.target(), False)
        assert not peer.is_approved(entry.target())
        yield session, entry


@pytest.mark.parametrize("stage", ["append", "flush"])
async def test_clear_keeps_conversation_and_grants_on_log_failure(pending_revocation, monkeypatch, stage):
    session, entry = pending_revocation
    before = tuple(session.agent.messages)
    assert before[-1].content == "keep until reset"

    def assert_unchanged():
        assert tuple(session.agent.messages) == before
        assert directory_entries(session) == (entry,)
        assert session.grant_store.has_filesystem_dir_grant(entry.directory)
        assert session.project_approvals.is_approved(entry.target())

    def fail(*args):
        assert_unchanged()
        raise OSError(f"failed {stage}")

    log = Mock(spec=["append", "flush"])
    getattr(log, stage).side_effect = fail
    with monkeypatch.context() as patch:
        patch.setattr(session.agent, "session_log", log)
        with pytest.raises(OSError, match=f"failed {stage}"):
            await _clear_cli_history(session)
    assert log.append.call_args.args[0] == "surface/reset"
    assert_unchanged()

    assert await _clear_cli_history(session) == len(before) - 1
    assert session.agent.messages[0] == before[0]
    assert before[-1] not in session.agent.messages
    assert not directory_entries(session)[0].approved
    assert not session.grant_store.has_filesystem_dir_grant(entry.directory)
    assert not session.project_approvals.is_approved(entry.target())


async def test_clear_invalid_directory_candidate_does_not_reset_history(pending_revocation, monkeypatch):
    session, entry = pending_revocation
    before = tuple(session.agent.messages)
    update_settings(lambda _: {"permissions": {"additionalDirectories": ["relative"]}},
                    workspace=session.project_approvals.workspace, scope="local")
    log = Mock(spec=["append", "flush"])
    with monkeypatch.context() as patch:
        patch.setattr(session.agent, "session_log", log)
        with pytest.raises(ValueError, match="additionalDirectories"):
            await _clear_cli_history(session)
    log.append.assert_not_called()
    assert tuple(session.agent.messages) == before
    assert directory_entries(session) == (entry,)
    assert session.grant_store.has_filesystem_dir_grant(entry.directory)
    assert session.project_approvals.is_approved(entry.target())
