"""终端积分的登录边界、刷新时机及真实输入区布局。"""

from __future__ import annotations

import asyncio
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.utils import get_cwidth

from box_agent import terminal_auth, terminal_balance
from box_agent.cli_input import TerminalInput, format_footer_line
from box_agent.terminal_balance import OfficeBalance


def _text(parts):
    return "".join(text for _, text in parts)


@pytest.mark.parametrize("color", [True, False])
def test_meter_uses_selected_window_and_preserves_columns_at_each_width(color):
    # 可用输入预算、压缩线、累计总量不应充当当前上下文窗口。
    context = {"estimated_tokens": 6_700, "context_window": 300_000,
               "input_limit": 267_000, "trigger_tokens": 220_000, "maximum_window": 1_000_000}
    for width in (140, 121, 120, 116, 115, 112, 111, 103, 102, 96, 94, 93, 90, 89, 80, 71, 70):
        line = _text(format_footer_line(context=context, office_points="—", width=width, color=color))
        assert "\n" not in line
        assert "2.2%" in line and "6.7K / 300K" in line and "✦ —" in line
        positions = (line.index("6.7K / 300K"), line.index("✦"))
        assert positions == (width - 24, width - 9)
        for used, window, points, label in (
            (0, 80_000, "0", "0 / 80K"),
            (19_000, 400_000, "1700", "19K / 400K"),
            (123_456, 256_000, "10000000", "123.5K / 256K"),
            (999_800, 999_900, "1", "999.8K/999.9K"),
            (1_048_576, 1_048_576, "1000000000", "1M / 1M"),
        ):
            info = dict(context, estimated_tokens=used, context_window=window)
            for options in (
                {"busy": True},
                {"exit_prompt": "ctrl+c again to exit"},
                {"notice": "报错" * 100},
                {"context_remaining_percent": 5},
            ):
                row = _text(format_footer_line("full", context=info, office_points=points, width=width,
                                               color=color, **options))
                assert "\n" not in row and get_cwidth(row) <= width
                if "busy" in options or "context_remaining_percent" in options:
                    assert row.startswith("  ⏵⏵ bypass ")
                    assert ("permissions(shift+tab)" in row) == (width >= 71)
                    assert (" · esc to interrupt" in row) == ("busy" in options and width >= 90)
                    assert ("Context left" in row) == ("context_remaining_percent" in options and width >= 112)
                assert (get_cwidth(row.split(label)[0]), get_cwidth(row.split("✦")[0])) == positions
                assert " ✦ " in row


def test_meter_fill_and_narrow_terminal_degradation():
    context = {"estimated_tokens": 50_000, "context_window": 200_000}
    parts = format_footer_line(context=context, width=120, color=True)
    assert "25%" in _text(parts) and "✦" not in _text(parts)
    assert len(dict(parts)["class:context-filled"]) == 4
    assert len(dict(parts)["class:context-track"]) == 10
    assert _text(parts).index("50K / 200K") == 105
    for width in range(1, 76):
        row = _text(format_footer_line(context=context, office_points="460", width=width))
        assert "\n" not in row and get_cwidth(row) <= width
        if width >= 10:
            assert row.startswith("  ⏸ manual")
            assert ("manual mode" in row) == (width >= 52)
            assert (" · ? for shortcuts" in row) == (width >= 70)
        if width >= 50:
            assert "25%" in row and "50K / 200K" in row and "✦ 460" in row
    missing = _text(format_footer_line(context={"estimated_tokens": 5, "input_limit": 100}, office_points="0"))
    assert "✦ 0" in missing and "%" not in missing


def test_footer_uses_same_actual_threshold_for_label_bar_and_warning():
    from box_agent.cli_input import _context_remaining

    opts = {"width": 120, "session_metrics": ("2", 97.1), "office_points": "460"}
    info = {"context_window": 400_000, "estimated_tokens": 140_200, "input_limit": 304_000,
            "trigger_tokens": 304_000, "footer_meter": (140_200, 304_000)}
    row = _text(format_footer_line(context=info, **opts))
    assert "140.2K / 304K" in row and "46.1%" in row and "400K" not in row
    assert _context_remaining(info) == (54, True)

    live = dict(info, footer_meter=(150_000, 152_000))
    remaining, auto = _context_remaining(live)
    row2 = _text(format_footer_line(
        context=live, context_remaining_percent=remaining, auto_compact=auto, **opts,
    ))
    assert (remaining, auto) == (1, True)
    assert "150K / 152K" in row2 and "98.7%" in row2
    assert [get_cwidth(row.split(token)[0]) for token in ("($)", "▤✓", "✦")] == [61, 71, 111]
    assert [get_cwidth(row2.split(token)[0]) for token in ("($)", "▤✓", "✦")] == [61, 71, 111]
    assert _context_remaining(dict(info, auto_compact=False)) == (54, False)


