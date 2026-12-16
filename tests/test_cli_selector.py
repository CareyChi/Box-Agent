"""通用列表选择器与标签面板的 pipe-input 测试（U10，ui.md §3.1）。"""

from __future__ import annotations

import asyncio
import io

from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.plain_text import PlainTextOutput

from box_agent import cli_effort, cli_input, cli_theme
from box_agent.cli_input import (
    EFFORT_KEY_HINT,
    MODEL_KEY_HINT,
    PANEL_LIST_KEY_HINT,
    PANEL_TEXT_KEY_HINT,
    PANEL_TEXT_KEY_HINT_SINGLE,
    SELECTOR_KEY_HINT,
    PanelListView,
    ModelSelection,
    PanelTab,
    TerminalInput,
)
from box_agent.cli_renderer import PLAN_APPROVAL_QUESTION
from box_agent.utils import calculate_display_width

GROUPED_CHOICES = [
    ("a1", "Alpha one"),
    ("a2", "Alpha two"),
    ("b1", "Beta one"),
    ("b2", "Beta two"),
]
GROUPS = {"a1": "Group A", "a2": "Group A", "b1": "Group B", "b2": "Group B"}


class FixedSizeOutput(PlainTextOutput):
    """固定列数的终端输出，用于窄终端断言。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__(io.StringIO())
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


def make_terminal(tmp_path, pipe, *, columns: int = 80) -> TerminalInput:
    return TerminalInput(
        workspace=tmp_path,
        history_path=tmp_path / "history",
        commands={},
        theme="plain",
        input=pipe,
        output=FixedSizeOutput(columns),
        todo_panel_formatter=lambda items: [],
    )


def record_frames(monkeypatch) -> list[str]:
    """记录选择器每次渲染的完整文本；frames[-1] 是当前帧。"""

    frames: list[str] = []
    original = cli_input.format_selector_fragments

    def spy(*args, **kwargs):
        fragments = original(*args, **kwargs)
        frames.append("".join(text for _, text in fragments))
        return fragments

    monkeypatch.setattr(cli_input, "format_selector_fragments", spy)
    return frames


def record_effort_frames(monkeypatch) -> list[str]:
    """记录 effort 档位选择器每次渲染的完整文本；frames[-1] 是当前帧。"""

    frames: list[str] = []
    original = cli_input.format_effort_fragments

    def spy(*args, **kwargs):
        fragments = original(*args, **kwargs)
        frames.append("".join(text for _, text in fragments))
        return fragments

    monkeypatch.setattr(cli_input, "format_effort_fragments", spy)
    return frames


def inner_lines(text: str) -> list[str]:
    """取选择器顶线下方的正文。"""

    top, *lines = text.splitlines()
    assert set(top) == {"▔"}
    assert not any(char in text for char in "╭╮╰╯│")
    return lines


def compact(text: str) -> str:
    return "".join(text.split())


async def wait_for_frame(frames, predicate, timeout: float = 2.0) -> None:
    """等待选择器渲染出满足条件的帧；frames[-1] 是当前帧。"""

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if frames and predicate(frames[-1]):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("选择器状态未在预期时间内更新")


# ---------------------------------------------------------------------------
# 选择器：分组、跨组编号、筛选后隐藏空组名、按键提示
# ---------------------------------------------------------------------------


def test_selector_groups_numbering_filter_and_key_hint(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 组名单独占一行、编号跨组连续、按键提示在列表下方
        pending = asyncio.create_task(
            terminal.choose("Pick", GROUPED_CHOICES, "a1", groups=GROUPS)
        )
        await asyncio.sleep(0.1)
        frame = frames[-1]
        assert "Group A" in frame and "Group B" in frame
        assert "❯ 1. Alpha one" in frame
        assert "2. Alpha two" in frame and "3. Beta one" in frame and "4. Beta two" in frame
        assert SELECTOR_KEY_HINT in frame

        # 跨组编号的数字键直选
        pipe.send_text("3")
        assert await asyncio.wait_for(pending, 2) == "b1"

        # 筛选后组内选项全部被筛掉的组名不显示
        pending = asyncio.create_task(
            terminal.choose("Pick", GROUPED_CHOICES, groups=GROUPS)
        )
        await asyncio.sleep(0.1)
        pipe.send_text("beta")
        await asyncio.sleep(0.1)
        frame = frames[-1]
        assert "Filter: beta" in frame
        assert "Group B" in frame
        assert "Group A" not in frame
        assert "Alpha one" not in frame
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "b1"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_selector_key_hint_hidden_when_footer_disabled(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        pending = asyncio.create_task(
            terminal.choose("Pick", GROUPED_CHOICES, footer=False)
        )
        await asyncio.sleep(0.1)
        assert "1. Alpha one" in frames[-1]
        assert SELECTOR_KEY_HINT not in frames[-1]
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

        # 计划批准与模型选择器不显示按键提示
        pending = asyncio.create_task(terminal.choose_plan_approval())
        await asyncio.sleep(0.1)
        assert PLAN_APPROVAL_QUESTION in frames[-1]
        assert SELECTOR_KEY_HINT not in frames[-1]
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) == "reject"

        pending = asyncio.create_task(terminal.choose_model("Model", GROUPED_CHOICES))
        await asyncio.sleep(0.1)
        assert "1. Alpha one" in frames[-1]
        assert SELECTOR_KEY_HINT not in frames[-1]
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 模型选择器与 effort 档位选择器（U11，ui.md §5.5）
# ---------------------------------------------------------------------------


def focused(frame: str, label: str) -> bool:
    """轨道上的选中节点必须正对真实档名，不只判断该名称在列表里出现。"""
    lines = frame.splitlines()
    for row, rail in enumerate(lines[:-1]):
        if "◉" in rail:
            start = rail.index("◉") - len(label) // 2
            return lines[row + 1][start:start + len(label)] == label
    return False


def test_model_selector_selects_current_shows_key_hint_and_adjusts_effort(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 打开时选中当前模型，底部提示按 ui.md §5.5
        pending = asyncio.create_task(terminal.choose_model(
            "Model", GROUPED_CHOICES, current="b1",
            effort_options=["default", "low", "high"], current_effort="low"))
        await wait_for_frame(frames, lambda frame: focused(frame, "low"))
        frame = frames[-1]
        assert "❯ 3. Beta one" in frame
        assert compact(MODEL_KEY_HINT) in compact("".join(inner_lines(frame)))
        assert focused(frame, "low") and "defaultlowhigh" in compact(frame)

        # ←/→ 调节 effort，Enter 保存为默认
        pipe.send_text("\x1b[C")
        await wait_for_frame(frames, lambda frame: focused(frame, "high"))
        assert focused(frames[-1], "high")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == ModelSelection(
            value="b1", effort="high", save_default=True)

        # s 只用于本会话
        pending = asyncio.create_task(terminal.choose_model("Model", GROUPED_CHOICES, current="a2"))
        await wait_for_frame(frames, lambda frame: "❯ 2. Alpha two" in frame)
        pipe.send_text("s")
        assert await asyncio.wait_for(pending, 2) == ModelSelection(
            value="a2", effort=None, save_default=False)

        # Esc 取消
        pending = asyncio.create_task(terminal.choose_model("Model", GROUPED_CHOICES, current="a1"))
        await wait_for_frame(frames, lambda frame: "❯ 1. Alpha one" in frame)
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_model_selector_uses_focused_effort_labels_and_submits_row_ids(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    values = [("0", "same (alpha)"), ("1", "same (beta)"), ("2", "plain")]
    default = ("default", "Provider default")
    choices = {
        "0": [default, ("off", "Off"), ("level_1", "Quick"), ("level_3", "Balanced"), ("level_5", "Deep")],
        "1": [default, ("level_1", "Minimal"), ("level_5", "Thorough")],
    }

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        def start():
            frames.clear()
            return asyncio.create_task(terminal.choose_model(
                "Model", values, current="0", effort_options=choices, current_effort="level_3"))

        pending = start()
        await wait_for_frame(frames, lambda frame: focused(frame, "Balanced"))
        pipe.send_text("\x1b[B")
        await wait_for_frame(frames, lambda frame: focused(frame, "Thorough"))
        pipe.send_text("\x1b[C")
        await wait_for_frame(frames, lambda frame: focused(frame, "Provider default"))
        pipe.send_text("\x1b[C")
        await wait_for_frame(frames, lambda frame: focused(frame, "Minimal"))
        pipe.send_text("\x1b[C")
        await wait_for_frame(frames, lambda frame: focused(frame, "Thorough"))
        pipe.send_text("\x1b[B")
        await wait_for_frame(frames, lambda frame: "❯ 3. plain" in frame)
        assert "◉" not in frames[-1] and "Provider default" not in frames[-1]
        pipe.send_text("\x1b[C\x1b[A")
        await wait_for_frame(frames, lambda frame: focused(frame, "Thorough"))
        pipe.send_text("s")
        assert await asyncio.wait_for(pending, 2) == ModelSelection("1", "level_5", False)

        pending = start()
        await wait_for_frame(frames, lambda frame: focused(frame, "Balanced"))
        pipe.send_text("beta\x1b[D")
        await wait_for_frame(frames, lambda frame: focused(frame, "Minimal"))
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == ModelSelection("1", "level_1", True)

        pending = start()
        await wait_for_frame(frames, lambda frame: focused(frame, "Balanced"))
        pipe.send_text("2")
        assert await asyncio.wait_for(pending, 2) == ModelSelection("1", "level_5", True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_model_selector_hidden_default_focuses_middle_or_only_off(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    values = [("0", "Alpha"), ("1", "Beta"), ("2", "Gamma")]
    choices = {"0": [("low", "Low"), ("high", "High")], "1": [("off", "Off")]}

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        async def start(current_effort="default"):
            frames.clear()
            pending = asyncio.create_task(terminal.choose_model(
                "Model", values, current="0", effort_options=choices, current_effort=current_effort))
            await wait_for_frame(frames, lambda frame: "Low" in frame)
            assert "Provider default" not in frames[-1]
            return pending

        pending = await start()
        assert focused(frames[-1], "High")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == ModelSelection("0", "high", True)

        pending = await start()
        pipe.send_text("\x1b[C")
        await wait_for_frame(frames, lambda frame: focused(frame, "Low"))
        pipe.send_text("\x1b[D")
        await wait_for_frame(frames, lambda frame: focused(frame, "High"))
        pipe.send_text("s")
        assert await asyncio.wait_for(pending, 2) == ModelSelection("0", "high", False)

        pending = await start("withdrawn")
        assert focused(frames[-1], "High")
        pipe.send_text("\x1b[D")
        await wait_for_frame(frames, lambda frame: focused(frame, "Low"))
        pipe.send_text("\x1b[B")
        await wait_for_frame(frames, lambda frame: focused(frame, "Off"))
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == ModelSelection("1", "off", True)

        pending = await start("high")
        pipe.send_text("2")
        assert await asyncio.wait_for(pending, 2) == ModelSelection("1", "off", True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_model_scrollbar_tracks_selection_filter_and_real_viewport(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    values = [(str(i), f"模型 {i} - {'unique' if i == 33 else 'internal'}-{i}") for i in range(34)]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, columns=60)
        pending = asyncio.create_task(terminal.choose_model("Model", values))
        await wait_for_frame(frames, lambda frame: "┃" in frame)
        rows = [line for line in frames[-1].splitlines() if line.endswith(("┃", "│"))]
        assert len(rows) == 18  # 24 行减去会话区、间隔、顶线、标题和两行提示
        assert rows[0].endswith("┃") and rows[-1].endswith("│")
        assert all(calculate_display_width(line) == 60 for line in rows)
        pipe.send_text("\x1b[A")
        await wait_for_frame(frames, lambda frame: "❯ 34. 模型 33 - unique-33" in frame)
        rows = [line for line in frames[-1].splitlines() if line.endswith(("┃", "│"))]
        assert rows[0].endswith("│") and rows[-1].endswith("┃")
        pipe.send_text("unique")
        await wait_for_frame(frames, lambda frame: "Filter: unique" in frame)
        assert "┃" not in frames[-1] and "│" not in frames[-1]
        assert "❯ 1. 模型 33 - unique-33" in frames[-1]
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == ModelSelection("33")

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_effort_gap_counts_towards_model_viewport_and_click_targets():
    positions = {}
    fragments = cli_input.format_selector_fragments(
        "Model", GROUPED_CHOICES, width=32, model_height=8, effort_options=["low", "high"],
        footer="keys", option_rows=positions)
    rows = "".join(text for _, text in fragments).splitlines()
    assert len(rows) == 8 and rows[-1] == "keys"
    assert "high" in rows[3] and rows[4] == "" and "Alpha one" in rows[5]
    assert positions == {5: 0, 6: 1}
    assert rows[5].endswith("┃") and rows[6].endswith("│")

    cli_input.format_selector_fragments(
        "Model", GROUPED_CHOICES, width=32, model_height=5, effort_options=["low", "high"],
        footer="keys", option_rows=positions)
    assert positions == {4: 0}


def test_model_id_stays_dim_and_current_mark_survives_clipping():
    values = [("0", "Model - Preview - raw-123 ✔"), ("1", "名称" * 20 + " - raw-456")]
    positions = {}
    fragments = cli_input.format_selector_fragments(
        "Model", values, width=32, model_height=10, option_rows=positions)
    assert ("class:suggestion", "Model - Preview") in fragments
    assert ("class:inactive", " - raw-123") in fragments
    assert ("class:inactive", " - raw-456") in fragments
    assert ("class:success", " ✔") in fragments
    assert positions == {2: 0, 3: 1}
    lines = "".join(text for _, text in fragments).splitlines()
    assert all(calculate_display_width(line) <= 32 for line in lines)
    assert "…" in lines[-1] and lines[-1].endswith("raw-456")


def test_off_uses_its_own_color_only_when_selected_in_both_pickers():
    model = cli_input.format_selector_fragments("Model", GROUPED_CHOICES, effort_options=["Off", "high"])
    effort = cli_input.format_effort_fragments("Effort", [("off", "off"), ("high", "high")], width=4)
    assert ("class:effort-off", "Off") in model
    assert ("class:effort-off", "off") in effort
    _, names = cli_effort.effort_track(["off", "low"], selection=1, width=32)
    assert ("class:inactive", "off") in names
    for mode, color in (("dark", "d9dee5"), ("light", "6b727d")):
        style = cli_theme.resolve_theme(mode, color=True).style()
        assert style.get_attrs_for_style_str("class:effort-off").color == color


def test_effort_palette_glint_pause_and_rainbow():
    label = cli_effort.effort_label_fragments
    for name in ("low", "medium", "high", "xhigh"):
        assert label(name) == [(f"class:effort-{name}", name)]
    assert label("Balanced", frame=3) == [("class:suggestion", "Balanced")]
    for frame in range(11):
        parts = label("xhigh", frame=frame)
        assert "".join(char for _, char in parts) == "xhigh"
        assert [i for i, (style, _) in enumerate(parts) if style == "class:effort-glint"] == (
            [frame % 10] if frame % 10 < 5 else [])
    palette = ["low", "medium", "high", "xhigh", "max"]
    for frame in range(6):
        assert label("max", frame=frame) == [
            (f"class:effort-{palette[(frame + i) % 5]}", char) for i, char in enumerate("max")]
    assert label("max") == label("max", frame=0)
    light = cli_theme.resolve_theme("light", color=True)
    dark = cli_theme.resolve_theme("dark", color=True)
    assert dark.style().get_attrs_for_style_str("class:effort-glint").color == "dbb8ff"
    light_glint = light.style().get_attrs_for_style_str("class:effort-glint")
    assert light_glint.color == "e5d0ff"
    assert light_glint.bgcolor == light.hex("effort-xhigh")[1:]


def test_effort_track_narrow_labels_and_click_targets():
    labels = ["Provider default", "辅助", "xhigh", "high", "max"]
    for width in (60, 32, 16, 5):
        targets = {}
        rail, names = cli_effort.effort_track(
            labels, selection=3, current=2, width=width, targets=targets)
        track = "".join(text for _, text in rail)
        text = "".join(text for _, text in names)
        assert calculate_display_width(track) <= width
        assert calculate_display_width(text) <= width
        assert "high" in text and targets[0, track.index("◉")] == 3
        assert targets[1, text.rindex("high")] == 3
        if width == 60:
            assert "辅助" in text and "xhigh ✔" in text
            assert targets[1, text.index("xhigh")] == 2


def test_max_rotates_every_150ms_without_slowing_xhigh(monkeypatch):
    async def exercise():
        loop = asyncio.get_running_loop()
        animation = cli_effort.EffortAnimation(True)
        with monkeypatch.context() as patch:
            now = 0.0
            patch.setattr(loop, "time", lambda: now)
            assert animation.frame("max") == 0
            assert animation._timer.when() == 0.15
            now = 0.149
            assert animation.frame("max") == 0
            now = 0.15
            assert animation.frame("max") == 1
            now = 0.749
            assert animation.frame("max") == 4
            now = 0.75
            assert animation.frame("max") == 5
            assert animation.frame("xhigh") == 0
            assert animation._timer.when() == now + 0.1
            now = 0.85
            assert animation.frame("xhigh") == 1
            animation.close()

    asyncio.run(exercise())


def test_effort_animation_disarms_on_static_selection_and_close(tmp_path, monkeypatch):
    for_model = record_frames(monkeypatch)
    for_effort = record_effort_frames(monkeypatch)
    active = []
    original = cli_effort.EffortAnimation

    def capture(enabled):
        animation = original(enabled)
        active.append(animation)
        return animation

    monkeypatch.setattr(cli_input, "EffortAnimation", capture)
    levels = ["low", "xhigh", "max"]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.choose_model(
            "Model", GROUPED_CHOICES, effort_options=levels, current_effort="max"))
        await wait_for_frame(for_model, lambda frame: focused(frame, "max"))
        assert active[-1]._timer is None  # plain 主题
        pipe.send_text("\x03")
        assert await asyncio.wait_for(pending, 2) is None

        terminal.set_theme(cli_theme.resolve_theme("dark", color=True))
        for_model.clear()
        pending = asyncio.create_task(terminal.choose_model(
            "Model", GROUPED_CHOICES, effort_options=levels, current_effort="xhigh"))
        await wait_for_frame(for_model, lambda frame: focused(frame, "xhigh") and active[-1]._timer is not None)
        pipe.send_text("\x1b[D")
        await wait_for_frame(for_model, lambda frame: focused(frame, "low"))
        assert active[-1]._timer is None
        pipe.send_text("\r")
        assert (await asyncio.wait_for(pending, 2)).effort == "low"

        pending = asyncio.create_task(terminal.choose_effort(
            "Reasoning effort", list(zip(levels, levels)), current="max"))
        await wait_for_frame(for_effort, lambda frame: focused(frame, "max") and active[-1]._timer is not None)
        timer = active[-1]._timer
        await wait_for_frame(for_effort, lambda frame: active[-1]._timer is not None and active[-1]._timer is not timer)
        pipe.send_text("\x03")
        assert await asyncio.wait_for(pending, 2) is None
        assert active[-1]._timer is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_model_selector_filter_ignores_the_current_item_mark(tmp_path, monkeypatch):
    """筛选不匹配当前项标记 ✔；显示与返回值不变。"""

    frames = record_frames(monkeypatch)
    values = [("0", "alpha-model ✔"), ("1", "beta-model")]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 打开时当前项仍标 ✔
        pending = asyncio.create_task(terminal.choose_model("Model", values, current="0"))
        await asyncio.sleep(0.1)
        assert "alpha-model ✔" in frames[-1]

        # 只输入标记时没有匹配项，Enter 不确认
        pipe.send_text("✔")
        await asyncio.sleep(0.1)
        frame = frames[-1]
        assert "No matching options" in frame
        assert "alpha-model" not in frame
        pipe.send_text("\r")
        await asyncio.sleep(0.1)
        assert not pending.done()
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

        # 按模型名筛选：显示保留标记，返回值不变
        pending = asyncio.create_task(terminal.choose_model("Model", values, current="0"))
        await asyncio.sleep(0.1)
        pipe.send_text("alpha")
        await asyncio.sleep(0.1)
        assert "alpha-model ✔" in frames[-1]
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == ModelSelection(
            value="0", effort=None, save_default=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_effort_selector_hidden_default_uses_middle_before_navigation(tmp_path, monkeypatch):
    frames = record_effort_frames(monkeypatch)
    values = [("off", "Off"), ("low", "low"), ("high", "high")]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        for keys, expected in (("\r", ModelSelection(value="high", save_default=True)),
                               ("s", ModelSelection(value="high", save_default=False)),
                               ("\x1b[C\r", ModelSelection(value="off", save_default=True)),
                               ("\x1b[Ds", ModelSelection(value="low", save_default=False))):
            frames.clear()
            pending = asyncio.create_task(terminal.choose_effort("Reasoning effort", values, current="default"))
            await wait_for_frame(frames, lambda frame: "Off" in frame)
            assert focused(frames[-1], "high")
            pipe.send_text(keys)
            assert await asyncio.wait_for(pending, 2) == expected

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_effort_selector_shows_track_with_current_mark_and_save_modes(tmp_path, monkeypatch):
    frames = record_effort_frames(monkeypatch)
    values = [("default", "Provider default"), ("low", "low"), ("high", "high")]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 分段轨道：选中当前值、当前值标 ✔、底部提示
        pending = asyncio.create_task(terminal.choose_effort("Reasoning effort", values, current="low"))
        await wait_for_frame(frames, lambda frame: focused(frame, "low") and "low ✔" in frame)
        frame = frames[-1]
        lines = inner_lines(frame)
        assert lines[0].rstrip() == "Reasoning effort"
        assert lines[1].startswith("◀") and lines[1].endswith("▶")
        assert "●" in lines[1] and "◉" in lines[1] and "○" in lines[1]
        assert compact(lines[2]) == "Providerdefaultlow✔high"
        assert lines[3] == "" and lines[4].strip()
        assert compact(EFFORT_KEY_HINT) in compact("".join(lines))

        # → 移动选中项，Enter 保存为默认
        pipe.send_text("\x1b[C")
        await wait_for_frame(frames, lambda frame: focused(frame, "high"))
        assert focused(frames[-1], "high")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == ModelSelection(value="high", save_default=True)

        # s 只用于本会话
        pending = asyncio.create_task(terminal.choose_effort("Reasoning effort", values, current="high"))
        await wait_for_frame(frames, lambda frame: focused(frame, "high") and "high ✔" in frame)
        pipe.send_text("\x1b[D")
        await wait_for_frame(frames, lambda frame: focused(frame, "low"))
        assert focused(frames[-1], "low")
        pipe.send_text("s")
        assert await asyncio.wait_for(pending, 2) == ModelSelection(value="low", save_default=False)

        # Esc 取消
        pending = asyncio.create_task(terminal.choose_effort("Reasoning effort", values, current="default"))
        await wait_for_frame(frames, lambda frame: focused(frame, "Provider default") and "Provider default ✔" in frame)
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 标签面板：标签切换、选中项保留、筛选词清空、只读页滚动与 Esc
# ---------------------------------------------------------------------------


def test_panel_switches_tabs_keeps_selection_and_clears_filter(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    tabs = [
        PanelTab("First", values=[("a", "Alpha"), ("b", "Beta")]),
        PanelTab("Second", values=[("c", "Gamma"), ("d", "Delta")]),
        PanelTab("Info", lines=[f"line {index}" for index in range(15)]),
    ]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 标题下方一行标签名，列表页显示列表按键提示
        pending = asyncio.create_task(terminal.show_panel("Panel", tabs))
        await wait_for_frame(frames, lambda frame: "❯ 1. Alpha" in frame)
        frame = frames[-1]
        assert "First" in frame and "Second" in frame and "Info" in frame
        assert "❯ 1. Alpha" in frame
        assert PANEL_LIST_KEY_HINT in frame

        # 第一个标签 ↓ 选第二项，→ 切到第二个标签并选中其第二项，← 切回后选中项保留
        pipe.send_text("\x1b[B")
        pipe.send_text("\x1b[C")
        await wait_for_frame(frames, lambda frame: "❯ 1. Gamma" in frame)
        assert "❯ 1. Gamma" in frames[-1]
        pipe.send_text("\x1b[B")
        await wait_for_frame(frames, lambda frame: "❯ 2. Delta" in frame)
        assert "❯ 2. Delta" in frames[-1]
        pipe.send_text("\x1b[D")
        await wait_for_frame(frames, lambda frame: "❯ 2. Beta" in frame)
        assert "❯ 2. Beta" in frames[-1]
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == (0, "b")
        # 等上一个面板的输入读取收尾，再复用同一个输入管道
        await asyncio.sleep(0.2)

        # 输入筛选词后用 Tab 切到第二个标签，再 Shift+Tab 切回：筛选词已清空
        pending = asyncio.create_task(terminal.show_panel("Panel", tabs))
        await wait_for_frame(frames, lambda frame: "❯ 1. Alpha" in frame)
        pipe.send_text("alp")
        await wait_for_frame(frames, lambda frame: "Filter: alp" in frame)
        assert "Filter: alp" in frames[-1]
        pipe.send_text("\t")
        await wait_for_frame(frames, lambda frame: "❯ 1. Gamma" in frame)
        assert "❯ 1. Gamma" in frames[-1]
        pipe.send_text("\x1b[Z")
        await wait_for_frame(
            frames, lambda frame: "Filter:" not in frame and "❯ 1. Alpha" in frame)
        frame = frames[-1]
        assert "Filter:" not in frame
        assert "❯ 1. Alpha" in frame and "2. Beta" in frame

        # Tab 两次到只读页：只读按键提示，Enter 无动作
        pipe.send_text("\t\t")
        await wait_for_frame(frames, lambda frame: "line 0" in frame)
        frame = frames[-1]
        assert "line 0" in frame
        assert PANEL_TEXT_KEY_HINT in frame
        pipe.send_text("\r")
        await asyncio.sleep(0.1)
        assert not pending.done()
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_settings_list_follows_three_quarters_and_restores_focus_on_reopen(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    view = PanelListView()
    values = [(str(i), f"Option-{i:02}  on") for i in range(30)]
    tabs = [PanelTab("Config", values=values, list_view=view, adjustable=frozenset({"14"})),
            PanelTab("Status", lines=["status-line"])]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        apps = []
        track = terminal._track_activity

        def capture(app):
            apps.append(app)
            return track(app)

        monkeypatch.setattr(terminal, "_track_activity", capture)
        pending = asyncio.create_task(terminal.show_panel("Settings", tabs))
        await wait_for_frame(frames, lambda text: "❯ 1. Option-00" in text)
        pipe.send_text("\x1b[B" * 7)
        await wait_for_frame(frames, lambda text: "❯ 8. Option-07" in text)
        assert view.offset == 0
        pipe.send_text("\x1b[B")
        await wait_for_frame(frames, lambda text: "❯ 9. Option-08" in text)
        assert view.offset == 1  # 未到可视末行时已开始滚动
        pipe.send_text("\x1b[B" * 10)
        await wait_for_frame(frames, lambda text: "❯ 19. Option-18" in text)
        assert view.offset == 11
        pipe.send_text("\x1b[A" * 6)
        await wait_for_frame(frames, lambda text: "❯ 13. Option-12" in text)
        assert view.offset == 10  # 向上同样提前移动视口
        pipe.send_text("\x1b[B" * 2)
        await wait_for_frame(frames, lambda text: "❯ 15. Option-14  ◂ on ▸" in text)
        pipe.send_text("\x1b[C")
        assert await asyncio.wait_for(pending, 2) == (0, "14")
        assert terminal.last_panel_key == "right" and view.offset == 10
        values[14] = ("14", "Option-14  off")
        pending = asyncio.create_task(terminal.show_panel("Settings", tabs))
        await wait_for_frame(frames, lambda text: "❯ 15. Option-14  ◂ off ▸" in text)
        assert view.offset == 10

        # 缩到只能显示一项时，仍保留选中态，可以继续浏览或用 Tab 切页。
        monkeypatch.setattr(apps[-1].output, "get_size", lambda: Size(rows=6, columns=80))
        apps[-1].invalidate()
        await wait_for_frame(frames, lambda text: text.count("Option-") == 1 and "❯ 15." in text)
        pipe.send_text("\x1b[A")
        await wait_for_frame(frames, lambda text: "❯ 14. Option-13" in text)
        pipe.send_text("\x1b[D")  # 非可调项的左键不会切走标签
        pipe.send_text("\t")
        await wait_for_frame(frames, lambda text: "status-line" in text)
        pipe.send_text("\x1b[Z")
        await wait_for_frame(frames, lambda text: "❯ 14. Option-13" in text)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == (0, "13")
        assert terminal.last_panel_key is None and view.selected == "13"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_panel_readonly_page_scrolls_and_escape_closes(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    tabs = [
        PanelTab("First", values=[("a", "Alpha")]),
        PanelTab("Info", lines=[f"line {index}" for index in range(15)]),
    ]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.show_panel("Panel", tabs, initial=1))
        await asyncio.sleep(0.1)
        frame = frames[-1]
        assert "line 0" in frame and "line 9" in frame
        assert "line 10" not in frame
        assert PANEL_TEXT_KEY_HINT in frame
        assert PANEL_LIST_KEY_HINT not in frame

        # ↓ 滚动三行
        for _ in range(3):
            pipe.send_text("\x1b[B")
            await asyncio.sleep(0.05)
        frame = frames[-1]
        assert "line 3" in frame and "line 12" in frame
        assert "line 0" not in frame and "line 13" not in frame

        # 滚到底后停在末行
        pipe.send_text("\x1b[B" * 10)
        await asyncio.sleep(0.1)
        frame = frames[-1]
        assert "line 5" in frame and "line 14" in frame
        assert "line 4" not in frame

        # Enter 在只读页无动作
        pipe.send_text("\r")
        await asyncio.sleep(0.1)
        assert not pending.done()

        # ↑ 回到首行后 Esc 关闭
        pipe.send_text("\x1b[A" * 20)
        await asyncio.sleep(0.1)
        assert "line 0" in frames[-1]
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 标签面板：Space 确认；当前标签样式类
# ---------------------------------------------------------------------------


def test_panel_space_confirms_on_list_page_and_is_inert_elsewhere(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    tabs = [
        PanelTab("First", values=[("a", "Alpha"), ("b", "Beta")]),
        PanelTab("Info", lines=["line 0"]),
    ]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 列表页 Space 与 Enter 同义
        pending = asyncio.create_task(terminal.show_panel("Panel", tabs))
        await asyncio.sleep(0.1)
        pipe.send_text("\x1b[B")
        await asyncio.sleep(0.1)
        pipe.send_text(" ")
        assert await asyncio.wait_for(pending, 2) == (0, "b")

        # 只读页 Space 无动作
        pending = asyncio.create_task(terminal.show_panel("Panel", tabs, initial=1))
        await asyncio.sleep(0.1)
        pipe.send_text(" ")
        await asyncio.sleep(0.1)
        assert not pending.done()
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

        # choose 不变：Space 仍是筛选词
        pending = asyncio.create_task(terminal.choose("Pick", GROUPED_CHOICES))
        await asyncio.sleep(0.1)
        pipe.send_text(" ")
        await asyncio.sleep(0.1)
        assert "Filter:" in frames[-1]
        assert not pending.done()
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_single_tab_panel_hides_tab_row_and_switch_hint(tmp_path, monkeypatch):
    """只有一个标签时不显示标签名行，按键提示省去切换项（ui.md §3.1）。"""

    frames = record_frames(monkeypatch)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 只读页：标题下没有标签名行，按键提示只有 Esc to close
        pending = asyncio.create_task(
            terminal.show_panel("Todos", [PanelTab("Todos", lines=["No todos currently tracked"])])
        )
        await wait_for_frame(frames, lambda frame: "No todos currently tracked" in frame)
        frame = frames[-1]
        lines = [line.rstrip() for line in inner_lines(frame)]
        assert lines[0] == "Todos"
        assert "Todos" not in lines[1:]
        assert PANEL_TEXT_KEY_HINT_SINGLE in frame
        assert "switch" not in frame
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

        # 列表页：按键提示是选择器的提示，没有切换项
        pending = asyncio.create_task(
            terminal.show_panel("Panel", [PanelTab("Only", values=[("a", "Alpha")])])
        )
        await wait_for_frame(frames, lambda frame: "❯ 1. Alpha" in frame)
        frame = frames[-1]
        lines = [line.rstrip() for line in inner_lines(frame)]
        assert lines[0] == "Panel"
        assert "Only" not in lines[1:]
        assert SELECTOR_KEY_HINT in frame
        assert "switch" not in frame
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_choose_filter_ignores_the_current_item_mark(tmp_path, monkeypatch):
    """通用选择器筛选不匹配当前项标记 ✔；显示与返回值不变。"""

    frames = record_frames(monkeypatch)
    values = [("0", "alpha-theme ✔"), ("1", "beta-theme")]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)

        # 打开时当前项仍标 ✔
        pending = asyncio.create_task(terminal.choose("Theme", values, current="0"))
        await wait_for_frame(frames, lambda frame: "alpha-theme ✔" in frame)
        assert "alpha-theme ✔" in frames[-1]

        # 只输入标记时没有匹配项，Enter 不确认
        pipe.send_text("✔")
        await wait_for_frame(frames, lambda frame: "No matching options" in frame)
        frame = frames[-1]
        assert "No matching options" in frame
        assert "alpha-theme" not in frame
        pipe.send_text("\r")
        await asyncio.sleep(0.1)
        assert not pending.done()
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

        # 按名称筛选：显示保留标记，返回值不变
        pending = asyncio.create_task(terminal.choose("Theme", values, current="0"))
        await wait_for_frame(frames, lambda frame: "alpha-theme ✔" in frame)
        pipe.send_text("alpha")
        await wait_for_frame(frames, lambda frame: "Filter: alpha" in frame)
        assert "alpha-theme ✔" in frames[-1]
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "0"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_current_tab_uses_theme_style_class_without_inline_reverse():
    fragments = cli_input.format_selector_fragments(
        "Panel", [], tabs=[("First", True), ("Second", False)]
    )
    styles = {style for style, _ in fragments}
    assert "class:selector-tab.current" in styles
    assert all("reverse" not in style for style in styles)

    theme = cli_theme.resolve_theme("dark", color=True)
    assert theme.style_rules()["selector-tab.current"] == f"#000000 bg:{theme.hex('suggestion')}"
    assert "selector-tab.current" not in cli_theme.resolve_theme("plain").style_rules()
    assert "selector-tab.current" not in cli_theme.resolve_theme(
        "dark", env={"NO_COLOR": "1"}
    ).style_rules()


# ---------------------------------------------------------------------------
# 窄终端（60 列）：标签名与按键提示按显示宽度折行
# ---------------------------------------------------------------------------


def test_selector_and_panel_wrap_at_sixty_columns(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    long_title = "标签名称很长很长很长很长很长很长很长很长很长很长很长很长"
    tabs = [
        PanelTab(long_title, values=[("a", "Alpha"), ("b", "Beta")]),
        PanelTab("第二个标签名称同样很长很长很长很长很长很长很长很长", lines=["line 0"]),
    ]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, columns=60)

        pending = asyncio.create_task(terminal.show_panel("Panel", tabs))
        await asyncio.sleep(0.1)
        frame = frames[-1]
        assert frame.splitlines()[0] == "▔" * 60
        inner = inner_lines(frame)
        for line in inner:
            assert calculate_display_width(line) <= 60
        # 标签名与按键提示折行后文字完整、不被截断
        assert PANEL_LIST_KEY_HINT not in frame
        content = compact("".join(inner))
        for expected in (long_title, tabs[1].title, PANEL_LIST_KEY_HINT):
            assert compact(expected) in content
        assert "…" not in frame
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

        pending = asyncio.create_task(
            terminal.choose("Pick", GROUPED_CHOICES, groups=GROUPS)
        )
        await asyncio.sleep(0.1)
        frame = frames[-1]
        assert frame.splitlines()[0] == "▔" * 60
        for line in inner_lines(frame):
            assert calculate_display_width(line) <= 60
        assert SELECTOR_KEY_HINT in frame
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


_WINDOW_OPTIONS = {
    "window": 300_000, "default": 400_000, "custom": True,
    "choices": list(range(100_000, 1_000_001, 100_000)),
}


def test_autocompact_layout_and_small_model_auto():
    def render(options, selection=3, width=120, rows=30):
        fragments = cli_input.format_autocompact_fragments(
            model="Sonnet 5.5", options=options, selection=selection, width=width, rows=rows,
        )
        result = "".join(t for _, t in fragments).splitlines()
        assert all(calculate_display_width(line) <= width for line in result)
        return result

    lines = render(_WINDOW_OPTIONS)
    assert lines[0] == "▔" * 120
    assert lines[1:3] == ["  Auto-compact window", "  Current setting for Sonnet 5.5: 300k tokens (from settings)"]
    assert lines[4].startswith("  Auto-compact runs as the context nears this size")
    assert "strongly recommended" in lines[6]
    assert lines[7] == "  You can override it below."
    assert lines[9] == "  Window: 300k tokens"
    assert lines[10].index("▲") == lines[11].index("300k") + 1
    assert lines[11].split() == ["auto", "100k", "200k", "300k", "400k", "500k",
                                 "600k", "700k", "800k", "900k", "1m"]
    assert lines[13] == "  ←/→ to adjust · enter to apply · esc to cancel"
    assert render(_WINDOW_OPTIONS, 0)[9] == "  Window: auto (400k)"
    small = dict(window=65536, default=65536, custom=False, choices=[65536])
    assert render(small, 0)[9] == "  Window: auto (65.536k)"
    assert "65.536k" in render(small, 1)[11]
    narrow = render(_WINDOW_OPTIONS, 10, 22, 10)
    assert "1m" in narrow[-2] and "▲" in narrow[-3]


def test_autocompact_arrows_move_enter_saves_escape_cancels(tmp_path, monkeypatch):
    frames = []
    original = cli_input.format_autocompact_fragments

    def record(**kwargs):
        fragments = original(**kwargs)
        frames.append("".join(t for _, t in fragments))
        return fragments

    monkeypatch.setattr(cli_input, "format_autocompact_fragments", record)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(terminal.choose_autocompact("MiniMax M4", _WINDOW_OPTIONS))
        await wait_for_frame(frames, lambda f: "Window: 300k tokens" in f)
        pipe.send_text("\x1b[C")
        await wait_for_frame(frames, lambda f: "Window: 400k tokens" in f)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "400000"
        frames.clear()
        pending = asyncio.create_task(terminal.choose_autocompact("MiniMax M4", _WINDOW_OPTIONS))
        await wait_for_frame(frames, lambda f: "Window: 300k tokens" in f)
        pipe.send_text("\x1b[D" * 4)
        await wait_for_frame(frames, lambda f: "Window: auto (400k)" in f)
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "auto"
        frames.clear()
        pending = asyncio.create_task(terminal.choose_autocompact("MiniMax M4", _WINDOW_OPTIONS))
        await wait_for_frame(frames, lambda f: "Window: 300k tokens" in f)
        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
