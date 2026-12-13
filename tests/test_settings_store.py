from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from box_agent.settings_store import (
    SettingsConflictError,
    legacy_settings_path,
    read_settings_layers,
    settings_path,
    update_settings,
)


def test_layers_expose_sources_and_unknown_json_without_creating_files(tmp_path):
    workspace, home = tmp_path / "workspace", tmp_path / "home"
    layers = read_settings_layers(workspace, home=home)
    assert [layer.scope for layer in layers] == ["legacy_user", "user", "project", "local"]
    assert all(layer.values == {} for layer in layers)
    assert not workspace.exists() and not home.exists()
    for index, layer in enumerate(layers):
        layer.path.parent.mkdir(parents=True, exist_ok=True)
        layer.path.write_text(json.dumps({"future_namespace": {"level": index}}), encoding="utf-8")
    loaded = read_settings_layers(workspace, home=home)
    assert [layer.values for layer in loaded] == [{"future_namespace": {"level": index}} for index in range(4)]
    assert loaded[0].path == home / "config" / "cli-settings.json"
    assert loaded[1].path == home / "settings.json"
    assert loaded[2].path == workspace / ".box-agent" / "settings.json"
    assert loaded[3].path == workspace / ".box-agent" / "settings.local.json"


@pytest.mark.parametrize("content", ["[]", "false", '"text"', "null", "{broken"])
def test_invalid_json_documents_fail_before_update(tmp_path, content):
    path = settings_path(tmp_path, home=tmp_path)
    path.write_text(content)
    with pytest.raises(ValueError):
        update_settings(lambda current: {**current, "future": True}, workspace=tmp_path, home=tmp_path)
    assert path.read_text() == content


def test_first_user_write_retains_legacy_unknown_fields_and_rollback_is_exact(tmp_path):
    legacy = legacy_settings_path(home=tmp_path)
    legacy.parent.mkdir()
    original = b'{ "theme": "dark", "future": {"list": [false, null]} }\n'
    legacy.write_bytes(original)
    written = update_settings(lambda current: {**current, "theme": "plain"}, workspace=tmp_path, home=tmp_path)
    assert json.loads(written.path.read_text()) == {"theme": "plain", "future": {"list": [False, None]}}
    assert legacy.read_bytes() == original
    written.rollback()
    assert not written.path.exists()
    assert legacy.read_bytes() == original


