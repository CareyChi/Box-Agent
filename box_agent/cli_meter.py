"""输入框下方的定宽上下文计量和可用积分。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .utils import calculate_display_width


def _amount(value: int) -> str:
    if value < 1_000:
        return str(value)
    for unit, scale in (("K", 1_000), ("M", 1_000_000), ("B", 1_000_000_000)):
        if value < 1_000 * scale:
            return f"{value / scale:.1f}".removesuffix(".0") + unit
    return ">999B"


def _bar(used: int, window: int, columns: int, color: bool) -> list[tuple[str, str]]:
    ratio = min(1.0, used / window)
    text = f"{ratio * 100:.1f}".removesuffix(".0") + "%"
    filled = round(columns * ratio)
    if 0 < used < window:
        filled = max(1, min(columns - 1, filled))
    if not color:
        cells = "━" * filled + "┄" * (columns - filled)
        start = (columns - len(text)) // 2
        return [("", cells[:start] + text + cells[start + len(text):])]
    label = text.center(columns)
    return [(style, part) for style, part in (
        ("class:context-filled", label[:filled]), ("class:context-track", label[filled:]),
    ) if part]


def footer_meter(
    context: Mapping[str, Any] | None, office_points: str | None, *, width: int, color: bool,
) -> list[tuple[str, str]]:
    """根据终端宽度分配固定的列，不按实时数字的位数伸缩。"""
    used = context.get("estimated_tokens") if context else None
    window = context.get("context_window") if context else None
    known = type(used) is int and used >= 0 and type(window) is int and window > 0
    points: list[tuple[str, str]] = []
    available = width
    if office_points is not None:
        # 等待、失败、零余额均占同样的空间；只对超长的余额缩写。
        amount = office_points if len(office_points) <= 8 else _amount(int(office_points))
        points_width = calculate_display_width("✦ ") + 8
        if available >= points_width + (8 if known else 0):
            points = [("class:claude", "✦ "), ("class:inactive", f"{amount:<8}")]
            available -= points_width
            if known:
                points.insert(0, ("", "  "))
                available -= 2
    if not known or available < 6:
        return points
    counts: list[tuple[str, str]] = []
    if available >= 22:
        label = f"{_amount(used)} / {_amount(window)}"
        counts = [("class:inactive", f" {label:<15}")]
        available -= 16
    columns = min(available, 16 if width >= 100 else 10)
    return [*_bar(used, window, columns, color), *counts, *points]
