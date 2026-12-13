"""shell 模式（输入开头 `!`）的输入、渲染与宿主接线测试（U09）。"""

from __future__ import annotations

import asyncio
import shlex
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
import yaml
from prompt_toolkit import patch_stdout
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import cli, cli_input, cli_transcript, terminal_shell
from box_agent.cli_commands import COMMANDS
from box_agent.cli_input import TerminalInput
from box_agent.cli_renderer import TerminalRenderer
from box_agent.terminal_shell import ShellCommandResult
from box_agent.tools.skill_scratch import SessionSkillScratch
from box_agent.utils.terminal_utils import ANSI_ESCAPE_RE, calculate_display_width


class FixedSizeOutput(DummyOutput):
    """固定列数的终端输出，用于窄终端与边框宽度断言。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__()
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


async def wait_until(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("状态未在预期时间内更新")


def make_terminal(
    tmp_path,
    pipe,
    *,
    commands=None,
    columns: int = 80,
    theme: str = "dark",
    on_shell_command=None,
    **kwargs,
) -> TerminalInput:
    return TerminalInput(
        workspace=tmp_path,
        history_path=tmp_path / "history",
        commands=COMMANDS if commands is None else commands,
        theme=theme,
        input=pipe,
        output=FixedSizeOutput(columns),
        todo_panel_formatter=lambda items: [],
        on_shell_command=on_shell_command,
        **kwargs,
    )


def python_command(code: str) -> str:
    if sys.platform == "win32":
        quote = lambda value: "'" + value.replace("'", "''") + "'"
        return f"& {quote(sys.executable)} -c {quote(code)}; exit $LASTEXITCODE"
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"


# ---------------------------------------------------------------------------
# 输入层：进入、样式切换、退出（Esc / Backspace / Ctrl+U）与提交
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exit_key",
    [
        "\x1b",   # Esc
        "\x7f",   # Backspace
        "\x15",   # Ctrl+U
    ],
)
def test_shell_mode_enter_and_exit_on_empty_input(tmp_path, exit_key):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, columns=60)
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        assert not terminal.shell_mode
        assert terminal._prompt_fragments() == [("class:text", "> ")]
        assert terminal._top_border_fragments()[0][0] == "class:promptborder"

        pipe.send_text("!")
        await wait_until(lambda: terminal.shell_mode)
        assert terminal.session.default_buffer.text == ""
        assert terminal._prompt_fragments() == [("class:bashborder", "! ")]
        assert terminal._top_border_fragments()[0][0] == "class:bashborder"
        assert terminal._bottom_border_fragments()[0][0] == "class:bashborder"
        assert calculate_display_width(terminal._top_border_fragments()[0][1]) == 60

        pipe.send_text(exit_key)
        await wait_until(lambda: not terminal.shell_mode)
        assert terminal._prompt_fragments() == [("class:text", "> ")]
        assert terminal._top_border_fragments()[0][0] == "class:promptborder"

        # 退出后仍可正常提交普通消息，不会误触发 /rewind
        pipe.send_text("hello\r")
        assert await asyncio.wait_for(pending, 2) == "hello"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_bang_in_non_empty_input_is_ordinary_character(tmp_path):
    async def exercise(pipe):
        terminal = make_terminal(tmp_path, pipe, commands={})
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        pipe.send_text("hello!\r")
        result = await asyncio.wait_for(pending, 2)
        assert result == "hello!"
        assert not terminal.shell_mode

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_shell_mode_suppresses_menus_and_submits_command_to_callback(tmp_path):
    (tmp_path / "demo.txt").write_text("demo", encoding="utf-8")
    received: list[str] = []

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path,
            pipe,
            on_shell_command=lambda cmd: received.append(cmd),
        )
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)

        pipe.send_text("!/help @demo")
        await wait_until(lambda: terminal.session.default_buffer.text == "/help @demo")
        assert terminal.shell_mode
        assert not terminal._menu.open
        assert not terminal._file_menu.open

        # 非空时按 Ctrl+U 只清空文本，保持在 shell 模式；再次 Ctrl+U 才退出
        pipe.send_text("\x15")
        await wait_until(lambda: terminal.session.default_buffer.text == "")
        assert terminal.shell_mode

        pipe.send_text("echo !ok\r")
        await wait_until(lambda: received == ["echo !ok"])
        assert not terminal.shell_mode

        # 提交完 shell 命令后自动回到普通模式，可继续提交普通消息
        pipe.send_text("after shell\r")
        assert await asyncio.wait_for(pending, 2) == "after shell"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_shell_mode_not_entered_while_turn_busy(tmp_path):
    received: list[str] = []

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path,
            pipe,
            commands={},
            on_shell_command=lambda cmd: received.append(cmd),
        )
        pending = asyncio.create_task(terminal.read(busy=True))
        await asyncio.sleep(0.05)

        pipe.send_text("!echo queued\r")
        result = await asyncio.wait_for(pending, 2)
        assert result == "!echo queued"
        assert received == []
        assert not terminal.shell_mode

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


# ---------------------------------------------------------------------------
# 渲染层：! <命令> 回显、折叠/Ctrl+O 展开、错误/超时/中断、窄终端与 plain 主题
# ---------------------------------------------------------------------------


def test_renderer_shell_echo_collapse_expand_and_plain_theme(capsys):
    renderer = TerminalRenderer(theme="dark", color=True, width=80)
    result = ShellCommandResult(
        command="python -c 'print(1..5)'",
        exit_code=0,
        output="line1\nline2\nline3\nline4\nline5",
        timed_out=False,
        truncated=False,
    )
    renderer.render_shell_result(result, command=result.command)
    first_out = capsys.readouterr().out
    assert "! python -c 'print(1..5)'" in first_out
    assert renderer.theme.code("bashBorder") in first_out
    assert "  ⎿  line1" in first_out
    assert "     line2" in first_out
    assert "     line3" in first_out
    assert "line4" not in first_out
    assert "… +2 lines (ctrl+o to expand)" in first_out

    # Ctrl+O 展开全部输出
    renderer.toggle_details()
    expanded_out = capsys.readouterr().out
    assert "line4" in expanded_out
    assert "line5" in expanded_out

    # plain 主题无任何 ANSI 转义序列
    plain_renderer = TerminalRenderer(theme="plain", width=50)
    plain_renderer.render_shell_result(
        ShellCommandResult(
            command="x" * 60,
            exit_code=0,
            output="",
            timed_out=False,
            truncated=False,
        ),
        command="x" * 60,
    )
    plain_out = capsys.readouterr().out
    assert ANSI_ESCAPE_RE.search(plain_out) is None
    assert "(No content)" in plain_out
    for line in plain_out.splitlines():
        assert calculate_display_width(line) <= 50


def test_renderer_shell_error_timeout_and_interrupt(capsys):
    renderer = TerminalRenderer(theme="plain", width=80)

    renderer.render_shell_result(
        ShellCommandResult(
            command="fail",
            exit_code=7,
            output="bad output",
            timed_out=False,
            truncated=False,
        ),
        command="fail",
    )
    out = capsys.readouterr().out
    assert "! fail" in out
    assert "  ⎿  bad output" in out
    assert "Error: Exit code 7" in out

    renderer.render_shell_result(
        ShellCommandResult(
            command="slow",
            exit_code=None,
            output="",
            timed_out=True,
            truncated=False,
        ),
        command="slow",
    )
    out = capsys.readouterr().out
    assert "  ⎿  Error: Command timed out" in out

    renderer.render_shell_interrupted()
    out = capsys.readouterr().out
    assert "  ⎿  Interrupted by user" in out


# ---------------------------------------------------------------------------
# 宿主接线：超时、中断、不启动模型运行、写入上下文
# ---------------------------------------------------------------------------


def test_host_shell_mode_timeout_and_interrupt_with_fake_runner(tmp_path, monkeypatch, capsys):
    async def exercise(pipe):
        renderer = TerminalRenderer(theme="plain", width=80)
        terminal = make_terminal(
            tmp_path,
            pipe,
            commands={},
            indicator=renderer.indicator_fragments,
        )
        session = SimpleNamespace(
            turn_active=False,
            run_handle=SimpleNamespace(is_active=False),
        )

        # 1. 超时路径
        async def fake_timeout(sess, cmd, *, timeout=120.0):
            assert sess is session
            assert timeout == 120.0
            return ShellCommandResult(cmd, None, "partial line", True, False)

        monkeypatch.setattr(terminal_shell, "run_shell_command", fake_timeout)
        await cli._run_shell_mode_command(session, terminal, renderer, "long-task")
        timeout_out = capsys.readouterr().out
        assert "! long-task" in timeout_out
        assert "  ⎿  partial line" in timeout_out
        assert "Error: Command timed out" in timeout_out
        assert renderer.activity == "ready"

        # 2. Esc 中断路径
        started = asyncio.Event()
        cancelled = False

        async def fake_blocking(sess, cmd, *, timeout=120.0):
            nonlocal cancelled
            started.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled = True
                raise

        monkeypatch.setattr(terminal_shell, "run_shell_command", fake_blocking)
        run_task = asyncio.create_task(
            cli._run_shell_mode_command(session, terminal, renderer, "sleep-cmd")
        )
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b")
        await asyncio.wait_for(run_task, 2)
        interrupt_out = capsys.readouterr().out
        assert cancelled is True
        assert "! sleep-cmd" in interrupt_out
        assert "  ⎿  Interrupted by user" in interrupt_out
        assert renderer.activity == "ready"

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_interactive_cli_shell_mode_runs_command_without_starting_model(
    tmp_path, monkeypatch, capsys
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    home = tmp_path / "state"
    home.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    monkeypatch.setenv("BOX_AGENT_OBSIDIAN_CONFIG", str(home / "obsidian.json"))
    config = home / "config.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "provider": "openai",
                "api_key": "fixture-key",
                "api_base": "https://example.com/v1",
                "model": "fixture-model",
                "context_window": 32768,
                "max_output_tokens": 2048,
                "agent": {"enable_memory": False, "enable_memory_extraction": False},
                "tools": {
                    "enable_mcp": False,
                    "enable_skills": False,
                    "enable_sub_agent": False,
                    "enable_bash": False,
                    "enable_file_tools": False,
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(patch_stdout, "patch_stdout", lambda **kwargs: nullcontext())

    async def base_tools(*args, **kwargs):
        return [], None, None, None

    monkeypatch.setattr(cli, "initialize_base_tools", base_tools)
    scratch = SessionSkillScratch(workspace)
    monkeypatch.setattr(cli, "add_workspace_tools", lambda *args, **kwargs: scratch)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "box-agent",
            "--config",
            str(config),
            "--workspace",
            str(workspace),
            "--theme",
            "plain",
            "--no-verify-api",
            "--no-sandbox",
        ],
    )

    model_turns: list[str] = []

    async def fail_if_model_called(session, *, user_message, **kwargs):
        model_turns.append(str(user_message))
        raise AssertionError("shell 模式不应启动模型运行")

    monkeypatch.setattr(cli, "_run_session_turn", fail_if_model_called)

    cmd = python_command("for i in range(1, 6): print(f'row-{i}')")
    terminal_cls = cli_input.TerminalInput
    shell_done = asyncio.Event()
    viewed: list[str] = []

    async def inspect_transcript_view() -> None:
        """Ctrl+O 打开完整记录视图（§4.10）：核对全部展开的内容后关闭，再退出。"""

        await wait_until(lambda: cli_transcript._active_view is not None)
        viewed.extend(ANSI_ESCAPE_RE.sub("", line) for line in cli_transcript._active_view.visible_lines())
        await cli_transcript.close_active_view()
        pipe.send_text("/exit\r")

    class ScriptedTerminal(terminal_cls):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, input=pipe, output=FixedSizeOutput(80))
            self._scripted = False

        def configure_host(self, **kwargs):
            original_shell = kwargs.get("on_shell_command")
            if original_shell is not None:
                async def wrapped_shell(command):
                    await original_shell(command)
                    shell_done.set()
                    pipe.send_text("\x0f")
                    asyncio.get_running_loop().create_task(inspect_transcript_view())

                kwargs["on_shell_command"] = wrapped_shell
            super().configure_host(**kwargs)

        async def read(self, **kwargs):
            if not self._scripted:
                self._scripted = True
                pipe.send_text(f"!{cmd}\r")
            return await asyncio.wait_for(super().read(**kwargs), 10)

    monkeypatch.setattr(cli_input, "TerminalInput", ScriptedTerminal)
    with create_pipe_input() as pipe:
        status = cli.main()

    out = capsys.readouterr().out
    assert status == 0, out
    assert shell_done.is_set()
    assert model_turns == []
    assert f"! {cmd[:30]}" in out
    assert "  ⎿  row-1" in out
    assert "… +2 lines (ctrl+o to expand)" in out
    # Ctrl+O 打开完整记录视图：展开内容只在视图里，不写到主屏
    assert "     row-4" not in out and "     row-5" not in out
    assert "     row-4" in viewed and "     row-5" in viewed


def test_shell_mode_uses_isolated_history_file_and_reverse_search(tmp_path):
    received: list[str] = []

    async def exercise(pipe):
        terminal = make_terminal(
            tmp_path,
            pipe,
            commands={},
            on_shell_command=lambda cmd: received.append(cmd),
        )
        # 1. 普通模式提交聊天消息
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("chat message\r")
        assert await asyncio.wait_for(pending, 2) == "chat message"

        # 2. 进入 shell 模式，按 ↑ 不取回聊天消息
        pending = asyncio.create_task(terminal.read())
        await asyncio.sleep(0.05)
        pipe.send_text("!")
        await wait_until(lambda: terminal.shell_mode)
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[A")
        await asyncio.sleep(0.05)
        assert terminal.session.default_buffer.text == ""

        # 3. 执行 shell 命令，不带 ! 前缀写入独立的 shell 历史文件
        pipe.send_text("echo from-shell\r")
        await wait_until(lambda: received == ["echo from-shell"])
        await wait_until(lambda: not terminal.shell_mode)
        await asyncio.sleep(0.05)

        # 4. 退出到普通模式后，按 ↑ 只取回聊天消息，不取回 shell 命令
        pipe.send_text("\x1b[A")
        await wait_until(lambda: terminal.session.default_buffer.text == "chat message")
        pipe.send_text("\x15")
        await wait_until(lambda: terminal.session.default_buffer.text == "")

        # 5. 再次进入 shell 模式，↑ 与 Ctrl+R 只取 shell 历史
        pipe.send_text("!")
        await wait_until(lambda: terminal.shell_mode)
        await asyncio.sleep(0.05)
        pipe.send_text("\x1b[A")
        await wait_until(lambda: terminal.session.default_buffer.text == "echo from-shell")
        # 退出并重新进入 shell 模式，测试 Ctrl+R 反向搜索只命中 shell 历史
        pipe.send_text("\x15")
        await wait_until(lambda: terminal.session.default_buffer.text == "")
        pipe.send_text("\x1b")
        await wait_until(lambda: not terminal.shell_mode)
        pipe.send_text("!")
        await wait_until(lambda: terminal.shell_mode)
        await asyncio.sleep(0.05)
        pipe.send_text("\x12from-shell")
        await wait_until(lambda: terminal.session.default_buffer.text == "echo from-shell")
        # 搜索中 Enter 接受并提交（ui.md §5.5）：匹配到的命令直接按 shell 命令执行
        pipe.send_text("\r")
        await wait_until(lambda: received == ["echo from-shell", "echo from-shell"])
        await wait_until(lambda: not terminal.shell_mode)

        await terminal.stop_reading()
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))

    shell_history_file = tmp_path / "history.shell"
    assert shell_history_file.exists()
    shell_history_text = shell_history_file.read_text(encoding="utf-8")
    assert "+echo from-shell" in shell_history_text
    assert "!echo from-shell" not in shell_history_text
    assert "chat message" not in shell_history_text