def test_concurrent_field_updates_are_serialized(tmp_path):
    start = Barrier(8)

    def save(index):
        start.wait(timeout=5)

        def change(current):
            time.sleep(0.01)
            return {**current, str(index): index}

        return update_settings(change, workspace=tmp_path, home=tmp_path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        writes = list(pool.map(save, range(8)))
    assert json.loads(writes[-1].path.read_text()) == {str(index): index for index in range(8)}


def test_process_writers_preserve_each_others_fields(tmp_path):
    script = """
import sys, time
from pathlib import Path
from box_agent.settings_store import update_settings
home, marker, key = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
def change(current):
    marker.write_text('locked')
    time.sleep(0.4)
    return {**current, key: True}
update_settings(change, workspace=home, home=home)
"""
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root)}
    first_marker, second_marker = tmp_path / "first", tmp_path / "second"
    first = subprocess.Popen([sys.executable, "-c", script, str(tmp_path), str(first_marker), "first"],
                             cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    second = None
    try:
        deadline = time.monotonic() + 10
        while not first_marker.exists() and first.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert first_marker.exists(), first.communicate(timeout=10)
        second = subprocess.Popen([sys.executable, "-c", script, str(tmp_path), str(second_marker), "second"],
                                  cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert first.communicate(timeout=15)[1] == ""
        assert second.communicate(timeout=15)[1] == ""
        assert first.returncode == second.returncode == 0
        assert json.loads(settings_path(tmp_path, home=tmp_path).read_text()) == {"first": True, "second": True}
    finally:
        for child in (first, second):
            if child is not None and child.poll() is None:
                child.kill()
                child.communicate(timeout=5)


@pytest.mark.parametrize("same_values", [False, True])
def test_rollback_never_overwrites_a_newer_atomic_write(tmp_path, same_values):
    initial = update_settings(lambda current: {"future": 1}, workspace=tmp_path, home=tmp_path)
    later = update_settings(lambda current: {**current, "future": 1 if same_values else 2},
                            workspace=tmp_path, home=tmp_path)
    contents = later.path.read_bytes()
    with pytest.raises(SettingsConflictError, match="newer contents kept"):
        initial.rollback()
    assert later.path.read_bytes() == contents


def test_atomic_replace_failure_preserves_original_and_removes_temporary_file(tmp_path, monkeypatch):
    import box_agent.settings_store as store

    path = settings_path(tmp_path, home=tmp_path)
    original = b'{ "future": true }\n'
    path.write_bytes(original)

    def reject_replace(*args):
        raise PermissionError("fixture replace denied")

    monkeypatch.setattr(store.os, "replace", reject_replace)
    with pytest.raises(PermissionError, match="fixture replace denied"):
        update_settings(lambda current: {**current, "other": True}, workspace=tmp_path, home=tmp_path)
    assert path.read_bytes() == original
    assert list(tmp_path.glob(".settings.json.*")) == []


def test_external_replacement_after_commit_is_not_claimed_by_the_write_receipt(tmp_path, monkeypatch):
    import box_agent.settings_store as store

    original_write = store._write_bytes
    external = b'{"future":"external editor"}\n'

    def concurrent_editor(path, contents):
        identity = original_write(path, contents)
        original_write(path, external)
        return identity

    monkeypatch.setattr(store, "_write_bytes", concurrent_editor)
    written = update_settings(lambda current: {"future": "our write"}, workspace=tmp_path, home=tmp_path)
    with pytest.raises(SettingsConflictError, match="newer contents kept"):
        written.rollback()
    assert written.path.read_bytes() == external


def test_atomic_update_replaces_a_symlink_without_modifying_its_target(tmp_path):
    target = tmp_path / "external.json"
    original = b'{"future":"external"}\n'
    target.write_bytes(original)
    path = settings_path(tmp_path, home=tmp_path)
    try:
        path.symlink_to(target)
    except OSError as error:
        pytest.skip(f"Symlink creation unavailable: {error}")
    written = update_settings(lambda current: {**current, "theme": "plain"}, workspace=tmp_path, home=tmp_path)
    assert written.path == path and not path.is_symlink()
    assert target.read_bytes() == original
    assert json.loads(path.read_text()) == {"future": "external", "theme": "plain"}
    written.rollback()
    assert path.read_bytes() == target.read_bytes() == original


def test_settings_lock_wait_is_bounded(tmp_path, monkeypatch):
    import box_agent.settings_store as store

    times = iter([0, 11])
    monkeypatch.setattr(store.time, "monotonic", lambda: next(times))

    def busy(path):
        raise store.SessionLogInUseError("busy")

    monkeypatch.setattr(store, "_acquire_writer_lock", busy)
    with pytest.raises(SettingsConflictError, match="being updated"):
        update_settings(lambda current: current, workspace=tmp_path, home=tmp_path)
    assert not settings_path(tmp_path, home=tmp_path).exists()


def test_regular_settings_keep_unknown_values_above_instruction_source_limit(tmp_path):
    from box_agent.settings_store import read_settings_file

    path = settings_path(tmp_path, home=tmp_path)
    value = {"future": "x" * (64 * 1024 + 1)}
    path.write_text(json.dumps(value), encoding="utf-8")
    assert read_settings_file(path) == value


def test_missing_during_snapshot_verification_is_not_empty_configuration(tmp_path, monkeypatch):
    import box_agent.settings_store as store

    path = settings_path(tmp_path, home=tmp_path)
    path.write_text('{"future": true}', encoding="utf-8")
    actual_stat = Path.stat

    def disappeared(candidate, *args, **kwargs):
        if candidate == path:
            raise FileNotFoundError("removed after the descriptor was opened")
        return actual_stat(candidate, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", disappeared)
    with pytest.raises(OSError, match="changed while being read") as caught:
        store.read_settings_file(path)
    assert isinstance(caught.value.__cause__, FileNotFoundError)


def test_rollback_checks_later_identity_before_reading_its_contents(tmp_path, monkeypatch):
    import box_agent.settings_store as store

    written = update_settings(lambda current: {"future": "ours"}, workspace=tmp_path, home=tmp_path)
    contents = written.path.read_bytes()
    replacement = tmp_path / "replacement.json"
    replacement.write_bytes(contents)
    os.replace(replacement, written.path)

    def unexpected_read(path, mode="rb"):
        raise AssertionError("Later writer was opened before the identity conflict")

    monkeypatch.setattr(store, "open_regular_file", unexpected_read)
    with pytest.raises(SettingsConflictError, match="newer contents kept"):
        written.rollback()
    assert written.path.read_bytes() == contents


@pytest.mark.parametrize("replaced", [False, True])
def test_rollback_open_error_is_conflict_only_with_changed_target(tmp_path, monkeypatch, replaced):
    import box_agent.settings_store as store

    written = update_settings(lambda current: {"future": "ours"}, workspace=tmp_path, home=tmp_path)
    original_error = PermissionError("fixture open denied")

    def denied_open(path, mode="rb"):
        if replaced:
            path.unlink()
            path.mkdir()
            (path / "keep.txt").write_bytes(b"later writer")
        raise original_error

    monkeypatch.setattr(store, "open_regular_file", denied_open)
    expected = SettingsConflictError if replaced else PermissionError
    with pytest.raises(expected) as caught:
        written.rollback()
    if replaced:
        assert caught.value.__cause__ is original_error
        assert (written.path / "keep.txt").read_bytes() == b"later writer"
    else:
        assert caught.value is original_error
        assert json.loads(written.path.read_text()) == {"future": "ours"}


def test_rollback_descriptor_identity_is_rechecked_before_reading(tmp_path, monkeypatch):
    import box_agent.settings_store as store

    written = update_settings(lambda current: {"future": "ours"}, workspace=tmp_path, home=tmp_path)
    later = b'{"future":"external writer"}\n'
    actual_open = store.open_regular_file

    class NoRead:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, *args):
            raise AssertionError("New descriptor was read before checking its identity")

    def changed_between_check_and_open(path, mode="rb"):
        replacement = tmp_path / "replacement.json"
        replacement.write_bytes(later)
        os.replace(replacement, path)
        return NoRead(actual_open(path, mode))

    monkeypatch.setattr(store, "open_regular_file", changed_between_check_and_open)
    with pytest.raises(SettingsConflictError, match="newer contents kept"):
        written.rollback()
    assert written.path.read_bytes() == later
