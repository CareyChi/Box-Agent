"""本机 Office 登录的积分快照。只在交互终端的生命周期内刷新，不写入设置或会话。"""

from __future__ import annotations

import asyncio
from asyncio import get_running_loop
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
_POINTS_ANIMATION_SECONDS = 0.36
_POINTS_FRAME_SECONDS = 1 / 30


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
    """余额、会话积分分别只允许一个在途查询。重绘只读快照，不触发凭据或网络访问。"""

    def __init__(
        self, session: AgentSession, on_update: Callable[[], None], *, session_id: str = "",
        animate_consumed: bool = True,
    ):
        self._session = session
        self._session_id = session_id
        self._settling = False
        self._on_update = on_update
        self._scope: int | None = None
        self._watch_login = False
        self._refresh = asyncio.Event()
        self._session_refresh = asyncio.Event()
        self._animate_consumed = animate_consumed
        self._settled_points: int | None = None
        self._shown_points: int | None = None
        self._points_frame: asyncio.TimerHandle | None = None
        self.label: str | None = None
        self.consumed_label: str | None = None

    @property
    def account_snapshot(self) -> tuple[int, str] | None:
        if self._scope is not None and self.label is not None:
            return self._scope, self.label
        return None

    def restore_account(self, snapshot: tuple[int, str]) -> None:
        """仅沿用同一账号的余额；会话用量仍由本会话独立查询。"""
        scope, label = snapshot
        if scope == self._scope:
            self._show(label, self.consumed_label)

    def _show(self, value: str | None, consumed: str | None) -> None:
        if value != self.label or consumed != self.consumed_label:
            self.label, self.consumed_label = value, consumed
            self._on_update()

    def _cancel_points_animation(self) -> None:
        if self._points_frame is not None:
            self._points_frame.cancel()
            self._points_frame = None

    def _show_points(self, points: int) -> None:
        self._shown_points = points
        self._show(self.label, str(points))

    def _accept_points(self, points: int) -> None:
        previous = self._settled_points
        if points == previous:
            return
        self._cancel_points_animation()
        self._settled_points = points
        start = self._shown_points
        if not self._animate_consumed or previous is None or points < previous or start is None:
            self._show_points(points)
            return

        loop = get_running_loop()
        started = loop.time()
        ends = started + _POINTS_ANIMATION_SECONDS

        def frame(final: bool = False) -> None:
            self._points_frame = None
            now = loop.time()
            if final or now >= ends:
                self._show_points(points)
                return
            t = (now - started) / _POINTS_ANIMATION_SECONDS
            # 前半段恒加速，后半段恒减速；用整数插值避免大积分因浮点舍入丢失精度。
            eased = 2 * t * t if t < 0.5 else 1 - 2 * (1 - t) ** 2
            num, den = eased.as_integer_ratio()
            next_frame = min(ends, now + _POINTS_FRAME_SECONDS)
            self._points_frame = loop.call_at(next_frame, frame, next_frame == ends)
            self._show_points(start + (points - start) * num // den)

        self._points_frame = loop.call_later(_POINTS_FRAME_SECONDS, frame)

    def sync(self, *, force: bool = False) -> None:
        """切换账号、组织或模型路由时，先清除上个账号的数值。"""
        scope = (terminal_models._catalog_scope(terminal_models._client(self._session))
                 if terminal_models.uses_local_office_login(self._session) else None)
        watch = scope is not None or terminal_models.watches_office_login(self._session)
        changed = self._scope != scope or self._watch_login != watch
        if changed:
            self._cancel_points_animation()
            self._settled_points = self._shown_points = None
            self._scope = scope
            self._watch_login = watch
            placeholder = "—" if scope is not None else None
            self._show(placeholder, placeholder if self._session_id else None)
        if changed or force:
            self._settling = force
            self._refresh.set()
            self._session_refresh.set()

    async def _watch(self) -> None:
        due = 0.0
        while not self._closing:
            scope = self._scope
            now = monotonic()
            if scope is not None and (self._refresh.is_set() or now >= due):
                self._refresh.clear()
                due = now + _POLL_SECONDS
                points = await _fetch(self._session, scope)
                if self._closing:
                    return
                self.sync()
                if self._scope == scope and not self._refresh.is_set():
                    self._show(str(points) if points is not None else "—", self.consumed_label)
                continue
            self._refresh.clear()
            # 登录轮换时凭据可能暂时为空；仅共享登录路由继续检查文件，不发未授权请求。
            timeout = _CHECK_LOGIN_SECONDS if self._watch_login else None
            if scope is not None:
                timeout = min(_CHECK_LOGIN_SECONDS, due - now)
            try:
                await asyncio.wait_for(self._refresh.wait(), timeout)
            except asyncio.TimeoutError:
                self.sync()

    async def _watch_consumed(self) -> None:
        """会话查询不等账户余额；补查不推迟常规轮询，同一查询期间的唤醒合并为一次。"""
        due = 0.0
        retry = float("inf")
        delays = iter(())
        while not self._closing:
            scope = self._scope
            if scope is None:
                # 登录状态由余额任务统一检查，恢复时同步唤醒。
                self._session_refresh.clear()
                await self._session_refresh.wait()
                continue
            now = monotonic()
            if self._session_refresh.is_set():
                self._session_refresh.clear()
                delays = iter(_SETTLEMENT_DELAYS if self._settling else ())
                self._settling = False
                due = now
            timeout = min(due, retry) - now
            if timeout > 0:
                try:
                    await asyncio.wait_for(self._session_refresh.wait(), timeout)
                except asyncio.TimeoutError:
                    pass
                continue
            if now >= due:
                due = now + _POLL_SECONDS
            retry = now + next(delays, float("inf"))
            consumed = await _fetch_consumed(self._session, scope, self._session_id)
            if self._closing:
                return
            self.sync()
            if self._scope != scope or self._session_refresh.is_set():
                continue
            # 只接受本会话的累计结算值。暂未结算或请求失败时，保留上一次有效值。
            if consumed is not None:
                self._accept_points(consumed)

    async def __aenter__(self) -> OfficeBalance:
        self._closing = False
        self.sync()
        self._task = asyncio.create_task(self._watch())
        self._session_task = asyncio.create_task(self._watch_consumed()) if self._session_id else None
        return self

    async def __aexit__(self, *exc) -> None:
        # Python 3.10 的 wait_for 在内层任务同时完成时可能吞掉取消，不能仅靠 cancel 退出。
        self._closing = True
        self._cancel_points_animation()
        tasks = [self._task]
        if self._session_task is not None:
            tasks.append(self._session_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
