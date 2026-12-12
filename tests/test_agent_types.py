"""Agent type snapshots preserve declaration intent across Registry formats."""

from dataclasses import FrozenInstanceError
import json

import pytest

from box_agent.agent_profiles import AgentRegistry
from box_agent.agent_types import AgentTypeDefinition


def write_definition(root, name, value):
    directory = root / "agents"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.json"
    path.write_text(json.dumps({"name": name, **value}), encoding="utf-8")
    return path


def test_type_snapshot_preserves_extends_override_and_frozen_revision(tmp_path):
    home = tmp_path / "home"
    base = write_definition(home, "base", {"tools": ["read"], "skills": ["review"],
                                          "execution_profile": "fast", "instructions": "Base method."})
    write_definition(home, "worker", {"instructions": "User fallback."})
    directory = tmp_path / ".box-agent" / "agents"
    directory.mkdir(parents=True)
    child = directory / "worker.md"
    child.write_text("---\nname: worker\nextends: base\nskills: []\nmodel: null\n---\nProject method.\n")
    registry = AgentRegistry(tmp_path, home=home)
    snapshot = registry.resolve_type("worker")

    assert snapshot.instructions == "Base method.\n\nProject method."
    assert snapshot.tools == ("read",) and snapshot.skills == ()
    assert snapshot.model is None and snapshot.execution_profile == "fast"
    assert {"tools", "skills", "model", "instructions", "execution_profile"} <= set(snapshot.declared_fields)
    assert snapshot.extends_chain == ("base", "worker")
    assert snapshot.sources == (("base", "user", str(base.resolve())),
                                ("worker", "project", str(child.resolve())))
    assert len(snapshot.revision) == 64
    assert AgentTypeDefinition.from_dict(json.loads(json.dumps(snapshot.to_dict()))) == snapshot
    with pytest.raises(FrozenInstanceError):
        snapshot.model = "another"
    child.write_text(child.read_text() + "Changed later.\n")
    assert registry.resolve_type("worker").revision != snapshot.revision
    assert "Changed later." not in snapshot.instructions


def test_type_omission_null_and_empty_remain_distinct(tmp_path):
    home = tmp_path / "home"
    write_definition(home, "omitted", {})
    write_definition(home, "nullable", {"tools": None, "skills": None, "permission_mode": None,
                                      "model": None, "auto_compact": None, "compact_threshold": None})
    write_definition(home, "empty", {"tools": [], "skills": [], "execution_profile": "standard"})
    registry = AgentRegistry(tmp_path, home=home)
    omitted, nullable, empty = (registry.resolve_type(name) for name in ("omitted", "nullable", "empty"))
    assert omitted.execution_profile is None and "execution_profile" not in omitted.declared_fields
    assert nullable.tools is None and nullable.skills is None
    assert {"tools", "skills", "permission_mode", "auto_compact", "compact_threshold"} <= set(nullable.declared_fields)
    assert empty.tools == () and empty.skills == () and empty.execution_profile == "standard"
    assert registry.resolve_type("original").execution_profile is None
    alias = registry.resolve_type("claudecode")
    assert alias.name == "clawcode" and alias.extends_chain == ("clawcode",)


@pytest.mark.parametrize("value", [
    {"execution_profile": None}, {"tools": "read"}, {"skills": [2]},
    {"auto_compact": "false"}, {"compact_threshold": 0}, {"effort": []},
])
def test_type_reuses_registry_validation(tmp_path, value):
    home = tmp_path / "home"
    write_definition(home, "invalid", value)
    with pytest.raises(ValueError):
        AgentRegistry(tmp_path, home=home).resolve_type("invalid")


def test_type_keeps_cycle_and_project_permission_restrictions(tmp_path):
    home = tmp_path / "home"
    write_definition(home, "a", {"extends": "b"})
    write_definition(home, "b", {"extends": "a"})
    registry = AgentRegistry(tmp_path, home=home)
    with pytest.raises(ValueError, match="a -> b -> a"):
        registry.resolve_type("a")
    write_definition(home, "privileged", {"permission_mode": "full"})
    write_definition(tmp_path / ".box-agent", "child", {"extends": "privileged"})
    with pytest.raises(ValueError, match="Project agents"):
        registry.resolve_type("child")
