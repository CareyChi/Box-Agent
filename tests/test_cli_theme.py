"""终端主题令牌的取值、开关与输出形式。"""

from __future__ import annotations

import io

import pytest
from prompt_toolkit.styles import Style

from box_agent import cli_theme


class FakeTty(io.StringIO):
    """表现得像终端的输出流。"""

    def isatty(self) -> bool:
        return True


DARK_SAMPLE = {
    "claude": (215, 119, 87),
    "inactive": (153, 153, 153),
    "userMessageBackground": (55, 55, 55),
    "subtle": (80, 80, 80),
    "suggestion": (177, 185, 249),
    "error": (255, 107, 128),
}

LIGHT_SAMPLE = {
    "claude": (215, 119, 87),
    "inactive": (102, 102, 102),
    "userMessageBackground": (240, 240, 240),
    "subtle": (175, 175, 175),
    "suggestion": (87, 105, 247),
    "error": (171, 43, 63),
}


def test_token_values_match_ui_md_4_1():
    dark = cli_theme.resolve_theme("dark", env={}, stream=FakeTty())
    light = cli_theme.resolve_theme("light", env={}, stream=FakeTty())

    assert {name: dark.token(name) for name in DARK_SAMPLE} == DARK_SAMPLE
    assert {name: light.token(name) for name in LIGHT_SAMPLE} == LIGHT_SAMPLE
    # `text` 是终端默认前景色：dark 与 light 都没有 RGB 取值。
    assert "text" not in dark.tokens
    assert "text" not in light.tokens


def test_every_token_has_a_dark_and_a_light_value():
    colored = set(cli_theme.TOKEN_NAMES) - cli_theme.DEFAULT_FOREGROUND_TOKENS

    assert set(cli_theme.DARK_TOKENS) == colored
    assert set(cli_theme.LIGHT_TOKENS) == colored
    for name in colored:
        assert len(cli_theme.DARK_TOKENS[name]) == 3
        assert len(cli_theme.LIGHT_TOKENS[name]) == 3


@pytest.mark.parametrize("theme_name", ["dark", "light"])
def test_text_token_uses_terminal_default_foreground(theme_name):
    theme = cli_theme.resolve_theme(
        theme_name, env={"COLORTERM": "truecolor"}, stream=FakeTty())

    assert theme.ansi("x", "text") == "x"
    assert theme.ansi("x", "text", bold=True) == "\033[1mx\033[0m"
    assert theme.code("text") == ""
    assert theme.style_rules()["text"] == ""
    assert theme.style().get_attrs_for_style_str("class:text").color == ""


@pytest.mark.parametrize("theme_name", ["plain"])
def test_plain_theme_emits_no_escape(theme_name):
    theme = cli_theme.resolve_theme(theme_name, env={}, stream=FakeTty())

    assert theme.enabled is False
    assert theme.ansi("hello", "error") == "hello"
    assert theme.ansi("hello", "text", bold=True) == "hello"
    assert theme.style_rules() == {}


def test_no_color_environment_emits_no_escape():
    theme = cli_theme.resolve_theme(
        "dark", env={"NO_COLOR": "1"}, stream=FakeTty())

    assert theme.enabled is False
    assert theme.ansi("hello", "error") == "hello"
    assert theme.style_rules() == {}


def test_dumb_terminal_emits_no_escape():
    theme = cli_theme.resolve_theme(
        "dark", env={"TERM": "dumb"}, stream=FakeTty())

    assert theme.enabled is False
    assert theme.ansi("hello", "error") == "hello"


def test_non_tty_stream_emits_no_escape():
    theme = cli_theme.resolve_theme("dark", env={}, stream=io.StringIO())

    assert theme.enabled is False
    assert theme.ansi("hello", "error") == "hello"
    assert theme.style_rules() == {}


def test_truecolor_sequence_uses_24_bit_values():
    theme = cli_theme.resolve_theme(
        "dark", env={"COLORTERM": "truecolor"}, stream=FakeTty())

    assert theme.ansi("x", "claude") == "\033[38;2;215;119;87mx\033[0m"
    assert theme.ansi("x", "error", background=True) == "\033[48;2;255;107;128mx\033[0m"


def test_windows_terminal_session_enables_24_bit():
    theme = cli_theme.resolve_theme(
        "dark", env={"WT_SESSION": "abc"}, stream=FakeTty())

    assert theme.ansi("x", "claude") == "\033[38;2;215;119;87mx\033[0m"


def test_fallback_sequence_uses_nearest_256_color():
    theme = cli_theme.resolve_theme("dark", env={}, stream=FakeTty())

    assert theme.ansi("x", "claude") == "\033[38;5;173mx\033[0m"
    assert theme.ansi("x", "error", background=True) == "\033[48;5;204mx\033[0m"
    assert cli_theme.nearest_256((215, 119, 87)) == 173
    assert cli_theme.nearest_256((255, 107, 128)) == 204


