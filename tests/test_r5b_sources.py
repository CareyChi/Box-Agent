from __future__ import annotations

import re
from pathlib import Path

import pytest

from box_agent.project_instructions import ProjectInstructionError, ProjectInstructionRuntime


async def test_ancestor_case_variant_reuses_fixed_source_and_detects_cycles(tmp_path):
    workspace = tmp_path / "parent" / "workspace"
    workspace.mkdir(parents=True)
    agents = workspace.parent / "AGENTS.md"
    claude = workspace.parent / "CLAUDE.md"
    alias = workspace.parent / "cLaUdE.MD"
    agents.write_text("@cLaUdE.MD\nParent rule", encoding="utf-8")
    claude.write_text("Shared rule", encoding="utf-8")
    if not alias.exists():
        # 在区分大小写的卷上用硬链接模拟两种拼写指向同一文件。
        alias.hardlink_to(claude)

    runtime = ProjectInstructionRuntime(workspace, home=tmp_path / "user")
    snapshot = await runtime.snapshot_for_request()
    assert snapshot.prompt.count("Shared rule") == 1
    sources = [source for source in snapshot.sources if source.path.parent == workspace.parent]
    assert [source.path.name for source in sources] == ["AGENTS.md", "CLAUDE.md"]
    assert all(not source.editable for source in sources)
    assert any(edge.source_id == sources[0].id and edge.target_id == sources[1].id for edge in snapshot.imports)

    claude.write_text("@AGENTS.md", encoding="utf-8")
    with pytest.raises(ProjectInstructionError) as caught:
        await runtime.snapshot_for_request()
    assert caught.value.code == "PROJECT_INSTRUCTION_CYCLE"


async def test_ancestor_does_not_authorize_a_distinct_case_variant_or_another_sibling(tmp_path):
    workspace = tmp_path / "parent" / "workspace"
    workspace.mkdir(parents=True)
    (workspace.parent / "CLAUDE.md").write_text("Approved rule", encoding="utf-8")
    other = workspace.parent / "claude.md"
    if other.exists():
        other = workspace.parent / "claude.md.bak"
    other.write_text("Private rule", encoding="utf-8")
    (workspace.parent / "AGENTS.md").write_text(f"@{other.name}", encoding="utf-8")
    runtime = ProjectInstructionRuntime(workspace, home=tmp_path / "user")
    with pytest.raises(ProjectInstructionError) as caught:
        await runtime.snapshot_for_request()
    assert caught.value.code == "PROJECT_INSTRUCTION_OUTSIDE_ROOT"
    assert not any(source.content == "Private rule" for source in runtime.snapshot.sources)


def test_mac_cua_patch_index_matches_numbered_patches():
    directory = Path(__file__).resolve().parents[1] / "scripts" / "mac_cua_patches"
    readme = (directory / "README.md").read_text(encoding="utf-8")
    entries = re.findall(r"^- (\d{4}): \S", readme, re.MULTILINE)
    assert entries == sorted(path.name.split("-", 1)[0] for path in directory.glob("*.patch"))
