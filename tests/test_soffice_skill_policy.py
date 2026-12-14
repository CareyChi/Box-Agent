"""不依赖本机 LibreOffice 或 POSIX 子进程的输出权限回归。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from box_agent.tools.bash_tool import BashTool
from box_agent.tools.permissions import CapabilityPolicy, PermissionEngine


@pytest.mark.asyncio
@pytest.mark.parametrize("output", ["exports", "managed"])
async def test_soffice_output_with_string_skill_root(tmp_path, monkeypatch, output):
    skills = tmp_path / "managed"
    skills.mkdir()
    (tmp_path / "exports").mkdir()
    policy = CapabilityPolicy(session_workspace_root=str(tmp_path)).model_copy(
        update={"builtin_skills_dir": str(skills)},
    )
    tool = BashTool(
        workspace_dir=str(tmp_path), permission_engine=PermissionEngine(policy, tmp_path),
        allow_full_access=False, non_interactive=True,
    )
    tool.is_windows = False
    process = SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"converted", b"")))
    launch = AsyncMock(return_value=process)
    monkeypatch.setattr(tool, "_create_subprocess", launch)

    result = await tool.execute(command=f"soffice --headless --convert-to pptx --outdir {output} deck.ppt")

    assert result.permission_request is None
    if output == "managed":
        assert not result.success
        assert "BUILTIN_SKILL_READ_ONLY" in result.error
        launch.assert_not_awaited()
    else:
        assert result.success, result.error
        assert result.stdout == "converted"
        launch.assert_awaited_once()
