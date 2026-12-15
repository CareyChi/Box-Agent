"""W2b：M4 的主循环接线（ui.md §5.7、data-model.md §3.1、§3.6）。

终端、回合与模型服务都用替身；只写临时 BOX_AGENT_HOME，不读写真实剪贴板、不弹窗。
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml
from prompt_toolkit import patch_stdout
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.output.plain_text import PlainTextOutput

from box_agent import cli, cli_input, cli_notify, cli_trust
from box_agent.api.input import UserInput
from box_agent.cli_commands import WORKFLOWS, SessionSwitch
from box_agent.cli_renderer import TerminalRenderer
from box_agent.cli_settings import CLISettings
from box_agent.cli_transcript import ENTRY_USER, Transcript
from box_agent.cli_trust import (
    TRUST_FILE_NAME,
    TRUST_NO,
    TRUST_TITLE,
    TRUST_YES,
    is_trusted,
    record_trust,
)
from box_agent.custom_commands import CommandInvocation
from box_agent.session_log import SessionLog
from box_agent.tools.permissions import GrantStore

IMAGE = {"type": "image", "data": "Zml4dHVyZQ==", "mimeType": "image/png"}


@pytest.fixture(autouse=True)
def isolated_session_trust():
    """本进程内已接受但不落盘的信任键按用例隔离。"""

    cli_trust.clear_session_trust()
    yield
    cli_trust.clear_session_trust()


def image_input(text: str) -> UserInput:
    """带一张占位图片的提交内容；图片字节是固定占位，不读剪贴板。"""

    return UserInput(blocks=({"type": "text", "text": text}, IMAGE))


def terminal_class(inputs, records, *, trust=TRUST_NO, on_input=None):
    """TerminalInput 的替身类：实例共用脚本与记录，按钮序列经 write_sequence 写出。"""

    remaining = list(inputs)

    class Terminal:
        input_mode = "modern"

        def __init__(self, **kwargs):
            self.session = SimpleNamespace(completer=SimpleNamespace())
            records["terminals"].append(self)

        def configure_host(self, **kwargs):
            pass

        def set_busy(self, busy):
            pass

        def set_editor_mode(self, mode):
            records["editor_modes"].append(mode)

        def write_sequence(self, text):
            records["sequences"].append(text)

        def restore_draft(self, draft):
            pass

        def take_draft(self):
            return ""

        async def wait_for_interrupt(self):
            await asyncio.Event().wait()

        async def read(self, **kwargs):
            if not remaining:
                raise AssertionError("terminal script exhausted")
            value = remaining.pop(0)
            if on_input is not None:
                on_input(value)
            return value

        @asynccontextmanager
        async def pause(self):
            """主输入让出 stdin 时，以管道驱动独立的信任对话。"""

            buffer = io.StringIO()
            with create_pipe_input() as pipe:
                self.session.input = pipe
                self.session.output = PlainTextOutput(buffer)
                self.session.style = None
                pipe.send_text({TRUST_NO: "\r", TRUST_YES: "\x1b[B\r"}[trust])
                yield
            title = buffer.getvalue().lstrip("─\r\n ").splitlines()[0]
            records["dialogs"].append(title)

        async def finish_read(self, task):
            if task is None:
                return None
            task.cancel()
            result, = await asyncio.gather(task, return_exceptions=True)
            return None if isinstance(result, BaseException) else result

    return Terminal


def new_records() -> dict:
    return {"terminals": [], "sequences": [], "editor_modes": [], "dialogs": []}


def simulate_terminal(monkeypatch, *, stdin_tty=True, stdout_tty=True, term="xterm-256color"):
    """把当前进程当成指定终端：stdin、stdout 是否 TTY 与 TERM 取值分别可控。"""

    monkeypatch.setattr(type(sys.stdin), "isatty", lambda self: stdin_tty)
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda self: stdout_tty)
    monkeypatch.setenv("TERM", term)


@asynccontextmanager
async def _noop_memory_turn(*args, **kwargs):
    yield


@pytest.fixture
def interactive_loop(tmp_path, monkeypatch):
    """直接驱动现代输入的主循环：真实的命令控制器与会话日志，终端与回合用替身。"""

    home = tmp_path / "state"
    home.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    monkeypatch.setattr(patch_stdout, "patch_stdout", lambda **kwargs: nullcontext())
    monkeypatch.setattr(cli, "memory_user_turn", _noop_memory_turn)
    monkeypatch.setattr(cli, "_cli_traced_turn", lambda *args, **kwargs: nullcontext(
        SimpleNamespace(turn_id="turn-1", content=None, stop_reason=None)))
    turns: list = []
    injected: list = []
    loop = SimpleNamespace(home=home, workspace=workspace, records=new_records(), invocations=[])

    async def _noop(*args, **kwargs):
        return None

    async def _send(command):
        injected.append(command)

    def run(inputs, *, settings=None, trust=TRUST_NO, on_input=None, turn=None, skill_loader=None,
            renderer=None, stdin_tty=True, stdout_tty=True, term="xterm-256color"):
        loop.records = records = new_records()
        loop.invocations = invocations = []
        simulate_terminal(monkeypatch, stdin_tty=stdin_tty, stdout_tty=stdout_tty, term=term)
        monkeypatch.setattr(cli_input, "TerminalInput",
                            terminal_class(iter(inputs), records, trust=trust, on_input=on_input))
        log = SessionLog.create(home / "sessions", session_id="m4-runtime", cwd=workspace)
        agent = SimpleNamespace(
            _cli_renderer=renderer or TerminalRenderer(theme="plain", width=80),
            _permission_negotiator=None, _proposal_negotiator=None,
            _input_allowed_directories=(), session_log=log, tools={}, messages=[],
            last_stop_reason="end_turn", session_id="m4-runtime", workspace_dir=workspace,
            llm=SimpleNamespace(model="fixture-model"), thinking_enabled=False,
            default_thinking_enabled=False,
        )
        session = SimpleNamespace(
            agent=agent,
            config=SimpleNamespace(llm=SimpleNamespace(model="fixture-model"),
                                   agent=SimpleNamespace(memory_backend_type="none")),
            skill_loader=skill_loader, skill_scratch_dir=None, source_text="", cancelled=False,
            force_plan_start=False, pending_plan_approval=None,
            run_handle=SimpleNamespace(is_active=False, cancel=_noop, send=_send),
            grant_store=GrantStore(), permission_mode="default",
        )

        async def fake_turn(sess, *, user_message, **kwargs):
            turns.append(user_message)
            invocations.append(kwargs.get("command_invocation"))
            if turn is not None:
                await turn(len(turns))
            return "fixture response"

        monkeypatch.setattr(cli, "_run_session_turn", fake_turn)
        try:
            code = asyncio.run(cli._run_interactive_terminal(
                session, workspace_dir=workspace, config_path=home / "config.yaml",
                settings=settings or CLISettings(theme="plain", notification_channel="notifications_disabled"),
                session_id="m4-runtime", trace_writer=None, session_start=0.0,
                select_skills=_noop, filter_skills=lambda text: None, save_goal=lambda: None,
                mcp_task=None, sandbox_mode=False,
            ))
        finally:
            log.close()
        return code, records, turns, injected

    loop.run = run
    return loop


@pytest.fixture
def interactive_cli(tmp_path, monkeypatch):
    """从 main() 启动现代输入的交互 CLI：终端与回合用替身，不调用模型服务。"""

    home = tmp_path / "state"
    home.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    monkeypatch.setenv("BOX_AGENT_OBSIDIAN_CONFIG", str(home / "obsidian.json"))
    config = home / "config.yaml"
    config.write_text(yaml.safe_dump({
        "provider": "openai", "api_key": "fixture-key",
        "api_base": "https://example.com/v1", "model": "fixture-model",
        "context_window": 32768, "max_output_tokens": 2048,
        "agent": {"enable_memory": False, "enable_memory_extraction": False},
        "tools": {"enable_mcp": False, "enable_skills": False, "enable_sub_agent": False,
                  "enable_bash": False, "enable_file_tools": False},
    }), encoding="utf-8")
    monkeypatch.setattr(patch_stdout, "patch_stdout", lambda **kwargs: nullcontext())

    async def base_tools(*args, **kwargs):
        return [], None, None, None

    monkeypatch.setattr(cli, "initialize_base_tools", base_tools)
    monkeypatch.setattr(cli, "add_workspace_tools", lambda *args, **kwargs: None)
    turns: list = []

    async def record_turn(session, *, user_message, **kwargs):
        turns.append(user_message)
        return "fixture response"

    monkeypatch.setattr(cli, "_run_session_turn", record_turn)

    def run(inputs, *, trust=TRUST_NO, stdin_tty=True, stdout_tty=True, term="xterm-256color",
            extra_argv=()):
        records = new_records()
        simulate_terminal(monkeypatch, stdin_tty=stdin_tty, stdout_tty=stdout_tty, term=term)
        monkeypatch.setattr(cli_input, "TerminalInput", terminal_class(iter(inputs), records, trust=trust))
        monkeypatch.setattr(sys, "argv", ["box-agent", "--config", str(config), "--workspace", str(workspace),
                                          "--no-verify-api", "--no-sandbox", *extra_argv])
        return cli.main(), records

    return SimpleNamespace(home=home, workspace=workspace, run=run, turns=turns)


def _released_by(value):
    """运行中提交的输入被读到时放行当前回合。"""

    released = asyncio.Event()

    def on_input(submitted):
        if submitted is value:
            released.set()

    return on_input, lambda _number: released.wait()


def test_image_submission_reaches_the_turn_with_its_images(interactive_loop):
    code, _, turns, _ = interactive_loop.run([image_input("look [Image #1]"), "/exit"])

    assert code == 0
    assert len(turns) == 1
    assert isinstance(turns[0], UserInput)
    assert turns[0].blocks == ({"type": "text", "text": "look [Image #1]"}, IMAGE)


def test_queued_image_input_keeps_its_images_for_its_own_turn(interactive_loop):
    queued = image_input("next [Image #1]")
    on_input, wait_turn = _released_by(queued)
    code, _, turns, _ = interactive_loop.run(
        ["start", queued, "/exit", "/exit"], on_input=on_input, turn=wait_turn)

    assert code == 0
    assert turns[0] == "start"
    assert isinstance(turns[1], UserInput)
    assert turns[1].blocks == ({"type": "text", "text": "next [Image #1]"}, IMAGE)


def test_steer_with_images_injects_them_into_the_active_run(interactive_loop, capsys):
    steer = image_input("/steer look [Image #1]")
    on_input, wait_turn = _released_by(steer)
    code, _, turns, injected = interactive_loop.run(
        ["start", steer, "/exit", "/exit"], on_input=on_input, turn=wait_turn)

    assert code == 0
    assert len(turns) == 1
    assert injected[0].payload["input"]["blocks"] == [{"type": "text", "text": "look [Image #1]"}, IMAGE]
    assert capsys.readouterr().out.count("❯ /steer look [Image #1]") == 1


def test_retry_resends_the_last_prompt_with_its_images(interactive_loop):
    on_input, wait_turn = _released_by("/retry")
    code, _, turns, _ = interactive_loop.run(
        [image_input("first [Image #1]"), "/retry", "/exit", "/exit"], on_input=on_input, turn=wait_turn)

    assert code == 0
    assert len(turns) == 2
    assert turns[1] == turns[0]
    assert turns[1].blocks == ({"type": "text", "text": "first [Image #1]"}, IMAGE)


def test_exit_command_is_read_from_the_text_of_an_image_input(interactive_loop):
    code, _, turns, _ = interactive_loop.run([image_input("/exit")])

    assert code == 0
    assert turns == []


def test_slash_command_is_read_from_the_text_of_an_image_input(interactive_loop, capsys):
    code, _, turns, _ = interactive_loop.run([image_input("/nosuch [Image #1]"), "/exit"])

    assert code == 0
    assert turns == []
    assert "Unknown command: /nosuch [Image #1]. Type /help." in capsys.readouterr().out


def test_interactive_dispatch_echoes_commands_once_without_expanding_them(interactive_loop):
    transcript = Transcript()
    renderer = TerminalRenderer(theme="plain", width=80, transcript=transcript)
    code, _, turns, _ = interactive_loop.run(["/version", "/review", "/exit"], renderer=renderer)
    assert code == 0
    assert turns == [WORKFLOWS["/review"]]
    assert [entry.payload for entry in transcript.entries if entry.kind == ENTRY_USER] == [
        "/version", "/review", "/exit",
    ]


def test_workflow_command_keeps_the_images_of_the_submission(interactive_loop):
    code, _, turns, _ = interactive_loop.run([image_input("/review"), "/exit"])

    assert code == 0
    assert len(turns) == 1
    assert isinstance(turns[0], UserInput)
    assert turns[0].blocks == ({"type": "text", "text": WORKFLOWS["/review"]}, IMAGE)


def test_custom_command_keeps_the_images_of_the_submission(interactive_loop):
    commands = interactive_loop.workspace / ".box-agent" / "commands"
    commands.mkdir(parents=True)
    (commands / "hello.md").write_text(
        "---\ndescription: say hello\n---\nSay hello.\n", encoding="utf-8", newline="\n")

    code, _, turns, _ = interactive_loop.run([image_input("/hello"), "/exit"])

    assert code == 0
    assert len(turns) == 1
    assert isinstance(turns[0], UserInput)
    assert turns[0].blocks == ({"type": "text", "text": "/hello"}, IMAGE)
    invocation = CommandInvocation.from_snapshot(interactive_loop.invocations[0])
    assert invocation.original_fingerprint == turns[0].fingerprint()
    assert invocation.expanded_input.blocks == ({"type": "text", "text": "Say hello.\n"}, IMAGE)


def test_skill_prompt_keeps_the_images_of_the_submission(interactive_loop):
    loader = SimpleNamespace(list_skills=lambda: (), get_skill=lambda name: object())

    code, _, turns, _ = interactive_loop.run([image_input("/skills use demo"), "/exit"], skill_loader=loader)

    assert code == 0
    assert len(turns) == 1
    assert isinstance(turns[0], UserInput)
    assert turns[0].blocks == ({"type": "text", "text": "/demo"}, IMAGE)


def test_shell_prefix_during_a_run_is_read_from_the_text_of_an_image_input(interactive_loop, capsys):
    shell = image_input("!ls [Image #1]")
    on_input, wait_turn = _released_by(shell)
    code, _, turns, injected = interactive_loop.run(
        ["start", shell, "/exit", "/exit"], on_input=on_input, turn=wait_turn)

    assert code == 0
    assert len(turns) == 1
    assert injected == []
    assert "Wait for the current run to finish before running shell commands." in capsys.readouterr().out


def test_editor_mode_is_applied_when_the_terminal_starts(interactive_loop):
    _, records, _, _ = interactive_loop.run(
        ["/exit"], settings=CLISettings(theme="plain", editor_mode="vim",
                                        notification_channel="notifications_disabled"))

    assert records["editor_modes"] == ["vim"]


def test_compact_from_resumed_cli_reduces_usage_and_shows_recorded_summary(interactive_cli, monkeypatch, capsys):
    """从真实入口恢复已有会话；只替换摘要模型和终端，不发出网络请求。"""
    from contextlib import closing

    from box_agent.cli_commands import CommandController
    from tests.test_context_control import OfflineSummaryModel, fixture_history

    root, workspace = interactive_cli.home / "sessions", interactive_cli.workspace
    record_trust(interactive_cli.home, workspace)
    session_id = "compact-short-history"
    history = fixture_history()[1:5]
    with closing(SessionLog.create(root, session_id=session_id, cwd=workspace)) as log:
        log.append_unlogged_messages(history, turn=1, step=1)
        log.flush()

    dispatch = CommandController.dispatch
    model = OfflineSummaryModel()
    readings = []
    entries = []

    async def observe(controller, text):
        if text != "/compact":
            return await dispatch(controller, text)
        controller.session.summary_llm = model
        readings.append(controller.context_info()["estimated_tokens"])
        outcome = await dispatch(controller, text)
        readings.append(controller.context_info()["estimated_tokens"])
        entries.extend(controller.renderer.transcript.entries)
        return outcome

    monkeypatch.setattr(CommandController, "dispatch", observe)
    status, _ = interactive_cli.run(["/compact", "/exit"], extra_argv=("--resume", session_id, "--theme", "plain"))
    output = capsys.readouterr().out
    assert status == 0 and len(model.requests) == 1
    before, after = readings
    assert after < before
    assert f"Compacted · {before:,} → {after:,} estimated tokens" in output
    assert "ctrl+o to see full summary" in output and "Goal: preserve the Box-Agent identity" in output
    assert entries[-1].summary == model.summary_text.removeprefix("<summary>").removesuffix("</summary>")
    with closing(SessionLog.open(root, session_id=session_id, cwd=workspace)) as log:
        assert log.replay().messages[0].summary_body == entries[-1].summary
        recorded = [message.content for _, message, _ in log.history_messages() if message.source != "runtime"]
        assert recorded == [message.content for message in history]


def test_saved_editor_mode_survives_a_session_reopen(interactive_cli):
    home, workspace = interactive_cli.home, interactive_cli.workspace
    (home / "settings.json").write_text('{"editorMode": "vim"}', encoding="utf-8")
    other = workspace.parent / "other"
    other.mkdir()
    record_trust(home, workspace)
    record_trust(home, other)

    status, records = interactive_cli.run([f"/workspace {other}", "/exit"])

    assert status == 0
    assert len(records["terminals"]) == 2
    assert records["editor_modes"] == ["vim", "vim"]


def test_untrusted_workspace_is_asked_before_any_session_or_file_exists(interactive_cli):
    status, records = interactive_cli.run(["/exit"], trust=TRUST_NO)

    assert status == 0
    assert records["dialogs"] == [TRUST_TITLE]
    assert len(records["terminals"]) == 1  # 只有信任对话的终端，主循环没有启动
    assert records["sequences"] == []
    assert interactive_cli.turns == []
    assert not is_trusted(interactive_cli.home, interactive_cli.workspace)
    assert [path.name for path in interactive_cli.home.rglob("*") if path.is_file()] == ["config.yaml"]


def test_trust_dialog_is_skipped_when_stdin_is_not_a_terminal(interactive_cli):
    status, records = interactive_cli.run(["/exit"], trust=TRUST_NO, stdin_tty=False)

    assert status == 0
    assert records["dialogs"] == []
    assert len(records["terminals"]) == 1  # 只有主循环的终端，没有信任对话
    assert not is_trusted(interactive_cli.home, interactive_cli.workspace)


def test_trust_dialog_is_skipped_when_stdout_is_not_a_terminal(interactive_cli):
    status, records = interactive_cli.run(["/exit"], trust=TRUST_NO, stdout_tty=False)

    assert status == 0
    assert records["dialogs"] == []
    assert not is_trusted(interactive_cli.home, interactive_cli.workspace)


def test_trust_dialog_is_skipped_when_term_is_dumb(interactive_cli):
    status, records = interactive_cli.run(["/exit"], trust=TRUST_NO, term="dumb")

    assert status == 0
    assert records["dialogs"] == []
    assert not is_trusted(interactive_cli.home, interactive_cli.workspace)


def test_accepted_workspace_is_recorded_and_the_session_starts(interactive_cli):
    status, records = interactive_cli.run(["/exit"], trust=TRUST_YES)

    assert status == 0
    assert records["dialogs"] == [TRUST_TITLE]
    assert cli_notify.title_sequence("✳ Box Agent") in records["sequences"]
    assert is_trusted(interactive_cli.home, interactive_cli.workspace)


def test_empty_task_asks_for_trust_before_reading_project_settings(interactive_cli, monkeypatch):
    """--task "" 进入交互会话，未信任的工作区先问再读项目设置。"""

    reads = _record_project_reads(monkeypatch)
    original_dialog = cli_trust.trust_dialog

    async def trust_dialog(terminal, workspace):
        reads["order"].append("dialog")
        return await original_dialog(terminal, workspace)

    monkeypatch.setattr(cli_trust, "trust_dialog", trust_dialog)

    status, records = interactive_cli.run(["/exit"], trust=TRUST_YES, extra_argv=["--task", ""])

    assert status == 0
    assert records["dialogs"] == [TRUST_TITLE]
    workspace = interactive_cli.workspace.resolve()
    assert reads["order"].index("dialog") < reads["order"].index(f"settings:{workspace}")


def test_invalid_trust_file_does_not_stop_a_non_interactive_run(interactive_cli):
    """非交互环境不读信任文件，文件内容非法时照常运行。"""

    (interactive_cli.home / TRUST_FILE_NAME).write_text("{not json", encoding="utf-8")

    status, records = interactive_cli.run(["/exit"], trust=TRUST_NO, stdin_tty=False)

    assert status == 0
    assert records["dialogs"] == []
    assert len(records["terminals"]) == 1


def test_user_home_workspace_is_trusted_without_writing_the_trust_file(interactive_cli, monkeypatch):
    """用户主目录的接受只在本进程内有效，不写信任文件。"""

    workspace = interactive_cli.workspace
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: workspace))

    status, records = interactive_cli.run(["/exit"], trust=TRUST_YES)

    assert status == 0
    assert records["dialogs"] == [TRUST_TITLE]
    assert not (interactive_cli.home / TRUST_FILE_NAME).exists()
    assert is_trusted(interactive_cli.home, workspace) is True


def test_workspace_switch_to_an_untrusted_directory_asks_and_keeps_the_current_workspace(interactive_loop):
    other = interactive_loop.workspace.parent / "other"
    other.mkdir()

    code, records, turns, _ = interactive_loop.run([f"/workspace {other}", "/exit"], trust=TRUST_NO)

    assert code == 0
    assert records["dialogs"] == [TRUST_TITLE]
    assert turns == []
    assert not is_trusted(interactive_loop.home, other)


def test_workspace_switch_to_an_untrusted_directory_records_an_accepted_trust(interactive_loop):
    other = interactive_loop.workspace.parent / "other"
    other.mkdir()

    with pytest.raises(SessionSwitch) as raised:
        interactive_loop.run([f"/workspace {other}", "/exit"], trust=TRUST_YES)

    assert raised.value.workspace == other
    assert is_trusted(interactive_loop.home, other)


def test_workspace_switch_refused_keeps_the_current_workspace(interactive_loop):
    other = interactive_loop.workspace.parent / "other"
    other.mkdir()

    code, records, turns, _ = interactive_loop.run(
        [f"/workspace {other}", "still here", "/exit"], trust=TRUST_NO)

    assert code == 0
    assert records["dialogs"] == [TRUST_TITLE]
    assert turns == ["still here"]
    assert not is_trusted(interactive_loop.home, other)


def _record_project_reads(monkeypatch) -> dict[str, list[Path]]:
    """记录目标目录的项目设置与项目代理读取。"""

    import box_agent.agent_profiles as agent_profiles
    import box_agent.cli_settings as cli_settings

    reads: dict[str, list] = {"settings": [], "agents": [], "order": []}
    original_settings = cli_settings.load_settings
    original_registry = agent_profiles.AgentRegistry

    def load_settings(workspace, *args, **kwargs):
        resolved = Path(workspace).resolve()
        reads["settings"].append(resolved)
        reads["order"].append(f"settings:{resolved}")
        return original_settings(workspace, *args, **kwargs)

    def agent_registry(workspace, *args, **kwargs):
        resolved = Path(workspace).resolve()
        reads["agents"].append(resolved)
        reads["order"].append(f"agents:{resolved}")
        return original_registry(workspace, *args, **kwargs)

    monkeypatch.setattr(cli_settings, "load_settings", load_settings)
    monkeypatch.setattr(agent_profiles, "AgentRegistry", agent_registry)
    return reads


def test_workspace_switch_refused_does_not_read_the_target_project_settings(interactive_loop, monkeypatch):
    other = interactive_loop.workspace.parent / "other"
    other.mkdir()
    reads = _record_project_reads(monkeypatch)

    code, records, turns, _ = interactive_loop.run(
        [f"/workspace {other}", "still here", "/exit"], trust=TRUST_NO)

    assert code == 0
    assert records["dialogs"] == [TRUST_TITLE]
    assert turns == ["still here"]
    assert other.resolve() not in reads["settings"]
    assert other.resolve() not in reads["agents"]
    # 监视器本身在工作：当前工作区的项目代理被读过，目标目录没有。
    assert interactive_loop.workspace.resolve() in reads["agents"]


def test_workspace_switch_accepted_reads_the_target_project_settings_after_the_dialog(interactive_loop, monkeypatch):
    other = interactive_loop.workspace.parent / "other"
    other.mkdir()
    reads = _record_project_reads(monkeypatch)
    original_dialog = cli_trust.trust_dialog

    async def trust_dialog(terminal, workspace):
        reads["order"].append("dialog")
        return await original_dialog(terminal, workspace)

    monkeypatch.setattr(cli_trust, "trust_dialog", trust_dialog)

    with pytest.raises(SessionSwitch) as raised:
        interactive_loop.run([f"/workspace {other}", "/exit"], trust=TRUST_YES)

    assert raised.value.workspace == other
    assert other.resolve() in reads["settings"]
    assert other.resolve() in reads["agents"]
    # 询问先于目标目录的项目设置与项目代理读取。
    assert reads["order"].index("dialog") < reads["order"].index(f"settings:{other.resolve()}")


def test_resume_to_another_workspace_asks_before_reading_the_target(interactive_loop, monkeypatch):
    other = interactive_loop.workspace.parent / "other"
    other.mkdir()
    log = SessionLog.create(interactive_loop.home / "sessions", session_id="other-session", cwd=other)
    log.close()
    reads = _record_project_reads(monkeypatch)

    code, records, turns, _ = interactive_loop.run(
        ["/resume other-session", "still here", "/exit"], trust=TRUST_NO)

    assert code == 0
    assert records["dialogs"] == [TRUST_TITLE]
    assert turns == ["still here"]
    assert other.resolve() not in reads["settings"]
    assert other.resolve() not in reads["agents"]


def test_resume_to_another_workspace_records_the_accepted_trust(interactive_loop):
    other = interactive_loop.workspace.parent / "other"
    other.mkdir()
    log = SessionLog.create(interactive_loop.home / "sessions", session_id="other-session", cwd=other)
    log.close()

    with pytest.raises(SessionSwitch) as raised:
        interactive_loop.run(["/resume other-session", "/exit"], trust=TRUST_YES)

    assert Path(raised.value.workspace).resolve() == other.resolve()
    assert is_trusted(interactive_loop.home, other)


@pytest.mark.parametrize("terminal", [
    {"stdin_tty": False},
    {"stdout_tty": False},
    {"term": "dumb"},
])
def test_workspace_switch_skips_the_trust_dialog_outside_an_interactive_terminal(interactive_loop, terminal):
    other = interactive_loop.workspace.parent / "other"
    other.mkdir()

    with pytest.raises(SessionSwitch) as raised:
        interactive_loop.run([f"/workspace {other}", "/exit"], trust=TRUST_NO, **terminal)

    assert raised.value.workspace == other
    assert not is_trusted(interactive_loop.home, other)


def test_workspace_switch_outside_an_interactive_terminal_ignores_an_invalid_trust_file(interactive_loop):
    """非交互环境不读信任文件，文件内容非法时切换照常进行。"""

    other = interactive_loop.workspace.parent / "other"
    other.mkdir()
    (interactive_loop.home / TRUST_FILE_NAME).write_text("{not json", encoding="utf-8")

    with pytest.raises(SessionSwitch) as raised:
        interactive_loop.run([f"/workspace {other}", "/exit"], trust=TRUST_NO, stdin_tty=False)

    assert raised.value.workspace == other


def test_turn_end_notifies_through_the_current_channel(interactive_loop):
    _, records, _, _ = interactive_loop.run(
        ["/settings set preferredNotifChannel terminal_bell", "start", "/exit", "/exit"],
        settings=CLISettings(theme="plain", notification_channel="notifications_disabled"))

    assert cli_notify.notification_sequence("terminal_bell", cli_notify.WAITING_MESSAGE) in records["sequences"]


def test_recent_activity_suppresses_the_turn_end_notification(interactive_loop):
    released = asyncio.Event()

    def keypress(submitted):
        if submitted == "/exit":
            interactive_loop.records["terminals"][0].on_activity()
            released.set()

    interactive_loop.run(
        ["start", "/exit", "/exit"], settings=CLISettings(theme="plain", notification_channel="terminal_bell"),
        on_input=keypress, turn=lambda _number: released.wait())

    assert "\x07" not in interactive_loop.records["sequences"]


def test_turn_end_notifies_when_the_turn_fails(interactive_loop):
    class Boom(Exception):
        pass

    async def fail(_number):
        raise Boom("fixture failure")

    with pytest.raises(Boom):
        interactive_loop.run(["start", "/exit"], turn=fail,
                             settings=CLISettings(theme="plain", notification_channel="terminal_bell"))

    assert "\x07" in interactive_loop.records["sequences"]


def test_turn_end_notifies_when_the_turn_is_cancelled(interactive_loop):
    async def cancel(_number):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        interactive_loop.run(["start", "/exit"], turn=cancel,
                             settings=CLISettings(theme="plain", notification_channel="terminal_bell"))

    assert "\x07" in interactive_loop.records["sequences"]


def test_permission_dialog_appearance_notifies_and_its_keypresses_count_as_activity(tmp_path):
    request = {"scope": "filesystem", "requested_scope": "write", "path": "app.py", "reason": "Write file"}
    options = [("prompt", "Yes"), ("reject", "No")]
    appeared: list[str] = []
    presses: list[str] = []

    with create_pipe_input() as pipe:
        terminal = cli_input.TerminalInput(workspace=tmp_path, history_path=tmp_path / ".history",
                                           commands={}, input=pipe, output=DummyOutput(),
                                           todo_panel_formatter=lambda items: [])
        terminal.on_permission_dialog = lambda: appeared.append(cli_notify.PERMISSION_MESSAGE)
        terminal.on_activity = lambda: presses.append("key")
        pipe.send_text("\r")
        choice = asyncio.run(terminal.choose_permission(request, options))

    assert choice == "prompt"
    assert appeared == [cli_notify.PERMISSION_MESSAGE]
    assert presses == ["key"]


def test_title_updates_on_startup_first_prompt_and_rename_then_clears_on_exit(interactive_loop):
    _, records, _, _ = interactive_loop.run(["first line\nsecond", "/rename Renamed", "/exit", "/exit"])

    assert records["sequences"] == [
        cli_notify.title_sequence("✳ Box Agent"),
        cli_notify.title_sequence("◐ first line"),
        cli_notify.title_sequence("✳ first line"),
        cli_notify.title_sequence("✳ Renamed"),
        cli_notify.title_sequence(""),
    ]


@pytest.mark.parametrize("error", [None, asyncio.CancelledError, RuntimeError])
def test_title_alternates_each_half_second_only_during_the_turn(interactive_loop, monkeypatch, error):
    clock = Mock()
    handles = [Mock() for _ in range(3)]
    clock.call_later.side_effect = handles
    monkeypatch.setattr(cli_notify, "asyncio", SimpleNamespace(get_running_loop=lambda: clock))

    async def turn(_number):
        for icon in ("◐", "◑"):
            assert interactive_loop.records["sequences"][-1] == cli_notify.title_sequence(f"{icon} first")
            delay, tick, frame = clock.call_later.call_args.args
            assert delay == 0.5
            tick(frame)
        if error is not None:
            raise error

    with pytest.raises(asyncio.CancelledError) if error is asyncio.CancelledError else nullcontext():
        interactive_loop.run(["first", "/exit", "/exit"], turn=turn,
                             renderer=TerminalRenderer(theme="dark", color=True, width=80))

    assert interactive_loop.records["sequences"] == [
        cli_notify.title_sequence(text)
        for text in ("✳ Box Agent", "◐ first", "◑ first", "◐ first", "✳ first", "")
    ]
    handles[-1].cancel.assert_called_once_with()


@pytest.mark.parametrize("color, reduced_motion", [(False, False), (True, True)])
def test_static_title_tracks_queued_turns_without_timers(interactive_loop, monkeypatch, color, reduced_motion):
    clock = Mock()
    monkeypatch.setattr(cli_notify, "asyncio", SimpleNamespace(get_running_loop=lambda: clock))
    renderer = TerminalRenderer(theme="dark", color=color, prefers_reduced_motion=reduced_motion)
    on_input, wait_turn = _released_by("next")
    _, records, turns, _ = interactive_loop.run(
        ["first", "next", "/exit", "/exit"], renderer=renderer, on_input=on_input, turn=wait_turn)

    assert turns == ["first", "next"]
    assert records["sequences"] == [
        cli_notify.title_sequence(text)
        for text in ("✳ Box Agent", "◐ first", "✳ first", "◐ first", "✳ first", "")
    ]
    clock.call_later.assert_not_called()


@pytest.mark.parametrize("terminal", [{"stdout_tty": False}, {"stdin_tty": False}, {"term": "dumb"}])
def test_title_is_silent_outside_interactive_terminals(interactive_loop, terminal):
    _, records, _, _ = interactive_loop.run(["first", "/exit", "/exit"], **terminal)
    assert records["sequences"] == []


def test_title_keeps_the_default_when_the_first_prompt_cannot_be_prepared(interactive_loop):
    """首条消息引用不存在的文件时，标题不取没发出去的内容。"""

    code, records, turns, _ = interactive_loop.run(["@missing.txt", "/exit"])

    assert code == 0
    assert turns == []
    assert records["sequences"] == [
        cli_notify.title_sequence("✳ Box Agent"),
        cli_notify.title_sequence(""),
    ]


def test_title_is_cleared_when_the_loop_exits_with_an_error(interactive_loop):
    class Boom(Exception):
        pass

    async def fail(_number):
        raise Boom("fixture failure")

    with pytest.raises(Boom):
        interactive_loop.run(["start", "/exit"], turn=fail)

    assert interactive_loop.records["sequences"][-1] == cli_notify.title_sequence("")


def test_offline_settings_show_and_get_use_the_declared_keys(tmp_path, monkeypatch, capsys):
    home = tmp_path / "state"
    home.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    (home / "settings.json").write_text('{"editorMode": "vim", "preferredNotifChannel": "kitty"}',
                                        encoding="utf-8")

    status = cli._local_terminal_command(SimpleNamespace(command="settings", arguments=["show"]),
                                         tmp_path, tmp_path / "config.yaml")
    shown = json.loads(capsys.readouterr().out)

    assert status == 0
    assert shown["editorMode"] == "vim"
    assert shown["preferredNotifChannel"] == "kitty"
    assert "editor_mode" not in shown and "notification_channel" not in shown

    status = cli._local_terminal_command(SimpleNamespace(command="settings", arguments=["get", "editorMode"]),
                                         tmp_path, tmp_path / "config.yaml")

    assert status == 0
    assert json.loads(capsys.readouterr().out) == "vim"


def test_offline_settings_get_accepts_both_key_spellings_and_rejects_unknown_keys(tmp_path, monkeypatch, capsys):
    home = tmp_path / "state"
    home.mkdir()
    monkeypatch.setenv("BOX_AGENT_HOME", str(home))
    (home / "settings.json").write_text('{"editorMode": "vim"}', encoding="utf-8")

    for key in ("editorMode", "editor_mode"):
        status = cli._local_terminal_command(SimpleNamespace(command="settings", arguments=["get", key]),
                                             tmp_path, tmp_path / "config.yaml")

        assert status == 0
        assert json.loads(capsys.readouterr().out) == "vim"

    with pytest.raises(ValueError, match="Unknown terminal settings: nope"):
        cli._local_terminal_command(SimpleNamespace(command="settings", arguments=["get", "nope"]),
                                    tmp_path, tmp_path / "config.yaml")
