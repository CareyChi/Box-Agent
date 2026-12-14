"""`/resume` 会话选择器的 pipe-input 测试（U12，ui.md §5.5）。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
import io
import os
from pathlib import Path
import time

from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.plain_text import PlainTextOutput

from box_agent import cli_resume
from box_agent.cli_input import TerminalInput
from box_agent.cli_resume import RESUME_KEY_HINT, RESUME_TITLE, choose_session
from box_agent.session_control import SessionEntry, SessionInfo, SessionService
from box_agent.session_log import SessionLog


class FixedSizeOutput(PlainTextOutput):
    """固定列数的终端输出。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__(io.StringIO())
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


def make_terminal(tmp_path, pipe) -> TerminalInput:
    return TerminalInput(
        workspace=tmp_path,
        history_path=tmp_path / "history",
        commands={},
        theme="plain",
        input=pipe,
        output=FixedSizeOutput(),
        todo_panel_formatter=lambda items: [],
    )


def record_frames(monkeypatch) -> list[str]:
    """记录选择器每次渲染的完整文本；frames[-1] 是当前帧。"""

    frames: list[str] = []
    original = cli_resume.format_resume_fragments

    def spy(*args, **kwargs):
        fragments = original(*args, **kwargs)
        frames.append("".join(text for _, text in fragments))
        return fragments

    monkeypatch.setattr(cli_resume, "format_resume_fragments", spy)
    return frames


def inner_lines(text: str) -> list[str]:
    """选择器只有一条顶线；内容行不带左右边框。"""

    header, *lines = text.splitlines()
    assert header == "▔" * 80
    assert all(not line.startswith(("╭", "│", "╰")) for line in lines)
    return lines


def compact(text: str) -> str:
    return "".join(text.split())


