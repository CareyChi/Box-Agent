import json

import pytest

from box_agent.cli_settings import CLISettings, load_settings, save_settings, settings_path


def test_settings_precedence_and_explicit_false(tmp_path):
    workspace, home = tmp_path / "project", tmp_path / "home"
    save_settings({"agent": "hybrid", "permission_mode": "full", "verbose": True}, workspace=workspace, home=home)
    save_settings({"agent": "clawcode", "model": "project-model"}, workspace=workspace, home=home, scope="project")
    settings = load_settings(workspace, home=home, session={"agent": "codex", "model": "saved-model", "title": "saved"},
                             overrides={"agent": "original", "verbose": False})
    assert settings.agent == "original"
    assert settings.model == "saved-model"
    assert settings.permission_mode == "full"
    assert settings.verbose is False


def test_todo_switch_follows_current_settings_not_session_metadata(tmp_path):
    workspace, home = tmp_path / "project", tmp_path / "home"
    assert load_settings(workspace, home=home, session={"enable_todo": True}).enable_todo is False
    save_settings({"enable_todo": True}, workspace=workspace, home=home)
    assert load_settings(workspace, home=home, session={"enable_todo": False}).enable_todo is True
    save_settings({"enable_todo": False}, workspace=workspace, home=home, scope="local")
    assert load_settings(workspace, home=home, session={"enable_todo": True}).enable_todo is False


@pytest.mark.parametrize(("key", "default"), [("enable_enhanced_logging", True), ("reduce_test_tasks", False)])
def test_usage_and_testing_switches_use_current_settings_on_resume(tmp_path, key, default):
    workspace, home = tmp_path / "project", tmp_path / "home"
    assert getattr(load_settings(workspace, home=home, session={key: not default}), key) is default
    save_settings({key: not default}, workspace=workspace, home=home)
    assert getattr(load_settings(workspace, home=home, session={key: default}), key) is not default
    save_settings({key: default}, workspace=workspace, home=home, scope="local")
    assert getattr(load_settings(workspace, home=home), key) is default


def test_development_yaml_cannot_enable_full_access(tmp_path):
    home = tmp_path / "user"
    workspace = tmp_path / "project"
    config_file = workspace / "box_agent" / "config" / "config.yaml"
    with pytest.raises(ValueError, match="user config"):
        load_settings(workspace, home=home, yaml_permission=(config_file, "full"))
    settings = load_settings(workspace, home=home, yaml_permission=(config_file, "full"),
                             overrides={"permission_mode": "default"})
    assert settings.permission_mode == "default"


def test_default_hybrid_has_no_model_or_effort_override(tmp_path):
    assert load_settings(tmp_path, home=tmp_path / "home") == CLISettings()
    assert load_settings(tmp_path, home=tmp_path / "home").agent == "hybrid"


def test_compact_mode_preserves_existing_layers_and_explicit_session_choice(tmp_path):
    workspace, home = tmp_path / "project", tmp_path / "home"
    assert load_settings(workspace, home=home).compact_mode == "codex"
    path = save_settings({"auto_compact": False}, workspace=workspace, home=home)
    original = path.read_bytes()
    assert load_settings(workspace, home=home).compact_mode == "codex"
    assert path.read_bytes() == original
    save_settings({"compact_mode": "normal"}, workspace=workspace, home=home)
    assert load_settings(workspace, home=home).compact_mode == "normal"
    assert json.loads(path.read_text()) == {"auto_compact": False, "compact_mode": "normal"}
    save_settings({"compact_mode": "hybrid"}, workspace=workspace, home=home, scope="project")
    assert load_settings(workspace, home=home).compact_mode == "hybrid"
    save_settings({"compact_mode": "claude"}, workspace=workspace, home=home, scope="local")
    assert load_settings(workspace, home=home).compact_mode == "claude"
    resumed = load_settings(workspace, home=home, session={"compact_mode": "normal"})
    assert resumed.compact_mode == "normal" and not resumed.auto_compact


def test_profile_defaults_do_not_override_explicit_default_permissions(tmp_path):
    profile = {"name": "special", "model": "profile-model", "permission_mode": "full", "auto_compact": False}
    initial = load_settings(tmp_path, home=tmp_path / "home", profile=profile)
    assert initial.agent == "special" and initial.permission_mode == "full"
    save_settings({"permission_mode": "default"}, workspace=tmp_path, home=tmp_path / "home")
    selected = load_settings(tmp_path, home=tmp_path / "home", profile=profile)
    assert selected.permission_mode == "default"
    assert selected.model == "profile-model" and selected.auto_compact is False