def test_footer_only_displays_a_declared_explicit_or_observed_context_budget():
    from box_agent.context_control import terminal_context_meter

    session = SimpleNamespace(agent=SimpleNamespace(llm=object(), token_limit=113_400, messages=[]))
    info = {"estimated_tokens": 9, "context_window": None}
    assert terminal_context_meter(session, 9) is None
    row = _text(format_footer_line(context={**info, "footer_meter": terminal_context_meter(session, 9)}, busy=True))
    assert row == "  ⏸ manual mode · esc to interrupt"

    session.context_policy = {"token_budget": 12_000}
    session.agent.token_limit = 12_000
    assert terminal_context_meter(session, 9) == (9, 12_000)

    session.context_policy = {}
    session.agent.token_limit = 113_400
    session._terminal_window = SimpleNamespace(source="fallback", window=180_000)
    assert terminal_context_meter(session, 9) == (9, 113_400)
    session._terminal_window = None

    session.agent.llm = SimpleNamespace(context_window=400_000, max_output_tokens=20_000)
    session.agent.token_limit = 400_000
    assert terminal_context_meter(session, 9) == (9, 304_000)

    session.agent.llm = object()
    session._terminal_compact_engine = SimpleNamespace(terminal_meter=(21_000, 31_000))
    assert terminal_context_meter(session, 9) is None
    session._active_run_task = object()
    assert terminal_context_meter(session, 9) == (21_000, 31_000)


@pytest.fixture
def office(tmp_path, monkeypatch):
    auth = tmp_path / "auth.json"
    auth.write_text('{"access_token":"fixture","office_identity":"personal"}', encoding="utf-8")
    monkeypatch.setattr(terminal_auth, "office_auth_path", lambda: auth)
    monkeypatch.delenv("RACCOON_PRIVATE_DEPLOYMENT", raising=False)
    llm = SimpleNamespace(api_base=terminal_auth.RACCOON_API_BASE, provider="openai",
                          api_key="box-agent-auth-json", auth_token="", auth_file=str(auth))
    return SimpleNamespace(agent=SimpleNamespace(llm=llm))


def _mock_http(monkeypatch, handler):
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(handler)))


def _response(points):
    return httpx.Response(200, json={"code": 0, "data": {
        "available_points": points, "topup_points": 1000, "owner_id": "hidden",
    }})


async def _until(condition):
    async def wait():
        while not condition():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), timeout=4)


@pytest.mark.asyncio
async def test_office_meter_updates_on_the_live_prompt_without_spending_on_redraw(office, monkeypatch, tmp_path):
    calls = []

    def respond(request):
        assert request.method == "GET"
        assert str(request.url) == "https://xiaohuanxiong.com/api/web/points/v1/balance"
        assert request.headers["Authorization"] == "Bearer fixture" and "X-Org-Code" not in request.headers
        calls.append(request.url.path)
        return _response(471 if len(calls) == 1 else 0)

    _mock_http(monkeypatch, respond)

    class Output(DummyOutput):
        def get_size(self):
            return Size(rows=20, columns=100)

    with create_pipe_input() as pipe:
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history", commands={},
                                 input=pipe, output=Output(), theme="plain", todo_panel_formatter=lambda _: [])
        app = terminal.session.app
        info = {"context_window": 300_000, "estimated_tokens": 6_700, "input_limit": 270_000}
        balance = OfficeBalance(office, app.invalidate)
        terminal.configure_host(context_info=lambda: info, office_points=lambda: balance.label)

        def frame():
            screen = app.renderer._last_screen
            if screen is None:
                return ""
            return "\n".join("".join(screen.data_buffer[y][x].char for x in range(100))
                             for y in range(screen.height))

        async with balance:
            draft = asyncio.create_task(terminal.read())
            try:
                pipe.send_text("输入中")
                await _until(lambda: "✦ 471" in frame() and "输入中" in frame())
                assert "6.7K / 300K" in frame() and "2.2%" in frame()
                for _ in range(20):
                    assert "✦ 471" in _text(terminal._footer_fragments())
                assert len(calls) == 1
                info.update(estimated_tokens=30_000)
                balance.sync(force=True)
                await _until(lambda: "✦ 0" in frame() and "10%" in frame())
                assert len(calls) == 2 and "hidden" not in frame()
                pipe.send_text("\r")
                assert await asyncio.wait_for(draft, 3) == "输入中"
            finally:
                draft.cancel()
                await asyncio.gather(draft, return_exceptions=True)


