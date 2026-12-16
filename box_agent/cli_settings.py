"""Layered preferences for terminal sessions, separate from provider configuration."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, fields
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any, Callable, Literal, Mapping, get_args

from .settings_store import (
    SettingsWrite,
    legacy_settings_path,
    read_settings_file,
    read_settings_layers,
    settings_path,
    settings_write_path,
    update_settings,
    write_json,
)
from .session_log import run_session_io

AGENT_ALIASES = {"claudecode": "clawcode"}
PERMISSION_MODES = ("default", "acceptEdits", "plan", "full")
CompactMode = Literal["normal", "hybrid", "claude", "codex"]
COMPACT_MODES: tuple[CompactMode, ...] = get_args(CompactMode)
DEFAULT_COMPACT_MODE: CompactMode = "codex"
SummaryModel = Literal["local", "session"]
SUMMARY_MODELS: tuple[SummaryModel, ...] = get_args(SummaryModel)
EDITOR_MODES = ("normal", "vim")
TUI_MODES = ("fullscreen", "default")
NOTIFICATION_CHANNELS = ("auto", "terminal_bell", "iterm2", "kitty", "ghostty", "notifications_disabled")

# data-model.md §3.1：这两个键在设置文件与 settings 命令里用声明的键名，CLISettings 上是属性名。
DECLARED_KEYS = {"editor_mode": "editorMode", "notification_channel": "preferredNotifChannel"}
_ATTRIBUTE_KEYS = {declared: name for name, declared in DECLARED_KEYS.items()}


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
    editor_mode: str = "normal"
    notification_channel: str = "auto"
    tui: str = "fullscreen"
    compact_mode: CompactMode = DEFAULT_COMPACT_MODE
    conservative_compaction_reserve: bool = False
    enable_default_effort: bool = False
    enable_raccoon_auto_route: bool = False
    enable_todo: bool = False
    summary_model: SummaryModel = "session"
    enable_enhanced_logging: bool = True
    reduce_test_tasks: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.agent, str) or not self.agent.strip():
            raise ValueError("agent must be a nonempty name")
        object.__setattr__(self, "agent", AGENT_ALIASES.get(self.agent, self.agent))
        if self.permission_mode not in PERMISSION_MODES:
            raise ValueError("permission_mode must be default, acceptEdits, plan or full")
        if type(self.auto_compact) is not bool or type(self.verbose) is not bool:
            raise ValueError("auto_compact and verbose must be booleans")
        if type(self.enable_default_effort) is not bool:
            raise ValueError("enable_default_effort must be a boolean")
        if type(self.enable_raccoon_auto_route) is not bool:
            raise ValueError("enable_raccoon_auto_route must be a boolean")
        if type(self.enable_todo) is not bool:
            raise ValueError("enable_todo must be a boolean")
        if type(self.enable_enhanced_logging) is not bool:
            raise ValueError("enable_enhanced_logging must be a boolean")
        if type(self.reduce_test_tasks) is not bool:
            raise ValueError("reduce_test_tasks must be a boolean")
        if self.summary_model not in SUMMARY_MODELS:
            raise ValueError("summary_model must be local or session")
        if type(self.conservative_compaction_reserve) is not bool:
            raise ValueError("conservative_compaction_reserve must be a boolean")
        if self.compact_mode not in COMPACT_MODES:
            raise ValueError("compact_mode must be normal, hybrid, claude or codex")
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
        if self.tui not in TUI_MODES:
            raise ValueError("tui must be fullscreen or default")
        if self.editor_mode not in EDITOR_MODES:
            raise ValueError("editorMode must be normal or vim")
        if self.notification_channel not in NOTIFICATION_CHANNELS:
            raise ValueError("preferredNotifChannel must be auto, terminal_bell, iterm2, kitty, "
                             "ghostty or notifications_disabled")
        if self.model is not None and (not isinstance(self.model, str) or self.model and not self.model.strip()):
            raise ValueError("model must be a model ID, an empty gateway default, or null")
        for key in ("effort", "model_profile_revision"):
            value = getattr(self, key)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{key} must be a nonempty string or null")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


SETTING_KEYS = frozenset(field.name for field in fields(CLISettings))


def setting_key(key: str) -> str:
    """设置文件与 settings 命令里声明的键 → CLISettings 属性名。"""

    return _ATTRIBUTE_KEYS.get(key, key)


def declared_values(settings: CLISettings) -> dict[str, Any]:
    """当前有效终端值，键用声明的设置键（settings show|get）。"""

    return {DECLARED_KEYS.get(key, key): value for key, value in asdict(settings).items()}


def validate_settings(values: Mapping[str, Any], *, current: CLISettings | None = None) -> CLISettings:
    renamed = {setting_key(key): value for key, value in values.items()}
    unknown = renamed.keys() - SETTING_KEYS
    if unknown:
        raise ValueError(f"Unknown terminal settings: {', '.join(sorted(unknown))}")
    return CLISettings(**{**(asdict(current) if current is not None else {}), **renamed})


def _overlay(values: dict[str, Any], layer: Mapping[str, Any], *, inherit_null_model: bool = False) -> None:
    if inherit_null_model:
        layer = {key: value for key, value in layer.items()
                 if (value is not None or key not in {"model", "model_profile_revision"})
                 and not (key == "model_profile_revision" and "model" in layer and layer["model"] is None)}
    if "model" in layer and "model_profile_revision" not in layer:
        values.pop("model_profile_revision", None)
    values.update(layer)


def _terminal_values(raw: Mapping[str, Any], *, scope: str) -> dict[str, Any]:
    value = {setting_key(key): item for key, item in raw.items() if setting_key(key) in SETTING_KEYS}
    validated = validate_settings(value)
    if "agent" in value:
        value["agent"] = validated.agent
    if scope in {"project", "local"} and value.get("permission_mode") == "full":
        raise ValueError("Full access can only be saved in user settings or selected explicitly")
    return value


def cyclable_permission_modes(session: Any, *, home: Path | None = None) -> list[str]:
    if (getattr(session, "_terminal_started_with_full_permissions", False)
            or getattr(session, "_terminal_confirmed_full_permissions", False)):
        return list(PERMISSION_MODES)
    user = {}
    for path in (legacy_settings_path(home=home), settings_path(session.agent.workspace_dir, home=home)):
        _overlay(user, _terminal_values(read_settings_file(path), scope="user"), inherit_null_model=True)
    return list(PERMISSION_MODES if user.get("permission_mode") == "full" else PERMISSION_MODES[:-1])


async def switch_permission_mode(
    session: Any, mode: str, *, _on_committed: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    from .agent_profiles import set_permission_mode

    return await set_permission_mode(session, mode, interactive_terminal=True, _on_committed=_on_committed)


def load_settings(
    workspace: str | Path,
    *,
    home: Path | None = None,
    profile: Mapping[str, Any] | None = None,
    session: Mapping[str, Any] | None = None,
    overrides: Mapping[str, Any] | None = None,
    yaml_permission: tuple[Path, str | None] | None = None,
    _layer_updates: Mapping[str, Mapping[str, Any]] | None = None,
) -> CLISettings:
    values = {key: value for key, value in (profile or {}).items() if key in SETTING_KEYS and value is not None}
    if profile and profile.get("name"):
        values["agent"] = profile["name"]
    origins = {key: "profile" for key in values}
    if _layer_updates and "project" in _layer_updates:
        settings_write_path(workspace, scope="project", home=home)
    layers = [(layer.scope, _terminal_values(
        _updated_values(layer.values, _layer_updates[layer.scope], scope=layer.scope)
        if _layer_updates and layer.scope in _layer_updates else layer.values, scope=layer.scope,
    )) for layer in read_settings_layers(workspace, home=home)]
    layers.extend([
        # 恢复会话时，这些开关以当前设置为准，不沿用旧快照。
        ("session", {key: value for key, value in (session or {}).items()
                     if key in SETTING_KEYS and key not in {
                         "enable_raccoon_auto_route", "enable_todo", "enable_enhanced_logging", "reduce_test_tasks",
                         "conservative_compaction_reserve",
                     }}),
        ("overrides", {key: value for key, value in (overrides or {}).items() if key in SETTING_KEYS and value is not None}),
    ])
    for scope, layer in layers:
        _overlay(values, layer, inherit_null_model=True)
        origins.update({key: scope for key in layer if key in {"agent", "permission_mode"}})
    if (origins.get("agent") in {"project", "local"} and values.get("permission_mode") == "full"
            and origins.get("permission_mode") == "profile"):
        raise ValueError("Project Agent selection cannot enable full access; select the Agent explicitly or save user permissions")
    if "permission_mode" not in values and yaml_permission is not None:
        path, mode = yaml_permission
        if mode == "full":
            # 开发态自动发现的工作区 YAML 不是用户授权，解析链接后也必须仍在用户配置目录。
            if path.resolve().parent != settings_path(workspace, home=home).parent.resolve() / "config":
                raise ValueError("tools.permission_mode: full requires a user config under "
                                 "<home>/config/ or an explicit --permission-mode full")
        if mode is not None:
            values["permission_mode"] = mode
    return CLISettings(**values)


def validate_agent_settings_scope(profile: Mapping[str, Any], *, scope: str) -> None:
    if scope in {"project", "local"} and profile.get("permission_mode") == "full":
        raise ValueError("Project Agent selection cannot enable full access; select the Agent explicitly or save user settings")


def _updated_values(current: dict[str, Any], values: Mapping[str, Any], *, scope: str) -> dict[str, Any]:
    """合并后的文件内容：已知字段按属性名校验后写回声明的键，未知字段原样保留。"""

    merged = {setting_key(key): value for key, value in current.items()}
    # 旧实验的 true 表示 90%，false 曾是默认值；二者均不代表主动选择保守预留。
    merged.pop("relative_context_budget", None)
    _terminal_values(merged, scope=scope)
    _overlay(merged, {setting_key(key): value for key, value in values.items()})
    merged.update(_terminal_values(merged, scope=scope))
    return {DECLARED_KEYS.get(key, key): value for key, value in merged.items()}


def prepare_settings(
    values: Mapping[str, Any], *, workspace: str | Path,
    scope: str = "user", home: Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    validate_settings(values)
    path = settings_write_path(workspace, scope=scope, home=home)
    current = read_settings_file(legacy_settings_path(home=home) if scope == "user" and not path.exists() else path)
    return path, _updated_values(current, values, scope=scope)


def save_settings(
    values: Mapping[str, Any], *, workspace: str | Path,
    scope: str = "user", home: Path | None = None,
) -> Path:
    return _persist_settings(values, workspace=workspace, scope=scope, home=home).path


def _persist_settings(values: Mapping[str, Any], *, workspace: str | Path,
                      scope: str, home: Path | None):
    validate_settings(values)
    _terminal_values(values, scope=scope)
    return update_settings(lambda current: _updated_values(current, values, scope=scope),
                           workspace=workspace, scope=scope, home=home)


@contextmanager
def saved_settings(values: Mapping[str, Any], *, workspace: str | Path,
                   scope: str = "user", home: Path | None = None):
    """Persist before activation; restore the original file if activation refuses."""
    written = _persist_settings(values, workspace=workspace, scope=scope, home=home)
    try:
        yield written.path
    except BaseException:
        written.rollback()
        raise


@dataclass
class SettingsActivation:
    written: SettingsWrite | None = None
    committed: bool = False

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        if self.written is not None and not self.committed:
            self.written.rollback()


async def _settle_settings_rollback(rollback: Callable[[], None], error: BaseException) -> None:
    failure = None

    def restore() -> None:
        nonlocal failure
        try:
            rollback()
        except BaseException as cleanup_error:
            failure = cleanup_error
            raise

    try:
        await run_session_io(restore)
    except BaseException as cleanup_error:
        if isinstance(error, asyncio.CancelledError):
            raise error from (failure or cleanup_error)
        raise


@asynccontextmanager
async def asaved_settings(values: Mapping[str, Any], *, workspace: str | Path,
                          scope: str = "user", home: Path | None = None,
                          activation: SettingsActivation | None = None):
    """Settle this write, preserving cancellation and the actual activation boundary."""
    activation = activation if activation is not None else SettingsActivation()

    def persist():
        activation.written = _persist_settings(values, workspace=workspace, scope=scope, home=home)

    try:
        await run_session_io(persist)
        yield activation.written.path
    except BaseException as error:
        if activation.written is not None and not activation.committed:
            await _settle_settings_rollback(activation.rollback, error)
        raise


async def reset_user_permission_default(workspace: str | Path) -> None:
    """移除用户覆盖而不写无效的 null；旧用户层与项目层维持原优先级。"""
    def reset(current: dict[str, Any]) -> dict[str, Any]:
        current.pop("permission_mode", None)
        return current

    await run_session_io(update_settings, reset, workspace=workspace)


async def asave_settings(values: Mapping[str, Any], *, workspace: str | Path,
                         scope: str = "user", home: Path | None = None) -> Path:
    async with asaved_settings(values, workspace=workspace, scope=scope, home=home) as path:
        return path
