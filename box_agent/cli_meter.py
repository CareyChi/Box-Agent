"""输入框下方的定宽会话统计、上下文计量和可用积分。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .utils import calculate_display_width

SessionMetrics = tuple[str | None, float | None]
_Row = list[tuple[str, str]]


def _amount(value: int, *, compact: bool = False) -> str:
    if value < 1_000:
        return str(value)
    for unit, scale in (("K", 1_000), ("M", 1_000_000), ("B", 1_000_000_000)):
        if value < 1_000 * scale:
            if compact and value >= 100 * scale:
                return f"{value / scale:.0f}{unit}"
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
    metrics: SessionMetrics | None = None, available: int | None = None,
) -> _Row:
    """按固定栏宽排布；极窄时优先保留会话积分与缓存，再保留账户余额。"""
    used = context.get("estimated_tokens") if context else None
    window = context.get("context_window") if context else None
    if context and (request_meter := context.get("footer_meter")) is not None:
        used, window = request_meter
    known = type(used) is int and used >= 0 and type(window) is int and window > 0
    show_context = known or (metrics is not None and metrics != (None, None))
    if not show_context and office_points is None:
        return []
    row: _Row = []
    gap = 0
    if metrics is not None:
        spent, hit = metrics
        if spent is not None:
            amount = spent if len(spent) <= 5 else _amount(int(spent), compact=True)
            row.extend([("class:claude", "($) "), ("class:inactive", f"{amount:<5}")])
            if available is not None and row_width(row) > available:
                return []
        percent = f"{hit:.1f}".removesuffix(".0") + "%" if hit is not None and 0 <= hit <= 100 else "—"
        cache = [("class:claude", "▤✓ "), ("class:inactive", f"{percent:<5}")]
        if row:
            cache.insert(0, ("", " "))
        if available is not None and row_width(row) + row_width(cache) > available:
            return row
        row.extend(cache)
        gap = 2

    balance: _Row = []
    if office_points is not None:
        # 等待、失败、零余额均占同样的空间；只对超长的余额缩写。
        amount = office_points if len(office_points) <= 7 else _amount(int(office_points))
        balance = [("class:claude", "✦ "), ("class:inactive", f"{amount:<7}")]
        if available is not None and row_width(row) + gap + row_width(balance) > available:
            return row
    if show_context:
        # 进度条最长 14 格，窄屏逐格缩短到 10 格，再按实际剩余空间收缩。
        columns = max(10, 14 - max(0, 100 - width))
        label = f"{_amount(used)} / {_amount(window)}" if known else "—"
        # 两端都是六位用量时只收紧斜杠，仍给账户图标留空，不截断数字。
        if balance and len(label) == 15:
            label = label.replace(" / ", "/")
        text = f" {label:<15}"
        if available is not None:
            reserved = row_width(row) + gap + len(text) + row_width(balance)
            columns = min(columns, available - reserved)
            if columns < 5 and gap > 1:
                columns += gap - 1
                gap = 1
        # 进度条至少容纳完整的百分比；再窄时仅保留上下文用量文字。
        if columns >= 0:
            if gap:
                row.append(("", " " * gap))
            if columns >= 5:
                bar = _bar(used, window, columns, color) if known else [("class:inactive", "—".center(columns))]
                row.extend(bar)
            row.append(("class:inactive", text))
            gap = 0
    if balance:
        if gap:
            row.append(("", " " * gap))
        row.extend(balance)
    return row


def row_width(row: _Row) -> int:
    return sum(calculate_display_width(text) for _, text in row)