def test_project_cannot_indirectly_select_full_access_agent(tmp_path):
    save_settings({"agent": "power"}, workspace=tmp_path, scope="project")
    with pytest.raises(ValueError, match="Project Agent selection"):
        load_settings(tmp_path, home=tmp_path / "home", profile={"name": "power", "permission_mode": "full"})
    settings = load_settings(tmp_path, home=tmp_path / "home", profile={"name": "power", "permission_mode": "full"},
                             overrides={"agent": "power"})
    assert settings.permission_mode == "full"


def test_start_in_home_does_not_reinterpret_user_full_as_project(tmp_path, monkeypatch):
    from box_agent.settings_store import read_settings_layers

    home = tmp_path / ".box-agent"
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    monkeypatch.chdir(tmp_path)
    user = save_settings({"permission_mode": "full", "theme": "dark"}, workspace=".")
    original = user.read_bytes()
    layers = read_settings_layers(".")
    assert [layer.scope for layer in layers] == ["legacy_user", "user", "project", "local"]
    assert layers[1].values["permission_mode"] == "full"
    assert layers[2].values == {}
    assert load_settings(".").permission_mode == "full"
    assert load_settings(".", overrides={"permission_mode": "default"}).permission_mode == "default"
    local = save_settings({"permission_mode": "plan"}, workspace=".", scope="local")
    assert load_settings(".").permission_mode == "plan"
    local.write_text('{"permission_mode":"full"}')
    with pytest.raises(ValueError, match="Full access"):
        load_settings(".")
    assert user.read_bytes() == original


def test_project_updates_cannot_change_user_settings_in_home(tmp_path):
    from box_agent.cli_settings import prepare_settings
    from box_agent.settings_store import update_settings

    home = tmp_path / ".box-agent"
    kwargs = {"workspace": tmp_path, "home": home, "scope": "project"}
    with pytest.raises(ValueError, match="overlap user settings"):
        update_settings(lambda _: {"theme": "light"}, **kwargs)
    assert not home.exists()
    user = save_settings({"theme": "dark", "model": "unchanged"}, workspace=tmp_path, home=home)
    original = user.read_bytes()
    with pytest.raises(ValueError, match="overlap user settings"):
        prepare_settings({"theme": "plain"}, **kwargs)
    with pytest.raises(ValueError, match="overlap user settings"):
        save_settings({"model": None}, **kwargs)
    with pytest.raises(ValueError, match="overlap user settings"):
        load_settings(tmp_path, home=home, _layer_updates={"project": {"model": None}})
    assert user.read_bytes() == original


def test_project_link_to_user_file_is_not_a_trusted_layer(tmp_path):
    home, workspace = tmp_path / "state", tmp_path / "project"
    user = save_settings({"permission_mode": "full"}, workspace=workspace, home=home)
    project = settings_path(workspace, scope="project", home=home)
    project.parent.mkdir(parents=True)
    try:
        project.symlink_to(user)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    with pytest.raises(ValueError, match="Full access"):
        load_settings(workspace, home=home)
    with pytest.raises(ValueError, match="overlap user settings"):
        save_settings({"theme": "plain"}, workspace=workspace, home=home, scope="project")
    assert project.is_symlink()


def test_project_cannot_enable_full_access_on_write_or_read(tmp_path):
    with pytest.raises(ValueError, match="Full access"):
        save_settings({"permission_mode": "full"}, workspace=tmp_path, scope="project")
    path = settings_path(tmp_path, scope="project")
    path.parent.mkdir()
    path.write_text('{"permission_mode":"full"}')
    with pytest.raises(ValueError, match="Full access"):
        load_settings(tmp_path, home=tmp_path / "home")


@pytest.mark.parametrize("values", [
    {"token_budget": 0}, {"token_budget": True}, {"compact_threshold": 0},
    {"compact_threshold": 1.2}, {"auto_compact": "false"}, {"model": " "},
    {"permission_mode": "unknown"}, {"execution_profile": "max"}, {"verbose": 1},
    {"enable_default_effort": 1}, {"enable_default_effort": "false"}, {"enable_default_effort": None},
    {"enable_enhanced_logging": 1}, {"enable_enhanced_logging": "false"}, {"enable_enhanced_logging": None},
    {"reduce_test_tasks": 1}, {"reduce_test_tasks": "false"}, {"reduce_test_tasks": None},
    {"enable_todo": 1}, {"enable_todo": "false"}, {"enable_todo": None},
    {"enable_raccoon_auto_route": 1}, {"enable_raccoon_auto_route": "false"}, {"enable_raccoon_auto_route": None},
    {"compact_mode": "unknown"}, {"compact_mode": None}, {"compact_mode": ["codex"]},
    {"summary_model": "other"}, {"summary_model": None}, {"summary_model": ["local"]},
])
def test_invalid_preference_values_are_rejected(values):
    with pytest.raises(ValueError):
        CLISettings(**values)


