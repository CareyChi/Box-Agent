import json
import os
from pathlib import Path

import httpx
import pytest
import yaml

from box_agent import auth
from box_agent import terminal_auth as terminal
from box_agent.config import HOSTED_GATEWAY_API_KEY_PLACEHOLDER


def office_login(path: Path):
    path.mkdir(parents=True)
    source = path / "auth.json"
    source.write_text(json.dumps({"access_token": "office-access-secret", "refresh_token": "office-refresh-secret", "office_identity": "personal"}))
    config = path / "config.yaml"
    config.write_text(yaml.safe_dump({"provider": "openai", "api_base": terminal.RACCOON_API_BASE, "model": "gateway-model", "max_steps": 17}))
    return source, config


def test_first_login_needs_no_api_key_or_existing_config(tmp_path, monkeypatch):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    path = terminal.terminal_config_path()
    assert path == tmp_path / "config/config.yaml"
    config = terminal.load_login_config(path)
    result = terminal.login(config, access_token="test-access", config_path=path)
    assert result["status"] == "configured"
    assert result["remote_verified"] is False
    assert config.llm.api_key == HOSTED_GATEWAY_API_KEY_PLACEHOLDER
    assert "test-access" not in json.dumps(result)
    assert yaml.safe_load(path.read_text())["auth_file"] == config.llm.auth_file
    if os.name != "nt":
        assert Path(config.llm.auth_file).stat().st_mode & 0o777 == 0o600
        assert path.stat().st_mode & 0o777 == 0o600


def test_office_source_is_read_only_even_when_box_home_is_office(tmp_path, monkeypatch):
    office = tmp_path / "office"
    source, source_config = office_login(office / "config")
    before = {path: path.read_bytes() for path in (source, source_config)}
    monkeypatch.setenv("BOX_AGENT_HOME", str(office))
    config = terminal.load_login_config(source_config)
    result = terminal.login(config, office_auth=source, config_path=source_config)
    assert Path(config.llm.auth_file) == source.with_name("terminal-auth.json")
    assert result["config_path"] == str(source_config.with_name("terminal-config.yaml"))
    assert terminal.terminal_config_path() == Path(result["config_path"])
    assert config.image_generation.auth_file == config.llm.auth_file
    assert terminal.logout(config)["status"] == "signed_out"
    assert all(path.read_bytes() == value for path, value in before.items())


def test_imported_profiles_keep_only_selected_gateway_and_independent_credentials(tmp_path, monkeypatch):
    office = tmp_path / "office"
    source, source_config = office_login(office / "config")
    profile = {
        "profileId": "Raccoon", "profileRevision": "office-revision", "provider": "openai",
        "apiBase": terminal.RACCOON_API_BASE, "apiKey": "source-key-secret", "authFile": str(source),
        "defaultModel": "gateway-model", "contextWindow": 64000, "maxTokens": 8000,
        "raccoonThinkingModels": {"gateway-model": {"supported": True, "can_disable": True, "default_level": "off",
             "display_levels": [{"value": "level_1", "label": "Standard"}, {"value": "level_5", "label": "Deep"}]}},
    }
    registry = source.with_name("model-profiles.json")
    registry.write_text(json.dumps({"version": 1, "profiles": {
        "office-revision": profile,
        "third-party": {**profile, "profileRevision": "third-party", "apiBase": "https://example.org/v1", "apiKey": "third-party-secret"},
    }}))
    original = registry.read_bytes()
    monkeypatch.setenv("BOX_AGENT_HOME", str(office))
    config = terminal.load_login_config(source_config)
    result = terminal.login(config, office_auth=source, config_path=source_config)
    exported = terminal.terminal_model_profile_path().read_text()
    stored = json.loads(exported)["profiles"]
    assert len(stored) == 1
    revision, imported = next(iter(stored.items()))
    assert revision != "office-revision"
    assert imported["authFile"] == config.llm.auth_file
    assert imported["apiKey"] == HOSTED_GATEWAY_API_KEY_PLACEHOLDER
    assert imported["importSource"]["revision"] == "office-revision"
    assert result["profiles_imported"]["skipped"] == 1
    assert result["profiles_imported"]["imported"][0]["effort_models"] == ["gateway-model"]
    assert "source-key-secret" not in exported and "third-party-secret" not in exported
    terminal.login(config, office_auth=source)
    assert terminal.terminal_model_profile_path().read_text() == exported
    assert registry.read_bytes() == original


