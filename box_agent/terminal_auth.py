"""Terminal login using the existing Raccoon credential format and refresh flow."""

from __future__ import annotations

import json
import hashlib
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from .auth import (
    AUTH_TOKEN_FILE_KEYS,
    default_office_auth_file,
    _jwt_expiry,
    _write_auth_state,
    _xiaohuanxiong_refresh_url,
    read_hosted_auth_snapshot,
    resolve_auth_file_path,
    refresh_hosted_auth_token_if_needed,
    should_attach_auth_header,
)
from .config import (
    AgentConfig, Config, DEFAULT_MODEL, HOSTED_GATEWAY_API_KEY_PLACEHOLDER, LLMConfig,
    ToolsConfig, dump_terminal_config,
)
from .llm.model_profiles import _validate_model_profile
from .user_paths import state_path


RACCOON_API_BASE = "https://xiaohuanxiong.com/api/web/llm/v2"


def office_auth_path() -> Path:
    return default_office_auth_file()


def expand_auth_path(value: str | Path) -> Path:
    return resolve_auth_file_path(value)


def _office_model(source: Path) -> tuple[str, str]:
    settings = _yaml(source.with_name("config.yaml"))
    if (str(settings.get("api_base") or "").rstrip("/") == RACCOON_API_BASE
            and settings.get("model") and str(settings["model"]).strip() != DEFAULT_MODEL):
        return str(settings["model"]).strip(), "office_config"
    registry = source.with_name("model-profiles.json")
    if registry.is_file():
        payload = json.loads(registry.read_text(encoding="utf-8"))
        profiles = payload.get("profiles", {}) if isinstance(payload, dict) and payload.get("version") == 1 else {}
        candidates = []
        for revision, raw in profiles.items():
            if isinstance(raw, dict) and str(raw.get("apiBase") or "").rstrip("/") == RACCOON_API_BASE and raw.get("provider") == "openai":
                profile = _validate_model_profile(revision, raw)
                candidates.append((str(raw.get("createdAt") or ""), len(candidates), profile))
        if candidates:
            return max(candidates, key=lambda item: item[:2])[2]["defaultModel"], "office_profile"
    return "", "gateway_default"


def default_raccoon_config(config_path: str | Path) -> Config:
    """Create first-run Raccoon settings while leaving any existing provider alone."""
    path = Path(config_path)
    if not path.exists():
        model, _ = _office_model(office_auth_path())
        _write_private(path, dump_terminal_config({
            "api_base": RACCOON_API_BASE, "provider": "openai",
            "auth_file": str(office_auth_path()), "model": model,
            "tools": {"permission_mode": "default"},
        }))
    return Config.from_yaml(path)


def terminal_config_path(default_path: str | Path | None = None) -> Path:
    """Find a terminal-owned config without changing an explicit CLI override."""
    if default_path is not None:
        path = Path(default_path)
    else:
        try:
            path = Config.get_default_config_path()
        except FileNotFoundError:
            path = state_path("config/config.yaml")
    terminal = path.with_name("terminal-config.yaml")
    return terminal if terminal.is_file() else path


def terminal_model_profile_path() -> Path:
    return state_path("config/terminal-model-profiles.json")


