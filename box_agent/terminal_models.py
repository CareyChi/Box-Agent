"""Model and effort selection through the unchanged native provider clients."""

from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from collections.abc import Callable
from copy import copy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .agent_session import AgentSession
from .auth import (
    HostedAuthRefreshError, HostedAuthSnapshot, _jwt_expiry, _xiaohuanxiong_refresh_url,
    bind_hosted_auth, read_hosted_auth_snapshot,
)
from .config import Config, HOSTED_GATEWAY_API_KEY_PLACEHOLDER
from .llm import LLMClient, SessionBoundLLM
from .llm.base import HOSTED_AUTH_API_KEY_PLACEHOLDERS
from .llm.invocation_policy import effort_choices, native_effort_effect as _native_effect
from .llm.model_profiles import (
    ModelProfileUnavailable,
    _profile_image_input,
    _validate_model_profile,
    default_model_profile_registry_path,
)
from .llm.reasoning import REASONING_EFFORTS, is_raccoon_gateway, normalize_raccoon_thinking
from .schema import LLMProvider
from .terminal_auth import RACCOON_API_BASE, _shared_office_path, office_auth_path, terminal_model_profile_path
from .terminal_context_window import TerminalWindow, read_window_preferences, resolve_terminal_window


_OFFICE_EFFORTS = {
    "level_1": "low", "level_2": "medium", "level_3": "high", "level_4": "xhigh", "level_5": "max",
}


def _profiles() -> list[dict[str, Any]]:
    result = []
    office_registry = office_auth_path().with_name("model-profiles.json")
    seen = set()
    sources = [("native", default_model_profile_registry_path()),
               ("office", office_registry), ("terminal", terminal_model_profile_path())]
    for source, path in sources:
        resolved_path = path.resolve()
        if resolved_path in seen:
            continue
        seen.add(resolved_path)
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("version") != 1:
            raise ModelProfileUnavailable("model profile registry version is unsupported")
        profiles = payload.get("profiles")
        if not isinstance(profiles, dict):
            raise ModelProfileUnavailable("model profile registry is invalid")
        for order, (revision, raw) in enumerate(profiles.items()):
            if source == "office" and (not isinstance(raw, dict) or raw.get("provider") != "openai" or str(raw.get("apiBase") or "").rstrip("/") != RACCOON_API_BASE):
                continue
            profile = _validate_model_profile(revision, raw)
            if source == "office":
                profile.update(apiKey=HOSTED_GATEWAY_API_KEY_PLACEHOLDER, authFile=str(office_auth_path()))
            imported = raw.get("importSource") if isinstance(raw.get("importSource"), dict) else {}
            shared_import = (
                source == "terminal" and imported.get("kind") == "office"
                and Path(str(imported.get("path") or "")).resolve() == office_registry.resolve()
                and profile["authFile"] and Path(profile["authFile"]).expanduser().resolve() == office_auth_path().resolve()
            )
            profile["_catalog_priority"] = -1 if shared_import else {"native": 0, "office": 1, "terminal": 2}[source]
            profile["_catalog_created_at"] = raw.get("createdAt") if isinstance(raw.get("createdAt"), str) else ""
            profile["_catalog_order"] = order
            result.append(profile)
            if (source == "native" and resolved_path == office_registry.resolve()
                    and profile["provider"] == "openai" and profile["apiBase"] == RACCOON_API_BASE
                    and (profile["apiKey"] != HOSTED_GATEWAY_API_KEY_PLACEHOLDER
                         or profile["authFile"] != str(office_auth_path()))):
                result.append({**profile, "profileRevision": "office-shared:" + revision,
                               "apiKey": HOSTED_GATEWAY_API_KEY_PLACEHOLDER,
                               "authFile": str(office_auth_path()), "_catalog_priority": 1,
                               "_source_profile_revision": revision})
    return result


def _profile_order(profile: dict[str, Any]) -> tuple[int, str, int]:
    return profile["_catalog_priority"], profile["_catalog_created_at"], profile["_catalog_order"]


def _profile_route(profile: dict[str, Any]) -> tuple[str, ...]:
    return (profile["profileId"], profile["defaultModel"], profile["provider"],
            profile["apiBase"], profile["authFile"], profile["apiKey"])


def _client(session: AgentSession) -> LLMClient:
    llm = session.agent.llm
    return llm._delegate if isinstance(llm, SessionBoundLLM) else llm


def _local_office_route(client: LLMClient, *, include_missing: bool = False) -> bool:
    return bool(getattr(client, "api_base", None) == RACCOON_API_BASE and client.provider == LLMProvider.OPENAI
                and client.api_key.strip() in HOSTED_AUTH_API_KEY_PLACEHOLDERS and not client.auth_token.strip()
                and client.auth_file and _xiaohuanxiong_refresh_url(client.api_base)
                and _shared_office_path(client.auth_file, include_missing=include_missing))


def _local_office_client(client: LLMClient) -> bool:
    """按请求实际使用的凭据判断，不把独立导入、显式密钥或私有网关算作共享登录。"""
    if not _local_office_route(client):
        return False
    snapshot = read_hosted_auth_snapshot(client.auth_file)
    expiry = _jwt_expiry(snapshot.token)
    return bool(snapshot.refresh_token or (snapshot.token and (expiry is None or expiry > time.time())))


def uses_local_office_login(session: AgentSession) -> bool:
    return hasattr(session.agent, "llm") and _local_office_client(_client(session))


def watches_office_login(session: AgentSession) -> bool:
    """只用于决定是否检查共享凭据文件的恢复；不授权请求。"""
    return hasattr(session.agent, "llm") and _local_office_route(_client(session), include_missing=True)


def current_effort(session: AgentSession) -> str:
    """终端显示名称不改变会话绑定到原生请求的字段。"""
    level = getattr(session, "raccoon_thinking_level", None)
    if level in _OFFICE_EFFORTS and uses_local_office_login(session):
        return _OFFICE_EFFORTS[level]
    return level or getattr(session, "reasoning_effort", None) or "default"


def _require_idle(session: AgentSession) -> None:
    if session.turn_active or session.run_handle.is_active:
        raise ValueError("Finish or interrupt the current turn before changing the model or effort")


