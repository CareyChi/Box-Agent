"""自定义状态行的回环单测（U19）：stdin 字段、只读用户层、合并与取消、超时与非 0 清空、padding 与多行。"""

from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from box_agent import __version__, cli_statusline
from box_agent.cli_input import format_status_line
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_statusline import (
    DEBOUNCE_SECONDS,
    OUTPUT_LIMIT,
    TIMEOUT_SECONDS,
    StatusLineConfig,
    StatusLineRunner,
    build_status_line_payload,
    clean_status_line_output,
    install_permission_mode_trigger,
    load_status_line_config,
)
from box_agent.events import ContentEvent, LLMOutputEvent, SubAgentEvent, SummarizationEvent
from box_agent.tools.bash_tool import BashTool


# 等待上限与“命令应当成功”时的超时：进程启动耗时随负载变化，只在出故障时才会等满。
PATIENCE = 60.0


def user_settings_path() -> Path:
    """用户层设置文件的位置：<home>/settings.json。"""

    return Path.home() / ".box-agent" / "settings.json"


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def write_script(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "status_line_script.py"
    script.write_text(body, encoding="utf-8")
    return script


def python_command(script: Path) -> str:
    """用本机 Python 执行脚本的 POSIX shell 命令。"""

    return f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}"'


async def wait_for(predicate, timeout: float = PATIENCE) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("状态行未在预期时间内更新")


def start_timeout_after(monkeypatch, marker: Path) -> None:
    """命令写出就绪标记后才把进程交给执行器，超时从此刻计时，不含启动耗时。"""

    spawn = cli_statusline._spawn

    async def spawn_until_ready(*args):
        process = await spawn(*args)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + PATIENCE
        # 到期不抛错，进程仍交给执行器回收；缺少标记由用例的断言报告。
        while not marker.exists() and loop.time() < deadline:
            await asyncio.sleep(0.02)
        return process

    monkeypatch.setattr(cli_statusline, "_spawn", spawn_until_ready)


