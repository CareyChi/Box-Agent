"""运行中权限模式切换与权限对话“本会话允许全部编辑”接线测试（W1）。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from prompt_toolkit import patch_stdout
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from box_agent import agent_profiles, cli, cli_input
from box_agent.agent import Agent
from box_agent.agent_session import AgentSession
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_settings import CLISettings
from box_agent.config import AgentConfig, Config, LLMConfig, ToolsConfig
from box_agent.plugins.builtins import SessionResources
from box_agent.session_context import HostBindings, SessionContext, SessionOptions
from box_agent.session_log import SessionLog
from box_agent.tools.file_tools import WriteTool
from box_agent.tools.permissions import GrantStore


class FixedSizeOutput(DummyOutput):
    """固定宽度的测试输出，便于断言页脚内容。"""

    def __init__(self, columns: int = 80) -> None:
        super().__init__()
        self.columns = columns

    def get_size(self) -> Size:
        return Size(rows=24, columns=self.columns)


def _fragments_text(fragments: list[tuple[str, str]]) -> str:
    return "".join(text for _, text in fragments)


@asynccontextmanager
async def _noop_memory_turn(*args, **kwargs):
    yield


async def _wait_for_condition(predicate, timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError("Timed out waiting for condition")
        await asyncio.sleep(0.02)


async def _run_with_driver(application, driver, *, pipe, turn_tasks, release_turn=None) -> int:
    application_task = asyncio.create_task(application)
    driver_task = asyncio.create_task(driver)
    try:
        done, pending = await asyncio.wait(
            {application_task, driver_task}, timeout=5, return_when=asyncio.FIRST_EXCEPTION,
        )
        for task in (driver_task, application_task):
            if task in done:
                task.result()
        if pending:
            raise TimeoutError("Timed out waiting for terminal application and driver")
        return application_task.result()
    finally:
        if release_turn is not None:
            release_turn.set()
        pipe.close()
        tasks = (driver_task, application_task, *turn_tasks)
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.gather(*turn_tasks, return_exceptions=True)


@pytest.fixture
def interactive_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "home"
    home.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    monkeypatch.setenv("BOX_AGENT_OBSIDIAN_CONFIG", str(home / "obsidian.json"))
    monkeypatch.setattr(patch_stdout, "patch_stdout", lambda **kwargs: nullcontext())
    monkeypatch.setattr(cli, "memory_user_turn", _noop_memory_turn)
    monkeypatch.setattr(
        cli,
        "_cli_traced_turn",
        lambda *a, **kw: nullcontext(SimpleNamespace(turn_id="turn-1", content=None, stop_reason=None)),
    )

    async def _noop_mcp(*args, **kwargs) -> None:
        return None

    monkeypatch.setattr(cli, "_complete_cli_mcp_loading", _noop_mcp)

    writer = WriteTool(workspace, allow_full_access=False)
    config = Config(llm=LLMConfig(api_key="fixture"), agent=AgentConfig(), tools=ToolsConfig())
    log = SessionLog.create(tmp_path / "sessions", session_id="w1-session", cwd=workspace)
    grant_store = GrantStore()
    try:
        agent = Agent(
            object(),
            "Box-Agent",
            [writer],
            workspace_dir=str(workspace),
            session_log=log,
            enable_builtin_tools=False,
        )
        agent._cli_renderer = TerminalRenderer(theme="plain")
        agent.set_permission_negotiator(object())
        session = AgentSession(agent, config=config)
        session.grant_store = grant_store
        options = SessionOptions(profile="cli", workspace_dir=workspace)
        resources = SessionResources(SessionContext(config, options, HostBindings()), tools=[writer])
        session.plugin_session = SimpleNamespace(resources=resources)
        asyncio.run(agent_profiles.set_permission_mode(session, "default", interactive_terminal=True))
        yield session, workspace, writer, home / "config.yaml"
    finally:
        log.close()


def test_shift_tab_confirms_full_once_for_this_session_only(interactive_runtime):
    from box_agent.cli_commands import CommandController
    from box_agent.cli_settings import load_settings

    session, workspace, writer, config_path = interactive_runtime
    apps = []

    class PipeTerminal(cli_input.TerminalInput):
        def _track_activity(self, app):
            apps.append(app)
            return super()._track_activity(app)

    async def exercise(pipe):
        terminal = PipeTerminal(workspace=workspace, history_path=workspace / "history", commands={},
                                input=pipe, output=FixedSizeOutput(96), theme="plain",
                                todo_panel_formatter=lambda items: [])
        controller = CommandController(session=session, workspace=workspace, settings=CLISettings(),
                                       terminal=terminal, renderer=session.agent._cli_renderer,
                                       config_path=config_path, session_id="w1-session")
        terminal.configure_host(permission_mode=lambda: controller.settings.permission_mode,
                                cycle_permission_mode=controller.cycle_permission_mode)
        pending = asyncio.create_task(terminal.read())

        async def shift_to(mode):
            pipe.send_text("\x1b[Z")
            await _wait_for_condition(lambda: controller.settings.permission_mode == mode)
            assert session.permission_mode == mode
            assert writer.allow_full_access is (mode == "full")

        async def answer(keys):
            count = len(apps)
            pipe.send_text("\x1b[Z")
            await _wait_for_condition(lambda: len(apps) > count and apps[-1].is_running)
            assert session.permission_mode == "plan" and not writer.allow_full_access
            pipe.send_text(keys)
            await _wait_for_condition(lambda: terminal.session.app.is_running)

        try:
            await _wait_for_condition(lambda: terminal.session.app.is_running)
            pipe.send_text("draft")
            await shift_to("acceptEdits")
            await shift_to("plan")
            await answer("\x03")
            assert session.permission_mode == "plan" and not writer.allow_full_access
            await answer("\r")
            await _wait_for_condition(lambda: session.permission_mode == "default")
            await shift_to("acceptEdits")
            await shift_to("plan")
            await answer("\x1b[B\r")
            await _wait_for_condition(lambda: controller.settings.permission_mode == "full")
            assert writer.allow_full_access
            assert "bypass permissions(shift+tab)" in _fragments_text(terminal._footer_fragments())
            assert load_settings(workspace).permission_mode == "default"
            for mode in ("default", "acceptEdits", "plan", "full", "default"):
                await shift_to(mode)
            pipe.send_text("\r")
            assert await asyncio.wait_for(pending, 2) == "draft"
        finally:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))


def test_permission_dialog_accept_all_edits_switches_mode_and_updates_footer(
    interactive_runtime, monkeypatch: pytest.MonkeyPatch
):
    session, workspace, writer, config_path = interactive_runtime
    switched_targets: list[str] = []
    real_set_permission_mode = agent_profiles.set_permission_mode

    async def spy_set_permission_mode(sess, mode, *, interactive_terminal=False, _on_committed=None):
        switched_targets.append(mode)
        return await real_set_permission_mode(
            sess, mode, interactive_terminal=interactive_terminal, _on_committed=_on_committed,
        )

    monkeypatch.setattr(agent_profiles, "set_permission_mode", spy_set_permission_mode)

    captured_terminals: list[cli_input.TerminalInput] = []
    negotiation_results: list[bool] = []
    footer_after_accept: list[str] = []
    dialog_started = asyncio.Event()

    async def exercise(pipe):
        base_terminal = cli_input.TerminalInput
        turn_tasks = []

        class PipeTerminal(base_terminal):
            def __init__(self, **kwargs):
                super().__init__(**kwargs, input=pipe, output=FixedSizeOutput(80))
                captured_terminals.append(self)

        monkeypatch.setattr(cli_input, "TerminalInput", PipeTerminal)

        request = {
            "scope": "workspace_edit",
            "requested_scope": "workspace_edit",
            "operation": "edit",
            "path": str(workspace / "app.py"),
            "diff": "--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-old\n+new\n",
            "reason": "Edit file in workspace",
        }

        async def fake_turn(sess, **kwargs):
            turn_tasks.append(asyncio.current_task())
            sess.turn_active = True
            try:
                dialog_started.set()
                granted = await sess.agent._permission_negotiator.negotiate(request)
                negotiation_results.append(granted)
                footer_after_accept.append(_fragments_text(captured_terminals[0]._footer_fragments()))
                # 切到 acceptEdits 后再次遇到工作区编辑请求不再弹窗，直接放行
                second_granted = await sess.agent._permission_negotiator.negotiate(request)
                negotiation_results.append(second_granted)
                return "done"
            finally:
                sess.turn_active = False

        monkeypatch.setattr(cli, "_run_session_turn", fake_turn)

        async def driver():
            await _wait_for_condition(lambda: bool(captured_terminals) and captured_terminals[0]._prompt_task is not None)
            pipe.send_text("edit file\r")
            await asyncio.wait_for(dialog_started.wait(), 2)
            # 等待权限对话暂停主输入并接管 stdin
            await _wait_for_condition(lambda: captured_terminals[0]._pause_depth > 0)
            await asyncio.sleep(0.05)
            # 选择 2. Yes, allow all edits during this session (shift+tab)
            pipe.send_text("2")
            await _wait_for_condition(lambda: len(negotiation_results) == 2)
            await _wait_for_condition(
                lambda: not captured_terminals[0]._busy and captured_terminals[0]._prompt_task is not None
            )
            pipe.send_text("/exit\r")

        async def _noop_async(*args, **kwargs):
            return None

        rc = await _run_with_driver(
            cli._run_interactive_terminal(
                session,
                workspace_dir=workspace,
                config_path=config_path,
                settings=CLISettings(permission_mode="default", theme="plain"),
                session_id="w1-session",
                trace_writer=None,
                session_start=0.0,
                select_skills=_noop_async,
                filter_skills=lambda text: None,
                save_goal=lambda: None,
                mcp_task=None,
                sandbox_mode=False,
            ),
            driver(), pipe=pipe, turn_tasks=turn_tasks,
        )
        assert rc == 0

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))

    assert switched_targets == ["acceptEdits"]
    assert negotiation_results == [True, True]
    assert session.permission_mode == "acceptEdits"
    assert writer.confirm_workspace_edits is False
    assert captured_terminals[0]._permission_mode() == "acceptEdits"
    assert "accept edits(shift+tab)" in footer_after_accept[0]


def test_permission_dialog_mode_switch_failure_keeps_mode_and_shows_error(
    interactive_runtime, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    session, workspace, writer, config_path = interactive_runtime

    async def failing_set_permission_mode(sess, mode, *, interactive_terminal=False, _on_committed=None):
        raise RuntimeError("permission switch rejected")

    monkeypatch.setattr(agent_profiles, "set_permission_mode", failing_set_permission_mode)

    captured_terminals: list[cli_input.TerminalInput] = []
    caught_errors: list[str] = []
    footer_after_failure: list[str] = []
    dialog_started = asyncio.Event()

    async def exercise(pipe):
        base_terminal = cli_input.TerminalInput
        turn_tasks = []

        class PipeTerminal(base_terminal):
            def __init__(self, **kwargs):
                super().__init__(**kwargs, input=pipe, output=FixedSizeOutput(80))
                captured_terminals.append(self)

        monkeypatch.setattr(cli_input, "TerminalInput", PipeTerminal)

        request = {
            "scope": "workspace_edit",
            "requested_scope": "workspace_edit",
            "operation": "create",
            "path": str(workspace / "new.py"),
            "diff": "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+print(1)\n",
            "reason": "Create file in workspace",
        }

        async def fake_turn(sess, **kwargs):
            turn_tasks.append(asyncio.current_task())
            sess.turn_active = True
            try:
                dialog_started.set()
                try:
                    await sess.agent._permission_negotiator.negotiate(request)
                except RuntimeError as exc:
                    caught_errors.append(str(exc))
                footer_after_failure.append(_fragments_text(captured_terminals[0]._footer_fragments()))
                return "done"
            finally:
                sess.turn_active = False

        monkeypatch.setattr(cli, "_run_session_turn", fake_turn)

        async def driver():
            await _wait_for_condition(lambda: bool(captured_terminals) and captured_terminals[0]._prompt_task is not None)
            pipe.send_text("create file\r")
            await asyncio.wait_for(dialog_started.wait(), 2)
            await _wait_for_condition(lambda: captured_terminals[0]._pause_depth > 0)
            await asyncio.sleep(0.05)
            pipe.send_text("2")
            await _wait_for_condition(lambda: len(caught_errors) == 1)
            await _wait_for_condition(
                lambda: not captured_terminals[0]._busy and captured_terminals[0]._prompt_task is not None
            )
            pipe.send_text("/exit\r")

        async def _noop_async(*args, **kwargs):
            return None

        rc = await _run_with_driver(
            cli._run_interactive_terminal(
                session,
                workspace_dir=workspace,
                config_path=config_path,
                settings=CLISettings(permission_mode="default", theme="plain"),
                session_id="w1-session",
                trace_writer=None,
                session_start=0.0,
                select_skills=_noop_async,
                filter_skills=lambda text: None,
                save_goal=lambda: None,
                mcp_task=None,
                sandbox_mode=False,
            ),
            driver(), pipe=pipe, turn_tasks=turn_tasks,
        )
        assert rc == 0

    with create_pipe_input() as pipe:
        asyncio.run(exercise(pipe))

    out = capsys.readouterr().out
    assert caught_errors == ["permission switch rejected"]
    assert session.permission_mode == "default"
    assert writer.confirm_workspace_edits is True
    assert captured_terminals[0]._permission_mode() == "default"
    assert not session.grant_store.has_grant("workspace_edit", "workspace_edit")
    assert footer_after_failure[0] == "  ⏸ manual mode · esc to interrupt"
    assert "● permission switch rejected" in out


@pytest.mark.parametrize("driver_failure", [False, True], ids=["success", "driver-failure"])
def test_shift_tab_during_active_run_cycles_permission_mode_and_updates_footer(
    interactive_runtime, monkeypatch: pytest.MonkeyPatch, driver_failure: bool,
):
    session, workspace, writer, config_path = interactive_runtime
    captured_terminals: list[cli_input.TerminalInput] = []
    turn_started = asyncio.Event()
    release_turn = asyncio.Event()
    observed_states: list[tuple[str, bool, str]] = []

    async def exercise(pipe):
        base_terminal = cli_input.TerminalInput
        turn_tasks = []

        class PipeTerminal(base_terminal):
            def __init__(self, **kwargs):
                super().__init__(**kwargs, input=pipe, output=FixedSizeOutput(80))
                captured_terminals.append(self)

        monkeypatch.setattr(cli_input, "TerminalInput", PipeTerminal)

        async def fake_turn(sess, **kwargs):
            turn_tasks.append(asyncio.current_task())
            sess.turn_active = True
            try:
                turn_started.set()
                await asyncio.wait_for(release_turn.wait(), 3)
                return "done"
            finally:
                sess.turn_active = False

        monkeypatch.setattr(cli, "_run_session_turn", fake_turn)

        async def driver():
            await _wait_for_condition(lambda: bool(captured_terminals) and captured_terminals[0]._prompt_task is not None)
            pipe.send_text("long task\r")
            await asyncio.wait_for(turn_started.wait(), 2)
            if driver_failure:
                raise RuntimeError("controlled driver failure")
            terminal = captured_terminals[0]
            await _wait_for_condition(lambda: terminal._busy and terminal._prompt_task is not None)

            for expected_mode in ("acceptEdits", "plan", "default"):
                pipe.send_text("\x1b[Z")
                await _wait_for_condition(lambda m=expected_mode: terminal._permission_mode() == m)
                observed_states.append(
                    (
                        session.permission_mode,
                        writer.confirm_workspace_edits,
                        _fragments_text(terminal._footer_fragments()),
                    )
                )

            release_turn.set()
            await _wait_for_condition(lambda: not terminal._busy and terminal._prompt_task is not None)
            pipe.send_text("/exit\r")

        async def _noop_async(*args, **kwargs):
            return None

        rc = await _run_with_driver(
            cli._run_interactive_terminal(
                session,
                workspace_dir=workspace,
                config_path=config_path,
                settings=CLISettings(permission_mode="default", theme="plain"),
                session_id="w1-session",
                trace_writer=None,
                session_start=0.0,
                select_skills=_noop_async,
                filter_skills=lambda text: None,
                save_goal=lambda: None,
                mcp_task=None,
                sandbox_mode=False,
            ),
            driver(), pipe=pipe, turn_tasks=turn_tasks, release_turn=release_turn,
        )
        assert rc == 0

    with create_pipe_input() as pipe:
        if driver_failure:
            with pytest.raises(RuntimeError, match="controlled driver failure"):
                asyncio.run(exercise(pipe))
            assert release_turn.is_set()
            assert not session.turn_active
            assert captured_terminals[0]._prompt_task is None
            return
        asyncio.run(exercise(pipe))

    assert [state[0] for state in observed_states] == ["acceptEdits", "plan", "default"]
    assert [state[1] for state in observed_states] == [False, True, True]
    assert "accept edits(shift+tab)" in observed_states[0][2]
    assert "plan mode(shift+tab)" in observed_states[1][2]
    assert observed_states[2][2] == "  ⏸ manual mode · esc to interrupt"