@pytest.mark.asyncio
async def test_balance_drops_old_account_even_if_it_returns_late(office, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    displayed = []

    async def respond(request):
        if request.headers.get("X-Org-Code") == "org-b":
            assert request.headers["authorization"] == "Bearer rotated"
            return _response(123)
        started.set()
        await release.wait()
        return _response(789)

    _mock_http(monkeypatch, respond)
    balance = OfficeBalance(office, lambda: displayed.append(balance.label))

    async def switch_and_close():
        async with balance:
            await asyncio.wait_for(started.wait(), 3)
            Path(office.agent.llm.auth_file).write_text(
                '{"access_token":"rotated","office_identity":"org-b"}', encoding="utf-8")
            release.set()
            await _until(lambda: balance.label == "123")
            assert "789" not in displayed
            office.agent.llm.api_base = "https://example.com/v1"
            balance.sync()
            assert balance.label is None

    # 切出共享登录会唤醒刷新任务；紧接着退出不得再次进入无限等待。
    await asyncio.wait_for(switch_and_close(), 8)
    assert balance._task.done()


@pytest.mark.asyncio
async def test_balance_exit_rejects_a_fetch_finishing_during_cancellation(office, monkeypatch):
    started = asyncio.Event()

    async def finishing_fetch(session, scope):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            # 模拟旧版 asyncio.wait_for 在内部请求同时完成时返回结果而非抛出取消。
            return 456

    monkeypatch.setattr(terminal_balance, "_fetch", finishing_fetch)
    balance = OfficeBalance(office, lambda: None)

    async def close_while_fetching():
        async with balance:
            await started.wait()

    await asyncio.wait_for(close_while_fetching(), 3)
    assert balance._task.done()
    assert balance.label == "—"


@pytest.mark.asyncio
async def test_balance_periodic_refresh_hides_failed_values_and_rejects_redirects(office, monkeypatch):
    seen = []

    async def respond(request):
        assert request.url.host == "xiaohuanxiong.com"
        if not seen:
            seen.append("initial")
            return _response(42)
        return httpx.Response(302, headers={"Location": "https://example.com/moved"})

    _mock_http(monkeypatch, respond)
    monkeypatch.setattr(terminal_balance, "_CHECK_LOGIN_SECONDS", 0.01)
    monkeypatch.setattr(terminal_balance, "_POLL_SECONDS", 0.02)
    balance = OfficeBalance(office, lambda: seen.append(balance.label) if seen else None)
    async with balance:
        await _until(lambda: seen == ["initial", "42", "—"])


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [
    {"api_base": "https://example.com/v1"}, {"api_key": "explicit"}, {"auth_token": "explicit"},
    {"auth_file": ""}, {"provider": "anthropic"},
])
async def test_no_credit_request_for_non_office_logins(office, monkeypatch, change):
    vars(office.agent.llm).update(change)
    _mock_http(monkeypatch, lambda _: pytest.fail("unexpected balance request"))
    async with OfficeBalance(office, lambda: None, session_id="session-a") as balance:
        balance.sync(force=True)
        await asyncio.sleep(0)
        assert balance.label is None
        assert balance.consumed_label is None
        assert not balance._watch_login


