import json
from types import SimpleNamespace

import pytest

from box_agent.agent_profiles import AgentProfile, AgentRegistry
from box_agent.permission_rules import PermissionRulesRuntime
from box_agent.project_approvals import ProjectApprovalStore
from box_agent.session_control import manage_session_rules
from box_agent.settings_store import SettingsConflictError, settings_path


async def make_session(tmp_path):
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    home.mkdir()
    workspace.mkdir()
    approvals = await ProjectApprovalStore.open(workspace, home=home)
    runtime = await PermissionRulesRuntime.load(workspace, approvals=approvals, home=home)
    session = SimpleNamespace(permission_rules=runtime, turn_active=False,
                              run_handle=SimpleNamespace(is_active=False))
    return session, workspace, home


@pytest.mark.parametrize("scope", ["local", "project", "user"])
@pytest.mark.parametrize("decision", ["allow", "ask", "deny"])
async def test_add_and_delete_by_scope(tmp_path, scope, decision):
    session, workspace, home = await make_session(tmp_path)
    snapshot = await manage_session_rules(session, "permissions", "add", rule_action=decision,
                                          rule_text="Bash(git status)", scope=scope)
    entry, = snapshot["entries"]
    assert (entry["scope"], entry["decision"], entry["rule"]) == (scope, decision, "Bash(git status)")
    assert entry["approved"] is (scope == "user")
    assert entry["active"] is (decision != "allow" or scope == "user")
    path = settings_path(workspace, scope=scope, home=home)
    assert json.loads(path.read_text(encoding="utf-8"))["permissions"][decision] == ["Bash(git status)"]
    if scope == "project" and decision == "allow":
        approved = await manage_session_rules(session, "permissions", "approve", entry_id=entry["id"],
                                              expected_fingerprint=entry["fingerprint"])
        assert approved["entries"][0]["active"]
    snapshot = await manage_session_rules(session, "permissions", "delete", entry_id=entry["id"],
                                          expected_fingerprint=entry["fingerprint"])
    assert snapshot["entries"] == []
    assert json.loads(path.read_text(encoding="utf-8"))["permissions"][decision] == []


async def test_invalid_duplicate_and_conflict_leave_files_unchanged(tmp_path):
    session, workspace, home = await make_session(tmp_path)
    entry, = (await manage_session_rules(session, "permissions", "add", rule_action="allow",
                                        rule_text="Read", scope="project"))["entries"]
    path = settings_path(workspace, scope="project", home=home)
    before = path.read_bytes()
    for rule in ("", "Read(", "Read Write", "Read()"):
        with pytest.raises(ValueError):
            await manage_session_rules(session, "permissions", "add", rule_action="allow",
                                       rule_text=rule, scope="project")
        assert path.read_bytes() == before
    with pytest.raises(ValueError, match="already exists"):
        await manage_session_rules(session, "permissions", "add", rule_action="allow",
                                   rule_text="Read", scope="project")
    with pytest.raises(SettingsConflictError, match="changed"):
        await manage_session_rules(session, "permissions", "delete", entry_id=entry["id"],
                                   expected_fingerprint="stale")
    assert path.read_bytes() == before
    path.write_text('{"permissions":{"allow":["Write"]}}', encoding="utf-8")
    external = path.read_bytes()
    with pytest.raises(SettingsConflictError, match="changed"):
        await manage_session_rules(session, "permissions", "delete", entry_id=entry["id"],
                                   expected_fingerprint=entry["fingerprint"])
    assert path.read_bytes() == external


async def test_active_session_rejects_rule_edits(tmp_path):
    session, workspace, home = await make_session(tmp_path)
    session.turn_active = True
    for action in ("add", "delete"):
        with pytest.raises(RuntimeError, match="active turn"):
            await manage_session_rules(session, "permissions", action, rule_action="allow",
                                       rule_text="Read", scope="local")
    assert not settings_path(workspace, scope="local", home=home).exists()


def test_delete_agents_by_scope_and_refuse_protected_names(tmp_path):
    registry = AgentRegistry(tmp_path / "workspace", home=tmp_path / "home")
    user = registry.save(AgentProfile("custom"), "user")
    project = registry.save(AgentProfile("custom"), "project")
    with pytest.raises(ValueError, match="current"):
        registry.delete("custom", active_name="custom")
    assert user.exists() and project.exists()
    registry.delete("custom", active_name="other")
    assert user.exists() and not project.exists()
    registry.delete("custom")
    assert not user.exists()
    with pytest.raises(ValueError, match="Unknown"):
        registry.delete("custom")
    with pytest.raises(ValueError, match="Built-in"):
        registry.delete("hybrid")
    with pytest.raises(ValueError, match="Built-in"):
        registry.delete("claudecode")


async def test_recreating_project_rule_requires_fresh_approval(tmp_path):
    session, _, _ = await make_session(tmp_path)
    async def add():
        snapshot = await manage_session_rules(session, "permissions", "add", rule_action="allow",
                                              rule_text="Read", scope="project")
        return snapshot["entries"][0]

    entry = await add()
    approved = await manage_session_rules(session, "permissions", "approve",
                                          entry_id=entry["id"], expected_fingerprint=entry["fingerprint"])
    assert approved["entries"][0]["active"]
    await manage_session_rules(session, "permissions", "delete",
                               entry_id=entry["id"], expected_fingerprint=entry["fingerprint"])
    recreated = await add()
    assert recreated["id"] == entry["id"] and recreated["fingerprint"] == entry["fingerprint"]
    assert not recreated["active"] and not recreated["approved"]
