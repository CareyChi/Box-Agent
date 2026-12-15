"""会话积分与余额独立计时，不依赖输入、重绘或下一回合。"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from box_agent import terminal_balance
from box_agent.terminal_balance import OfficeBalance
from tests.test_cli_m4_runtime import interactive_loop
from tests.test_terminal_balance import _consumed, _mock_http, _response, _until, office


@pytest.mark.asyncio
async def test_session_polls_while_balance_is_still_in_flight(office, monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()
    sessions = []

    async def respond(request):
        if request.url.path.endswith("/balance"):
            started.set()
            await release.wait()
            return _response(800)
        sessions.append(request.url.path)
        return _consumed(7 if len(sessions) == 1 else 11)

    _mock_http(monkeypatch, respond)
    monkeypatch.setattr(terminal_balance, "_POLL_SECONDS", 0.05)
    async with OfficeBalance(office, lambda: None, session_id="current") as balance:
        await asyncio.wait_for(started.wait(), 2)
        await _until(lambda: balance.consumed_label == "11")
        assert balance.label == "—" and len(sessions) >= 2
        assert set(sessions) == {"/api/web/desktop/v1/sessions/current/points-consumed"}
        release.set()
        await _until(lambda: balance.label == "800")


@pytest.mark.asyncio
async def test_turn_refresh_keeps_settled_total_through_pending_and_failure(office, monkeypatch):
    seen = []
    replies = iter((_consumed(7), _consumed(0, ""), httpx.Response(503), _consumed(10)))

    def respond(request):
        return _response(800) if request.url.path.endswith("/balance") else next(replies)

    _mock_http(monkeypatch, respond)
    monkeypatch.setattr(terminal_balance, "_SETTLEMENT_DELAYS", (0.02, 0.04))
    balance = OfficeBalance(office, lambda: seen.append(balance.consumed_label), session_id="current")
    async with balance:
        await _until(lambda: balance.consumed_label == "7")
        seen.clear()
        balance.sync(force=True)
        await _until(lambda: balance.consumed_label == "10")
        assert set(seen) <= {"7", "10"}


@pytest.mark.asyncio
async def test_turn_end_supersedes_inflight_session_poll_and_coalesces_wakeups(office, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    seen, calls = [], []

    async def respond(request):
        if request.url.path.endswith("/balance"):
            return _response(800)
        calls.append(request.url.path)
        if len(calls) == 1:
            started.set()
            await release.wait()
            return _consumed(42)
        return _consumed(47)

    _mock_http(monkeypatch, respond)
    balance = OfficeBalance(office, lambda: seen.append(balance.consumed_label), session_id="current")
    async with balance:
        await asyncio.wait_for(started.wait(), 2)
        for _ in range(3):
            balance.sync(force=True)
        await asyncio.sleep(0)
        assert len(calls) == 1
        release.set()
        await _until(lambda: balance.consumed_label == "47")
        assert "42" not in seen and len(calls) == 2


@pytest.mark.asyncio
async def test_session_poll_drops_response_even_if_close_cancellation_is_swallowed(office, monkeypatch):
    started = asyncio.Event()

    async def finishing_fetch(*args):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return 789

    _mock_http(monkeypatch, lambda _: _response(800))
    monkeypatch.setattr(terminal_balance, "_fetch_consumed", finishing_fetch)
    balance = OfficeBalance(office, lambda: None, session_id="current")

    async def close_while_fetching():
        async with balance:
            await started.wait()

    await asyncio.wait_for(close_while_fetching(), 3)
    assert balance._session_task.done() and balance.consumed_label == "—"


@pytest.mark.parametrize("error", [None, RuntimeError, asyncio.CancelledError])
def test_interactive_turn_finally_requests_refresh(interactive_loop, monkeypatch, error):
    events = []
    sync = OfficeBalance.sync

    def observe(balance, *, force=False):
        if force:
            events.append("refresh")
        sync(balance, force=force)

    async def turn(number):
        events.append("turn")
        if error:
            raise error()

    monkeypatch.setattr(OfficeBalance, "sync", observe)
    if error is asyncio.CancelledError:
        with pytest.raises(asyncio.CancelledError):
            interactive_loop.run(["go", "/exit"], turn=turn)
    else:
        assert interactive_loop.run(["go", "/exit"], turn=turn)[0] == 0
    assert events == ["turn", "refresh"]