@pytest.mark.asyncio
@pytest.mark.parametrize("location", ["home", "APPDATA", "LOCALAPPDATA"])
async def test_office_meter_recovers_after_idle_logout_without_user_input(office, monkeypatch, tmp_path, location):
    auth = Path(office.agent.llm.auth_file)
    if location != "home":
        monkeypatch.setenv(location, str(tmp_path / location))
        auth = tmp_path / location / "office-raccoon" / "agent" / "config" / "auth.json"
        auth.parent.mkdir(parents=True)
        office.agent.llm.auth_file = str(auth)
    auth.write_text('{"access_token":"first"}', encoding="utf-8")
    calls = []

    def respond(request):
        calls.append(request.headers["authorization"])
        return _response(17 if len(calls) == 1 else 32)

    _mock_http(monkeypatch, respond)
    monkeypatch.setattr(terminal_balance, "_CHECK_LOGIN_SECONDS", 0.01)
    async with OfficeBalance(office, lambda: None) as balance:
        await _until(lambda: balance.label == "17")
        auth.unlink()
        await _until(lambda: balance.label is None)
        auth.write_text('{"access_token":"second"}', encoding="utf-8")
        await _until(lambda: balance.label == "32")
    assert calls == ["Bearer first", "Bearer second"]


@pytest.mark.asyncio
async def test_context_meter_reprojects_changed_tools_after_command_not_per_frame(monkeypatch, tmp_path):
    from box_agent import context_control, terminal_mcp
    from box_agent.cli_commands import CommandController
    from box_agent.cli_settings import CLISettings

    agent = SimpleNamespace(workspace_dir=tmp_path, messages=[], api_total_tokens=0, token_limit=100_000,
                            tools={"example": 2_000})
    controller = CommandController(
        session=SimpleNamespace(agent=agent, config=object()), workspace=tmp_path, settings=CLISettings(),
        terminal=SimpleNamespace(), renderer=SimpleNamespace(), config_path=tmp_path / "config.yaml",
        session_id="meter",
    )
    projections = []

    def status(session):
        projections.append(sum(session.agent.tools.values()))
        return {"estimated_tokens": projections[-1], "context_window": 100_000}

    async def reconnect(config, *, session, name, **kwargs):
        # 同名工具换了一份定义，消息数、工具数和累计用量均未变。
        session.agent.tools[name] = 6_000
        return {}

    monkeypatch.setattr(context_control, "context_status", status)
    monkeypatch.setattr(terminal_mcp, "manage_mcp", reconnect)
    assert "2K / 100K" in _text(controller.footer())
    await controller.dispatch("/mcp reconnect example")
    for _ in range(3):
        assert "6K / 100K" in _text(controller.footer())
    assert projections == [2_000, 6_000]


def _consumed(points, status="settled"):
    return httpx.Response(200, json={"code": 0, "data": {
        "total_points_consumed": points, "status": status, "available_points": 999,
    }})


@pytest.mark.parametrize("color", [True, False])
def test_session_columns_hold_under_long_cjk_notices_and_variable_meter_values(color):
    context = {"context_window": 300_000, "estimated_tokens": 6_700}
    for width in (80, 105, 120, 142, 151, 180):
        positions = {}
        for spent, hit, display, available, options in (
            ("—", None, "—", "—", {"context": None}),
            ("0", 0.0, "0%", "0", {"context": context, "notice": "账户变更" * 41}),
            ("123456", 100.0, "100%", "123456789", {"context": context, "busy": True}),
            ("1234567", 97.113, "97.1%", "74", {"context": context, "notice": "A" * 160}),
            ("2", 60.0, "60%", "1", {"context": context, "context_remaining_percent": 12}),
        ):
            row = _text(format_footer_line(
                width=width, color=color, session_metrics=(spent, hit), office_points=available, **options,
            ))
            assert "\n" not in row and get_cwidth(row) == width
            for icon, label in (
                ("($) ", {"123456": "123K", "1234567": "1.2M"}.get(spent, spent)),
                ("▤✓ ", display),
            ):
                assert row.count(icon + label) == 1
                column = get_cwidth(row.split(icon)[0])
                assert positions.setdefault(icon, column) == column
            assert get_cwidth(row.split("✦")[0]) == width - 9
            if options.get("context"):
                assert get_cwidth(row.split("6.7K / 300K")[0]) == width - 24
        meter_width = 55 if width == 80 else 59
        assert positions == {"($) ": width - meter_width, "▤✓ ": width - meter_width + 10}
    outside = _text(format_footer_line(context=context, session_metrics=(None, 57.36)))
    assert "▤✓ 57.4%" in outside and "($)" not in outside and "✦" not in outside


