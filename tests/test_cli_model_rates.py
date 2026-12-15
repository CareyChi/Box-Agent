"""模型选择器只展示网关当次返回的积分倍率，绝不改动路由、提交值和档位。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from prompt_toolkit.input import create_pipe_input

from box_agent import cli_input, cli_theme, terminal_models as models
from box_agent.utils import calculate_display_width
from tests.test_cli_commands import _controller
from tests.test_cli_selector import make_terminal, record_frames, wait_for_frame
from tests.test_terminal_models import catalog_gateway, catalog_payload, gateway_session


ACTIVE = {"active": True, "start_at": "2001-01-01T00:00:00Z", "end_at": "2099-01-01T00:00:00Z"}


def _promo(actual=0.25, **discount):
    return {
        "billing_multiplier": 0.5,
        "billing_effective_multiplier": actual,
        "billing_discounts": [
            {**ACTIVE, "multiplier": 0.9, "active": False},
            {**ACTIVE, "multiplier": 0.5, **discount},
        ],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("color", [False, True])
async def test_model_command_lists_rates_from_one_request_and_filters_by_real_labels(tmp_path, monkeypatch, color):
    payload = catalog_payload()
    first, second, _ = payload["data"]["categories"][1]["models"]
    first.update(display_name="Alpha - Preview", billing_multiplier=0.15)
    second.update(display_name="测试版", **_promo())
    frames = record_frames(monkeypatch)
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    if not color:
        monkeypatch.setenv("NO_COLOR", "1")
    original = "╺0.5x╸" if color else "0.5x"
    with catalog_gateway(payload) as gateway, create_pipe_input() as pipe:
        controller, writes = _controller(tmp_path)
        session, raw = gateway_session(tmp_path / "state", gateway, monkeypatch, model="fixture-chat-a")
        controller.session = session
        controller.terminal = make_terminal(tmp_path, pipe, columns=60)
        if color:
            controller.terminal.set_theme(cli_theme.Theme("dark", color=True))
        try:
            pending = asyncio.create_task(controller.dispatch("/model"))
            await wait_for_frame(frames, lambda frame: "fixture-chat-b" in frame, timeout=5)
            assert "Alpha - Preview (0.15x) - fixture-chat-a ✔" in frames[-1]
            assert f"测试版 ({original} → 0.25x) - fixture-chat-b" in frames[-1]
            assert "\x1b" not in frames[-1]
            pipe.send_text("chat-b")
            await wait_for_frame(frames, lambda frame: "Filter: chat-b" in frame)
            assert f"❯ 1. 测试版 ({original} → 0.25x)" in frames[-1] and "0.15x" not in frames[-1]
            pipe.send_text("\r")
            await asyncio.wait_for(pending, 5)
            assert len(gateway.requests) == 1
            assert controller.choices("/model") == ["fixture-chat-a", "fixture-chat-b"]
            assert session.session_llm.model == writes[-1]["model"] == "fixture-chat-b"
        finally:
            await raw.aclose()


@pytest.mark.parametrize("bad", [None, True, -1, float("inf"), float("nan"), "0.15x", "\x1b[9m0", {}])
def test_unverified_rate_is_omitted_without_losing_model(bad):
    payload = catalog_payload()
    payload["data"]["categories"][1]["models"][0].update(
        billing_multiplier=bad, billing_effective_multiplier=bad, billing_discounts=[None])
    rows = models._catalog_chat_models(payload)
    assert len(rows) == 2 and all(not row.get("rate") for row in rows)


@pytest.mark.parametrize("change", [
    {"active": False}, {"start_at": "2098-12-01T00:00:00+08:00"},
    {"end_at": "2004-12-01T00:00:00Z"}, {"end_at": "bad"}, {"end_at": "2077-01-01"},
])
def test_unavailable_timed_discounts_do_not_stick(change):
    assert models._catalog_rate(_promo(**change)) == models.ModelRate("0.5x")


def test_rate_formats_zero_and_normal_prices_without_inferring_a_sale(monkeypatch):
    assert models._catalog_rate({"billing_multiplier": 1.0}) == models.ModelRate("1x")
    assert models._catalog_rate({"billing_multiplier": 1, "billing_effective_multiplier": 0.7}) == models.ModelRate("0.7x")
    assert models._catalog_rate(_promo(0.5)) == models.ModelRate("0.5x")
    promo = models._catalog_rate(_promo(0))
    assert promo.regular == "0.5x" and promo.discount == "0x"
    monkeypatch.setattr(models, "time", SimpleNamespace(time=lambda: promo.expires_at))
    assert promo.discount is None
    assert cli_input._rate_fragments(promo, 32) == [("class:model-rate", " (0.5x)")]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("name_style", ["class:text", "class:suggestion"])
def test_sale_strikes_only_old_rate_with_id_color(theme, name_style):
    style = cli_theme.Theme(theme, color=True).style()
    attrs = style.get_attrs_for_style_str
    promo = models._catalog_rate(_promo(0))
    parts = cli_input._model_label("Test - sn-model ✔", 60, name_style, promo, accent_discounts=True)
    price = parts.index(("class:model-original", "0.5x"))
    assert parts[price - 1] == (name_style, "╺")
    assert parts[price + 1] == (name_style, "╸")
    assert ("class:model-sale", "0x)") in parts
    assert [text for token, text in parts if attrs(token).strike] == ["0.5x"]
    assert attrs("class:model-original").color == attrs("class:inactive").color
    for token in ("class:model-rate", "class:model-sale"):
        assert not attrs(token).dim and attrs(token).color != attrs("class:inactive").color
    assert not cli_theme.Theme(theme, env={"NO_COLOR": "1"}).style_rules()


@pytest.mark.parametrize("label", ["测试版 - sn-model ✔", "A - id", "模型"])
def test_discount_accents_never_displace_the_name_id_or_marker(label):
    promo = models._catalog_rate(_promo())
    for width in range(13, 61):
        normal = cli_input._model_label(label, width, "class:text", promo)
        decorated = cli_input._model_label(label, width, "class:text", promo, accent_discounts=True)
        assert [(style, text) for style, text in decorated if text not in ("╺", "╸")] == normal
        assert sum(calculate_display_width(text) for _, text in decorated) <= width


@pytest.mark.parametrize("accents", [False, True])
def test_long_names_preserve_badges_current_marker_and_scrollbar_on_narrow_screens(accents):
    values = [(str(i), "长名称" * 6 + " - internal-model ✔") for i in range(18)]
    rates = {key: models._catalog_rate(_promo()) for key, _ in values}
    for columns in (80, 60, 35, 24, 18, 13):
        fragments = cli_input.format_selector_fragments(
            "Model", values, width=columns, selection=13, model_height=8, model_rates=rates, accent_discounts=accents)
        rows = "".join(text for _, text in fragments).splitlines()[2:]
        assert all(calculate_display_width(line) == columns and line.endswith(("│", "┃")) for line in rows)
        assert all("✔" in line and line.count("(") == line.count(")") for line in rows)
        if columns >= 35:
            original = "╺0.5x╸" if accents and columns == 80 else "0.5x"
            assert all(f" ({original} → 0.25x) - " in line for line in rows)
        elif columns == 24:
            assert all(" (0.25x)" in line for line in rows)


@pytest.mark.asyncio
async def test_legacy_picker_preserves_plain_rate_and_submit_key(capsys):
    terminal = cli_input.LegacyCommandInput(SimpleNamespace(prompt_async=AsyncMock(return_value="0")))
    choice = await terminal.choose_model("Models", [("0", "Name")], model_rates={"0": models._catalog_rate(_promo())})
    assert "Name (0.5x → 0.25x)" in capsys.readouterr().out
    assert choice.value == "0"