RACCOON_ROUTE_DISABLED = (
    "Raccoon automatic routing is disabled. Gateway default requires a verified non-Raccoon model. "
    "Choose a different model with /model or --model, "
    "or enable it with /config set enable_raccoon_auto_route true "
    "(box-agent settings set enable_raccoon_auto_route true)."
)


def _auto_route_enabled(session: AgentSession | None) -> bool:
    return getattr(getattr(session, "_terminal_settings", None), "enable_raccoon_auto_route", False)


def _auto_route_name(*names: str) -> bool:
    return any("raccoon" in name.casefold() for name in names)


def _auto_route_entry(entry: dict[str, Any]) -> bool:
    return _auto_route_name(entry["model_name"], entry["description"])


def raccoon_model_blocked(
    session: AgentSession, *, client: LLMClient | None = None, model: str | None = None,
) -> bool:
    """只约束官方网关模型；档案名、服务商名和能力字段不属于模型名称。"""
    if client is None:
        client = _client(session)
    if getattr(client, "api_base", None) != RACCOON_API_BASE or _auto_route_enabled(session):
        return False
    name = client.model if model is None else model
    if _auto_route_name(name):
        return True
    catalog = cached_model_catalog(client) or ()
    if not name:
        # 空 ID 不会随请求下发，必须先确认实际网关默认项；不能把目录离线视作普通模型。
        return not any(row.get("is_default") and not _auto_route_entry(row) for row in catalog)
    # 已保存 ID、显式 ID 与显示名指向同一个模型。精确 ID 的优先级与 --model 一致。
    for row in catalog:
        if row["model_name"] == name:
            return _auto_route_entry(row)
    return any(_auto_route_entry(row) and name.casefold() in (
        row["model_name"].casefold(), row["description"].casefold(),
    ) for row in catalog)


def model_options(config: Config, session: AgentSession | None = None) -> list[dict[str, Any]]:
    current = session.agent.llm.model if session is not None else config.llm.model
    provider = config.llm.provider
    active_revision = getattr(session, "_terminal_model_profile_revision", None)
    enabled = _auto_route_enabled(session)
    rows = []
    latest: dict[tuple[str, ...], dict[str, Any]] = {}
    for profile in _profiles():
        route = _profile_route(profile)
        if route not in latest or _profile_order(profile) > _profile_order(latest[route]):
            latest[route] = profile
    for profile in latest.values():
        models = dict.fromkeys([profile["defaultModel"], *profile["raccoonThinkingModels"]])
        for model in models:
            if not enabled and profile["apiBase"] == RACCOON_API_BASE and _auto_route_name(model):
                continue
            label = profile["profileId"] + (" / Office login" if "_source_profile_revision" in profile else "")
            rows.append({
                "id": model,
                "label": f"{model} ({label})",
                "provider": profile["provider"],
                "profile_revision": profile["profileRevision"],
                "profile_id": profile["profileId"],
                "selected": model == current and profile["profileRevision"] == active_revision,
            })
    blocked = (raccoon_model_blocked(session) if session is not None
               else config.llm.api_base == RACCOON_API_BASE and (not current or _auto_route_name(current)))
    if not blocked and not any(row["selected"] for row in rows):
        rows.insert(0, {
            "id": current, "label": current or "Gateway default", "provider": provider,
            "selected": True, "profile_revision": active_revision, "pinned": True,
        })
    return rows


MODEL_CATALOG_TIMEOUT = 10.0


class ModelCatalogUnavailable(ValueError):
    """目录查询失败；只有恢复非显式的默认档位时可回落。"""


def uses_model_catalog(session: AgentSession) -> bool:
    """当前客户端是托管小浣熊网关且用 Office 登录文件时，模型列表取自网关目录。"""
    client = _client(session)
    return client.api_base == RACCOON_API_BASE and bool(client.auth_file)


@dataclass(frozen=True)
class ModelRate:
    """只保留已验证的倍率，不将活动文案、时间表或账号信息带入选择器。"""

    regular: str
    sale: str | None = None
    expires_at: float = 0

    @property
    def discount(self) -> str | None:
        return self.sale if self.sale and time.time() < self.expires_at else None


def _catalog_rate(item: dict[str, Any]) -> ModelRate | None:
    """只用目录的实际倍率。活动自身的 multiplier 是折扣系数，不是最终倍率。"""
    def number(key: str) -> float | int | None:
        value = item.get(key)
        return value if type(value) in (int, float) and 0 <= value < float("inf") else None

    def label(value: float | int) -> str:
        return str(abs(value)).removesuffix(".0") + "x"

    base = number("billing_multiplier")
    actual = number("billing_effective_multiplier")
    if actual is None:
        return ModelRate(label(base)) if base is not None else None
    discounts = item.get("billing_discounts")
    if base is None or actual >= base or not isinstance(discounts, list):
        return ModelRate(label(actual))

    now = datetime.now(timezone.utc)
    timed = False
    for discount in discounts:
        if not isinstance(discount, dict) or not discount.get("end_at"):
            continue
        timed = True
        if discount.get("active") is not True:
            continue
        try:
            # 3.10 的 fromisoformat 还不识别 UTC 后缀 Z。
            start = datetime.fromisoformat(str(discount.get("start_at")).replace("Z", "+00:00"))
            end = datetime.fromisoformat(str(discount["end_at"]).replace("Z", "+00:00"))
            if start <= now < end:
                return ModelRate(label(base), label(actual), end.timestamp())
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    # 非限时价只显示实际倍率。已失效的活动不能让陈旧的优惠价继续显示。
    return ModelRate(label(base if timed else actual))


