"""交互终端欢迎区使用的模型与套餐快照；不改变请求参数或登录态。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

import httpx

from . import terminal_models
from .agent_session import AgentSession
from .auth import bearer_auth_headers, read_hosted_auth_snapshot
from .terminal_auth import RACCOON_API_BASE


_USER_INFO = urljoin(RACCOON_API_BASE, "/api/web/auth/v1/user_info")
_MODEL_CATALOG = f"{RACCOON_API_BASE}/model_catalog"
_LOOKUP_TIMEOUT = 1.5


def _plan_name(user: dict[str, Any], identity: str) -> str | None:
    """只返回 Office「当前方案」的固定名称，不展示组织、学校或用户资料。"""
    active = user.get("office_identity") or identity or "personal"
    if identity and active != identity:
        return None
    if active != "personal":
        orgs = user.get("orgs")
        if (isinstance(active, str) and isinstance(orgs, list)
                and any(isinstance(org, dict) and org.get("code") == active for org in orgs)):
            return "Enterprise Standard"
        return None
    if user.get("is_office_university_applied") is True:
        return "Education"
    pro = user.get("pro_office_enabled")
    if isinstance(pro, bool):
        return "Personal Pro" if pro else "Personal Free"
    return None


async def _get(http: httpx.AsyncClient, url: str) -> dict[str, Any] | None:
    # 两项展示信息互不依赖。各自限时，任一失败都不影响另一项或阻塞启动。
    try:
        response = await asyncio.wait_for(http.get(url), timeout=_LOOKUP_TIMEOUT)
        if response.status_code != 200:
            return None
        payload = response.json()
    except (asyncio.TimeoutError, httpx.HTTPError, OSError, ValueError):
        return None
    if isinstance(payload, dict) and payload.get("code") == 0 and isinstance(payload.get("data"), dict):
        return payload
    return None


def _catalog_names(catalog: list[dict[str, Any]]) -> dict[str, str]:
    names = {entry["model_name"]: entry["description"] for entry in catalog}
    for entry in catalog:
        if entry.get("is_default"):
            # 空 ID 表示网关代选，不把目录中第一项当作默认模型。
            names[""] = entry["description"]
            break
    return names


async def _model_names(http: httpx.AsyncClient, catalog: list[dict[str, Any]] | None) -> dict[str, str]:
    if catalog is None:
        payload = await _get(http, _MODEL_CATALOG)
        if payload is None:
            return {}
        try:
            catalog = terminal_models._catalog_chat_models(payload)
        except ValueError:
            return {}
    return _catalog_names(catalog)


@dataclass(frozen=True)
class WelcomeInfo:
    """在本次欢迎区内复用名称，不持有登录令牌或完整用户资料。"""

    plan: str | None = None
    names: dict[str, str] = field(default_factory=dict)
    login: int | None = field(default=None, repr=False)

    def is_current(self, session: AgentSession) -> bool:
        if not terminal_models.uses_local_office_login(session):
            return self.login is None
        return self.login == terminal_models._catalog_scope(terminal_models._client(session))

    def labels(self, session: AgentSession) -> tuple[str, str, str]:
        model, provider = session.config.llm.model, session.config.llm.provider
        effort = terminal_models.current_effort(session)
        fallback = model or "Gateway default"
        if self.login is None or not self.is_current(session):
            return fallback, effort, provider
        # /model 可能刚拉到新目录，已撤下的名称也不从启动快照复活。
        catalog = terminal_models.cached_model_catalog(terminal_models._client(session))
        names = self.names if catalog is None else _catalog_names(catalog)
        return names.get(model, fallback), effort, self.plan or provider


async def welcome_info(session: AgentSession) -> WelcomeInfo:
    """仅本机 Office 登录在官方站点取一次展示信息，不对自定义服务发送账号请求。"""
    if not terminal_models.uses_local_office_login(session):
        return WelcomeInfo()
    client = terminal_models._client(session)
    auth = read_hosted_auth_snapshot(client.auth_file)
    login = terminal_models._catalog_scope(client, auth)
    # 与模型请求共用认证边界；展示查询不主动刷新凭据，也不使用环境变量里的令牌。
    headers = bearer_auth_headers(auth.token, url=RACCOON_API_BASE)
    if not headers or not auth.token.isascii() or not auth.token.isprintable():
        return WelcomeInfo(login=login)
    if auth.org_code:
        headers["X-Org-Code"] = auth.org_code
    catalog = terminal_models.cached_model_catalog(client)
    try:
        async with httpx.AsyncClient(headers=headers, timeout=_LOOKUP_TIMEOUT, follow_redirects=False) as http:
            user, names = await asyncio.gather(_get(http, _USER_INFO), _model_names(http, catalog))
    except (httpx.HTTPError, OSError, ValueError):
        return WelcomeInfo(login=login)
    plan = _plan_name(user["data"], auth.office_identity) if user else None
    return WelcomeInfo(plan, names, login)