def test_nearest_256_uses_xterm_cube_levels_and_grayscale():
    assert cli_theme.nearest_256(cli_theme.DARK_TOKENS["diffAdded"]) == 22

    # 独立按 xterm 6x6x6 立方体档位遍历计算 dark diffRemovedWord 最近编号
    cube_levels = (0, 95, 135, 175, 215, 255)
    target = cli_theme.DARK_TOKENS["diffRemovedWord"]
    expected_removed_word = min(
        (
            (
                (target[0] - cube_levels[r]) ** 2
                + (target[1] - cube_levels[g]) ** 2
                + (target[2] - cube_levels[b]) ** 2,
                16 + 36 * r + 6 * g + b,
            )
            for r in range(6)
            for g in range(6)
            for b in range(6)
        )
    )[1]
    assert cli_theme.nearest_256(target) == expected_removed_word

    # 灰度按 16/231 与 232–255 距离取最近
    assert cli_theme.nearest_256((0, 0, 0)) == 16
    assert cli_theme.nearest_256((255, 255, 255)) == 231
    assert cli_theme.nearest_256((80, 80, 80)) == 239


def test_stream_without_isatty_falls_back_to_stdout(monkeypatch):
    class _PromptToolkitOutputStub:
        pass

    monkeypatch.setattr(cli_theme.sys, "stdout", FakeTty())
    enabled_theme = cli_theme.resolve_theme("dark", env={}, stream=_PromptToolkitOutputStub())
    assert enabled_theme.enabled is True
    assert enabled_theme.style_rules() != {}

    monkeypatch.setattr(cli_theme.sys, "stdout", io.StringIO())
    disabled_theme = cli_theme.resolve_theme("dark", env={}, stream=_PromptToolkitOutputStub())
    assert disabled_theme.enabled is False
    assert disabled_theme.style_rules() == {}


@pytest.mark.parametrize("colorfgbg,expected", [
    ("15;0", "dark"),
    ("0;6", "dark"),
    ("15;8", "dark"),
    ("0;7", "light"),
    ("0;15", "light"),
    ("15;14", "light"),
])
def test_auto_theme_reads_terminal_background(colorfgbg, expected):
    theme = cli_theme.resolve_theme(
        "auto", env={"COLORFGBG": colorfgbg}, stream=FakeTty())
    assert theme.name == expected


def test_auto_theme_falls_back_to_dark_without_background_hint():
    assert cli_theme.resolve_theme("auto", env={}, stream=FakeTty()).name == "dark"
    assert cli_theme.resolve_theme(
        "auto", env={"COLORFGBG": "15"}, stream=FakeTty()).name == "dark"
    assert cli_theme.resolve_theme(
        "auto", env={"COLORFGBG": "15;x"}, stream=FakeTty()).name == "dark"


def test_style_contains_every_token_class():
    theme = cli_theme.resolve_theme("dark", env={}, stream=FakeTty())
    style = theme.style()

    assert isinstance(style, Style)
    for name in cli_theme.TOKEN_NAMES:
        assert name.lower() in dict(style.style_rules)
    attrs = style.get_attrs_for_style_str("class:suggestion")
    assert attrs.color == "b1b9f9"
    assert attrs.bgcolor == ""
    user = style.get_attrs_for_style_str("class:usermessagebackground")
    assert user.bgcolor == "373737"
    assert user.color == ""
    tab = style.get_attrs_for_style_str("class:selector-tab.current")
    assert (tab.color, tab.bgcolor) == ("000000", "b1b9f9")
    current = style.get_attrs_for_style_str("class:completion-menu.completion.current")
    assert current.color == "b1b9f9"
    assert current.bgcolor == "default"
    assert current.reverse is False


def test_light_theme_style_uses_light_token_values():
    theme = cli_theme.resolve_theme("light", env={}, stream=FakeTty())
    style = theme.style()

    assert style.get_attrs_for_style_str("class:text").color == ""
    assert style.get_attrs_for_style_str("class:suggestion").color == "5769f7"
    assert style.get_attrs_for_style_str("class:usermessagebackground").bgcolor == "f0f0f0"
    tab = style.get_attrs_for_style_str("class:selector-tab.current")
    assert (tab.color, tab.bgcolor) == ("000000", "5769f7")


def test_pygments_style_follows_theme():
    assert cli_theme.resolve_theme("dark", env={}).pygments_style() == "monokai"
    assert cli_theme.resolve_theme("light", env={}).pygments_style() == "default"


def test_color_flag_overrides_environment_detection():
    forced = cli_theme.resolve_theme("dark", env={}, stream=io.StringIO(), color=True)
    assert forced.enabled is True
    assert forced.ansi("x", "claude").startswith("\033[")
