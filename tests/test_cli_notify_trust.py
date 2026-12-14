"""终端通知、终端标题与首次信任对话的单测（U23a，ui.md §5.7、data-model.md §3.6）。

测试只用临时目录，不读写真实的 `~/.box-agent`。
"""

from __future__ import annotations

import asyncio
import io
import json
import re
from pathlib import Path

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.plain_text import PlainTextOutput

from box_agent import cli_input
from box_agent.cli_notify import (
    CHANNEL_AUTO,
    CHANNEL_BELL,
    CHANNEL_DISABLED,
    CHANNEL_GHOSTTY,
    CHANNEL_ITERM2,
    CHANNEL_KITTY,
    IDLE_SECONDS,
    PERMISSION_MESSAGE,
    TITLE_MAX_WIDTH,
    WAITING_MESSAGE,
    Notifier,
    notification_sequence,
    title_sequence,
    title_text,
)
from box_agent.cli_trust import (
    TRUST_EXPLANATION,
    TRUST_FILE_NAME,
    TRUST_KEY_HINT,
    TRUST_NO,
    TRUST_OPTIONS,
    TRUST_SAFETY_CHECK,
    TRUST_TITLE,
    TRUST_YES,
    clear_session_trust,
    is_trusted,
    record_trust,
    trust_dialog,
    trust_key,
)
from box_agent.utils import calculate_display_width


@pytest.fixture(autouse=True)
def isolated_session_trust():
    """本进程内已接受但不落盘的信任键按用例隔离。"""

    clear_session_trust()
    yield
    clear_session_trust()


class FakeClock:
    """可推进的单调时钟。"""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_explicit_channels_emit_their_own_sequence() -> None:
    assert notification_sequence(CHANNEL_BELL, WAITING_MESSAGE) == "\x07"
    assert notification_sequence(CHANNEL_ITERM2, WAITING_MESSAGE) == f"\x1b]9;{WAITING_MESSAGE}\x07"
    assert notification_sequence(CHANNEL_KITTY, WAITING_MESSAGE) == f"\x1b]99;;{WAITING_MESSAGE}\x07"
    assert notification_sequence(
        CHANNEL_GHOSTTY, WAITING_MESSAGE
    ) == f"\x1b]777;notify;Box Agent;{WAITING_MESSAGE}\x07"


def test_disabled_channel_and_unknown_terminal_do_not_notify() -> None:
    assert notification_sequence(CHANNEL_DISABLED, WAITING_MESSAGE) == ""
    assert notification_sequence(
        CHANNEL_AUTO, WAITING_MESSAGE, environment={"TERM": "xterm-256color"}
    ) == ""


def test_auto_channel_follows_the_current_terminal() -> None:
    assert notification_sequence(
        CHANNEL_AUTO, WAITING_MESSAGE, environment={"TERM_PROGRAM": "iTerm.app"}
    ) == f"\x1b]9;{WAITING_MESSAGE}\x07"
    assert notification_sequence(
        CHANNEL_AUTO, WAITING_MESSAGE, environment={"TERM": "xterm-kitty"}
    ) == f"\x1b]99;;{WAITING_MESSAGE}\x07"
    assert notification_sequence(
        CHANNEL_AUTO, WAITING_MESSAGE, environment={"KITTY_WINDOW_ID": "1"}
    ) == f"\x1b]99;;{WAITING_MESSAGE}\x07"
    assert notification_sequence(
        CHANNEL_AUTO, WAITING_MESSAGE, environment={"TERM_PROGRAM": "ghostty"}
    ) == f"\x1b]777;notify;Box Agent;{WAITING_MESSAGE}\x07"
    assert notification_sequence(
        CHANNEL_AUTO, WAITING_MESSAGE, environment={"TERM_PROGRAM": "Apple_Terminal"}
    ) == "\x07"


def test_unknown_channel_is_rejected() -> None:
    with pytest.raises(ValueError):
        notification_sequence("telegram", WAITING_MESSAGE)


def test_notifier_waits_for_six_seconds_of_idle() -> None:
    clock = FakeClock()
    written: list[str] = []
    notifier = Notifier(lambda: CHANNEL_ITERM2, written.append, clock)

    notifier.note_keypress()
    notifier.turn_finished()
    assert written == []

    clock.advance(IDLE_SECONDS + 0.1)
    notifier.turn_finished()
    assert written == [f"\x1b]9;{WAITING_MESSAGE}\x07"]


