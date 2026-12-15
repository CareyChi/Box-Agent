"""会话积分与余额独立计时，不依赖输入、重绘或下一回合。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from collections.abc import Callable

import httpx
import pytest

from box_agent import terminal_balance
from box_agent.cli_input import format_footer_line
from box_agent.terminal_balance import OfficeBalance
from tests.test_cli_m4_runtime import interactive_loop
from tests.test_terminal_balance import _consumed, _mock_http, _response, _until, office


@dataclass
class _Frame:
    when: float
    callback: Callable
    args: tuple
    cancelled: bool = False

    def cancel(self):
        self.cancelled = True


@pytest.fixture
def frame_clock(monkeypatch):
    class Clock:
        now = 0.0

        def __init__(self):
            self.frames = []

        def time(self):
            return self.now

        def call_at(self, when, callback, *args):
            handle = _Frame(when, callback, args)
            self.frames.append(handle)
            return handle

        def call_later(self, delay, callback, *args):
            return self.call_at(self.now + delay, callback, *args)

        def advance_to(self, now):
            self.now = now
            due = [frame for frame in self.frames if frame.when <= now]
            self.frames = [frame for frame in self.frames if frame.when > now]
            for frame in due:
                if not frame.cancelled:
                    frame.callback(*frame.args)

    clock = Clock()
    monkeypatch.setattr(terminal_balance, "get_running_loop", lambda: clock)
    return clock


def test_points_speed_picks_up_then_eases_out_without_losing_integer_precision(office, frame_clock):
    settled = 10**28 + 423
    balance = OfficeBalance(office, lambda: None, session_id="current")
    balance._accept_points(settled)
    assert balance.consumed_label == str(settled)
    balance._accept_points(settled + 8000)
    totals = [int(balance.consumed_label) - settled]
    for tick in range(1, 9):
        frame_clock.advance_to(0.36 * tick / 8)
        totals.append(int(balance.consumed_label) - settled)
    assert totals[0] == 0 and totals[4] == 4000 and totals[-1] == 8000
    increments = [right - left for left, right in zip(totals, totals[1:])]
    assert 0 < increments[0] < increments[1] < increments[2] < increments[3]
    assert increments[4] > increments[5] > increments[6] > increments[7] > 0
    assert frame_clock.frames == []


def test_points_retarget_from_last_shown_value_and_snap_on_correction(office, frame_clock):
    balance = OfficeBalance(office, lambda: None, session_id="current")
    balance._accept_points(100)
    balance._accept_points(200)
    frame_clock.advance_to(0.18)
    assert balance.consumed_label == "150"
    balance._accept_points(200)
    frame_clock.advance_to(0.24)
    shown = int(balance.consumed_label)
    assert 150 < shown < 200
    balance._accept_points(300)
    assert int(balance.consumed_label) == shown
    frame_clock.advance_to(0.42)
    assert abs(int(balance.consumed_label) - (shown + 300) // 2) <= 1
    balance._accept_points(110)
    frame_clock.advance_to(1)
    assert balance.consumed_label == "110"


def test_points_cancel_animation_at_login_change_without_leaking_old_value(office, frame_clock):
    balance = OfficeBalance(office, lambda: None, session_id="current")
    balance.sync()
    balance._accept_points(100)
    balance._accept_points(200)
    office.agent.llm.api_base = "https://example.com/v1"
    balance.sync()
    frame_clock.advance_to(0.5)
    assert balance.consumed_label is None
    office.agent.llm.api_base = terminal_balance.RACCOON_API_BASE
    balance.sync()
    assert balance.consumed_label == "—"
    balance._accept_points(1)
    assert balance.consumed_label == "1"
    assert frame_clock.frames == []


def test_points_respect_reduced_motion(office, frame_clock):
    balance = OfficeBalance(office, lambda: None, session_id="current", animate_consumed=False)
    balance._accept_points(1)
    balance._accept_points(99)
    assert balance.consumed_label == "99"
    assert frame_clock.frames == []


@pytest.mark.asyncio
async def test_points_animation_never_refetches_or_changes_footer_columns(office, frame_clock, monkeypatch):
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/balance"):
            return _response(500 if len(calls) <= 2 else 400)
        return _consumed(999_999 if len(calls) <= 2 else 1_001_000)

    _mock_http(monkeypatch, respond)
    balance = OfficeBalance(office, lambda: None, session_id="current")

    def footer():
        return "".join(text for _, text in format_footer_line(
            width=120, context={"context_window": 300_000, "estimated_tokens": 6700},
            office_points=balance.label, session_metrics=(balance.consumed_label, 97.1),
        ))

    async with balance:
        await _until(lambda: balance.consumed_label == "999999" and balance.label == "500")
        before = footer()
        balance.sync(force=True)
        await _until(lambda: balance.label == "400" and bool(frame_clock.frames))
        frame_clock.advance_to(0.18)
        assert balance.consumed_label == "1000499"
        middle = footer()
        assert len(calls) == 4
        for segment in ("($)", "▤✓", "2.2%", "6.7K / 300K", "✦"):
            assert middle.index(segment) == before.index(segment)
    frame_clock.advance_to(1)
    assert len(calls) == 4 and balance.consumed_label == "1000499"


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
    balance = OfficeBalance(office, lambda: seen.append(balance.consumed_label), session_id="current",
                            animate_consumed=False)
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
