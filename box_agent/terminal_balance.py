"""本机 Office 登录的积分快照。只在交互终端的生命周期内刷新，不写入设置或会话。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from time import monotonic
from urllib.parse import urljoin

import httpx

from . import terminal_models
from .agent_session import AgentSession
from .auth import bearer_auth_headers, read_hosted_auth_snapshot
from .terminal_auth import RACCOON_API_BASE


_BALANCE = urljoin(RACCOON_API_BASE, "/api/web/points/v1/balance")
_TIMEOUT = 3.0
_POLL_SECONDS = 30.0
_CHECK_LOGIN_SECONDS = 2.0


async def _fetch(session: AgentSession, scope: int) -> int | None:
    """只使用本机共享登录的访问令牌；不沿用环境变量、刷新登录或跟随跳转。"""
    if not terminal_models.uses_local_office_login(session):
        return None
    client = terminal_models._client(session)
    auth = read_hosted_auth_snapshot(client.auth_file)
    if (terminal_models._catalog_scope(client, auth) != scope or not auth.token
            or not auth.token.isascii() or not auth.token.isprintable()
            or (auth.office_identity not in ("", "personal") and not auth.org_code)):
        return None
    headers = bearer_auth_headers(auth.token, url=_BALANCE)
    if not headers:
        return None
    if auth.org_code:
        headers["X-Org-Code"] = auth.org_code
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as http:
            response = await asyncio.wait_for(http.get(_BALANCE, headers=headers), timeout=_TIMEOUT)
            if response.status_code != 200:
                return None
            result = response.json()
    except (asyncio.TimeoutError, httpx.HTTPError, OSError, ValueError):
        return None
    if not isinstance(result, dict) or result.get("code") != 0:
        return None
    data = result.get("data")
    points = data.get("available_points") if isinstance(data, dict) else None
    return points if type(points) is int and points >= 0 else None


class OfficeBalance:
    """每会话只允许一个在途查询。重绘只读 label，不触发凭据或网络访问。"""

    def __init__(self, session: AgentSession, on_update: Callable[[], None]):
        self._session = session
        self._on_update = on_update
        self._scope: int | None = None
        self._watch_login = False
        self._refresh = asyncio.Event()
        self.label: str | None = None

    def _show(self, value: str | None) -> None:
        if value != self.label:
            self.label = value
            self._on_update()

    def sync(self, *, force: bool = False) -> None:
        """切换账号、组织或模型路由时，先清除上个账号的数值。"""
        scope = (terminal_models._catalog_scope(terminal_models._client(self._session))
                 if terminal_models.uses_local_office_login(self._session) else None)
        watch = scope is not None or terminal_models.watches_office_login(self._session)
        if self._scope != scope or self._watch_login != watch:
            self._scope = scope
            self._watch_login = watch
            self._show("—" if scope is not None else None)
            force = True
        if force:
            self._refresh.set()

    async def _watch(self) -> None:
        due = 0.0
        while not self._closing:
            scope = self._scope
            if scope is not None and (self._refresh.is_set() or monotonic() >= due):
                self._refresh.clear()
                points = await _fetch(self._session, scope)
                if self._closing:
                    return
                self.sync()
                if self._scope == scope:
                    self._show(str(points) if points is not None else "—")
                due = monotonic() + _POLL_SECONDS
                continue
            self._refresh.clear()
            # 登录轮换时凭据可能暂时为空；仅共享登录路由继续检查文件，不发未授权请求。
            try:
                await asyncio.wait_for(self._refresh.wait(), _CHECK_LOGIN_SECONDS if self._watch_login else None)
            except asyncio.TimeoutError:
                self.sync()

    async def __aenter__(self) -> OfficeBalance:
        self._closing = False
        self.sync()
        self._task = asyncio.create_task(self._watch())
        return self

    async def __aexit__(self, *exc) -> None:
        # Python 3.10 的 wait_for 在内层任务同时完成时可能吞掉取消，不能仅靠 cancel 退出。
        self._closing = True
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
