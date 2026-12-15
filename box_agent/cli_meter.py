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
    metrics: SessionMetrics | None = None,
) -> _Row:
    """构造完整计量区；是否能显示由底栏整体判断，不拆栏、换行或部分隐藏。"""
    used = context.get("estimated_tokens") if context else None
    window = context.get("context_window") if context else None
    known = type(used) is int and used >= 0 and type(window) is int and window > 0
    show_context = known or (metrics is not None and metrics != (None, None))
    if not show_context and office_points is None:
        return []
    row: _Row = []
    if metrics is not None:
        spent, hit = metrics
        if spent is not None:
            amount = spent if len(spent) <= 6 else _amount(int(spent))
            row.extend([("class:claude", "($) "), ("class:inactive", f"{amount:<6}"), ("", "  ")])
        percent = f"{hit:.1f}".removesuffix(".0") + "%" if hit is not None and 0 <= hit <= 100 else "—"
        row.extend([("class:claude", "▤✓ "), ("class:inactive", f"{percent:<5}"), ("", "  ")])
    if show_context:
        # 100 列时达到 16 格；逐格缩短到 10 格，避免窗口变宽一列时整栏反而消失。
        columns = max(10, 16 - max(0, 100 - width))
        bar = _bar(used, window, columns, color) if known else [("class:inactive", "—".center(columns))]
        label = f"{_amount(used)} / {_amount(window)}" if known else "—"
        row.extend(bar)
        row.append(("class:inactive", f" {label:<15}"))
    if office_points is not None:
        # 等待、失败、零余额均占同样的空间；只对超长的余额缩写。
        amount = office_points if len(office_points) <= 8 else _amount(int(office_points))
        if show_context:
            row.append(("", "  "))
        row.extend([("class:claude", "✦ "), ("class:inactive", f"{amount:<8}")])
    return row


def row_width(row: _Row) -> int:
    return sum(calculate_display_width(text) for _, text in row)
