"""Scoped instruction activation through the real authorized file consumers."""

import os
from email.message import EmailMessage
from pathlib import Path

import pytest

from box_agent.project_instructions import ProjectInstructionRuntime, bind_project_instructions, project_request_messages
from box_agent.schema import Message
from box_agent.tools.file.email_tool import ReadEmailTool
from box_agent.tools.file.jsonl_tool import JsonlQueryTool
from box_agent.tools.file.validate_table_tool import ValidateTableTool
from box_agent.tools.permissions import CapabilityPolicy, GrantStore, PermissionEngine
from box_agent.tools.ripgrep_tool import GlobTool, GrepTool, resolve_ripgrep_executable


CONSUMERS = ["jsonl", "email", "table", "grep-directory", "grep-file", "glob"]


def _source(directory: Path, consumer: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    if consumer == "jsonl":
        path = directory / "data.jsonl"
        path.write_text('{"value": 1}\n', encoding="utf-8")
    elif consumer == "email":
        path = directory / "data.eml"
        mail = EmailMessage()
        mail.set_content("consumer email body")
        path.write_bytes(mail.as_bytes())
    elif consumer == "table":
        path = directory / "data.csv"
        path.write_text("value\n1\n", encoding="utf-8")
    else:
        path = directory / "data.txt"
        path.write_text("consumer needle\n", encoding="utf-8")
    return path


def _consumer(consumer: str, workspace: Path, source: Path, **options):
    options = {"workspace_dir": str(workspace), "allow_full_access": False, **options}
    if consumer == "jsonl":
        return JsonlQueryTool(**options), {"path": str(source)}
    if consumer == "email":
        return ReadEmailTool(**options), {"path": str(source)}
    if consumer == "table":
        return ValidateTableTool(**options), {"path": str(source), "fields": {"value": {"type": "integer"}}}
    executable = resolve_ripgrep_executable()
    if executable is None:
        if os.environ.get("BOX_AGENT_TEST_REQUIRE_RG"):
            pytest.fail("ripgrep is required by BOX_AGENT_TEST_REQUIRE_RG")
        pytest.skip("ripgrep is not installed")
    if consumer == "glob":
        return GlobTool(executable=executable, **options), {"path": str(source.parent), "pattern": "*.txt"}
    path = source if consumer == "grep-file" else source.parent
    return GrepTool(executable=executable, **options), {"path": str(path), "pattern": "needle"}


@pytest.mark.parametrize("consumer", CONSUMERS)
@pytest.mark.parametrize("scope", ["workspace", "approved", "full", "prompt", "denied"])
async def test_real_consumers_activate_only_authorized_instruction_roots(tmp_path, consumer, scope):
    workspace, external = tmp_path / "project", tmp_path / "external"
    workspace.mkdir()
    root = workspace if scope == "workspace" else external
    source = _source(root / "nested", consumer)
    (source.parent / "AGENTS.md").write_text("consumer scoped policy", encoding="utf-8")
    allowed = (external,) if scope == "approved" else ()
    runtime = ProjectInstructionRuntime(workspace, home=tmp_path / "user", extra_allowed_directories=allowed)
    grants = GrantStore()
    if scope == "prompt":
        grants.add_filesystem_dir_grant(external, "prompt")
    permission = PermissionEngine(
        CapabilityPolicy(allowed_directories=tuple(str(path) for path in allowed)), workspace, grants,
    )
    options = {"allow_full_access": True} if scope == "full" else {"permission_engine": permission}
    tool, arguments = _consumer(consumer, workspace, source, **options)
    with bind_project_instructions(runtime):
        initial = await runtime.snapshot_for_request()
        roots = runtime.allowed_roots
        result = await tool.invoke(arguments)
        if scope == "denied":
            assert not result.success and result.error.startswith("Access denied:")
            assert runtime.snapshot is initial
        else:
            assert result.success, result.error
        delivered = await project_request_messages([Message(role="system", content="fixed")])
        assert ("consumer scoped policy" in delivered[0].content) is (scope in {"workspace", "approved"})
        assert runtime.allowed_roots == roots
        if scope in {"workspace", "approved"}:
            assert source.parent.resolve() in runtime.snapshot.active_directories
        else:
            assert runtime.snapshot.active_directories == ()


@pytest.mark.parametrize("consumer", CONSUMERS)
async def test_consumer_blocks_on_invalid_discovered_instructions(tmp_path, consumer):
    workspace = tmp_path / "project"
    source = _source(workspace / "nested", consumer)
    (source.parent / "AGENTS.md").write_text("@missing-policy.md\n", encoding="utf-8")
    runtime = ProjectInstructionRuntime(workspace, home=tmp_path / "user")
    tool, arguments = _consumer(consumer, workspace, source)
    with bind_project_instructions(runtime):
        await runtime.snapshot_for_request()
        result = await tool.invoke(arguments)
    assert not result.success and result.raw_output["code"] == "PROJECT_INSTRUCTION_MISSING"
    assert result.content == "" and runtime.snapshot.prompt == ""