def _catalog_chat_models(payload: Any) -> list[dict[str, Any]]:
    """校验外部目录响应，保留 chat 类别全部模型与返回顺序，一个模型一行。"""
    if not isinstance(payload, dict):
        raise ValueError("Model catalog response is not an object")
    if payload.get("code") != 0:
        raise ValueError(
            f"Model catalog request failed: code={payload.get('code')}, message={payload.get('message')}"
        )
    data = payload.get("data")
    categories = data.get("categories") if isinstance(data, dict) else None
    chat = (next((item for item in categories if isinstance(item, dict) and item.get("type") == "chat"), None)
            if isinstance(categories, list) else None)
    models = chat.get("models") if isinstance(chat, dict) else None
    if not isinstance(models, list):
        raise ValueError("Model catalog response has no chat category")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in models:
        if not isinstance(item, dict):
            raise ValueError("Model catalog response has an invalid model entry")
        name, params = item.get("model_name"), item.get("params")
        labels = (item.get("display_name"), item.get("description"))
        if (not isinstance(name, str) or not name.strip() or not name.isprintable()
                or not any(isinstance(value, str) for value in labels)):
            raise ValueError("Model catalog response has an invalid model entry")
        if name in seen:
            continue
        seen.add(name)
        # 目录名称用于终端展示和显式 --model 解析；实际请求与会话仍使用原始 ID。
        description = next((value.strip() for value in labels
                            if isinstance(value, str) and value.strip() and value.isprintable()), name)
        params = params if isinstance(params, dict) else {}
        rows.append({
            "model_name": name, "description": description,
            "is_default": name == chat.get("default_model"),
            "rate": _catalog_rate(item),
            "raccoon_thinking": params.get("raccoon_thinking"),
            # 只接纳合法整数能力；0 表示未声明，不能让单个错误字段破坏整个模型列表。
            **{key: params[key] for key, minimum in (("context_window", 4), ("max_tokens", 1))
               if type(params.get(key)) is int and minimum <= params[key] <= 2_147_483_647},
        })
    return rows