@pytest.mark.asyncio
async def test_refresh_uses_original_endpoint_and_only_rotates_copy(tmp_path, monkeypatch):
    office = tmp_path / "office"
    source, source_config = office_login(office / "config")
    monkeypatch.setenv("BOX_AGENT_HOME", str(office))
    config = terminal.load_login_config(source_config)
    terminal.login(config, office_auth=source, config_path=source_config)
    original = source.read_bytes()
    seen = []
    async def handle(request):
        seen.append(request)
        return httpx.Response(200, json={"data": {"access_token": "renewed-secret", "refresh_token": "renewed-refresh-secret"}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        async def refresh(*args, **kwargs):
            return await auth.refresh_hosted_auth_token_if_needed(*args, **kwargs, http_client=client)
        monkeypatch.setattr(terminal, "refresh_hosted_auth_token_if_needed", refresh)
        result = await terminal.refresh_login(config)
    assert str(seen[0].url) == "https://xiaohuanxiong.com/api/web/auth/v1/refresh"
    assert json.loads(seen[0].content) == {"refresh_token": "office-refresh-secret"}
    assert result["remote_verified"] is True
    assert "renewed-secret" not in json.dumps(result)
    assert source.read_bytes() == original
    assert json.loads(Path(config.llm.auth_file).read_text())["access_token"] == "renewed-secret"


@pytest.mark.asyncio
async def test_private_deployment_does_not_claim_fake_refresh(tmp_path, monkeypatch):
    config = terminal.load_login_config(tmp_path / "config.yaml")
    terminal.login(config, access_token="test-access", refresh_token="test-refresh")
    monkeypatch.setenv("RACCOON_PRIVATE_DEPLOYMENT", "true")
    with pytest.raises(ValueError, match="refresh|provider"):
        await terminal.refresh_login(config)


@pytest.mark.parametrize("token", ["", "space separated", "newline\nvalue"])
def test_invalid_token_does_not_create_credentials(tmp_path, token):
    config = terminal.load_login_config(tmp_path / "config.yaml")
    with pytest.raises(ValueError):
        terminal.login(config, access_token=token)
    assert not Path(config.llm.auth_file).exists()


def test_discovery_returns_paths_without_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    source, _ = office_login(tmp_path / ".office-raccoon/agent/config")
    assert terminal.discover_office_auth() == [{"path": str(source), "label": "Office Raccoon"}]


def test_default_login_shares_external_office_credentials_and_logout_only_detaches(tmp_path, monkeypatch):
    native_home = tmp_path / "native-home"
    monkeypatch.setenv("HOME", str(native_home))
    monkeypatch.setenv("USERPROFILE", str(native_home))
    source, office_config = office_login(native_home / ".office-raccoon/agent/config")
    original = source.read_bytes()
    own = tmp_path / "isolated-cli"
    monkeypatch.setenv("BOX_AGENT_HOME", str(own))
    path = own / "config/config.yaml"
    config = terminal.default_raccoon_config(path)
    assert config.llm.auth_file == str(source)
    assert config.llm.api_base == terminal.RACCOON_API_BASE
    assert config.llm.provider == "openai"
    assert config.llm.model == "gateway-model"
    result = terminal.login_office_default(config, config_path=path)
    assert result["source"] == "office_shared" and result["shared_office_login"]
    assert result["model_source"] == "office_config"
    assert auth.read_auth_token_file(config.llm.auth_file) == "office-access-secret"
    assert source.read_bytes() == original
    result = terminal.logout(config, config_path=path)
    assert result["office_login_preserved"]
    assert result["status"] == "signed_out"
    reloaded = terminal.default_raccoon_config(path)
    assert auth.read_auth_token_file(reloaded.llm.auth_file) == ""
    assert source.read_bytes() == original
    assert yaml.safe_load(office_config.read_text())["model"] == "gateway-model"


def test_default_config_does_not_replace_existing_provider(tmp_path):
    path = tmp_path / "custom.yaml"
    path.write_text('provider: anthropic\napi_base: https://api.anthropic.com\napi_key: existing-secret\nmodel: existing-model\n')
    before = path.read_bytes()
    config = terminal.default_raccoon_config(path)
    assert config.llm.provider == "anthropic" and config.llm.model == "existing-model"
    assert path.read_bytes() == before


def test_missing_office_login_has_clear_next_action(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    config = terminal.load_login_config(tmp_path / "config.yaml")
    with pytest.raises(ValueError, match="sign in to Office Raccoon or select another provider"):
        terminal.login_office_default(config)


def test_windows_auth_template_resolves_on_native_platform(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert terminal.expand_auth_path(auth.OFFICE_AUTH_FILE_TEMPLATE) == tmp_path / ".office-raccoon/agent/config/auth.json"
    assert terminal.expand_auth_path(r"%USERPROFILE%\custom\auth.json") == tmp_path / "custom/auth.json"


def test_native_first_run_bootstrap_uses_office_provider_and_observed_model(tmp_path, monkeypatch):
    from box_agent.config import Config
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    source, _ = office_login(tmp_path / ".office-raccoon/agent/config")
    path = Config._ensure_user_config()
    config = Config.from_yaml(path)
    assert config.llm.provider == "openai"
    assert config.llm.api_base == terminal.RACCOON_API_BASE
    assert config.llm.auth_file == str(source)
    assert config.llm.model == "gateway-model"
    assert config.llm.api_key == HOSTED_GATEWAY_API_KEY_PLACEHOLDER


@pytest.mark.asyncio
async def test_colocated_shared_login_logout_relogin_refresh_preserve_native_profiles_and_other_provider(tmp_path, monkeypatch):
    from box_agent.config import Config

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    source, office_config = office_login(tmp_path / ".office-raccoon/agent/config")
    monkeypatch.setenv("BOX_AGENT_HOME", str(source.parent.parent))
    registry = source.with_name("model-profiles.json")
    profile = {"profileId": "Native Office", "profileRevision": "native", "provider": "openai",
               "apiBase": terminal.RACCOON_API_BASE, "apiKey": "native-api-key", "authFile": str(source),
               "defaultModel": "gateway-model", "contextWindow": 32000, "maxTokens": 8000}
    other = {**profile, "profileId": "Other", "profileRevision": "other", "provider": "anthropic",
             "apiBase": "https://other.example/v1", "apiKey": "other-api-key", "authFile": "",
             "defaultModel": "other-model"}
    registry.write_text(json.dumps({"version": 1, "profiles": {"native": profile, "other": other}}))
    original = {path: path.read_bytes() for path in (source, office_config, registry)}
    config = terminal.load_login_config(office_config)
    login = terminal.login_office_default(config, config_path=office_config)
    selected = Path(login["config_path"])
    assert selected == office_config.with_name("terminal-config.yaml")
    assert all(path.read_bytes() == contents for path, contents in original.items())
    detached = terminal.logout(config, config_path=selected)
    assert detached["office_login_preserved"]
    assert terminal.terminal_config_path() == selected
    restarted = Config.from_yaml(selected)
    assert terminal.auth_status(restarted)["status"] == "signed_out"
    assert auth.read_auth_token_file(restarted.llm.auth_file) == ""
    assert all(path.read_bytes() == contents for path, contents in original.items())
    relogin = terminal.login_office_default(restarted, config_path=selected)
    assert relogin["shared_office_login"] and restarted.llm.auth_file == str(source)
    seen = []

    async def respond(request):
        seen.append(request)
        return httpx.Response(200, json={"data": {"access_token": "renewed-shared-token", "refresh_token": "renewed-refresh-token"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        async def native_refresh(*args, **kwargs):
            return await auth.refresh_hosted_auth_token_if_needed(*args, **kwargs, http_client=client)
        monkeypatch.setattr(terminal, "refresh_hosted_auth_token_if_needed", native_refresh)
        refreshed = await terminal.refresh_login(restarted)
    assert str(seen[0].url) == "https://xiaohuanxiong.com/api/web/auth/v1/refresh"
    assert json.loads(seen[0].content) == {"refresh_token": "office-refresh-secret"}
    assert refreshed["remote_verified"] and auth.read_auth_token_file(source) == "renewed-shared-token"
    assert office_config.read_bytes() == original[office_config] and registry.read_bytes() == original[registry]
    other_config = source.with_name("other-provider.yaml")
    other_config.write_text("provider: anthropic\napi_base: https://other.example/v1\napi_key: other-api-key\nmodel: other-model\n")
    other_before = other_config.read_bytes()
    configured = terminal.default_raccoon_config(other_config)
    assert configured.llm.provider == "anthropic" and configured.llm.api_key == "other-api-key"
    assert other_config.read_bytes() == other_before