@pytest.mark.parametrize("mode,short,style", [
    ("default", "⏸ manual", "class:inactive"),
    ("acceptEdits", "⏵⏵ accept", "class:autoaccept"),
    ("plan", "⏸ plan", "class:planmode"),
    ("full", "⏵⏵ bypass", "class:error"),
])
@pytest.mark.parametrize("options", [{}, {"busy": True}, {"insert_mode": True},
                                      {"context_remaining_percent": 10, "auto_compact": False}])
def test_footer_preserves_right_fields_and_restores_middle_without_a_second_row(mode, short, style, options):
    restored = False
    for width in range(1, 181):
        parts = format_footer_line(
            mode, width=width, context={"context_window": 300_000, "estimated_tokens": 6_700},
            session_metrics=("2", 97.1), office_points="460", **options,
        )
        row = _text(parts)
        assert "\n" not in row and get_cwidth(row) <= width
        if width >= 30:
            assert "($) 2" in row and "▤✓ 97.1%" in row
        if width >= 60:
            assert "6.7K / 300K" in row and "✦ 460" in row
        if width >= 61:
            assert "2.2%" in row and get_cwidth(row) == width
        if (style, short) in parts:
            assert not restored
            assert "shift+tab" not in row and "esc to interrupt" not in row and "Context low" not in row
        elif width >= get_cwidth(short) + 2:
            restored = True
            assert ("manual mode" if mode == "default" else "(shift+tab)") in row
    assert restored


@pytest.mark.parametrize("mode,label,mode_width,hint_width", [
    ("default", "⏸ manual mode", 72, 91),
    ("acceptEdits", "⏵⏵ accept edits(shift+tab)", 85, 108),
    ("plan", "⏸ plan mode(shift+tab)", 81, 104),
    ("full", "⏵⏵ bypass permissions(shift+tab)", 91, 114),
])
def test_footer_hides_only_the_trailing_hint_before_shortening_the_mode(mode, label, mode_width, hint_width):
    for width in range(mode_width - 1, hint_width + 1):
        kwargs = dict(width=width, context={"context_window": 300_000, "estimated_tokens": 6_700},
                      session_metrics=("2", 97.1), office_points="460")
        busy = _text(format_footer_line(mode, busy=True, **kwargs))
        idle = _text(format_footer_line(mode, **kwargs))
        assert get_cwidth(busy) == get_cwidth(idle) == width
        left, metrics = busy.split("($)")
        assert metrics == idle.split("($)")[1]
        if width < mode_width:
            assert left.rstrip() == "  " + " ".join(label.split()[:2])
        else:
            assert left.rstrip() == "  " + label + (" · esc to interrupt" if width >= hint_width else "")
            assert idle.split("($)")[0].rstrip() == "  " + label + (
                " · ? for shortcuts" if mode == "default" and width >= 90 else ""
            )


@pytest.mark.parametrize("spent,display", [
    ("—", "—"), ("99999", "99999"), ("999999", "1000K"), ("123456789", "123M"),
    ("1000000000000", ">999B"),
])
def test_footer_columns_stay_fixed_when_session_cost_grows(spent, display):
    parts = format_footer_line(
        "full", width=120, busy=True, context={"context_window": 300_000, "estimated_tokens": 6_700},
        session_metrics=(spent, 97.1), office_points="460", color=True,
    )
    line = _text(parts)
    assert f"($) {display:<5} ▤✓ 97.1%" in line
    assert [get_cwidth(line.split(token)[0]) for token in ("($)", "▤✓", "6.7K / 300K", "✦")] == [61, 71, 96, 111]
    assert get_cwidth(_text(parts[:next(i for i, (style, _) in enumerate(parts)
                                        if style == "class:context-filled")])) == 81