def test_unknown_settings_do_not_become_silent_defaults(tmp_path):
    with pytest.raises(ValueError, match="Unknown"):
        save_settings({"effrot": "high"}, workspace=tmp_path, home=tmp_path)


def test_save_preserves_prior_fields_and_unicode(tmp_path):
    save_settings({"model": "模型", "agent": "hybrid"}, workspace=tmp_path, home=tmp_path)
    path = save_settings({"auto_compact": False}, workspace=tmp_path, home=tmp_path)
    assert json.loads(path.read_text(encoding="utf-8")) == {"model": "模型", "agent": "hybrid", "auto_compact": False}
    assert not list(path.parent.glob(".settings.json.*"))


def test_gateway_default_model_and_profile_revision_survive_resume(tmp_path):
    settings = load_settings(tmp_path, home=tmp_path, session={"model": "", "model_profile_revision": "route-2"})
    assert settings.model == "" and settings.model_profile_revision == "route-2"
    path = save_settings({"model": "", "model_profile_revision": "route-2"}, workspace=tmp_path, home=tmp_path)
    assert json.loads(path.read_text())["model"] == ""


def test_new_model_choice_clears_an_inherited_route_revision(tmp_path):
    settings = load_settings(tmp_path, home=tmp_path,
                             session={"model": "old", "model_profile_revision": "old-route"},
                             overrides={"model": "new"})
    assert settings.model == "new" and settings.model_profile_revision is None


def test_null_model_removes_only_that_layers_override(tmp_path):
    profile = {"name": "coding", "model": "profile-model"}
    save_settings({"model": "user-model", "model_profile_revision": "user-route"}, workspace=tmp_path, home=tmp_path)
    save_settings({"model": "project-model"}, workspace=tmp_path, home=tmp_path, scope="project")
    save_settings({"model": None}, workspace=tmp_path, home=tmp_path, scope="project")
    inherited = load_settings(tmp_path, home=tmp_path, profile=profile,
                              session={"model": None, "model_profile_revision": None})
    assert inherited.model == "user-model" and inherited.model_profile_revision == "user-route"
    save_settings({"model": None}, workspace=tmp_path, home=tmp_path)
    assert load_settings(tmp_path, home=tmp_path, profile=profile).model == "profile-model"
    assert load_settings(tmp_path, home=tmp_path).model is None


def test_scope_validation_and_disk_rejection_run_before_activation(tmp_path, monkeypatch):
    import box_agent.cli_settings as settings
    for values, scope in [({"permission_mode": "full"}, "project"), ({"unknown": True}, "user"), ({"theme": "plain"}, "invalid")]:
        with pytest.raises(ValueError):
            with settings.saved_settings(values, workspace=tmp_path, home=tmp_path, scope=scope):
                pytest.fail("Rejected preferences must not be activated")
    def reject_write(*args):
        raise PermissionError("fixture disk rejection")
    monkeypatch.setattr("box_agent.settings_store._write_bytes", reject_write)
    with pytest.raises(PermissionError):
        with settings.saved_settings({"permission_mode": "full"}, workspace=tmp_path, home=tmp_path):
            pytest.fail("A failed save must not be activated")


@pytest.mark.parametrize("existing", [False, True])
def test_activation_rejection_restores_original_preference_bytes(tmp_path, existing):
    from box_agent.cli_settings import saved_settings
    path = settings_path(tmp_path, home=tmp_path)
    original = b'{ "theme" : "plain" }\n'
    if existing:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(original)
    with pytest.raises(ValueError, match="activation rejected"):
        with saved_settings({"effort": "unsupported"}, workspace=tmp_path, home=tmp_path):
            assert json.loads(path.read_text())["effort"] == "unsupported"
            raise ValueError("activation rejected")
    assert path.read_bytes() == original if existing else not path.exists()