def test_permission_request_uses_its_own_message() -> None:
    clock = FakeClock()
    written: list[str] = []
    notifier = Notifier(lambda: CHANNEL_ITERM2, written.append, clock)

    notifier.note_keypress()
    clock.advance(IDLE_SECONDS + 1)
    notifier.permission_requested()
    assert written == [f"\x1b]9;{PERMISSION_MESSAGE}\x07"]


def test_notifier_without_any_keypress_notifies() -> None:
    clock = FakeClock()
    written: list[str] = []
    notifier = Notifier(lambda: CHANNEL_BELL, written.append, clock)

    notifier.turn_finished()
    assert written == ["\x07"]


def test_disabled_channel_writes_nothing() -> None:
    clock = FakeClock()
    written: list[str] = []
    notifier = Notifier(lambda: CHANNEL_DISABLED, written.append, clock)

    notifier.turn_finished()
    assert written == []


def test_title_prefers_the_session_name() -> None:
    assert title_text("会话名称", "首条提示") == "✳ 会话名称"


def test_title_falls_back_to_the_first_prompt_line() -> None:
    assert title_text(None, "第一行\n第二行") == "✳ 第一行"
    assert title_text("   ", "第一行\n第二行") == "✳ 第一行"


def test_title_defaults_to_box_agent() -> None:
    assert title_text(None, None) == "✳ Box Agent"
    assert title_text("", "   ") == "✳ Box Agent"


def test_title_is_truncated_to_forty_columns() -> None:
    text = title_text("あ" * 60, None)
    assert calculate_display_width(text) <= 2 + TITLE_MAX_WIDTH
    assert text.startswith("✳ ")


def test_title_drops_control_characters_and_escape_sequences() -> None:
    assert title_text("a\x1b[31mb\x07", None) == "✳ ab"


def test_title_sequence_sets_and_clears_the_title() -> None:
    assert title_sequence("✳ Box Agent") == "\x1b]0;✳ Box Agent\x07"
    assert title_sequence("") == "\x1b]0;\x07"


def test_trust_key_uses_the_git_repository_root(tmp_path: Path) -> None:
    repository = tmp_path / "repo"
    (repository / ".git").mkdir(parents=True)
    nested = repository / "src" / "deep"
    nested.mkdir(parents=True)

    assert trust_key(nested) == repository.resolve()


def test_trust_key_falls_back_to_the_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "plain"
    workspace.mkdir()

    assert trust_key(workspace) == workspace.resolve()


def test_record_trust_round_trips(tmp_path: Path) -> None:
    home = tmp_path / "box-agent-home"
    workspace = tmp_path / "project"
    workspace.mkdir()

    assert is_trusted(home, workspace) is False
    record_trust(home, workspace)
    assert is_trusted(home, workspace) is True

    document = json.loads((home / TRUST_FILE_NAME).read_text(encoding="utf-8"))
    assert document == {"version": 1, "folders": [str(workspace.resolve())]}


def test_trusted_repository_covers_its_subdirectories(tmp_path: Path) -> None:
    home = tmp_path / "box-agent-home"
    repository = tmp_path / "repo"
    (repository / ".git").mkdir(parents=True)
    nested = repository / "src"
    nested.mkdir()

    record_trust(home, repository)
    assert is_trusted(home, nested) is True


def test_invalid_trust_file_is_reported(tmp_path: Path) -> None:
    home = tmp_path / "box-agent-home"
    home.mkdir()
    (home / TRUST_FILE_NAME).write_text("{not json", encoding="utf-8")

    with pytest.raises(ValueError):
        is_trusted(home, tmp_path)


def test_unknown_trust_file_version_is_reported(tmp_path: Path) -> None:
    home = tmp_path / "box-agent-home"
    home.mkdir()
    (home / TRUST_FILE_NAME).write_text(
        json.dumps({"version": 2, "folders": []}), encoding="utf-8"
    )

    with pytest.raises(ValueError):
        is_trusted(home, tmp_path)


def test_user_home_is_not_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user_home = tmp_path / "user"
    user_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_home))
    home = tmp_path / "box-agent-home"

    record_trust(home, user_home)
    assert not (home / TRUST_FILE_NAME).exists()


def test_user_home_acceptance_is_kept_for_the_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """用户主目录不写入信任文件，本次进程内不再询问。"""

    user_home = tmp_path / "user"
    user_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_home))
    home = tmp_path / "box-agent-home"

    record_trust(home, user_home)

    assert is_trusted(home, user_home) is True
    assert not (home / TRUST_FILE_NAME).exists()