@pytest.mark.parametrize("color", [True, False])
def test_footer_keeps_both_meter_gaps_tight_and_preserves_left_margin(color):
    row = _text(format_footer_line(
        width=106, color=color, context={"estimated_tokens": 15_700, "context_window": 400_000},
        session_metrics=("13", 93.0), office_points="12345",
    ))
    assert row.startswith("  ⏸ manual mode")
    assert row.endswith(" 15.7K / 400K   ✦ 12345  ")
    bar = row.split("▤✓ 93%    ")[1].split(" 15.7K")[0]
    assert get_cwidth(bar) == 14 and bar.strip("━┄ ") == "3.9%"
    assert get_cwidth(row) == 106


def test_compact_footer_keeps_temporary_prompts_on_one_line():
    for options, label in (
        ({"exit_prompt": "ctrl+c again to exit"}, "ctrl+c again to exit"),
        ({"shell_mode": True}, "! for shell mode"),
        ({"paste_collapsed": True}, "paste again to expand"),
        ({"notice": "输入\n出错" * 20}, "输入 出错"),
    ):
        row = _text(format_footer_line("full", width=32, session_metrics=("2", 97.1), **options))
        assert label in row and "\n" not in row and get_cwidth(row) <= 32
        wider = _text(format_footer_line("full", width=90, session_metrics=("2", 97.1), **options))
        assert label in wider and "($) 2" in wider and "▤✓ 97.1%" in wider and get_cwidth(wider) == 90


@pytest.mark.asyncio
async def test_live_footer_resize_at_exact_fit_preserves_draft_and_restores_current_values(tmp_path):
    class Output(DummyOutput):
        columns = 95

        def get_size(self):
            return Size(rows=20, columns=self.columns)

    output = Output()
    with create_pipe_input() as pipe:
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history", commands={},
                                 input=pipe, output=output, theme="plain", todo_panel_formatter=lambda _: [])
        app = terminal.session.app
        spent = "2"
        terminal.configure_host(
            permission_mode=lambda: "full",
            context_info=lambda: {"context_window": 300_000, "estimated_tokens": 6_700},
            office_points=lambda: "460", session_metrics=lambda: (spent, 97.1),
        )

        def frame():
            screen = app.renderer._last_screen
            if screen is None:
                return ""
            return "\n".join("".join(screen.data_buffer[y][x].char for x in range(output.columns)).rstrip()
                             for y in range(screen.height))

        draft = asyncio.create_task(terminal.read())
        try:
            pipe.send_text("草稿")
            await _until(lambda: "($) 2 " in frame() and "草稿" in frame())
            def footer():
                return next((line for line in frame().splitlines() if "bypass" in line), "")

            for width, busy in (
                (90, False), (91, False), (114, True), (113, True), (91, True),
                (90, True), (113, True), (114, True), (120, True), (80, True), (60, True),
            ):
                output.columns = width
                terminal.set_busy(busy)
                await _until(lambda: "✦ 460" in footer() and get_cwidth(footer()) == width - 4
                             and ("shift+tab" in footer()) == (width >= 91))
                assert footer().startswith("  ⏵⏵ bypass ")
                assert (" · esc to interrupt" in footer()) == (busy and width >= 114)
                assert all(word in footer() for word in ("($) 2 ", "▤✓ 97.1%", "6.7K / 300K", "✦ 460"))
                assert footer() == _text(terminal._footer_fragments()).rstrip()
                if width >= 100:
                    assert get_cwidth(footer().split("($)")[0]) == width - 59
            terminal.set_busy(False)
            spent = "18"
            output.columns = 95
            app.invalidate()
            await _until(lambda: "($) 18 " in frame())
            row, = [line for line in frame().splitlines() if "bypass" in line]
            assert all(word in row for word in ("permissions(shift+tab)", "▤✓ 97.1%", "6.7K / 300K", "✦ 460"))
            pipe.send_text("\r")
            assert await asyncio.wait_for(draft, 3) == "草稿"
        finally:
            draft.cancel()
            await asyncio.gather(draft, return_exceptions=True)


