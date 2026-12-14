"""R5 返修：Agent 删除必须保留有效的继承链和默认值；信任读取与写入互斥。"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from box_agent import cli_trust, settings_store
from box_agent.agent_profiles import AgentProfile, AgentRegistry
from box_agent.session_log import SessionLogInUseError
from box_agent.settings_store import legacy_settings_path, settings_path, write_json


def test_delete_project_parent_checks_import_behind_project_override(tmp_path):
    registry = AgentRegistry(tmp_path / "work", home=tmp_path / "home")
    parent = registry.save(AgentProfile("P", instructions="parent"), "project")
    override = registry.save(AgentProfile("C"), "project")
    imported = tmp_path / "import.json"
    write_json(imported, {"name": "C", "extends": "P"})
    registry.import_file(imported)
    registry.save(AgentProfile("leaf", extends="C"))
    before = registry.list()

    with pytest.raises(ValueError) as error:
        registry.delete("P")
    assert "C" in str(error.value) and "leaf" in str(error.value)
    assert parent.exists() and override.exists() and registry.list() == before
    registry.delete("leaf")
    registry.delete("C")
    assert registry.get("C").instructions == "parent"
    registry.delete("C")
    registry.delete("P")
    assert not parent.exists()


def test_delete_rejects_exposing_an_invalid_fallback(tmp_path):
    registry = AgentRegistry(tmp_path / "work", home=tmp_path / "home")
    override = registry.save(AgentProfile("C"), "project")
    write_json(registry.home / "agents" / "hidden.json", {"name": "C", "extends": "missing"})
    before = registry.list()
    with pytest.raises(ValueError, match="missing"):
        registry.delete("C")
    assert override.exists() and registry.list() == before


def test_delete_agent_unlinks_definition_and_not_its_target(tmp_path, monkeypatch):
    registry = AgentRegistry(tmp_path / "work", home=tmp_path / "home")
    target = tmp_path / "original.json"
    write_json(target, {"name": "linked", "instructions": "untouched"})
    before = target.read_bytes()
    link = registry.home / "agents" / "different-name.json"
    link.parent.mkdir(parents=True)
    try:
        link.symlink_to(target)
    except OSError as error:
        if getattr(error, "winerror", None) != 1314:
            raise
        # 未启用 Windows 开发者模式时，仍检验目录项与解析目标不同的情形。
        link.hardlink_to(target)
        resolve = Path.resolve
        monkeypatch.setattr(Path, "resolve", lambda path, *args, **kwargs:
                            target if path == link else resolve(path, *args, **kwargs))
    assert link.resolve() == target.resolve()
    assert registry.resolve_type("linked").sources == (("linked", "user", str(target.resolve())),)
    registry.delete("linked")
    assert not link.is_symlink() and not link.exists()
    assert target.read_bytes() == before


@pytest.mark.parametrize("scope", ["legacy_user", "user", "project", "local"])
def test_delete_rejects_saved_default_even_when_not_active(tmp_path, scope):
    registry = AgentRegistry(tmp_path / "work", home=tmp_path / "home")
    definition = registry.save(AgentProfile("saved"))
    path = (legacy_settings_path(home=registry.home) if scope == "legacy_user" else
            settings_path(registry.workspace, scope=scope, home=registry.home))
    write_json(path, {"agent": "saved"})
    before = path.read_bytes()
    with pytest.raises(ValueError, match="default"):
        registry.delete("saved", active_name="original")
    assert definition.exists() and path.read_bytes() == before
    write_json(path, {"agent": "original"})
    registry.delete("saved", active_name="original")
    assert not definition.exists()


@pytest.mark.parametrize("first_write", [False, True])
def test_trust_reader_waits_for_locked_write_before_checking_workspace(tmp_path, monkeypatch, first_write):
    home, workspace = tmp_path / "home", tmp_path / "work"
    (workspace / ".git").mkdir(parents=True)
    if not first_write:
        cli_trust.record_trust(home, workspace)
    path = cli_trust.trusted_folders_path(home)
    acquire = settings_store._acquire_writer_lock
    observed = Event()

    def observe(lock_path):
        try:
            return acquire(lock_path)
        except SessionLogInUseError:
            observed.set()
            raise

    with ThreadPoolExecutor(max_workers=1) as pool:
        with settings_store._settings_lock(path):
            monkeypatch.setattr(settings_store, "_acquire_writer_lock", observe)
            reader = pool.submit(cli_trust.is_trusted, home, workspace)
            reader.add_done_callback(lambda _: observed.set())
            assert observed.wait(5) and not reader.done()
            write_json(path, {"version": 1, "folders": [str(workspace.resolve())] if first_write else []})
        assert reader.result(timeout=5) is first_write