def test_user_home_acceptance_covers_its_subdirectories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """进程内接受的用户主目录像文件记录一样对子目录继承。"""

    user_home = tmp_path / "user"
    nested = user_home / "project"
    nested.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_home))
    home = tmp_path / "box-agent-home"

    record_trust(home, user_home)

    assert is_trusted(home, nested) is True
    assert not (home / TRUST_FILE_NAME).exists()


def test_clearing_the_session_trust_forgets_the_user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user_home = tmp_path / "user"
    user_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_home))
    home = tmp_path / "box-agent-home"
    record_trust(home, user_home)

    clear_session_trust()

    assert is_trusted(home, user_home) is False


async def _trust_dialog_with_keys(tmp_path: Path, keys: str) -> tuple[bool, str]:
    """宽终端不折行，便于逐行核对真实对话的完整文案。"""

    class WideOutput(PlainTextOutput):
        def get_size(self) -> Size:
            return Size(rows=40, columns=512)

    buffer = io.StringIO()
    with create_pipe_input() as pipe:
        terminal = _real_terminal(tmp_path, pipe, WideOutput(buffer))
        pipe.send_text(keys)
        accepted = await asyncio.wait_for(trust_dialog(terminal, tmp_path), 5)
    return accepted, buffer.getvalue()


async def test_trust_dialog_accepts_the_yes_option(tmp_path: Path) -> None:
    accepted, rendered = await _trust_dialog_with_keys(tmp_path, "\x1b[B\r")

    assert accepted is True
    assert TRUST_OPTIONS == ((TRUST_NO, "No, exit"), (TRUST_YES, "Yes, I trust this folder"))
    # PlainTextOutput 在末列单独写出横线的最后一个字符。
    body = rendered.lstrip("─\r\n ")
    assert "".join(rendered[:len(rendered) - len(body)].split()) == "─" * 512
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    assert lines[:7] == [
        TRUST_TITLE, str(tmp_path), TRUST_SAFETY_CHECK, TRUST_EXPLANATION,
        "❯ No, exit", "Yes, I trust this folder", TRUST_KEY_HINT,
    ]


async def test_trust_dialog_rejects_the_no_option(tmp_path: Path) -> None:
    accepted, _ = await _trust_dialog_with_keys(tmp_path, "\x1b[B\x1b[A\r")

    assert accepted is False


async def test_trust_dialog_treats_escape_as_no(tmp_path: Path) -> None:
    accepted, _ = await _trust_dialog_with_keys(tmp_path, "\x1b[B\x1b")

    assert accepted is False


def _real_terminal(tmp_path: Path, pipe, output) -> cli_input.TerminalInput:
    """真实选择器宿主：管道输入与可读出的输出。"""

    return cli_input.TerminalInput(
        workspace=tmp_path, history_path=tmp_path / ".history", commands={},
        theme="plain", input=pipe, output=output, todo_panel_formatter=lambda items: [])


def test_trust_dialog_renders_the_specified_body_and_enter_means_no(tmp_path: Path) -> None:
    """真实选择器里正文顺序与按键提示如规格，直接回车得到「否」。"""

    async def exercise(pipe) -> tuple[bool, str]:
        buffer = io.StringIO()
        terminal = _real_terminal(tmp_path, pipe, PlainTextOutput(buffer))
        pending = asyncio.ensure_future(trust_dialog(terminal, tmp_path))
        await asyncio.sleep(0.05)
        pipe.send_text("\r")
        accepted = await asyncio.wait_for(pending, 5)
        return accepted, buffer.getvalue()

    with create_pipe_input() as pipe:
        accepted, rendered = asyncio.run(exercise(pipe))

    assert accepted is False
    positions = [rendered.find(text) for text in (
        TRUST_TITLE, "Quick safety check:", TRUST_EXPLANATION,
        "No, exit", "Yes, I trust this folder", TRUST_KEY_HINT,
    )]
    assert all(position >= 0 for position in positions)
    assert positions == sorted(positions)
    # 边框与折行会打断路径，去掉非路径字符后仍能读到完整的工作区路径。
    compact = re.sub(r"[^A-Za-z0-9:/\\._-]", "", rendered)
    assert str(tmp_path) in compact


def test_trust_dialog_escape_in_the_real_selector_means_no(tmp_path: Path) -> None:
    async def exercise(pipe) -> bool:
        terminal = _real_terminal(tmp_path, pipe, PlainTextOutput(io.StringIO()))
        pending = asyncio.ensure_future(trust_dialog(terminal, tmp_path))
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b")
        return await asyncio.wait_for(pending, 5)

    with create_pipe_input() as pipe:
        assert asyncio.run(exercise(pipe)) is False