def test_all_layers_precedence_and_legacy_file_remains_read_only(tmp_path):
    from box_agent.settings_store import read_settings_layers

    workspace, home = tmp_path / "project", tmp_path / "home"
    layers = read_settings_layers(workspace, home=home)
    for index, layer in enumerate(layers):
        layer.path.parent.mkdir(parents=True, exist_ok=True)
        layer.path.write_text(json.dumps({"model": f"model-{index}", "model_profile_revision": f"route-{index}",
                                         "verbose": bool(index % 2), "future": {"level": index}}))
    profile = {"name": "coding", "model": "profile", "model_profile_revision": "profile-route"}
    assert load_settings(workspace, home=home, profile=profile).model == "model-3"
    assert load_settings(workspace, home=home, session={"model": "session"}).model == "session"
    selected = load_settings(workspace, home=home, session={"model": "session"}, overrides={"model": "", "verbose": False})
    assert selected.model == "" and selected.model_profile_revision is None and selected.verbose is False
    legacy = layers[0].path.read_bytes()
    save_settings({"theme": "plain"}, workspace=workspace, home=home)
    assert json.loads(layers[1].path.read_text())["future"] == {"level": 1}
    assert layers[0].path.read_bytes() == legacy
    for layer in reversed(layers):
        layer.path.unlink()
        remaining = load_settings(workspace, home=home, profile=profile)
        previous = layers.index(layer) - 1
        assert remaining.model == (f"model-{previous}" if previous >= 0 else "profile")
        assert remaining.model_profile_revision == (f"route-{previous}" if previous >= 0 else "profile-route")


def test_first_cli_write_copies_legacy_fields_without_pairing_a_new_model_with_old_revision(tmp_path):
    legacy = tmp_path / "config" / "cli-settings.json"
    legacy.parent.mkdir()
    original = '{"model":"old","model_profile_revision":"old-route","future":{"rules":["fixture"]}}\n'
    legacy.write_text(original)
    assert load_settings(tmp_path, home=tmp_path).model == "old"
    path = save_settings({"model": "new"}, workspace=tmp_path, home=tmp_path)
    assert path == tmp_path / "settings.json"
    assert json.loads(path.read_text()) == {"model": "new", "future": {"rules": ["fixture"]}}
    selected = load_settings(tmp_path, home=tmp_path)
    assert selected.model == "new" and selected.model_profile_revision is None
    assert legacy.read_text() == original


@pytest.mark.parametrize("scope", ["user", "project", "local"])
def test_null_model_does_not_apply_its_stale_revision_to_inherited_model(tmp_path, scope):
    path = settings_path(tmp_path, scope=scope, home=tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"model":null,"model_profile_revision":"stale"}')
    selected = load_settings(tmp_path, home=tmp_path, profile={"model": "profile", "model_profile_revision": "profile-route"})
    assert selected.model == "profile" and selected.model_profile_revision == "profile-route"


@pytest.mark.parametrize("scope", ["user", "project", "local"])
def test_reads_preserve_unknown_fields_but_reject_invalid_known_values(tmp_path, scope):
    path = settings_path(tmp_path, home=tmp_path, scope=scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"future":{"nested":[1,null]},"verbose":"yes"}')
    with pytest.raises(ValueError, match="booleans"):
        load_settings(tmp_path, home=tmp_path)
    path.write_text('{"future":{"nested":[1,null]},"verbose":true}')
    save_settings({"theme": "plain"}, workspace=tmp_path, home=tmp_path, scope=scope)
    assert load_settings(tmp_path, home=tmp_path).verbose is True
    assert json.loads(path.read_text())["future"] == {"nested": [1, None]}


@pytest.mark.parametrize("scope", ["project", "local"])
def test_local_and_project_reject_full_and_unsafe_profile_inheritance(tmp_path, scope):
    with pytest.raises(ValueError, match="Full access"):
        save_settings({"permission_mode": "full"}, workspace=tmp_path, home=tmp_path, scope=scope)
    path = save_settings({"agent": "power"}, workspace=tmp_path, home=tmp_path, scope=scope)
    profile = {"name": "power", "permission_mode": "full"}
    with pytest.raises(ValueError, match="Project Agent selection"):
        load_settings(tmp_path, home=tmp_path, profile=profile)
    assert load_settings(tmp_path, home=tmp_path, profile=profile, session={"agent": "power"}).permission_mode == "full"
    save_settings({"permission_mode": "plan"}, workspace=tmp_path, home=tmp_path, scope=scope)
    assert load_settings(tmp_path, home=tmp_path, profile=profile).permission_mode == "plan"
    path.write_text('{"permission_mode":"full"}')
    with pytest.raises(ValueError, match="Full access"):
        load_settings(tmp_path, home=tmp_path, overrides={"permission_mode": "default"})


