"""终端主题令牌：集中定义颜色，向界面提供 prompt_toolkit 样式与 ANSI 序列。

令牌取值来自 docs/ui.md §4.1；界面模块只引用令牌名，不写字面颜色值与转义序列。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

from prompt_toolkit.styles import Style

__all__ = [
    "Colors",
    "DARK_TOKENS",
    "DEFAULT_FOREGROUND_TOKENS",
    "LIGHT_TOKENS",
    "RESET_CODE",
    "TOKEN_NAMES",
    "Theme",
    "color_code",
    "detect_background",
    "nearest_256",
    "resolve_theme",
    "supports_truecolor",
]


TOKEN_NAMES = (
    "claude",
    "text",
    "inactive",
    "userMessageBackground",
    "userMessageHoverBackground",
    "subtle",
    "suggestion",
    "permission",
    "promptBorder",
    "bashBorder",
    "autoAccept",
    "planMode",
    "success",
    "error",
    "warning",
    "diffAdded",
    "diffRemoved",
    "diffAddedWord",
    "diffRemovedWord",
    "effort-off",
    "effort-low",
    "effort-medium",
    "effort-high",
    "effort-xhigh",
    "effort-max",
    "effort-glint",
    "model-rate",
    "model-sale",
    "context-mcp",
    "context-instructions",
    "context-messages",
)

# `text` 是终端默认前景色（docs/ui.md §4.1）：没有 RGB 取值，dark 与 light 一致。
DEFAULT_FOREGROUND_TOKENS = frozenset({"text"})

DARK_TOKENS: dict[str, tuple[int, int, int]] = {
    "claude": (215, 119, 87),
    "inactive": (153, 153, 153),
    "userMessageBackground": (55, 55, 55),
    "userMessageHoverBackground": (70, 70, 70),
    "subtle": (80, 80, 80),
    "suggestion": (177, 185, 249),
    "permission": (177, 185, 249),
    "promptBorder": (136, 136, 136),
    "bashBorder": (253, 93, 177),
    "autoAccept": (175, 135, 255),
    "planMode": (72, 150, 140),
    "success": (78, 186, 101),
    "error": (255, 107, 128),
    "warning": (255, 193, 7),
    "diffAdded": (34, 92, 43),
    "diffRemoved": (122, 41, 54),
    "diffAddedWord": (56, 166, 96),
    "diffRemovedWord": (179, 89, 107),
    "effort-off": (217, 222, 229),
    "effort-low": (226, 176, 108),
    "effort-medium": (122, 207, 179),
    "effort-high": (120, 168, 232),
    "effort-xhigh": (182, 149, 229),
    "effort-max": (222, 134, 137),
    "effort-glint": (219, 184, 255),
    "model-rate": (223, 212, 191),
    "model-sale": (192, 220, 199),
    "context-mcp": (8, 145, 178),
    "context-instructions": (22, 163, 74),
    "context-messages": (130, 125, 189),
}

LIGHT_TOKENS: dict[str, tuple[int, int, int]] = {
    "claude": (215, 119, 87),
    "inactive": (102, 102, 102),
    "userMessageBackground": (240, 240, 240),
    "userMessageHoverBackground": (255, 255, 255),
    "subtle": (175, 175, 175),
    "suggestion": (87, 105, 247),
    "permission": (87, 105, 247),
    "promptBorder": (153, 153, 153),
    "bashBorder": (255, 0, 135),
    "autoAccept": (135, 0, 255),
    "planMode": (0, 102, 102),
    "success": (44, 122, 57),
    "error": (171, 43, 63),
    "warning": (150, 108, 30),
    "diffAdded": (105, 219, 124),
    "diffRemoved": (255, 168, 180),
    "diffAddedWord": (47, 157, 68),
    "diffRemovedWord": (209, 69, 75),
    "effort-off": (107, 114, 125),
    "effort-low": (157, 99, 28),
    "effort-medium": (33, 125, 99),
    "effort-high": (48, 99, 174),
    "effort-xhigh": (119, 75, 170),
    "effort-max": (174, 76, 83),
    "effort-glint": (229, 208, 255),
    "model-rate": (90, 78, 58),
    "model-sale": (57, 85, 65),
    "context-mcp": (8, 112, 139),
    "context-instructions": (20, 120, 56),
    "context-messages": (93, 84, 160),
}

RESET_CODE = "\033[0m"
BOLD_CODE = "\033[1m"
ITALIC_CODE = "\033[3m"
UNDERLINE_CODE = "\033[4m"
BLINK_CODE = "\033[5m"
STRIKETHROUGH_CODE = "\033[9m"


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def detect_background(env: Mapping[str, str] | None = None) -> str:
    """判断终端背景：COLORFGBG 背景值 0–6 或 8 为暗色，其余为亮色。"""

    environment = os.environ if env is None else env
    parts = environment.get("COLORFGBG", "").split(";")
    if len(parts) < 2:
        return "dark"
    try:
        background = int(parts[-1])
    except ValueError:
        return "dark"
    return "dark" if background <= 6 or background == 8 else "light"


def supports_truecolor(env: Mapping[str, str] | None = None) -> bool:
    """24 位色条件：COLORTERM 为 truecolor/24bit，或存在 WT_SESSION。"""

    environment = os.environ if env is None else env
    if environment.get("COLORTERM", "").lower() in {"truecolor", "24bit"}:
        return True
    return "WT_SESSION" in environment


_XTERM_CUBE_LEVELS: tuple[int, ...] = (0, 95, 135, 175, 215, 255)


def nearest_256(rgb: tuple[int, int, int]) -> int:
    """把 RGB 映射到最接近的 xterm 256 色编号。"""

    red, green, blue = rgb
    if red == green == blue:
        candidates = [(16, 0), (231, 255)] + [
            (232 + idx, 8 + 10 * idx) for idx in range(24)
        ]
        return min(candidates, key=lambda item: (red - item[1]) ** 2)[0]
    ri = min(range(6), key=lambda idx: (red - _XTERM_CUBE_LEVELS[idx]) ** 2)
    gi = min(range(6), key=lambda idx: (green - _XTERM_CUBE_LEVELS[idx]) ** 2)
    bi = min(range(6), key=lambda idx: (blue - _XTERM_CUBE_LEVELS[idx]) ** 2)
    return 16 + 36 * ri + 6 * gi + bi


def color_code(rgb: tuple[int, int, int], *, background: bool = False,
               truecolor: bool = True) -> str:
    """生成一个颜色的 ANSI 序列前缀。"""

    if truecolor:
        return "\033[{};2;{};{};{}m".format(48 if background else 38, *rgb)
    return "\033[{};5;{}m".format(48 if background else 38, nearest_256(rgb))


def _stream_isatty(stream) -> bool:
    if stream is None:
        return sys.stdout.isatty()
    isatty = getattr(stream, "isatty", None)
    if callable(isatty):
        return bool(isatty())
    return sys.stdout.isatty()


class Theme:
    """已解析的主题：令牌取值、颜色开关与两种颜色输出。"""

    def __init__(self, name: str = "auto", *, env: Mapping[str, str] | None = None,
                 stream=None, color: bool | None = None) -> None:
        self.env = dict(os.environ if env is None else env)
        self.name = self._resolve_name(name)
        self.tokens = LIGHT_TOKENS if self.name == "light" else DARK_TOKENS
        self.enabled = self._resolve_enabled(stream, color)

    def _resolve_name(self, name: str) -> str:
        if name in {"dark", "light", "plain"}:
            return name
        return detect_background(self.env)

    def _resolve_enabled(self, stream, color: bool | None) -> bool:
        if self.name == "plain":
            return False
        if color is not None:
            return bool(color)
        if "NO_COLOR" in self.env or self.env.get("TERM") == "dumb":
            return False
        return _stream_isatty(stream)

    def token(self, name: str) -> tuple[int, int, int]:
        """取令牌的 RGB 取值。"""

        return self.tokens[name]

    def hex(self, name: str) -> str:
        """取令牌的十六进制颜色，供 prompt_toolkit 样式使用。"""

        return _hex(self.tokens[name])

    def pygments_style(self) -> str:
        """代码块语法高亮使用的 pygments 样式名。"""

        return "default" if self.name == "light" else "monokai"

    @property
    def truecolor(self) -> bool:
        """当前环境是否启用 24 位色输出。"""

        return supports_truecolor(self.env)

    def code(self, name: str, *, background: bool = False,
             bold: bool = False, italic: bool = False, underline: bool = False,
             strikethrough: bool = False, blink: bool = False) -> str:
        """生成颜色的 ANSI 前缀序列，不受颜色开关影响；默认前景色令牌只输出文字样式。"""

        truecolor = supports_truecolor(self.env)
        parts: list[str] = []
        if bold:
            parts.append(BOLD_CODE)
        if italic:
            parts.append(ITALIC_CODE)
        if underline:
            parts.append(UNDERLINE_CODE)
        if blink:
            parts.append(BLINK_CODE)
        if strikethrough:
            parts.append(STRIKETHROUGH_CODE)
        if name not in DEFAULT_FOREGROUND_TOKENS or background:
            parts.append(color_code(self.tokens[name], background=background, truecolor=truecolor))
        return "".join(parts)

    def ansi(self, text: str, name: str, *, background: bool = False,
             bold: bool = False, italic: bool = False, underline: bool = False,
             strikethrough: bool = False, blink: bool = False) -> str:
        """给文本套上令牌颜色；无颜色时只返回原文。"""

        if not self.enabled:
            return text
        prefix = self.code(name, background=background, bold=bold, italic=italic,
                           underline=underline, strikethrough=strikethrough, blink=blink)
        if not prefix:
            return text
        return prefix + text + RESET_CODE

    def style_rules(self) -> dict[str, str]:
        """prompt_toolkit 样式规则，类名为令牌名。"""

        if not self.enabled:
            return {}
        rules = {
            name.lower(): "" if name in DEFAULT_FOREGROUND_TOKENS else self.hex(name)
            for name in TOKEN_NAMES
        }
        rules.update({
            "prompt": f"{self.hex('claude')} bold",
            "model-original": f"{self.hex('inactive')} strike",
            "bottom-toolbar": "noreverse",
            "bottom-toolbar.text": self.hex("subtle"),
            "context-filled": f"bg:{self.hex('suggestion')} {self.hex('userMessageBackground')} bold",
            "context-track": f"bg:{self.hex('userMessageBackground')} {self.hex('suggestion')} bold",
            "usermessagebackground": f"bg:{self.hex('userMessageBackground')}",
            "usermessagehoverbackground": f"bg:{self.hex('userMessageHoverBackground')}",
            "selector-tab.current": f"#000000 bg:{self.hex('suggestion')}",
            "completion-menu": "bg:default",
            "completion-menu.completion": "bg:default",
            "completion-menu.completion.current": (
                f"{self.hex('suggestion')} bg:default noreverse"),
            "completion-menu.meta.completion": f"{self.hex('inactive')} bg:default",
            "completion-menu.meta.completion.current": (
                f"{self.hex('inactive')} bg:default"),
        })
        if self.name == "light":
            rules["effort-glint"] += f" bg:{self.hex('effort-xhigh')}"
        return rules

    def style(self) -> Style:
        """prompt_toolkit 样式。"""

        return Style.from_dict(self.style_rules())


def resolve_theme(name: str = "auto", *, env: Mapping[str, str] | None = None,
                  stream=None, color: bool | None = None) -> Theme:
    """解析主题：auto 按终端背景判断，plain 与无颜色环境不输出颜色。"""

    return Theme(name, env=env, stream=stream, color=color)


_DEFAULT_THEME = resolve_theme("auto")


class Colors:
    """兼容旧调用方的 ANSI 前缀常量，取值来自主题令牌。"""

    RESET = RESET_CODE
    BOLD = BOLD_CODE
    DIM = _DEFAULT_THEME.code("inactive")
    BLACK = _DEFAULT_THEME.code("inactive")
    RED = _DEFAULT_THEME.code("error")
    GREEN = _DEFAULT_THEME.code("success")
    YELLOW = _DEFAULT_THEME.code("warning")
    BLUE = _DEFAULT_THEME.code("text")
    MAGENTA = _DEFAULT_THEME.code("text")
    CYAN = _DEFAULT_THEME.code("text")
    WHITE = _DEFAULT_THEME.code("text")
    BRIGHT_BLACK = _DEFAULT_THEME.code("inactive")
    BRIGHT_RED = _DEFAULT_THEME.code("error")
    BRIGHT_GREEN = _DEFAULT_THEME.code("success")
    BRIGHT_YELLOW = _DEFAULT_THEME.code("warning")
    BRIGHT_BLUE = _DEFAULT_THEME.code("text")
    BRIGHT_MAGENTA = _DEFAULT_THEME.code("text")
    BRIGHT_CYAN = _DEFAULT_THEME.code("text")
    BRIGHT_WHITE = _DEFAULT_THEME.code("text")
    BG_RED = _DEFAULT_THEME.code("error", background=True)
    BG_GREEN = _DEFAULT_THEME.code("success", background=True)
    BG_YELLOW = _DEFAULT_THEME.code("warning", background=True)
