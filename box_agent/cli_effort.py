"""模型和 effort 选择器共用的档位轨道。文字取自服务商，渲染不重排或转换档位。"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from prompt_toolkit.application import get_app

from box_agent.utils import calculate_display_width, truncate_with_ellipsis


_PALETTE = tuple(f"class:effort-{name}" for name in ("low", "medium", "high", "xhigh", "max"))
_FRAME_SECONDS = {"xhigh": 0.1, "max": 0.15}


def effort_label_fragments(label: str, *, frame: int | None = None) -> list[tuple[str, str]]:
    """高亮档位的文字样式；静态调用不启动计时器。"""
    key = label.casefold()
    if key == "max":
        return [(_PALETTE[((frame or 0) + i) % len(_PALETTE)], char) for i, char in enumerate(label)]
    style = f"class:effort-{key}"
    if key == "xhigh" and frame is not None:
        # 五帧扫光，接着五帧纯紫。未选中时不播放。
        return [("class:effort-glint" if i == frame % 10 else style, char) for i, char in enumerate(label)]
    return [(style if style in _PALETTE else "class:suggestion", label)]


class EffortAnimation:
    """每次绘制只预约下一次颜色变化。关闭选择器、切到静态档位或无色时不轮询。"""

    def __init__(self, enabled: bool) -> None:
        self._enabled = enabled
        self._label = ""
        self._start = 0.0
        self._timer: asyncio.TimerHandle | None = None

    def close(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._label = ""

    def frame(self, label: str) -> int | None:
        key = label.casefold()
        if key != self._label:
            self.close()
        interval = _FRAME_SECONDS.get(key)
        if not self._enabled or interval is None:
            return None
        loop = asyncio.get_running_loop()
        if not self._label:
            self._label = key
            self._start = loop.time()
        frame = int((loop.time() - self._start + 1e-9) / interval)
        if self._timer is None:
            invalidate = get_app().invalidate

            def redraw() -> None:
                self._timer = None
                invalidate()

            advance = 10 - frame % 10 if key == "xhigh" and frame % 10 >= 5 else 1
            self._timer = loop.call_at(self._start + (frame + advance) * interval, redraw)
        return frame


def effort_track(
    labels: Sequence[str], *, selection: int | None, width: int, current: int | None = None,
    frame: int | None = None, targets: dict[tuple[int, int], int] | None = None,
) -> list[list[tuple[str, str]]]:
    """两端箭头、上排节点、下排名称。宽度不够时保留焦点附近的连续档位。"""
    if targets is not None:
        targets.clear()
    if not labels:
        return []
    width = min(86, max(1, width))
    # 无显式档位时以第一档为裁剪锚点，但不高亮也不提交第一档。
    anchor = min(max(0, selection or 0), len(labels) - 1)
    selection = -1 if selection is None else anchor
    sizes = [calculate_display_width(label) + (2 if i == current else 0) for i, label in enumerate(labels)]
    # 两端箭头及留白各占两列，档位间至少一列，每个节点对准名称（不含 ✔）中心。
    start, end = 0, len(labels)
    spare = width - 4 - sum(sizes) - (len(labels) - 1)
    while spare < 0 and end - start > 1:
        if anchor - start > end - 1 - anchor:
            spare += sizes[start] + 1
            start += 1
        else:
            end -= 1
            spare += sizes[end] + 1

    focus = effort_label_fragments(labels[anchor])[0][0] if selection >= 0 else "class:inactive"
    selected_name = ([("class:effort-off", labels[anchor])] if labels[anchor].casefold() == "off"
                     else effort_label_fragments(labels[anchor], frame=frame))
    arrow = "class:effort-high"
    if spare < 0:
        text = truncate_with_ellipsis(labels[anchor], width) if width > 1 else "…"
        center = calculate_display_width(text) // 2
        if targets is not None:
            targets[0, center] = anchor
            targets.update({(1, i): anchor for i in range(len(text))})
        fragments = selected_name if selection >= 0 and text == labels[anchor] else [(focus, text)]
        return [[("", " " * center), (focus, "◉" if selection >= 0 else "○")], fragments]

    rail = [(arrow, "◀")]
    names: list[tuple[str, str]] = []
    base = 2
    previous = 0
    name_col = logical_col = 0
    for index in range(start, end):
        left = base + spare * (2 * (index - start) + 1) // (2 * (end - start))
        label = labels[index]
        center = left + calculate_display_width(label) // 2
        if index == start:
            rail.append(("", " " * (center - 1)))
        elif index <= selection:
            rail.append((focus, "━" * (center - previous - 1)))
        else:
            rail.append(("class:subtle", "─" * (center - previous - 1)))
        node = "●" if index < selection else "◉" if index == selection else "○"
        rail.append((focus if index <= selection else "class:inactive", node))
        previous = center

        padding = left - name_col
        names.append(("", " " * padding))
        if index == selection:
            names.extend(selected_name)
        else:
            names.append(("class:inactive", label))
        if index == current:
            names.append(("class:success", " ✔"))
        # prompt_toolkit 将鼠标位置转换为逻辑字符下标，不能用 CJK 的屏幕列数命中。
        logical_col += padding
        if targets is not None:
            targets[0, center] = index
            for col in range(logical_col, logical_col + len(label)):
                targets[1, col] = index
        logical_col += len(label) + (2 if index == current else 0)
        name_col = left + sizes[index]
        base += sizes[index] + 1
    rail.extend([("", " " * (width - previous - 2)), (arrow, "▶")])
    return [rail, names]
