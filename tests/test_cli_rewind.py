"""U20：回退菜单（ui.md §5.7）。

用真实 SessionLog 覆盖提示列表与回合的对应、shell 模式消息、排队消息与压缩后的情况，
并用真实 SessionService 与真实检查点清单校验回退计数、代码动作的出现条件与冲突显示。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from box_agent.cli_rewind import (
    ACTION_BOTH,
    ACTION_CANCEL,
    ACTION_CODE,
    ACTION_CONVERSATION,
    CODE_WARNING,
    CONVERSATION_NOTE,
    CURRENT_ITEM,
    MENU_HINT,
    NOTHING_TO_REWIND,
    RESTORE_HEADER,
    RESTORE_HINT,
    REWIND_DESCRIPTION,
    REWIND_TITLE,
    rewind_menu,
)
from box_agent.file_checkpoints import FileCheckpointStore
from box_agent.schema import Message
from box_agent.session_control import SessionService
from box_agent.session_log import SessionLog
from box_agent.tools.file_tools import WriteTool


class _FakeTerminal:
    """记录面板调用，并按调用顺序返回预置结果。"""

    def __init__(self, choices=None, panels=None) -> None:
        self.choices = list(choices or [])
        self.panels = list(panels or [])
        self.choose_calls: list[dict] = []
        self.panel_calls: list[dict] = []
        self.last_panel_key: str | None = None

    def columns(self) -> int:
        return 80

    async def choose(self, title, values, current=None, description=(), *, hint=None,
                     numbered=True, **kwargs):
        self.choose_calls.append({
            "title": title, "values": list(values), "current": current,
            "description": list(description), "hint": hint, "numbered": numbered,
        })
        return self.choices.pop(0) if self.choices else None

    async def show_panel(self, title, tabs, initial=0, *, hint=None, extra_keys=()):
        self.panel_calls.append({
            "title": title, "tabs": list(tabs), "initial": initial,
            "hint": hint, "extra_keys": tuple(extra_keys),
        })
        self.last_panel_key = None
        return self.panels.pop(0) if self.panels else None


class _FakeSessions:
    """记录回退调用；检查点清单与恢复结果由测试给定。"""

    def __init__(self, listing=None, restore_result=None) -> None:
        self.listing = listing if listing is not None else {"checkpoints": []}
        self.restore_result = restore_result if restore_result is not None else {
            "state": "restored", "files": [], "conflicts": [], "warnings": []}
        self.rewind_calls: list[int] = []
        self.restore_calls: list[dict] = []

    async def checkpoints(self, session, action="list", *, mode="code", turns=1):
        if action == "list":
            return self.listing
        self.restore_calls.append({"action": action, "mode": mode, "turns": turns})
        return self.restore_result

    async def rewind(self, session, turns=1):
        self.rewind_calls.append(turns)
        return None


class _FakeController:
    """只提供菜单用到的控制器属性。"""

    def __init__(self, terminal, log, sessions, session_id="rewind-session") -> None:
        self.terminal = terminal
        self.log = log
        self.sessions = sessions
        self.session = SimpleNamespace(agent=SimpleNamespace(session_log=log))
        self.session_id = session_id


@pytest.fixture
def session_log(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = SessionLog.create(tmp_path / "sessions", session_id="rewind-fixture", cwd=workspace)
    try:
        yield workspace, log
    finally:
        log.close()


def _prompt(log, text):
    """用户提示先落盘，随后的回合开始事件紧随其后。"""

    log.append("user/message", {"role": "user", "content": text}, surface_op="append")
    log.flush()


def _turn(log, number, text):
    _prompt(log, text)
    log.append("turn/start", {"turn": number})
    log.flush()


def _turn_end(log, number):
    log.append("turn/end", {"turn": number, "reason": "completed"})
    log.flush()


def _shell(log, output):
    """shell 模式的输出以普通用户消息写入，但不属于任何回合。"""

    log.append("user/message", {"role": "user", "content": output}, surface_op="append")
    log.flush()


def _listing(log, changed_turns=(), missing_turns=()):
    """按真实检查点清单的形状构造列表项。

    changed_turns 是有文件改动的回合；missing_turns 是没有检查点的回合，
    这种回合会让覆盖它的代码恢复报 CHECKPOINT_UNAVAILABLE。
    """

    rows = []
    for event in log.events:
        if event["type"] != "turn/start":
            continue
        turn = event["data"]["turn"]
        if turn in missing_turns:
            continue
        files = [{"path": "a.txt"}] if turn in changed_turns else []
        rows.append({
            "id": f"cp-{turn}", "turn": turn, "start_seq": event["seq"],
            "state": "ready", "files": files,
        })
    return {"session_id": log.header["id"], "mode": "list", "state": "ready",
            "checkpoints": rows}


async def test_first_screen_lists_the_prompts_and_the_current_item(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    _shell(log, "$ ls\nREADME.md")
    _turn(log, 2, "queued: run the tests")
    _turn_end(log, 2)
    _turn(log, 3, "third prompt")
    _turn_end(log, 3)
    terminal = _FakeTerminal(choices=[None])
    controller = _FakeController(terminal, log, _FakeSessions())

    outcome, prompt = await rewind_menu(controller)

    call = terminal.choose_calls[0]
    assert call["title"] == REWIND_TITLE
    assert call["description"] == [REWIND_DESCRIPTION]
    assert call["hint"] == MENU_HINT
    assert [label for _, label in call["values"]] == [
        "first prompt", "queued: run the tests", "third prompt", CURRENT_ITEM]
    assert call["current"] == call["values"][-1][0]
    assert outcome.resume is None
    assert prompt is None


async def test_escape_on_the_first_screen_closes_the_menu(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    terminal = _FakeTerminal(choices=[None])
    controller = _FakeController(terminal, log, _FakeSessions())

    outcome, prompt = await rewind_menu(controller)

    assert len(terminal.choose_calls) == 1
    assert outcome.resume is None
    assert prompt is None


async def test_selecting_the_current_item_closes_the_menu(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    sessions = _FakeSessions()
    terminal = _FakeTerminal(choices=["current"])
    controller = _FakeController(terminal, log, sessions)

    outcome, prompt = await rewind_menu(controller)

    assert sessions.rewind_calls == []
    assert sessions.restore_calls == []
    assert outcome.resume is None
    assert prompt is None


async def test_second_screen_lists_the_actions_and_the_notes(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    terminal = _FakeTerminal(choices=["0", "cancel"])
    controller = _FakeController(terminal, log, _FakeSessions())

    await rewind_menu(controller)

    call = terminal.choose_calls[1]
    assert call["title"] == REWIND_TITLE
    assert call["hint"] == RESTORE_HINT
    assert [label for _, label in call["values"]] == [
        ACTION_CONVERSATION, ACTION_CANCEL]
    assert call["description"] == [
        RESTORE_HEADER, "│ first prompt", CONVERSATION_NOTE]


async def test_escape_on_the_second_screen_returns_to_the_first_screen(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    terminal = _FakeTerminal(choices=["0", None, None])
    controller = _FakeController(terminal, log, _FakeSessions())

    outcome, prompt = await rewind_menu(controller)

    assert len(terminal.choose_calls) == 3
    assert outcome.resume is None
    assert prompt is None


async def test_selected_item_maps_to_the_rewind_turn_count(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    _turn(log, 2, "second prompt")
    _turn_end(log, 2)
    _turn(log, 3, "third prompt")
    _turn_end(log, 3)
    sessions = _FakeSessions()
    terminal = _FakeTerminal(choices=["1", "conversation"])
    controller = _FakeController(terminal, log, sessions)

    outcome, prompt = await rewind_menu(controller)

    assert sessions.rewind_calls == [2]
    assert outcome.resume == controller.session_id
    assert prompt == "second prompt"


async def test_first_item_rewinds_every_turn_and_returns_the_prompt(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    _turn(log, 2, "second prompt")
    _turn_end(log, 2)
    sessions = _FakeSessions()
    terminal = _FakeTerminal(choices=["0", "conversation"])
    controller = _FakeController(terminal, log, sessions)

    outcome, prompt = await rewind_menu(controller)

    assert sessions.rewind_calls == [2]
    assert outcome.resume == controller.session_id
    assert prompt == "first prompt"


async def test_never_mind_leaves_the_session_unchanged(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    sessions = _FakeSessions()
    terminal = _FakeTerminal(choices=["0", "cancel"])
    controller = _FakeController(terminal, log, sessions)

    outcome, prompt = await rewind_menu(controller)

    assert sessions.rewind_calls == []
    assert sessions.restore_calls == []
    assert outcome.resume is None
    assert prompt is None


async def test_empty_session_reports_nothing_to_rewind(session_log):
    workspace, log = session_log
    terminal = _FakeTerminal()
    controller = _FakeController(terminal, log, _FakeSessions())

    outcome, prompt = await rewind_menu(controller)

    assert terminal.choose_calls == []
    assert terminal.panel_calls[0]["tabs"][0].lines == [NOTHING_TO_REWIND]
    assert outcome.resume is None
    assert prompt is None


async def test_code_actions_appear_after_a_recorded_change(session_log):
    workspace, log = session_log
    store = FileCheckpointStore(log, workspace)
    await store.load()
    _prompt(log, "first prompt")
    log.append("turn/start", {"turn": 1})
    log.flush()
    capture = await store.begin_turn(1)
    with capture.bind():
        written = await WriteTool(workspace_dir=str(workspace)).invoke(
            {"path": "a.txt", "content": "one"})
        assert written.success
    row = await store.end_turn(capture)
    assert row["files"]
    _turn_end(log, 1)
    _prompt(log, "second prompt")
    log.append("turn/start", {"turn": 2})
    log.flush()
    capture = await store.begin_turn(2)
    with capture.bind():
        written = await WriteTool(workspace_dir=str(workspace)).invoke(
            {"path": "b.txt", "content": "two"})
        assert written.success
    await store.end_turn(capture)
    _turn_end(log, 2)
    sessions = _FakeSessions(listing=await store.list())
    terminal = _FakeTerminal(choices=["0", "code"])
    controller = _FakeController(terminal, log, sessions)

    outcome, prompt = await rewind_menu(controller)

    call = terminal.choose_calls[1]
    assert [label for _, label in call["values"]] == [
        ACTION_BOTH, ACTION_CONVERSATION, ACTION_CODE, ACTION_CANCEL]
    assert call["description"][-2:] == [
        "The code will be restored in 2 files: a.txt, b.txt.", CODE_WARNING]
    assert sessions.restore_calls == [{"action": "restore", "mode": "code", "turns": 2}]
    assert outcome.resume is None
    assert prompt is None


async def test_change_summary_is_listed_under_the_prompt(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    _turn(log, 2, "second prompt")
    _turn_end(log, 2)
    sessions = _FakeSessions(listing=_listing(log, changed_turns={1}))
    terminal = _FakeTerminal(choices=["0", "conversation"])
    controller = _FakeController(terminal, log, sessions)

    await rewind_menu(controller)

    values = terminal.choose_calls[0]["values"]
    assert [label for _, label in values] == [
        "first prompt", "a.txt", "second prompt", CURRENT_ITEM]
    assert values[1][0].startswith("0")


async def test_code_actions_are_hidden_without_a_change_after_the_prompt(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    _turn(log, 2, "second prompt")
    _turn_end(log, 2)
    sessions = _FakeSessions(listing=_listing(log, changed_turns={1}))
    terminal = _FakeTerminal(choices=["1", "conversation"])
    controller = _FakeController(terminal, log, sessions)

    await rewind_menu(controller)

    call = terminal.choose_calls[1]
    assert [label for _, label in call["values"]] == [ACTION_CONVERSATION, ACTION_CANCEL]
    assert CODE_WARNING not in call["description"]


async def test_code_actions_are_hidden_when_an_earlier_turn_has_no_checkpoint(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    _turn(log, 2, "second prompt")
    _turn_end(log, 2)
    # 第一个回合没有检查点：回退到它之前的代码恢复会报 CHECKPOINT_UNAVAILABLE。
    sessions = _FakeSessions(listing=_listing(log, changed_turns={2}, missing_turns={1}))
    terminal = _FakeTerminal(choices=["0", None, "1", "cancel"])
    controller = _FakeController(terminal, log, sessions)

    await rewind_menu(controller)

    first = terminal.choose_calls[1]
    assert [label for _, label in first["values"]] == [ACTION_CONVERSATION, ACTION_CANCEL]
    second = terminal.choose_calls[3]
    assert [label for _, label in second["values"]] == [
        ACTION_BOTH, ACTION_CONVERSATION, ACTION_CODE, ACTION_CANCEL]


async def test_code_conflict_reports_state_and_files(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    _turn(log, 2, "second prompt")
    _turn_end(log, 2)
    restore_result = {
        "state": "conflicted", "files": [],
        "conflicts": [{"path": "a.txt", "code": "FILE_CONFLICT"}],
        "warnings": ["a.txt changed on disk"],
    }
    sessions = _FakeSessions(listing=_listing(log, changed_turns={2}),
                             restore_result=restore_result)
    terminal = _FakeTerminal(choices=["0", "code"])
    controller = _FakeController(terminal, log, sessions)

    outcome, prompt = await rewind_menu(controller)

    lines = terminal.panel_calls[-1]["tabs"][0].lines
    assert lines[0] == "State: conflicted"
    assert "a.txt" in "\n".join(lines)
    assert outcome.resume is None
    assert prompt is None


async def test_unavailable_checkpoint_reports_the_error_code(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    restore_result = {
        "state": "unavailable", "code": "CHECKPOINT_UNAVAILABLE",
        "files": [], "conflicts": [], "warnings": [],
    }
    sessions = _FakeSessions(listing=_listing(log, changed_turns={1}),
                             restore_result=restore_result)
    terminal = _FakeTerminal(choices=["0", "code"])
    controller = _FakeController(terminal, log, sessions)

    outcome, prompt = await rewind_menu(controller)

    lines = terminal.panel_calls[-1]["tabs"][0].lines
    assert lines[:2] == ["State: unavailable", "Code: CHECKPOINT_UNAVAILABLE"]
    assert outcome.resume is None
    assert prompt is None


async def test_conversation_restore_failure_is_reported(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)

    class _FailingSessions(_FakeSessions):
        async def rewind(self, session, turns=1):
            raise ValueError("Only 1 turns are available to rewind")

    terminal = _FakeTerminal(choices=["0", "conversation"])
    controller = _FakeController(terminal, log, _FailingSessions())

    outcome, prompt = await rewind_menu(controller)

    assert terminal.panel_calls[-1]["tabs"][0].lines == [
        "Error: Only 1 turns are available to rewind"]
    assert outcome.resume is None
    assert prompt is None


async def test_compacted_session_still_lists_the_recorded_prompts(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    # 压缩把会话表面换成摘要，事件里的回合与提示仍在。
    log.replace_surface([
        Message(role="user", content="Summary of the earlier turns",
                compaction_node="summary_head"),
        Message(role="assistant", content="Understood."),
    ], turn=1, step=0)
    _turn(log, 2, "second prompt")
    _turn_end(log, 2)
    terminal = _FakeTerminal(choices=[None])
    controller = _FakeController(terminal, log, _FakeSessions())

    await rewind_menu(controller)

    assert [label for _, label in terminal.choose_calls[0]["values"]] == [
        "first prompt", "second prompt", CURRENT_ITEM]


async def test_turn_count_matches_the_session_service_rewind(session_log):
    workspace, log = session_log
    _turn(log, 1, "first prompt")
    _turn_end(log, 1)
    _turn(log, 2, "second prompt")
    _turn_end(log, 2)
    _turn(log, 3, "third prompt")
    _turn_end(log, 3)
    sessions = _FakeSessions()
    terminal = _FakeTerminal(choices=["1", "conversation"])
    controller = _FakeController(terminal, log, sessions)

    await rewind_menu(controller)

    assert sessions.rewind_calls == [2]
    service = SessionService(root=log.path.parent.parent)
    await service.rewind(log, turns=2)
    assert [message.content for message in log.replay().messages] == ["first prompt"]
