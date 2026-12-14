"""终端自动压缩总窗口：能力上限、当前档位和逐模型的用户偏好。"""

from __future__ import annotations

from copy import copy
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any

from .cli_settings import SettingsActivation, _settle_settings_rollback
from .config import LLMConfig, OUTPUT_RESERVE_CAP_TOKENS, derive_context_token_limit
from .session_log import run_session_io
from .settings_store import read_settings_file, settings_path, update_settings


_STEP = 100_000
_DEFAULT = 400_000
_PREFERENCES = "autocompactWindows"


@dataclass(frozen=True)
class TerminalWindow:
    key: str
    maximum: int
    source: str
    output_limit: int
    selection: int | None

    @property
    def window(self) -> int:
        return self.selection or min(_DEFAULT, self.maximum)

    @property
    def input_limit(self) -> int:
        return derive_context_token_limit(self.window, self.output_limit)

    def options(self) -> dict[str, Any]:
        return {
            "window": self.window,
            "maximum": self.maximum,
            "default": min(_DEFAULT, self.maximum),
            "choices": [*range(_STEP, self.maximum, _STEP), self.maximum],
            "source": self.source,
            "custom": self.selection is not None,
        }


def _preferences(raw: dict[str, Any]) -> dict[str, int]:
    values = raw.get(_PREFERENCES, {})
    if not isinstance(values, dict) or any(type(value) is not int or value <= 0 for value in values.values()):
        raise ValueError("autocompactWindows must map model keys to positive token counts")
    return dict(values)


def read_window_preferences() -> dict[str, int]:
    return _preferences(read_settings_file(settings_path(".", scope="user")))


def resolve_terminal_window(
    session: Any, client: Any, catalog: list[dict[str, Any]] | None, *, profile: bool,
) -> TerminalWindow:
    """目录以原始模型 ID 匹配；显示名、认证令牌、档案修订号不参与偏好键。"""
    model = client.model
    entry = next((item for item in catalog or ()
                  if (item["model_name"] == model if model else item.get("is_default"))), {})
    provider = getattr(client.provider, "value", client.provider)
    route = [provider, client.api_base.rstrip("/"), model or entry.get("model_name", "")]
    key = sha256(json.dumps(route, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    maximum = entry.get("context_window")
    if maximum is not None:
        source = "catalog"
    elif client.context_window is not None:
        maximum = client.context_window
        source = "profile" if profile else "config"
    else:
        # for_model 在跨模型时清空声明；不能从上一个模型当前生效的会话配置反推上限。
        base = getattr(session, "_terminal_base_client", None)
        same_model = base and (base.provider, base.api_base, base.model) == (client.provider, client.api_base, model)
        declared = base.context_window if same_model else None
        maximum = declared or LLMConfig().context_window
        source = "config" if declared else "fallback"
    # 输出能力独立于总窗口，只收紧已配置的输出上限，不把网关的最大输出额外扣作预留。
    output = getattr(client, "_terminal_configured_output", client.max_output_tokens)
    if entry.get("max_tokens"):
        output = min(output, entry["max_tokens"])
    if min(output, OUTPUT_RESERVE_CAP_TOKENS) + 1 >= maximum:
        output = min(output, maximum // 2)
    preference = getattr(session, "_terminal_window_preferences", {}).get(key)
    selection = None
    if preference is not None:
        selection = maximum if preference >= maximum else (preference // _STEP * _STEP or None)
    return TerminalWindow(key, maximum, source, output, selection)


def bind_terminal_window(session: Any, window: TerminalWindow) -> None:
    """会话句柄接收所选总窗口；原始客户端保留配置声明，供重新选择和回退。"""
    bound = session.session_llm
    client = bound._delegate
    if client.max_output_tokens != window.output_limit:
        # 独立请求视图，不影响原始路由、其他会话、摘要客户端或下一模型的配置。
        limited = copy(client)
        limited._client = copy(client._client)
        limited._terminal_configured_output = getattr(client, "_terminal_configured_output", client.max_output_tokens)
        limited.max_output_tokens = limited._client.max_output_tokens = window.output_limit
        bound.bind(limited)
    bound.context_window = window.window
    bound.max_output_tokens = window.output_limit
    if session.config is not None:
        session.config.llm.context_window = window.window
        session.config.llm.max_output_tokens = window.output_limit
    session._terminal_window = window


async def persist_window(session: Any, current: TerminalWindow, value: int | None, activate) -> None:
    """原子合并最新用户设置；写入期间取消或模型改变时不覆盖并发写入。"""
    activation = SettingsActivation()
    preferences: dict[str, int] = {}

    def update(raw: dict[str, Any]) -> dict[str, Any]:
        nonlocal preferences
        preferences = _preferences(raw)
        if value is None:
            preferences.pop(current.key, None)
        else:
            preferences[current.key] = value
        if preferences:
            raw[_PREFERENCES] = preferences
        else:
            raw.pop(_PREFERENCES, None)
        return raw

    def save() -> None:
        activation.written = update_settings(update, workspace=".", scope="user")

    try:
        await run_session_io(save)
        activate()
        session._terminal_window_preferences = preferences
        activation.commit()
    except BaseException as error:
        if activation.written is not None and not activation.committed:
            await _settle_settings_rollback(activation.rollback, error)
        raise
