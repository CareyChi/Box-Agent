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


def test_default_hybrid_has_no_model_or_effort_override(tmp_path):
    assert load_settings(tmp_path, home=tmp_path / "home") == CLISettings()
    assert load_settings(tmp_path, home=tmp_path / "home").agent == "hybrid"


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
    assert not list(path.parent.glob(".cli-settings.json.*"))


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
    monkeypatch.setattr(settings, "write_json", reject_write)
    with pytest.raises(PermissionError):
        with settings.saved_settings({"permission_mode": "full"}, workspace=tmp_path, home=tmp_path):
            pytest.fail("A failed save must not be activated")


@pytest.mark.parametrize("existing", [False, True])
def test_activation_rejection_restores_original_preference_bytes(tmp_path, existing):
    from box_agent.cli_settings import saved_settings
    path = settings_path(tmp_path, home=tmp_path)
    original = b'{ "theme" : "plain" }\n'
    if existing:
        path.parent.mkdir(parents=True)
        path.write_bytes(original)
    with pytest.raises(ValueError, match="activation rejected"):
        with saved_settings({"effort": "unsupported"}, workspace=tmp_path, home=tmp_path):
            assert json.loads(path.read_text())["effort"] == "unsupported"
            raise ValueError("activation rejected")
    assert path.read_bytes() == original if existing else not path.exists()