async def wait_until(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("选择器状态未在预期时间内更新")


def add_session(service, session_id, cwd, turns, *, title=None, minutes_ago=0):
    """写入一个含若干轮对话的会话；所有事件使用同一时间戳以便断言相对时间。"""

    timestamp = int(time.time() * 1000) - minutes_ago * 60_000
    log = SessionLog.create(service.root, session_id=session_id, cwd=cwd)
    try:
        for number, (prompt, reply) in enumerate(turns, start=1):
            log.append("user/message", {"role": "user", "content": prompt}, surface_op="append",
                       timestamp_ms=timestamp)
            log.append("turn/start", {"turn": number}, timestamp_ms=timestamp)
            log.append("assistant/message",
                       {"turn": number, "step": 1, "message": {"role": "assistant", "content": reply}},
                       surface_op="append", timestamp_ms=timestamp)
            log.append("turn/end", {"turn": number, "reason": "completed"}, timestamp_ms=timestamp)
        if title:
            log.append("cli/metadata", {"title": title}, ignorable=True, timestamp_ms=timestamp)
    finally:
        log.close()


# ---------------------------------------------------------------------------
# 两行条目、相对时间、消息数与底部提示
# ---------------------------------------------------------------------------


def test_resume_selector_lists_two_line_entries_and_resumes_with_enter(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    service = SessionService(tmp_path / "sessions")
    add_session(service, "research", tmp_path, [("First prompt", "done"), ("Second prompt", "done")],
                title="Research session", minutes_ago=2)
    add_session(service, "evidence", tmp_path, [("Find context evidence", "done")], minutes_ago=60)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(choose_session(
            terminal, service, workspace=tmp_path, current="research", rename=service.rename))
        await wait_until(lambda: bool(frames))
        lines = inner_lines(frames[-1])
        assert lines[0] == RESUME_TITLE
        # 用户命名的标题在前，否则用首条提示摘要；第二行是相对时间与消息数
        assert lines[1] == "❯ Research session"
        assert lines[2] == "  2 minutes ago · 4 messages"
        assert lines[3] == "  Find context evidence"
        assert lines[4] == "  1 hour ago · 2 messages"
        assert compact(RESUME_KEY_HINT) in compact("".join(lines))

        # ↓ 移动选中项，Enter 恢复
        pipe.send_text("\x1b[B")
        await wait_until(lambda: inner_lines(frames[-1])[1] == "  Research session")
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "evidence"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 当前目录与全部项目切换、输入即搜索、Esc 关闭
# ---------------------------------------------------------------------------


def test_resume_selector_toggles_projects_searches_and_cancels(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    service = SessionService(tmp_path / "sessions")
    other = tmp_path / "other"
    other.mkdir()
    add_session(service, "workspace", tmp_path, [("workspace prompt", "done")], title="Workspace session")
    add_session(service, "gateway", other, [("deploy the gateway", "done")], title="Other project session")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(choose_session(
            terminal, service, workspace=tmp_path, current="workspace", rename=service.rename))
        await wait_until(lambda: bool(frames))
        frame = frames[-1]
        assert "Workspace session" in frame and "Other project session" not in frame

        # Ctrl+A 在当前目录与全部项目间切换
        pipe.send_text("\x01")
        await wait_until(lambda: "Other project session" in frames[-1])
        assert "Workspace session" in frames[-1]

        # 输入即搜索：匹配用户消息正文
        pipe.send_text("gateway")
        await wait_until(lambda: "Filter: gateway" in frames[-1])
        frame = frames[-1]
        assert "Other project session" in frame and "Workspace session" not in frame

        # 查询词清空后按标题匹配
        pipe.send_text("\x7f" * 7 + "Workspace")
        await wait_until(lambda: "Filter: Workspace" in frames[-1])
        frame = frames[-1]
        assert "Workspace session" in frame and "Other project session" not in frame

        # Space 不进入查询词，而是打开只读预览；Esc 返回列表后查询词仍在
        pipe.send_text(" ")
        await wait_until(lambda: "user: workspace prompt" in frames[-1])
        assert "Filter:" not in frames[-1]
        pipe.send_text("\x1b")
        await wait_until(lambda: "Filter: Workspace" in frames[-1])

        pipe.send_text("\x1b")
        assert await asyncio.wait_for(pending, 2) is None

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# Space 预览与 Esc 返回
# ---------------------------------------------------------------------------


def test_resume_selector_previews_recent_messages_and_escape_returns(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    service = SessionService(tmp_path / "sessions")
    add_session(service, "preview", tmp_path, [(f"prompt {number}", f"reply {number}") for number in range(1, 5)],
                title="Preview session")

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(choose_session(
            terminal, service, workspace=tmp_path, current="preview", rename=service.rename))
        await wait_until(lambda: bool(frames))

        # 只读预览：最近 6 条用户与助手消息
        pipe.send_text(" ")
        await wait_until(lambda: "user: prompt 2" in frames[-1])
        frame = frames[-1]
        assert "assistant: reply 4" in frame
        assert "prompt 1" not in frame

        # Esc 返回列表
        pipe.send_text("\x1b")
        await wait_until(lambda: "❯ Preview session" in frames[-1])
        assert "user: prompt 2" not in frames[-1]

        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "preview"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 列出与搜索覆盖范围内全部会话
# ---------------------------------------------------------------------------


def test_resume_selector_search_covers_sessions_beyond_the_fifty_latest(tmp_path, monkeypatch):
    """搜索与列表覆盖范围内全部会话，不受最近 50 条限制。"""

    frames = record_frames(monkeypatch)
    service = SessionService(tmp_path / "sessions")
    for index in range(55):
        add_session(service, f"many-{index:02d}", tmp_path, [(f"prompt {index}", "done")],
                    minutes_ago=index + 1)
    add_session(service, "oldest", tmp_path, [("needle prompt", "done")], minutes_ago=600)

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(choose_session(
            terminal, service, workspace=tmp_path, current=None, rename=service.rename))
        await wait_until(lambda: bool(frames))

        # 最旧的会话在最近 50 条之外，搜索仍能命中
        pipe.send_text("needle")
        await wait_until(lambda: "needle prompt" in frames[-1])
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "oldest"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 打开时读一次会话，之后在内存中筛选与切换
# ---------------------------------------------------------------------------


class CountingSessions:
    """记录 entries() 调用次数的会话服务替身。"""

    def __init__(self, entries: list[SessionEntry]) -> None:
        self.entries_list = list(entries)
        self.calls = 0

    def entries(self, *, workspace=None, query="", limit=None) -> list[SessionEntry]:
        self.calls += 1
        return list(self.entries_list)


def make_entry(session_id: str, cwd: str, title: str, *, updated_at: int,
               messages: tuple[tuple[str, str], ...] = ()) -> SessionEntry:
    return SessionEntry(
        info=SessionInfo(session_id=session_id, title=title, cwd=cwd, created_at=0,
                         updated_at=updated_at, turns=1, agent="original", model=None,
                         path=Path(f"{session_id}.jsonl")),
        message_count=len(messages),
        preview=messages,
        search_text="\n".join((title, *[text for _, text in messages])),
    )


def test_resume_selector_reads_sessions_once_and_updates_title_after_rename(tmp_path, monkeypatch):
    """打开选择器时读一次会话；筛选、移动与切换范围在内存中完成，重命名只更新内存中的标题。"""

    frames = record_frames(monkeypatch)
    cwd = os.path.normcase(os.path.abspath(str(tmp_path)))
    sessions = CountingSessions([
        make_entry("alpha", cwd, "Alpha session", updated_at=2000,
                   messages=(("user", "alpha prompt"),)),
        make_entry("beta", cwd, "Beta session", updated_at=1000,
                   messages=(("user", "beta prompt"),)),
    ])

    def rename(session_id: str, title: str) -> None:
        sessions.entries_list = [
            replace(entry, info=replace(entry.info, title=title),
                    search_text="\n".join((title, *entry.search_text.split("\n")[1:])))
            if entry.info.session_id == session_id else entry
            for entry in sessions.entries_list
        ]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(choose_session(
            terminal, sessions, workspace=tmp_path, current="alpha", rename=rename))
        await wait_until(lambda: bool(frames))
        assert sessions.calls == 1

        # 输入筛选词与切换当前目录/全部项目都不再读会话日志
        pipe.send_text("beta")
        await wait_until(lambda: "Filter: beta" in frames[-1])
        pipe.send_text("\x01")
        await asyncio.sleep(0.1)
        assert "Filter: beta" in frames[-1]
        assert sessions.calls == 1

        # 重命名只更新内存中的标题，不重读会话日志，选中项保持不变
        pipe.send_text("\x12")
        await wait_until(lambda: "Rename:" in frames[-1])
        pipe.send_text("Renamed")
        await wait_until(lambda: "Rename: Renamed" in frames[-1])
        pipe.send_text("\r")
        await wait_until(lambda: "❯ Renamed" in frames[-1])
        assert sessions.calls == 1

        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "beta"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_resume_selector_rename_keeps_the_entry_and_selection(tmp_path, monkeypatch):
    """重命名只改内存中的标题：条目仍在列表中并保持选中，不重读会话日志。"""

    frames = record_frames(monkeypatch)
    cwd = os.path.normcase(os.path.abspath(str(tmp_path)))
    sessions = CountingSessions([
        make_entry("alpha", cwd, "Alpha session", updated_at=2000,
                   messages=(("user", "alpha prompt"),)),
        make_entry("beta", cwd, "Beta session", updated_at=1000,
                   messages=(("user", "beta prompt"),)),
    ])

    def rename(session_id: str, title: str) -> None:
        sessions.entries_list = [
            replace(entry, info=replace(entry.info, title=title),
                    search_text="\n".join((title, *entry.search_text.split("\n")[1:])))
            if entry.info.session_id == session_id else entry
            for entry in sessions.entries_list
        ]

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(choose_session(
            terminal, sessions, workspace=tmp_path, current="alpha", rename=rename))
        await wait_until(lambda: bool(frames))
        assert sessions.calls == 1

        # ↓ 选中第二个条目，Ctrl+R 重命名
        pipe.send_text("\x1b[B")
        await wait_until(lambda: "❯ Beta session" in frames[-1])
        pipe.send_text("\x12")
        await wait_until(lambda: "Rename:" in frames[-1])
        pipe.send_text("Renamed")
        await wait_until(lambda: "Rename: Renamed" in frames[-1])
        pipe.send_text("\r")
        await wait_until(lambda: "❯ Renamed" in frames[-1])
        # 没有重读会话日志，重命名后的条目仍在列表中并保持选中
        assert sessions.calls == 1
        assert "Alpha session" in frames[-1]

        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "beta"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 预览正文含换行时逐行渲染
# ---------------------------------------------------------------------------


def test_resume_selector_preview_keeps_multiline_messages_inside_the_box(tmp_path, monkeypatch):
    """预览正文含换行时按行拆开渲染，每一行都在框内。"""

    frames = record_frames(monkeypatch)
    service = SessionService(tmp_path / "sessions")
    add_session(service, "multi", tmp_path,
                [("prompt one", "first line\nsecond line\nthird line")])

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(choose_session(
            terminal, service, workspace=tmp_path, current="multi", rename=service.rename))
        await wait_until(lambda: bool(frames))

        pipe.send_text(" ")
        await wait_until(lambda: "assistant: first line" in frames[-1])
        frame = frames[-1]
        lines = inner_lines(frame)
        assert "user: prompt one" in lines
        assert "assistant: first line" in lines
        assert "second line" in [line.strip() for line in lines]
        assert "third line" in [line.strip() for line in lines]
        assert lines[-2:] == [" " * len("assistant: ") + "second line",
                              " " * len("assistant: ") + "third line"]

        pipe.send_text("\x1b")
        await wait_until(lambda: "❯ prompt one" in frames[-1])
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "multi"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# Ctrl+R 重命名
# ---------------------------------------------------------------------------


def test_resume_selector_renames_the_selected_session(tmp_path, monkeypatch):
    frames = record_frames(monkeypatch)
    service = SessionService(tmp_path / "sessions")
    add_session(service, "rename", tmp_path, [("original prompt", "done")])

    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe)
        pending = asyncio.create_task(choose_session(
            terminal, service, workspace=tmp_path, current="rename", rename=service.rename))
        await wait_until(lambda: bool(frames) and "original prompt" in frames[-1])

        # Ctrl+R 后输入新标题，Enter 保存并回到列表
        pipe.send_text("\x12New title\r")
        await wait_until(lambda: "❯ New title" in frames[-1])
        assert service.info("rename").title == "New title"

        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 2) == "rename"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))
