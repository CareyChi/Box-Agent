"""本机 Office 登录的积分快照。只在交互终端的生命周期内刷新，不写入设置或会话。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from time import monotonic
from urllib.parse import quote, urljoin

import httpx

from . import terminal_models
from .agent_session import AgentSession
from .auth import bearer_auth_headers, read_hosted_auth_snapshot
from .terminal_auth import RACCOON_API_BASE


_BALANCE = urljoin(RACCOON_API_BASE, "/api/web/points/v1/balance")
_SESSIONS = urljoin(RACCOON_API_BASE, "/api/web/desktop/v1/sessions/")
_TIMEOUT = 3.0
_POLL_SECONDS = 30.0
_CHECK_LOGIN_SECONDS = 2.0
# 刚结束时可能仍返回上轮的 settled 总数；额外补查两次，之后恢复普通轮询。
_SETTLEMENT_DELAYS = (4.0, 8.0)


async def _fetch_data(session: AgentSession, scope: int, url: str) -> dict | None:
    """只使用本机共享登录的访问令牌；不沿用环境变量、刷新登录或跟随跳转。"""
    if not terminal_models.uses_local_office_login(session):
        return None
    client = terminal_models._client(session)
    auth = read_hosted_auth_snapshot(client.auth_file)
    if (terminal_models._catalog_scope(client, auth) != scope or not auth.token
            or not auth.token.isascii() or not auth.token.isprintable()
            or (auth.office_identity not in ("", "personal") and not auth.org_code)):
        return None
    headers = bearer_auth_headers(auth.token, url=url)
    if not headers:
        return None
    if auth.org_code:
        headers["X-Org-Code"] = auth.org_code
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as http:
            response = await asyncio.wait_for(http.get(url, headers=headers), timeout=_TIMEOUT)
            if response.status_code != 200:
                return None
            result = response.json()
    except (asyncio.TimeoutError, httpx.HTTPError, OSError, ValueError):
        return None
    if not isinstance(result, dict) or type(result.get("code")) is not int or result["code"] != 0:
        return None
    data = result.get("data")
    return data if isinstance(data, dict) else None


async def _fetch(session: AgentSession, scope: int) -> int | None:
    data = await _fetch_data(session, scope, _BALANCE)
    points = data.get("available_points") if data else None
    return points if type(points) is int and points >= 0 else None


async def _fetch_consumed(session: AgentSession, scope: int, session_id: str) -> int | None:
    # 会话 ID 来自命令行或历史会话，只能占一个路径段。
    if not session_id.strip() or session_id in (".", ".."):
        return None
    url = _SESSIONS + quote(session_id, safe="") + "/points-consumed"
    data = await _fetch_data(session, scope, url)
    if not data or data.get("status") != "settled":
        return None
    points = data.get("total_points_consumed")
    return points if type(points) is int and points >= 0 else None


class OfficeBalance:
    """每会话只允许一个在途查询。重绘只读 label，不触发凭据或网络访问。"""

    def __init__(self, session: AgentSession, on_update: Callable[[], None], *, session_id: str = ""):
        self._session = session
        self._session_id = session_id
        self._settling = False
        self._on_update = on_update
        self._scope: int | None = None
        self._watch_login = False
        self._refresh = asyncio.Event()
        self.label: str | None = None
        self.consumed_label: str | None = None

    def _show(self, value: str | None, consumed: str | None) -> None:
        if value != self.label or consumed != self.consumed_label:
            self.label, self.consumed_label = value, consumed
            self._on_update()

    def sync(self, *, force: bool = False) -> None:
        """切换账号、组织或模型路由时，先清除上个账号的数值。"""
        scope = (terminal_models._catalog_scope(terminal_models._client(self._session))
                 if terminal_models.uses_local_office_login(self._session) else None)
        watch = scope is not None or terminal_models.watches_office_login(self._session)
        if self._scope != scope or self._watch_login != watch:
            self._scope = scope
            self._watch_login = watch
            placeholder = "—" if scope is not None else None
            self._show(placeholder, placeholder if self._session_id else None)
            self._settling = False
            self._refresh.set()
        if force:
            self._settling = True
            self._refresh.set()

    async def _watch(self) -> None:
        due = 0.0
        retry = float("inf")
        delays = iter(())
        while not self._closing:
            scope = self._scope
            now = monotonic()
            refresh = self._refresh.is_set() or now >= due
            if scope is not None and (refresh or now >= retry):
                if refresh:
                    self._refresh.clear()
                    delays = iter(_SETTLEMENT_DELAYS if self._settling else ())
                    self._settling = False
                    points = await _fetch(self._session, scope)
                    if self._closing:
                        return
                    self.sync()
                    if self._scope != scope or self._refresh.is_set():
                        continue
                    self._show(str(points) if points is not None else "—", self.consumed_label)
                    due = monotonic() + _POLL_SECONDS
                if self._session_id:
                    consumed = await _fetch_consumed(self._session, scope, self._session_id)
                    if self._closing:
                        return
                    self.sync()
                    if self._scope != scope or self._refresh.is_set():
                        continue
                    # 服务端直接返回整个会话的已结算数，不能按请求相加或用账户余额差代替。
                    self._show(self.label, str(consumed) if consumed is not None else "—")
                    retry = monotonic() + next(delays, float("inf"))
                continue
            self._refresh.clear()
            # 登录轮换时凭据可能暂时为空；仅共享登录路由继续检查文件，不发未授权请求。
            timeout = _CHECK_LOGIN_SECONDS if self._watch_login else None
            if scope is not None:
                timeout = min(_CHECK_LOGIN_SECONDS, due - now, retry - now)
            try:
                await asyncio.wait_for(self._refresh.wait(), timeout)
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
