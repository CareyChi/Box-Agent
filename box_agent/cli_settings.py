"""Layered preferences for terminal sessions, separate from provider configuration."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Mapping

from .user_paths import box_agent_home

AGENT_ALIASES = {"claudecode": "clawcode"}
PERMISSION_MODES = ("default", "acceptEdits", "plan", "full")


@dataclass(frozen=True)
class CLISettings:
    agent: str = "hybrid"
    model: str | None = None
    effort: str | None = None
    permission_mode: str = "default"
    auto_compact: bool = True
    compact_threshold: float | None = None
    token_budget: int | None = None
    execution_profile: str = "standard"
    theme: str = "auto"
    verbose: bool = False
    model_profile_revision: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.agent, str) or not self.agent.strip():
            raise ValueError("agent must be a nonempty name")
        object.__setattr__(self, "agent", AGENT_ALIASES.get(self.agent, self.agent))
        if self.permission_mode not in PERMISSION_MODES:
            raise ValueError("permission_mode must be default, acceptEdits, plan or full")
        if type(self.auto_compact) is not bool or type(self.verbose) is not bool:
            raise ValueError("auto_compact and verbose must be booleans")
        if self.compact_threshold is not None and (
            isinstance(self.compact_threshold, bool)
            or not isinstance(self.compact_threshold, (int, float))
            or not 0 < self.compact_threshold <= 1
        ):
            raise ValueError("compact_threshold must be a ratio greater than 0 and at most 1")
        if self.token_budget is not None and (type(self.token_budget) is not int or self.token_budget <= 0):
            raise ValueError("token_budget must be a positive integer")
        if self.execution_profile not in ("fast", "standard", "deep"):
            raise ValueError("execution_profile must be fast, standard or deep")
        if self.theme not in ("auto", "dark", "light", "plain"):
            raise ValueError("theme must be auto, dark, light or plain")
        if self.model is not None and (not isinstance(self.model, str) or self.model and not self.model.strip()):
            raise ValueError("model must be a model ID, an empty gateway default, or null")
        for key in ("effort", "model_profile_revision"):
            value = getattr(self, key)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{key} must be a nonempty string or null")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


SETTING_KEYS = frozenset(field.name for field in fields(CLISettings))


def validate_settings(values: Mapping[str, Any], *, current: CLISettings | None = None) -> CLISettings:
    unknown = values.keys() - SETTING_KEYS
    if unknown:
        raise ValueError(f"Unknown terminal settings: {', '.join(sorted(unknown))}")
    return CLISettings(**{**(asdict(current) if current is not None else {}), **values})


def _overlay(values: dict[str, Any], layer: Mapping[str, Any], *, inherit_null_model: bool = False) -> None:
    if inherit_null_model:
        layer = {key: value for key, value in layer.items()
                 if value is not None or key not in {"model", "model_profile_revision"}}
    if "model" in layer and "model_profile_revision" not in layer:
        values.pop("model_profile_revision", None)
    values.update(layer)


def settings_path(workspace: str | Path, *, scope: str = "user", home: Path | None = None) -> Path:
    if scope == "user":
        return Path(home or box_agent_home()) / "config" / "cli-settings.json"
    if scope == "project":
        return Path(workspace) / ".box-agent" / "settings.json"
    raise ValueError("scope must be user or project")


def _read(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Settings must be a JSON object: {path}")
    validated = validate_settings(value)
    if "agent" in value:
        value["agent"] = validated.agent
    return value


def cyclable_permission_modes(session: Any, *, home: Path | None = None) -> list[str]:
    if getattr(session, "_terminal_started_with_full_permissions", False):
        return list(PERMISSION_MODES)
    user = _read(settings_path(session.agent.workspace_dir, home=home))
    return list(PERMISSION_MODES if user.get("permission_mode") == "full" else PERMISSION_MODES[:-1])


async def switch_permission_mode(session: Any, mode: str) -> dict[str, Any]:
    from .agent_profiles import set_permission_mode

    return await set_permission_mode(session, mode, interactive_terminal=True)


def load_settings(
    workspace: str | Path,
    *,
    home: Path | None = None,
    profile: Mapping[str, Any] | None = None,
    session: Mapping[str, Any] | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> CLISettings:
    values = {key: value for key, value in (profile or {}).items() if key in SETTING_KEYS and value is not None}
    if profile and profile.get("name"):
        values["agent"] = profile["name"]
    user = _read(settings_path(workspace, home=home))
    _overlay(values, user, inherit_null_model=True)
    project = _read(settings_path(workspace, scope="project", home=home))
    if project.get("permission_mode") == "full":
        raise ValueError("Full access can only be saved in user settings or selected explicitly")
    higher_agent = any(layer.get("agent") is not None for layer in (session or {}, overrides or {}))
    explicit_full = any(layer.get("permission_mode") == "full" for layer in (user, session or {}, overrides or {}))
    if project.get("agent") is not None and not higher_agent and values.get("permission_mode") == "full" and not explicit_full:
        raise ValueError("Project Agent selection cannot enable full access; select the Agent explicitly or save user permissions")
    _overlay(values, project, inherit_null_model=True)
    _overlay(values, {key: value for key, value in (session or {}).items() if key in SETTING_KEYS}, inherit_null_model=True)
    _overlay(values, {key: value for key, value in (overrides or {}).items() if key in SETTING_KEYS and value is not None}, inherit_null_model=True)
    return CLISettings(**values)


def _write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_json(path: Path, value: Any) -> None:
    _write_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8"))


def prepare_settings(
    values: Mapping[str, Any], *, workspace: str | Path,
    scope: str = "user", home: Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    validate_settings(values)
    path = settings_path(workspace, scope=scope, home=home)
    merged = _read(path)
    _overlay(merged, values)
    validated = validate_settings(merged)
    if "agent" in merged:
        merged["agent"] = validated.agent
    if scope == "project" and merged.get("permission_mode") == "full":
        raise ValueError("Full access can only be saved in user settings")
    return path, merged


def save_settings(
    values: Mapping[str, Any], *, workspace: str | Path,
    scope: str = "user", home: Path | None = None,
) -> Path:
    path, merged = prepare_settings(values, workspace=workspace, scope=scope, home=home)
    write_json(path, merged)
    return path


@contextmanager
def saved_settings(values: Mapping[str, Any], *, workspace: str | Path,
                   scope: str = "user", home: Path | None = None):
    """Persist before activation; restore the original file if activation refuses."""
    path, merged = prepare_settings(values, workspace=workspace, scope=scope, home=home)
    previous = path.read_bytes() if path.exists() else None
    write_json(path, merged)
    completed = False
    try:
        yield path
        completed = True
    finally:
        if not completed:
            if previous is None:
                path.unlink()
            else:
                _write_bytes(path, previous)
