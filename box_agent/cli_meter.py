"""输入框下方的定宽会话统计、上下文计量和可用积分。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .utils import calculate_display_width

SessionMetrics = tuple[str | None, float | None]
_Row = list[tuple[str, str]]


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
    reserve_context: bool = False,
) -> _Row:
    """根据终端宽度分配固定的列，不按实时数字的位数伸缩。"""
    used = context.get("estimated_tokens") if context else None
    window = context.get("context_window") if context else None
    known = type(used) is int and used >= 0 and type(window) is int and window > 0
    show_context = known or reserve_context
    points: list[tuple[str, str]] = []
    available = width
    if office_points is not None:
        # 等待、失败、零余额均占同样的空间；只对超长的余额缩写。
        amount = office_points if len(office_points) <= 8 else _amount(int(office_points))
        points_width = calculate_display_width("✦ ") + 8
        if available >= points_width + (8 if show_context else 0):
            points = [("class:claude", "✦ "), ("class:inactive", f"{amount:<8}")]
            available -= points_width
            if show_context:
                points.insert(0, ("", "  "))
                available -= 2
    if not show_context or available < 6:
        return points
    counts: list[tuple[str, str]] = []
    if available >= 22:
        label = f"{_amount(used)} / {_amount(window)}" if known else "—"
        counts = [("class:inactive", f" {label:<15}")]
        available -= 16
    columns = min(available, 16 if width >= 100 else 10)
    bar = _bar(used, window, columns, color) if known else [("class:inactive", "—".center(columns))]
    return [*bar, *counts, *points]


def row_width(row: _Row) -> int:
    return sum(calculate_display_width(text) for _, text in row)


def footer_meter_rows(
    context: Mapping[str, Any] | None, office_points: str | None, metrics: SessionMetrics | None,
    *, width: int, color: bool,
) -> list[_Row]:
    """从右向左排布整栏；数字的位数、左侧提示的长度都不能改变栏位。"""
    has_session_data = metrics is not None and metrics != (None, None)
    meter = footer_meter(context, office_points, width=width, color=color, reserve_context=has_session_data)
    rows = [meter] if meter else []
    if metrics is None or (not rows and not has_session_data):
        return rows
    spent, hit = metrics
    percent = f"{hit:.1f}".removesuffix(".0") + "%" if hit is not None and 0 <= hit <= 100 else "—"
    # 普通终端不依赖图片协议或专用图标字体。保留硬币和带勾的叠层轮廓。
    cache = [("class:claude", "▤✓ "), ("class:inactive", f"{percent:<5}")]
    slots = [cache]
    if spent is not None:
        amount = spent if len(spent) <= 6 else _amount(int(spent))
        coin = [("class:claude", "($) "), ("class:inactive", f"{amount:<6}")]
        if row_width(coin) + 2 + row_width(cache) <= width:
            slots = [[*coin, ("", "  "), *cache]]
        else:
            slots.append(coin)
    for slot in slots:
        if row_width(slot) > width:
            continue
        if rows and row_width(slot) + 2 + row_width(rows[0]) <= width:
            rows[0] = [*slot, ("", "  "), *rows[0]]
        else:
            rows.insert(0, slot)
    return rows