def _write_private(path: Path, contents: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(contents)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Configuration must be a YAML object")
    return data


def load_login_config(config_path: str | Path) -> Config:
    """Load authentication settings before first-run API credentials exist."""
    path = Path(config_path)
    data = _yaml(path)
    return Config(llm=LLMConfig(
        api_key=str(data.get("api_key") or HOSTED_GATEWAY_API_KEY_PLACEHOLDER),
        api_base=str(data.get("api_base") or RACCOON_API_BASE),
        model=str(data.get("model") or ""),
        provider=str(data.get("provider") or "openai"),
        auth_file=str(data.get("auth_file") or (path.parent / "auth.json" if data else office_auth_path())),
    ), agent=AgentConfig(), tools=ToolsConfig())


def _import_profiles(source: Path, auth_file: Path, api_base: str) -> dict[str, Any]:
    registry = source.with_name("model-profiles.json")
    result: dict[str, Any] = {"imported": [], "skipped": 0, "source": str(registry)}
    if not registry.is_file():
        return result
    payload = json.loads(registry.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(payload.get("profiles"), dict):
        raise ValueError("Office model profiles must use the native version 1 registry")
    destination = terminal_model_profile_path()
    existing = json.loads(destination.read_text(encoding="utf-8")) if destination.exists() else {"version": 1, "profiles": {}}
    if not isinstance(existing, dict) or existing.get("version") != 1 or not isinstance(existing.get("profiles"), dict):
        raise ValueError("Terminal model profile registry is invalid")
    for revision, raw in payload["profiles"].items():
        if (not isinstance(raw, dict) or str(raw.get("apiBase", "")).rstrip("/") != api_base.rstrip("/")
                or str(raw.get("provider", "")).lower() != "openai"):
            result["skipped"] += 1
            continue
        profile = _validate_model_profile(revision, raw)
        profile.update(apiKey=HOSTED_GATEWAY_API_KEY_PLACEHOLDER, authFile=str(auth_file))
        digest = hashlib.sha256(json.dumps(profile, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
        imported_revision = f"terminal-office-{digest}"
        profile["profileRevision"] = imported_revision
        if imported_revision not in existing["profiles"]:
            existing["profiles"][imported_revision] = {
                **profile,
                "importSource": {"kind": "office", "path": str(registry), "revision": revision},
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        result["imported"].append({
            "profile_id": profile["profileId"], "profile_revision": imported_revision,
            "source_revision": revision, "model": profile["defaultModel"],
            "effort_models": sorted(profile["raccoonThinkingModels"]),
        })
    if result["imported"]:
        _write_private(destination, json.dumps(existing, ensure_ascii=False, indent=2) + "\n")
    return result


def _office_auth_candidates() -> tuple[Path, ...]:
    candidates = [office_auth_path()]
    for name in ("APPDATA", "LOCALAPPDATA"):
        directory = os.environ.get(name)
        if directory:
            candidates.append(Path(directory) / "office-raccoon" / "agent" / "config" / "auth.json")
    return tuple(dict.fromkeys(candidates))


def discover_office_auth() -> list[dict[str, str]]:
    """List existing Office credential files without reading their contents."""
    return [
        {"path": str(path), "label": "Office Raccoon"}
        for path in _office_auth_candidates() if path.is_file()
    ]


def _shared_office_path(path: str | Path, *, include_missing: bool = False) -> bool:
    resolved = resolve_auth_file_path(path).resolve()
    if include_missing:
        return any(resolved == item.resolve() for item in _office_auth_candidates())
    return resolved in {office_auth_path().resolve(), *(Path(item["path"]).resolve() for item in discover_office_auth())}


def _persist_auth_config(config: Config, config_path: str | Path, source: Path | None = None) -> Path:
    path = Path(config_path)
    data = _yaml(path)
    if source is not None and path.resolve() == source.with_name("config.yaml").resolve():
        path = path.with_name("terminal-config.yaml")
    data.update(provider=config.llm.provider, api_base=config.llm.api_base,
                api_key=config.llm.api_key, auth_file=config.llm.auth_file, model=config.llm.model)
    for section in ("lite_llm", "image_generation"):
        settings = data.get(section)
        if isinstance(settings, dict) and settings.get("auth_file") and source is not None and resolve_auth_file_path(settings["auth_file"]).resolve() == source.resolve():
            settings["auth_file"] = config.llm.auth_file
    _write_private(path, dump_terminal_config(data))
    return path


def login_office_default(config: Config, *, config_path: str | Path | None = None) -> dict[str, Any]:
    """Bind this CLI to the existing Office login; credentials remain shared."""
    source = office_auth_path()
    snapshot = read_hosted_auth_snapshot(source)
    if not snapshot.token:
        raise ValueError(f"No local Office Raccoon login at {source}; sign in to Office Raccoon or select another provider")
    expiry = _jwt_expiry(snapshot.token)
    if expiry is not None and expiry <= int(time.time()) and not snapshot.refresh_token:
        raise ValueError("The local Office Raccoon login expired; sign in to Office Raccoon again")
    model, evidence = _office_model(source)
    config.llm.provider = "openai"
    config.llm.api_base = RACCOON_API_BASE
    config.llm.api_key = HOSTED_GATEWAY_API_KEY_PLACEHOLDER
    config.llm.auth_file = str(source)
    config.llm.model = model
    config.image_generation.auth_file = str(source)
    imported = _import_profiles(source, source, RACCOON_API_BASE)
    result = {**auth_status(config), "source": "office_shared", "model_source": evidence,
              "profiles_imported": imported}
    if config_path is not None:
        result["config_path"] = str(_persist_auth_config(config, config_path, source))
    return result


def auth_status(config: Config) -> dict[str, Any]:
    """Return local credential state; this is not a remote login probe."""
    snapshot = read_hosted_auth_snapshot(config.llm.auth_file)
    token = snapshot.request_token
    expiry = _jwt_expiry(token) if token else None
    expired = expiry is not None and expiry <= int(time.time())
    return {
        "status": "expired" if expired else "configured" if token else "signed_out",
        "credential_present": bool(token),
        "refresh_available": bool(snapshot.refresh_token),
        "expires_at": expiry,
        "office_identity": snapshot.office_identity or "personal",
        "auth_file": config.llm.auth_file,
        "hosted_provider": should_attach_auth_header(config.llm.api_base),
        "remote_verified": False,
        "shared_office_login": bool(config.llm.auth_file and _shared_office_path(config.llm.auth_file)),
    }


def login(
    config: Config, *, office_auth: str | Path | None = None,
    access_token: str | None = None, refresh_token: str | None = None,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Import user-supplied login state without changing its source file."""
    if office_auth is not None and access_token is not None:
        raise ValueError("Choose an Office login file or an access token")
    source = Path(office_auth).expanduser() if office_auth is not None else None
    source_config: dict[str, Any] = {}
    state: dict[str, Any] = {}
    if source is not None:
        payload = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Office auth.json must contain an object")
        token = next((payload[key].strip() for key in AUTH_TOKEN_FILE_KEYS
                      if isinstance(payload.get(key), str) and payload[key].strip()), "")
        refresh = payload.get("refresh_token", "")
        identity = payload.get("office_identity", "")
        if not isinstance(refresh, str) or not isinstance(identity, str):
            raise ValueError("Office login credentials have an invalid format")
        if refresh.strip():
            state["refresh_token"] = refresh.strip()
        if identity.strip():
            state["office_identity"] = identity.strip()
        source_config = _yaml(source.with_name("config.yaml"))
    else:
        token = (access_token or "").strip()
        if refresh_token and refresh_token.strip():
            state["refresh_token"] = refresh_token.strip()
    if not token or any(char.isspace() for char in token):
        raise ValueError("A non-empty access token without whitespace is required")
    state["access_token"] = token
    target = (state_path("config/terminal-auth.json") if config.llm.auth_file and _shared_office_path(config.llm.auth_file)
              else resolve_auth_file_path(config.llm.auth_file) if config.llm.auth_file else state_path("config/auth.json"))
    if source is not None and target.resolve() == source.resolve():
        target = target.with_name("terminal-auth.json")
    base = str(source_config.get("api_base") or config.llm.api_base)
    if not should_attach_auth_header(base):
        base = RACCOON_API_BASE
    source_model = source_config.get("model") if should_attach_auth_header(str(source_config.get("api_base") or "")) else None
    model = str(source_model) if source_model else (
        config.llm.model if should_attach_auth_header(config.llm.api_base) else ""
    )
    profiles = _import_profiles(source, target, base) if source is not None else {"imported": [], "skipped": 0}
    _write_auth_state(target, state, previous_auth=read_hosted_auth_snapshot(target))
    previous_auth = config.llm.auth_file
    for auxiliary in (config.lite_llm, config.image_generation):
        if auxiliary.auth_file == previous_auth or (source is not None and auxiliary.auth_file and Path(auxiliary.auth_file).resolve() == source.resolve()):
            auxiliary.auth_file = str(target)
    config.llm.auth_file = str(target)
    config.llm.api_base = base
    config.llm.api_key = HOSTED_GATEWAY_API_KEY_PLACEHOLDER
    config.llm.provider = "openai"
    config.llm.model = model
    if config_path is not None:
        path = _persist_auth_config(config, config_path, source)
    result = auth_status(config)
    result["source"] = "office" if source is not None else "token"
    result["profiles_imported"] = profiles
    if config_path is not None:
        result["config_path"] = str(path)
    return result


def logout(config: Config, *, config_path: str | Path | None = None) -> dict[str, Any]:
    """Clear the selected local login without contacting or modifying Office."""
    source = resolve_auth_file_path(config.llm.auth_file) if config.llm.auth_file else None
    shared = source is not None and _shared_office_path(source)
    target = state_path("config/terminal-auth.json") if shared else source or state_path("config/auth.json")
    _write_auth_state(target, {}, previous_auth=read_hosted_auth_snapshot(target))
    config.llm.auth_file = str(target)
    if shared:
        config.image_generation.auth_file = str(target)
        if config.lite_llm.auth_file and resolve_auth_file_path(config.lite_llm.auth_file).resolve() == source.resolve():
            config.lite_llm.auth_file = str(target)
        registry = terminal_model_profile_path()
        if registry.is_file():
            data = json.loads(registry.read_text(encoding="utf-8"))
            data["profiles"] = {revision: profile for revision, profile in data["profiles"].items()
                                if not (profile.get("authFile") and resolve_auth_file_path(profile["authFile"]).resolve() == source.resolve())}
            _write_private(registry, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    result = {**auth_status(config), "office_login_preserved": shared}
    if config_path is not None:
        result["config_path"] = str(_persist_auth_config(config, config_path, source if shared else None))
    return result


async def refresh_login(config: Config) -> dict[str, Any]:
    if not should_attach_auth_header(config.llm.api_base):
        raise ValueError("The selected provider does not use Raccoon login")
    if not _xiaohuanxiong_refresh_url(config.llm.api_base):
        raise ValueError("This deployment delegates refresh to its host; import refreshed Office credentials")
    snapshot = read_hosted_auth_snapshot(config.llm.auth_file)
    if not snapshot.refresh_token:
        raise ValueError("This login has no refresh token; import a current Office login")
    await refresh_hosted_auth_token_if_needed(
        config.llm.api_base, config.llm.auth_file, force=True,
        expected_auth=snapshot,
    )
    return {**auth_status(config), "status": "refreshed", "remote_verified": True}