async def _request_model_catalog(client: LLMClient) -> list[dict[str, Any]]:
    """经原生认证流程异步请求网关 model_catalog。"""
    headers = await client._client._auth_headers()
    if client.api_key.strip() not in HOSTED_AUTH_API_KEY_PLACEHOLDERS:
        # 非占位 API key 的路由在 SDK 请求里由 SDK 发送，这里照发。
        headers["Authorization"] = f"Bearer {client.api_key}"
    try:
        async with httpx.AsyncClient(timeout=MODEL_CATALOG_TIMEOUT) as http:
            response = await http.get(f"{client.api_base}/model_catalog", headers=headers)
    except httpx.HTTPError as exc:
        raise ValueError(f"Model catalog request failed: {exc}") from exc
    if response.status_code != 200:
        raise ValueError(f"Model catalog request failed: HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("Model catalog response is not valid JSON") from exc
    return _catalog_chat_models(payload)


def _catalog_uses_login(client: LLMClient) -> bool:
    return bool(client.auth_file and client.api_key.strip() in HOSTED_AUTH_API_KEY_PLACEHOLDERS
                and not client.auth_token.strip())


def _catalog_scope(client: LLMClient, auth: HostedAuthSnapshot | None = None) -> int:
    """只在进程内比较路由和登录快照的指纹，不把凭据附加到目录或持久化。"""
    if auth is None and _catalog_uses_login(client):
        auth = read_hosted_auth_snapshot(client.auth_file)
    return hash((client.provider, client.api_base, client.api_key, client.auth_token, client.auth_file, auth))


def cached_model_catalog(client: LLMClient) -> list[dict[str, Any]] | None:
    """同一路径可切换账号或组织。失效后不能从旧能力表或同路径的旧档案补回。"""
    transport = client._client
    catalog = getattr(transport, "_terminal_model_catalog", None)
    if catalog is not None and getattr(transport, "_terminal_catalog_scope", None) != _catalog_scope(client):
        transport._terminal_model_catalog = None
        transport.raccoon_thinking_models = {}
        return None
    return catalog


def _apply_catalog_capabilities(
    client: LLMClient, catalog: list[dict[str, Any]], *, scope: int | None = None,
) -> None:
    """实时目录整批替换能力表；撤回的模型或档位不得残留。"""
    transport = client._client
    transport._terminal_catalog_scope = _catalog_scope(client) if scope is None else scope
    transport._terminal_model_catalog = catalog
    transport.raccoon_thinking_models = {
        entry["model_name"]: normalize_raccoon_thinking(entry.get("raccoon_thinking")) for entry in catalog
    }
    # 网关默认模型不写进请求体；每次目录刷新都让选择器和请求构造共用当前默认行。
    default = next((entry["model_name"] for entry in catalog if entry.get("is_default")), None)
    if default is not None:
        transport.raccoon_thinking_models[""] = transport.raccoon_thinking_models[default]


async def _refresh_model_catalog(
    client: LLMClient, *, active: AgentSession | None = None,
) -> list[dict[str, Any]]:
    previous_scope = getattr(client._client, "_terminal_catalog_scope", None)
    cached_model_catalog(client)
    # 本次原生 OAuth 刷新会同步更新绑定；其他来源换登录时，丢弃旧请求的在途响应。
    binding = bind_hosted_auth(client.auth_file) if _catalog_uses_login(client) else None
    try:
        catalog = await _request_model_catalog(client)
    except (ValueError, httpx.HTTPError, asyncio.TimeoutError, HostedAuthRefreshError) as exc:
        cached_model_catalog(client)
        raise ModelCatalogUnavailable(str(exc)) from exc
    if binding is not None:
        current = read_hosted_auth_snapshot(client.auth_file)
        if binding.snapshot != current:
            cached_model_catalog(client)
            binding.require_unchanged(current)
    scope = _catalog_scope(client, binding.snapshot if binding is not None else None)
    _apply_catalog_capabilities(client, catalog, scope=scope)
    # 账号切换后若旧档位不再可用，只清运行时绑定，不能让发往新账号的请求继续携带旧值。
    # 预览中的隔离候选没有 active，不修改会话；同一账号的普通预览仍在确认后才改变档位。
    if active is not None and not active.turn_active and not active.run_handle.is_active:
        if _client(active) is client and (
            getattr(active, "_terminal_provider_default", False)
            or (previous_scope is not None and previous_scope != scope and active.raccoon_thinking_level is not None
                and not any(option["selected"] for option in effort_options(active)))
        ):
            set_effort(active, "default")
        _apply_current_window(active)
    return catalog


def current_window(session: AgentSession) -> TerminalWindow:
    client = _client(session)
    return resolve_terminal_window(
        session, client, cached_model_catalog(client),
        profile=bool(getattr(session, "_terminal_model_profile_revision", None)),
    )


def _apply_current_window(session: AgentSession) -> None:
    from .context_control import activate_terminal_window

    if session.session_llm is not None:
        activate_terminal_window(session, current_window(session))
        if uses_model_catalog(session):
            client = _client(session)
            # 记住本次实际采用的目录归属，含离线回退；不持有认证数据。
            session._terminal_window_scope = (
                client._client._terminal_catalog_scope
                if getattr(client._client, "_terminal_model_catalog", None) is not None
                else _catalog_scope(client)
            )


async def ensure_turn_context_window(session: AgentSession) -> None:
    """只在登录或组织变化时重查能力；首轮与重绘不重复请求，离线也不沿用旧账号的上限。"""
    if getattr(session, "_terminal_window", None) is None or not uses_model_catalog(session):
        return
    if _catalog_scope(_client(session)) != getattr(session, "_terminal_window_scope", None):
        await ensure_context_window(session)


def _discard_blocked_summary(session: AgentSession) -> None:
    """旧模型可能保留为摘要专用绑定。禁用后清除该绑定，让内核使用当前模型。"""
    summary = session.summary_llm
    if getattr(summary, "api_base", None) != RACCOON_API_BASE or _auto_route_enabled(session):
        return
    client = summary._delegate if isinstance(summary, SessionBoundLLM) else summary
    active = _client(session)
    # 启动时先应用已保存的选择再查询目录，旧模型副本可能尚无名称；只能复用同一路由的目录。
    if (active.api_base == RACCOON_API_BASE and cached_model_catalog(active) is not None
            and active._client._terminal_catalog_scope == _catalog_scope(client)):
        client = active
    if raccoon_model_blocked(session, client=client, model=summary.model):
        session.summary_llm = None


async def ensure_terminal_request_model(session: AgentSession, *, model: str | None = None) -> None:
    """请求前统一校验手动压缩和正常回合，覆盖切换凭据或开关后遗留的旧摘要模型。"""
    if not hasattr(session.agent, "llm"):
        return
    await ensure_turn_context_window(session)
    if raccoon_model_blocked(session, model=model):
        raise ValueError(RACCOON_ROUTE_DISABLED)
    _discard_blocked_summary(session)


async def ensure_context_window(session: AgentSession, *, fetch: bool = True) -> None:
    """启动、恢复会话及打开上下文面板时复用原生目录；离线使用配置，不影响问答。"""
    from .session_log import run_session_io

    if not isinstance(getattr(session, "session_llm", None), SessionBoundLLM):
        return
    client = _client(session)
    if not isinstance(client, LLMClient):
        return
    if not hasattr(session, "_terminal_window_preferences"):
        session._terminal_window_preferences = await run_session_io(read_window_preferences)
    if fetch and uses_model_catalog(session) and cached_model_catalog(client) is None:
        try:
            await asyncio.wait_for(_refresh_model_catalog(client, active=session), timeout=2.5)
            return
        except (ModelCatalogUnavailable, HostedAuthRefreshError, asyncio.TimeoutError):
            # 目录请求失败不能把上一账号的能力当作当前模型的上限。
            pass
    _apply_current_window(session)


def _visible_catalog(session: AgentSession, catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # 仅筛选视图，保留完整目录供识别别名、默认模型、上下文和档位使用。
    if _auto_route_enabled(session):
        return catalog
    return [row for row in catalog if not _auto_route_entry(row)]


async def gateway_model_options(session: AgentSession) -> list[dict[str, Any]]:
    """按网关实时目录列出模型；当前模型不在目录时单独排在最前。"""
    client = _client(session)
    catalog = await _refresh_model_catalog(client, active=session)
    current = client.model
    active_revision = getattr(session, "_terminal_model_profile_revision", None)
    provider = client.provider.value if isinstance(client.provider, LLMProvider) else client.provider
    rows = [{
        "id": entry["model_name"], "display_name": entry["description"],
        "label": (f"{entry['description']} - {entry['model_name']}"
                  if entry["description"].strip() and entry["description"] != entry["model_name"]
                  else entry["model_name"]),
        "provider": provider, "selected": entry["model_name"] == current,
        "rate": entry.get("rate"),
        "profile_revision": active_revision if entry["model_name"] == current else None,
    } for entry in _visible_catalog(session, catalog)]
    if not any(row["selected"] for row in rows) and not raccoon_model_blocked(session):
        rows.insert(0, {
            "id": current, "label": current or "Gateway default", "provider": provider,
            "selected": True, "profile_revision": active_revision, "pinned": True,
        })
    return rows


def model_completion_ids(config: Config, session: AgentSession) -> list[str]:
    """`/model` 参数补全：网关路由只用本次会话最近一次取到的目录，未取过时不补全。"""
    if uses_model_catalog(session):
        catalog = cached_model_catalog(_client(session)) or []
        return [entry["model_name"] for entry in _visible_catalog(session, catalog)]
    return [entry["id"] for entry in model_options(config, session)]


def _matching_profile(
    client: LLMClient, model: str, *, credentials: bool = True,
    profiles: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    provider = client.provider.value if isinstance(client.provider, LLMProvider) else client.provider
    matches = [p for p in (_profiles() if profiles is None else profiles)
               if p["apiBase"] == client.api_base.rstrip("/") and p["provider"] == provider
               and (not credentials or (p["authFile"] == client.auth_file and p["apiKey"] == client.api_key))
               and (p["defaultModel"] == model or model in p["raccoonThinkingModels"])]
    return max(matches, key=_profile_order) if matches else None


def _thinking_capability(client: LLMClient, *, catalog_checked: bool = False) -> dict[str, Any] | None:
    if hasattr(client._client, "_terminal_model_catalog"):
        if not catalog_checked:
            cached_model_catalog(client)
        if client._client._terminal_model_catalog is None:
            return None
        return normalize_raccoon_thinking(client._client.raccoon_thinking_models.get(client.model))
    capabilities = getattr(client._client, "raccoon_thinking_models", {})
    if client.model in capabilities:
        return normalize_raccoon_thinking(capabilities[client.model])
    if not is_raccoon_gateway(client._client):
        return None
    profile = _matching_profile(client, client.model)
    if profile is None and not client.auth_file:
        profile = _matching_profile(client, client.model, credentials=False)
    return profile["raccoonThinkingModels"].get(client.model) if profile else None


async def _ensure_office_efforts(client: LLMClient, *, active: AgentSession | None = None) -> None:
    """无头调用或首次 /effort 可能未打开过 /model，且所选模型仅在服务端目录中。"""
    if (_local_office_client(client) and cached_model_catalog(client) is None
            and _thinking_capability(client, catalog_checked=True) is None):
        await _refresh_model_catalog(client, active=active)


async def ensure_effort_catalog(session: AgentSession) -> None:
    await _ensure_office_efforts(_client(session), active=session)


def _effort_options(
    client: LLMClient, tools: list[Any], *, reasoning_effort: str | None = None,
    raccoon_thinking_level: str | None = None, local_office: bool | None = None,
) -> list[dict[str, Any]]:
    capability = _thinking_capability(client, catalog_checked=local_office is not None)
    options = effort_choices(client, tools, capability=capability,
                             reasoning_effort=reasoning_effort, raccoon_thinking_level=raccoon_thinking_level)
    if local_office is None:
        local_office = _local_office_client(client)
    if local_office:
        for item in options:
            if item["id"] in _OFFICE_EFFORTS:
                # 按原始等级映射，不能按列表下标；模型可能只声明 1、3、5 档。
                item["id"] = item["label"] = _OFFICE_EFFORTS[item["id"]]
    return options


def effort_id(choices: dict[str, dict[str, Any]], value: str | None) -> str | None:
    """旧设置和会话仍可按原始等级恢复，不能把原始等级移植到原生服务商。"""
    if value in _OFFICE_EFFORTS:
        name = _OFFICE_EFFORTS[value]
        if name in choices and choices[name]["source"] == "raccoon_catalog":
            return name
    return value


def effort_options(session: AgentSession) -> list[dict[str, Any]]:
    return _effort_options(_client(session), list(session.agent.tools.values())[:1],
                           reasoning_effort=session.reasoning_effort,
                           raccoon_thinking_level=session.raccoon_thinking_level)


def _middle_effort(choices: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """只取真实思考档位。目录已校验递增顺序；原生路由按实际请求值排除开关和重复档。"""
    levels = [row for row in choices.values() if row["source"] == "raccoon_catalog"
              and row["effective"]["raccoon_thinking_level"] in _OFFICE_EFFORTS]
    if not levels:
        native = {}
        for row in choices.values():
            effect = row["effective"]
            tier = effect.get("reasoning_effort")
            if effect.get("thinking", {}).get("type") in {"adaptive", "enabled"}:
                tier = row["id"]
            if tier in REASONING_EFFORTS[1:]:
                native.setdefault(tier, row)
        # 只支持开关的原生路由也允许显式透传 low，不把这一兼容参数当作可调等级。
        if list(native) == ["low"] and "reasoning_effort" in native["low"]["effective"]:
            return None
        levels = [native[tier] for tier in REASONING_EFFORTS[1:] if tier in native]
    return levels[len(levels) // 2] if levels else None


def _clean_effort(client: LLMClient) -> LLMClient:
    result = copy(client)
    result._client = copy(client._client)
    for owner in (result, result._client):
        for attribute in ("reasoning_effort", "raccoon_thinking_level", "_provider_default_effort"):
            owner.__dict__.pop(attribute, None)
    return result


def _bind(
    session: AgentSession, client: LLMClient, *, default_options: dict[str, dict[str, Any]] | None = None,
) -> None:
    bound = session.session_llm
    if bound is None:
        bound = session.agent.llm if isinstance(session.agent.llm, SessionBoundLLM) else SessionBoundLLM(client)
        session.session_llm = bound
    bound._reasoning_effort = session.reasoning_effort
    bound._raccoon_thinking_level = session.raccoon_thinking_level
    # 只在会话请求副本上解析默认档。偏好仍是 default，切换模型时不能继承本次中间档。
    session._terminal_provider_default = default_options is not None
    choice = _middle_effort(default_options) if default_options is not None else None
    if choice is not None:
        if choice["source"] == "raccoon_catalog":
            bound._raccoon_thinking_level = choice["effective"]["raccoon_thinking_level"]
            client._client.raccoon_thinking_models = {
                **getattr(client._client, "raccoon_thinking_models", {}), client.model: _thinking_capability(client),
            }
        else:
            bound._reasoning_effort = choice["id"]
        session.thinking_enabled = session.agent.thinking_enabled = True
    bound.bind(client)
    if default_options is not None and choice is None:
        # 切到无可调档位的路由时，不能残留上个模型为中间档打开的思考开关。
        session.thinking_enabled = session.agent.thinking_enabled = False
        bound.use_provider_default_effort()
    window = getattr(session, "_terminal_window", None)
    bound.context_window = window.window if window is not None else client.context_window
    bound.max_output_tokens = window.output_limit if window is not None else client.max_output_tokens
    session.agent.llm = bound


def _profile_client(profile: dict[str, Any], model: str, previous: LLMClient) -> LLMClient:
    client = LLMClient(
        api_key=profile["apiKey"], provider=LLMProvider(profile["provider"]),
        api_base=profile["apiBase"], model=model,
        retry_config=previous.retry_config, max_output_tokens=profile["maxTokens"],
        context_window=profile["contextWindow"] if model == profile["defaultModel"] else None,
        max_request_body_bytes=profile["maxRequestBodyBytes"], auth_file=profile["authFile"],
        timeout=profile["timeout"], image_input=_profile_image_input(profile, model, previous),
        reasoning_effort_when_disabled=profile.get("reasoningEffortWhenDisabled"),
    )
    if client.provider == LLMProvider.OPENAI and profile["authFile"]:
        client._client.raccoon_thinking_models = profile["raccoonThinkingModels"]
    return client


@dataclass(repr=False)
class PreparedModelSelection:
    """Validated candidate whose transport is borrowed until an owned route is created."""

    _session: AgentSession
    _client: LLMClient
    _previous_client: LLMClient
    _profile: dict[str, Any] | None
    _profile_revision: str | None
    _owns_transport: bool
    _receipt: dict[str, Any] = field(default_factory=dict)
    _window: TerminalWindow | None = None
    _reasoning_effort: str | None = None
    _raccoon_thinking_level: str | None = None
    _thinking_enabled: bool = False
    _default_thinking: bool = False
    _remember_default: bool = False
    _default_options: dict[str, dict[str, Any]] | None = None
    _committed: bool = False
    _closed: bool = False

    @property
    def receipt(self) -> dict[str, Any]:
        return dict(self._receipt)

    def _validate(
        self, effort: str | None, effort_explicit: bool,
        previous_selection: dict[str, str | None] | None, *, restoring_interactive: bool = False,
    ) -> None:
        session, client, old = self._session, self._client, self._previous_client
        if not restoring_interactive and raccoon_model_blocked(session, client=client):
            raise ValueError(RACCOON_ROUTE_DISABLED)
        previous_effort = session.raccoon_thinking_level or session.reasoning_effort
        requested = previous_effort if effort is None else effort
        choices = {choice["id"]: choice for choice in _effort_options(client, list(session.agent.tools.values())[:1])}
        requested = effort_id(choices, requested)
        if previous_selection is None:
            route_changed = (
                (client.model, client.provider, client.api_base, client.auth_file, client.api_key, self._profile_revision)
                != (old.model, old.provider, old.api_base, old.auth_file, old.api_key,
                    getattr(session, "_terminal_model_profile_revision", None))
            )
        else:
            previous_model = previous_selection.get("model")
            route_changed = (client.model != (old.model if previous_model is None else previous_model)
                             or self._profile_revision != previous_selection.get("profile_revision"))
        supported = requested in choices
        if requested not in (None, "default") and not supported and (effort_explicit or not route_changed):
            values = ", ".join(choices) or "no declared effort controls"
            raise ValueError(f"Effort '{requested}' is unavailable for {client.model}: {values}")
        selected = requested if supported else "default"
        self._default_thinking = getattr(session, "_terminal_default_thinking", session.thinking_enabled)
        self._remember_default = requested is not None
        self._thinking_enabled = self._default_thinking if requested is not None else session.thinking_enabled
        if not supported and (requested is not None or getattr(session, "_terminal_provider_default", False)):
            self._default_options = choices
        if supported:
            choice = choices[selected]
            if choice["source"] == "raccoon_catalog":
                self._raccoon_thinking_level = choice["effective"]["raccoon_thinking_level"]
                client._client.raccoon_thinking_models = {
                    **getattr(client._client, "raccoon_thinking_models", {}),
                    client.model: _thinking_capability(client),
                }
                self._thinking_enabled = selected != "off"
            else:
                self._reasoning_effort = selected
                self._thinking_enabled = selected != "fast"
        self._window = resolve_terminal_window(
            session, client, cached_model_catalog(client), profile=bool(self._profile_revision),
        )
        budget = getattr(session, "context_policy", {}).get("token_budget")
        effective_limit = self._window.input_limit
        if budget:
            effective_limit = min(effective_limit, budget)
        # 未知模型仍不把回退值标成模型的声明能力。
        window = self._window.window if self._window.source != "fallback" else None
        self._receipt = {
            "model": client.model, "provider": client.provider.value,
            "profile_revision": self._profile_revision,
            "context_window": window, "context_token_limit": effective_limit,
            "effort": selected, "effort_reset": bool(requested not in (None, "default") and not supported),
            "supported_efforts": ["default", *choices], "route_changed": route_changed,
            "effective": "next_request",
            "capability_source": {"config": "existing", "fallback": "unknown"}.get(
                self._window.source, self._window.source,
            ),
        }

    def _transfer_transport(self) -> None:
        if self._owns_transport:
            self._session.plugin_session.resources.cleanup.push_async_callback(self._client.aclose)
            self._owns_transport = False

    async def aclose(self) -> None:
        if self._owns_transport:
            await self._client.aclose()
            self._owns_transport = False
        self._closed = True

    def commit(self, *, before_bind: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        if self._closed or self._committed or not self._receipt:
            raise ValueError("The prepared model selection is no longer available")
        session, client, old = self._session, self._client, self._previous_client
        _require_idle(session)
        if before_bind is not None:
            before_bind(self.receipt)
        self._transfer_transport()
        if session.summary_llm is None or session.summary_llm is session.agent.llm:
            summary = SessionBoundLLM(old)
            if isinstance(session.agent.llm, SessionBoundLLM):
                summary.__dict__.update(session.agent.llm.__dict__)
            session.summary_llm = summary
            session._terminal_implicit_summary_llm = summary
        session.reasoning_effort = self._reasoning_effort
        session.raccoon_thinking_level = self._raccoon_thinking_level
        if self._remember_default:
            session._terminal_default_thinking = self._default_thinking
        session.thinking_enabled = session.agent.thinking_enabled = self._thinking_enabled
        _bind(session, client, default_options=self._default_options)
        _discard_blocked_summary(session)
        session._terminal_model_profile_revision = self._profile_revision
        from .context_control import activate_terminal_window

        assert self._window is not None
        activate_terminal_window(session, self._window)
        config = session.config
        if config is not None:
            config.llm.model = client.model
            config.llm.provider = client.provider.value
            config.llm.api_base = client.api_base
            config.llm.api_key = client.api_key
            config.llm.auth_file = client.auth_file
        self._committed = True
        return self.receipt


def _model_candidate(
    session: AgentSession, model: str | None, profile_revision: str | None,
    *, profiles: list[dict[str, Any]] | None = None,
) -> PreparedModelSelection:
    _require_idle(session)
    old = _client(session)
    unchanged = model is None and profile_revision is None
    if profiles is None:
        profiles = [] if unchanged else _profiles()
    profile = next((p for p in profiles if p["profileRevision"] == profile_revision), None) if profile_revision else None
    if profile_revision and profile is None:
        raise ModelProfileUnavailable("Requested model profile revision is unavailable")
    model = ((profile["defaultModel"] if profile else old.model) if model is None else model).strip()
    if profile is not None and model not in {profile["defaultModel"], *profile["raccoonThinkingModels"]}:
        raise ValueError(f"Model '{model}' is not declared by profile '{profile_revision}'")
    if not model and not is_raccoon_gateway(old._client):
        raise ValueError("Model must not be empty")
    if profile is None and not unchanged:
        profile = _matching_profile(old, model, profiles=profiles)
    owns_transport = False
    if profile is None:
        client = _clean_effort(old.for_model(model) if model else old)
        if not model and not unchanged:
            client.model = client._client.model = ""
            client.context_window = None
    elif (profile["apiBase"] == old.api_base.rstrip("/") and profile["provider"] == old.provider.value
          and profile["authFile"] == old.auth_file and profile["apiKey"] == old.api_key
          and profile["timeout"] == old.timeout):
        client = _clean_effort(old.for_model(model, max_output_tokens=profile["maxTokens"]))
        client.context_window = profile["contextWindow"] if model == profile["defaultModel"] else None
        image_input = _profile_image_input(profile, model, old)
        client.capabilities = {"image_input": image_input} if image_input is not None else {}
        for owner in (client, client._client):
            owner.max_request_body_bytes = profile["maxRequestBodyBytes"]
            owner.reasoning_effort_when_disabled = profile.get("reasoningEffortWhenDisabled")
        if profile["authFile"]:
            client._client.raccoon_thinking_models = profile["raccoonThinkingModels"]
    else:
        if session.plugin_session is None:
            raise ValueError("Changing provider profiles requires a managed session")
        client = _profile_client(profile, model, old)
        owns_transport = True
    # 匹配到本地档案时也保留同一网关路由的实时能力，确保确认选择时与预览一致。
    if (profile is not None and uses_model_catalog(session)
            and (client.provider, client.api_base, client.auth_file, client.api_key, client.auth_token)
            == (old.provider, old.api_base, old.auth_file, old.api_key, old.auth_token)
            and (catalog := cached_model_catalog(old)) is not None):
        _apply_catalog_capabilities(client, catalog, scope=old._client._terminal_catalog_scope)
    if profile is not None:
        client.__dict__.pop("_terminal_configured_output", None)
    revision = (getattr(session, "_terminal_model_profile_revision", None) if unchanged
                else profile["profileRevision"] if profile else None)
    return PreparedModelSelection(session, client, old, profile, revision, owns_transport)


def picker_effort_options(
    options: list[dict[str, Any]], *, enable_default_effort: bool,
) -> list[dict[str, Any]]:
    """仅控制选择器的默认项，不改动模型声明的档位与请求校验。"""
    return [{"id": "default", "label": "Provider default"}, *options] if enable_default_effort else options


def picker_effort_focus(
    options: list[dict[str, Any]], saved: str | None, *, enable_default_effort: bool,
) -> str | None:
    """确认前只解析焦点；有效偏好优先，否则复用请求层按实际能力解析的中间档。"""
    choices = {item["id"]: item for item in options}
    if saved is None:
        saved = next((item["id"] for item in options if item.get("selected")), None)
    saved = effort_id(choices, saved)
    if saved in choices or (saved == "default" and enable_default_effort):
        return saved
    if middle := _middle_effort(choices):
        return middle["id"]
    if choices.keys() == {"off"}:
        return "off"
    # 未声明真实等级的原生开关不能强选兼容用的 low。
    return "default" if enable_default_effort else None


def model_picker_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """只排选择器视图；系列沿用首次出现顺序，同版本的变体紧随基础款。"""
    families: dict[str, int] = {}
    versions: dict[tuple[str, tuple[str, ...]], int] = {}

    def key(row: dict[str, Any]) -> tuple:
        if row.get("pinned"):
            return (-1,)
        name = unicodedata.normalize("NFKC", row.get("display_name") or row["id"]).casefold().strip()
        match = re.search(r"\d+(?:[._ -]+\d+)*", name)
        # 取完整系列名而非前缀匹配；兼容 Name2、Name-2、Name v2 等写法。
        stem = name[:match.start()].rstrip(" ._-") if match else name
        if match:
            stem = re.sub(r"[ ._-]+v$", "", stem)
        family = re.sub(r"[ ._-]+", "", stem) or name
        rank = families.setdefault(family, len(families))
        # 版本按首次出现顺序归组，区分 5.1 与 5.10，不逆转目录或本机配置的偏好。
        parts = re.findall(r"\d+", match.group()) if match and stem else []
        version = tuple(p.lstrip("0") or "0" for p in parts)
        position = versions.setdefault((family, version), len(versions))
        variant = bool(match and name[match.end():].strip(" ._-"))
        return (rank, position, variant)

    return sorted(rows, key=key)


async def model_picker_efforts(
    session: AgentSession, rows: list[dict[str, Any]], *, enable_default_effort: bool = False,
    focus: dict[str, str | None] | None = None,
) -> dict[str, list[tuple[str, str]]]:
    """按原行号预览各路由档位，将传入的逐行偏好解析为焦点；不绑定到会话。"""
    client = _client(session)
    tools = list(session.agent.tools.values())[:1]
    gateway = uses_model_catalog(session)
    if gateway:
        # 同一路由每次预览只校验一次目录身份，不按行读取登录文件。
        cached_model_catalog(client)
    local_office = gateway and uses_local_office_login(session)
    profiles = [] if gateway else _profiles()
    choices = {}
    for index, row in enumerate(rows):
        if row["selected"]:
            options = effort_options(session)
        elif gateway:
            # 目录已一次性取回，借用当前传输的模型视图，不逐行创建连接或读档案。
            options = _effort_options(client.for_model(row["id"]), tools, local_office=local_office)
        else:
            try:
                candidate = _model_candidate(session, row["id"], row.get("profile_revision"), profiles=profiles)
            except ValueError:
                # 不可用的路由不能阻止打开列表，选中确认时仍由原有校验给出具体错误。
                continue
            try:
                options = _effort_options(candidate._client, tools)
            finally:
                await candidate.aclose()
        if options:
            if focus is not None:
                focus[str(index)] = picker_effort_focus(
                    options, focus.get(str(index)), enable_default_effort=enable_default_effort,
                )
            visible = picker_effort_options(options, enable_default_effort=enable_default_effort)
            choices[str(index)] = [(item["id"], item["label"]) for item in visible]
    return choices


def _catalog_model_id(catalog: list[dict[str, Any]], name: str) -> str:
    """精确 ID 优先；重名时不按目录顺序猜测。"""
    if any(row["model_name"] == name for row in catalog):
        return name
    matches = [row["model_name"] for row in catalog if row["description"].casefold() == name.casefold()]
    if len(matches) > 1:
        raise ValueError(f"Model name '{name}' is ambiguous; specify a model ID: {', '.join(matches)}")
    # 保留原先可直接传入未在目录中列出的模型 ID 的行为。
    return matches[0] if matches else name


async def _cli_model_candidate(
    session: AgentSession, model: str, profile_revision: str | None,
) -> PreparedModelSelection:
    """只将显式 --model 当作可能的正式名；设置和会话里保存的 ID 不做反查。"""
    profiles = _profiles()
    name = model.strip()
    # 已知原始 ID 仍可在目录离线时直接选用；显式 effort 的能力校验不变。
    if profile_revision:
        profile = next((p for p in profiles if p["profileRevision"] == profile_revision), None)
        direct = (not profile or profile["apiBase"] != RACCOON_API_BASE
                  or name == profile["defaultModel"] or name in profile["raccoonThinkingModels"])
    else:
        current = _client(session)
        direct = (current.api_base != RACCOON_API_BASE
                  or _matching_profile(current, name, profiles=profiles) is not None)
    if direct or name.startswith("sn-"):
        return _model_candidate(session, name, profile_revision, profiles=profiles)
    # 指定档案时应按目标登录态查目录，而不是拿当前路由的名字匹配另一个账号。
    route = _model_candidate(session, None if profile_revision else name, profile_revision, profiles=profiles)
    try:
        client = route._client
        if raccoon_model_blocked(session, client=client, model=name):
            raise ValueError(RACCOON_ROUTE_DISABLED)
        catalog = None
        if _local_office_client(client):
            catalog = cached_model_catalog(client)
            if catalog is None:
                catalog = await _refresh_model_catalog(client)
            name = _catalog_model_id(catalog, name)
        if name == client.model:
            return route
        # 名称解析后重新匹配模型档案，不能沿用临时模型的上下文、图片能力或档位。
        candidate = _model_candidate(session, name, profile_revision, profiles=profiles)
        if catalog is not None:
            _apply_catalog_capabilities(candidate._client, catalog, scope=client._client._terminal_catalog_scope)
    except BaseException:
        await route.aclose()
        raise
    await route.aclose()
    return candidate


async def prepare_model_selection(
    session: AgentSession, model: str | None = None, *, profile_revision: str | None = None,
    effort: str | None = None, effort_explicit: bool = False,
    previous_selection: dict[str, str | None] | None = None, model_explicit: bool = False,
    restoring_interactive: bool = False,
) -> PreparedModelSelection:
    """Prepare a complete model/effort choice without changing the active session."""
    if model_explicit and model:
        prepared = await _cli_model_candidate(session, model, profile_revision)
    else:
        prepared = _model_candidate(session, model, profile_revision)
    try:
        client = prepared._client
        if (not restoring_interactive and not client.model and client.api_base == RACCOON_API_BASE
                and client.auth_file and not _auto_route_enabled(session) and cached_model_catalog(client) is None):
            try:
                await _refresh_model_catalog(client)
            except ModelCatalogUnavailable as exc:
                raise ValueError(RACCOON_ROUTE_DISABLED) from exc
        if effort not in (None, "default"):
            await _ensure_office_efforts(client)
        prepared._validate(effort, effort_explicit, previous_selection, restoring_interactive=restoring_interactive)
    except BaseException:
        await prepared.aclose()
        raise
    return prepared


def commit_model_selection(
    session: AgentSession, prepared: PreparedModelSelection, *,
    before_bind: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    if prepared._session is not session:
        raise ValueError("The model selection belongs to another session")
    return prepared.commit(before_bind=before_bind)


def set_model(
    session: AgentSession, model: str | None = None, *, profile_revision: str | None = None,
    before_bind: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Change the next request, keeping transport identity and session history."""
    prepared = _model_candidate(session, model, profile_revision)
    try:
        prepared._validate(None, False, None)
        return prepared.commit(before_bind=before_bind)
    except BaseException:
        # This synchronous compatibility API retains rejected new transports
        # with the native session owner, as it did before prepared selections.
        prepared._transfer_transport()
        raise


def set_effort(
    session: AgentSession, effort: str, *, warn_unsupported: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    _require_idle(session)
    if not hasattr(session, "_terminal_default_thinking"):
        session._terminal_default_thinking = session.thinking_enabled
    client = _clean_effort(_client(session))
    choices = {choice["id"]: choice for choice in effort_options(session)}
    requested = effort
    effort = effort_id(choices, requested)
    if effort != "default" and effort not in choices:
        values = ", ".join(choices) or "no declared effort controls"
        if warn_unsupported is None:
            raise ValueError(f"Effort '{effort}' is unavailable for {client.model}: {values}")
        if uses_model_catalog(session) and _thinking_capability(client) is None:
            raise ModelCatalogUnavailable(
                f"Cannot verify effort {requested[:80]!r} for model {client.model or 'gateway default'!r}: "
                "model catalog has no valid effort metadata."
            )
        choice = _middle_effort(choices)
        actual = "service default (no adjustable reasoning levels)"
        if choice is not None:
            actual = choice["id"]
            wire = choice["effective"].get("reasoning_effort")
            if wire and wire != actual:
                actual += f" (request: {wire})"
        warn_unsupported(f"Unsupported effort {requested[:80]!r} for model {client.model or 'gateway default'!r}. "
                         f"Supported efforts: {values}. Using default effort: {actual} for this task.")
        effort = "default"
    if effort == "default":
        session.reasoning_effort = None
        session.raccoon_thinking_level = None
        session.thinking_enabled = session.agent.thinking_enabled = session._terminal_default_thinking
        _bind(session, client, default_options=choices)
        return {"effort": "default", "effective": "provider_default"}
    choice = choices[effort]
    if choice["source"] == "raccoon_catalog":
        capability = _thinking_capability(client)
        client._client.raccoon_thinking_models = {
            **getattr(client._client, "raccoon_thinking_models", {}), client.model: capability,
        }
        session.raccoon_thinking_level = choice["effective"]["raccoon_thinking_level"]
        session.reasoning_effort = None
        enabled = effort != "off"
    else:
        session.reasoning_effort = effort
        session.raccoon_thinking_level = None
        enabled = effort != "fast"
    session.thinking_enabled = enabled
    session.agent.thinking_enabled = enabled
    _bind(session, client)
    return {"effort": effort, "effective": choice["effective"], "source": choice["source"]}
