"""终端通知与终端标题（U23a，ui.md §5.7）。

本模块产生终端序列并调度回合内的标题帧：通知通道由调用方按用户设置 `preferredNotifChannel` 给出，
`auto` 按当前终端能力决定用哪种序列；标题由会话名称或首条提示生成。
设置读写、回合事件与标题落地由调用方负责。
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager

from .utils import truncate_with_ellipsis

__all__ = [
    "CHANNEL_AUTO",
    "CHANNEL_BELL",
    "CHANNEL_DISABLED",
    "CHANNEL_GHOSTTY",
    "CHANNEL_ITERM2",
    "CHANNEL_KITTY",
    "DEFAULT_TITLE_NAME",
    "IDLE_SECONDS",
    "NOTIFICATION_TITLE",
    "PERMISSION_MESSAGE",
    "TITLE_MAX_WIDTH",
    "TITLE_PREFIX",
    "WAITING_MESSAGE",
    "Notifier",
    "active_title",
    "notification_sequence",
    "title_sequence",
    "title_text",
]

CHANNEL_AUTO = "auto"
CHANNEL_BELL = "terminal_bell"
CHANNEL_ITERM2 = "iterm2"
CHANNEL_KITTY = "kitty"
CHANNEL_GHOSTTY = "ghostty"
CHANNEL_DISABLED = "notifications_disabled"

WAITING_MESSAGE = "Box Agent is waiting for your input"
PERMISSION_MESSAGE = "Box Agent needs your permission"
# Ghostty 的 OSC 777 需要标题与正文两段，这里用应用名作标题。
NOTIFICATION_TITLE = "Box Agent"

# 距最后一次按键超过该秒数才通知一次（ui.md §5.7）。
IDLE_SECONDS = 6.0

TITLE_PREFIX = "✳ "
_ACTIVE_ICONS = ("◐", "◑")
TITLE_MAX_WIDTH = 40
DEFAULT_TITLE_NAME = "Box Agent"

BELL = "\x07"

# 标题是终端解释的文本：控制字符与转义序列都要去掉，否则终端会按序列解释标题。
_CONTROL_PATTERN = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?"
    r"|\x1b[ -/]*[@-~]"
    r"|[\x00-\x1f\x7f-\x9f]"
)


def notification_sequence(
    channel: str, message: str, *, environment: Mapping[str, str] | None = None
) -> str:
    """按通道返回终端通知序列；不通知时返回空串。

    `auto` 在 iTerm2 用 OSC 9、Kitty 用 OSC 99、Ghostty 用 OSC 777，Apple Terminal 响铃，
    其他终端不通知。显式通道不受当前终端限制。
    """

    env = os.environ if environment is None else environment
    if channel == CHANNEL_DISABLED:
        return ""
    if channel == CHANNEL_BELL:
        return BELL
    if channel == CHANNEL_ITERM2:
        return f"\x1b]9;{message}\x07"
    if channel == CHANNEL_KITTY:
        return f"\x1b]99;;{message}\x07"
    if channel == CHANNEL_GHOSTTY:
        return f"\x1b]777;notify;{NOTIFICATION_TITLE};{message}\x07"
    if channel == CHANNEL_AUTO:
        return _auto_sequence(env, message)
    raise ValueError(f"Unknown notification channel: {channel}")


def _auto_sequence(environment: Mapping[str, str], message: str) -> str:
    program = environment.get("TERM_PROGRAM", "").lower()
    if program == "iterm.app":
        return f"\x1b]9;{message}\x07"
    if program == "ghostty":
        return f"\x1b]777;notify;{NOTIFICATION_TITLE};{message}\x07"
    if program == "apple_terminal":
        return BELL
    if environment.get("KITTY_WINDOW_ID") or environment.get("TERM", "").lower() == "xterm-kitty":
        return f"\x1b]99;;{message}\x07"
    return ""


class Notifier:
    """回合结束或出现权限对话时，在用户空闲超过 6 秒后通知一次。"""

    def __init__(
        self,
        channel: Callable[[], str],
        write: Callable[[str], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._channel = channel
        self._write = write
        self._clock = clock
        self._last_keypress: float | None = None

    def note_keypress(self) -> None:
        """记录一次按键，作为空闲判定的起点。"""

        self._last_keypress = self._clock()

    def turn_finished(self) -> None:
        """回合结束：空闲超过 6 秒时通知一次。"""

        self._notify(WAITING_MESSAGE)

    def permission_requested(self) -> None:
        """出现权限对话：空闲超过 6 秒时通知一次。"""

        self._notify(PERMISSION_MESSAGE)

    def _notify(self, message: str) -> None:
        if self._last_keypress is not None:
            if self._clock() - self._last_keypress <= IDLE_SECONDS:
                return
        sequence = notification_sequence(self._channel(), message)
        if sequence:
            self._write(sequence)


def title_text(session_name: str | None, first_prompt: str | None) -> str:
    """生成终端标题：`✳ <名称>`，名称取会话名称，未命名时取首条提示首行。"""

    name = _CONTROL_PATTERN.sub("", (session_name or "").strip())
    if not name and first_prompt:
        first_line = next(
            (line.strip() for line in first_prompt.splitlines() if line.strip()), ""
        )
        name = _CONTROL_PATTERN.sub("", first_line)
    if not name:
        name = DEFAULT_TITLE_NAME
    return TITLE_PREFIX + truncate_with_ellipsis(name, TITLE_MAX_WIDTH)


def title_sequence(text: str) -> str:
    """返回设置终端标题的 OSC 0 序列；空串表示清空标题。"""

    return f"\x1b]0;{text}\x07"


@contextmanager
def active_title(
    write: Callable[[str], None] | None, idle_title: str, *, animate: bool
) -> Iterator[None]:
    """仅在当前回合内轮换标题图标；正文渲染、权限等待和并发工具均不重置计时。"""

    if write is None:
        yield
        return

    name = idle_title.removeprefix(TITLE_PREFIX)
    timer: asyncio.TimerHandle | None = None

    def tick(frame: int) -> None:
        nonlocal timer
        write(title_sequence(f"{_ACTIVE_ICONS[frame]} {name}"))
        if animate:
            timer = asyncio.get_running_loop().call_later(0.5, tick, 1 - frame)

    tick(0)
    try:
        yield
    finally:
        if timer is not None:
            timer.cancel()
        write(title_sequence(idle_title))
