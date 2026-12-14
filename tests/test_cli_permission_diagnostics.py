"""权限拒绝仍交给调用方，内部判定明细不进入交互终端。"""

import asyncio
import logging
import os

import pytest

from box_agent import cli
from box_agent.tools.bash_tool import BashTool
from box_agent.tools.permissions import (
    FILESYSTEM_READ,
    FILESYSTEM_WRITE,
    CapabilityPolicy,
    PermissionEngine,
    bind_invocation_permission_grants,
    permission_request_grant,
)


@pytest.fixture
def permission_session(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    monkeypatch.setenv("BOX_AGENT_HOME", str(profile))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "fixture-home"
    home.mkdir()
    engine = PermissionEngine(CapabilityPolicy(session_workspace_root=str(workspace)), workspace)
    engine._home_dir = home.resolve()
    diagnostic = profile / "log" / f"permissions_{os.getpid()}.log"
    return workspace, home, engine, diagnostic


@pytest.mark.asyncio
async def test_denied_bash_write_logs_privately_and_still_requires_write(
    permission_session, monkeypatch, capsys, caplog,
):
    workspace, home, engine, diagnostic = permission_session
    tool = BashTool(workspace_dir=str(workspace), permission_engine=engine, runtime_env={"HOME": str(home), "USERPROFILE": str(home)})
    target = home / "out.txt"
    read = engine.check(FILESYSTEM_READ, {"path": str(target)}, "bash")
    grant = permission_request_grant(read.permission_request)
    assert grant is not None and grant.operation == "read"
    caplog.clear()
    capsys.readouterr()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", lambda *args, **kwargs: pytest.fail("不应启动命令"))
    with cli._permission_file_logging(), bind_invocation_permission_grants((grant,)):
        result = await tool.execute(command="echo https://user:fixture-secret@example.com > ~/out.txt")
        logging.getLogger("box_agent.tools.bash_tool").warning("ordinary warning")
    assert not result.success and not target.exists()
    assert result.permission_request["operation"] == "write"
    assert result.permission_request["path"] == str(target)
    assert result.permission_request["requested_scope"] == "user_home"
    assert "Access denied: write" in result.error
    captured = capsys.readouterr()
    visible = captured.out + captured.err + caplog.text
    assert "ordinary warning" in visible
    assert "permission/denied" not in visible and "bash/perm/" not in visible
    saved = diagnostic.read_text(encoding="utf-8")
    assert "permission/denied" in saved and "op=write" in saved
    assert "bash/perm/denied" in saved and "cap=filesystem.write" in saved
    assert "fixture-secret" not in saved and "ordinary warning" not in saved


@pytest.mark.asyncio
@pytest.mark.parametrize(("task", "stream_input"), [(None, False), ("fixture", False), (None, True)])
async def test_cli_only_routes_permission_diagnostics_during_interaction(
    permission_session, tmp_path, monkeypatch, caplog, task, stream_input,
):
    workspace, home, engine, diagnostic = permission_session
    config = tmp_path / "profile" / "config" / "config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text("api_key: test\n", encoding="utf-8")

    def deny():
        decision = engine.check(FILESYSTEM_WRITE, {"path": str(home / "out.txt")}, "bash")
        assert not decision.allowed and decision.permission_request["operation"] == "write"

    def stop_before_connection(**kwargs):
        deny()
        raise RuntimeError("模拟终止")

    monkeypatch.setattr(cli, "build_llm_client", stop_before_connection)
    with pytest.raises(RuntimeError, match="模拟终止"):
        await cli.run_agent(workspace, task=task, stream_input=stream_input, config_file=config, verify_api=False)
    if task is None and not stream_input:
        assert "permission/denied" not in caplog.text
        assert "permission/denied" in diagnostic.read_text(encoding="utf-8")
    else:
        assert "permission/denied" in caplog.text
        assert not diagnostic.exists()
    caplog.clear()
    deny()
    assert "permission/denied" in caplog.text