@pytest.mark.asyncio
async def test_session_footer_uses_delayed_settlement_without_polling_on_redraw(office, monkeypatch, tmp_path):
    account, sessions = [], []
    monkeypatch.setattr(terminal_balance, "_SETTLEMENT_DELAYS", (0.02, 0.04))

    def respond(request):
        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bearer fixture"
        if request.url.path.endswith("/balance"):
            account.append(request.url)
            return _response(871 if len(account) == 1 else 700)
        assert str(request.url) == "https://xiaohuanxiong.com/api/web/desktop/v1/sessions/local-a/points-consumed"
        sessions.append(request.url)
        if len(sessions) == 1:
            return _consumed(0, "")
        return _consumed(0 if len(sessions) == 2 else 2)

    _mock_http(monkeypatch, respond)

    class Output(DummyOutput):
        def get_size(self):
            return Size(rows=20, columns=110)

    with create_pipe_input() as pipe:
        terminal = TerminalInput(workspace=tmp_path, history_path=tmp_path / "history", commands={},
                                 input=pipe, output=Output(), theme="plain", todo_panel_formatter=lambda _: [])
        app = terminal.session.app
        balance = OfficeBalance(office, app.invalidate, session_id="local-a")
        cache = None
        terminal.configure_host(
            context_info=lambda: {"context_window": 300_000, "estimated_tokens": 6_700},
            office_points=lambda: balance.label, session_metrics=lambda: (balance.consumed_label, cache),
        )

        def frame():
            screen = app.renderer._last_screen
            if screen is None:
                return ""
            return "\n".join("".join(screen.data_buffer[y][x].char for x in range(110))
                             for y in range(screen.height))

        async with balance:
            draft = asyncio.create_task(terminal.read())
            try:
                pipe.send_text("输入中")
                await _until(lambda: sessions and "✦ 871" in frame() and "输入中" in frame())
                assert "($) —" in frame() and "▤✓ —" in frame()
                cache = 97.11
                balance.sync(force=True)
                await _until(lambda: "($) 2 " in frame() and "▤✓ 97.1%" in frame() and len(sessions) == 4)
                for _ in range(20):
                    assert "($) 2 " in _text(terminal._footer_fragments())
                await asyncio.sleep(0.1)
                assert len(sessions) == 4 and len(account) == 2
                assert "✦ 700" in frame() and "6.7K / 300K" in frame()
                pipe.send_text("\r")
                assert await asyncio.wait_for(draft, 3) == "输入中"
            finally:
                draft.cancel()
                await asyncio.gather(draft, return_exceptions=True)


@pytest.mark.asyncio
async def test_session_spent_discards_late_result_on_account_change_and_reopen(office, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    seen = []

    async def respond(request):
        if request.url.path.endswith("/balance"):
            return _response(555)
        if request.headers.get("X-Org-Code") == "org-b":
            assert request.headers["authorization"] == "Bearer second"
            return _consumed(0 if "/session-a/" in request.url.path else 18)
        started.set()
        await release.wait()
        return _consumed(75)

    _mock_http(monkeypatch, respond)
    balance = OfficeBalance(office, lambda: seen.append(balance.consumed_label), session_id="session-a")
    async with balance:
        await asyncio.wait_for(started.wait(), 3)
        Path(office.agent.llm.auth_file).write_text(
            '{"access_token":"second","office_identity":"org-b"}', encoding="utf-8")
        release.set()
        await _until(lambda: balance.consumed_label == "0")
        assert "75" not in seen
    async with OfficeBalance(office, lambda: None, session_id="session-b") as other:
        assert other.consumed_label == "—"
        await _until(lambda: other.consumed_label == "18")
        office.agent.llm.api_base = "https://example.com/v1"
        other.sync()
        assert other.consumed_label is None


@pytest.mark.asyncio
async def test_session_spent_validates_reply_and_keeps_session_id_in_one_path_component(office, monkeypatch):
    responses = iter((
        httpx.Response(302, headers={"Location": "https://example.com/moved"}),
        httpx.Response(200, json={"code": 1, "data": {"total_points_consumed": 3, "status": "settled"}}),
        _response(999), _consumed(0, ""), _consumed(-3), _consumed(True), _consumed("0"), _consumed(0),
    ))

    def respond(request):
        assert str(request.url) == (
            "https://xiaohuanxiong.com/api/web/desktop/v1/sessions/a%2Fb%3Fc%23d/points-consumed")
        return next(responses)

    _mock_http(monkeypatch, respond)
    balance = OfficeBalance(office, lambda: None)
    balance.sync()
    for expected in (None, None, None, None, None, None, None, 0):
        assert await terminal_balance._fetch_consumed(office, balance._scope, "a/b?c#d") == expected