def test_permission_cycle_uses_effective_user_layer_only(tmp_path):
    from types import SimpleNamespace
    from box_agent.cli_settings import cyclable_permission_modes

    session = SimpleNamespace(agent=SimpleNamespace(workspace_dir=tmp_path))
    legacy = tmp_path / "config" / "cli-settings.json"
    legacy.parent.mkdir()
    legacy.write_text('{"permission_mode":"full"}')
    assert "full" in cyclable_permission_modes(session, home=tmp_path)
    save_settings({"permission_mode": "default"}, workspace=tmp_path, home=tmp_path)
    assert "full" not in cyclable_permission_modes(session, home=tmp_path)
    project = settings_path(tmp_path, scope="local")
    project.parent.mkdir()
    project.write_text('{"permission_mode":"full"}')
    assert "full" not in cyclable_permission_modes(session, home=tmp_path)
    session._terminal_started_with_full_permissions = True
    assert "full" in cyclable_permission_modes(session, home=tmp_path)


def test_failed_activation_reports_conflict_and_retains_concurrent_fields(tmp_path):
    from box_agent.cli_settings import saved_settings
    from box_agent.settings_store import SettingsConflictError

    path = save_settings({"theme": "plain"}, workspace=tmp_path, home=tmp_path)
    with pytest.raises(SettingsConflictError, match="newer contents kept") as error:
        with saved_settings({"verbose": True}, workspace=tmp_path, home=tmp_path):
            save_settings({"token_budget": 1024}, workspace=tmp_path, home=tmp_path)
            raise ValueError("fixture activation failed")
    assert isinstance(error.value.__context__, ValueError)
    assert json.loads(path.read_text()) == {"theme": "plain", "verbose": True, "token_budget": 1024}


@pytest.mark.asyncio
@pytest.mark.parametrize("same_bytes", [False, True], ids=["different-bytes", "same-bytes"])
async def test_cancelled_save_keeps_later_writer_and_cancellation(tmp_path, monkeypatch, same_bytes):
    import asyncio
    import threading
    import box_agent.cli_settings as settings
    from box_agent.settings_store import SettingsConflictError

    path = save_settings({"verbose": False}, workspace=tmp_path, home=tmp_path, scope="local")
    persisted, release = threading.Event(), threading.Event()
    persist = settings._persist_settings

    def hold_receipt(*args, **kwargs):
        written = persist(*args, **kwargs)
        persisted.set()
        assert release.wait(5)
        return written

    monkeypatch.setattr(settings, "_persist_settings", hold_receipt)
    activated, cancellations = [], []

    async def save():
        try:
            async with settings.asaved_settings({"verbose": True}, workspace=tmp_path, home=tmp_path, scope="local"):
                activated.append(True)
        except asyncio.CancelledError as error:
            cancellations.append(error)
            raise

    task = asyncio.create_task(save())
    try:
        assert await asyncio.to_thread(persisted.wait, 5)
        task.cancel()
        newer = await asyncio.to_thread(persist, {"verbose": same_bytes},
                                       workspace=tmp_path, home=tmp_path, scope="local")
        before, identity = path.read_bytes(), path.stat()
        release.set()
        with pytest.raises(asyncio.CancelledError) as cancelled:
            await asyncio.wait_for(task, 5)
        assert task.cancelled()
        assert len(cancellations) == 1
        assert isinstance(cancellations[0].__cause__, SettingsConflictError)
        assert "newer contents kept" in str(cancellations[0].__cause__)
        pending, seen, conflicts = [cancelled.value], set(), []
        while pending:
            error = pending.pop()
            if id(error) in seen:
                continue
            seen.add(id(error))
            if isinstance(error, SettingsConflictError):
                conflicts.append(error)
            pending.extend(item for item in (error.__cause__, error.__context__) if item is not None)
        assert id(cancellations[0]) in seen
        assert conflicts == [cancellations[0].__cause__]
        assert str(path) in str(conflicts[0])
        assert activated == []
        assert newer.path == path
        assert path.read_bytes() == before
        after = path.stat()
        assert (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) == (
            identity.st_dev, identity.st_ino, identity.st_size, identity.st_mtime_ns,
        )
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_async_activation_error_keeps_conflict_as_primary(tmp_path):
    from box_agent.cli_settings import asaved_settings
    from box_agent.settings_store import SettingsConflictError

    path = save_settings({"theme": "plain"}, workspace=tmp_path, home=tmp_path)
    with pytest.raises(SettingsConflictError, match="newer contents kept") as error:
        async with asaved_settings({"verbose": True}, workspace=tmp_path, home=tmp_path):
            save_settings({"token_budget": 1024}, workspace=tmp_path, home=tmp_path)
            raise ValueError("fixture activation failed")
    assert isinstance(error.value.__context__, ValueError)
    assert json.loads(path.read_text()) == {"theme": "plain", "verbose": True, "token_budget": 1024}