def make_runner(command: str, workspace: Path, **kwargs) -> StatusLineRunner:
    return StatusLineRunner(
        StatusLineConfig(command=command),
        workspace=workspace,
        payload=lambda: build_status_line_payload(
            session_id="session-1",
            workspace=workspace,
            model="test-model",
            effort="high",
            context={"context_window": 200000, "estimated_tokens": 50000, "input_limit": 180000},
        ),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 配置读取：只认用户层
# ---------------------------------------------------------------------------


def test_status_line_config_reads_user_layer_only(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    write_json(user_settings_path(),
               {"statusLine": {"type": "command", "command": "user-command", "padding": 4}})
    write_json(workspace / ".box-agent" / "settings.json",
               {"statusLine": {"type": "command", "command": "project-command"}})
    write_json(workspace / ".box-agent" / "settings.local.json",
               {"statusLine": {"type": "command", "command": "local-command"}})
    write_json(Path.home() / ".box-agent" / "config" / "cli-settings.json",
               {"statusLine": {"type": "command", "command": "legacy-command"}})

    config = load_status_line_config(workspace)

    assert config is not None
    assert config.command == "user-command"
    assert config.padding == 4


def test_project_layer_status_line_is_not_executed(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    write_json(workspace / ".box-agent" / "settings.json",
               {"statusLine": {"type": "command", "command": "project-command"}})

    assert load_status_line_config(workspace) is None


@pytest.mark.parametrize("value", [
    {"type": "script", "command": "echo"},
    {"type": "command", "command": ""},
    {"type": "command", "command": "echo", "padding": -1},
    "echo",
])
def test_invalid_status_line_is_reported_with_settings_path(tmp_path, value):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = user_settings_path()
    write_json(path, {"statusLine": value})

    with pytest.raises(ValueError) as error:
        load_status_line_config(workspace)

    assert str(path) in str(error.value)


# ---------------------------------------------------------------------------
# stdin 字段
# ---------------------------------------------------------------------------


def test_payload_contains_contract_fields(tmp_path):
    payload = build_status_line_payload(
        session_id="session-1",
        workspace=tmp_path,
        model="test-model",
        effort="high",
        context={"context_window": 200000, "estimated_tokens": 50000, "input_limit": 180000},
        added_dirs=[tmp_path / "extra"],
    )

    assert payload["session_id"] == "session-1"
    assert payload["cwd"] == str(tmp_path.resolve())
    assert payload["version"] == __version__
    assert payload["model"] == {"id": "test-model", "display_name": "test-model"}
    assert payload["workspace"]["current_dir"] == str(tmp_path.resolve())
    assert payload["workspace"]["project_dir"] == str(tmp_path.resolve())
    assert payload["workspace"]["added_dirs"] == [str((tmp_path / "extra").resolve())]
    assert payload["effort"] == {"level": "high"}
    assert payload["context_window"] == {
        "context_window_size": 200000,
        "used_percentage": 25.0,
        "remaining_percentage": 75.0,
    }


def test_payload_omits_effort_and_percentages_without_estimate(tmp_path):
    payload = build_status_line_payload(
        session_id="session-1",
        workspace=tmp_path,
        model="test-model",
    )

    assert "effort" not in payload
    assert payload["context_window"] == {
        "context_window_size": None,
        "used_percentage": None,
        "remaining_percentage": None,
    }


@pytest.mark.parametrize("effort", [None, "", "   ", "default"])
def test_payload_omits_the_model_default_effort(tmp_path, effort):
    """interfaces.md §20：模型默认时省略 effort，default 是哨兵值而不是档位。"""

    payload = build_status_line_payload(
        session_id="session-1",
        workspace=tmp_path,
        model="test-model",
        effort=effort,
    )

    assert "effort" not in payload


def test_payload_keeps_a_concrete_effort_level(tmp_path):
    payload = build_status_line_payload(
        session_id="session-1",
        workspace=tmp_path,
        model="test-model",
        effort="high",
    )

    assert payload["effort"] == {"level": "high"}


async def test_command_receives_stdin_fields_and_keeps_multiple_lines(tmp_path, posix_shell):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    captured = tmp_path / "payload.json"
    script = write_script(tmp_path, f"""
import json, os, pathlib, sys
payload = json.loads(sys.stdin.read())
pathlib.Path(r"{captured.as_posix()}").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
print("first line")
print("second line")
print(os.environ["COLUMNS"], os.environ["LINES"])
""")
    runner = make_runner(python_command(script), workspace, debounce=0.05, timeout=PATIENCE,
                         size=lambda: (120, 40))

    try:
        runner.trigger()
        await wait_for(lambda: len(runner.lines) == 3)
    finally:
        await runner.close()

    assert runner.lines[:2] == ["first line", "second line"]
    assert runner.lines[2] == "120 40"
    payload = json.loads(captured.read_text(encoding="utf-8"))
    assert payload["session_id"] == "session-1"
    assert payload["model"]["id"] == "test-model"
    assert payload["effort"] == {"level": "high"}
    assert payload["context_window"]["context_window_size"] == 200000
    assert payload["workspace"]["project_dir"] == str(workspace.resolve())


# ---------------------------------------------------------------------------
# 合并、取消、超时与非 0 清空
# ---------------------------------------------------------------------------


def test_refresh_intervals_match_the_specification():
    assert DEBOUNCE_SECONDS == 0.3
    assert TIMEOUT_SECONDS == 10.0


async def test_triggers_are_merged_and_running_command_is_cancelled(tmp_path, posix_shell):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    marker = tmp_path / "runs.log"
    script = write_script(tmp_path, f"""
import os, pathlib, time
marker = pathlib.Path(r"{marker.as_posix()}")
with marker.open("a", encoding="utf-8") as handle:
    handle.write("start {{}}\\n".format(os.getpid()))
time.sleep(1.0)
with marker.open("a", encoding="utf-8") as handle:
    handle.write("done {{}}\\n".format(os.getpid()))
""")
    runner = make_runner(python_command(script), workspace, debounce=0.05, timeout=PATIENCE)

    try:
        runner.trigger()
        runner.trigger()
        runner.trigger()
        await wait_for(lambda: marker.exists() and marker.read_text(encoding="utf-8").count("start") == 1)
        await asyncio.sleep(0.3)
        assert marker.read_text(encoding="utf-8").count("start") == 1

        runner.trigger()
        await wait_for(lambda: marker.read_text(encoding="utf-8").count("start") == 2)
        first = marker.read_text(encoding="utf-8").splitlines()[0].split()[1]
        await asyncio.sleep(0.9)
        assert f"done {first}" not in marker.read_text(encoding="utf-8")
    finally:
        await runner.close()


async def test_timeout_clears_status_line_and_stops_the_command(
    tmp_path, posix_shell, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    marker = tmp_path / "marker.txt"
    script = write_script(tmp_path, f"""
import pathlib, time
pathlib.Path(r"{marker.as_posix()}").write_text("started", encoding="utf-8")
time.sleep(120)
""")
    updates: list[list[str]] = []
    start_timeout_after(monkeypatch, marker)
    runner = make_runner(python_command(script), workspace, debounce=0.05, timeout=0.5,
                         on_update=lambda: updates.append(list(runner.lines)))

    try:
        runner.trigger()
        await wait_for(lambda: bool(updates))
        await asyncio.sleep(0.3)
    finally:
        await runner.close()

    assert runner.lines == []
    assert updates[-1] == []
    assert marker.read_text(encoding="utf-8") == "started"


async def test_non_zero_exit_clears_status_line(tmp_path, posix_shell):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    script = write_script(tmp_path, """
import sys
print("partial output")
sys.exit(3)
""")
    updates: list[list[str]] = []
    runner = make_runner(python_command(script), workspace, debounce=0.05, timeout=PATIENCE,
                         on_update=lambda: updates.append(list(runner.lines)))

    try:
        runner.trigger()
        await wait_for(lambda: bool(updates))
    finally:
        await runner.close()

    assert runner.lines == []
    assert updates[-1] == []


async def test_command_without_output_clears_status_line(tmp_path, posix_shell):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    script = write_script(tmp_path, "pass\n")
    updates: list[list[str]] = []
    runner = make_runner(python_command(script), workspace, debounce=0.05, timeout=PATIENCE,
                         on_update=lambda: updates.append(list(runner.lines)))

    try:
        runner.trigger()
        await wait_for(lambda: bool(updates))
    finally:
        await runner.close()

    assert runner.lines == []
    assert updates[-1] == []


# ---------------------------------------------------------------------------
# 显示：padding、多行与 ANSI 颜色
# ---------------------------------------------------------------------------


def test_status_line_renders_padding_and_multiple_lines():
    fragments = format_status_line(["first", "second"], padding=3, width=80)

    assert "".join(text for _, text in fragments) == "   first\n   second"


def test_status_line_keeps_ansi_colors():
    fragments = format_status_line(["\x1b[31mred\x1b[0m"], padding=0, width=80)

    assert "".join(text for _, text in fragments) == "red"
    assert any("red" in style for style, _ in fragments)


def test_status_line_without_lines_is_empty():
    assert format_status_line([], padding=2, width=80) == []


def test_status_line_color_continues_across_lines():
    fragments = format_status_line(["\x1b[31mfirst", "second\x1b[0m"], padding=2, width=80)

    assert "".join(text for _, text in fragments) == "  first\n  second"
    assert all("red" in style for style, text in fragments if text.strip("\n ") )


def test_status_line_truncates_each_line_to_the_width():
    fragments = format_status_line(["x" * 100, "short"], padding=1000, width=10)

    lines = "".join(text for _, text in fragments).split("\n")
    assert all(len(line) <= 10 for line in lines)


# ---------------------------------------------------------------------------
# 控制序列与输出上限
# ---------------------------------------------------------------------------


def test_only_color_sequences_survive_cleaning():
    output = (
        "\x1b[2J\x1b[H\x1b[?25l\x1b[10;5H\x1b[3C\x1b[1;38;5;208mA\x1b[0m"
        "\x1b]0;title\x07\x1b]8;;https://example.com\x1b\\B\x1b]8;;\x1b\\"
        "\x1bPdata\x1b\\\x1bc\x1b7C\x07\x08\rD\x01\x1b[2J\x02E\x9b2JF\x1b[38;2;999;0;0mG\x1b[\r\nH\tI"
    )

    assert clean_status_line_output(output) == [
        "\x1b[1;38;5;208mA\x1b[0mBCDEFG",
        "H       I",
    ]


async def test_large_output_is_capped(tmp_path, posix_shell):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    script = write_script(tmp_path, "import sys\nsys.stdout.write('x' * 1000000)\n")
    runner = make_runner(python_command(script), workspace, debounce=0.05, timeout=PATIENCE)

    try:
        runner.trigger()
        await wait_for(lambda: bool(runner.lines))
    finally:
        await runner.close()

    assert [len(line) for line in runner.lines] == [OUTPUT_LIMIT]


# ---------------------------------------------------------------------------
# 进程回收
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ending", ["exit", "timeout", "close"])
async def test_background_children_are_stopped(tmp_path, posix_shell, monkeypatch, ending):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    ready = tmp_path / "ready.txt"
    release = tmp_path / "release.txt"
    survived = tmp_path / "survived.txt"
    # 子进程等到放行才写 survived：放行在回收之后，结果与启动和回收的快慢无关。
    child = write_script(tmp_path, f"""
import pathlib, time
pathlib.Path(r"{ready.as_posix()}").write_text("ready", encoding="utf-8")
deadline = time.monotonic() + 120
while not pathlib.Path(r"{release.as_posix()}").exists() and time.monotonic() < deadline:
    time.sleep(0.05)
pathlib.Path(r"{survived.as_posix()}").write_text("alive", encoding="utf-8")
""")
    # 子进程脱离输出管道，命令本身可以先行退出。
    command = f"{python_command(child)} >/dev/null 2>&1 & "
    wait_ready = f"while [ ! -f '{ready.as_posix()}' ]; do sleep 0.05; done; "
    command += wait_ready + ("echo ok" if ending == "exit" else "sleep 120")
    if ending == "timeout":
        start_timeout_after(monkeypatch, ready)
    runner = make_runner(command, workspace, debounce=0.01,
                         timeout=0.5 if ending == "timeout" else PATIENCE)
    updates: list[bool] = []
    runner._on_update = lambda: updates.append(True)

    try:
        runner.trigger()
        if ending == "close":
            await wait_for(ready.exists)
            await runner.close()
        else:
            # 更新发生在回收之后；此时尚未 close，子进程须已由本次执行结束。
            await wait_for(lambda: bool(updates))
            assert runner.lines == (["ok"] if ending == "exit" else [])
        assert ready.exists()
        release.write_text("release", encoding="utf-8")
        await asyncio.sleep(3.5)
        assert not survived.exists()
    finally:
        await runner.close()


async def test_unconfirmed_termination_still_updates_status_line(
    tmp_path, posix_shell, monkeypatch
):
    """机器繁忙时 Job 终止确认会超时（Job 句柄随即关闭），本次结果仍要显示。"""

    terminate = BashTool._terminate_process_tree

    async def unconfirmed(process):
        await terminate(process)
        raise TimeoutError("Bash Job Object did not finish termination")

    monkeypatch.setattr(BashTool, "_terminate_process_tree", unconfirmed)
    updates: list[list[str]] = []
    runner = make_runner("echo ok", tmp_path, debounce=0.01, timeout=PATIENCE,
                         on_update=lambda: updates.append(list(runner.lines)))

    try:
        runner.trigger()
        await wait_for(lambda: bool(updates))
    finally:
        await runner.close()

    assert updates == [["ok"]]


async def test_close_waits_for_a_command_cancelled_by_a_newer_trigger(tmp_path, posix_shell):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    ready = tmp_path / "ready.txt"
    command = f"echo ready > '{ready.as_posix()}'; sleep 30"
    runner = make_runner(command, workspace, debounce=0.01, timeout=20)
    runner.trigger()
    await wait_for(ready.exists)
    cancelled = runner._task

    runner.trigger()
    await runner.close()

    assert cancelled.done()


# ---------------------------------------------------------------------------
# 刷新接线
# ---------------------------------------------------------------------------


def test_renderer_requests_refresh_for_messages_and_compaction():
    renderer = TerminalRenderer(color=False, output=io.StringIO())
    refreshes: list[str] = []
    renderer.status_refresh = lambda: refreshes.append("refresh")
    message = LLMOutputEvent(step=1, content="done", thinking=None, tool_calls=None,
                             finish_reason="stop", usage=None)

    renderer.render(ContentEvent(content="do", _streaming=True))
    renderer.render(ContentEvent(content="replayed"), replayed=True)
    renderer.render(SubAgentEvent(parent_tool_call_id="call-1", sub_agent_id="sub-1",
                                  title="child", task_preview="child", event=message))
    assert refreshes == []

    renderer.render(message)
    assert len(refreshes) == 1
    renderer.render(SummarizationEvent(estimated_tokens=100, api_tokens=100, token_limit=200,
                                       estimated_after=50))
    assert len(refreshes) == 2
    renderer.render(ContentEvent(content="refusal"))
    assert len(refreshes) == 3


@pytest.mark.parametrize("key", ["permission_mode", "agent"])
async def test_permission_mode_change_requests_refresh(key):
    class Controller:
        settings = SimpleNamespace(permission_mode="default")

        async def apply_setting(self, name, value, *, activation=None):
            self.settings = SimpleNamespace(permission_mode=value)

    refreshes: list[str] = []
    controller = Controller()
    install_permission_mode_trigger(controller, SimpleNamespace(trigger=lambda: refreshes.append(key)))

    await controller.apply_setting(key, "plan")
    await controller.apply_setting(key, "plan")

    assert refreshes == [key]
