"""U21：`/tasks` 后台任务面板（ui.md §5.7）。

用假 terminal 与假后台 shell 驱动面板：覆盖本会话过滤、状态与时长、计数行、详情输出、
控制序列剥离、查看不消费输出、`x` 停止、空态与详情页按键（← 回列表，Enter、Space、Esc 关闭）。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import box_agent.cli_tasks_panel as panel
import box_agent.tools.bash_tool as bash
from box_agent.cli_tasks_panel import (
    DETAIL_HINT,
    LIST_HINT,
    NO_OUTPUT,
    NO_TASKS,
    TASKS_TITLE,
    collect_tasks,
    count_line,
    format_duration,
    session_owner_id,
    tasks_panel,
)

_NOW = 10_000.0


class _FakeTerminal:
    """记录面板调用；每一步预设返回值与按下的键。"""

    def __init__(self, steps=None) -> None:
        self.steps = list(steps or [])
        self.panel_calls: list[dict] = []
        self.last_panel_key: str | None = None

    def columns(self) -> int:
        return 80

    async def show_panel(self, title, tabs, initial=0, *, hint=None, extra_keys=(),
                         close_on_enter=False):
        self.panel_calls.append({
            "title": title, "tabs": list(tabs), "initial": initial,
            "hint": hint, "extra_keys": tuple(extra_keys),
            "close_on_enter": close_on_enter,
        })
        step = self.steps.pop(0) if self.steps else {}
        self.last_panel_key = step.get("key")
        return step.get("result")


class _FakeBashTool:
    def __init__(self, owner_id: str | None = None) -> None:
        self.process_owner_id = owner_id


class _FakeController:
    """只提供面板用到的控制器属性。"""

    def __init__(self, terminal, *, owner_id: str | None = None) -> None:
        self.terminal = terminal
        agent = type("_Agent", (), {"tools": {"bash": _FakeBashTool(owner_id)}})()
        self.session = type("_Session", (), {"agent": agent})()


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setattr(panel, "time", SimpleNamespace(monotonic=lambda: _NOW))
    monkeypatch.setattr(bash.BackgroundShellManager, "_shells", {})
    monkeypatch.setattr(bash.BackgroundShellManager, "_monitor_tasks", {})
    yield bash.BackgroundShellManager
    for shell in bash.BackgroundShellManager._shells.values():
        shell._output.close()


def _shell(bash_id: str, command: str, *, owner: str | None = None,
           status: str = "running", started_ago: float = 0.0,
           output: tuple[str, ...] = ()) -> bash.BackgroundShell:
    process = SimpleNamespace(returncode=None, pid=1234)
    shell = bash.BackgroundShell(
        bash_id, command, process, _NOW - started_ago,
        owner_id=owner, lifetime="runtime",
    )
    for line in output:
        shell.add_output(line)
    if status != "running":
        shell.status = status
        shell.exit_code = 0 if status == "completed" else 1
        shell.completed_at = _NOW
    return shell


def test_duration_text_uses_seconds_minutes_and_hours():
    assert format_duration(5) == "5s"
    assert format_duration(90) == "1m 30s"
    assert format_duration(3700) == "1h 1m"


async def test_completed_runtime_is_stable_across_clock_sample_offsets(manager, monkeypatch, tmp_path):
    # 仅替换被测模块的时钟，保留 asyncio 的真实计时。
    wall, mono = 1_700_000_000.0, 10_000.0
    clock = SimpleNamespace(time=lambda: wall, monotonic=lambda: mono)
    monkeypatch.setattr(bash, "time", clock)
    monkeypatch.setattr(panel, "time", clock)
    tool = bash.BashTool(workspace_dir=str(tmp_path))
    monkeypatch.setattr(tool, "_create_subprocess", AsyncMock(return_value=SimpleNamespace(returncode=None)))
    monkeypatch.setattr(manager, "start_monitor", AsyncMock())
    result = await tool.execute("echo fixture", run_in_background=True)
    assert result.success, result.error
    controller = _FakeController(_FakeTerminal())

    wall += 90
    mono += 90
    assert collect_tasks(controller)[0].elapsed_seconds == 90
    manager.get(result.bash_id).update_status(False, 0)
    assert collect_tasks(controller)[0].elapsed_seconds == 90

    # 再次打开详情，即使墙钟采样比单调钟落后 1 毫秒，完成时长也不应变化。
    wall += 4.999
    mono += 5
    task = collect_tasks(controller)[0]
    assert "Runtime:  1m 30s" in panel.detail_lines(task)
    assert task.elapsed_seconds == 90


def test_count_line_uses_shell_and_shells():
    assert count_line(1) == "1 shell"
    assert count_line(3) == "3 shells"


def test_panel_lists_only_the_shells_of_this_session(manager):
    manager.add(_shell("mine-1", "npm run dev", owner="session-a", started_ago=5))
    manager.add(_shell("other-1", "pytest", owner="someone-else"))
    terminal = _FakeTerminal([{"result": None}])
    controller = _FakeController(terminal, owner_id="session-a")

    asyncio.run(tasks_panel(controller))

    call = terminal.panel_calls[0]
    assert call["title"] == TASKS_TITLE
    assert call["hint"] == LIST_HINT
    assert call["extra_keys"] == ("x",)
    assert call["close_on_enter"] is False
    tab = call["tabs"][0]
    assert [value for value, _ in tab.values] == ["mine-1"]
    assert tab.values[0][1] == "● npm run dev   running"
    assert tab.groups == {"mine-1": "1 shell"}
    assert session_owner_id(controller) == "session-a"


def test_panel_lists_the_shells_of_a_session_without_owner(manager):
    manager.add(_shell("mine-1", "npm run dev"))
    manager.add(_shell("other-1", "pytest", owner="someone-else"))
    terminal = _FakeTerminal([{"result": None}])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    assert [value for value, _ in terminal.panel_calls[0]["tabs"][0].values] == ["mine-1"]


def test_panel_shows_the_empty_state(manager):
    terminal = _FakeTerminal()
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    assert len(terminal.panel_calls) == 1
    assert terminal.panel_calls[0]["title"] == TASKS_TITLE
    assert terminal.panel_calls[0]["tabs"][0].lines == [NO_TASKS]


def test_detail_shows_the_command_status_runtime_and_output(manager):
    manager.add(_shell(
        "mine-1", "npm run dev -- --port 3000", started_ago=90,
        status="completed", output=("server started", "listening on 3000"),
    ))
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": (0, None)},
        {"result": None},
    ])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    detail = terminal.panel_calls[1]
    assert detail["title"] == "npm run dev -- --port 3000"
    assert detail["hint"] == DETAIL_HINT
    assert detail["extra_keys"] == ("left", "x")
    assert detail["close_on_enter"] is True
    lines = detail["tabs"][0].lines
    assert "Status:   completed" in lines
    assert "Runtime:  1m 30s" in lines
    assert "Command:  npm run dev -- --port 3000" in lines
    assert "Output" in lines
    assert lines[-2:] == ["server started", "listening on 3000"]


def test_detail_keeps_only_the_last_twenty_output_lines(manager):
    manager.add(_shell(
        "mine-1", "npm run dev",
        output=tuple(f"line {index}" for index in range(30)),
    ))
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": (0, None)},
        {"result": None},
    ])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    output_lines = terminal.panel_calls[1]["tabs"][0].lines
    assert output_lines[-20:] == [f"line {index}" for index in range(10, 30)]


def test_detail_strips_control_sequences_from_the_output(manager):
    manager.add(_shell(
        "mine-1", "npm run dev",
        output=("\x1b[31mred\x1b[0m text", "\x1b]0;title\x07plain"),
    ))
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": (0, None)},
        {"result": None},
    ])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    output_lines = terminal.panel_calls[1]["tabs"][0].lines
    assert output_lines[-2:] == ["red text", "plain"]


def test_viewing_the_output_does_not_consume_what_bash_output_reads(manager):
    shell = _shell("mine-1", "npm run dev", output=("first", "second"))
    manager.add(shell)
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": (0, None)},
        {"result": None},
    ])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    assert shell.get_new_output() == ["first", "second"]


def test_detail_reports_that_there_is_no_output(manager):
    manager.add(_shell("mine-1", "npm run dev"))
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": (0, None)},
        {"result": None},
    ])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    assert terminal.panel_calls[1]["tabs"][0].lines[-1] == NO_OUTPUT


def test_x_on_the_list_stops_the_running_task(manager, monkeypatch):
    shell = _shell("mine-1", "npm run dev", owner="session-a")
    manager.add(shell)
    calls: list[tuple[str, str | None]] = []

    async def fake_terminate(bash_id, owner_id=None, *, preserve_output=False):
        calls.append((bash_id, owner_id))
        stopped = bash.BackgroundShellManager._shells.pop(bash_id, None)
        if stopped is not None:
            stopped.status = "terminated"
            stopped._output.close()
        return stopped

    monkeypatch.setattr(bash.BackgroundShellManager, "terminate", fake_terminate)
    terminal = _FakeTerminal([
        {"result": (0, "mine-1"), "key": "x"},
        {"result": None},
    ])
    controller = _FakeController(terminal, owner_id="session-a")

    asyncio.run(tasks_panel(controller))

    assert calls == [("mine-1", "session-a")]
    # 停止后任务离开管理器，列表刷新为空态。
    assert terminal.panel_calls[1]["tabs"][0].lines == [NO_TASKS]


def test_x_on_the_detail_stops_the_task_and_shows_the_result(manager, monkeypatch):
    shell = _shell("mine-1", "npm run dev", owner="session-a")
    manager.add(shell)
    calls: list[tuple[str, str | None]] = []

    async def fake_terminate(bash_id, owner_id=None, *, preserve_output=False):
        calls.append((bash_id, owner_id))
        stopped = bash.BackgroundShellManager._shells.pop(bash_id, None)
        if stopped is not None:
            stopped.status = "terminated"
            stopped._output.close()
        return stopped

    monkeypatch.setattr(bash.BackgroundShellManager, "terminate", fake_terminate)
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": (0, None), "key": "x"},
        {"result": (0, None), "key": "left"},
        {"result": None},
    ])
    controller = _FakeController(terminal, owner_id="session-a")

    asyncio.run(tasks_panel(controller))

    assert calls == [("mine-1", "session-a")]
    lines = terminal.panel_calls[2]["tabs"][0].lines
    assert lines[0] == "Stopped"
    assert "Status:   terminated" in lines


def test_x_does_not_stop_a_finished_task(manager, monkeypatch):
    manager.add(_shell("mine-1", "npm run build", status="completed"))
    calls: list[tuple[str, str | None]] = []

    async def fake_terminate(bash_id, owner_id=None, *, preserve_output=False):
        calls.append((bash_id, owner_id))
        return None

    monkeypatch.setattr(bash.BackgroundShellManager, "terminate", fake_terminate)
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": (0, None), "key": "x"},
        {"result": (0, None), "key": "left"},
        {"result": None},
    ])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    assert calls == []
    assert "Status:   completed" in terminal.panel_calls[2]["tabs"][0].lines


def test_stop_failure_shows_the_reason(manager, monkeypatch):
    manager.add(_shell("mine-1", "npm run dev"))

    async def fake_terminate(bash_id, owner_id=None, *, preserve_output=False):
        raise ValueError(f"Shell not found: {bash_id}")

    monkeypatch.setattr(bash.BackgroundShellManager, "terminate", fake_terminate)
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": (0, None), "key": "x"},
        {"result": (0, None), "key": "left"},
        {"result": None},
    ])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    lines = terminal.panel_calls[2]["tabs"][0].lines
    assert lines[0] == "Error: Shell not found: mine-1"
    assert "Status:   running" in lines


def test_escape_on_the_detail_closes_the_panel(manager):
    manager.add(_shell("mine-1", "npm run dev"))
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": None},
        {"result": None},
    ])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    # 列表 → 详情 → 关闭，不再回到列表。
    assert len(terminal.panel_calls) == 2


def test_left_returns_to_the_list(manager):
    manager.add(_shell("mine-1", "npm run dev"))
    terminal = _FakeTerminal([
        {"result": (0, "mine-1")},
        {"result": (0, None), "key": "left"},
        {"result": None},
    ])
    controller = _FakeController(terminal)

    asyncio.run(tasks_panel(controller))

    assert len(terminal.panel_calls) == 3


def test_collected_task_carries_the_output_lines(manager):
    manager.add(_shell("mine-1", "npm run dev", output=("first", "second")))
    controller = _FakeController(_FakeTerminal())

    tasks = collect_tasks(controller)

    assert tasks[0].bash_id == "mine-1"
    assert tasks[0].command == "npm run dev"
    assert tasks[0].status == "running"
    assert tasks[0].output == ("first", "second")
