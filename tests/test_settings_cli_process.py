from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_real_offline_settings_layers_and_scope_validation_without_credentials(tmp_path):
    root = Path(__file__).resolve().parents[1]
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    workspace.mkdir()
    legacy = home / "config" / "cli-settings.json"
    legacy.parent.mkdir(parents=True)
    original = b'{ "theme": "dark", "future": {"fixture": true} }\n'
    legacy.write_bytes(original)
    environment = {**os.environ, "BOX_AGENT_HOME": str(home), "PYTHONPATH": str(root),
                   "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}

    def run(*arguments):
        return subprocess.run([sys.executable, "-m", "box_agent.cli", "--workspace", str(workspace),
                               "settings", *arguments], cwd=root, env=environment, capture_output=True,
                              text=True, encoding="utf-8", timeout=20)

    result = run("get", "theme")
    assert result.returncode == 0 and json.loads(result.stdout) == "dark", result.stderr
    result = run("set", "theme", "plain")
    assert result.returncode == 0, result.stderr
    assert json.loads((home / "settings.json").read_text()) == {"theme": "plain", "future": {"fixture": True}}
    assert legacy.read_bytes() == original
    for scope, model in (("project", "project-model"), ("local", "local-model")):
        result = run("set", "model", model, f"--{scope}")
        assert result.returncode == 0, result.stderr
    result = run("show")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["model"] == "local-model"
    assert json.loads(result.stdout)["theme"] == "plain"
    local = workspace / ".box-agent" / "settings.local.json"
    before = local.read_bytes()
    for arguments, message in [
        (("set", "verbose", "true", "--local", "--project"), "mutually exclusive"),
        (("set", "permission_mode", "full", "--local"), "Full access"),
        (("set", "permission_mode", "full", "--project"), "Full access"),
        (("set", "future", "false", "--local"), "Unknown terminal settings"),
        (("show", "--local"), "settings:"),
    ]:
        rejected = run(*arguments)
        assert rejected.returncode == 2, rejected.stdout
        assert message in rejected.stderr + rejected.stdout
        assert local.read_bytes() == before
    cleared = run("set", "model", "null", "--local")
    assert cleared.returncode == 0, cleared.stderr
    assert json.loads(run("get", "model").stdout) == "project-model"


def test_offline_project_agent_cannot_enable_full_by_default(tmp_path):
    from box_agent.agent_profiles import AgentProfile, AgentRegistry

    root = Path(__file__).resolve().parents[1]
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    workspace.mkdir()
    AgentRegistry(workspace, home=home).save(AgentProfile("powerful", permission_mode="full"))
    environment = {**os.environ, "BOX_AGENT_HOME": str(home), "PYTHONPATH": str(root)}
    base = [sys.executable, "-m", "box_agent.cli", "--workspace", str(workspace), "settings"]
    for scope in ("project", "local"):
        result = subprocess.run([*base, "set", "agent", "powerful", f"--{scope}"], cwd=root,
                                env=environment, capture_output=True, text=True, encoding="utf-8", timeout=20)
        assert result.returncode == 2 and "Project Agent selection" in result.stderr
    local = workspace / ".box-agent" / "settings.local.json"
    local.parent.mkdir()
    local.write_text('{"agent":"powerful"}')
    result = subprocess.run([*base, "show"], cwd=root, env=environment, capture_output=True,
                            text=True, encoding="utf-8", timeout=20)
    assert result.returncode == 2 and "Project Agent selection" in result.stderr


@pytest.mark.parametrize("value", ["[]", "{}"], ids=["list", "object"])
def test_offline_agent_container_is_a_usage_error_without_writing(tmp_path, value):
    root = Path(__file__).resolve().parents[1]
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    workspace.mkdir()
    home.mkdir()
    path = home / "settings.json"
    before = b'{ "theme": "plain", "future": {"keep": true} }\n'
    path.write_bytes(before)
    environment = {**os.environ, "BOX_AGENT_HOME": str(home), "PYTHONPATH": str(root),
                   "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    result = subprocess.run(
        [sys.executable, "-m", "box_agent.cli", "--workspace", str(workspace),
         "settings", "set", "agent", value],
        cwd=root, env=environment, capture_output=True, text=True, encoding="utf-8", timeout=20,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert "agent must be a nonempty name" in result.stderr
    assert "Traceback" not in result.stderr + result.stdout
    assert path.read_bytes() == before
    assert not (home / "config.yaml").exists()
